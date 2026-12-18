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


class QObject:
    def __init__(self, parent):
        self.parent = parent

    def deleteLater(self):
        pass


def _handlers():
    directory = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0/omnicrawler_docs/gui_views"
    methods = {
        "document_workbench.py": {"_confirmed_busy", "_leave_confirmed_mode", "_execute"},
        "document_workbench_scan.py": {
            "_begin_scan", "_owns_scan", "_accept_scan_terminal",
            "_apply_scan_result", "_apply_scan_error", "_scan_interrupted", "_scan_finished",
        },
    }
    ns = {
        "_": lambda value: value,
        "Path": FixturePath,
        "QListWidgetItem": Widget,
        "Qt": SimpleNamespace(ConnectionType=SimpleNamespace(QueuedConnection="queued")),
        "_DocumentScanWorker": Worker,
        "QObject": QObject,
        "Slot": lambda *_args: lambda fn: fn,
    }
    for name, wanted in methods.items():
        path = directory / name
        node = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        selected = [fn for cls in node.body if isinstance(cls, ast.ClassDef)
                    for fn in cls.body if isinstance(fn, ast.FunctionDef) and fn.name in wanted]
        if name == "document_workbench_scan.py":
            relay = next(cls for cls in node.body if isinstance(cls, ast.ClassDef) and cls.name == "_DocumentScanRelay")
            exec(compile(ast.Module(body=[relay], type_ignores=[]), str(path), "exec",
                         flags=__future__.annotations.compiler_flag), ns)
        assert {fn.name for fn in selected} == wanted
        for fn in selected:
            fn.decorator_list = []
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec",
                     flags=__future__.annotations.compiler_flag), ns)
    return {name: ns[name] for wanted in methods.values() for name in wanted}, ns["_DocumentScanRelay"]


def test_leave_confirmed_requires_fresh_legacy_selection_before_execute():
    def unexpected(*args, **kwargs):
        raise AssertionError("legacy OCR/AI/worker started before a fresh private selection")

    class Model:
        def _refresh_mode_controls(self, *args, **kwargs):
            pass

        def _finish_close_if_idle(self):
            pass

        def _format_size(self, amount):
            return str(amount)

        _resolve_ocr_backend = unexpected
        _confirm_pdf_ai_egress = unexpected
        _inject_pdf_llm_env = unexpected
        _start_pipeline = unexpected

    methods, Relay = _handlers()
    for name, fn in methods.items():
        setattr(Model, name, fn)

    panel = Model()
    dir_path = FixturePath("/owned-qa-only")
    old_path = dir_path / "old.pdf"
    old_batch = SimpleNamespace(root=dir_path, sources=[{"file_path": str(old_path)}])
    old_worker = Worker(dir_path, panel)
    old_relay = Relay(panel, old_worker)
    panel._confirmed_project = "/owned-qa-only/previous.yaml"
    panel._worker = None
    panel._scan_worker = old_worker
    panel._scan_relay = old_relay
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
    old_relay.succeeded(old_batch)
    assert panel._batch is None and not panel._execute_btn.enabled

    old_relay.finished()
    panel._begin_scan(dir_path)
    current_worker = panel._scan_worker
    current = panel._scan_relay
    assert current_worker is not None and current_worker.started and current.worker is current_worker
    # None of the old owner's four queued callbacks may touch this scan.
    old_relay.succeeded(old_batch)
    old_relay.failed("stale")
    old_relay.interrupted()
    old_relay.finished()
    assert panel._state == "scanning" and panel._scan_worker is current_worker and panel._scan_relay is current
    assert panel._batch is None and not panel._execute_btn.enabled
    fresh_path = dir_path / "fresh.pdf"
    fresh_batch = SimpleNamespace(root=dir_path, sources=[{"file_path": str(fresh_path)}])
    current.succeeded(fresh_batch)
    current.finished()
    assert panel._pdf_files == [fresh_path] and panel._batch is fresh_batch
    assert panel._execute_btn.enabled and panel._state == "ready"
    assert panel.retained_outputs == retained

    panel._begin_scan(dir_path)
    panel._scan_relay.finished()
    assert panel._state == "idle" and panel._batch is None and not panel._execute_btn.enabled
    assert panel._scan_worker is None and panel._scan_relay is None and "重新扫描" in panel._scan_status.text()

    panel._begin_scan(dir_path)
    relay = panel._scan_relay
    relay.failed("owned read failure")
    relay.finished()
    assert panel._state == "idle" and panel._batch is None and "owned read failure" in panel._scan_status.text()

    panel._begin_scan(dir_path)
    relay = panel._scan_relay
    relay.interrupted()
    relay.finished()
    assert panel._state == "idle" and panel._batch is None and "已取消" in panel._scan_status.text()

    panel._begin_scan(dir_path)
    relay = panel._scan_relay
    panel._close_requested = True
    relay.succeeded(fresh_batch)
    relay.failed("closing")
    relay.interrupted()
    relay.finished()
    assert panel._state == "idle" and panel._batch is None and panel._scan_worker is None
    assert panel._scan_relay is None and not panel._execute_btn.enabled and panel.retained_outputs == retained
