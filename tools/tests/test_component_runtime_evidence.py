"""Runtime provenance and evidence levels must not turn import checks into OCR claims."""
import hashlib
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
    monkeypatch.setattr(origin, "_checkout", lambda path: ("a"*40, False, True)
                        if path == catalog else (None, None, False))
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
    assert report.scanned_recipe_raw_sha256 == {
        name: hashlib.sha256((root / name / "recipe.json").read_bytes()).hexdigest()
        for name in ("data", "exe", "ocr-mock", "builtin")
    }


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


@pytest.mark.parametrize(
    "tracked,sha_status,git_status,pin,allowed,expected_source",
    [
        pytest.param(True, True, None, True, False, "tracked_checkout", id="tracked-status-unknown"),
        pytest.param(True, True, " M synthetic.py", True, False, "tracked_checkout", id="tracked-dirty"),
        pytest.param(True, True, "", True, True, "tracked_checkout", id="tracked-clean"),
        pytest.param(False, False, None, True, True, "installed_vcs", id="installed-vcs"),
        pytest.param(True, False, None, True, False, "tracked_checkout", id="tracked-origin-not-installed"),
        pytest.param(True, True, None, False, True, "tracked_checkout", id="unpinned-unchanged"),
    ],
)
def test_exact_pin_needs_clean_tracked_checkout_or_bound_install(
    tmp_path, monkeypatch, tracked, sha_status, git_status, pin, allowed, expected_source,
):
    root = tmp_path / "components"
    root.mkdir()
    package = tmp_path / "omnicrawler" / "__init__.py"
    commit = "b" * 40
    monkeypatch.setitem(
        sys.modules, "omnicrawler", SimpleNamespace(__file__=str(package), __version__="1.3.2"),
    )

    def fake_git(directory, *args):
        if tuple(args) == ("rev-parse", "--show-toplevel"):
            return str(tmp_path) if tracked and directory == package.parent else None
        if tuple(args) == ("ls-files", "--", ":(literal)omnicrawler/__init__.py"):
            return "omnicrawler/__init__.py"
        if tuple(args) == ("rev-parse", "HEAD"):
            return commit if sha_status else None
        if tuple(args) == ("status", "--porcelain", "--untracked-files=no"):
            return git_status
        pytest.fail("unexpected fixture git query")

    def fake_distribution(name):
        assert not tracked, "a detected checkout must not fall back to installed metadata"
        assert name == "omnicrawler-platform"
        direct = {"vcs_info": {"vcs": "git", "commit_id": commit}}
        return SimpleNamespace(locate_file=lambda p: tmp_path / p, read_text=lambda _: json.dumps(direct))

    calls = []

    def no_artifacts(path):
        calls.append(path)
        return verifier.VerifyReport()

    monkeypatch.setattr(
        origin, "platform",
        SimpleNamespace(system=lambda: "fixture", machine=lambda: "fixture", python_version=lambda: "fixture"),
    )
    monkeypatch.setattr(origin, "_git", fake_git)
    monkeypatch.setattr(origin.metadata, "distribution", fake_distribution)
    monkeypatch.setattr(verifier, "verify_all", no_artifacts)
    out = tmp_path / "report.json"
    args = ["--root", str(root), "--report", str(out)]
    if pin:
        args.extend(("--expected-host-commit", commit))
    assert verifier.main(args) == (0 if allowed else 1)
    assert calls == ([root] if allowed else [])
    data = json.loads(out.read_bytes())
    assert data["provenance"]["host_commit_source"] == expected_source
    assert data["provenance"]["host_tracked_dirty"] is (None if git_status is None else bool(git_status))
    assert data["ok"] is allowed and data["evidence_level"] == {} and data["ran_ok"] == []


@pytest.mark.parametrize("listed,allowed", [pytest.param(None, False, id="tracking-query-failed"),
                                           pytest.param("", True, id="confirmed-untracked")])
def test_pinned_bound_install_needs_known_untracked_or_outside_checkout(tmp_path, monkeypatch, listed, allowed):
    root = tmp_path / "components"
    root.mkdir()
    package = tmp_path / "omnicrawler" / "__init__.py"
    commit = "b" * 40
    monkeypatch.setitem(
        sys.modules, "omnicrawler", SimpleNamespace(__file__=str(package), __version__="1.3.2"),
    )
    monkeypatch.setattr(
        origin, "platform",
        SimpleNamespace(system=lambda: "fixture", machine=lambda: "fixture", python_version=lambda: "fixture"),
    )

    def fake_git(directory, *args):
        if args == ("rev-parse", "--show-toplevel"):
            return str(tmp_path) if directory == package.parent else None
        if args == ("ls-files", "--", ":(literal)omnicrawler/__init__.py"):
            return listed
        if args == ("ls-files", "--error-unmatch", "--", "omnicrawler/__init__.py"):
            return None  # Prior adapter did not distinguish a failed query from a successful empty listing.
        pytest.fail("unexpected fixture git query")

    distribution_calls = []

    def fake_distribution(name):
        distribution_calls.append(name)
        metadata = {"vcs_info": {"vcs": "git", "commit_id": commit}}
        return SimpleNamespace(locate_file=lambda p: tmp_path / p, read_text=lambda _: json.dumps(metadata))

    verify_calls = []

    def no_artifacts(path):
        verify_calls.append(path)
        return verifier.VerifyReport()

    monkeypatch.setattr(origin, "_git", fake_git)
    monkeypatch.setattr(origin.metadata, "distribution", fake_distribution)
    monkeypatch.setattr(verifier, "verify_all", no_artifacts)
    out = tmp_path / "report.json"
    args = ["--root", str(root), "--report", str(out)]
    assert verifier.main([*args, "--expected-host-commit", commit]) == (0 if allowed else 1)
    assert verify_calls == ([root] if allowed else [])
    assert distribution_calls == (["omnicrawler-platform"] if allowed else [])
    data = json.loads(out.read_bytes())
    assert data["provenance"]["host_commit_source"] == ("installed_vcs" if allowed else "ambiguous_checkout")
    assert data["provenance"]["host_tracked_dirty"] is None and data["evidence_level"] == {}
    verify_calls.clear()
    assert verifier.main(args) == 0 and verify_calls == [root]
