"""Acceptance of an unsigned source candidate with ephemeral test-only publisher/creator.
Run with the matching source host on PYTHONPATH and the PDF optional dependencies.
No public signing, network, plug-in signature overrides or worker bypass.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from datetime import UTC, datetime

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

CANDIDATE = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.0.2"


@pytest.fixture
def signed_pdf(tmp_path, monkeypatch):
    from omnicrawler.core import runtime_paths
    from omnicrawler.plugins import document_ocr_bridge, trust
    from omnicrawler.plugins.identity import UserIdentity
    from omnicrawler.plugins.package_manifest import MANIFEST_NAME, MAINTAINER_SIGNATURE_NAME, sign_creator_package
    from omnicrawler.plugins.package_importer import import_package_folder
    from omnicrawler.services import document_facade

    app, proj = tmp_path / "test-app", tmp_path / "project"
    (app / "configs").mkdir(parents=True)
    (proj / "configs").mkdir(parents=True)
    pack = tmp_path / "source"
    shutil.copytree(CANDIDATE, pack, ignore=shutil.ignore_patterns("__pycache__"))
    creator = UserIdentity("qa-pdf", Ed25519PrivateKey.generate(), datetime.now(UTC))
    signer = Ed25519PrivateKey.generate()
    pub = signer.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (app / "configs/plugin_trust.pub.pem").write_bytes(pub)
    sign_creator_package(pack, package_type="plugin", package_id="document-workbench", version="1.0.2",
                         identity=creator, legacy_target="plugin.py")
    (pack / MAINTAINER_SIGNATURE_NAME).write_bytes(signer.sign((pack / MANIFEST_NAME).read_bytes()))
    (pack / "plugin.py.sig").write_bytes(signer.sign((pack / "plugin.py").read_bytes()))
    plug, _ = import_package_folder(pack, proj / "user-plugins", source="market",
                                    approved_permissions={"component:ocr"},
                                    maintainer_public_key=signer.public_key().public_bytes_raw())
    conf = proj / "configs/omnicrawler.yaml"
    base = {"version":5, "project":{"name":"fixture","root":str(proj),"workspace":str(proj/"workspace")},
            "source":{"kind":"file","local_files":["fixture.html"]}, "plugins":{"paths":["user-plugins/"],
            "enabled_market_plugins":["document-workbench"], "permission_grants":{"document-workbench":{
                "version":"1.0.2", "artifact_sha256":hashlib.sha256((pack/MANIFEST_NAME).read_bytes()).hexdigest(),
                "creator_fingerprint":creator.key_fingerprint, "permissions":["component:ocr"]}}}}
    conf.write_text(yaml.safe_dump(base),encoding="utf-8")
    # Inject a TEMPORARY application trust root in the test process, not a signer override
    # in any application/checkout. Real signature + static verification remains mandatory.
    monkeypatch.setattr(runtime_paths, "application_dir", lambda: app)
    monkeypatch.setattr(document_ocr_bridge, "application_dir", lambda: app)
    monkeypatch.setattr(trust, "DEFAULT_TRUST_LIST", tmp_path / "empty-trust.json")
    monkeypatch.delenv("OMNICRAWL_PLUGIN_SIGNATURE_POLICY", raising=False)
    monkeypatch.delenv("OMNICRAWL_PDF_PLUGIN_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    old_path = sys.path[:]
    before = {k:v for k,v in sys.modules.items() if k.startswith(("omnicrawler_docs","_pdf_workbench_"))}
    for k in before:
        sys.modules.pop(k, None)
    from omnicrawler.core.config import load_config
    with document_facade.document_project(load_config(conf)):
        assert document_facade._plugin_dir() == plug
        yield proj, plug, conf, document_facade
    for k in list(sys.modules):
        if k.startswith(("omnicrawler_docs","_pdf_workbench_")):
            sys.modules.pop(k, None)
    sys.modules.update(before)
    sys.path[:] = old_path


def _config(proj, backend="none", component="", lang="eng"):
    inp = proj/"input"
    inp.mkdir(exist_ok=True)
    f = proj / "tmp-my-project.yaml"
    f.write_text(yaml.safe_dump({"project_name":"pdf_fixture","input_dir":str(inp),"work_dir":str(proj/"work"),
        "output_dir":str(proj/"out"), "ocr":{"backend":backend,"lang":lang,"component":component,
        "page_segmentation_mode":6}, "fields":[{"name":"invoice","label":"Invoice","type":"text","required":True,
        "patterns":[r"(?P<value>QA-2026-0008|OMNI\s*42)"]}]}),encoding="utf-8")
    return f


def test_strict_digital_and_config_lifecycle(signed_pdf):
    from reportlab.pdfgen.canvas import Canvas
    from omnicrawler.cli._main import main
    proj, plug, _, facade = signed_pdf
    config = _config(proj)
    pdf = Canvas(str(proj/"input"/"sample.pdf"), invariant=1)
    pdf.drawString(70,650,"Invoice: QA-2026-0008")
    pdf.save()
    main(["pdf","--config",str(config),"run"])
    assert "QA-2026-0008" in (proj/"out"/"results.csv").read_text(encoding="utf-8-sig")
    with (proj/"out"/"errors.csv").open(encoding="utf-8-sig",newline="") as f:
        assert not list(csv.DictReader(f))
    before = config.read_bytes()
    assert facade.run_operation("processor.process", {"config_path":str(config)})["ok"]
    assert config.read_bytes()==before  # the caller owns even tmp*.yaml
    module=facade.require_document()
    with pytest.raises(RuntimeError):
        with module._config_path({"config":{"test":"天地"}}) as path:
            assert yaml.safe_load(Path(path).read_text(encoding="utf-8"))=={"test":"天地"}
            raise RuntimeError("expected fixture failure")
    assert not Path(path).exists()
    listing = plug/"listing.md"
    listing.write_bytes(listing.read_bytes()+b'fixture')
    with pytest.raises(RuntimeError, match="校验"):
        facade.require_document()


def test_strict_mixed_scan_with_real_tesseract(signed_pdf):
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    from omnicrawler.cli._main import main
    if not shutil.which("tesseract"):
        pytest.skip("requires a real Tesseract binary and English language data")
    proj, _, _, _ = signed_pdf
    config = _config(proj, "tesseract")
    image = Image.new("RGB",(1050,320),"white")
    font = ImageFont.truetype("DejaVuSans.ttf", 110)
    ImageDraw.Draw(image).text((60,50),"OMNI 42",font=font,fill="black")
    pdf=Canvas(str(proj/"input"/"mixed.pdf"),pagesize=(540,220),invariant=1)
    pdf.drawString(28,150,"Invoice: QA-2026-0008 - digital reference for the first page, not the scanned page.")
    pdf.showPage();pdf.drawImage(ImageReader(image),15,20,width=500,height=150);pdf.save()
    main(["pdf","--config",str(config),"run"])
    import sqlite3
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        rows = db.execute("select page_no,final_text,ocr_status from pages order by page_no").fetchall()
        assert len(rows)==2
        assert "QA-2026-0008" in rows[0][1] and "OMNI" not in rows[0][1]
        assert rows[1][2]=="done" and "OMNI42" in "".join(rows[1][1].split()) and "QA-" not in rows[1][1]
        assert db.execute("select count(*) from errors").fetchone()==(0,)
    assert (proj/"out/results.csv").is_file()


@pytest.mark.parametrize("engine,cid", [("paddle","ocr-paddle"),("rapidocr","ocr-rapidocr"),
                            ("doctr","ocr-doctr"),("easyocr","ocr-easyocr"),("tesseract","tesseract-chi-sim")])
def test_declared_market_component_not_native(signed_pdf,engine,cid,capsys):
    from omnicrawler.cli._main import main
    proj, _, _, _ = signed_pdf
    config = _config(proj,engine,cid)
    # When an offline CAS is supplied, this is a real install from the verified
    # official component catalog, not dummy receipts, prepopulated dirs, or a wheel import.
    cache = os.environ.get("PDF_TEST_COMPONENT_CAS")
    if cache:
        _install_real_component(proj, cid, Path(cache))
    with pytest.raises(SystemExit) as fail:
        main(["pdf","--config",str(config),"run"])
    assert fail.value.code==1
    message = capsys.readouterr().err
    assert cid in message and ("组件未安装" in message or "不是可租用" in message),message
    if cache:
        assert "不是可租用" in message, message
        assert ("语言数据" if cid == "tesseract-chi-sim" else "Wheel-Pack") in message, message
    assert not (proj/"out").exists()

def _install_real_component(proj, cid, cache):
    from omnicrawler.plugins.market_client import fetch_catalog_verified
    from omnicrawler.services.component_install import install_catalog_recipe
    from omnicrawler.services.component_recipe import check_compatibility

    market = Path(__file__).resolve().parents[2]
    root_key = os.environ["PDF_TEST_OFFICIAL_PUBLIC_KEY"]
    catalog = fetch_catalog_verified(str(market),root_key)
    rec = next(c for c in catalog["components"] if c["id"] == cid)
    recipe = (market / rec["recipe_file"]).read_bytes()
    selected = {a["url"]:a for a in check_compatibility(json.loads(recipe))}
    def local_copy(url, dest):
        a = selected[url]; src = cache/a["sha256"]
        with src.open("rb") as stream:
            assert src.stat().st_size == a["size"] and hashlib.file_digest(stream,"sha256").hexdigest() == a["sha256"]
        shutil.copyfile(src,dest)
    return install_catalog_recipe(str(market),rec["recipe_file"],rec["recipe_digest"],proj/"components",
            downloader=local_copy,expected_id=cid,expected_version=rec["version"])


def test_real_chinese_market_language_data_with_system_engine(signed_pdf,monkeypatch):
    cache = os.environ.get("PDF_TEST_COMPONENT_CAS")
    if not cache or not shutil.which("tesseract"):
        pytest.skip("requires verified offline component CAS + real Tesseract")
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    from omnicrawler.cli._main import main
    from pypdf import PdfReader
    proj, _, _, _ = signed_pdf
    rec = _install_real_component(proj,"tesseract-chi-sim",Path(cache))
    monkeypatch.setenv("TESSDATA_PREFIX",str(Path(rec["path"])/"tessdata"))
    conf = _config(proj,"tesseract",lang="chi_sim")
    data=yaml.safe_load(conf.read_bytes()); data["fields"][0]["patterns"]=[r"(?P<value>中\s*文\s*测\s*试)"]
    conf.write_text(yaml.safe_dump(data,allow_unicode=True),encoding="utf-8")
    font=ImageFont.truetype(os.environ["PDF_TEST_CJK_FONT"],110)
    image=Image.new("RGB",(1200,460),"white")
    draw=ImageDraw.Draw(image)
    draw.text((90,65),"中文测试",font=font,fill="black")
    draw.text((90,235),"OMNI 42",font=ImageFont.truetype("DejaVuSans.ttf",105),fill="black")
    doc=proj/"input"/"scan.pdf"
    pdf=Canvas(str(doc),pagesize=(432,166),invariant=1)
    pdf.drawImage(ImageReader(image),0,0,width=432,height=166);pdf.save()
    assert not PdfReader(doc).pages[0].extract_text()
    main(["pdf","--config",str(conf),"run"])
    assert "中文测试" in "".join((proj/"out/results.csv").read_text(encoding="utf-8-sig").split())
    assert not list(csv.DictReader((proj/"out/errors.csv").read_text(encoding="utf-8-sig").splitlines()))
