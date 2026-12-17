"""Runtime provenance and evidence levels must not turn import checks into OCR claims."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import component_runtime_evidence as origin
import verify_components_runnable as verifier


def test_installed_commit_requires_matching_code_and_a_git_commit(tmp_path, monkeypatch):
    mod = tmp_path / "omnicrawler/__init__.py"
    commit = "12" * 20
    direct = {"vcs_info": {"vcs": "git", "commit_id": commit},
              "url": "https://private-token@example.invalid/"}
    dist = SimpleNamespace(locate_file=lambda p: tmp_path / p, read_text=lambda p: json.dumps(direct))
    monkeypatch.setattr(origin.metadata, "distribution", lambda n: dist)
    assert origin._installed_commit(mod) == commit
    assert origin._installed_commit(tmp_path / "other/__init__.py") is None
    direct["vcs_info"]["commit_id"] = "main"
    assert origin._installed_commit(mod) is None
    direct.clear()
    assert origin._installed_commit(mod) is None


def test_provenance_is_bound_to_actual_bytes_and_platform(tmp_path, monkeypatch):
    catalog = tmp_path / "catalog.json"
    catalog.write_bytes(b"catalog")
    monkeypatch.setitem(sys.modules, "omnicrawler", SimpleNamespace(__file__=str(tmp_path/"module.py"), __version__="1.3.1"))
    monkeypatch.setattr(origin, "_checkout", lambda path: ("a"*40 if path == catalog else None, False))
    monkeypatch.setattr(origin, "_installed_commit", lambda path: "b"*40)
    got = origin.provenance(catalog)
    assert got["catalog_sha256"] == "652f55016243bf1b9f1bbea46d5749ef892dbe394e46de9d66ab1aacf0b4af57"
    assert got["host_commit"] == "b"*40 and got["market_commit"] == "a"*40
    assert got["host_version"] == "1.3.1" and got["machine"] and got["python_abi"]
    assert str(tmp_path) not in json.dumps(got)


@pytest.mark.parametrize("actual,dirty", [("a"*40, False), (None, None), ("b"*40, True)])
def test_pin_mismatch_unknown_or_dirty_fails_without_downloads(tmp_path, monkeypatch, actual, dirty):
    (tmp_path/"components").mkdir()
    monkeypatch.setattr(verifier, "provenance", lambda _: {"host_commit":actual, "host_tracked_dirty":dirty})
    monkeypatch.setattr(verifier, "verify_all", lambda _: pytest.fail("must not start downloads"))
    out = tmp_path/"report.json"
    assert verifier.main(["--root", str(tmp_path/"components"), "--expected-host-commit", "b"*40,
                          "--report", str(out)]) == 1
    data=json.loads(out.read_bytes())
    assert not data["ok"] and data["evidence_level"] == {}


def test_runnable_report_distinguishes_install_entry_and_worker(tmp_path, monkeypatch):
    root = tmp_path/"components"
    for name, settings in {
        "data": {"smoke": {"skip_run": True}},
        "exe": {"smoke": {"entry_exists": True}, "entry": {"path": "engine"}},
        "ocr-mock": {"smoke": {"payload": {}, "expect": ["ok","module"]}},
        "builtin": {"artifacts":[{"source": "builtin"}]},
    }.items():
        loc=root/name
        loc.mkdir(parents=True)
        (loc/"recipe.json").write_text(json.dumps(settings))
    dest = tmp_path / "fake-installed"
    dest.mkdir()
    (dest/"engine").write_text("")
    (dest/"engine").chmod(0o755)
    def cli(argv, cwd, timeout):
        assert argv[:4] == [sys.executable, "-m", "omnicrawler", "components"]
        stdout = f"安装到：{dest}" if argv[4]=="install-recipe" else '{"ok": true, "module": "test"}'
        return subprocess.CompletedProcess(argv, 0, stdout, "")
    monkeypatch.setattr(verifier, "_run", cli)
    report = verifier.verify_all(root)
    assert report.ok
    assert report.evidence_level == {"data": "installation_only", "exe": "entry_only",
                                    "ocr-mock": "declared_worker_smoke", "builtin": "not_run_builtin"}


def test_smoke_ok_requires_literal_json_boolean():
    check = verifier._verify_expect
    expected = ["ok", "module"]
    assert check(expected, json.dumps({"ok": True, "module": "owned-fixture"})) == []
    for malformed in ("false", "true", 1, 0, None, ["success"]):
        assert check(expected, json.dumps({"ok": malformed, "module": "owned-fixture"})) == [
            "组件结果中的 ok 必须是 JSON 布尔值"
        ]

    # Keep genuine failure details and existing missing-key diagnostics.
    assert check(expected, '{"ok":false,"stage":"worker","error":"owned failure"}') == [
        "[worker] owned failure"
    ]
    assert check(expected, '{"module":"owned-fixture"}') == ["结果缺少期望的键：ok"]
    # Legacy smoke with no ok declaration can still assert other truthy fields.
    assert check(["module"], '{"module":{"name":"owned-fixture"}}') == []
    assert check(["module"], '{"ok":"false","module":"owned-fixture"}') == [
        "组件结果中的 ok 必须是 JSON 布尔值"
    ]
