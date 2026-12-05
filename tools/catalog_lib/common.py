#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""共享常量与基础工具（schema 常量、YAML 加载、路径包含性校验）。（自 generate_catalog.py 机械拆分，逻辑未改）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1
# B02-020：双轨信任模型——维护者冷密钥背书（signature_file 对信任根）+
# 创作者热密钥签名（creator.sig 对 creator.identity 公钥），两条轨独立验签。

TRUST_MODEL = "dual-rail-ed25519"

# 「官方认证作者」名单（维护者 2026-09-22 拍板）：条目的 publisher 命中本名单即「官方」徽章。
# ★ 列表结构为后续扩展预留（新增官方作者只需在此追加）；名单随 catalog 签名发布，
#   客户端据此判定作者身份——与「已审核」（流程状态）是两个独立维度（M5）。
OFFICIAL_PUBLISHERS: tuple[str, ...] = ("starlife",)

TRUST_KEY_REF = "keys/plugin_trust.pub.pem"
# catalog_lib/common.py -> catalog_lib -> tools -> 仓库根（自包含约定）
REGISTRY_DIR = Path(__file__).resolve().parents[2]

# 信任根只认 keys/：拆库后主仓库不再是兄弟目录，「主仓库 configs/ 回退」
# 的相对路径会解析到工作区外（P3-3），此前只是被 keys/ 存在而掩盖。

_KEYS_FALLBACK = ("keys/plugin_trust.pub.pem",)

_PLUGIN_DIR = "plugins"

_AUTHORS_DIR = "authors"

_TEMPLATES_DIR = "templates"

#: 组件 recipe 目录（2026-11-18 新增第三分支）。
#:
#: **与 plugins/templates 的关键差别：这里托管的是几十 KB 的 recipe 声明，
#: 不是组件字节本身。** 维护者定的分工是「下载从上游拉，需要组装就在本地
#: 组装，本项目只维护组装方式」（`OmniCrawler/src/omnicrawler/services/
#: component_recipe.py`）——所以市场仓不托管模型/二进制，只托管
#: "从哪个 URL 拉、哈希是多少、怎么拼"。
_COMPONENTS_DIR = "components"

_ENTRY_KEYS = [
    "id",
    "name",
    "version",
    "publisher",
    "category",
    "plugin_types",
    "summary",
    "description_file",
    "plugin_file",
    "signature_file",
    "signature_algorithm",
    "permissions",
    "compatible_core",
    "license",
    "tags",
    "updated_at",
    "homepage",
    "creator_signature_file",
    "creator_identity_file",
    # Phase 1 第 2 条（B1 schema 扩展）：执行模式与网络域白名单入 catalog
    "execution_mode",
    "domains",
    # 注：B1 方案字段名 files（files:read 路径白名单）与本仓既有的 files
    # （scan_plugin 扫描允许列表，生产已用）同名冲突——第 82 轮落地时消歧为
    # input_files（方案 B1/术语表已同步更名）；files 保留为扫描期元数据
    # （_TOP_LEVEL_EXTRA，不进 catalog）。
    "input_files",
    "required_capabilities",
    "state_schema_version",
    # P2-1：release_channel / review_depth / gates_evidence 为生产者-消费者两侧均未
    # 落地的死字段，从 schema 白名单移除（最小破坏路径：移除未消费字段并清引用；
    # 已签名历史包内残留字节属哈希锚定载荷，按字节不可变红线不回改）。
    "dependencies",
    # 完整包协议：创作者与维护者签署同一 package manifest。
    "package_manifest_file",
    "creator_package_signature_file",
    "maintainer_package_signature_file",
    "package_manifest_sha256",
    # P0-2：条目级吊销/弃用状态（与目录顶层 tombstones 并列的第二来源，安装端
    # check_revocation 同时消费两类来源）；revoked_versions 为版本级吊销列表。
    "revoked",
    "revoked_versions",
    "deprecated",
    # P2-2：条目自有仓库基址（主仓 market_client 已支持 source_base，市场 schema
    # 此前误拒；索引只背书不搬运时，清单与包从该基址取）。
    "source_base",
    # P3-9：目录层可静态预展示/预校验的可选契约字段。config_schema /
    # resource_limits 属运行时载荷读取，不进目录条目（见 CATALOG_SCHEMA.md 说明）。
    "api_version",
    "min_core_version",
    "max_core_version",
    "source_url",
    "fallback",
    "optional_dependencies",
    "contract_shape",
]

_REQUIRED_KEYS = [
    "id",
    "name",
    "version",
    "publisher",
    "category",
    "summary",
    "description_file",
    "plugin_file",
    "signature_file",
    "signature_algorithm",
    "permissions",
    "compatible_core",
    # 门 2（Phase 1）：license 必填——删除隐式回退后显式声明是唯一合法路径
    "license",
]

_TEMPLATE_ENTRY_KEYS = [
    "id",
    "name",
    "version",
    "publisher",
    "category",
    "summary",
    "description_file",
    "template_file",
    "signature_file",
    "signature_algorithm",
    "compatible_core",
    "license",
    "tags",
    "updated_at",
    "homepage",
    "creator_signature_file",
    "creator_identity_file",
    "package_manifest_file",
    "creator_package_signature_file",
    "maintainer_package_signature_file",
    "package_manifest_sha256",
    "revoked",
    "revoked_versions",
    "deprecated",
]

_ID_RE_PREFIX = "^[a-z][a-z0-9_-]{1,63}$"
# 模板 ID 允许层级命名（如 generic/single-page），与内置模板目录一致

_TEMPLATE_ID_RE_PREFIX = (
    "^[a-z](?:[a-z0-9]|_[a-z0-9]|-[a-z0-9])*"
    "(?:/[a-z](?:[a-z0-9]|_[a-z0-9]|-[a-z0-9])*)*$"
)
# 允许出现在 market.yaml overlay 但**不进入 catalog.json 条目**的键：
# author_fingerprint（跨轨校验用）、files（scan_plugin 允许列表，纯扫描期元数据）。
# 注：B1 的 files:read 路径白名单字段落地时更名为 input_files（第 82 轮消歧），
# 避免与本键冲突。

_TOP_LEVEL_EXTRA = {"author_fingerprint", "files"}

# 门 2（许可合规）：插件代码许可 SPDX 白名单 —— ★ **口径由主仓拍板**。
# 本仓因**跨仓无法 import** 而保留一份副本；两侧由主仓
# `tests/unit/plugin/test_plugin_audit.py` 的**双向相等**断言锁死
# （任一侧漂移即红，不再有「单侧放宽」的空间）。
# ★ 2026-09-22 维护者拍板（方向 B「收紧」）：剔除 AGPL-3.0-* / GPL-3.0-*，
# 补 ISC / MPL-2.0 / 0BSD ⇒ 与主仓 `plugin_audit.LICENSE_ALLOWLIST` **同集合**。
# 理由：**主仓** quality 工作流的 `check_market_content.py`（跨仓工具，本仓不存在
# 同名脚本）会校验本仓 catalog 的 license 字段，两侧口径不一致会让「本地绿 = CI 绿」失效。
# 仍拒绝（命中即 CI 红）：AGPL-3.0-* / GPL-3.0-* / GPL-2.0-only / GPL-2.0-or-later /
# CC-BY-NC-* / LicenseRef-* / 自定义标识——强 copyleft 会引入与本项目 Apache-2.0
# 冲突的分发义务；NC 条款与开源生态冲突；非 SPDX 标识不可机器校验。
# 模板不适用本白名单（license 为数据/服务条款自由文本）。

LICENSE_ALLOWLIST = {
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "0BSD",
    "CC0-1.0",
    "ISC",
    "MIT",
    "MPL-2.0",
    "Unlicense",
}

OFFICIAL_PLUGIN_TYPES = {
    "source", "fetcher", "processor", "exporter", "auth_provider",
    "parser", "extractor", "transformer", "hook", "ui",
    "resource_provider", "view",
}

ALLOWED_PLUGIN_PERMISSIONS = {
    "records:read", "records:write", "artifacts:read", "artifacts:write",
    "responses:read", "responses:payload", "network:scoped", "temp:write",
    "files:read", "secrets:read", "state:read", "state:write",
    "resources:read", "surfaces:background", "render:local", "render:scripted",
    # ★ 2026-11-30：这三项在 `validate_submission.py` 与主仓里早就存在，
    #   而**这里漏了** —— 于是 `check_plugin_schema_policy.py` 判红：
    #   投稿器认的权限，市场 catalog 校验不认 ⇒ 用这几项写的插件
    #   「投稿器能过、catalog 生成失败」。
    #
    #   真实后果（2026-11-28 起 CI 一直红）：整个 market 仓的 `validate`
    #   workflow 「Plugin schema policy」步骤恒定失败，红了两天没人发现 ——
    #   因为它失败在工作流里，而不是在本地任何命令里。
    "theme:apply",
    "component:ocr",
    "surfaces:foreground",
}

# P2-3：宿主能力名白名单（镜像主仓 plugin_broker_contracts.CAPABILITY_VERSIONS 的键
# 集合；市场侧只校验「能力名存在于宿主契约」，版本上下限由主仓运行期裁决）。两侧由
# 跨仓断言锁名集合，任一漂移即红。
ALLOWED_CAPABILITIES = {
    "system.info",
    "records.read", "records.page", "records.write",
    "responses.page", "responses.payload",
    "state.get", "state.set", "state.delete", "state.migrate",
    "artifacts.read",
    "artifact.stream.open", "artifact.stream.write", "artifact.stream.commit",
    "artifact.stream.abort",
    "network.fetch", "temp.open", "files.read",
    "resources.describe", "resources.enumerate", "resources.read",
    "render.html.snapshot", "render.html.live.start", "render.html.live.stop",
    "surface.background.set", "surface.background.configure",
    "surface.background.clear", "surface.background.capabilities",
    "secrets.get", "view.richtext", "view.progress",
    # ★ 2026-11-30：与 `validate_submission.py` 对齐（那里早就有）。
    "component.ocr.recognize",
    "theme.apply",
    "surface.foreground.set",
    "surface.foreground.configure",
    "surface.foreground.clear",
    "surface.foreground.capabilities",
}

#: 宿主按 plugin_types 会发起的**固定**操作名（主仓真源镜像）。
#:
#: ★ 2026-12-05（B2-2）：实测 37 个已发布插件里 **26 个**声明的 plugin_types
#:   对应的宿主操作名在 handle() 里**一个都不认** —— 而宿主此前对未知操作
#:   **不判错**：插件回显操作名被当成功，processor 读 records 得空列表、
#:   source 读 requests 得零种子。症状是「一条记录都没抽到」，像站点没数据。
#:
#:   本仓因**跨仓无法 import 主仓**而保留这份副本；两侧由
#:   主仓 tests/unit/plugin/test_host_operation_map.py 的**双向相等**断言锁死
#:   （任一侧漂移即红）。主仓真源是
#:   omnicrawler.plugins.plugin_subprocess_adapter.HOST_OPERATION_BY_PLUGIN_TYPE，
#:   而它自己又被 test_every_mapped_operation_is_actually_sent_by_an_adapter
#:   锁在 adapter 的真实调用字面量上 —— 所以这条链上**没有手抄的第二份真源**。
#:
#: hook 展开成全部事件：宿主注册 hook 适配器时对每个事件各注册一次回调。
#: 但断言只要求「至少认一个」—— 事件订阅是可选的，插件对不关心的事件返回
#: {} 是合法行为（实测 tideprint-gate 就是这么写的）。
HOST_OPERATION_BY_PLUGIN_TYPE: dict[str, tuple[str, ...]] = {
    "source": ("source.seed",),
    "fetcher": ("fetcher.fetch",),
    "processor": ("processor.process",),
    "parser": ("parser.process",),
    "extractor": ("extractor.process",),
    "auth_provider": ("auth.prepare",),
    "transformer": ("transformer.transform",),
    "exporter": ("exporter.export",),
    "hook": (
        "hook.before_run",
        "hook.before_fetch",
        "hook.after_fetch",
        "hook.after_extract",
        "hook.before_export",
        "hook.after_export",
        "hook.after_run",
        "hook.on_error",
        "hook.before_reprocess",
        "hook.after_reprocess",
    ),
    "resource_provider": ("resource.inventory",),
    "view": ("view.describe",),
}


# ---------------------------------------------------------------------------
# B2-2：插件 handle() 必须认宿主会发的操作名（AST 静态断言）
# ---------------------------------------------------------------------------
#
# 为什么放在 schema 层而不是只放投稿器：catalog 生成是**每一次**市场 CI 都会跑的
# 一道（它读的是已发布目录），而投稿器只在有人投稿时跑。只放投稿器 ⇒ 已发布的
# 24 个死插件会一直绿着。
#
# 判据（**至少认一个**，不是全部）：
# - 对 plugin_types 里的每个类型，handle() 的可接受操作字面量集合必须包含
#   HOST_OPERATION_BY_PLUGIN_TYPE[type] 里的**至少一个**操作名。
#   hook 类型尤其如此：宿主对全部 10 个事件各注册一次回调，插件只订阅其中几个
#   是**正常**的（对不关心的事件返回 {} 是合法行为）。
# - 「可接受操作字面量」= handle() 第一个位置参数与字符串字面量的 ==/in/!=/not in
#   比较里出现的值，加上 operation.startswith("<前缀>") 的前缀展开。
#
# ★ **空集合判红**：handle() 存在、声明了 subprocess 类型，却一个操作字面量都
#   提不出来（纯动态分发）时判 error —— 提不出证据不等于没有缺口，静默放行会
#   让这道门在最难查的插件上失效。


def accepted_operations(source: str) -> tuple[set[str], set[str]] | None:
    """AST 提取 handle() 可接受的操作字面量与 startswith 前缀。

    返回 ``(字面量集合, 前缀集合)``；**没有顶层 handle()** 时返回 ``None``
    （那是契约 1 / in_process 插件，不在本门裁决范围）。

    ★ **跟随一层以上的委托**：实测 lumen-drift 的 ``handle()`` 只做
    ``try: return _handle(operation, payload)``，真正的操作分支在模块级
    ``_handle`` 里。只看 ``handle`` 本体会把它判成「提不出任何操作字面量」——
    那是**假红**（它实际认 view.describe / resource.inventory）。
    因此从 ``handle`` 出发，沿「调用模块级函数」可达的函数体一并提取，
    用 visited 集合防环。

    只做静态读取，**绝不执行插件代码**。
    """
    import ast

    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None

    module_functions: dict[str, ast.AST] = {}
    handle = None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            module_functions[node.name] = node
            if node.name == "handle":
                handle = node
    if handle is None:
        return None
    names = [
        arg.arg for arg in getattr(handle.args, "posonlyargs", [])
    ] + [arg.arg for arg in handle.args.args]
    if not names:
        return set(), set()
    operation = names[0]

    def _is_ref(node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id == operation

    def _literals(node: ast.AST) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
            found: set[str] = set()
            for element in node.elts:
                found |= _literals(element)
            return found
        return set()

    literals: set[str] = set()
    prefixes: set[str] = set()
    pending = [handle]
    visited: set[str] = {"handle"}
    while pending:
        current = pending.pop()
        for node in ast.walk(current):
            if isinstance(node, ast.Compare) and _is_ref(node.left):
                for operator, right in zip(node.ops, node.comparators):
                    values = _literals(right)
                    if values and isinstance(operator, (ast.Eq, ast.In, ast.NotEq, ast.NotIn)):
                        literals |= values
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "startswith"
                and _is_ref(node.func.value)
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                prefixes.add(node.args[0].value)
            # 跟随委托：``_handle(operation, payload)`` 这类同模块函数调用
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in module_functions
                and node.func.id not in visited
            ):
                visited.add(node.func.id)
                pending.append(module_functions[node.func.id])
    return literals, prefixes


def missing_host_operations(
    source: str, plugin_types: list[str] | tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """返回 (缺口描述列表, 提不出证据的类型列表)。

    - 缺口：该类型对应的宿主操作名**一个都不认**。
    - 无证据：handle() 存在但提不出任何操作字面量（纯动态分发），按 fail-closed 处理。

    ``handle()`` 不存在时两者皆空（契约 1 / in_process 不归本门管）。
    """
    extracted = accepted_operations(source)
    if extracted is None:
        return [], []
    literals, prefixes = extracted
    # 只对本门**认得**的类型裁决：未知类型由既有的类型白名单门管，
    # 本门既不能判它有缺口、也不能判它没缺口。
    known = [
        str(item) for item in plugin_types
        if str(item).strip().casefold() in HOST_OPERATION_BY_PLUGIN_TYPE
    ]
    if not known:
        return [], []
    if not literals and not prefixes:
        # handle() 存在却提不出任何操作字面量 ⇒ 无法证明它认宿主会发的操作名。
        # ★ 只报**认得的**类型：把未知类型也算进「无证据」会让
        #   「类型写错」与「分发是动态的」这两种无关的问题混成一条报错。
        return [], known
    gaps: list[str] = []
    for plugin_type in known:
        host_operations = HOST_OPERATION_BY_PLUGIN_TYPE[str(plugin_type).strip().casefold()]
        if not any(
            operation in literals
            or any(operation.startswith(prefix) for prefix in prefixes)
            for operation in host_operations
        ):
            gaps.append(
                f"{plugin_type}（宿主发 {'/'.join(host_operations)}）"
            )
    return gaps, []


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"清单必须是映射（mapping）: {path}")
    return data

def _require_contained(registry: Path, base: Path, rel: str, label: str) -> Path:
    """B02-014：文件引用解析后必须仍在 registry 内。

    P3-4 收紧：先拒绝绝对路径、反斜杠分隔与当前目录 ``.`` 段（与主仓
    ``_safe_relative_path`` 对齐宽度）；历史生产数据依赖 ``authors/../keys/x.pem``
    跨目录写法，``..`` 段暂保留但仍做最终落点包含性断言（存量迁移列入后续）。
    """
    rel_str = str(rel)
    if "\\" in rel_str:
        raise ValueError(f"{label} 使用反斜杠路径分隔符（须为 POSIX 相对路径）: {rel_str}")
    parts = rel_str.split("/")
    if Path(rel_str).is_absolute() or parts and parts[0] in ("", "/"):
        raise ValueError(f"{label} 不允许绝对路径: {rel_str}")
    if "." in parts:
        raise ValueError(f"{label} 包含当前目录段 '.': {rel_str}")
    resolved = (base / rel_str).resolve()
    if not resolved.is_relative_to(registry.resolve()):
        raise ValueError(f"{label} 解析后逃出 registry 根: {resolved}")
    return resolved


__all__ = [
    name for name in list(globals())
    if name not in {'subprocess', 'annotations', 'sys', 'argparse', 'base64', 'timezone', 'yaml', 'datetime', 'Any', 'hashlib', 'Path', 're', 'json'}
]
