import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify_components_runnable as verifier


class TestComponentSpawnFailureReport(unittest.TestCase):
    def test_spawn_failures_keep_other_component_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            root = work / "components"
            names = ("a-install-blocked", "b-run-blocked", "c-worker-timeout", "d-healthy")
            settings = {"smoke": {"expect": ["ok"]}}
            for name in names:
                component = root / name
                component.mkdir(parents=True)
                (component / "recipe.json").write_text(json.dumps(settings), encoding="utf-8")
                (work / "fake-results" / name).mkdir(parents=True)

            seen = []

            def fake_run(argv, cwd, timeout):
                action = argv[4]
                self.assertEqual(cwd, work)
                name = Path(argv[6]).parent.name if action == "install-recipe" else Path(argv[6]).name
                seen.append((name, action))
                if action == "install-recipe":
                    if name == names[0]:
                        raise FileNotFoundError("OWNED_SYNTHETIC_PATH_HINT")
                    result = work / "fake-results" / name
                    return subprocess.CompletedProcess(argv, 0, f"安装到：{result}", "")
                self.assertEqual(action, "run")
                if name == names[1]:
                    raise PermissionError("OWNED_SYNTHETIC_ERROR_HINT")
                if name == names[2]:
                    raise subprocess.TimeoutExpired(argv, timeout)
                self.assertEqual(name, names[3])
                return subprocess.CompletedProcess(argv, 0, '{"ok": true}', "")

            with patch.object(verifier, "_run", side_effect=fake_run):
                report = verifier.verify_all(root)

        self.assertFalse(report.ok)
        self.assertEqual(report.installed, list(names[1:]))
        self.assertEqual(report.ran_ok, [names[3]])
        self.assertEqual(report.evidence_level, {
            **dict.fromkeys(names[:3], "not_completed"), names[3]: "declared_worker_smoke",
        })
        self.assertEqual(report.failures, [
            (names[0], "装配", "宿主命令调用失败；后续组件继续验证"),
            (names[1], "运行", "宿主命令调用失败；后续组件继续验证"),
            (names[2], "运行", "超时：限时 300 秒，后续组件继续验证"),
        ])
        self.assertEqual(seen, [
            (names[0], "install-recipe"), (names[1], "install-recipe"), (names[1], "run"),
            (names[2], "install-recipe"), (names[2], "run"),
            (names[3], "install-recipe"), (names[3], "run"),
        ])
