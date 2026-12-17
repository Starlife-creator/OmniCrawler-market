"""One data-only contract: exact public builtin bytes, never project authority."""

import builtins
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_confirmed_exact_builtin_never_drops_aliases_after_package_verification(
    tmp_path, monkeypatch,
):
    from omnicrawler_docs.pdfx import normalization

    original = Path(normalization.__file__).parent.parent
    public_bytes = (original / "templates/pdf/entity_master.csv").read_bytes()
    package = tmp_path / "owned-package"
    asset = package / "templates/pdf/entity_master.csv"
    asset.parent.mkdir(parents=True)
    monkeypatch.setattr(normalization, "__file__", str(package / "pdfx/normalization.py"))
    marker = "builtin:pdf/entity_master.csv"
    # The old resolver already accepted this path when the signed tree was
    # intact. Model disappearance after that check, before first content read.
    monkeypatch.setattr(normalization, "resolve_builtin_pdf_reference", lambda _value: asset)

    def config(value=None, *, confirmed=True):
        return SimpleNamespace(
            path=tmp_path / "project.yaml",
            normalization={} if value is None else {"entity_master_csv": value},
            confirmed_rules_only=confirmed,
        )

    previous = tmp_path / "prior"
    previous.mkdir()
    pointer = previous / "current.json"
    report = previous / "report.json"
    state = {pointer: b'{"generation":"A"}\n', report: b'{"records": 1}\n'}
    for old, content in state.items():
        old.write_bytes(content)

    resolve = normalization.EntityResolver.from_config
    with pytest.raises(ValueError, match="内置实体对照表不可用或已改变") as missing:
        resolve(config(marker))
    assert str(tmp_path) not in str(missing.value)

    # Same-sized but changed bytes must not become aliases.
    asset.write_bytes(b" " + public_bytes[1:])
    with pytest.raises(ValueError, match="内置实体对照表不可用或已改变"):
        resolve(config(marker))

    asset.write_bytes(public_bytes)
    real_open = builtins.open
    exact_opens = []

    def observed_open(file, *args, **kwargs):
        if file == asset:
            exact_opens.append(file)
        return real_open(file, *args, **kwargs)

    with monkeypatch.context() as owned:
        owned.setattr(builtins, "open", observed_open)
        assert resolve(config()).aliases == {}
        assert exact_opens == []
        assert resolve(config(marker)).resolve("示例 科技") == "示例科技股份有限公司"
        assert exact_opens == [asset]

    # A reparse point in the package chain is rejected before opening the file.
    default_lstat = Path.lstat
    with monkeypatch.context() as owned:
        def reparse(path):
            info = default_lstat(path)
            if path == asset.parent:
                return SimpleNamespace(st_ino=info.st_ino, st_mode=info.st_mode, st_file_attributes=0x400)
            return info

        owned.setattr(Path, "lstat", reparse)
        owned.setattr(builtins, "open", observed_open)
        with pytest.raises(ValueError, match="内置实体对照表不可用或已改变"):
            resolve(config(marker))
        assert exact_opens == [asset]

    # Exact source reference only. A project file of the same name keeps its
    # existing semantics and is never identified as immutable package data.
    custom = tmp_path / "entity_master.csv"
    custom.write_bytes(b"standard_name,aliases\nLocal Org,Local Alias\n")
    assert resolve(config(str(custom))).resolve("Local Alias") == "Local Org"
    assert resolve(config(marker, confirmed=False)).resolve("示例科技") == "示例科技股份有限公司"
    assert {old: old.read_bytes() for old in state} == state
