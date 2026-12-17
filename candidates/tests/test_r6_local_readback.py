from pathlib import Path

from test_document_confirmed_generation import (
    decision,
    extract,
    file_state,
    independent_read,
    receipt,
    review,
)

# Register the fixture through pytest; helpers are ordinary imports.
pytest_plugins = ("test_document_confirmed_generation",)


def test_user_config_edit_after_manifest_does_not_replace_a(workbench):
    extract(workbench, host_run_id="r6-A")
    path, generation, before = receipt(workbench)
    old = file_state(path)
    _, cfg_path, _, _ = workbench
    project = Path(cfg_path)
    touched = []

    def latest_preferences():
        if touched:
            return False
        if any(p.parent != path for p in path.parent.glob("*/manifest.json")):
            project.write_bytes(
                project.read_bytes()
                + b"\n# user saved project notes before activation\n"
            )
            touched.append(True)
        return False

    outcome = extract(
        workbench, "1402", host_run_id="r6-B", should_stop=latest_preferences
    )
    newpath, manifest, after = receipt(workbench)
    assert touched == [True]
    assert before == after, (
        generation["host_run_id"],
        manifest["host_run_id"],
        outcome.get("confirmed_generation"),
    )
    assert path == newpath and file_state(path) == old
    independent_read(path, "1401", False)


def test_extra_local_notes_do_not_make_unreadable_current(workbench):
    stable = extract(workbench, host_run_id="r6-A")
    path, _, before = receipt(workbench)
    original = file_state(path)
    sheet = decision(path)
    written = []

    def owned_progress(name, result):
        if name == "export":
            note = Path(result["files"]["summary"]).parent.parent / "desktop-notes.txt"
            assert note.parent != path
            note.write_text(
                "Local notes for the in-progress PDF batch.", encoding="utf-8"
            )
            written.append(note)

    outcome = extract(workbench, "1402", host_run_id="r6-B", callback=owned_progress)
    assert len(written) == 1
    pointer_after = (path.parents[1] / "current.json").read_bytes()
    if pointer_after != before:
        reopen = review(workbench, outcome["confirmed_generation"], sheet)
        assert reopen["ok"] is False and "确认件不完整" in reopen["error"]["message"], (
            reopen
        )
        assert file_state(path) == original
        raise AssertionError(
            "B marked confirmed but producer review rejected its current generation as incomplete"
        )
    assert file_state(path) == original
    assert (
        review(workbench, stable["confirmed_generation"], sheet)["result"]["accepted"]
        == 1
    )
