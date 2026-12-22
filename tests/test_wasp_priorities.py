"""WASP public trending signals never bypass manual priority or create duplicate collections."""
from __future__ import annotations
import httpx
from fastapi.testclient import TestClient
from app import db, jobs, main, priorities, provider

ORIGIN='http://host.docker.internal:8080'

class FakeWASP:
    def __init__(self, chart=None, telemetry=None, requests=None, fail=()):
        self.chart = chart if chart is not None else [{'name':'A top song','artist':'Chart Star','plays':400}]
        self.telemetry = telemetry if telemetry is not None else {'topArtists':[{'name':'Telemetry Star','plays':90}], 'topTracks':[], 'topAlbums':[]}
        self.requests = requests if requests is not None else [{'kind':'song','artist':'Demand Star','title':'Please add','id':'1'}]
        self.fail=set(fail)
        self.calls=[]
    def get(self, url, **kwargs):
        self.calls.append((url,kwargs))
        assert url.startswith(ORIGIN+'/api/'),url
        assert kwargs.get('follow_redirects') is False
        if url.endswith('/api/version'):value={'version':'18.10.2'}
        elif url.endswith('/api/catalog-version'):value={'revision':'abcd-ef'}
        elif url.endswith('/api/requests'):value=self.requests
        elif url.endswith('/api/radio/top'):value=self.chart
        elif '/api/telemetry?' in url:value=self.telemetry
        else:raise AssertionError(url)
        if any(x in url for x in self.fail):return httpx.Response(503,json={'error':'Provider error'})
        return httpx.Response(200,json=value)


def make_artist(conn,name,kind='auto'):
    aid=db.upsert_artist(conn,name,1)
    jid=db.queue_job(conn,aid,db.source_key(db.get_artist(conn,aid)),manual=(kind=='manual'),on_demand=(kind=='on_demand'))
    return aid,jid


def test_signals_reorder_existing_jobs_and_keep_manual_first():
    db.set_setting('auto_collect','0')
    with db.db() as conn:
        for artist,kind in [('Normal','auto'),('Telemetry Star','auto'),('Chart Star','auto'),('Demand Star','auto'),('Manual','manual'),('On demand','on_demand')]:
            make_artist(conn,artist,kind)
    fake=FakeWASP()
    result=priorities.refresh(fake,ORIGIN)
    assert result['ok'] and len(result['updated'])==3
    with db.db() as conn:
        ranked=[(r['name'],r['trend_reason']) for r in conn.execute('SELECT a.name,j.trend_reason FROM jobs j JOIN artists a ON a.id=j.artist_id WHERE j.status=\'queued\' ORDER BY '+db.QUEUE_ORDER)]
    assert [x[0] for x in ranked]==['Manual','On demand','Demand Star','Chart Star','Telemetry Star','Normal']
    assert ranked[2][1]=='Song in demand' and ranked[3][1]=='WASP chart'
    assert len(fake.calls)==5
    assert all(x[1].get('follow_redirects') is False for x in fake.calls)


def test_new_job_inherits_rank_and_failed_source_keeps_prior_snapshot():
    db.set_setting('auto_collect','0')
    with db.db() as conn:
        a=db.upsert_artist(conn,'Chart Star',1)
    assert priorities.refresh(FakeWASP(),ORIGIN)['ok']
    with db.db() as conn:
        jid=db.queue_job(conn,a,db.source_key(db.get_artist(conn,a)))
        assert conn.execute('SELECT trend_reason FROM jobs WHERE id=?',(jid,)).fetchone()['trend_reason']=='WASP chart'
    fake=FakeWASP(chart=[{'artist':'Other Artist','plays':1}],fail={'/api/radio/top'})
    result=priorities.refresh(fake,ORIGIN)
    assert result['ok'] and 'chart' not in result['updated']
    with db.db() as conn:
        assert conn.execute('SELECT trend_reason FROM jobs WHERE id=?',(jid,)).fetchone()['trend_reason']=='WASP chart'


def test_priority_bootstrap_only_missing_sections_and_no_duplicate_jobs():
    with db.db() as conn:
        a=db.upsert_artist(conn,'Demand Star',1)
        b=db.upsert_artist(conn,'Chart Star',1)
        # Complete artist already in local cache should never be scraped again.
        for section in ('biography','popular_tracks','tags','similar_artists'):
            conn.execute('INSERT INTO artist_information VALUES(?,?,?,?,?,?)',(b,'chart star',section,'{}','https://www.last.fm',db.now()))
        conn.execute('INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?)',('imageid',b,'https://www.last.fm','https://lastfm.freetls.fastly.net/p','chart star','images/f.jpg','abc','image/jpeg',100,db.now()))
    result=priorities.refresh(FakeWASP(),ORIGIN)
    assert result['ok']
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE artist_id=? AND status='queued'",(a,)).fetchone()[0]==1
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE artist_id=? AND status='queued'",(b,)).fetchone()[0]==0
    priorities.refresh(FakeWASP(),ORIGIN)
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE artist_id=? AND status='queued'",(a,)).fetchone()[0]==1


def test_deferred_429_does_not_drop_job_and_is_not_runnable(monkeypatch):
    db.set_setting('auto_collect','0')
    with db.db() as conn:
        aid,jid=make_artist(conn,'Rate limited')
        second,_=make_artist(conn,'Other artist')
    monkeypatch.setattr(jobs.information,'collect_information',lambda *args,**kw:{'status':'collected','saved':[],'errors':{}})
    def blocked(*args,**kwargs):raise provider.AccessDenied('Source denied collection (HTTP 429)',retry_after=900)
    monkeypatch.setattr(jobs.provider,'collect_artist',blocked)
    worker=jobs.Worker()
    worker.process_one()
    with db.db() as conn:
        row=conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        assert row['status']=='queued' and row['retry_at']>=db.now()+895
        assert worker.cooldown_until>0
        eligible=conn.execute("SELECT artist_id FROM jobs j WHERE status='queued' AND retry_at<=? ORDER BY "+db.QUEUE_ORDER+' LIMIT 1',(db.now(),)).fetchone()
        assert eligible['artist_id']==second


def test_unsafe_redirect_does_not_trigger_provider_wide_pause(monkeypatch):
    with db.db() as conn:
        _,jid=make_artist(conn,'Redirected artist')
    monkeypatch.setattr(jobs.information,'collect_information',lambda *a,**kw:{'status':'collected','saved':[],'errors':{}})
    monkeypatch.setattr(jobs.provider,'collect_artist',lambda *a,**kw: (_ for _ in ()).throw(provider.AccessDenied('Source redirected outside allowed gallery pages')))
    worker=jobs.Worker()
    worker.process_one()
    assert worker.cooldown_until==0
    with db.db() as conn:
        assert conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()['status']=='failed'


def test_admin_priority_refresh_needs_auth(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as c:
        assert c.post('/api/admin/priority-refresh').status_code==401
        admin={'Authorization':'Bearer '+c.post('/api/login',json={'password':'test-admin-password-1234'}).json()['token']}
        assert c.post('/api/admin/priority-refresh',headers=admin).json()['queued']
        assert c.get('/api/admin/status',headers=admin).json()['priority_enabled']


def test_signal_parsing_bounded_requested_artist_enrollment():
    assert priorities.evidence([{'kind':'artist','title':'AC/DC'}],'demand')['ac/dc'][0]>100000
    assert 'ac/dc' in priorities.evidence({'topArtists':[{'name':'AC/DC','plays':25}]},'telemetry')
    assert not priorities.evidence([{'kind':'song','artist':'Unknown Artist'}],'demand')
    db.set_setting('auto_collect','1')
    priorities.refresh(FakeWASP(requests=[{'kind':'song','artist':'Entirely Unknown'}],chart=[],telemetry={'topArtists':[]}),ORIGIN)
    with db.db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM artists').fetchone()[0]==1
        artist=conn.execute('SELECT * FROM artists LIMIT 1').fetchone()
        assert artist['name']=='Entirely Unknown' and artist['wasp_count']==0
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE artist_id=? AND status='queued'",(artist['id'],)).fetchone()[0]==1


def test_native_wasp_catalogue_most_listened_signal(monkeypatch):
    from app import wasp
    import contextlib
    import json
    class FakeCatalogue(FakeWASP):
        def stream(self,method,url,**kwargs):
            assert url==ORIGIN+'/api/tracks' and kwargs.get('follow_redirects') is False
            rows=[{'id':'1','artist':'Native Hit','title':'Song A','plays':1200},
                  {'id':'2','artist':'Native Hit','title':'Song B','plays':400},
                  {'id':'3','artist':'Private Artist','title':'Delisted','plays':9999,'delisted':True}]
            return contextlib.nullcontext(httpx.Response(200,headers={'content-type':'application/json'},content=json.dumps(rows).encode()))
    monkeypatch.setattr(wasp,'candidates',lambda:[ORIGIN])
    fake=FakeCatalogue()
    result=wasp.scan_wasp(client=fake)
    assert result['ok'] and result['tracks']==3
    with db.db() as conn:
        hit=conn.execute("SELECT * FROM wasp_priority_signals WHERE source='catalog_chart' AND name_key='native hit'").fetchone()
        assert hit and hit['priority']>=221600
        assert not conn.execute("SELECT 1 FROM wasp_priority_signals WHERE name_key='private artist'").fetchone()
    # Priorities overlay also works for already-scanned artist jobs.
    assert priorities.refresh(fake,ORIGIN)['ok']
    with db.db() as conn:
        row=conn.execute("SELECT trend_reason FROM jobs j JOIN artists a ON a.id=j.artist_id WHERE a.name='Native Hit'").fetchone()
        assert row['trend_reason']=='WASP most listened'


def test_temporarily_unavailable_provider_is_deferred_without_global_pause(monkeypatch):
    with db.db() as conn:
        _,jid=make_artist(conn,'Temporary provider outage')
    monkeypatch.setattr(jobs.information,'collect_information',lambda *a,**kw:{'status':'collected','saved':[],'errors':{}})
    monkeypatch.setattr(jobs.provider,'collect_artist',lambda *a,**kw: (_ for _ in ()).throw(provider.ProviderError('Source page HTTP 503')))
    worker=jobs.Worker()
    worker.process_one()
    assert worker.cooldown_until==0
    with db.db() as conn:
        result=conn.execute('SELECT status,retry_at FROM jobs WHERE id=?',(jid,)).fetchone()
        assert result['status']=='queued' and result['retry_at']>=db.now()+590


def test_trend_toggle_clears_existing_ranks_and_blocks_new_inheritance(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    db.set_setting('auto_collect','0')
    with db.db() as conn:
        aid,jid=make_artist(conn,'Demand Star')
    priorities.refresh(FakeWASP(),ORIGIN)
    with TestClient(main.app) as client:
        auth={'Authorization':'Bearer '+client.post('/api/login',json={'password':'test-admin-password-1234'}).json()['token']}
        r=client.put('/api/admin/config',headers=auth,json={'server_url':ORIGIN,'auto_collect':False,'priority_enabled':False,'max_images':50})
        assert r.status_code==200
        with db.db() as conn:
            assert conn.execute('SELECT trend_priority FROM jobs WHERE id=?',(jid,)).fetchone()['trend_priority']==0
        with db.db() as conn:
            conn.execute("UPDATE jobs SET status='done' WHERE id=?",(jid,))
            new_id=db.queue_job(conn,aid,db.source_key(db.get_artist(conn,aid)))
            assert conn.execute('SELECT trend_priority FROM jobs WHERE id=?',(new_id,)).fetchone()['trend_priority']==0


def test_unknown_demand_artist_enrollment_is_capped():
    db.set_setting('auto_collect','0')
    requests=[{'kind':'song','artist':'Requested Artist '+str(i),'title':'Track'} for i in range(30)]
    assert priorities.refresh(FakeWASP(requests=requests,chart=[],telemetry={'topArtists':[]}),ORIGIN)['ok']
    with db.db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM artists').fetchone()[0]==10
