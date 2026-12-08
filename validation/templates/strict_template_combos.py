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
from test_template_candidates import ROOT, endpoint, run_project  # noqa: F401 -- pytest fixture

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
