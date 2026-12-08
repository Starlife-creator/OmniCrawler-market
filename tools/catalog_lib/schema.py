#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""plugin.yaml / template.yaml → catalog 条目的构建与字段契约。（自 generate_catalog.py 机械拆分，逻辑未改）。"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from .common import *
from .core_version import SemVer, parse_compatible_core

LOGGER = logging.getLogger(__name__)

#: B2-2 宿主操作名覆盖缺口台账（**已发布**插件，warning 级）。
#:
#: 由 ``_entry_from_yaml`` 在扫描 ``plugins/<id>/`` 时追加，由
#: ``catalog_lib.cli.check`` 在跑完 build_catalog 之后**整批**输出。
#:
#: ★ 必须是「整批」而不是 fail-fast：缺口清单本身就是可追踪的证据 ——
#:   只报第一条会让读报告的人以为只有一个插件有问题（实测 20+ 个）。
#:
#: ★ 新投稿**不**走这张表：``validate_submission.gate4_host_operation_coverage``
#:   直接 raise ValueError（error / fail-closed）。
HOST_OPERATION_GAPS: list[str] = []


def _validated_deprecation(value: Any, entry_id: str) -> Any:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict) and set(value) <= {"reason", "replacement"}:
        reason, replacement = value.get("reason"), value.get("replacement")
        if isinstance(reason, str) and reason.strip() and (
            "replacement" not in value or isinstance(replacement, str) and replacement.strip()
        ):
            return {"reason": reason.strip(), **({"replacement": replacement.strip()} if replacement else {})}
    raise ValueError(f"{entry_id}: deprecated 需要非空 reason；replacement 可选且必须非空")


def _validate_deprecations(
    entries: list[dict[str, Any]], *, tombstones: list[dict[str, Any]] | None = None,
) -> None:
    links = {}
    by_id = {entry["id"]: entry for entry in entries}
    tombstones_by_id: dict[str, list[dict[str, Any]]] = {}
    for tombstone in tombstones or []:
        tombstones_by_id.setdefault(tombstone["id"], []).append(tombstone)
    for entry in entries:
        if "deprecated" not in entry:
            continue
        entry_id = entry["id"]
        value = entry["deprecated"] = _validated_deprecation(entry["deprecated"], entry_id)
        replacement = value.get("replacement") if isinstance(value, dict) else None
        if replacement:
            if replacement == entry_id:
                raise ValueError(f"{entry_id}: 无效的同类替代条目 {replacement}")
            replacement_entry = by_id.get(replacement, {})
            version = str(replacement_entry.get("version", ""))
            revoked_versions = replacement_entry.get("revoked_versions")
            tombstoned = False
            for tombstone in tombstones_by_id.get(replacement, []):
                removed_versions = tombstone.get("version") or tombstone.get("versions")
                if isinstance(removed_versions, str):
                    removed_versions = [removed_versions]
                if not removed_versions or not version or version in removed_versions:
                    tombstoned = True
                    break
            if (
                replacement_entry.get("revoked")
                or isinstance(revoked_versions, list) and version in revoked_versions
                or tombstoned
            ):
                # Do not block publication of the revocation because of a stale
                # recommendation. Keep the deprecation reason, not the unsafe link.
                LOGGER.warning("%s: 移除指向已吊销或下架条目的替代指引 %s", entry_id, replacement)
                value.pop("replacement")
                continue
            if replacement not in by_id:
                raise ValueError(f"{entry_id}: 无效的同类替代条目 {replacement}")
            links[entry_id] = replacement
    done = set()
    for entry_id in links:
        seen = set()
        node = entry_id
        while node in links and node not in done:
            if node in seen:
                raise ValueError(f"{entry_id}: 停更替代条目形成循环")
            seen.add(node)
            node = links[node]
        done.update(seen)


def _validate_compatible_core(entry_id: str, declared: Any, source: Path) -> None:
    """P1-5：compatible_core semver 区间格式校验（schema/投稿/发现页共用同一解析器）。"""
    try:
        parse_compatible_core(str(declared))
    except ValueError as exc:
        raise ValueError(
            f"插件/模板 {entry_id} 的 compatible_core 非法: {exc}: {source}"
        ) from exc


def _entry_from_yaml(manifest: dict[str, Any], source: Path) -> dict[str, Any]:
    """把 plugin.yaml 转换为 catalog.json 条目（只透传 schema 字段）。"""
    missing = [key for key in _REQUIRED_KEYS if key not in manifest]
    if missing:
        raise ValueError(f"清单缺少必填字段 {missing}: {source}")
    unknown = set(manifest) - set(_ENTRY_KEYS) - _TOP_LEVEL_EXTRA
    if unknown:
        raise ValueError(f"清单包含未知字段 {sorted(unknown)}: {source}")
    entry = {key: manifest[key] for key in _ENTRY_KEYS if key in manifest}
    # 门 2（Phase 1）：license 必填 + SPDX 白名单——删除原 OmniCrawler-MIT
    # 隐式回退（未声明不再静默落为默认条款，直接拒）。
    license_id = str(entry["license"]).strip()
    if not license_id:
        raise ValueError(f"插件 {entry['id']} 的 license 为空（必填）: {source}")
    if license_id not in LICENSE_ALLOWLIST:
        raise ValueError(
            f"插件 {entry['id']} 的许可 {license_id!r} 不在 SPDX 白名单内（门 2，A2）: "
            f"{sorted(LICENSE_ALLOWLIST)}"
        )
    permissions = entry.get("permissions")
    if not isinstance(permissions, list) or not all(
        isinstance(item, str) and item.strip() for item in permissions
    ):
        raise ValueError(f"插件 {entry['id']} 的 permissions 必须是字符串列表")
    unknown_permissions = {item.strip().casefold() for item in permissions} - ALLOWED_PLUGIN_PERMISSIONS
    if unknown_permissions:
        raise ValueError(f"插件 {entry['id']} 声明未知权限: {sorted(unknown_permissions)}")
    if not re.match(_ID_RE_PREFIX, str(entry["id"])):
        raise ValueError(f"非法插件 ID（须匹配 {_ID_RE_PREFIX}）: {entry['id']}")
    # Phase 1 第 2 条（B1）：execution_mode 缺省 subprocess（未声明按 subprocess，
    # 无兼容语义）；显式声明须为合法枚举。in_process 是特权申请（3.2 批准矩阵
    # 运行期裁决，catalog 侧只记录声明）。
    declared_mode = entry.get("execution_mode")
    if declared_mode is None:
        entry["execution_mode"] = "subprocess"
    elif str(declared_mode) not in ("in_process", "subprocess"):
        raise ValueError(
            f"插件 {entry['id']} 的 execution_mode 非法: {declared_mode!r}"
            f"（仅 in_process | subprocess）"
        )
    plugin_types = entry.get("plugin_types")
    if plugin_types is not None:
        if not isinstance(plugin_types, list) or not plugin_types or not all(
            isinstance(item, str) and item.strip() for item in plugin_types
        ):
            raise ValueError(f"插件 {entry['id']} 的 plugin_types 必须是非空字符串列表")
        normalized = list(dict.fromkeys(item.strip().casefold() for item in plugin_types))
        unknown = set(normalized) - OFFICIAL_PLUGIN_TYPES
        if unknown:
            raise ValueError(f"插件 {entry['id']} 声明未知运行扩展点: {sorted(unknown)}")
        if "ui" in normalized:
            raise ValueError(
                f"插件 {entry['id']} 声明原生 ui；市场仅接受契约 2 subprocess 数据扩展，"
                "ui 只能作为受信任本地插件分发"
            )
        entry["plugin_types"] = normalized
    # domains：network 权限的域名白名单（schema 层仅校验类型/格式，
    # "有 network 权限必须有 domains" 的一致性属门 1，scan_plugin Phase 2）
    domains = entry.get("domains")
    if domains is not None:
        if not isinstance(domains, list) or not all(
            isinstance(d, str) and d.strip() for d in domains
        ):
            raise ValueError(f"插件 {entry['id']} 的 domains 必须是域名非空字符串列表")
    # dependencies：[{name, version, license}]（第 67 轮必填语义在主仓门 3 校验，
    # catalog 侧仅透传；未声明时缺省空列表）
    deps = entry.get("dependencies")
    if deps is not None:
        if not isinstance(deps, list):
            raise ValueError(f"插件 {entry['id']} 的 dependencies 必须是列表")
        for dep in deps:
            if not isinstance(dep, dict) or not dep.get("name"):
                raise ValueError(
                    f"插件 {entry['id']} 的 dependencies 条目非法: {dep!r}"
                    f"（须为含 name 的映射）"
                )
    required_capabilities = entry.get("required_capabilities")
    if required_capabilities is not None:
        if not isinstance(required_capabilities, dict) or not all(
            isinstance(name, str)
            and name.strip()
            and re.fullmatch(r"(?:>=)?[1-9][0-9]*", str(requirement).strip())
            for name, requirement in required_capabilities.items()
        ):
            raise ValueError(
                f"插件 {entry['id']} 的 required_capabilities 必须是能力名到正整数/'>=正整数'的映射"
            )
        # P2-3：能力名必须存在于宿主契约白名单（镜像主仓 CAPABILITY_VERSIONS 键集合），
        # 避免未知能力名在市场 CI 绿、子进程启动前才被拒。
        unknown_caps = {
            str(name).strip() for name in required_capabilities
        } - ALLOWED_CAPABILITIES
        if unknown_caps:
            raise ValueError(
                f"插件 {entry['id']} 声明宿主不支持的能力: {sorted(unknown_caps)}"
            )
    state_schema_version = entry.get("state_schema_version")
    if state_schema_version is not None and (
        not isinstance(state_schema_version, int) or state_schema_version < 1
    ):
        raise ValueError(f"插件 {entry['id']} 的 state_schema_version 必须是正整数")
    # P1-5：compatible_core semver 区间格式统一由 core_version 解析器校验。
    _validate_compatible_core(entry["id"], entry.get("compatible_core"), source)
    # P0-2：条目级吊销/弃用状态结构校验（与目录顶层 tombstones 并列第二来源）。
    revoked = entry.get("revoked")
    if revoked is not None and not (
        isinstance(revoked, str) and revoked.strip()
        or isinstance(revoked, dict)
    ):
        raise ValueError(f"插件 {entry['id']} 的 revoked 须为非空字符串或映射")
    revoked_versions = entry.get("revoked_versions")
    if revoked_versions is not None:
        if not isinstance(revoked_versions, list) or not all(
            isinstance(v, str) and v.strip() for v in revoked_versions
        ):
            raise ValueError(f"插件 {entry['id']} 的 revoked_versions 须为版本字符串列表")
    if "deprecated" in entry:
        entry["deprecated"] = _validated_deprecation(entry["deprecated"], str(entry["id"]))
    # P2-2：source_base 仅允许 http/https 同源基址（egress 策略由安装侧二次约束）。
    source_base = entry.get("source_base")
    if source_base is not None:
        base_str = str(source_base).strip()
        if not re.fullmatch(r"https?://[^\s/]+(?:/[^\s]*)?", base_str):
            raise ValueError(f"插件 {entry['id']} 的 source_base 须为 http(s) URL: {source_base!r}")
        entry["source_base"] = base_str.rstrip("/")
    # P3-9：目录层可选静态契约字段格式校验（config_schema / resource_limits 属
    # 运行时载荷读取，故意不进白名单，避免目录层误导安装期预校验）。
    plugin_id = str(entry["id"])
    api_version = entry.get("api_version")
    if api_version is not None:
        SemVer.parse(str(api_version))
    min_core = entry.get("min_core_version")
    max_core = entry.get("max_core_version")
    for bound, value in (("min_core_version", min_core), ("max_core_version", max_core)):
        if value is not None:
            SemVer.parse(str(value))
    if min_core and max_core and SemVer.parse(str(min_core)) > SemVer.parse(str(max_core)):
        raise ValueError(
            f"插件 {plugin_id} 的 min_core_version 大于 max_core_version: {min_core} > {max_core}"
        )
    source_url = entry.get("source_url")
    if source_url is not None:
        url_str = str(source_url).strip()
        if not re.fullmatch(r"https?://[^\s/]+(?:/[^\s]*)?", url_str):
            raise ValueError(f"插件 {plugin_id} 的 source_url 须为 http(s) URL: {source_url!r}")
        entry["source_url"] = url_str
    optional_deps = entry.get("optional_dependencies")
    if optional_deps is not None:
        if not isinstance(optional_deps, list):
            raise ValueError(f"插件 {plugin_id} 的 optional_dependencies 必须是列表")
        for dep in optional_deps:
            if not isinstance(dep, dict) or not dep.get("name"):
                raise ValueError(
                    f"插件 {plugin_id} 的 optional_dependencies 条目非法: {dep!r}"
                )
    fallback = entry.get("fallback")
    if fallback is not None and not isinstance(fallback, str):
        raise ValueError(f"插件 {plugin_id} 的 fallback 必须是字符串")
    contract_shape = entry.get("contract_shape")
    if contract_shape is not None and not isinstance(contract_shape, str):
        raise ValueError(f"插件 {plugin_id} 的 contract_shape 必须是字符串")
    # B2-2：比较 handle() 分发与宿主会发的操作名；不据此断言实际运行结果。
    # 只对契约 2 subprocess 插件裁决：in_process 走 register(registry)，不经过
    # handle(operation, payload)，对它要求操作字面量是错的。
    #
    # ★ plugin_types 缺失时**不**在这里判：缺省值由主仓 loader 决定（按 source
    #   注册并告警），市场侧无法替它决定「未声明等于什么」，编造一个缺省会判错
    #   一批 manifest 漏字段但功能正常的插件。缺口清单里逐条标出这一类。
    declared_types = entry.get("plugin_types") or []
    if str(entry.get("execution_mode", "subprocess")) == "subprocess" and declared_types:
        # ★★ 严重度分级（维护者 2026-12-05 裁定）：
        #   - **已发布插件**（本函数由 build_catalog 调用，扫的是 plugins/<id>/）：
        #     **warning**，且必须把**全部**缺口列成清单输出，不 fail-fast。
        #     判据一个字没改 —— 修这 20+ 个缺口是**内容决策**（每个都要创作者重签
        #     整包 + 重算 package_manifest_sha256 + 重签 catalog），不该由一道门禁
        #     替维护者决定何时做，更不该因此阻塞市场仓其他工作。
        #   - **新投稿**（validate_submission.gate4_host_operation_coverage）：
        #     **error**，fail-closed。新插件不许再带这个缺口进来。
        #
        #   缺口全部可见（进 CI 输出与 job summary），不是静默放行；
        #   新内容被更严格地拦住。见 tests/test_host_operation_coverage.py 的
        #   test_published_path_downgrade_does_not_silence_new_submissions。
        # ★ ``plugin_file`` 是**注册表根相对**路径（build.py 里用
        #   ``_require_contained(registry, registry, rel)`` 解析），不是清单所在目录
        #   相对 —— 用 ``source.parent / rel`` 拼会得到
        #   ``plugins/<id>/plugins/<id>/plugin.py``（实测：永远不存在）。
        #
        #   注册表根**不能**用 ``source.parents[N]`` 推：清单在
        #   ``<registry>/plugins/<id>/`` 时 ``parents[1]`` 是 ``<registry>/plugins``
        #   而不是 ``<registry>``（实测拼出 ``plugins/plugins/<id>/…``）。
        #   改用「向上找第一个含 catalog.json 或 plugins/ 的目录」—— 与
        #   ``build._registry_root`` 同一思路。
        resolved_source = source.resolve()
        registry_root = resolved_source.parent
        for candidate in (resolved_source.parent, *resolved_source.parents):
            if (candidate / "catalog.json").is_file() or (candidate / "plugins").is_dir():
                registry_root = candidate
                break
        relative_file = str(entry["plugin_file"])
        plugin_file = _require_contained(
            registry_root, registry_root, relative_file, f"插件 {plugin_id} 的 plugin_file"
        )
        # ★ plugin_file 解析不到时**不**在这里抛：build.py 已有「声明文件不存在」
        #   的权威判据（`test_missing_declared_plugin_file_rejected` 锁着它的报错文案），
        #   在 schema 层再抛一次会改变那条报错、并让 schema 单测（用合成相对路径）误红。
        #   但**必须显式记账**而不是无声跳过：跳过会让这道门在「路径写错」时恒绿。
        if not plugin_file.is_file():
            LOGGER.warning(
                "插件 %s 声明了 plugin_types=%s 但 plugin_file 解析不到（%s）——"
                "宿主操作名覆盖检查**未执行**；build.py 的存在性判据会另行拒绝",
                plugin_id, list(declared_types), plugin_file,
            )
            return entry
        finding = host_operation_gap(plugin_file.read_text(encoding="utf-8"), declared_types)
        if finding is not None:
            HOST_OPERATION_GAPS.append(
                f"{plugin_id}@{entry['version']} ({relative_file}): {finding.describe()}"
            )
    return entry

def _check_template_host_floor(source: Path, advertised: str) -> None:
    """The market may narrow, never broaden, a packaged template's minimum host."""
    raw = _load_yaml(source)
    block = raw.get("template")
    if not isinstance(block, dict):
        return  # Other gates handle invalid documents and historic single-file entries.
    floor = block.get("min_core_version")
    extract = raw.get("extract")
    options = extract.get("processor_options") if isinstance(extract, dict) else None
    if isinstance(options, dict) and options.get("collection_contract"):
        if floor is None or SemVer.parse(str(floor)) < SemVer.parse("1.3.1"):
            raise ValueError(f"{source}: collection_contract 要求 template.min_core_version 至少 1.3.1")
    if floor is None:
        return
    minimum = SemVer.parse(str(floor))
    constraints = parse_compatible_core(advertised)
    first = constraints.lower or SemVer(0, 0, 0, "0")
    if constraints.lower_exclusive:
        first = first.successor()
    if first < minimum:
        raise ValueError(f"{source}: 目录 compatible_core 接受低于模板最低宿主 {minimum} 的版本")


def _entry_from_template_yaml(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """把 templates/<id>/template.yaml 转换为 catalog 模板条目。

    模板的 market 元数据放在 ``template:`` 块的 ``publisher`` /
    ``author_fingerprint`` 字段（内置模板不需要；市场模板必须声明）。
    返回 (条目, market 元数据块)。
    """
    raw = _load_yaml(path)
    if "project" not in raw or "source" not in raw:
        raise ValueError(f"不是采集模板（缺少 project/source）: {path}")
    block = raw.get("template", {})
    if not isinstance(block, dict) or not block:
        raise ValueError(f"模板缺少 template: 元数据块: {path}")
    for field in ("id", "name", "version", "category", "publisher", "author_fingerprint"):
        if not block.get(field):
            raise ValueError(f"模板 template: 块缺少必填字段 {field}: {path}")
    market = {
        "publisher": str(block["publisher"]),
        "author_fingerprint": str(block["author_fingerprint"]),
    }
    template_id = str(block["id"])
    if not re.match(_TEMPLATE_ID_RE_PREFIX, template_id):
        raise ValueError(f"非法模板 ID（须匹配 {_TEMPLATE_ID_RE_PREFIX}）: {template_id}")
    template_dir = path.parent
    listing = template_dir / "listing.md"
    # 门 2（Phase 1）：删除 OmniCrawler-MIT 隐式回退——模板 license 为数据/
    # 服务条款自由文本（A2 模板例外，不走 SPDX 白名单），但必须显式声明。
    template_license = str(block.get("license") or "").strip()
    if not template_license:
        raise ValueError(
            f"模板 {template_id} 缺少 license 声明（必填；数据/服务条款自由文本）: {path}"
        )
    # P1-5：min_core_version 单段版本号与派生 compatible_core 区间格式校验。
    if block.get("min_core_version"):
        SemVer.parse(str(block["min_core_version"]))
    compatible_core = f">={block.get('min_core_version') or '1.0.0'}"
    _validate_compatible_core(template_id, compatible_core, path)
    entry: dict[str, Any] = {
        "id": template_id,
        "name": str(block["name"]),
        "version": str(block["version"]),
        "publisher": str(block["publisher"]),
        "category": str(block["category"]),
        "summary": str(block.get("description") or ""),
        "template_file": f"{_TEMPLATES_DIR}/{template_dir.name}/template.yaml",
        "signature_file": f"{_TEMPLATES_DIR}/{template_dir.name}/template.yaml.sig",
        "signature_algorithm": "ed25519",
        "compatible_core": compatible_core,
        "license": template_license,
        "tags": list(block.get("tags") or []),
        "updated_at": str(block.get("verified_at") or ""),
    }
    # B02-002：模板创作者轨接入——creator.sig + creator.identity 随模板目录发布，
    # catalog 条目声明两字段，校验与验签链路与插件创作者轨对齐。
    if (template_dir / "creator.sig").is_file() and (template_dir / "creator.identity").is_file():
        entry["creator_signature_file"] = (
            f"{_TEMPLATES_DIR}/{template_dir.name}/creator.sig"
        )
        entry["creator_identity_file"] = (
            f"{_TEMPLATES_DIR}/{template_dir.name}/creator.identity"
        )
    if "deprecated" in block and block["deprecated"] is not False:
        entry["deprecated"] = _validated_deprecation(block["deprecated"], template_id)
    if listing.is_file():
        entry["description_file"] = f"{_TEMPLATES_DIR}/{template_dir.name}/listing.md"
    for key in ("homepage",):
        if block.get(key):
            entry[key] = str(block[key])
    return entry, market


def _entry_from_template_market(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read a market-owned overlay without rewriting creator-signed template.yaml."""
    raw = _load_yaml(path)
    required = {
        "id", "name", "version", "publisher", "author_fingerprint", "category",
        "summary", "template_file", "signature_file", "signature_algorithm",
        "compatible_core", "license",
    }
    missing = sorted(required - set(raw))
    if missing:
        raise ValueError(f"模板 market.yaml 缺少必填字段 {missing}: {path}")
    unknown = set(raw) - set(_TEMPLATE_ENTRY_KEYS) - {"author_fingerprint"}
    if unknown:
        raise ValueError(f"模板 market.yaml 包含未知字段 {sorted(unknown)}: {path}")
    template_id = str(raw["id"])
    if not re.match(_TEMPLATE_ID_RE_PREFIX, template_id):
        raise ValueError(f"非法模板 ID: {template_id}")
    # P1-5：compatible_core semver 区间格式校验。
    _validate_compatible_core(template_id, raw.get("compatible_core"), path)
    entry = {key: raw[key] for key in _TEMPLATE_ENTRY_KEYS if key in raw}
    # Match legacy template metadata: exactly False means no deprecation.
    if entry.get("deprecated") is False:
        entry.pop("deprecated")
    return entry, {
        "id": template_id,
        "publisher": str(raw["publisher"]),
        "author_fingerprint": str(raw["author_fingerprint"]),
    }


__all__ = [
    name for name in list(globals())
    if name not in {'subprocess', 'annotations', 'sys', 'argparse', 'base64', 'timezone', 'yaml', 'datetime', 'Any', 'hashlib', 'Path', 're', 'json'}
]
