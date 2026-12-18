import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import Mock, patch

import verify_components_runnable as verifier


class TestComponentRecipeIdPreflight(unittest.TestCase):
    def test_scan_rejects_ambiguous_ids_before_any_work(self):
        root = Mock(spec=Path)
        root.__str__ = Mock(return_value="owned-root")
        first = PurePosixPath("alpha/shared/recipe.json")
        same_id = PurePosixPath("beta/shared/recipe.json")
        different_id = PurePosixPath("beta/other/recipe.json")

        class ReachedWorkspace(Exception):
            pass

        with (
            patch.object(verifier.tempfile, "mkdtemp", side_effect=ReachedWorkspace) as temp,
            patch.object(verifier, "_run", side_effect=AssertionError("unexpected host work")) as run,
        ):
            root.rglob.return_value = []
            empty = verifier.verify_all(root)
            self.assertEqual(empty.failures, [("*", "扫描", "未找到任何组件配方：owned-root")])
            temp.assert_not_called()

            root.rglob.return_value = [same_id, first]
            duplicate = verifier.verify_all(root)
            self.assertFalse(duplicate.ok)
            self.assertEqual(duplicate.failures, [("*", "扫描", "组件配方存在重复 ID，无法归属验证结果")])
            self.assertFalse(duplicate.installed or duplicate.ran_ok or duplicate.skipped or duplicate.evidence_level)
            temp.assert_not_called()

            root.rglob.return_value = [different_id, first]
            with self.assertRaises(ReachedWorkspace):
                verifier.verify_all(root)
            temp.assert_called_once_with(prefix="component-verify-")
            run.assert_not_called()
