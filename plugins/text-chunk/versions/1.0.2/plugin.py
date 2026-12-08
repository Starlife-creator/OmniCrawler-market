"""文本分块：把长正文切成适合下游消费的块（带重叠与边界保护）。

## 为什么需要

长正文直接交给 LLM / 检索索引 / 摘要器会超长。硬按字符数切会把句子、
Markdown 结构、代码块切坏 —— 切坏的块比不分块更糟（下游会读到半句话）。

## 判据

1. **优先在语义边界切**：段落（空行） > 句末（。！？.!?） > 空白 > 硬切。
   顺序是明确的优先级，不是"找个位置随便切"；
2. **绝不切进 Markdown 代码围栏**：切点若落在 ``` 块内，退回到围栏之前 ——
   半截代码块会让渲染器整段吞掉；
3. **重叠可配**（`overlap`），但重叠**不会**超过块尺寸的一半（防止死循环）；
4. **块尺寸按字符计**，不是 token —— token 依赖具体模型，这里不做假设；
5. 如实返回每块的 `start`/`end` 偏移，便于回溯原文。

## 契约

隔离子进程；**不能 import omnicrawler**；纯标准库；无副作用。
"""

import base64
import json


def _body(payload):
    result = payload["result"]
    return json.loads(base64.b64decode(result["body_b64"], validate=True)), result["final_url"]


def _rows(value):
    rows = value["items"] if isinstance(value, dict) and "items" in value else value
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("输入须为 JSON 对象数组或含 items 数组的对象")
    return rows


PLUGIN_METADATA = {'name': 'text-chunk',
 'version': '1.0.2',
 'description': '长正文分块（语义边界优先、不切坏代码围栏、可配重叠）',
 'plugin_types': ['processor'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_SENTENCE_ENDS = "。！？.!?；;\n"


def _fence_spans(text):
    """返回 Markdown 代码围栏的区间列表 [(start, end)]。"""
    spans = []
    pos = 0
    open_at = None
    while True:
        index = text.find("```", pos)
        if index < 0:
            break
        if open_at is None:
            open_at = index
        else:
            spans.append((open_at, index + 3))
            open_at = None
        pos = index + 3
    if open_at is not None:
        # 未闭合围栏：视作直到文末（宁可保守）
        spans.append((open_at, len(text)))
    return spans


def _inside_fence(index, spans):
    return any(start < index < end for start, end in spans)


def _best_cut(text, start, limit, fences):
    """在 [start, start+limit] 内找最佳切点。返回切点下标。"""
    hard = min(start + limit, len(text))
    if hard >= len(text):
        return len(text)

    window_start = start + max(1, limit // 2)
    # 1) 段落边界
    para = text.rfind("\n\n", window_start, hard)
    if para >= 0 and not _inside_fence(para, fences):
        return para + 2
    # 2) 句末
    best = -1
    for index in range(hard - 1, window_start - 1, -1):
        if text[index] in _SENTENCE_ENDS and not _inside_fence(index, fences):
            best = index + 1
            break
    if best > 0:
        return best
    # 3) 空白
    space = text.rfind(" ", window_start, hard)
    if space > 0 and not _inside_fence(space, fences):
        return space + 1
    # 4) 硬切，但不能落在围栏内
    if _inside_fence(hard, fences):
        for start_f, _ in fences:
            if start_f > start and start_f < hard:
                return start_f
    return hard


def _fence_containing(index, fences):
    """返回包含 index 的围栏 (start, end)，没有则 None。"""
    for start_f, end_f in fences:
        if start_f < index < end_f:
            return start_f, end_f
    return None


def chunk_text(text, size=1200, overlap=0):
    """切块。返回 `[{index, start, end, text, cut}]`。"""
    value = "" if text is None else str(text)
    if not value:
        return []
    size = max(80, int(size))
    overlap = max(0, min(int(overlap), size // 2))
    fences = _fence_spans(value)

    chunks = []
    start = 0
    while start < len(value):
        end = _best_cut(value, start, size, fences)

        # ★ 2026-11-30 修：**起点已在围栏内**时，上面的规则全部失效
        #   （window 内没有任何「围栏外」的边界），会退化成硬切，
        #   切出半截代码块 —— 恰好违背本插件的核心承诺。
        #   正确做法：把整个围栏块延长到闭合处，宁可让这一块超过 size。
        containing = _fence_containing(start, fences)
        if containing is not None:
            end = max(end, containing[1])
        # 终点若落在围栏内，同样延长到闭合处
        containing_end = _fence_containing(end, fences)
        if containing_end is not None:
            end = containing_end[1]
        end = min(end, len(value))

        if chunks and end <= chunks[-1]["end"]:
            # A requested overlap before a long fence may end at exactly the
            # previous boundary. Drop this overlap, not the upcoming content.
            start = chunks[-1]["end"]
            continue
        piece = value[start:end]
        chunks.append({
            "index": len(chunks),
            "start": start,
            "end": end,
            "text": piece,
            "chars": len(piece),
            "fence_extended": end - start > size,
        })
        if end >= len(value):
            break
        start = max(end - overlap, start + 1)
        inside = _fence_containing(start, fences)
        if inside is not None:
            # Do not begin a second slice with only the tail of the code block.
            # This whole fence was covered already; keep any following overlap.
            start = inside[1]
    return chunks


def handle(operation, payload):
    if operation == "processor.process":
        value, url = _body(payload)
        options = payload.get("options", {})
        field = options.get("field", "text")
        batch = _rows(value)
        for row in batch:
            if not isinstance(row.get(field), str):
                raise ValueError("输入缺少指定的文本字段")
            if any(k in row for k in ("_chunk_index", "_chunk_start", "_chunk_end")):
                raise ValueError("输入已包含分段位置字段，不能覆盖")
        data = handle("process", {**options, "records": batch})["records"]
        return {"records": [{"source_url": url, "record_type": "text_chunk", "data": row} for row in data]}
    if operation in ("chunk", "process"):
        if operation == "chunk":
            text = payload.get("text") or payload.get("content") or ""
            return {"chunks": chunk_text(text, payload.get("size") or 1200,
                                         payload.get("overlap") or 0)}

        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "text")
        size = payload.get("size") or 1200
        overlap = payload.get("overlap") or 0
        out = []
        total = 0
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            chunks = chunk_text(item.get(field), size, overlap)
            total += len(chunks)
            for chunk in chunks:
                enriched = dict(item)
                enriched[field] = chunk["text"]
                enriched["_chunk_index"] = chunk["index"]
                enriched["_chunk_start"] = chunk["start"]
                enriched["_chunk_end"] = chunk["end"]
                out.append(enriched)
        return {"records": out, "chunks": total}

    return {"operation": operation}
