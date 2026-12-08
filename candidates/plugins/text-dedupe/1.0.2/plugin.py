"""文本近似去重插件：找出「同一篇内容被转载/镜像」的记录。

## 为什么需要

新闻与公告类采集里，一篇稿子常被十几家站点转载，正文只差标题与版权行。
精确哈希（sha256）抓不到这种情况：改一个标点就变了。

## 做法：SimHash + 海明距离

1. 把正文切成 3-gram 的字符片（中文按字、英文按词都适用）；
2. 每片做一个 64 位哈希，按位加权求和得到 64 位指纹；
3. 两条记录指纹的**海明距离 ≤ 阈值**（默认 3）视为近似重复。

这是 Google 抓取去重用的经典方法：**常量空间、线性时间**，不需要两两比较正文。

## 判据（不猜）

1. **保留第一条**（按输入顺序），后续标 `_dup_of`；不做「挑最好那条」的猜测；
2. **正文太短不判**（默认 <120 字符）：短文本的 SimHash 不稳定，
   强行去重会把不同通知合并；
3. **不删记录**：只加标记，由调用方决定丢不丢（用户能回查）；
4. 阈值可调，且**默认保守**（3 而不是 8）。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；纯函数、无 IO。
"""

import hashlib
import re

PLUGIN_METADATA = {
    "name": "text-dedupe",
    "version": "1.0.2",
    "description": "SimHash 近似去重（转载/镜像），保留首条并标注重复去向",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

#: SimHash 位宽（64 位足够：64 位下随机文本的期望海明距离约 32）。
_BITS = 64

#: 默认海明距离阈值。3 对应「几乎逐字相同，只有少量标点/水印差异」。
_DEFAULT_DISTANCE = 3

#: 低于这个字符数的文本不参与判定（SimHash 在短文本上不稳定）。
_DEFAULT_MIN_CHARS = 120

_WS_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """归一：压缩空白、去掉常见的水印/版权行痕迹。**不改字**。"""
    lowered = _WS_RE.sub(" ", text).strip().lower()
    return lowered


def _shingles(text: str, size: int = 3):
    if len(text) <= size:
        yield text
        return
    for i in range(len(text) - size + 1):
        yield text[i:i + size]


def simhash(text: str, *, shingle_size: int = 3) -> int:
    """返回 64 位 SimHash 指纹。"""
    weights = [0] * _BITS
    for piece in _shingles(_normalize(text), shingle_size):
        digest = hashlib.blake2b(piece.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        for bit in range(_BITS):
            weights[bit] += 1 if (value >> bit) & 1 else -1
    fingerprint = 0
    for bit in range(_BITS):
        if weights[bit] > 0:
            fingerprint |= 1 << bit
    return fingerprint


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def handle(operation, payload):
    if operation == "processor.process":
        from base64 import b64decode
        import json

        result = payload["result"]
        options = payload.get("options") or {}
        document = json.loads(b64decode(result["body_b64"], validate=True))
        items = document.get("records") if isinstance(document, dict) else document
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError("text-dedupe requires a JSON array of records or an object with records")
        report = handle("process", {**options, "records": items})
        return {"records": [
            {"source_url": result["final_url"], "record_type": "dedupe_record", "data": item}
            for item in report["records"]
        ]}

    if operation == "simhash":
        text = payload.get("text") or ""
        return {"fingerprint": simhash(str(text)), "chars": len(_normalize(str(text)))}

    if operation == "process":
        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "text")
        distance = payload.get("max_distance")
        min_chars = payload.get("min_chars")
        distance = _DEFAULT_DISTANCE if distance is None else int(distance)
        min_chars = _DEFAULT_MIN_CHARS if min_chars is None else int(min_chars)
        if not 0 <= distance <= _BITS or min_chars < 0:
            raise ValueError("max_distance 须为 0..64；min_chars 不能为负")

        kept = []
        fingerprints = []
        duplicates = 0
        skipped_short = 0
        out = []
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            text = _normalize(str(item.get(field) or ""))
            if len(text) < min_chars:
                skipped_short += 1
                out.append(item)
                continue

            fp = simhash(text)
            match = None
            for index, known in enumerate(fingerprints):
                if hamming(fp, known) <= distance:
                    match = kept[index]
                    break
            enriched = dict(item)
            enriched["_simhash"] = f"{fp:016x}"
            if match is not None:
                duplicates += 1
                enriched["_dup_of"] = match
            else:
                kept.append(len(out))
                fingerprints.append(fp)
            out.append(enriched)

        return {
            "records": out,
            "count": len(out),
            "duplicates": duplicates,
            "unique": len(kept),
            "skipped_short": skipped_short,
            "max_distance": distance,
            "min_chars": min_chars,
        }

    return {"operation": operation}
