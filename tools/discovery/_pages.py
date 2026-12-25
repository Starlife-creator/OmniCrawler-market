# SPDX-License-Identifier: MIT
"""发现页 HTML 渲染与受限 Markdown / M5 徽章语义辅助模块。"""

from __future__ import annotations

import html
import json
import re
import sys
import urllib.parse
from collections import Counter
from pathlib import Path

from ._css import _CSS
from ._js import _JS_DETAIL, _JS_LIST, _JS_THEME

# 摘要/标题的派生判据**只有一个真源**（catalog_lib.listing）：生成 catalog 时用它
# 从 listing.md 派生 summary，渲染层兜底时也用它取 H1。两处各写一份必然会漂。
_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from catalog_lib.common import ALLOWED_PLUGIN_PERMISSIONS  # noqa: E402
from catalog_lib.listing import listing_title  # noqa: E402
from core_compatibility import core_version_satisfies, parse_compatible_core  # noqa: E402

# 站内到仓库文件的链接、站点地址回落值（CI 里由 GITHUB_REPOSITORY 覆盖）
_FALLBACK_REPO = "Starlife-creator/OmniCrawler-market"
_SIG_NAME = "catalog.json.sig"
_INDEX = "index.html"
_LIST = "catalog.html"
_LOGO_DIR = Path("assets") / "branding" / "lockup"
_FACTS_LIMIT = 12
_TAG_CHIP_LIMIT = 20
_HOME_TAG_LIMIT = 12

# 主仓站点资产（§10.12.3 #4：不搬家、构建期取用、不落仓）。
# `html-head-snippet.html` 属于「粘贴用片段」，本站已把它**消费**进每个页面的 <head>
# ⇒ 复制清单里不含它（避免站点根上多出一个会误导人手改的文件）。
_WEB_ASSET_FILES = (
    "favicon.ico",
    "favicon-16x16.png",
    "favicon-32x32.png",
    "favicon-48x48.png",
    "apple-touch-icon.png",
    "android-chrome-192x192.png",
    "android-chrome-512x512.png",
    "maskable-512.png",
    "og-image.png",
    "og-image.svg",
    "site.webmanifest",
)
_WEB_SNIPPET = "html-head-snippet.html"

# 客户端 `_permission_risk` 的两个集合（判据唯一真源在客户端；这里镜像，改动须两边同批）
_HIGH_RISK_PERMISSIONS = {"secrets:read", "responses:payload", "render:scripted"}
_MEDIUM_RISK_PERMISSIONS = {
    "network:scoped",
    "records:write",
    "responses:read",
    "artifacts:write",
    "files:read",
    "temp:write",
    "resources:read",
    "surfaces:background",
    "render:local",
}

_ID_RE = re.compile(r"^[a-z][a-z0-9_/-]*$")  # 与 catalog_lib.schema 的 id 约束同域
_COMPONENT_BADGE_TEXT = "只托管配方声明 · 字节从上游拉取"
_COMPONENT_BYTES_LABEL = "全平台构件声明大小合计"
_KIND_LABELS = {"plugin": "插件", "template": "模板", "component": "组件"}


# --------------------------------------------------------------------------- 基础工具

def _esc(value: object) -> str:
    """把任意目录字段转成安全的 HTML 文本（含引号，可安全用于属性值）。"""
    return html.escape(str(value if value is not None else ""), quote=True)


def _text(value: object) -> str:
    """把结构化的目录字段压成单行文本（依赖列表等）。"""
    if isinstance(value, dict):
        parts = [str(value.get("name") or value.get("id") or "").strip()]
        if value.get("version"):
            parts.append(str(value["version"]))
        if value.get("license"):
            parts.append(f"({value['license']})")
        joined = " ".join(p for p in parts if p)
        return joined or json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, (list, tuple)):
        return " ".join(_text(item) for item in value)
    return str(value)


def _pairs(value: object) -> list[str]:
    """把 dict 形式的字段渲染成 ["键 值", ...]（需求能力/依赖）。"""
    if isinstance(value, dict):
        return [f"{key} {val}" for key, val in value.items()]
    if isinstance(value, (list, tuple)):
        return [
            f"{item.get('name', '')} {item.get('version', '')}".strip() if isinstance(item, dict) else str(item)
            for item in value
        ]
    return []


def _chips(
    items: list[object], cls: str = "chip", kind: str = "", *, limit: int | None = _FACTS_LIMIT
) -> str:
    """列表卡片可截断；详情必须把每个声明渲染成可读文本，而非悬浮提示。"""
    values = [_text(item).strip() for item in items]
    values = [v for v in values if v]
    if not values:
        return ""
    classes = f"{cls} {cls}-{kind}" if kind else cls
    head = values[:limit]
    rest = values[len(head):]
    out = "".join(f'<span class="{classes}">{_esc(v)}</span>' for v in head)
    if rest:
        out += f'<span class="{classes}" title="{_esc("、".join(rest))}">…等 {len(values)} 项</span>'
    return out


def _detail_chips(items: list[object], cls: str = "chip", kind: str = "") -> str:
    return _chips(items, cls, kind, limit=None)


def _tag_buttons(items: list[object], *, platform: bool = False) -> str:
    """渲染卡片内可点击筛选的标签胶囊（全部经 HTML 实体转义）。"""
    values = [_text(item).strip() for item in items]
    values = [v for v in values if v]
    if not values:
        return ""
    head, rest = values[:_FACTS_LIMIT], values[_FACTS_LIMIT:]
    attr, label = ("data-card-platform", "组件平台") if platform else ("data-card-tag", "标签")
    out = "".join(
        f'<button type="button" class="tag tag-btn" {attr}="{_esc(v.casefold())}"'
        f' aria-pressed="false" title="按{label}「{_esc(v)}」筛选">{_esc(v)}</button>'
        for v in head
    )
    if rest:
        out += f'<span class="tag" title="{_esc("、".join(rest))}">…等 {len(values)} 项</span>'
    return out


def _facts(rows: list[tuple[str, str]]) -> str:
    """渲染 <dt>/<dd> 事实表；值为空的行自动跳过。"""
    body = "".join(f"<dt>{_esc(label)}</dt><dd>{value}</dd>" for label, value in rows if value)
    return f'<dl class="facts">{body}</dl>' if body else ""


def _version_key(version: object) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(version)))


def _format_bytes(raw: object) -> str:
    """将字节计数格式化为可读大小（保留精确字节数便于核对）。"""
    if not isinstance(raw, int) or isinstance(raw, bool) or raw <= 0:
        return ""
    if raw >= 1024 * 1024:
        return f"{raw / (1024 * 1024):.2f} MB（{raw:,} 字节）"
    if raw >= 1024:
        return f"{raw / 1024:.1f} KB（{raw:,} 字节）"
    return f"{raw:,} 字节"


def _component_category(entry: dict) -> str:
    """提取组件分类：**只认目录里显式派生的 `category`**，缺失即回落 `component`。

    ★ 不再拿 `entry.engine` 当分类：engine 是配方声明（36 个组件里 34 个恒为
    `generic`），拿它当分类会在类别下拉里造出 `component/generic`、
    `component/paddle` 这种**伪分类**。真分类由 catalog 生成期从 recipe 路径的
    父目录派生（`components/convert/roman` → `convert`），在**产生数据的地方**修。
    """
    explicit = str(entry.get("category") or "").strip()
    return explicit or "component"


def _entry_category(entry: dict, kind: str) -> str:
    if kind == "component":
        return _component_category(entry)
    return str(entry.get("category") or "")


def _entry_tags(entry: dict, kind: str) -> list[str]:
    """提取单条目的可筛选标签列表（按条目内大小写折叠去重，保留首次展示名）。

    ★ 组件**不再**把 `platforms` 与 `entry.engine` 注入标签：36 个组件会贡献
    `linux 36 / windows 36 / generic 34 / macos 27`，把真实标签全挤出前 20 位
    （线上标签栏前四位全是平台名）。平台信息在卡片里本来就有独立胶囊，
    引擎属配方声明、只在详情页「配方声明」面板出现 —— 两者都不该进标签聚合。
    """
    _ = kind  # 标签来源对三类条目一致；kind 只用于分类派生，不参与标签
    candidates: list[str] = [str(tag).strip() for tag in (entry.get("tags") or []) if str(tag).strip()]
    seen: set[str] = set()
    unique: list[str] = []
    for item in candidates:
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _catalog_tag_sets(tagged_entries: list[tuple[str, dict]]) -> list[list[str]]:
    """首页计数和列表筛选共用：仅当整份目录无标签时，才把类别当作标签。"""
    tags = [_entry_tags(entry, kind) for kind, entry in tagged_entries]
    if any(tags):
        return tags
    categories = [_entry_category(entry, kind).strip() for kind, entry in tagged_entries]
    return [[category] if category else [] for category in categories]


def _tag_counts(tag_sets: list[list[str]], limit: int) -> list[tuple[str, str, int]]:
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for tags in tag_sets:
        for label in tags:
            key = label.casefold()
            counts[key] = counts.get(key, 0) + 1
            labels.setdefault(key, label)
    ordered_keys = sorted(counts, key=lambda k: (-counts[k], k, labels[k]))
    return [(key, labels[key], counts[key]) for key in ordered_keys[:limit]]


def _collect_catalog_tags(
    tagged_entries: list[tuple[str, dict]],
    *,
    limit: int = _TAG_CHIP_LIMIT,
) -> list[tuple[str, str, int]]:
    return _tag_counts(_catalog_tag_sets(tagged_entries), limit)


def _repo_link(repo: str, path: str, label: str) -> str:
    """指向仓库内某个文件的链接（路径按段转义，防目录内容构造出站外链接）。"""
    if not repo or not path:
        return ""
    quoted = "/".join(_esc(segment) for segment in str(path).strip("/").split("/"))
    return f'<a href="https://github.com/{_esc(repo)}/blob/main/{quoted}">{_esc(label)}</a>'


def _search_blob(*values: object) -> str:
    parts: list[str] = []
    for value in values:
        if isinstance(value, (list, tuple)):
            parts.extend(_text(item) for item in value)
        elif isinstance(value, dict):
            parts.append(_text(value))
        elif value is not None:
            parts.append(str(value))
    return _esc(" ".join(part for part in parts if part).casefold())


# ------------------------------------------------------------------- M5 语义（镜像客户端）

def _plugin_permissions(entry: dict) -> list[str]:
    raw = entry.get("permissions")
    if not isinstance(raw, list):
        return []
    return [p.strip() for p in raw if isinstance(p, str) and p.strip()]


def _permission_risk(entry: dict) -> tuple[str, str]:
    """按客户端判据分级已知插件权限；目录缺项或含未知值时不推断低风险。"""
    declared = entry.get("permissions")
    names = _plugin_permissions(entry)
    permissions = {p.casefold() for p in names}
    mode = entry.get("execution_mode")  # schema 未声明时默认 subprocess
    if mode == "in_process" or permissions & _HIGH_RISK_PERMISSIONS:
        return "high", "高风险"
    if permissions & _MEDIUM_RISK_PERMISSIONS:
        return "medium", "需授权"
    if (
        not isinstance(declared, list) or len(names) != len(declared)
        or not permissions <= ALLOWED_PLUGIN_PERMISSIONS or mode not in (None, "subprocess")
    ):
        return "unknown", "权限待核对"
    return "low", "低风险"


def _risk_reason(entry: dict) -> str:
    level, _label = _permission_risk(entry)
    permissions = {p.casefold() for p in _plugin_permissions(entry)}
    if level == "high":
        if entry.get("execution_mode") == "in_process":
            return "执行模式为 in_process（进程内运行）"
        hit = sorted(permissions & _HIGH_RISK_PERMISSIONS)
        return "请求了高权限：" + "、".join(hit)
    if level == "medium":
        return "请求了需授权权限：" + "、".join(sorted(permissions & _MEDIUM_RISK_PERMISSIONS))
    if level == "unknown":
        return "目录中的权限或运行模式声明不完整或无法识别，请核对插件清单。"
    return "已声明的插件权限未命中较高风险等级；这不代表整个项目离线运行。"


def _usage_badge(entry: dict, kind: str) -> str:
    if kind == "template":
        return '<span class="b b-risk">运行时网络待核对</span>'
    if kind == "component":
        return '<span class="b b-risk">纯数据配方</span>'
    level, label = _permission_risk(entry)
    return f'<span class="b b-risk b-risk-{level}">{_esc(label)}</span>'


def _file_reference(entry: dict, field: str) -> str:
    value = entry.get(field)
    return value.strip() if isinstance(value, str) else ""


def _reviewed(entry: dict) -> bool:
    """M5 已审核徽章认目录中的复签文件引用；缺少引用不代表文件不存在。"""
    return bool(_file_reference(entry, "maintainer_package_signature_file"))


def _official(entry: dict, official: set[str]) -> bool:
    publisher = str(entry.get("publisher") or "").strip().casefold()
    return bool(publisher) and publisher in official


def _badges(entry: dict, official: set[str], *, kind: str = "") -> str:
    """徽章（M5：官方＝作者身份、已审核＝流程状态、高权限＝权限风险，组件额外标注只托管配方声明）。"""
    badges = []
    if kind == "component":
        badges.append(f'<span class="b b-recipe">{_esc(_COMPONENT_BADGE_TEXT)}</span>')
    if _official(entry, official):
        badges.append('<span class="b b-official">官方</span>')
    if _reviewed(entry):
        badges.append('<span class="b b-reviewed">已审核</span>')
    if kind not in ("template", "component") and _permission_risk(entry)[0] == "high":
        badges.append('<span class="b b-high">高权限</span>')
    benchmark_badge = entry.get("_verified_benchmark_badge")
    if isinstance(benchmark_badge, str) and benchmark_badge:
        badges.append(benchmark_badge)
    publisher = str(entry.get("publisher") or "")
    badges.append(f'<span class="b b-pub">{_esc(publisher or "—")}</span>')
    return " ".join(badges)


# --------------------------------------------------------------------- 极简 Markdown 渲染

_FENCE_RE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
_TABLE_SEP_RE = re.compile(r"^[\s:-]*-[\s:|-]*$")
_LINK_INLINE_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_SAFE_URL_RE = re.compile(r"^(?:https?://|mailto:)", re.IGNORECASE)


def _md_inline(text: str) -> str:
    """行内格式：**粗** / *斜* / `代码` / [文字](链接)。输入必须是**已转义**文本。

    投稿说明中的 HTTP(S)/mailto 出处只显示标签和地址，不生成可点击的外链。
    其余格式原样保留；仓内导航由页面生成器另行构造。图片一律不渲染。
    """
    out = _LINK_INLINE_RE.sub(
        lambda m: (
            f"{m.group(1)}（{m.group(2)}）"
            if _SAFE_URL_RE.match(m.group(2))
            else m.group(0)
        ),
        text,
    )
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", out)
    return out


def _is_block_start(lines: list[str], index: int) -> bool:
    stripped = lines[index].strip()
    if _FENCE_RE.match(stripped) or re.match(r"^#{1,6}\s", stripped) or re.match(r"^[-*+]\s", stripped):
        return True
    if re.match(r"^\d+\.\s", stripped) or stripped.startswith("&gt;") or stripped in {"---", "***", "___"}:
        return True
    if stripped.startswith("|") and index + 1 < len(lines):
        return bool(_TABLE_SEP_RE.match(lines[index + 1].strip().lstrip("|")))
    return False


def markdown_to_html(source: str) -> str:
    """把 listing.md 渲染成受限 HTML（**转义优先**，只认白名单构造）。

    支持：标题（降一级，避免与页面 h1 冲突）、段落、有序/无序列表、代码围栏、
    表格、引用、分隔线、行内代码/粗斜体/链接。段落内换行**保留为 `<br>`**
    （投稿文档多为手写排版，硬换行是作者意图，不按 CommonMark 折成一行）。
    """
    lines = _esc(source or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()

        fence = _FENCE_RE.match(stripped)
        if fence:
            i += 1
            body: list[str] = []
            while i < len(lines) and not _FENCE_RE.match(lines[i].strip()):
                body.append(lines[i])
                i += 1
            i += 1  # 吃掉收尾围栏（缺失时越界即结束）
            lang = f' data-lang="{fence.group(1)}"' if fence.group(1) else ""
            out.append(f'<pre class="code"{lang}><code>{chr(10).join(body)}</code></pre>')
            continue

        if not stripped:
            i += 1
            continue

        if re.match(r"^#{1,6}\s", stripped):
            level = min(len(stripped) - len(stripped.lstrip("#")) + 1, 6)
            out.append(f"<h{level}>{_md_inline(stripped[level - 1:].strip())}</h{level}>")
            i += 1
            continue

        if stripped in {"---", "***", "___"}:
            out.append("<hr>")
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip().lstrip("|")):
            header = [cell.strip() for cell in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([cell.strip() for cell in lines[i].strip().strip("|").split("|")])
                i += 1
            head_html = "".join(f"<th>{_md_inline(cell)}</th>" for cell in header)
            body_html = "".join(
                "<tr>" + "".join(f"<td>{_md_inline(cell)}</td>" for cell in row) + "</tr>" for row in rows
            )
            out.append(
                f'<div class="table-wrap"><table><thead><tr>{head_html}</tr></thead>'
                f"<tbody>{body_html}</tbody></table></div>"
            )
            continue

        if re.match(r"^[-*+]\s", stripped):
            items: list[str] = []
            while i < len(lines) and re.match(r"^[-*+]\s", lines[i].strip()):
                items.append(_md_inline(lines[i].strip()[2:].strip()))
                i += 1
            out.append("<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>")
            continue

        if re.match(r"^\d+\.\s", stripped):
            ordered: list[str] = []
            while i < len(lines) and re.match(r"^\d+\.\s", lines[i].strip()):
                ordered.append(_md_inline(re.sub(r"^\d+\.\s", "", lines[i].strip())))
                i += 1
            out.append("<ol>" + "".join(f"<li>{item}</li>" for item in ordered) + "</ol>")
            continue

        if stripped.startswith("&gt;"):
            quoted: list[str] = []
            while i < len(lines) and lines[i].strip().startswith("&gt;"):
                quoted.append(_md_inline(lines[i].strip()[4:].strip()))
                i += 1
            out.append("<blockquote>" + "<br>".join(quoted) + "</blockquote>")
            continue

        paragraph: list[str] = []
        while i < len(lines) and lines[i].strip() and not _is_block_start(lines, i):
            paragraph.append(_md_inline(lines[i].strip()))
            i += 1
        out.append("<p>" + "<br>".join(paragraph) + "</p>")
    return "\n".join(out)


# ---------------------------------------------------------------------------- 页面骨架

def _inline_logo(assets_root: Path) -> str:
    """内联品牌字标（浅/深两版，随 prefers-color-scheme 或 data-theme 切换），保持零外部请求。"""
    variants = []
    for cls, filename in (("wm-light", "omnicrawler-wordmark.svg"), ("wm-dark", "omnicrawler-wordmark-dark.svg")):
        path = assets_root / _LOGO_DIR / filename
        if not path.is_file():
            continue
        svg = path.read_text(encoding="utf-8")
        svg = re.sub(r"<title\b[^>]*>.*?</title>", "", svg, flags=re.DOTALL)
        svg = re.sub(r"<desc\b[^>]*>.*?</desc>", "", svg, flags=re.DOTALL)
        # 去掉 role/aria-*/id：字标是装饰性的（标题已给出页面名），且两份内联会撞 id
        svg = re.sub(r'\s(?:role|aria-labelledby|aria-describedby|id)="[^"]*"', "", svg)
        svg = svg.replace("<svg ", f'<svg class="{cls}" aria-hidden="true" focusable="false" ', 1)
        variants.append(svg.strip())
    if not variants:
        return ""
    return '<div class="logo" aria-hidden="true">' + "".join(variants) + "</div>"


def _rel_prefix(path: str) -> str:
    """页面深度对应的相对前缀（详情页落在子目录里时才能链对同级页面）。"""
    return "../" * path.count("/")


def _site_root(repo: str, site_url: str | None = None) -> str:
    """站点根 URL。Pages 的 host 恒为小写（`<owner>.github.io`），仓库名保留原样。"""
    if site_url:
        return site_url if site_url.endswith("/") else site_url + "/"
    owner, _, name = repo.partition("/")
    return f"https://{owner.lower()}.github.io/{name}/"


def _head_snippet(web_assets: Path | None, rel: str, site_root_url: str) -> str:
    """把主仓 head 片段里的根绝对路径按当前页面深度重写成可用链接。"""
    if not web_assets:
        return ""
    raw = (web_assets / _WEB_SNIPPET).read_text(encoding="utf-8")

    def repl(match: re.Match) -> str:
        attr, value = match.group(1), match.group(2)
        if value == "/og-image.png":  # og:image 必须是绝对 URL，社交平台不解析相对路径
            return f'{attr}="{site_root_url}og-image.png"'
        return f'{attr}="{rel}{value.lstrip("/")}"'

    return re.sub(r'(href|content|src)="(/[^"]*)"', repl, raw).strip()


def _shell(
    *,
    path: str,
    title: str,
    description: str,
    body: str,
    logo: str,
    repo: str,
    web_assets: Path | None,
    site_root_url: str,
    page_js: str = "",
) -> str:
    rel = _rel_prefix(path)
    snippet = _head_snippet(web_assets, rel, site_root_url)
    idx_cur = ' aria-current="page"' if path == _INDEX else ""
    list_cur = ' aria-current="page"' if path == _LIST else ""
    nav = (
        f'<nav class="site-nav"><a class="nav-link" href="{rel}{_INDEX}"{idx_cur}>首页</a>'
        f'<a class="nav-link" href="{rel}{_LIST}"{list_cur}>全部条目</a>'
        '<button type="button" class="theme-btn" id="theme-toggle"'
        ' aria-label="切换配色主题（跟随系统、浅色或深色）">主题：跟随系统</button></nav>'
    )
    combined_js = (_JS_THEME.strip() + "\n" + page_js.strip()).strip()
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="generator" content="tools/generate_discovery_page.py">
<title>{_esc(title)}</title>
<meta name="description" content="{_esc(description)}">
<meta property="og:title" content="{_esc(title)}">
<meta property="og:description" content="{_esc(description)}">
<meta property="og:type" content="website">
{snippet}
<style>{_CSS}</style>
</head>
<body>
<a class="skip" href="#main">跳到正文</a>
<header class="site-head">
<div class="head-inner">
<a class="brand" href="{rel}{_INDEX}">{logo}</a>
{nav}
</div>
</header>
<div class="wrap">
<main id="main">
{body}
</main>
<footer>
<p class="note">许可：仓库根元数据与目录为 CC0-1.0，<code>tools/</code> 为 MIT，各插件、模板与组件配方以条目或上游 SPDX 声明为准。</p>
<p class="note">信任模型：创作者签名只证明包来自某把创作者密钥，维护者复签只证明市场审核过这些固定字节；组件分支只托管配方声明、字节从上游拉取并校验哈希——均不能证明第三方服务永远安全、合法或可用。</p>
<p class="note">{_repo_link(repo, "README.md", "市场仓库说明")} · {_repo_link(repo, "CATALOG_SCHEMA.md", "目录字段规范")} · {_repo_link(repo, "catalog.json", "catalog.json")} · {_repo_link(repo, _SIG_NAME, _SIG_NAME)}</p>
<p class="note">本页由脚本从已签名的市场目录生成；安装与最终验签在 OmniCrawler 客户端完成。</p>
</footer>
</div>
<script>{combined_js}</script>
</body>
</html>
"""


# ------------------------------------------------------------------------------ 列表卡片与胶囊栏

#: 仓库根（`tools/discovery/_pages.py` → discovery → tools → 仓库根）。
#: 列表页卡片摘要兜底要读 listing.md，判据与详情页同一来源。
_REGISTRY_ROOT = Path(__file__).resolve().parents[2]


def _default_listing_reader(path: str):
    """按仓库相对路径取 listing.md（默认读取器；调用方可注入文本用于测试）。"""
    return _REGISTRY_ROOT / str(path)


def _tag_filter_bar(tag_stats: list[tuple[str, str, int]]) -> str:
    """渲染列表页可点击标签胶囊筛选栏（含「全部标签」重置胶囊与卡片外标签兜底位）。"""
    chips = [
        '<button type="button" class="tag-chip is-active" data-tag-chip=""'
        ' data-tag-label="全部标签" aria-pressed="true">全部标签</button>'
    ]
    for key, label, count in tag_stats:
        chips.append(
            f'<button type="button" class="tag-chip" data-tag-chip="{_esc(key)}"'
            f' data-tag-label="{_esc(label)}" aria-pressed="false">'
            f'{_esc(label)}<span class="tag-chip-num">{count}</span></button>'
        )
    chips.append(
        '<button type="button" class="tag-chip" id="active-custom-tag"'
        ' data-tag-chip="" aria-pressed="false" hidden></button>'
    )
    return (
        '<div class="tag-bar" id="tag-filters" role="group" aria-label="按标签胶囊筛选">'
        '<span class="tag-bar-label">标签筛选（保留其他条件时的匹配数）</span>'
        + "".join(chips)
        + "</div>"
    )


def _component_provides(entry: dict) -> list[str]:
    """Only `provides` declares provider IDs; engine names and plugin requirements do not."""
    raw = entry.get("provides")
    if not isinstance(raw, list):
        return []
    return [cap.strip() for cap in raw if isinstance(cap, str) and cap.strip()]


def _component_engine_label(entry: dict) -> str:
    """Use a signed OCR capability when the recipe uses the generic adapter."""
    spec = entry.get("entry")
    engine = str(spec.get("engine") or "") if isinstance(spec, dict) else ""
    if engine != "generic":
        return engine
    names = {
        capability.removeprefix("ocr.")
        for capability in _component_provides(entry)
        if capability in {"ocr.doctr", "ocr.easyocr", "ocr.rapidocr"}
    }
    return names.pop() if len(names) == 1 else engine


def _core_check(core: str, rel: str) -> str:
    """Only compare the user's stated *release* version against the catalog's core range."""
    try:
        limits = parse_compatible_core(core)
    except ValueError:
        return '<p class="note">宿主版本要求未知或无法解析，请在客户端核对；仍可浏览本页。</p>'
    if any(ver and ver.pre for ver in (limits.lower, limits.upper)):
        return '<p class="note">宿主版本要求含预发布版本，请在客户端核对；仍可浏览本页。</p>'
    bounds = [
        str(limits.lower) if limits.lower else None, limits.lower_exclusive,
        str(limits.upper) if limits.upper else None, limits.upper_inclusive,
    ]
    return (
        f'<p>此版本要求 OmniCrawler <code>{_esc(core)}</code>。不满足时仍可浏览，但不能在该宿主版本上安装。</p>'
        f'<div id="core-check" hidden data-bounds="{_esc(json.dumps(bounds))}" data-catalog="{rel}{_LIST}">'
        '<label for="core-version">核对我的 OmniCrawler 正式版</label> '
        '<input id="core-version" type="text" maxlength="128" placeholder="例如 1.3.1" '
        'autocomplete="off" spellcheck="false" aria-describedby="core-check-note">'
        '<p id="core-check-note" class="note">手动输入即可核对，不读取本机信息，也不发送版本号。'
        '选择记住后，可在本标签页的其他条目复用。</p>'
        '<button id="core-remember" type="button" disabled>在本标签页记住版本</button> '
        '<button id="core-clear" type="button">清除版本</button>'
        '<span id="core-memory-status" role="status"></span>'
        '<p id="core-check-result" role="status" aria-live="polite"></p></div>'
    )


def _card(
    entry: dict,
    *,
    kind: str,
    official: set[str],
    order: int,
    listing_markdown: str | None = None,
    filter_tags: list[str] | None = None,
) -> str:
    id_ = str(entry.get("id") or "")
    name = str(entry.get("name") or id_)
    version = str(entry.get("version") or "")
    category = _entry_category(entry, kind)
    summary = str(entry.get("summary") or "")
    updated = str(entry.get("updated_at") or "")
    license_ = str(entry.get("license") or "")
    core = str(entry.get("compatible_core") or "")
    tags = _entry_tags(entry, kind)
    types = [str(item) for item in (entry.get("plugin_types") or [])]
    kind_label = _KIND_LABELS.get(kind, "条目")
    tag_keys = [item.casefold() for item in (tags if filter_tags is None else filter_tags)]
    tags_attr = _esc(json.dumps(tag_keys, ensure_ascii=False))
    platform_attr = ""

    if kind == "component":
        platforms = [str(p) for p in (entry.get("platforms") or [])]
        platform_keys = [item.strip().casefold() for item in platforms if item.strip()]
        platform_attr = f' data-platforms="{_esc(json.dumps(platform_keys, ensure_ascii=False))}"'
        architectures = [str(a) for a in (entry.get("architectures") or [])]
        engine = _component_engine_label(entry)
        size_text = _format_bytes(entry.get("declared_total_bytes"))
        # ★ 摘要不再拿协议/引擎拼占位句：catalog 生成期已从 listing.md 派生 summary。
        #   这里只兜底到 listing.md 的 H1 —— 宁可退到标题，也不把配方声明当文案。
        #   协议与引擎属配方声明，只保留在详情页「配方声明」面板。
        if not summary:
            summary = listing_title(listing_markdown or "")
        # ★ 引擎只在 OCR 域显示：36 个组件里 31 个的 engine 恒为 `generic`，
        #   展示它等于给每张卡片加一个恒同的无信息字段。
        provides = _component_provides(entry)
        is_ocr = entry.get("kind") != "data" and any(item.startswith("ocr.") for item in provides)
        meta_bits = [
            f'<span class="k">{_esc(category or "—")}</span>',
            f'<span class="k">{_COMPONENT_BYTES_LABEL} {_esc(size_text or "未提供")}</span>',
            f'<span class="k">{_esc(license_ or "上游许可")}</span>',
        ]
        if is_ocr and engine:
            meta_bits.append(f'<span class="k">引擎 {_esc(engine)}</span>')
        if provides:
            meta_bits.append(f'<span class="k">提供的能力 ID：{_chips(provides, "chip", "cap")}</span>')
        if updated:
            meta_bits.append(f'<span class="k">更新 {_esc(updated)}</span>')
        chip_html = " ".join(
            part
            for part in (
                _tag_buttons(platforms, platform=True),
                _chips(_component_platform_pairs(entry) or architectures, "chip", "arch"),
                _chips([engine] if (is_ocr and engine) else [], "chip", "type"),
                _tag_buttons(tags),
            )
            if part
        )
        search_attr = _search_blob(
            id_, name, summary, str(entry.get("publisher") or ""),
            category, tags, platforms, architectures, engine, provides, "component", "组件", "recipe",
        )
    else:
        perms = _plugin_permissions(entry) if kind == "plugin" else []
        meta_bits = [
            f'<span class="k">{_esc(category or "—")}</span>',
            f'<span class="k">需要 OmniCrawler {_esc(core or "（版本要求未知）")}</span>',
            f'<span class="k">{_esc(license_ or "—")}</span>',
        ]
        if kind == "plugin" and perms:
            meta_bits.append(f'<span class="k">权限 {len(perms)} 项</span>')
        meta_bits.append(f'<span class="k">更新 {_esc(updated or "—")}</span>')
        chip_html = " ".join(
            part
            for part in (_tag_buttons(tags), _chips(types, "chip", "type"))
            if part
        )
        search_attr = _search_blob(id_, name, summary, str(entry.get("publisher") or ""), category, tags, types)

    tags_block = f'<p class="tags">{chip_html}</p>' if chip_html.strip() else ""
    return (
        f'<article class="card" data-kind="{_esc(kind)}" data-name="{_esc(name)}"'
        f' data-category="{_esc(category)}" data-tags="{tags_attr}"{platform_attr}'
        f' data-version="{_esc(version)}" data-updated="{_esc(updated)}" data-order="{order}"'
        f' data-search="{search_attr}">'
        '<div class="card-head">'
        f'<h3><a href="{_esc(id_)}.html">{_esc(name)}</a></h3>'
        f'<span class="ver" title="版本">v{_esc(version)}</span>'
        "</div>"
        f'<p class="card-id"><span class="kind-pill kind-{_esc(kind)}">{_esc(kind_label)}</span>'
        f"<code>{_esc(id_)}</code></p>"
        f'<p class="badges">{_badges(entry, official, kind=kind)} {_usage_badge(entry, kind)}</p>'
        f'<p class="summary">{_esc(summary)}</p>'
        f"{tags_block}"
        f'<p class="meta">{"".join(meta_bits)}</p>'
        "</article>"
    )


# ------------------------------------------------------------------------------ 三种页面

def _index_page(
    catalog: dict,
    *,
    repo: str,
    official: set[str],
    logo: str,
    web_assets: Path | None,
    site_root_url: str,
    catalog_sha256: str,
    signature_sha256: str,
) -> str:
    plugins = sorted(catalog.get("plugins") or [], key=lambda e: str(e.get("id")))
    templates = sorted(catalog.get("templates") or [], key=lambda e: str(e.get("id")))
    components = sorted(catalog.get("components") or [], key=lambda e: str(e.get("id")))
    tagged_entries: list[tuple[str, dict]] = (
        [("plugin", e) for e in plugins]
        + [("template", e) for e in templates]
        + [("component", e) for e in components]
    )
    entries = [e for _k, e in tagged_entries]
    reviewed = sum(1 for entry in entries if _reviewed(entry))
    high_risk = sum(1 for entry in plugins if _permission_risk(entry)[0] == "high")
    latest = sorted(tagged_entries, key=lambda pair: str(pair[1].get("updated_at") or ""), reverse=True)[:6]
    certified = sorted(
        [(k, entry) for k, entry in tagged_entries if _official(entry, official) and _reviewed(entry)],
        key=lambda pair: str(pair[1].get("updated_at") or ""),
        reverse=True,
    )[:6]
    home_tags = _collect_catalog_tags(tagged_entries, limit=_HOME_TAG_LIMIT)

    def _category_links(entries_: list[dict], kind_key: str, label: str) -> str:
        counts: dict[str, int] = {}
        for entry in entries_:
            category = _entry_category(entry, kind_key)
            counts[category] = counts.get(category, 0) + 1
        items = "".join(
            (
                f'<li><a href="{_LIST}?kind={_esc(kind_key)}'
                f'{"&amp;cat=" + _esc(urllib.parse.quote(category, safe="")) if category else ""}">'
                f'{_esc(category or "—")}'
                f'<span class="count">{count}</span></a></li>'
            )
            for category, count in sorted(counts.items())
        )
        return f'<h3>{_esc(label)}</h3><ul class="cat-list">{items}</ul>' if items else ""

    def _home_tag_links(stats: list[tuple[str, str, int]]) -> str:
        if not stats:
            return ""
        links = "".join(
            f'<a class="home-tag-link" href="{_LIST}?tag={_esc(urllib.parse.quote(key, safe=""))}">'
            f'{_esc(label)}<span class="tag-chip-num">{count}</span></a>'
            for key, label, count in stats
        )
        return f'<h3>热门标签</h3><div class="home-tags">{links}</div>'

    def _mini_cards(pairs: list[tuple[str, dict]], list_kind: str) -> str:
        items_html: list[str] = []
        for entry_kind, entry in pairs:
            summary_text = str(entry.get("summary") or "").strip()
            summary_html = f'<span class="mini-summary">{_esc(summary_text)}</span>' if summary_text else ""
            items_html.append(
                f'<li><a href="{_esc(str(entry.get("id")))}.html">'
                f'<span class="mini-name">{_esc(entry.get("name") or entry.get("id"))}</span>'
                f'<span class="mini-meta">v{_esc(entry.get("version"))}'
                f'{" · " + _esc(entry.get("updated_at")) if entry.get("updated_at") else ""}</span>'
                f"{summary_html}"
                f'<span class="mini-badges">{_badges(entry, official, kind=entry_kind)}</span></a></li>'
            )
        return f'<ul class="mini-list" data-kind="{list_kind}">{"".join(items_html)}</ul>'

    officials = "、".join(str(x) for x in catalog.get("official_publishers") or []) or "—"
    verify_rows = [
        ("catalog.json", f'<code class="hash">{_esc(catalog_sha256)}</code>' if catalog_sha256 else ""),
        (_SIG_NAME, f'<code class="hash">{_esc(signature_sha256)}</code>' if signature_sha256 else ""),
        ("信任根", f'<code>{_esc(catalog.get("trust_public_key_ref"))}</code>'),
        ("目录序列号", f'<code>{_esc(catalog.get("sequence"))}</code>'),
        ("生成时间", f'<code>{_esc(catalog.get("generated_at"))}</code>'),
        ("官方认证作者", _esc(officials)),
    ]

    tombstones = [item for item in (catalog.get("tombstones") or []) if isinstance(item, dict)]
    tomb_html = ""
    if tombstones:
        rows = "".join(
            f'<li><code>{_esc(item.get("id"))}</code><span class="k">{_esc(item.get("removed_at") or "")}</span>'
            f'<span class="why">{_esc(item.get("reason") or "")}</span></li>'
            for item in tombstones
        )
        tomb_html = (
            f'<section class="panel tomb"><h2>已下架（{len(tombstones)}）</h2>'
            f'<ul class="tomb-list">{rows}</ul></section>'
        )

    comp_home_html = ""
    if components:
        comp_home_html = (
            '<section class="panel"><h2>组件配方声明'
            f'<span class="hint">{_esc(_COMPONENT_BADGE_TEXT)}</span></h2>'
            f'{_mini_cards([("component", c) for c in components[:6]], "component")}'
            "</section>"
        )

    body = f"""
<section class="hero">
<p class="eyebrow">ED25519 FAIL-CLOSED REGISTRY · ZERO EXTERNAL SUBRESOURCES</p>
<h1>OmniCrawler 市场</h1>
<p class="lede">本页由市场目录在构建时生成：目录经维护者 Ed25519 签名，<strong>验签先于渲染且 fail-closed</strong>——验签失败则本页永不产出。涵盖插件、模板与组件配方声明；安装与最终验签在 OmniCrawler 客户端完成，这里只作展示。</p>
<dl class="stats">
<div><dt>插件</dt><dd>{len(plugins)}</dd></div>
<div><dt>模板</dt><dd>{len(templates)}</dd></div>
<div><dt>组件</dt><dd>{len(components)}</dd></div>
<div><dt>官方作者条目</dt><dd>{sum(1 for e in entries if _official(e, official))}</dd></div>
<div><dt>维护者已复签</dt><dd>{reviewed}</dd></div>
<div><dt>高权限插件</dt><dd>{high_risk}</dd></div>
<div><dt>目录序列</dt><dd>{_esc(catalog.get("sequence"))}</dd></div>
</dl>
<p class="cta"><a class="btn" href="{_LIST}">浏览全部 {len(entries)} 个条目</a>
<a class="btn btn-ghost" href="{_LIST}?kind=plugin">只看插件</a>
<a class="btn btn-ghost" href="{_LIST}?kind=template">只看模板</a>
<a class="btn btn-ghost" href="{_LIST}?kind=component">只看组件</a></p>
</section>

<section class="panel">
<h2>本页如何生成</h2>
<p class="note"><code>catalog.json</code> 必须被 <code>{_esc(_SIG_NAME)}</code> 覆盖（算法 ed25519），验签在渲染之前进行且 fail-closed——验签失败则本页不产出。组件分支只托管配方声明（<code>recipe.json</code>），构件字节由客户端从上游拉取并逐项核对 SHA-256。★ 安装与最终验签在 OmniCrawler 客户端完成，本页只作展示，不提供安装动作、也不给出验签结论。</p>
<details><summary>本页渲染所依据的字节（SHA-256）与目录元数据</summary>
{_facts(verify_rows)}
</details>
</section>

<section class="grid-2">
<section class="panel"><h2>分类入口</h2>
{_category_links(plugins, "plugin", "插件类别")}
{_category_links(templates, "template", "模板类别")}
{_category_links(components, "component", "组件类别")}
{_home_tag_links(home_tags)}
</section>
<section class="panel"><h2>最近更新</h2>
{_mini_cards(latest, "mixed")}
</section>
</section>

<section class="panel"><h2>官方作者 ∧ 维护者已复签<span class="hint">按更新时间取前 6（判据全部来自已签名目录，不含任何人工排序）</span></h2>
{_mini_cards(certified, "certified")}
</section>
{comp_home_html}
{tomb_html}
"""
    return _shell(
        path=_INDEX,
        title="OmniCrawler 插件、模板与组件市场",
        description="OmniCrawler 插件、模板与组件市场：由已签名的市场目录在构建时生成，验签 fail-closed。",
        body=body,
        logo=logo,
        repo=repo,
        web_assets=web_assets,
        site_root_url=site_root_url,
        page_js=_JS_LIST,
    )


def _list_page(
    catalog: dict,
    *,
    repo: str,
    official: set[str],
    logo: str,
    web_assets: Path | None,
    site_root_url: str,
    listing_reader=None,
) -> str:
    reader = listing_reader or _default_listing_reader
    plugins = sorted(catalog.get("plugins") or [], key=lambda e: str(e.get("id")))
    templates = sorted(catalog.get("templates") or [], key=lambda e: str(e.get("id")))
    components = sorted(catalog.get("components") or [], key=lambda e: str(e.get("id")))
    total = len(plugins) + len(templates) + len(components)
    tagged_entries: list[tuple[str, dict]] = (
        [("plugin", e) for e in plugins]
        + [("template", e) for e in templates]
        + [("component", e) for e in components]
    )
    tag_sets = _catalog_tag_sets(tagged_entries)
    tag_bar_html = _tag_filter_bar(_tag_counts(tag_sets, _TAG_CHIP_LIMIT))

    def _listing_for(entry: dict) -> str | None:
        """组件卡片摘要兜底要用的 listing.md 文本（无声明/读不到即 None）。"""
        rel = str(entry.get("description_file") or "")
        if not rel:
            return None
        source = reader(rel)
        if isinstance(source, Path):
            return source.read_text(encoding="utf-8") if source.is_file() else None
        return source  # 直接喂入文本（测试 / 其他来源）

    cards: dict[str, list[str]] = {"plugin": [], "template": [], "component": []}
    for index, ((kind_key, entry), filter_tags) in enumerate(zip(tagged_entries, tag_sets, strict=True)):
        cards[kind_key].append(
            _card(
                entry, kind=kind_key, official=official, order=index, filter_tags=filter_tags,
                listing_markdown=_listing_for(entry) if kind_key == "component" and not entry.get("summary") else None,
            )
        )
    platform_labels: dict[str, str] = {}
    for entry in components:
        for value in entry.get("platforms") or []:
            label = str(value).strip()
            if label:
                platform_labels.setdefault(label.casefold(), label)
    platform_field = ""
    if platform_labels:
        options = "".join(
            f'<option value="{_esc(key)}">{_esc(label)}</option>' for key, label in sorted(platform_labels.items())
        )
        platform_field = (
            '<label class="field"><span class="lbl">组件平台</span>'
            '<select id="platform" aria-label="按组件声明的支持平台筛选">'
            '<option value="">不限平台</option>' + options + '</select></label>'
        )

    categories = {
        kind: {_entry_category(entry, kind) for entry in entries} - {""}
        for kind, entries in (("plugin", plugins), ("template", templates), ("component", components))
    }
    # A label can occur in several branches (e.g. export). Keep those choices distinct,
    # and let visitors explicitly request the old, cross-branch result as well.
    occurrences = Counter(category for values in categories.values() for category in values)
    shared = {category for category, count in occurrences.items() if count > 1}
    category_groups = ""
    for kind_key, values in (("all", shared), *categories.items()):
        if values:
            label = "跨分支类别" if kind_key == "all" else _KIND_LABELS[kind_key] + "类别"
            options = "".join(
                f'<option value="{kind_key}:{_esc(item)}" data-scope="{kind_key}"'
                f' data-category="{_esc(item)}">{_esc(item)}</option>' for item in sorted(values)
            )
            category_groups += f'<optgroup label="{label}">{options}</optgroup>'

    capability_hint = "也可粘贴组件能力 ID 查找对应配方。" if any(_component_provides(e) for e in components) else ""
    body = f"""
<header class="list-hero">
<div>
<p class="eyebrow">CATALOG EXPLORER · PLUGINS · TEMPLATES · RECIPES</p>
<h1 class="page-title">全部条目 <span class="count">{total}</span></h1>
<p class="lede">按 <kbd>/</kbd> 搜索。选择类别会同步切换范围，还可以按标签缩小结果。{capability_hint}{"要找适合自己平台的组件，可选「组件平台」或点击组件卡片上的平台名。" if platform_field else ""}点开条目查看权限、版本和信任信息。</p>
</div>
<div class="seg-tabs" role="tablist" aria-label="按市场分支快速切换">
<button type="button" class="seg-tab is-active" role="tab" aria-selected="true" data-kind-tab="all">全部 <span class="seg-num">{total}</span></button>
<button type="button" class="seg-tab" role="tab" aria-selected="false" data-kind-tab="plugin">插件 <span class="seg-num">{len(plugins)}</span></button>
<button type="button" class="seg-tab" role="tab" aria-selected="false" data-kind-tab="template">模板 <span class="seg-num">{len(templates)}</span></button>
<button type="button" class="seg-tab" role="tab" aria-selected="false" data-kind-tab="component">组件 <span class="seg-num">{len(components)}</span></button>
</div>
</header>
<form class="toolbar" role="search" onsubmit="return false">
<label class="field field-search"><span class="lbl">搜索</span>
<span class="search-wrap"><input id="q" type="search" aria-label="搜索市场条目" placeholder="按 / 搜索名称、标签、ID…" autocomplete="off"><kbd class="search-kbd" aria-hidden="true">/</kbd></span></label>
<button type="button" class="btn-jump" id="jump-result" aria-describedby="live" hidden>跳到首条结果</button>
<label class="field"><span class="lbl">范围</span>
<select id="kind" aria-label="按市场分支筛选"><option value="all">全部</option><option value="plugin">仅插件</option><option value="template">仅模板</option><option value="component">仅组件</option></select></label>
{platform_field}
<label class="field"><span class="lbl">类别</span>
<select id="cat" aria-label="按条目类别及其所属分支筛选"><option value="all">全部类别</option>{category_groups}</select></label>
<label class="field"><span class="lbl">排序</span>
<select id="sort" aria-label="排序方式"><option value="order">默认排序</option><option value="name">名称 A→Z</option><option value="category">类别排序</option><option value="updated">最近更新</option><option value="version">版本最高</option></select></label>
<button type="button" class="btn-reset" id="reset-filters" hidden>重置筛选</button>
<p class="live" id="live" role="status" aria-live="polite">共 {total} 个条目</p>
</form>
{tag_bar_html}
<section class="group" data-kind="plugin" id="plugins">
<h2>插件 <span class="count">{len(plugins)}</span></h2>
<div class="grid">{"".join(cards["plugin"])}</div>
</section>
<section class="group" data-kind="template" id="templates">
<h2>模板 <span class="count">{len(templates)}</span></h2>
<div class="grid">{"".join(cards["template"])}</div>
</section>
<section class="group" data-kind="component" id="components">
<h2>组件 <span class="count">{len(components)}</span></h2>
<div class="grid">{"".join(cards["component"])}</div>
</section>
<p class="nomatch" id="nomatch" hidden>没有匹配的条目，试着换个关键词、切换标签或点击「重置筛选」。</p>
"""
    return _shell(
        path=_LIST,
        title="全部条目 — OmniCrawler 插件、模板与组件市场",
        description=(
            f"OmniCrawler 市场全部条目（插件 {len(plugins)} · 模板 {len(templates)} · 组件 {len(components)}），"
            "含信任徽章、配方声明与权限风险分级。"
        ),
        body=body,
        logo=logo,
        repo=repo,
        web_assets=web_assets,
        site_root_url=site_root_url,
        page_js=_JS_LIST,
    )


def _package_trust_rows(entry: dict, *, official: set[str], repo: str) -> list[tuple[str, str]]:
    """只展示目录实际索引的文件，区分创作者单文件签名、整包签名和维护者复签。"""
    review = (
        "目录已列出复签文件（已审核）" if _reviewed(entry)
        else "目录未列出复签文件，不能据此判断是否已复签。"
    )
    rows = [
        ("官方认证作者", "是" if _official(entry, official) else "否"),
        ("维护者复签", review),
    ]
    for label, field, link_label in (
        ("包清单", "package_manifest_file", "查看包清单"),
        ("创作者包签名", "creator_package_signature_file", "查看创作者包签名"),
        ("维护者包签名", "maintainer_package_signature_file", "查看维护者包签名"),
        ("创作者单文件签名（兼容）", "creator_signature_file", "查看单文件签名"),
        ("创作者身份", "creator_identity_file", "查看创作者身份文件"),
    ):
        path = _file_reference(entry, field)
        if path:
            rows.append((label, _repo_link(repo, path, link_label)))
    return rows


def _component_platform_pairs(entry: dict) -> list[str]:
    matrix = entry.get("platform_matrix") or entry.get("platform_architectures")
    if not isinstance(matrix, dict) or not matrix:
        return []
    # A sparse platform_architectures map overrides only its named platforms.
    return [f"{platform} / {arch}" for platform in entry.get("platforms", [])
            for arches in [matrix.get(platform, [] if entry.get("platform_matrix") else entry.get("architectures", []))]
            if isinstance(arches, (list, dict)) for arch in arches]


def _component_sections(entry: dict, *, repo: str, doc_path: str) -> tuple[str, str, list[tuple[str, str]]]:
    """渲染组件专属的（安装指引面板、配方与上游构件面板、信任事实行）。"""
    recipe_file = str(entry.get("recipe_file") or "")
    recipe_digest = str(entry.get("recipe_digest") or "")
    platforms = [str(p) for p in (entry.get("platforms") or [])]
    architectures = [str(a) for a in (entry.get("architectures") or [])]
    python_abi = entry.get("python_abi")
    abi_labels = [abi for abi in python_abi if isinstance(abi, str) and abi.strip()] if isinstance(python_abi, list) else []
    entry_spec = entry.get("entry") if isinstance(entry.get("entry"), dict) else {}
    entry_engine = _component_engine_label(entry)
    entry_protocol = str(entry_spec.get("protocol") or "")
    entry_path = str(entry_spec.get("path") or "")
    size_text = _format_bytes(entry.get("declared_total_bytes"))
    license_ = str(entry.get("license") or "")

    links = " · ".join(
        link
        for link in (
            _repo_link(repo, recipe_file, "该组件的配方文件 (recipe.json)"),
            _repo_link(repo, doc_path, "说明文档源文件"),
        )
        if link
    )
    install_panel = f"""<section class="panel">
<h2>安装指引（配方拉取）</h2>
<p>要查看本机适用的构件及其声明大小，在本地配方文件所在目录运行 <code>omnicrawler components inspect-recipe --recipe ./recipe.json</code>。预览会按本机平台、架构和 Python ABI 核对配方，不下载构件。目录页的「组件平台」只按平台筛选，不代表已通过本机兼容性检查。</p>
<p>确认需要后，请在客户端组件市场按 ID 安装。客户端先核对已签名目录中的配方摘要，再拉取适用构件。</p>
<p class="note"><strong>{_esc(_COMPONENT_BADGE_TEXT)}</strong>：市场仓库不托管大型二进制或模型字节；下载经客户端受控出站完成，任一构件 SHA-256 不匹配即拒绝装配。</p>
<p class="note">{links}</p>
</section>"""

    artifact_items: list[str] = []
    for idx, artifact in enumerate(entry.get("artifacts") or [], 1):
        if not isinstance(artifact, dict):
            continue
        art_url = str(artifact.get("url") or "")
        art_sha = str(artifact.get("sha256") or "")
        art_size = _format_bytes(artifact.get("size"))
        size_part = f' <span class="k">（{_esc(art_size)}）</span>' if art_size else ""
        artifact_items.append(
            f"<li><strong>构件 #{idx}</strong>{size_part}<br>"
            f"上游地址：<code>{_esc(art_url or '—')}</code><br>"
            f'SHA-256：<code class="hash">{_esc(art_sha or "—")}</code></li>'
        )
    artifacts_html = (
        f'<ul class="artifact-list">{"".join(artifact_items)}</ul>'
        if artifact_items
        else '<p class="note">未声明上游构件。</p>'
    )

    pairs = _component_platform_pairs(entry)
    recipe_rows: list[tuple[str, str]] = [
        ("托管边界", f'<span class="b b-recipe">{_esc(_COMPONENT_BADGE_TEXT)}</span>'),
        ("提供的能力 ID", " ".join(f"<code>{_esc(cap)}</code>" for cap in _component_provides(entry))),
        ("平台 / 架构组合", _detail_chips(pairs, "chip", "arch")),
        ("支持平台", _detail_chips(platforms, "chip", "plat")),
        ("支持架构", _detail_chips(architectures, "chip", "arch") if not pairs else ""),
        ("Python ABI（配方声明）", " ".join(f"<code>{_esc(abi)}</code>" for abi in abi_labels) or "未声明"),
        ("目标引擎", f"<code>{_esc(entry_engine)}</code>" if entry_engine else ""),
        ("入口协议", f"<code>{_esc(entry_protocol)}</code>" if entry_protocol else ""),
        ("装配路径", f"<code>{_esc(entry_path)}</code>" if entry_path else ""),
        (_COMPONENT_BYTES_LABEL, _esc(size_text or "未提供")),
        ("许可声明", _esc(license_ or "以上游构件各自的许可证为准")),
        ("配方 SHA-256", f'<code class="hash">{_esc(recipe_digest)}</code>' if recipe_digest else ""),
    ]

    recipe_panel = f"""<section class="panel">
<h2>配方声明与上游构件</h2>
{_facts(recipe_rows)}
<p class="note">这里只合计配方中各平台构件已声明的字节数，不代表本机的预计下载量。</p>
<h3>上游构件清单</h3>
{artifacts_html}
<p class="note">配方是纯数据声明而非可执行脚本（禁止安装钩子与路径穿越）；本页只展示上游声明地址，不发起任何外部请求。</p>
</section>"""

    trust_rows: list[tuple[str, str]] = [
        ("条目类型", "组件配方（<code>components</code>）"),
        ("配方文件", _repo_link(repo, recipe_file, "recipe.json")),
        ("配方摘要", f'<code class="hash">{_esc(recipe_digest)}</code>' if recipe_digest else ""),
        ("配方签名", _repo_link(repo, _file_reference(entry, "recipe_signature_file"), "recipe.json.sig")),
    ]
    return install_panel, recipe_panel, trust_rows


def _template_dependencies(requirements: list[tuple[str, str, str | None]] | None, rel: str) -> str:
    if requirements is None:
        return "无法核验模板的插件依赖，请在客户端核对"
    if not requirements:
        return "签名模板未声明外部插件"
    rows = []
    for plugin_id, constraint, selected in requirements:
        label = f"<code>{_esc(' '.join(filter(None, (plugin_id, constraint))))}</code>"
        if selected is None:
            rows.append(label + "（当前目录未收录，无法从本目录取得）")
            continue
        link = f'<a href="{rel}{_esc(plugin_id)}.html">{label}</a>'
        if not selected:
            note = "当前目录未提供版本，无法比对"
        elif not constraint:
            note = f"当前目录 v{_esc(selected)}；模板未声明版本范围"
        else:
            note = f"当前目录 v{_esc(selected)}，"
            # Compare unambiguous stable SemVer bounds only; do not reinterpret other plugin
            # constraint syntaxes as equivalent to the market's compatible_core dialect.
            stable = r"[0-9]+\.[0-9]+\.[0-9]+"
            try:
                if not re.fullmatch(stable, selected) or not all(
                    re.fullmatch(r"(?:[<>]=?|==)?" + stable, part.strip()) for part in constraint.split(",")
                ):
                    raise ValueError
                satisfies = core_version_satisfies(constraint, selected)
            except ValueError:
                note += "无法比对该版本要求，请在客户端核对"
            else:
                note += "满足声明" if satisfies else "不满足声明，请勿将此版本作为该模板的依赖"
        rows.append(f"{link}（{note}）")
    return "；".join(rows)


def _detail_page(
    entry: dict,
    *,
    kind: str,
    repo: str,
    official: set[str],
    logo: str,
    web_assets: Path | None,
    site_root_url: str,
    siblings: list[dict],
    listing_markdown: str | None,
    template_evidence: tuple[str, list[tuple[str, str, str | None]] | None] | None = None,
) -> str:
    id_ = str(entry.get("id") or "")
    name = str(entry.get("name") or id_)
    version = str(entry.get("version") or "")
    category = _entry_category(entry, kind)
    summary = str(entry.get("summary") or "")
    updated = str(entry.get("updated_at") or "")
    license_ = str(entry.get("license") or "")
    core = str(entry.get("compatible_core") or "")
    publisher = str(entry.get("publisher") or "")
    tags = [str(tag) for tag in (entry.get("tags") or [])]
    types = [str(item) for item in (entry.get("plugin_types") or [])]
    kind_label = _KIND_LABELS.get(kind, "条目")
    rel = _rel_prefix(f"{id_}.html")

    doc_path = str(entry.get("description_file") or "")
    if listing_markdown is None:
        doc_html = '<p class="empty-doc">该条目声明的说明文档缺失，无法展示。请在仓库中核对。</p>'
    elif not listing_markdown.strip():
        doc_html = '<p class="empty-doc">该条目尚未提供说明文档（<code>listing.md</code> 为空）。</p>'
    else:
        doc_html = markdown_to_html(listing_markdown)

    sibling_html = ""
    if siblings:
        items = "".join(
            f'<li><a href="{rel}{_esc(str(item.get("id")))}.html">{_esc(item.get("name") or item.get("id"))}'
            f'<span class="count">v{_esc(item.get("version"))}</span></a></li>'
            for item in siblings
        )
        sibling_html = f'<section class="panel"><h2>同类条目</h2><ul class="cat-list">{items}</ul></section>'

    if kind == "component":
        platforms = [str(p) for p in (entry.get("platforms") or [])]
        architectures = [str(a) for a in (entry.get("architectures") or [])]
        size_text = _format_bytes(entry.get("declared_total_bytes"))
        # 与列表卡片同一判据：摘要兜底到 listing.md 的 H1，而不是拿协议/引擎或
        # 托管边界标语当文案（托管边界在徽章里已经单独给出）。
        if not summary:
            summary = listing_title(listing_markdown or "") or name
        install_panel, middle_panel, comp_trust_rows = _component_sections(
            entry, repo=repo, doc_path=doc_path
        )
        version_rows: list[tuple[str, str]] = [
            ("当前配方版本", f"<code>v{_esc(version)}</code>" if version else ""),
            ("配方 SHA-256", f'<code class="hash">{_esc(entry.get("recipe_digest"))}</code>' if entry.get("recipe_digest") else ""),
            (_COMPONENT_BYTES_LABEL, _esc(size_text or "未提供")),
        ]
        if pairs := _component_platform_pairs(entry):
            platforms, architectures = pairs, []
        head_tags = " ".join(
            part
            for part in (
                _detail_chips(platforms, "tag"), _detail_chips(architectures, "chip", "arch"), _detail_chips(tags, "tag")
            )
            if part
        )
        meta_line = (
            f'<span class="k">版本 v{_esc(version)}</span>'
            f'<span class="k">{_COMPONENT_BYTES_LABEL} {_esc(size_text or "未提供")}</span>'
            f'<span class="k">{_esc(license_ or "上游许可")}</span>'
            f'<span class="k">发布者 {_esc(publisher or "—")}</span>'
        )
        trust_facts_html = _facts([*comp_trust_rows, *_package_trust_rows(entry, official=official, repo=repo)])
    else:
        head_tags = " ".join(
            part for part in (_detail_chips(tags, "tag"), _detail_chips(types, "chip", "type")) if part
        )
        meta_line = (
            f'<span class="k">版本 v{_esc(version)}</span><span class="k">核心 {_esc(core or "—")}</span>'
            f'<span class="k">{_esc(license_ or "—")}</span><span class="k">更新 {_esc(updated or "—")}</span>'
            f'<span class="k">发布者 {_esc(publisher or "—")}</span>'
        )
        version_rows = []
        versions = entry.get("versions")
        if isinstance(versions, dict) and versions:
            ordered = sorted(versions, key=_version_key, reverse=True)
            version_rows.append((f"已发布版本（{len(ordered)}）", _detail_chips([f"v{v}" for v in ordered], "chip", "ver")))
            for item in ordered:
                payload = versions.get(item)
                digest = str(payload.get("sha256") or "") if isinstance(payload, dict) else ""
                if digest:
                    version_rows.append((f"v{_esc(item)} 包 SHA-256", f'<code class="hash">{_esc(digest)}</code>'))
        manifest_sha = str(entry.get("package_manifest_sha256") or "")
        if manifest_sha:
            version_rows.append(("包清单 SHA-256", f'<code class="hash">{_esc(manifest_sha)}</code>'))

        if kind == "template":
            install_title = "模板导入指引"
            install_hint = "使用满足版本要求的 OmniCrawler 客户端，在市场中安装模板；验签通过后可从模板库导入项目配置。"
            install_note = "下载模板可能需要联网；导入不会运行采集任务，也不会授予联网权限。"
            evidence, requirements = template_evidence or ("当前签名包未核验到固定样本", None)
            dependencies = _template_dependencies(requirements, rel)
            middle_panel = f"""<section class="panel"><h2>样本与运行依赖</h2>
<p>固定样本：{_esc(evidence)}。</p><p>需要的插件：{dependencies}。安装模板不会自动安装或启用插件；目录版本不代表本机已安装或启用。</p></section>
<section class="panel"><h2>运行时网络访问</h2>
<p>采集任务可能访问外部站点，模板目录不提供运行时域名清单。运行采集任务前，请在项目中核对数据源、目标域名和网络设置。</p>
</section>"""
        else:
            install_title = "安装指引"
            install_hint = "使用满足版本要求的 OmniCrawler 客户端，在「OmniCrawler 市场」中按名称或 ID 查找并安装。"
            install_note = "安装仅下载并验签；启用这些权限时仍需在项目插件管理中逐项批准（与客户端一致的须知）。"
            permission_rows = [
                ("权限", _detail_chips(_plugin_permissions(entry), "chip", "perm")),
                ("访问域名", _detail_chips([str(d) for d in (entry.get("domains") or [])], "chip", "domain")),
                ("运行模式", f'<code>{_esc(entry.get("execution_mode"))}</code>' if entry.get("execution_mode") else ""),
                ("需求能力", _detail_chips(_pairs(entry.get("required_capabilities")), "chip", "cap")),
                ("输入文件", _detail_chips([str(f) for f in (entry.get("input_files") or [])], "chip", "file")),
                ("依赖", _detail_chips(_pairs(entry.get("dependencies")), "chip", "dep")),
            ]
            middle_panel = f"""<section class="panel">
<h2>权限与域名</h2>
<p class="risk-line">{_usage_badge(entry, kind)} <span class="note">{_esc(_risk_reason(entry))}</span></p>
{_facts(permission_rows)}
<p class="note">风险分级判据与客户端同一套（进程内执行，或请求 <code>secrets:read</code> / <code>responses:payload</code> / <code>render:scripted</code> ⇒ 高风险）。</p>
</section>"""
        install_panel = f"""<section class="panel">
<h2>{install_title}</h2>
{_core_check(core, rel)}
<p>{install_hint}</p>
<p class="note">{install_note}本页只作展示，不给出验签结论；最终验签在客户端完成。</p>
<p class="note">{_repo_link(repo, str(entry.get("plugin_file") or entry.get("template_file") or ""), "该条目的包内文件")}
· {_repo_link(repo, doc_path, "说明文档源文件")}</p>
</section>"""
        trust_facts_html = _facts([
            ("签名算法", f'<code>{_esc(entry.get("signature_algorithm"))}</code>'),
            *_package_trust_rows(entry, official=official, repo=repo),
            ("条目签名", _repo_link(repo, str(entry.get("signature_file") or ""), "签名文件")),
            ("兼容核心", f'<code>{_esc(core)}</code>' if core else ""),
            ("状态 schema", f'<code>v{_esc(entry.get("state_schema_version"))}</code>' if entry.get("state_schema_version") is not None else ""),
        ])

    head_tags_block = f'<p class="tags">{head_tags}</p>' if head_tags.strip() else ""
    body = f"""
<p class="crumbs"><a href="{rel}{_LIST}">← 全部条目</a> <span>{_esc(kind_label)}</span> <span>{_esc(category or "—")}</span></p>
<header class="detail-head">
<h1>{_esc(name)}</h1>
<p class="card-id"><code id="entry-id">{_esc(id_)}</code>
<button type="button" class="copy" data-copy="{_esc(id_)}">复制 ID</button>
<span id="copy-status" role="status"></span></p>
<p class="badges">{_badges(entry, official, kind=kind)} {_usage_badge(entry, kind)}</p>
<p class="summary">{_esc(summary)}</p>
<p class="meta">{meta_line}</p>
{head_tags_block}
</header>

{install_panel}

{middle_panel}

<section class="panel">
<h2>说明</h2>
<div class="md">{doc_html}</div>
</section>

<section class="panel">
<h2>版本与完整性</h2>
{_facts(version_rows) if version_rows else '<p class="note">该条目未声明版本完整性信息。</p>'}
</section>

<details class="panel">
<summary>信任信息（默认折叠）</summary>
<p class="note">这里展示目录声明的文件引用，验签结果以客户端为准。</p>
{trust_facts_html}
</details>

{sibling_html}
"""
    return _shell(
        path=f"{id_}.html",
        title=f"{name} — OmniCrawler 市场",
        description=f"{name}（{kind_label} v{version}，{publisher or '—'}）：{summary}".strip(),
        body=body,
        logo=logo,
        repo=repo,
        web_assets=web_assets,
        site_root_url=site_root_url,
        page_js=_JS_DETAIL,
    )
