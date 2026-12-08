"""本地终态通知预览，不执行网络动作。旧接口仅返回描述。"""
import base64
import json

PLUGIN_METADATA = {
    "name": "notify-webhook",
    "version": "1.1.1",
    "description": "根据显式终态事件生成本地通知预览，零权限，不发送 Webhook。",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    #: 门 3 要求显式声明（零依赖也要写 []），且必须与实测导入图互证。
    "dependencies": [],
}

#: 默认超时与重试。写在模块级便于测试直接读。
DEFAULT_TIMEOUT_SECONDS = 10


def _summarize(payload: dict) -> dict:
    """从 payload 里抽出终态摘要。缺字段时给安全默认值，不抛异常。"""
    task = payload.get("task") if isinstance(payload.get("task"), dict) else {}
    stats = payload.get("stats") if isinstance(payload.get("stats"), dict) else {}
    return {
        "task_id": str(task.get("id") or payload.get("task_id") or ""),
        "status": str(task.get("status") or payload.get("status") or "unknown"),
        "succeeded": int(stats.get("succeeded") or payload.get("succeeded") or 0),
        "failed": int(stats.get("failed") or payload.get("failed") or 0),
        "skipped": int(stats.get("skipped") or payload.get("skipped") or 0),
    }


def _render_text(summary: dict) -> str:
    """把摘要渲染成一行中文，供聊天工具直接展示。"""
    return (
        f"任务 {summary['task_id'] or '(未知)'} {summary['status']}："
        f"成功 {summary['succeeded']} / 失败 {summary['failed']} / "
        f"跳过 {summary['skipped']}"
    )


def handle(operation, payload):
    """契约 2 入口。

    `hook.task_finished` ⇒ 返回一条待发请求；其余操作原样回显（不报错，
    因为宿主可能对所有 hook 广播同一批操作）。
    """
    if operation == "processor.process":
        result = payload["result"]
        event = json.loads(base64.b64decode(result["body_b64"], validate=True))
        if not isinstance(event, dict):
            raise ValueError("终态预览需要一个 JSON 事件对象")
        summary = _summarize(event)
        status = summary["status"]
        if status in ("running", "pending", "queued", "paused", "retrying"):
            return {"records": []}
        aliases = {"completed": "succeeded", "finished": "succeeded", "completed_with_errors": "partial_success",
                   "stopped": "cancelled", "interrupted": "cancelled", "resource_limited": "failed", "error": "failed"}
        status = aliases.get(status, status)
        if status not in ("succeeded", "failed", "cancelled", "partial_success"):
            raise ValueError("没有可识别的任务终态")
        summary["status"] = status
        return {"records": [{"source_url": result["final_url"], "record_type": "notification_preview",
                             "data": {"text": _render_text(summary), "summary": summary,
                                      "delivery_status": "preview_only"}}]}
    if operation != "hook.task_finished":
        return {"operation": operation}

    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    url = str(config.get("url") or "").strip()
    if not url:
        # **没有配置就不发**：这是可选能力，缺配置是正常状态而不是错误。
        return {"requests": [], "skipped": "未配置 webhook url"}

    summary = _summarize(payload)
    # 只推「用户关心的终态」：running/pending 不打扰。
    if str(config.get("only_terminal", True)).lower() in ("false", "0", "no"):
        pass
    elif summary["status"] in ("running", "pending", "queued"):
        return {"requests": [], "skipped": f"非终态：{summary['status']}"}

    body = {
        "text": _render_text(summary),
        "summary": summary,
    }
    return {
        "requests": [
            {
                "url": url,
                "method": "POST",
                "headers": {
                    "Content-Type": "application/json",
                    # 让接收方能识别来源与版本，便于排查
                    "User-Agent": "OmniCrawler-notify-webhook/1.0.0",
                },
                "json": body,
                "kind": "webhook",
                "meta": {"task_id": summary["task_id"]},
            }
        ]
    }
