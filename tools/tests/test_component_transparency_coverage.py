"""B4-10：组件创作者签名透明日志覆盖率判据的回归（含两条反向断言）。

补录前实测：`signing_transparency.jsonl` 105 条、`component` 命中 **0**，
而 36 个组件都带 `package.manifest.creator.sig` —— 信任链缺口，且
`check_transparency.py` 当时只校验格式不校验覆盖率，对 CI 完全隐形。

本文件锁定：
- 判据必须红在「有签名但无日志条目」上（装回缺口必红）；
- **空集合必须红**（扫不到任何组件签名时不得恒绿）；
- 覆盖率口径含 `evidence_sha256` ⇒ 重签了却没写日志同样红；
- 真实仓在补录后必须绿（否则判据恒红同样无用）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from check_transparency import (
    COMPONENT_SIGNATURE_NAME,
    LOG_NAME,
    check_component_signature_coverage,
    component_evidence,
    component_signature_files,
    covered_keys,
    load_log_entries,
)

_REGISTRY = Path(__file__).resolve().parents[2]


def _isolated_registry(tmp_path: Path) -> Path:
    """把真实 components/ 与日志拷进隔离目录，测试不写真实仓。"""
    registry = tmp_path / "registry"
    shutil.copytree(_REGISTRY / "components", registry / "components")
    shutil.copyfile(
        _REGISTRY / LOG_NAME, registry / LOG_NAME
    )
    return registry


def _drop_entry_for(registry: Path, manifest_rel: str) -> None:
    """从日志里删掉指定清单对应的那条 component 条目（模拟「签名存在但没入账」）。"""
    log = registry / LOG_NAME
    kept = [
        line
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.strip()
        and json.loads(line).get("package_manifest_file") != manifest_rel
    ]
    log.write_text("".join(line + "\n" for line in kept), encoding="utf-8", newline="\n")


def test_real_registry_has_component_signatures() -> None:
    """夹具本身的有效性：真实仓必须扫得到组件创作者签名。"""
    signatures = component_signature_files(_REGISTRY)
    assert signatures, "真实仓 components/** 下扫不到任何创作者签名，夹具失效"
    assert all(p.name == COMPONENT_SIGNATURE_NAME for p in signatures)


def test_real_registry_passes_after_backfill() -> None:
    """补录后真实仓必须绿 —— 判据不能恒红。"""
    assert check_component_signature_coverage(_REGISTRY) == []


def test_component_entries_exist_in_log() -> None:
    """补录后日志里必须真有 component 条目（补录前是 0 条）。"""
    entries = load_log_entries(_REGISTRY / LOG_NAME)
    component_entries = [e for e in entries if e.get("package_type") == "component"]
    assert component_entries, "日志里没有 component 条目 —— 补录没有落到盘上"
    assert covered_keys(entries), "component 条目缺覆盖率三元组，无法被覆盖率判据认出"


def test_missing_log_entry_for_one_component_is_red(tmp_path: Path) -> None:
    """★ 反向断言①：拿掉任一组件的日志条目，覆盖率判据必须红。"""
    registry = _isolated_registry(tmp_path)
    record = component_evidence(registry)[0]
    _drop_entry_for(registry, str(record["package_manifest_file"]))
    findings = check_component_signature_coverage(registry)
    assert findings, "去掉日志条目后判据仍然绿 —— 守卫不是真判据"
    assert any(str(record["package_id"]) in finding for finding in findings)


def test_empty_scan_surface_is_red(tmp_path: Path) -> None:
    """★ 反向断言②：扫描面为空必须红（空集合不得恒绿）。"""
    registry = tmp_path / "registry"
    (registry / "components").mkdir(parents=True)
    findings = check_component_signature_coverage(registry)
    assert findings, "扫不到任何组件签名时判据恒绿 —— 等于没有判据"
    assert any("扫描面为空" in finding for finding in findings)


def test_resigned_manifest_without_log_entry_is_red(tmp_path: Path) -> None:
    """重签（清单字节变化）但没写日志 ⇒ 证据哈希对不上，必须红。

    否则日志会声称一个盘上已不存在的签名。
    """
    registry = _isolated_registry(tmp_path)
    record = component_evidence(registry)[0]
    manifest = registry / str(record["package_manifest_file"])
    manifest.write_bytes(manifest.read_bytes() + b" ")
    findings = check_component_signature_coverage(registry)
    assert findings, "清单字节变了但日志没跟上，判据仍然绿"
    assert any(str(record["package_id"]) in finding for finding in findings)


def test_plugin_entries_do_not_count_as_component_coverage(tmp_path: Path) -> None:
    """把 component 条目的 package_type 改成 plugin ⇒ 不得算作组件覆盖率。"""
    registry = _isolated_registry(tmp_path)
    record = component_evidence(registry)[0]
    log = registry / LOG_NAME
    rewritten = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("package_manifest_file") == record["package_manifest_file"]:
            entry["package_type"] = "plugin"
        rewritten.append(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    log.write_text("".join(rewritten), encoding="utf-8", newline="\n")
    findings = check_component_signature_coverage(registry)
    assert findings, "plugin 条目冒充了组件覆盖率"
    assert any(str(record["package_id"]) in finding for finding in findings)


def test_backfill_is_idempotent(tmp_path: Path) -> None:
    """追溯补录必须幂等：已有等价条目时不再追加。"""
    import sign_component

    registry = _isolated_registry(tmp_path)
    before = (registry / LOG_NAME).read_text(encoding="utf-8")
    assert sign_component.backfill_log(registry) == 0
    assert (registry / LOG_NAME).read_text(encoding="utf-8") == before


def test_backfill_refuses_unverifiable_signature(tmp_path: Path) -> None:
    """验不过的签名不得被补录成「已签」（拒绝在审计账本里写假记录）。"""
    import sign_component

    registry = _isolated_registry(tmp_path)
    record = component_evidence(registry)[0]
    signature = registry / str(record["package_manifest_file"])
    signature = signature.parent / COMPONENT_SIGNATURE_NAME
    signature.write_bytes(b"\x00" * 64)
    log = registry / LOG_NAME
    kept = [
        line
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.strip()
        and json.loads(line).get("package_manifest_file") != record["package_manifest_file"]
    ]
    log.write_text("".join(line + "\n" for line in kept), encoding="utf-8", newline="\n")
    with pytest.raises(SystemExit, match="验不过"):
        sign_component.backfill_log(registry)


def test_logged_entry_matches_on_disk_signature_evidence() -> None:
    """签名和补录条目的字段都必须与盘上的证据逐项一致。"""
    entries = load_log_entries(_REGISTRY / LOG_NAME)
    by_manifest = {
        str(e.get("package_manifest_file")): e
        for e in entries
        if e.get("package_type") == "component"
    }
    for record in component_evidence(_REGISTRY):
        entry = by_manifest.get(str(record["package_manifest_file"]))
        assert entry is not None, f"{record['package_manifest_file']} 没有 component 条目"
        assert entry["evidence_sha256"] == record["evidence_sha256"]
        assert entry["creator_fingerprint"] == record["creator_fingerprint"]
        assert entry["package_id"] == record["package_id"]
        assert entry["version"] == record["version"]
        assert entry["creator_username"] == record["creator_username"]
        assert entry["creator_signature_file"].endswith(COMPONENT_SIGNATURE_NAME)
        assert entry["operation"] in {"sign-component", "backfill-component-signature"}
        if entry["operation"] == "backfill-component-signature":
            assert "追溯补录" in str(entry["note"])
