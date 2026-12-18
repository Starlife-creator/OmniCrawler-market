import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify_components_runnable as verifier


class TestComponentRecipeTextEncoding(unittest.TestCase):
    def test_unreadable_recipe_does_not_discard_later_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "components"
            bad = root / "category" / "a-bad"
            valid = root / "category" / "b-valid"
            bad.mkdir(parents=True)
            valid.mkdir()
            # With replacement decoding this would instead be counted as a builtin.
            (bad / "recipe.json").write_bytes(
                b'{"description":"\xff","artifacts":[{"source":"builtin"}]}'
            )
            (valid / "recipe.json").write_bytes(b'{"artifacts":[{"source":"builtin"}]}')
            with patch.object(verifier, "_run", side_effect=AssertionError("unexpected host work")) as run:
                result = verifier.verify_all(root)
                run.assert_not_called()

        self.assertFalse(result.ok)
        self.assertEqual(result.failures, [("a-bad", "读取", "配方不是有效的 UTF-8 文本")])
        self.assertEqual([cid for cid, _ in result.skipped], ["b-valid"])
        self.assertEqual(result.evidence_level, {"a-bad": "not_completed", "b-valid": "not_run_builtin"})
        self.assertFalse(result.installed or result.ran_ok)
