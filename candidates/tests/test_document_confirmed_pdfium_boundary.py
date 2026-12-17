"""An unsigned confirmed-review import needs no PDFium; rendering still does."""

from __future__ import annotations

import importlib
import importlib.abc
from importlib.util import spec_from_loader
from pathlib import Path
import sys


def test_only_render_paths_load_pdfium(monkeypatch, tmp_path):
    from pypdf import PdfWriter

    candidate = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0"
    prefix = "omnicrawler_docs"
    saved = {name: sys.modules.pop(name) for name in list(sys.modules)
             if name == prefix or name.startswith(prefix + ".")}
    calls = []

    class Document:
        def __init__(self, path):
            calls.append(("document", path))

        def __enter__(self):
            return self

        def __exit__(self, *exception):
            calls.append(("close",))

        def __getitem__(self, index):
            return index

    class PDFiumProbe(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        enabled = False

        def find_spec(self, fullname, path=None, target=None):
            if fullname == "pypdfium2":
                assert self.enabled, "data-only confirmed review imported PDFium"
                calls.append(("import",))
                return spec_from_loader(fullname, self)

        def create_module(self, spec):
            return None

        def exec_module(self, module):
            module.PdfDocument = Document

    probe = PDFiumProbe()
    try:
        with monkeypatch.context() as phase:
            phase.syspath_prepend(str(candidate))
            phase.delitem(sys.modules, "pypdfium2", raising=False)
            phase.setattr(sys, "meta_path", [probe, *sys.meta_path])
            confirmed = importlib.import_module(f"{prefix}.pdfx.confirmed_generation")
            cli = importlib.import_module(f"{prefix}.pdfx.cli")
            parser = importlib.import_module(f"{prefix}.pdfx.parser")
            assert callable(confirmed.review_confirmed) and callable(cli.main)
            assert "pypdfium2" not in sys.modules and calls == []

            # Borrowed handles still work without running renderer initialization here.
            phase.setattr(parser, "_render_to_png", lambda page, dpi: (page, dpi))
            assert parser.render_page("not-opened.pdf", 1, document=[7]) == (7, 220)
            assert "pypdfium2" not in sys.modules and calls == []

            # Opening and owning a handle use the same, unmodified binding name.
            probe.enabled = True
            pdf = tmp_path / "digital.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=72, height=72)
            writer.write(pdf)
            with parser.open_document(str(pdf)) as document:
                assert parser.render_page(str(pdf), 1, 72, document=document) == (0, 72)
            assert parser.render_page(str(pdf), 1) == (0, 220)
            assert calls == [
                ("import",), ("document", str(pdf)), ("close",),
                ("document", str(pdf)), ("close",),
            ]
    finally:
        # monkeypatch.delitem doesn't remember an originally absent key.
        if sys.modules.get("pypdfium2", None) is not None:
            module = sys.modules["pypdfium2"]
            if getattr(module, "PdfDocument", None) is Document:
                del sys.modules["pypdfium2"]
        for name in list(sys.modules):
            if name == prefix or name.startswith(prefix + "."):
                del sys.modules[name]
        sys.modules.update(saved)
