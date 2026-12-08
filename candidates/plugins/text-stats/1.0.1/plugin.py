"""文本统计：给出可复核的阅读与结构指标（不是"看起来多少字"）。

## 为什么需要

"这篇有多长、什么语言、多少段、几个链接"在筛选与分流时天天要用。
自己数 `len(text)` 有三个陷阱：**中英混排的字数口径不同**、
**空白与标点要不要算**、**CJK 与 emoji 的宽度差异**。

## 判据

1. **字数按"字符"与"词"两种口径都给**：
   - `characters`：去空白后的字符数（emoji 按 1 计，不按 UTF-16 码元）；
   - `words`：CJK 字符按"字"计（每字一词），其余按空白切词 —— 
     这是中英混排唯一能给出一致直觉的算法，且**明确写在这里**而不是藏着；
2. **阅读时长按 400 字/分钟**（中文习惯值）与 **200 词/分钟**（英文习惯值）
   分别给出，并且**标注用的是哪个口径**；
3. 段落数按"非空行连续块"计；句子数按标点断句（明确列出断句字符）；
4. **不判断可读性等级**（那需要语言模型，本插件不做猜测）。

## 契约

隔离子进程；**不能 import omnicrawler**；纯标准库；无副作用。
"""

import re
import unicodedata

PLUGIN_METADATA = {'name': 'text-stats',
 'version': '1.0.1',
 'description': '文本统计（字符/词/段/句、CJK 与西文双口径、阅读时长标注口径）',
 'plugin_types': ['transformer'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_SENTENCE_END = re.compile(r"[。！？!?；;]+|\.\s")
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LINK = re.compile(r"https?://[^\s)）\]】>]+")


def _is_cjk(ch):
    return bool(_CJK.match(ch))


def stats(text):
    """返回统计字典。所有口径都显式标注。"""
    value = "" if text is None else str(text)
    if not value:
        return {"characters": 0, "words": 0, "paragraphs": 0, "sentences": 0,
                "cjk_characters": 0, "links": 0, "emoji": 0,
                "reading_minutes_zh": 0.0, "reading_minutes_en": 0.0,
                "word_counting": "cjk-per-char+whitespace-split"}

    stripped = "".join(value.split())
    cjk = sum(1 for ch in value if _is_cjk(ch))

    # 词数：CJK 每字一词；其余按空白切。先把 CJK 抽走，再切西文，避免重复计算。
    without_cjk = "".join(" " if _is_cjk(ch) else ch for ch in value)
    western_words = [w for w in without_cjk.split() if any(c.isalnum() for c in w)]
    words = cjk + len(western_words)

    paragraphs = len([b for b in re.split(r"\n\s*\n", value) if b.strip()])
    sentences = len([s for s in _SENTENCE_END.split(value) if s.strip()])

    emoji = sum(
        1 for ch in value
        if unicodedata.category(ch) == "So" or 0x1F300 <= ord(ch) <= 0x1FAFF
    )

    return {
        "characters": len(stripped),
        "characters_with_spaces": len(value),
        "words": words,
        "cjk_characters": cjk,
        "western_words": len(western_words),
        "paragraphs": paragraphs,
        "sentences": sentences,
        "links": len(_LINK.findall(value)),
        "emoji": emoji,
        # 中文 400 字/分、英文 200 词/分 —— 口径写清楚，别让调用方猜
        "reading_minutes_zh": round(cjk / 400.0 + len(western_words) / 200.0, 2),
        "reading_minutes_en": round(words / 200.0, 2),
        "word_counting": "cjk-per-char+whitespace-split",
    }


def handle(operation, payload):
    if operation == "transformer.transform":
        data = payload["record"]["data"]
        field = payload.get("options", {}).get("field", "text")
        if field not in data:
            return {"data": data}
        if "_text_stats" in data:
            raise ValueError("输入已含 _text_stats，不能覆盖")
        if not isinstance(data[field], str):
            raise ValueError("指定字段不是文本")
        return {"data": {**data, "_text_stats": stats(data[field])}}
    if operation in ("stats", "process"):
        if operation == "stats":
            return stats(payload.get("text") or payload.get("content") or "")

        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "text")
        out = []
        totals = {"characters": 0, "words": 0}
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            result = stats(item.get(field))
            totals["characters"] += result["characters"]
            totals["words"] += result["words"]
            enriched = dict(item)
            enriched["_text_stats"] = result
            out.append(enriched)
        return {"records": out, "totals": totals, "count": len(out)}

    return {"operation": operation}
