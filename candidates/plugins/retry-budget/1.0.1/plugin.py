"""重试预算：为批处理给出"该重试还是该放弃"的可解释决定。

## 为什么需要

抓取失败时最糟的做法是"无脑重试 3 次"。真实情况是：

| 失败类型 | 正确反应 |
|---|---|
| 429 限流 | 退避后重试，且**尊重 Retry-After** |
| 503 / 502 | 短退避重试 |
| 404 / 410 | **立刻放弃**（重试只是浪费预算） |
| 401 / 403 | 放弃并提示换凭据（重试不会变好） |
| 连不上 / 超时 | 有限重试 |
| 解析失败 | 放弃（同样的字节再解析一次结果一样） |

把这个判断写成 if-else 会散落在各处，且每个调用点口径不同。这个插件把它收敛成
一条**可测试的策略**。

## 判据

1. **不重试不可恢复错误**（4xx 除 408/425/429）。这条最重要 —— 无脑重试会把
   "源已经没了"变成"我们的系统很慢"；
2. **指数退避，带抖动**（jitter 有上限）；**尊重 `Retry-After`**（秒或 HTTP 日期都认）；
3. **预算是"尝试次数"而不是"秒数"** —— 秒数依赖宿主调度，次数可观测；
4. 每次决定都返回 `reason`，便于解释"为什么这条不重试了"。

## 契约

隔离子进程；**不能 import omnicrawler**；纯标准库；不做真正的 `sleep`
（那是宿主的事 —— 插件只给"要等多久"的建议）。
"""

import random
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

import base64
import json


def _body(payload):
    result = payload["result"]
    return json.loads(base64.b64decode(result["body_b64"], validate=True)), result["final_url"]


PLUGIN_METADATA = {'name': 'retry-budget',
 'version': '1.0.1',
 'description': '重试策略（不可恢复错误立即放弃、指数退避+抖动、尊重 Retry-After）',
 'plugin_types': ['processor'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

#: 这些状态码**重试也没有意义** —— 源端的答案不会因为再问一次而改变。
_PERMANENT = {
    400: "请求本身不合法（重试同样不合法）",
    401: "未认证（重试不会让凭据变有效）",
    403: "被拒绝（重试不会解除拒绝）",
    404: "目标不存在（重试不会让它出现）",
    405: "方法不允许",
    410: "已永久移除",
    451: "因法律原因不可用",
}

#: 这些值得重试
_TRANSIENT = {
    408: "请求超时",
    425: "过早（服务端要求稍后重试）",
    429: "限流",
    500: "服务端内部错误",
    502: "网关错误",
    503: "服务不可用",
    504: "网关超时",
}

_DEFAULT_MAX_ATTEMPTS = 3
_DEFAULT_BASE = 1.0
_MAX_DELAY = 300.0


def _retry_after_seconds(value):
    """解析 Retry-After：既支持秒数也支持 HTTP 日期。解析不了返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    delta = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, delta)


def decide(attempt, status=None, error=None, retry_after=None,
           max_attempts=_DEFAULT_MAX_ATTEMPTS, base_seconds=_DEFAULT_BASE,
           jitter=0.25):
    """返回 `{retry, delay_seconds, reason, exhausted}`。`attempt` 从 1 开始。"""
    try:
        attempt = int(attempt)
    except (TypeError, ValueError):
        return {"retry": False, "delay_seconds": 0.0,
                "reason": "attempt 不是整数", "exhausted": True}

    if attempt >= int(max_attempts):
        return {"retry": False, "delay_seconds": 0.0,
                "reason": f"已达到最大尝试次数 {max_attempts}",
                "exhausted": True}

    if status is not None:
        try:
            code = int(status)
        except (TypeError, ValueError):
            code = None
        if code is not None:
            if code in _PERMANENT:
                return {"retry": False, "delay_seconds": 0.0,
                        "reason": f"{code} 不可恢复：{_PERMANENT[code]}",
                        "exhausted": True}
            if code in _TRANSIENT:
                hinted = _retry_after_seconds(retry_after)
                delay = hinted if hinted is not None else _backoff(
                    attempt, base_seconds, jitter)
                return {"retry": True, "delay_seconds": round(min(delay, _MAX_DELAY), 2),
                        "reason": f"{code} 可重试：{_TRANSIENT[code]}"
                                  + ("（按 Retry-After）" if hinted is not None else ""),
                        "exhausted": False}
            if 200 <= code < 400:
                return {"retry": False, "delay_seconds": 0.0,
                        "reason": f"{code} 不是失败状态（无需重试）", "exhausted": False}
            return {"retry": False, "delay_seconds": 0.0,
                    "reason": f"{code} 不在已知可重试集合，保守放弃",
                    "exhausted": True}

    if error:
        kind = str(error).lower()
        transient_markers = ("timeout", "timed out", "connect", "connection",
                             "reset", "temporarily", "unavailable", "dns")
        if any(marker in kind for marker in transient_markers):
            delay = _backoff(attempt, base_seconds, jitter)
            return {"retry": True, "delay_seconds": round(delay, 2),
                    "reason": f"网络类错误可重试：{error}", "exhausted": False}
        return {"retry": False, "delay_seconds": 0.0,
                "reason": f"非网络类错误，保守放弃：{error}", "exhausted": True}

    return {"retry": False, "delay_seconds": 0.0,
            "reason": "既无状态码也无错误信息 —— 无法判断，保守放弃",
            "exhausted": True}


def _backoff(attempt, base_seconds, jitter):
    raw = float(base_seconds) * (2 ** max(0, attempt - 1))
    if jitter > 0:
        raw *= 1.0 + random.uniform(-float(jitter), float(jitter))
    return max(0.0, min(raw, _MAX_DELAY))


def handle(operation, payload):
    if operation == "processor.process":
        observation, url = _body(payload)
        if not isinstance(observation, dict) or "attempt" not in observation or not (
                "status" in observation or "error" in observation):
            raise ValueError("需要包含 attempt 及 status/error 的 JSON 观察样本")
        options = payload.get("options", {})
        report = decide(observation["attempt"], status=observation.get("status"),
                        error=observation.get("error"), retry_after=observation.get("retry_after"),
                        max_attempts=options.get("max_attempts", _DEFAULT_MAX_ATTEMPTS),
                        base_seconds=options.get("base_seconds", _DEFAULT_BASE),
                        jitter=options.get("jitter", 0.25))
        return {"records": [{"source_url": url, "record_type": "retry_advice", "data": report}]}
    if operation in ("decide", "process"):
        return decide(
            payload.get("attempt") or 1,
            status=payload.get("status"),
            error=payload.get("error"),
            retry_after=payload.get("retry_after"),
            max_attempts=payload.get("max_attempts") or _DEFAULT_MAX_ATTEMPTS,
            base_seconds=payload.get("base_seconds") or _DEFAULT_BASE,
            jitter=payload.get("jitter", 0.25),
        )
    return {"operation": operation}
