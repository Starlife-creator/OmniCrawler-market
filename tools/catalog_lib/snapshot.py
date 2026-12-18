# SPDX-License-Identifier: MIT
"""P1-2：离线快照签名校验与新鲜度规则（市场仓侧）。

主仓内置 ``market/`` 捆绑快照随版本打包、内置缺签名时 UI 明示"离线索引不可信"属
跨仓主仓侧配套；本模块提供市场仓自包含的快照导出、签名复核与新鲜度比对纯函数与
规则，供发布工具与 CI 复用。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import safe_relative_path
from .signing import _MISSING_TRUST_ROOT_REASON, verify_against_roots

if __package__ and "." in __package__:  # tools.catalog_lib
    from ..check_component_recipes import _recipe_digest
else:  # standalone tools/ on sys.path
    from check_component_recipes import _recipe_digest

# 组件另按索引和 manifest 选取，不递归复制维护者工作区中的未登记文件。
SNAPSHOT_ENTRIES = ("authors", "keys", "plugins", "templates")
SNAPSHOT_FILES = ("catalog.json", "catalog.json.sig")
DEFAULT_MAX_AGE_HOURS = 24 * 30  # 30 天：超过即视为陈旧快照（可调用方覆盖）


_MAX_PACKAGE_BINDING_METADATA_BYTES = 1024 * 1024


def _read_package_binding_bytes(root: Path, relative: Path) -> bytes:
    """Read a checked local metadata file once, with headroom above the published sizes."""
    with (root / relative).open("rb") as file:
        raw = file.read(_MAX_PACKAGE_BINDING_METADATA_BYTES + 1)
    if len(raw) > _MAX_PACKAGE_BINDING_METADATA_BYTES:
        raise ValueError(f"{relative.as_posix()} 超过组件包元数据大小上限")
    return raw


def _check_recipe_binding(
    root: Path, item: dict[str, Any], files: set[Path],
    package: tuple[Path, dict[str, Any]] | None,
) -> None:
    """Check catalog and declared package consistency, not package signatures."""
    if "recipe_digest" not in item:
        return  # Older indexes with no recipe pin retain their material-presence check.
    recipe_path = Path(item["recipe_file"])
    expected = item["recipe_digest"]

    def read_object(relative: Path, raw: bytes | None = None) -> dict[str, Any]:
        try:
            source = (root / relative).read_text(encoding="utf-8") if raw is None else raw.decode("utf-8")
            document = json.loads(source)
        except ValueError as exc:
            raise ValueError(f"{relative.as_posix()} 不是有效 JSON") from exc
        if not isinstance(document, dict):
            raise TypeError(f"{relative.as_posix()} 必须为 JSON 对象")
        return document

    raw_recipe = _read_package_binding_bytes(root, recipe_path) if package is not None else None
    if _recipe_digest(read_object(recipe_path, raw_recipe)) != expected:
        raise ValueError(f"{recipe_path.as_posix()} 与目录 recipe_digest 不一致")
    if package is not None and raw_recipe is not None:
        manifest_path, document = package
        package_id, version = item.get("id"), item.get("version")
        schema = document.get("schema_version")
        if (manifest_path.parent != recipe_path.parent
                or not all(isinstance(value, str) and value.strip() for value in (package_id, version))
                or type(schema) is not int or schema != 1
                or document.get("package_type") != "component"
                or document.get("package_id") != package_id or document.get("version") != version):
            raise ValueError(f"{manifest_path.as_posix()} 的目录或组件包身份与索引不一致")
        member = document["files"].get(recipe_path.name)
        if member != "sha256:" + hashlib.sha256(raw_recipe).hexdigest():
            raise ValueError(f"{recipe_path.as_posix()} 原文 SHA-256 与组件包清单不一致")
    # The optional author lock names its target recipe. This does not authenticate its contents.
    lock = recipe_path.with_name("deps.lock.json")
    if lock in files and read_object(lock).get("recipe_digest") != expected:
        raise ValueError(f"{lock.as_posix()} 与目录 recipe_digest 不一致")


def _component_package_files(root: Path, item: dict[str, Any]) -> set[Path]:
    label = f"组件 {item.get('id', '?')}"
    files: set[Path] = set()

    def include(value: str, base: Path = Path()) -> None:
        relative = base.joinpath(*safe_relative_path(value).parts)
        source = root / relative
        if relative.parts[:1] != ("components",) or source.resolve() != source:
            raise ValueError(f"{label} 的文件引用须位于本地 components/ 内且不能是链接: {relative}")
        if not source.is_file():
            raise ValueError(f"{label} 缺少本地文件: {relative.as_posix()}；请从完整市场目录重新导出")
        files.add(relative)

    # Include declared local file references, also older optional signature names.
    for field, value in item.items():
        if field.endswith("_file") and value is not None:
            if not isinstance(value, str):
                raise TypeError(f"{label} 的 {field} 必须为相对文件路径")
            include(value)
    package = None
    if manifest := item.get("package_manifest_file"):
        path = Path(manifest)
        raw_manifest = (_read_package_binding_bytes(root, path) if "recipe_digest" in item
                        else (root / path).read_bytes())
        try:
            document = json.loads(raw_manifest)
        except ValueError as exc:
            raise ValueError(f"{label} 的 {manifest} 不是有效 JSON: {exc}") from exc
        if not isinstance(document, dict) or not isinstance(document.get("files"), dict):
            raise TypeError(f"{label} 的 {manifest} 缺少 files 映射")
        for member in document["files"]:
            include(member, path.parent)
        package = (path, document)
    # These optional local sidecars are not catalog refs or manifest payload members.
    package_dir = Path(item["recipe_file"]).parent
    for name in ("deps.lock.json", "package.manifest.maintainer.sig"):
        if (root / package_dir / name).exists():
            include(name, package_dir)
    _check_recipe_binding(root, item, files, package)
    return files


def _component_materials(root: Path, catalog: dict[str, Any]) -> set[Path]:
    """Collect local package materials, never the upstream artifacts named in a recipe."""
    components = catalog.get("components", [])  # Catalogs predating components have none.
    if not isinstance(components, list):
        raise TypeError("catalog.components 必须为列表")
    root = root.resolve()
    files: set[Path] = set()
    for item in components:
        if not isinstance(item, dict) or not isinstance(item.get("recipe_file"), str):
            raise TypeError("catalog 组件条目缺少 recipe_file 路径")
        files.update(_component_package_files(root, item))
    return files


def _parse_catalog(data: bytes) -> dict[str, Any]:
    catalog = json.loads(data)
    if not isinstance(catalog, dict):
        raise TypeError("catalog.json 必须为 JSON 对象")
    return catalog


def _parse_generated_at(catalog: dict[str, Any]) -> datetime:
    raw = str(catalog.get("generated_at", "")).strip()
    if not raw:
        raise ValueError("catalog 缺少 generated_at 时间戳")
    normalized = raw.replace("Z", "+00:00")
    return datetime.fromisoformat(normalized)


def snapshot_age_hours(catalog: dict[str, Any], *, now: datetime | None = None) -> float:
    """快照相对当前时间的小时数（UTC）。"""
    now = now or datetime.now(UTC)
    generated = _parse_generated_at(catalog)
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=UTC)
    return max(0.0, (now - generated).total_seconds() / 3600)


def is_snapshot_fresh(
    catalog: dict[str, Any],
    *,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
) -> tuple[bool, float]:
    """新鲜度比对：返回 ``(fresh, age_hours)``；超龄即陈旧。"""
    age = snapshot_age_hours(catalog, now=now)
    return age <= max_age_hours, age


def verify_snapshot(
    snapshot_dir: Path,
    *,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
    require_fresh: bool = False,
) -> tuple[bool, list[str]]:
    """复核离线快照：签名 fail-closed 缺失即拒绝；新鲜度按策略给出陈旧告警/拒绝。

    返回 ``(ok, findings)``。缺 ``catalog.json.sig`` / 签名无效 / catalog 缺失、已索引组件材料不齐或已声明的配方摘要不符为
    错误级 findings；陈旧仅在 ``require_fresh=True`` 时阻断，否则仅告警。
    """
    findings: list[str] = []
    catalog_path = snapshot_dir / "catalog.json"
    signature_path = snapshot_dir / "catalog.json.sig"
    if not catalog_path.is_file():
        findings.append("快照缺少 catalog.json（离线索引不可信）")
        return False, findings
    if not signature_path.is_file():
        # P1-2：缺签名 fail-closed——缺签名时离线索引不可信，不得静默回退为可信。
        findings.append("快照缺少 catalog.json.sig（fail-closed，拒绝把离线索引视为可信）")
        return False, findings
    data = catalog_path.read_bytes()
    ok, root_or_reason = verify_against_roots(snapshot_dir, data, signature_path.read_bytes())
    if not ok:
        if root_or_reason == _MISSING_TRUST_ROOT_REASON:
            findings.append("快照未配置受信公钥，无法复核目录签名（拒绝离线使用）")
        else:
            findings.append("快照 catalog.json.sig 未覆盖当前 catalog.json（签名无效，拒绝离线使用）")
        return False, findings
    try:
        catalog = _parse_catalog(data)
        _component_materials(snapshot_dir, catalog)
    except (ValueError, TypeError, OSError) as exc:
        return False, [f"目录签名有效，但快照的本地组件材料无效: {exc}"]
    try:
        fresh, age = is_snapshot_fresh(catalog, max_age_hours=max_age_hours, now=now)
    except ValueError as exc:
        findings.append(f"快照时间戳非法: {exc}")
        return False, findings
    if not fresh:
        message = f"快照陈旧：已发布 {age:.1f} 小时（阈值 {max_age_hours} 小时）"
        if require_fresh:
            findings.append(message + "（--require-fresh：拒绝使用陈旧快照）")
        else:
            findings.append("warning: " + message + "（可在线刷新；不阻断签名复核）")
    if any(not finding.startswith("warning: ") for finding in findings):
        return False, findings
    return True, findings


def export_snapshot(registry: Path, destination: Path) -> Path:
    """从本地市场复制快照；组件只取本地登记材料，不联网或执行配方。"""
    # Never merge into an older snapshot: withdrawn items and optional sidecars would survive.
    target = destination.resolve()
    source_root = registry.resolve()
    if target == source_root or any(
        target.is_relative_to(source_root / name) for name in (*SNAPSHOT_ENTRIES, "components")
    ):
        raise ValueError("输出目录不能位于待复制的市场材料中；请指定新的快照目录")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("输出目录须为新目录或空目录；已有内容未改动")
    # Preflight all referenced component materials before writing anything to the destination.
    for name in SNAPSHOT_FILES:
        if not (registry / name).is_file():
            raise ValueError(f"市场源缺少 {name}；不能导出快照")
    catalog = _parse_catalog((registry / "catalog.json").read_bytes())
    component_files = _component_materials(registry, catalog)
    destination.mkdir(parents=True, exist_ok=True)
    for name in SNAPSHOT_FILES:
        shutil.copyfile(registry / name, destination / name)
    for name in SNAPSHOT_ENTRIES:
        source = registry / name
        if source.is_dir():
            shutil.copytree(source, destination / name)
    for relative in sorted(component_files):
        (destination / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(registry / relative, destination / relative)
    return destination
