"""Exercise the workbench's source handlers without Qt or an actual worker."""

import __future__
import ast
from pathlib import Path, PurePosixPath
from types import SimpleNamespace


class FixturePath(PurePosixPath):
    def stat(self):
        return SimpleNamespace(st_size=1)


class Widget:
    def __init__(self, text="", enabled=True, checked=False):
        self.value = text
        self.enabled = enabled
        self.checked = checked
        self.entries = []
        self.visible = True

    def text(self):
        return self.value

    def setText(self, value):
        self.value = value

    def setEnabled(self, value):
        self.enabled = value

    def setChecked(self, value):
        self.checked = value

    def isChecked(self):
        return self.checked

    def clear(self):
        self.value = ""
        self.entries.clear()

    def addItem(self, item):
        self.entries.append(item)

    def setToolTip(self, value):
        self.tooltip = value

    def setVisible(self, value):
        self.visible = value

    def hide(self):
        self.visible = False


class Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback, *args):
        self.callbacks.append(callback)


class Worker:
    def __init__(self, selection, parent):
        self.selection = selection
        self.succeeded = Signal()
        self.failed = Signal()
        self.interrupted = Signal()
        self.finished = Signal()
        self.started = False

    def isRunning(self):
        return False

    def start(self):
        self.started = True

    def deleteLater(self):
        pass


def _handlers():
    directory = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0/omnicrawler_docs/gui_views"
    methods = {
        "document_workbench.py": {"_confirmed_busy", "_leave_confirmed_mode", "_execute"},
        "document_workbench_scan.py": {"_begin_scan", "_apply_scan_result", "_scan_finished"},
    }
    ns = {
        "_": lambda value: value,
        "Path": FixturePath,
        "QListWidgetItem": Widget,
        "Qt": SimpleNamespace(ConnectionType=SimpleNamespace(QueuedConnection="queued")),
        "_DocumentScanWorker": Worker,
    }
    for name, wanted in methods.items():
        path = directory / name
        node = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        selected = [fn for cls in node.body if isinstance(cls, ast.ClassDef)
                    for fn in cls.body if isinstance(fn, ast.FunctionDef) and fn.name in wanted]
        assert {fn.name for fn in selected} == wanted
        for fn in selected:
            fn.decorator_list = []
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec",
                     flags=__future__.annotations.compiler_flag), ns)
    return {name: ns[name] for wanted in methods.values() for name in wanted}


def test_leave_confirmed_requires_fresh_legacy_selection_before_execute():
    def unexpected(*args, **kwargs):
        raise AssertionError("legacy OCR/AI/worker started before a fresh private selection")

    class Model:
        def sender(self):
            return self.event_sender

        def _refresh_mode_controls(self, *args, **kwargs):
            pass

        def _apply_scan_error(self, error):
            unexpected()

        def _scan_interrupted(self):
            unexpected()

        def _finish_close_if_idle(self):
            pass

        def _format_size(self, amount):
            return str(amount)

        _resolve_ocr_backend = unexpected
        _confirm_pdf_ai_egress = unexpected
        _inject_pdf_llm_env = unexpected
        _start_pipeline = unexpected

    for name, fn in _handlers().items():
        setattr(Model, name, fn)

    panel = Model()
    dir_path = FixturePath("/owned-qa-only")
    old_path = dir_path / "old.pdf"
    old_batch = SimpleNamespace(root=dir_path, sources=[{"file_path": str(old_path)}])
    old_worker = Worker(dir_path, panel)
    panel.event_sender = old_worker
    panel._confirmed_project = "/owned-qa-only/previous.yaml"
    panel._worker = None
    panel._scan_worker = old_worker
    panel._close_requested = False
    panel._state = "ready"
    panel._temp_dir = "previous-run-reference"
    panel._batch = old_batch
    panel._pdf_files = [old_path]
    panel._file_list = Widget()
    panel._file_list.addItem(Widget("old.pdf"))
    panel._file_count_label = Widget("one")
    panel._cancel_btn = Widget()
    panel._scan_btn = Widget()
    panel._scan_status = Widget()
    panel._directory_group = Widget()
    panel._template_combo = Widget()
    panel._execute_btn = Widget()
    panel._dir_input = Widget(str(dir_path))
    panel._legacy_ocr_checked = True
    panel._ocr_checkbox = Widget()
    panel._confirmed_label = Widget("confirmed")
    panel._result_group = Widget()
    retained = {"confirmed.pdf": b"prior result bytes"}
    panel.retained_outputs = retained.copy()

    panel._leave_confirmed_mode()
    assert panel._batch is None, "confirmed-mode batch remained runnable after exit"
    assert panel._pdf_files == [] and panel._file_list.entries == []
    assert panel._file_count_label.text() == "" and panel._state == "idle"
    assert not panel._execute_btn.enabled
    assert panel._ocr_checkbox.isChecked() and panel._dir_input.text() == str(dir_path)
    assert panel.retained_outputs == retained
    panel._execute()

    # A delayed result cannot repopulate an idle just-exited panel.
    panel._apply_scan_result(old_batch)
    assert panel._batch is None and not panel._execute_btn.enabled

    # Nor can it replace the deliberately chosen, current legacy worker's batch.
    panel._scan_finished()
    panel._begin_scan(dir_path)
    current_worker = panel._scan_worker
    assert current_worker is not None and current_worker.started
    panel._apply_scan_result(old_batch)
    assert panel._batch is None and not panel._execute_btn.enabled
    fresh_path = dir_path / "fresh.pdf"
    fresh_batch = SimpleNamespace(root=dir_path, sources=[{"file_path": str(fresh_path)}])
    panel.event_sender = current_worker
    panel._apply_scan_result(fresh_batch)
    assert panel._pdf_files == [fresh_path] and panel._batch is fresh_batch
    assert panel._execute_btn.enabled and panel._state == "ready"
    assert panel.retained_outputs == retained
