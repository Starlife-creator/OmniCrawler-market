"""Inert workbench entrypoint controls; no host/package import, work, or I/O by handlers."""
from __future__ import annotations

import __future__
import ast
import sys
from contextvars import ContextVar
from dataclasses import make_dataclass
from pathlib import Path
from traceback import print_exc
from types import MemberDescriptorType, ModuleType, SimpleNamespace

_FACADE_NAME = "omnicrawler.services.document_facade"
_CONFIG_NAME = "omnicrawler.core.config"
_GUARD_FUNCTIONS = {
    "_literal_dict_item", "_known_host_requested_confirmation", "_lost_host_confirmation",
    "_explicit_flag", "run_operation",
}
_ENTRY = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0/plugin.py"
_MISSING = object()


def _operations():
    tree = ast.parse(_ENTRY.read_text(encoding="utf-8"), filename=str(_ENTRY))
    nodes = [fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name in _GUARD_FUNCTIONS]
    assert {"_explicit_flag", "run_operation"} <= {fn.name for fn in nodes}
    ns = dict(
        sys=sys, ContextVar=ContextVar, ModuleType=ModuleType, MemberDescriptorType=MemberDescriptorType,
        traceback=SimpleNamespace(print_exc=print_exc),
    )
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(_ENTRY), "exec",
                 flags=__future__.annotations.compiler_flag), ns)
    return ns["run_operation"]


def _modules(monkeypatch):
    calls = []

    def stub(name):
        def callback(*args, **kwargs):
            calls.append(name)
            return {"ok": True, "route": name}
        return callback

    for name in ("omnicrawler_docs", "omnicrawler_docs.pdfx"):
        module = ModuleType(name)
        module.__path__ = []  # all actual package imports forbidden by the stub packages
        monkeypatch.setitem(sys.modules, name, module)
    definitions = {
        "config": {"load_config": "legacy_load"},
        "service": {"run_extraction": "legacy_extract"},
        "project": {"create_project_config": "legacy_create"},
        "confirmed_generation": {
            "load_confirmed_config": "confirmed_load", "extract_confirmed": "confirmed_extract",
        },
    }
    for name, functions in definitions.items():
        module = ModuleType("omnicrawler_docs.pdfx." + name)
        for attr, route in functions.items():
            setattr(module, attr, stub(route))
        monkeypatch.setitem(sys.modules, module.__name__, module)
    return calls


def _host_shape(monkeypatch):
    facade = ModuleType(_FACADE_NAME)
    facade._ACTIVE_PROJECT = ContextVar("pdf_host_project", default=None)
    config = ModuleType(_CONFIG_NAME)
    config.AppConfig = make_dataclass("AppConfig", ["raw"], slots=True, module=_CONFIG_NAME)
    monkeypatch.setitem(sys.modules, _FACADE_NAME, facade)
    monkeypatch.setitem(sys.modules, _CONFIG_NAME, config)
    return facade._ACTIVE_PROJECT, config.AppConfig


def _raw(value):
    pdf = {} if value is _MISSING else {"require_confirmed_generation": value}
    return {"processors": {"pdf": pdf}}


def _requests():
    # Stock tagged v1.3.2 passes no confirmation field in these three wrappers.
    return [
        ("pdf.load_config", {"config_path": "synthetic.yml"}),
        ("pdf.extract", {"args": ["synthetic.yml"], "kwargs": {"auto_prepare": True, "run_ocr": False}}),
        ("pdf.create_project", {"args": [], "kwargs": {"project_name": "inert"}}),
    ]


def test_stock_host_dropped_confirmation_never_enters_legacy(monkeypatch):
    run = _operations()
    calls = _modules(monkeypatch)
    active, config_type = _host_shape(monkeypatch)
    token = active.set(config_type(_raw(True)))
    try:
        operations = _requests()
        for operation, data in operations:
            result = run(operation, data)
            assert result["ok"] is False and result["error"]["code"] == "confirmed_host_upgrade_required", result
        # A false, non-bool or incomplete forwarded flag cannot authorize the route.
        for data in (
            {"kwargs": {"confirm_generation": False}},
            {"kwargs": {"confirm_generation": "true", "host_run_id": "held", "selected_sources": []}},
            {"kwargs": {"confirm_generation": True, "host_run_id": "", "selected_sources": []}},
            {"kwargs": {"confirm_generation": True, "host_run_id": "held"}},
        ):
            assert run("pdf.extract", data)["error"]["code"] == "confirmed_host_upgrade_required"
    finally:
        active.reset(token)
    assert calls == []


def test_true_modern_and_false_absent_literal_legacy_routes_are_preserved(monkeypatch):
    run = _operations()
    calls = _modules(monkeypatch)
    active, config_type = _host_shape(monkeypatch)
    for value in (False, _MISSING, "true", 1):
        token = active.set(config_type(_raw(value)))
        try:
            assert [run(name, request)["ok"] for name, request in _requests()] == [True] * 3
        finally:
            active.reset(token)
    token = active.set(config_type(_raw(True)))
    try:
        assert run("pdf.load_config", {"config_path": "synthetic.yml", "confirmed": True})["route"] == "confirmed_load"
        assert run("pdf.extract", {"args": ["synthetic.yml"], "kwargs": {
            "confirm_generation": True, "host_run_id": "run-inert", "selected_sources": [{}],
        }})["route"] == "confirmed_extract"
    finally:
        active.reset(token)
    assert calls == ["legacy_load", "legacy_extract", "legacy_create"] * 4 + ["confirmed_load", "confirmed_extract"]


def test_unknown_host_never_invokes_untrusted_context_or_config_methods(monkeypatch):
    run = _operations()
    calls = _modules(monkeypatch)
    active, config_type = _host_shape(monkeypatch)

    class DecoyRaw:
        @property
        def raw(self):
            raise AssertionError("unknown descriptor invoked")

    class DecoyContext:
        def get(self, *args):
            raise AssertionError("unknown context invoked")

    class DecoyKey:
        def __hash__(self):
            return hash("processors")

        def __eq__(self, other):
            raise AssertionError("unknown key compared")

    for project in (DecoyRaw(), config_type({DecoyKey(): True})):
        token = active.set(project)
        try:
            assert run(*_requests()[0])["route"] == "legacy_load"
        finally:
            active.reset(token)
    monkeypatch.setattr(sys.modules[_FACADE_NAME], "_ACTIVE_PROJECT", DecoyContext())
    assert run(*_requests()[1])["route"] == "legacy_extract"
    monkeypatch.delitem(sys.modules, _FACADE_NAME)
    assert run(*_requests()[1])["route"] == "legacy_extract"
    assert calls == ["legacy_load", "legacy_load", "legacy_extract", "legacy_extract"]



def test_only_ordinary_named_context_class_and_original_raw_slot_are_known(monkeypatch):
    run = _operations()
    calls = _modules(monkeypatch)
    active, known_type = _host_shape(monkeypatch)
    config, facade = sys.modules[_CONFIG_NAME], sys.modules[_FACADE_NAME]

    alias_type = make_dataclass("AppConfig", ["alias"], slots=True, module=_CONFIG_NAME)
    alias_type.raw = alias_type.alias
    renamed_type = make_dataclass("OtherConfig", ["raw"], slots=True, module=_CONFIG_NAME)
    for cls in (alias_type, renamed_type):
        monkeypatch.setattr(config, "AppConfig", cls)
        token = active.set(cls(_raw(True)))
        try:
            assert run(*_requests()[0])["route"] == "legacy_load"
        finally:
            active.reset(token)

    monkeypatch.setattr(config, "AppConfig", known_type)
    unusual = ContextVar("different_host_project", default=None)
    monkeypatch.setattr(facade, "_ACTIVE_PROJECT", unusual)
    token = unusual.set(known_type(_raw(True)))
    try:
        assert run(*_requests()[0])["route"] == "legacy_load"
    finally:
        unusual.reset(token)

    monkeypatch.setattr(facade, "_ACTIVE_PROJECT", active)
    token = active.set(known_type(_raw(True)))
    try:
        assert run(*_requests()[0])["error"]["code"] == "confirmed_host_upgrade_required"
    finally:
        active.reset(token)
    assert calls == ["legacy_load"] * 3
