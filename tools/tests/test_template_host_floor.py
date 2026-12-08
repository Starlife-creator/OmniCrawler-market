"""Owner-controlled catalog metadata must not widen the signed template minimum."""
from pathlib import Path

import pytest
import yaml

from catalog_lib.schema import _check_template_host_floor


@pytest.mark.parametrize("floor,advertised,ok", [
    ("1.3.1", ">=1.3.1", True), ("1.3.1", ">=1.4.0,<2.0.0", True),
    ("1.3.1", ">=1.3.0", False), ("1.3.1", "<2.0.0", False),
    ("1.3.0", ">=1.3.1", False), (None, ">=1.3.1", False),
    ("1.3.1-rc.1", ">=1.3.1", False),
])
def test_collection_contract_catalog_floor(tmp_path: Path, floor, advertised, ok):
    path = tmp_path / "template.yaml"
    meta = {"id": "fixture/templates"}
    if floor is not None:
        meta["min_core_version"] = floor
    path.write_text(yaml.safe_dump({"template": meta,
        "extract": {"processor_options": {"collection_contract": {"object_array": True}}}}))
    if ok:
        _check_template_host_floor(path, advertised)
    else:
        with pytest.raises(ValueError, match="最低宿主|min_core_version"):
            _check_template_host_floor(path, advertised)


def test_existing_template_without_new_option_needs_no_new_declaration(tmp_path):
    path = tmp_path / "template.yaml"
    path.write_text("template: {id: demo}\n")
    _check_template_host_floor(path, ">=1.0.0")
