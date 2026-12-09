from fnmatch import fnmatchcase
from pathlib import Path

import yaml


def test_catalog_site_deploy_tracks_inputs_not_directory_tooling() -> None:
    repo = Path(__file__).resolve().parents[2]
    trigger = yaml.load((repo / ".github/workflows/deploy-pages.yml").read_text(encoding="utf-8"),
                        Loader=yaml.BaseLoader)["on"]
    assert "workflow_dispatch" in trigger
    assert trigger["push"]["branches"] == ["main"]
    paths = trigger["push"]["paths"]

    for needed in ("catalog.json", "catalog.json.sig", "keys/plugin_trust.pub.pem",
                   "templates/example/listing.md", "components/convert/demo/listing.md",
                   "assets/branding/lockup/example.svg", "tools/discovery/build.py",
                   "tools/generate_discovery_page.py", "tools/catalog_lib/listing.py",
                   "tools/catalog_lib/signing.py", "tools/core_compatibility.py"):
        assert any(fnmatchcase(needed, pattern) for pattern in paths), needed
    for unrelated in ("tools/catalog_lib/schema.py", "tools/catalog_lib/build.py",
                      "tools/tests/test_catalog_deprecation.py", "CATALOG_SCHEMA.md"):
        assert not any(fnmatchcase(unrelated, pattern) for pattern in paths), unrelated
