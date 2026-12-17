"""P1-2：离线快照签名 fail-closed 校验与新鲜度比对负样例。"""
from __future__ import annotations

import hashlib
import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import snapshot_catalog
from catalog_lib.signing import sign_bytes
from catalog_lib.snapshot import export_snapshot, is_snapshot_fresh, verify_snapshot
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _make_root(
    tmp_path: Path, *, generated_at: datetime, components: list[dict] | None = None,
) -> tuple[Path, Ed25519PrivateKey]:
    private = Ed25519PrivateKey.generate()
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    (tmp_path / "keys").mkdir(parents=True, exist_ok=True)
    (tmp_path / "keys" / "plugin_trust.pub.pem").write_bytes(public_pem)
    catalog = {"schema_version": 1, "generated_at": generated_at.isoformat(),
               "sequence": 1, "plugins": [], "templates": []}
    if components is not None:
        catalog["components"] = components
    catalog_bytes = (json.dumps(catalog, sort_keys=True, ensure_ascii=False) + "\n").encode()
    (tmp_path / "catalog.json").write_bytes(catalog_bytes)
    (tmp_path / "catalog.json.sig").write_bytes(
        sign_bytes(catalog_bytes, private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    )
    return tmp_path, private


def test_valid_fresh_snapshot_passes(tmp_path: Path) -> None:
    root, _ = _make_root(tmp_path, generated_at=datetime.now(UTC))
    ok, findings = verify_snapshot(root)
    assert ok, findings


def test_missing_signature_is_fail_closed(tmp_path: Path) -> None:
    root, _ = _make_root(tmp_path, generated_at=datetime.now(UTC))
    (root / "catalog.json.sig").unlink()
    ok, findings = verify_snapshot(root)
    assert not ok
    assert any("catalog.json.sig" in item for item in findings)


def test_tampered_catalog_rejected(tmp_path: Path) -> None:
    root, _ = _make_root(tmp_path, generated_at=datetime.now(UTC))
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    catalog["sequence"] = 99
    (root / "catalog.json").write_text(
        json.dumps(catalog, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    ok, findings = verify_snapshot(root)
    assert not ok
    assert any("签名无效" in item or "未覆盖" in item for item in findings)


def test_stale_snapshot_warns_but_does_not_block_without_require_fresh(tmp_path: Path) -> None:
    root, _ = _make_root(tmp_path, generated_at=datetime(2020, 1, 1, tzinfo=UTC))
    ok, findings = verify_snapshot(root, max_age_hours=24 * 30)
    assert ok
    assert any("warning:" in item and "陈旧" in item for item in findings)


def test_stale_snapshot_blocks_when_require_fresh(tmp_path: Path) -> None:
    root, _ = _make_root(tmp_path, generated_at=datetime(2020, 1, 1, tzinfo=UTC))
    ok, findings = verify_snapshot(root, require_fresh=True, max_age_hours=24 * 30)
    assert not ok
    assert any("陈旧" in item and "拒绝使用" in item for item in findings)


def test_is_snapshot_fresh_threshold_boundary() -> None:
    fresh_catalog = {"generated_at": datetime.now(UTC).isoformat()}
    stale_catalog = {"generated_at": (datetime.now(UTC) - timedelta(days=60)).isoformat()}
    assert is_snapshot_fresh(fresh_catalog, max_age_hours=24 * 30)[0]
    assert not is_snapshot_fresh(stale_catalog, max_age_hours=24 * 30)[0]


def test_export_snapshot_copies_core_materials(tmp_path: Path) -> None:
    source, _ = _make_root(tmp_path / "source", generated_at=datetime.now(UTC))
    (source / "authors").mkdir()
    (source / "authors" / "alice.yaml").write_text("username: alice\n", encoding="utf-8")
    dest = tmp_path / "snapshot"
    export_snapshot(source, dest)
    assert (dest / "catalog.json").is_file()
    assert (dest / "catalog.json.sig").is_file()
    assert (dest / "authors" / "alice.yaml").is_file()


@pytest.fixture
def component_market(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    # Only the temporary index is signed. Package materials are inert local fixtures.
    prefix = "components/text/sample/"
    row = {"id": "sample", "recipe_file": prefix + "recipe.json",
           "description_file": prefix + "listing.md", "package_manifest_file": prefix + "package.manifest.json",
           "creator_package_signature_file": prefix + "package.manifest.creator.sig",
           "creator_signature_file": None}  # Older catalogs could omit optional references.
    source, _ = _make_root(tmp_path / "market", generated_at=datetime.now(UTC), components=[row])
    materials = {
        "recipe.json": b'{"artifacts":[{"source":"remote","url":"https://upstream.invalid/data.whl"}]}\n',
        "listing.md": b"# Offline recipe\n", "examples/local.txt": b"local manifest member\r\n",
        "package.manifest.creator.sig": b"creator fixture", "package.manifest.maintainer.sig": b"maintainer fixture",
        "deps.lock.json": b'{"lock_version":1}\n',
    }
    members = {rel: "sha256:" + hashlib.sha256(materials[rel]).hexdigest()
               for rel in ("recipe.json", "listing.md", "examples/local.txt")}
    materials["package.manifest.json"] = json.dumps({"files": members}).encode()
    files = {prefix + name: data for name, data in materials.items()}
    for name, data in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # Neither local scratchwork nor a coincidentally cached upstream file belongs to the distribution.
    (source / prefix / "unpublished.md").write_bytes(b"draft")
    (source / prefix / "data.whl").write_bytes(b"cache")
    return source, files


def test_author_can_move_and_verify_snapshot_without_source_or_network(
    component_market: tuple[Path, dict[str, bytes]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbid_network(*_args: object, **_kwargs: object) -> None:
        pytest.fail("snapshot copy/verify must not resolve or connect to upstreams")

    monkeypatch.setattr(socket, "getaddrinfo", forbid_network)
    monkeypatch.setattr(socket.socket, "connect", forbid_network)
    source, expected = component_market
    dest = tmp_path / "快照 copy"
    assert snapshot_catalog.main(["export", "--registry", str(source), "--dest", str(dest)]) == 0
    assert "未下载上游构件" in capsys.readouterr().out
    moved = dest.rename(tmp_path / "moved")
    source.rename(tmp_path / "source-offline")
    actual = {p.relative_to(moved).as_posix(): p.read_bytes()
              for p in (moved / "components").rglob("*") if p.is_file()}
    assert actual == expected
    assert snapshot_catalog.main(["verify", "--snapshot", str(moved), "--require-fresh"]) == 0
    assert "不代表已安装或运行" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["recipe.json", "listing.md", "package.manifest.creator.sig", "examples/local.txt"])
def test_authenticated_index_does_not_hide_a_missing_component_file(
    component_market: tuple[Path, dict[str, bytes]], tmp_path: Path, capsys: pytest.CaptureFixture[str],
    missing: str,
) -> None:
    source, _ = component_market
    relative = "components/text/sample/" + missing
    (source / relative).unlink()
    # The index bytes and genuine test index signature did not change.
    assert snapshot_catalog.main(["verify", "--snapshot", str(source)]) == 1
    output = capsys.readouterr().out
    assert relative in output and "目录签名有效" in output and "[OK]" not in output
    dest = tmp_path / "snapshot"
    assert snapshot_catalog.main(["export", "--registry", str(source), "--dest", str(dest)]) == 1
    output = capsys.readouterr().out
    assert relative in output and "[OK]" not in output and not dest.exists()


def test_export_never_mixes_an_old_component_or_writes_into_the_source(
    component_market: tuple[Path, dict[str, bytes]], tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    source, _ = component_market
    old = tmp_path / "old"
    stale = old / "components" / "old" / "draft.md"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"keep original")
    nested = source / "templates" / "snapshot"
    for dest, reason in ((old, "已有内容未改动"), (nested, "待复制的市场材料")):
        assert snapshot_catalog.main(["export", "--registry", str(source), "--dest", str(dest)]) == 1
        output = capsys.readouterr().out
        assert reason in output and "[OK]" not in output
    assert not nested.exists() and stale.read_bytes() == b"keep original" and not (old / "catalog.json").exists()


@pytest.mark.parametrize(
    ("leaf", "wrong"),
    [
        ("recipe.json", b'{"version":"2"}'),
        ("recipe.json", b"not json"),
        ("deps.lock.json", b"[]"),
        ("deps.lock.json", b'{"packages":["example"]}'),
        ("deps.lock.json", b'{"recipe_digest":"another-recipe"}'),
    ],
)
def test_snapshot_preflight_rejects_mixed_recipe_before_copy(
    tmp_path: Path, leaf: str, wrong: bytes,
) -> None:
    # Exercise the real export preflight only. Export never authenticates the index.
    source = tmp_path / "source"
    package = source / "components/text/sample"
    package.mkdir(parents=True)
    digest = hashlib.sha256(b'{"name":"sample","version":"1"}').hexdigest()
    entry = {"recipe_file": "components/text/sample/recipe.json", "recipe_digest": digest}
    (source / "catalog.json").write_text(json.dumps({"components": [entry]}), encoding="utf-8")
    (source / "catalog.json.sig").write_bytes(b"inert marker for export")
    # A recipe pin, unlike a manifest member hash, is over canonical JSON.
    (package / "recipe.json").write_bytes(b'{ "version": "1", "name": "sample" }\n')
    export_snapshot(source, tmp_path / "without-optional-lock")
    (package / "deps.lock.json").write_text(json.dumps({"recipe_digest": digest}), encoding="utf-8")
    export_snapshot(source, tmp_path / "matching")
    (package / leaf).write_bytes(wrong)
    dest = tmp_path / "mixed"
    with pytest.raises((ValueError, TypeError), match=leaf.replace(".", r"\.")):
        export_snapshot(source, dest)
    assert not dest.exists() and (package / leaf).read_bytes() == wrong
