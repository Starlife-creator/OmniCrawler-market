"""Opt-in Linux acceptance. Runs normal strict workers; missing capability must FAIL, never skip."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest

from omnicrawler.plugins.market_client import (
    download_and_verify,download_template_and_verify,verify_installed,verify_installed_template,
)
from omnicrawler.plugins.plugins import MARKET_DIR_NAME
from omnicrawler.templates.template_catalog import TemplateCatalog
from test_template_candidates import ROOT, endpoint, market, run_project  # noqa: F401 -- pytest fixture

STOPS = 'stop_id,stop_name,stop_lat,stop_lon\r\n0007,"Park, North",1.2,3.4\r\n0008,South,,\r\n'.encode()
WEATHER = {'latitude':47,'longitude':8,'timezone':'UTC','utc_offset_seconds':0,
    'hourly_units':{'time':'iso8601','temperature_2m':'°C','precipitation':'mm','wind_speed_10m':'km/h'},
    'hourly':{'time':['2026-01-02T00:00','2026-01-02T01:00'],'temperature_2m':[0,None],
              'precipitation':[None,0],'wind_speed_10m':[5,7]}}


def load_signed_job(work,tid,params,pid=None):
    work.mkdir(parents=True,exist_ok=True)
    market=Path(os.environ.get('OMNICRAWLER_TEST_MARKET',ROOT)).resolve()
    trust=str(market/'keys/plugin_trust.pub.pem')
    dest=work/'signed-templates'
    f=download_template_and_verify(tid,str(market),dest,trust)
    ok,reason=verify_installed_template(dest,tid,trust)
    assert ok,reason
    raw=TemplateCatalog(f.parent).render(tid,params)
    if pid:
        p=download_and_verify(pid,str(market),work/MARKET_DIR_NAME,trust)
        ok,reason=verify_installed(work/MARKET_DIR_NAME,pid,trust)
        assert ok,reason
        raw['plugins']={'paths':[str(p.relative_to(work))],'signature_policy':'strict',
                        'trust_public_key':trust,'enabled_market_plugins':[pid]}
    return raw


@pytest.mark.parametrize('shape',['positive','empty','unequal'])
def test_openmeteo_strict_worker(shape,endpoint,tmp_path):
    origin,routes,_=endpoint
    data=json.loads(json.dumps(WEATHER))
    if shape=='empty': data['hourly']={key:[] for key in data['hourly']}
    if shape=='unequal': data['hourly']['time'].pop()
    routes['/weather']=lambda q:(200,'application/json',json.dumps(data).encode())
    raw=load_signed_job(tmp_path,'environment/market/openmeteo-weather',
                        {'latitude':'47','longitude':'8'},'hourly-weather-rows')
    raw['source']['seeds']=[origin+'/weather']
    result,sql,jl,cs,errors=run_project(tmp_path,raw,origin)
    if shape=='unequal':
        assert result['status']=='failed' and errors and '列长度不一致' in str(errors), (result,errors)
        assert not sql and not jl and not cs
        return
    assert result['status']=='succeeded' and not errors,(result,errors)
    if shape=='empty':
        assert sql==jl==cs==[]
        return
    for rows in [sql,jl]:
        assert [('temperature_2m' in r,r.get('temperature_2m'),'precipitation' in r,r.get('precipitation')) for r in rows]==[
            (True,0,True,None),(True,None,True,0)]
        assert [r['time'] for r in rows]==data['hourly']['time']
    assert [(r['temperature_2m'],r['precipitation']) for r in cs]==[('0',''),('','0')]


def test_gtfs_signed_download_then_local_strict_parser(endpoint,tmp_path):
    origin,routes,_=endpoint
    data=io.BytesIO()
    with ZipFile(data,'w') as z:
        z.writestr('stops.txt',STOPS)
    routes['/test-gtfs.zip']=lambda q:(200,'application/zip',data.getvalue())
    down=tmp_path/'download'
    raw=load_signed_job(down,'transport/market/gtfs-static',{'feed_url':origin+'/test-gtfs.zip'})
    result,_,_,_,errors=run_project(down,raw,origin)
    assert result['status']=='succeeded' and not errors,(result,errors)
    with closing(sqlite3.connect(down/'work/state.sqlite3')) as db:
        asset,=db.execute('select local_path,sha256 from artifacts').fetchall()
    assert Path(asset[0]).read_bytes()==data.getvalue()
    assert asset[1]==hashlib.sha256(data.getvalue()).hexdigest()
    with ZipFile(asset[0]) as archive:
        recovered=archive.read('stops.txt')
    assert recovered==STOPS
    for case in ('without_plugin','valid','missing_required_header','ragged'):
        case_dir=tmp_path/case
        raw=load_signed_job(case_dir,'transport/market/gtfs-stops',{'stops_file':'stops.txt'},
                            None if case=='without_plugin' else 'csv-to-records')
        content={'ragged':recovered+b'0009,Missing cell,1.0\r\n','missing_required_header':b'stop_id,stop_name\n0001,North\n'}.get(case,recovered)
        (case_dir/'stops.txt').write_bytes(content)
        result,sql,jl,cs,errors=run_project(case_dir,raw,origin)
        if case in ('without_plugin','missing_required_header'):
            marker='csv-to-records' if case=='without_plugin' else 'CSV 缺少必需列'
            assert result['status']=='failed' and marker in str(errors),(result,errors)
            assert sql==jl==cs==[]
        elif case=='ragged':
            # This template explicitly declares required_fields; the signed processor
            # rejects the file as a unit rather than partially delivering valid rows.
            assert result['status']=='failed' and 'CSV 数据行的列数与表头不符' in str(errors),(result,errors)
            assert sql==jl==cs==[]
        else:
            assert result['status']=='succeeded' and not errors,(result,errors)
            for rows in (sql,jl,cs):
                assert [(r['stop_id'],r['stop_name'],r['stop_lat'],r['stop_lon']) for r in rows]==[
                    ('0007','Park, North','1.2','3.4'),('0008','South','','')]


def test_wordpress_candidate_feed_reads_persisted_records_and_utc(endpoint,market,tmp_path):
    """Inter-repository acceptance after the data and template lanes are integrated."""
    from datetime import UTC, datetime
    import shutil
    import yaml
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from omnicrawler.plugins.identity import UserIdentity
    from omnicrawler.plugins.package_manifest import MANIFEST_NAME, MAINTAINER_SIGNATURE_NAME, sign_creator_package
    from omnicrawler.services.plugin_application import PluginApplicationService
    from test_template_candidates import install

    origin,routes,_=endpoint
    tid='cms/market/wordpress-rest'
    template=install(market,tid,tmp_path)
    body=(template/'sample/body.txt').read_bytes()
    routes['/wp-json/wp/v2/posts']=lambda q:(200,'application/json',body)
    raw=TemplateCatalog(template).render(tid,{'site_url':origin,'end_page':1})
    staged=Path(os.environ.get('OMNICRAWLER_TEST_CANDIDATES',ROOT/'candidates'))
    plugin=staged/'plugins/feed-builder/1.0.2'
    assert (plugin/'plugin.py').is_file(), 'Integrated feed-builder 1.0.2 source required'
    registry=tmp_path/'test-plugins'
    rel='plugins/feed-builder/1.0.2'
    source=registry/rel
    shutil.copytree(plugin,source,ignore=shutil.ignore_patterns('__pycache__','.pytest_cache'))
    creator=UserIdentity('fixture',Ed25519PrivateKey.generate(),datetime.now(UTC))
    maintainer=Ed25519PrivateKey.generate()
    manifest=yaml.safe_load((source/'plugin.yaml').read_bytes())
    manifest.update(publisher=creator.username,author_fingerprint=creator.key_fingerprint)
    (source/'plugin.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True),encoding='utf8')
    signed=sign_creator_package(source,package_type='plugin',package_id='feed-builder',version='1.0.2',identity=creator)
    (source/MAINTAINER_SIGNATURE_NAME).write_bytes(maintainer.sign((source/MANIFEST_NAME).read_bytes()))
    (source/'plugin.py.sig').write_bytes(maintainer.sign((source/'plugin.py').read_bytes()))
    entry={**manifest,'signature_algorithm':'ed25519','plugin_file':rel+'/plugin.py',
           'signature_file':rel+'/plugin.py.sig','package_manifest_file':rel+'/'+MANIFEST_NAME,
           'creator_package_signature_file':rel+'/package.manifest.creator.sig',
           'maintainer_package_signature_file':rel+'/'+MAINTAINER_SIGNATURE_NAME,
           'package_manifest_sha256':signed.manifest_sha256}
    b=json.dumps({'schema_version':1,'sequence':1,'plugins':[entry],'templates':[]}).encode()
    (registry/'catalog.json').write_bytes(b)
    (registry/'catalog.json.sig').write_bytes(maintainer.sign(b))
    trust=tmp_path/'test-plugin.pub.pem'
    trust.write_bytes(maintainer.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    work=tmp_path/'wordpress'
    dest=work/MARKET_DIR_NAME
    download_and_verify('feed-builder',str(registry),dest,str(trust))
    ok,reason=verify_installed(dest,'feed-builder',str(trust))
    assert ok,reason
    service=PluginApplicationService(dest,str(trust))
    approved=service.authorize_activation(service.preview_activation('feed-builder'))
    raw['plugins']=service.enable_project_plugin({'paths':[MARKET_DIR_NAME+'/'],'signature_policy':'strict',
                                                'trust_public_key':str(trust)},approved)
    raw['outputs'].update(plugin_exporters=['feed-builder'],exporter_options={
        'feed-builder':{'format':'json','channel':{'title':'fixture'},'name':'articles.feed.json'}})
    result,sql,jl,cs,errors=run_project(work,raw,origin)
    assert result['status']=='succeeded' and not errors,(result,errors)
    for rows in (sql,jl,cs):
        assert [v['title'] for v in rows]==['A','B']
    (file,)=list((work/'work/output').rglob('articles.feed.json'))
    feed=json.loads(file.read_bytes())
    assert [(r['url'],r['content_html']) for r in feed['items']]==[
        ('https://example.test/a','<p>A</p>'),('https://example.test/b','<p>B</p>')]
    assert feed['items'][0]['date_published']=='2026-01-01T02:00:00Z'
    assert 'date_published' not in feed['items'][1]
