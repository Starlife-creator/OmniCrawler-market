"""Template candidates: temporary test-only signatures, signed install, actual loopback Pipeline.
Requires the corresponding OmniCrawler source on PYTHONPATH and its normal test dependencies.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from omnicrawler.core.config import load_config, validate_config
from omnicrawler.pipeline.core import Pipeline
from omnicrawler.plugins.identity import UserIdentity
from omnicrawler.plugins.market_client import (
    catalog_entry_identity, download_template_and_verify, verify_installed_template,
)
from omnicrawler.plugins.package_manifest import MAINTAINER_SIGNATURE_NAME, MANIFEST_NAME, sign_creator_package
from omnicrawler.services.market_template_trial import preview_sample
from omnicrawler.templates.template_catalog import TemplateCatalog

ROOT = Path(__file__).resolve().parents[2]
CASES = {
    'cms/market/discuz-forum':'2.0.0', 'cms/market/drupal-jsonapi':'2.0.0',
    'cms/market/shopify-public':'2.0.0', 'cms/market/wordpress-rest':'1.2.0',
    'sites/market/dblp-publications':'2.0.0', 'sites/market/npm-registry':'1.0.1',
    'sites/market/pypi-packages':'1.0.1',
}


def candidate(template_id):
    return ROOT/'candidates/templates'/template_id/CASES[template_id]


@pytest.fixture(scope='module')
def market(tmp_path_factory):
    root=tmp_path_factory.mktemp('synthetic-registry')
    creator=UserIdentity('test-fixture',Ed25519PrivateKey.generate(),datetime.now(UTC))
    maintainer=Ed25519PrivateKey.generate()
    trust=root/'test-key.pem'
    trust.write_bytes(maintainer.public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    entries={}
    for tid, version in CASES.items():
        rel='templates/'+tid+'/'+version
        folder=root/rel
        shutil.copytree(candidate(tid),folder)
        # Use test publisher metadata only in the temporary registry.
        p=folder/'template.yaml'
        raw=yaml.safe_load(p.read_bytes())
        raw['template'].update(publisher=creator.username,author_fingerprint=creator.key_fingerprint)
        p.write_text(yaml.safe_dump(raw,sort_keys=False,allow_unicode=True),encoding='utf-8')
        package=sign_creator_package(folder,package_type='template',package_id=tid,version=version,identity=creator)
        (folder/MAINTAINER_SIGNATURE_NAME).write_bytes(maintainer.sign((folder/MANIFEST_NAME).read_bytes()))
        (folder/'template.yaml.sig').write_bytes(maintainer.sign(p.read_bytes()))
        entries[tid]=dict(id=tid,name=tid,version=version,publisher=creator.username,
            author_fingerprint=creator.key_fingerprint,compatible_core=raw['template'].get('compatible_core', '>=1.3.0'),summary=tid,category='test',
            signature_algorithm='ed25519',template_file=rel+'/template.yaml',signature_file=rel+'/template.yaml.sig',
            package_manifest_file=rel+'/'+MANIFEST_NAME,creator_package_signature_file=rel+'/package.manifest.creator.sig',
            maintainer_package_signature_file=rel+'/'+MAINTAINER_SIGNATURE_NAME,package_manifest_sha256=package.manifest_sha256,
            description_file=rel+'/listing.md')
    data=json.dumps(dict(schema_version=1,sequence=1,templates=list(entries.values()),plugins=[])).encode()
    (root/'catalog.json').write_bytes(data)
    (root/'catalog.json.sig').write_bytes(maintainer.sign(data))
    return root,trust,entries


def install(market,tid,project):
    registry,trust,entries=market
    dest=project/'installed'
    entry=entries[tid]
    p=download_template_and_verify(tid,str(registry),dest,str(trust),expected_entry_sha256=catalog_entry_identity(entry))
    valid,why=verify_installed_template(dest,tid,str(trust))
    assert valid,why
    return p.parent


@pytest.mark.parametrize('tid',list(CASES))
def test_clean_signed_package_includes_sample_and_preview(market,tid,tmp_path):
    folder=install(market,tid,tmp_path)
    _,trust,entries=market
    for rel in ['template.yaml','listing.md','sample/fixture.json','sample/expected.json','sample/body.txt']:
        if rel!='template.yaml':
            assert (folder/rel).read_bytes()==(candidate(tid)/rel).read_bytes()
    assert (folder/MANIFEST_NAME).is_file() and (folder/MAINTAINER_SIGNATURE_NAME).is_file()
    _,_,result=preview_sample(folder,entries[tid],trust.read_text())
    assert result['ok'] and not result['network_accessed'], result
    (folder/'sample/body.txt').write_text('unexpected',encoding='utf8')
    assert not verify_installed_template(tmp_path/'installed',tid,str(trust))[0]


@pytest.fixture
def endpoint():
    events=[]
    routes={}
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url=urlsplit(self.path)
            if url.path=='/robots.txt':
                answer=(200,'text/plain',b'User-agent: *\nAllow: /\n')
            else:
                events.append((url.path,parse_qs(url.query)))
                handler=routes.get(url.path)
                answer=handler(parse_qs(url.query)) if handler else (404,'text/plain',b'no fixture')
            status,kind,body=answer
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self,*args):
            pass
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
        thread=Thread(target=srv.serve_forever,daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:'+str(srv.server_port),routes,events
        finally:
            srv.shutdown()
            thread.join(timeout=3)


def run_project(work,raw,base):
    work.mkdir(parents=True,exist_ok=True)
    raw['project']['workspace']=str(work/'work')
    raw['crawl']['allow_domains']=['127.0.0.1']
    raw.setdefault('http',{}).update(delay_seconds=0,allow_private_network=True,respect_robots=True)
    raw['egress']={'enabled':True,'allowed_schemes':['http'],'allowed_domains':['127.0.0.1'],
                   'allowed_ports':[urlsplit(base).port]}
    fn=work/'task.yaml'
    fn.write_text(yaml.safe_dump(raw,sort_keys=False,allow_unicode=True),encoding='utf8')
    cfg=load_config(fn)
    assert not validate_config(cfg,strict=True)[0]
    with closing(Pipeline(cfg)) as pipeline:
        result=pipeline.run(run_pdf=False)
    with closing(sqlite3.connect(cfg.workspace/'state.sqlite3')) as db:
        sql=[json.loads(r[0]) for r in db.execute('select data_json from records order by rowid')]
        errors=list(db.execute('select stage,error_type,message from errors'))
    out=cfg.workspace/'output'
    jl=out/'records.jsonl'
    records=[json.loads(line)['data'] for line in jl.read_text(encoding='utf8').splitlines()] if jl.exists() else []
    cs=out/'records.csv'
    if cs.exists():
        with cs.open(encoding='utf-8-sig',newline='') as f:
            cells=list(csv.DictReader(f))
    else:
        cells=[]
    return result,sql,records,cells,errors


@pytest.mark.parametrize('slug',['shopify-public','discuz-forum','drupal-jsonapi','wordpress-rest','dblp-publications'])
def test_pipeline_delivers_per_record_not_page_shell(slug,market,endpoint,tmp_path):
    origin,routes,events=endpoint
    tid=next(t for t in CASES if t.endswith('/'+slug))
    folder=install(market,tid,tmp_path)
    sample=folder/'sample'
    params=json.loads((sample/'fixture.json').read_bytes())['parameters']
    body=(sample/'body.txt').read_bytes()
    path={'shopify-public':'/collection/products.json','discuz-forum':'/forum-1.html','drupal-jsonapi':'/jsonapi/node/page',
          'wordpress-rest':'/wp-json/wp/v2/posts','dblp-publications':'/search/publ/api'}[slug]
    key={'shopify-public':'title','discuz-forum':'title','drupal-jsonapi':'id','wordpress-rest':'title','dblp-publications':'title'}[slug]
    expected={'shopify-public':['North','South'],'discuz-forum':['First','Second'],'drupal-jsonapi':['P01','P02'],
              'wordpress-rest':['A','B'],'dblp-publications':['Paper A','Paper B','Paper C']}[slug]
    if 'site_url' in params: params['site_url']=origin
    if 'products_url' in params: params['products_url']=origin+path
    if 'forum_url' in params: params['forum_url']=origin+path
    if slug=='dblp-publications': params.update(hits=2,last_offset=2,query='A&B + C#D')
    def respond(q):
        if slug=='dblp-publications' and q.get('f')==['2']:
            leaf={'result':{'hits':{'@total':'3','@sent':'1','@first':'2','hit':[{'info':{'title':'Paper C'}}]}}}
            return 200,'application/json',json.dumps(leaf).encode()
        return 200,('text/html; charset=utf-8' if slug=='discuz-forum' else 'application/json'),body
    routes[path]=respond
    raw=TemplateCatalog(folder).render(tid,params)
    if slug=='dblp-publications':
        # Replace only the fixture's fixed public origin. Preserve template params/offsets.
        raw['source']['seeds']=[origin+path]
    result,sql,jl,cs,errors=run_project(tmp_path/'run',raw,origin)
    assert result['status']=='succeeded' and not errors, (result,errors)
    for rows in [sql,jl,cs]:
        assert [r[key] for r in rows]==expected
    if slug=='dblp-publications':
        assert [q['f'] for _,q in events]==[['0'],['2']]
        assert all(q['q']==['A&B + C#D'] for _,q in events)
    if slug=='wordpress-rest':
        assert jl[0]['published_gmt']=='2026-01-01T02:00:00'
        assert 'published_gmt' not in jl[1]
        assert jl[0]['link']==jl[0]['url'] and jl[0]['categories']==[3,4]
    if slug=='discuz-forum':
        assert [str(r['replies']) for r in jl]==['1','2'] and [str(r['views']) for r in jl]==['10','20']
        assert [r['url'] for r in jl]==[origin+'/thread-1',origin+'/thread-2']
    if slug=='shopify-public':
        assert jl[0]['variants'][0]['sku']=='0007' and jl[0]['variants'][0]['price']=='12.30'
    assert all(p==path for p,_ in events)


@pytest.mark.parametrize('kind,body',[
    ('discuz-forum','<table id="threadlisttableid"><tbody><tr><th class="emp">No threads</th></tr></tbody></table>'),
    ('shopify-public','{"products":[]}'),
])
def test_empty_list_not_url_only_record(market,kind,body,endpoint,tmp_path):
    origin,routes,_=endpoint
    tid='cms/market/'+kind
    folder=install(market,tid,tmp_path)
    is_html=kind=='discuz-forum'
    routes['/empty']=lambda q:(200,'text/html' if is_html else 'application/json',body.encode())
    raw=TemplateCatalog(folder).render(tid,{'forum_url' if is_html else 'products_url':origin+'/empty'})
    result,sql,jl,cs,errors=run_project(tmp_path/'empty',raw,origin)
    assert result['status']=='succeeded' and not errors
    assert result['template_health']['invalid']==0  # verified empty is not drift
    assert sql==jl==cs==[]


@pytest.mark.parametrize('kind,body,diagnostic', [
    ('shopify-public', '{"errors":"not a product list"}', '不是一个对象数组'),
    ('shopify-public', '{"products":{}}', '不是一个对象数组'),
    ('shopify-public', '{"products":[{"id":1},null]}', '不是一个对象数组'),
    ('discuz-forum', '<html><h1>Different page</h1></html>', '没有匹配记录，也没有明确的空列表标记'),
    ('discuz-forum', '<table id="threadlisttableid"><tbody></tbody></table>', '没有匹配记录，也没有明确的空列表标记'),
    ('discuz-forum', '<table id="threadlisttableid"><tbody id="normalthread_7"><tr><th><a class="xst" href="/7">'
        'Seven</a></th></tr></tbody><tbody><tr><th class="emp">Empty</th></tr></tbody></table>', '同时存在'),
])
def test_malformed_or_unknown_page_is_not_a_clean_empty(market,kind,body,diagnostic,endpoint,tmp_path):
    origin,routes,events=endpoint
    tid='cms/market/'+kind
    folder=install(market,tid,tmp_path)
    is_html=kind=='discuz-forum'
    routes['/bad']=lambda q:(200,'text/html' if is_html else 'application/json',body.encode())
    raw=TemplateCatalog(folder).render(tid,{'forum_url' if is_html else 'products_url':origin+'/bad'})
    result,sql,jl,cs,errors=run_project(tmp_path/'bad',raw,origin)
    assert result['status']=='failed' and [e[0] for e in errors]==['extract']
    assert diagnostic in errors[0][2]
    assert sql==jl==cs==[] and [p for p,q in events]==['/bad']


def test_drupal_old_parameter_is_not_a_silent_article_request():
    tid='cms/market/drupal-jsonapi'
    with pytest.raises(ValueError,match='content_type'):
        TemplateCatalog(candidate(tid)).render(tid,{'site_url':'https://example.invalid','bundle':'page'})


@pytest.mark.parametrize('tid', ['cms/market/shopify-public', 'cms/market/discuz-forum'])
def test_versioned_collection_candidate_through_actual_cli(tid, market, tmp_path):
    # Use the current actual host and its CLI; never patch a version constant.
    registry, trust, entries = market
    data = yaml.safe_load((candidate(tid) / 'template.yaml').read_bytes())
    assert data['template']['min_core_version'] == '1.3.1'
    assert entries[tid]['compatible_core'] == data['template']['compatible_core'] == '>=1.3.1'
    assert data['extract']['processor_options']['collection_contract']
    project = tmp_path / 'project'
    project.mkdir()
    config = project / 'task.yaml'
    config.write_text(yaml.safe_dump({
        'project': {'name': 'test'},
        'source': {'kind': 'rest', 'seeds': ['https://example.invalid']},
        'plugins': {'catalog_url': str(registry), 'trust_public_key': str(trust)},
    }), encoding='utf8')
    run = subprocess.run(
        [sys.executable, '-m', 'omnicrawler', 'templates', 'install', tid, '-c', str(config),
         '--expect-version', '2.0.0'], cwd=tmp_path, capture_output=True, text=True, timeout=45,
    )
    assert run.returncode == 0, (run.stdout, run.stderr)
    dest = project / 'templates_installed'
    assert verify_installed_template(dest, tid, str(trust))[0]
    assert not (tmp_path / 'templates_installed').exists()


@pytest.mark.parametrize('tid', ['cms/market/shopify-public', 'cms/market/discuz-forum'])
def test_actual_legacy_130_reader_only_checks_signatures(tid, market, tmp_path):
    # Historical compatibility audit: it is wrong to use a new installer with
    # __version__ patched to 1.3.0 as evidence of v1.3.0's behaviour.
    legacy = os.environ.get('OMNI_TEST_TAG_130_SRC')
    if not legacy:
        pytest.skip('original v1.3.0 source tree not provided (OMNI_TEST_TAG_130_SRC)')
    registry, trust, _ = market
    code = """
import json, sys, pathlib
from omnicrawler import __version__, __file__ as origin
from omnicrawler.plugins.market_client import download_template_and_verify, verify_installed_template
from omnicrawler.templates.template_catalog import TemplateCatalog

base, tid, catalog, trust, dest = sys.argv[1:]
assert pathlib.Path(origin).resolve().is_relative_to(pathlib.Path(base).resolve())
assert __version__ == '1.3.0', __version__
installed = download_template_and_verify(tid, catalog, dest, trust)
assert verify_installed_template(dest, tid, trust)[0]
record = TemplateCatalog(installed.parent).get(tid)
assert record.metadata.min_core_version == '1.3.1'
parameters = json.loads((installed.parent/'sample/fixture.json').read_bytes())['parameters']
assert 'collection_contract' in TemplateCatalog(installed.parent).render(record, parameters)['extract']['processor_options']
"""
    result = subprocess.run(
        [sys.executable, '-c', code, legacy, tid, str(registry), str(trust), str(tmp_path/'legacy')],
        cwd=tmp_path, env={**os.environ, 'PYTHONPATH': str(Path(legacy).resolve())},
        capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
