import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from catalog_lib.snapshot import _component_materials


class TestSnapshotRecipeManifestBinding(unittest.TestCase):
    def test_exact_recipe_bytes_for_declared_manifest_and_legacy_without_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            prefix = Path("components/text/sample")
            recipe = prefix / "recipe.json"
            manifest = prefix / "package.manifest.json"
            (root / prefix).mkdir(parents=True)
            original = b'{"name":"sample","version":"1"}'
            same_meaning = b'{ "version": "1", "name": "sample" }'
            self.assertEqual(json.loads(original), json.loads(same_meaning))
            (root / recipe).write_bytes(original)
            entry = {
                "id": "sample", "version": "1",
                "recipe_file": recipe.as_posix(),
                "recipe_digest": hashlib.sha256(original).hexdigest(),
                "package_manifest_file": manifest.as_posix(),
            }
            manifest_doc = {
                "schema_version": 1, "package_type": "component",
                "package_id": "sample", "version": "1",
                "files": {"recipe.json": "sha256:" + hashlib.sha256(original).hexdigest()},
            }
            local_manifest = root / manifest
            local_manifest.write_text(json.dumps(manifest_doc), encoding="utf-8")
            self.assertEqual(_component_materials(root, {"components": [entry]}), {recipe, manifest})

            (root / recipe).write_bytes(same_meaning)
            with self.assertRaisesRegex(ValueError, "原文 SHA-256"):
                _component_materials(root, {"components": [entry]})
            self.assertEqual((root / recipe).read_bytes(), same_meaning)

            legacy = dict(entry)
            del legacy["package_manifest_file"]
            self.assertEqual(_component_materials(root, {"components": [legacy]}), {recipe})

            (root / recipe).write_bytes(original)
            for changed in ({"schema_version": True}, {"package_type": "template"},
                            {"package_id": "different"}, {"version": "2"}):
                with self.subTest(changed=changed):
                    local_manifest.write_text(json.dumps({**manifest_doc, **changed}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "组件包身份"):
                        _component_materials(root, {"components": [entry]})
