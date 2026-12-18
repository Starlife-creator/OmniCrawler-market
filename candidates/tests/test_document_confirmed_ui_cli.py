"""Real unsigned Qt/CLI with explicit opt-in, local synthetic PDF and a Qt file-URI sink."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml
from test_document_confirmed_generation import (
    decision,
    file_state,
    independent_read,
    pdf_bytes,
    receipt,
)

pytest_plugins = ("test_document_confirmed_generation",)


def _cli(call, config, capsys, *command):
    assert call("pdf.cli", {"argv": ["--config", config, *command]}) == {"ok": True}
    return json.loads(capsys.readouterr().out)["result"]


def test_real_workbench_qt_and_cli_share_confirmed_pointer(
    workbench, monkeypatch, capsys, settings_calls
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from omnicrawler.core import runtime_paths
    from omnicrawler_docs.gui_views import document_workbench as gui
    from PySide6.QtCore import QMimeData, QObject, QPointF, Qt, QUrl, Slot
    from PySide6.QtGui import QDesktopServices, QDropEvent
    from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

    call, config, pdf, stock = workbench
    for name in ("_inject_pdf_llm_env", "_confirm_pdf_ai_egress"):
        monkeypatch.setattr(
            gui.DocumentWorkbenchView,
            name,
            lambda self, entry=name: settings_calls.append(entry),
        )
    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    assert "1.1.0" in Path(gui.__file__).parts
    monkeypatch.setattr(
        runtime_paths, "portable_data_root", lambda: pdf.parent.parent / "portable"
    )
    events, chosen_files, opened = [], [], []
    controlled = {"cancel_text": False}
    views = []

    class UriSink(QObject):
        @Slot(QUrl)
        def capture(self, url):
            opened.append(Path(url.toLocalFile()))

    receiver = UriSink()
    QDesktopServices.setUrlHandler("file", receiver, "capture")

    class StageObserver(QObject):
        @Slot(str, object)
        def after_stage(self, name, result):
            events.append(name)
            if name == "text_export" and controlled["cancel_text"]:
                assert Path(result["pages_jsonl"]).is_file(), result
                self.parent()._cancel_btn.click()

    class ObservedWorker(gui._DocumentPipelineWorker):
        def start(self, *args, **kwargs):
            self._qa_observer = StageObserver(self.parent())
            self.stage_finished.connect(
                self._qa_observer.after_stage,
                Qt.ConnectionType.BlockingQueuedConnection,
            )
            return super().start(*args, **kwargs)

    monkeypatch.setattr(gui, "_DocumentPipelineWorker", ObservedWorker)

    def choose(*args):
        return chosen_files.pop(0), "test pdf/selection"

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)

    def wait_for(condition):
        cutoff = time.monotonic() + 30
        while not condition():
            app.processEvents()
            assert time.monotonic() < cutoff
            time.sleep(0.01)
        app.processEvents()

    def view_for(project):
        view = gui.DocumentWorkbenchView()
        views.append(view)
        view.show()
        assert (
            view._confirmed_project is None
        )  # presence of a pointer never arms stock mode
        chosen_files.append(project)
        view._confirm_project_btn.click()
        assert view._confirmed_project == project and not view._ocr_checkbox.isEnabled()
        return view

    def perform(view, source):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(source))])
        event = QDropEvent(
            QPointF(1, 1),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        view.dropEvent(event)
        assert event.isAccepted()
        wait_for(lambda: view._scan_worker is None)
        assert view._state == "ready"
        view._execute_btn.click()
        wait_for(
            lambda: (
                view._worker is not None
                and not view._worker.isRunning()
                and view._state != "running"
            )
        )

    def open_buttons(view):
        opened.clear()
        controls = {
            button.text(): button
            for button in view._result_group.findChildren(QPushButton)
        }
        controls[gui._("打开输出目录")].click()
        controls[gui._("打开 Excel")].click()
        app.processEvents()
        return list(opened)

    try:
        a = view_for(config)
        first = _cli(call, config, capsys, "status", "--confirmed")
        assert first == {"status": "not_confirmed"} and not stock.exists()
        assert not open_buttons(a)

        perform(a, pdf)
        path_a, info, bytes_a = receipt(workbench)
        before = file_state(path_a)
        a._confirmed_status_btn.click()
        assert info["generation"] in a._confirmed_label.text()
        assert info["generation"] in a._result_text.toPlainText()
        assert open_buttons(a) == [
            path_a / "output",
            path_a / "output/extraction_results.xlsx",
        ]
        independent_read(path_a, "1401", reviewed=False)
        read_cli = _cli(call, config, capsys, "export", "--confirmed")
        assert read_cli["generation"] == info["generation"]
        assert read_cli["summary"]["files"]["excel"] == str(
            path_a / "output/extraction_results.xlsx"
        )
        assert not stock.exists()

        pdf_bytes(pdf, "1402")
        controlled["cancel_text"] = True
        events.clear()
        perform(a, pdf)
        assert (
            "text_export" in events
            and gui._("已取消，未确认本批交付") in a._result_text.toPlainText()
        )
        assert info["generation"] not in a._result_text.toPlainText()
        assert receipt(workbench)[2] == bytes_a and file_state(path_a) == before
        assert open_buttons(a) == [
            path_a / "output",
            path_a / "output/extraction_results.xlsx",
        ]
        assert (
            _cli(call, config, capsys, "status", "--confirmed")["generation"]
            == info["generation"]
        )

        other = pdf.parent.parent / "second"
        other_source = other / "input" / pdf.name
        other_source.parent.mkdir(parents=True)
        pdf_bytes(other_source, "1403")
        raw = yaml.safe_load(Path(config).read_bytes())
        raw.update(
            input_dir=str(other_source.parent),
            work_dir=str(other / "work"),
            output_dir=str(other / "out"),
        )
        cfg_c = other / "project.yaml"
        cfg_c.write_text(yaml.safe_dump(raw), encoding="utf8")

        # Selecting a different eligible project in the same window should
        # never reuse the old scan, nor should choosing it start a new one.
        assert a._pdf_files and a._batch is not None
        previous_worker = a._worker
        invalid = other / "invalid.yaml"
        invalid.write_text("fields: []", encoding="utf8")
        chosen_files.append(str(invalid))
        a._confirm_project_btn.click()
        assert a._confirmed_project == config and a._pdf_files and a._batch is not None

        chosen_files.append(str(cfg_c))
        a._confirm_project_btn.click()
        assert a._confirmed_project == str(cfg_c)
        assert a._dir_input.text() == str(other_source.parent)
        assert not a._pdf_files and a._batch is None and a._file_list.count() == 0
        assert a._state == "idle" and not a._execute_btn.isEnabled()
        assert a._scan_worker is None and a._worker is previous_worker
        assert _cli(call, str(cfg_c), capsys, "status", "--confirmed") == {"status": "not_confirmed"}
        chosen_files.append(config)
        a._confirm_project_btn.click()
        assert a._dir_input.text() == str(pdf.parent) and receipt(workbench)[2] == bytes_a

        c = view_for(str(cfg_c))
        perform(c, other_source)
        assert "已取消" in c._result_text.toPlainText() and not open_buttons(c)
        assert _cli(call, str(cfg_c), capsys, "status", "--confirmed") == {
            "status": "not_confirmed"
        }
        controlled["cancel_text"] = False
        perform(c, other_source)
        c_state = _cli(call, str(cfg_c), capsys, "status", "--confirmed")
        c_output = Path(c_state["output_dir"])
        assert c_state["generation"] != info["generation"]
        assert open_buttons(c) == [c_output, c_output / "extraction_results.xlsx"]
        independent_read(c_output.parent, "1403", reviewed=False)

        chosen_files.append(str(decision(path_a, "qt-review-a.csv")))
        a._confirmed_review_btn.click()
        new_a, reviewed_a, _ = receipt(workbench)
        assert (
            reviewed_a["previous_generation"] == info["generation"] and new_a != path_a
        )
        assert open_buttons(a) == [
            new_a / "output",
            new_a / "output/extraction_results.xlsx",
        ]
        assert reviewed_a["generation"] in a._result_text.toPlainText()
        independent_read(new_a, "1401", reviewed=True)
        assert file_state(path_a) == before
        c_sheet = decision(c_output.parent, "cli-review-c.csv")
        reviewed_c = _cli(
            call,
            str(cfg_c),
            capsys,
            "apply-review",
            "--confirmed",
            "--generation",
            c_state["generation"],
            "--file",
            str(c_sheet),
        )
        assert reviewed_c["result"]["accepted"] == 1
        c_final = Path(
            _cli(call, str(cfg_c), capsys, "status", "--confirmed")["output_dir"]
        )
        assert c_final.parent.name != c_state["generation"]
        old_result = c._result_text.toPlainText()
        assert c_state["generation"] in old_result
        assert not open_buttons(c)
        assert "查看当前确认" in c._confirmed_label.text()
        assert c._result_text.toPlainText() == old_result
        c._confirmed_status_btn.click()
        assert c_final.parent.name in c._result_text.toPlainText()
        assert open_buttons(c) == [c_final, c_final / "extraction_results.xlsx"]
        independent_read(c_final.parent, "1403", reviewed=True)

        assert settings_calls == []
        # Legacy is explicit, although the project has an already valid pointer.
        assert _cli(call, config, capsys, "status")["records"]["total"] == 0
        assert stock.is_file()
        assert settings_calls == ["bridge_pdfx_llm_env", "_expand_env"]
        settings_calls.clear()
        a._leave_confirmed_btn.click()
        a._result_group.show()
        assert a._confirmed_project is None and not open_buttons(a)
        assert receipt(workbench)[0] == new_a

        # Verified status/open must fail closed; never guess a rolling path.
        leaf = new_a / "output" / "results.csv"
        leaf.write_bytes(b"owned fixture amendment")
        a = view_for(config)
        assert "无法核验" in a._confirmed_label.text()
        assert not open_buttons(a)
        with pytest.raises(SystemExit) as denied:
            call("pdf.cli", {"argv": ["--config", config, "export", "--confirmed"]})
        assert denied.value.code == 1
        assert open_buttons(c) == [c_final, c_final / "extraction_results.xlsx"]
    finally:
        QDesktopServices.unsetUrlHandler("file")
        for view in views:
            view.close()
        app.processEvents()
    assert settings_calls == []
