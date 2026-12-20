"""PollenForager v0.1.9: real Unicode links, linked sources and safe aliases."""
import json
import hashlib
from fastapi.testclient import TestClient
import pytest
from app import db, main, jobs, profiles, information, provider

JAPANESE='https://www.last.fm/music/%252B%CE%B1%2F%E3%81%82%E3%82%8B%E3%81%B5%E3%81%81%E3%81%8D%E3%82%85%E3%82%93%E3%80%82'


def test_japanese_urls_and_encoded_slashes_are_canonical():
    parsed=profiles.from_lastfm_url(JAPANESE)
    assert parsed['artist_name']=='+α/あるふぁきゅん。'
    assert parsed['profile_url'].startswith('https://www.last.fm/music/%2B%CE%B1%2F')
    assert '%252B' not in parsed['profile_url']
    assert provider.is_gallery_url(parsed['gallery_url'])
    assert information.is_artist_information_url(parsed['profile_url']+'/+tags')
    assert profiles.from_lastfm_url(parsed['gallery_url'])['profile_url']==parsed['profile_url']
    assert profiles.from_lastfm_url('https://www.last.fm/music/+α/あるふぁきゅん。')['artist_name']==parsed['artist_name']
    assert profiles.from_lastfm_url('https://www.last.fm/music/System+of+a+Down/+images')['artist_name']=='System of a Down'
    assert profiles.from_lastfm_url('https://www.last.fm/music/AC%2FDC')['artist_name']=='AC/DC'
    for invalid in ('http://127.0.0.1/music/A', 'https://evil.example/music/A',
                    'https://www.last.fm/music/..%2Fadmin',
                    'https://www.last.fm/music/A?url=http://127.0.0.1',
                    'https://www.last.fm/music/A%00'):
        with pytest.raises(profiles.ProfileError):profiles.from_lastfm_url(invalid)


def _login(client):
    r=client.post('/api/login',json={'username':'admin','password':'test-admin-password-1234'})
    assert r.status_code==200
    return {'Authorization':'Bearer '+r.json()['token']}


def test_master_profile_save_gallery_cache_and_merge_contract(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as c:
        admin=_login(c)
        with db.db() as conn:
            aid=db.upsert_artist(conn,'+a',9)
            linked=db.upsert_artist(conn,'+α/あるふぁきゅん。',4)
            a=db.get_artist(conn,aid)
            old_key=db.source_key(a)
            conn.execute('INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?)',(
                'old_img',aid,'https://www.last.fm/music/%2Ba/+images/abc','https://lastfm.freetls.fastly.net/i/u/a.jpg',
                old_key,'images/a.jpg','sha-a','image/jpeg',111,db.now()))
        payload={'display_name':'+α / Alfakyun','lastfm_profiles':[
            'https://www.last.fm/music/%2Ba',JAPANESE,'https://www.last.fm/music/%2Ba/+images'],
            'wasp_aliases':['+α/あるふぁきゅん。','+a & Hatsune Miku']}
        assert c.put(f'/api/admin/artists/{aid}/master-profile',json=payload).status_code==401
        response=c.put(f'/api/admin/artists/{aid}/master-profile',json=payload,headers=admin)
        assert response.status_code==200,response.text
        assert response.json()['profile_count']==2
        assert response.json()['wasp_updated'] is False
        with db.db() as conn:
            key1,key2=profiles.active_keys(conn,db.get_artist(conn,aid))
            assert key1.endswith('%2ba/+images')
            # Existing photos from an equivalent default identity are preserved.
            assert conn.execute("SELECT identity_source FROM images WHERE id='old_img'").fetchone()[0]==key1
            conn.execute('INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?)',(
                'ja_img',aid,profiles.from_lastfm_url(JAPANESE)['gallery_url']+'/thumb',
                'https://lastfm.freetls.fastly.net/i/u/b.jpg',key2,'images/b.jpg','sha-b','image/jpeg',100,db.now()))
            for key,section,data in [(key1,'tags',[{'name':'rock'},{'name':'japan'}]),
                                     (key2,'tags',[{'name':'japan'},{'name':'utait e'}]),
                                     (key1,'biography',{'content':'Biography of +a'}),
                                     (key2,'biography',{'content':'Japanese biography'}),
                                     (key2,'popular_tracks',[{'name':'A song','rank':1}])]:
                conn.execute('INSERT INTO artist_information VALUES (?,?,?,?,?,?)',(
                    aid,key,section,json.dumps(data),profiles.from_lastfm_url(JAPANESE)['profile_url'],db.now()))
        reader={'X-API-Key':db.credentials()['api_key']}
        detail=c.get(f'/api/v1/artists/{aid}',headers=reader).json()
        assert detail['name']=='+α / Alfakyun' and detail['wasp_name']=='+a'
        assert len(detail['lastfm_profiles'])==2
        assert detail['wasp_aliases']==['+α/あるふぁきゅん。','+a & Hatsune Miku']
        gallery=c.get(f'/api/v1/artists/{aid}/gallery',headers=reader).json()
        assert {x['id'] for x in gallery['items']}=={'old_img','ja_img'}
        info=c.get(f'/api/v1/artists/{aid}/information?enqueue=false',headers=reader).json()
        assert [x['name'] for x in info['sections']['tags']['data']]==['rock','japan','utait e']
        assert len(info['section_profiles']['biography'])==2
        assert info['sections']['biography']['data']['content']=='Biography of +a'
        public=c.get(f'/api/public/artists/{aid}').json()
        assert public['name']=='+α / Alfakyun' and public['count']==2
        assert len(public['information']['source_profiles'])==2
        assert c.get('/api/public/artists?tag=japan').json()['total']==1
        assert c.get('/api/public/artists?tag=utait%20e').json()['items'][0]['id']==aid
        assert c.get('/api/v1/artist-merge-map').status_code==401
        maps=c.get('/api/v1/artist-merge-map',headers=reader).json()
        assert maps['items'][0]['master_artist_id']==aid
        assert maps['items'][0]['wasp_aliases'][1]=='+a & Hatsune Miku'
        # Do not actually reassign original catalogue rows, playlists or files.
        with db.db() as conn:
            assert db.get_artist(conn,linked)['name']=='+α/あるふぁきゅん。'
            assert db.get_artist(conn,aid)['name']=='+a'


def test_alias_conflicts_rejected_and_nonlastfm_hosts_blocked(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as c:
        admin=_login(c)
        with db.db() as conn:
            a=db.upsert_artist(conn,'Sabaton',350)
            b=db.upsert_artist(conn,'Another',40)
        base={'display_name':'Sabaton','lastfm_profiles':['https://www.last.fm/music/Sabaton'],
              'wasp_aliases':['Sabaton & Tina Guo']}
        assert c.put(f'/api/admin/artists/{a}/master-profile',json=base,headers=admin).status_code==200
        r=c.put(f'/api/admin/artists/{b}/master-profile',json={**base,'display_name':'Another',
                'wasp_aliases':['sabaton & tina guo']},headers=admin)
        assert r.status_code==422
        r=c.put(f'/api/admin/artists/{a}/master-profile',json={**base,
                'lastfm_profiles':['https://127.0.0.1/private']},headers=admin)
        assert r.status_code==422
        assert c.get(f'/api/v1/artists/{a}',headers=admin).json()['wasp_aliases']==['Sabaton & Tina Guo']


def test_metadata_collection_uses_each_curated_profile_and_reuses_cache():
    with db.db() as conn:
        aid=db.upsert_artist(conn,'Two names',4)
        art=db.get_artist(conn,aid)
        profiles.save_profile(conn,art,name='Master',profile_urls=[
            'https://www.last.fm/music/First','https://www.last.fm/music/Second'],wasp_aliases=[])
        art=db.get_artist(conn,aid)
    calls=[]
    class Scraper:
        def fetch(self,section,name):
            calls.append((name,section))
            if section=='biography':return ['<div class="wiki-content">This is the biography for '+name+'</div>']
            if section=='popular_tracks':return ['<tr class="chartlist-row"><td class="chartlist-name"><a href="/music/First/_/Song">Song '+name+'</a></td></tr>']
            if section=='tags':return ['<li class="tag-list-item"><a href="/tag/metal">metal</a></li>']
            if section=='similar_artists':return ['<li class="cover-art-list-item"><a href="/music/Another">Another</a></li>']
    first=information.collect_information(art,client=Scraper())
    assert first['status']=='collected' and len(calls)==8
    assert information.collect_information(art,client=Scraper())['status']=='cached'
    assert len(calls)==8
    data=information.information_for(art)
    assert len(data['section_profiles']['biography'])==2
    assert len(data['sections']['popular_tracks']['data'])==2
    assert len(data['sections']['tags']['data'])==1
    assert data['complete']


def test_collect_artist_reads_multiple_galleries_without_external_fetch():
    with db.db() as conn:
        aid=db.upsert_artist(conn,'A',3)
        art=db.get_artist(conn,aid)
        profiles.save_profile(conn,art,name='A',profile_urls=['https://www.last.fm/music/Artist1',
            'https://www.last.fm/music/Artist2'],wasp_aliases=[])
        art=db.get_artist(conn,aid)
    visited=[]
    class MockProvider:
        def list_first(self,url,limit):
            visited.append(url)
            return [{'page':url+'/a1'}]
        def get_photo(self,page):return 'https://lastfm.freetls.fastly.net/i/u/a.jpg'
        def download(self,url,path,maxbytes):
            body=url.encode();path.write_bytes(body)
            return {'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body),'mime':'image/jpeg','extension':'.jpg'}
    result=provider.collect_artist(art,provider=MockProvider())
    assert result['source_count']==2 and len(visited)==2
    assert result['found']==2
    with db.db() as conn:
        rows=conn.execute('SELECT DISTINCT identity_source FROM images WHERE artist_id=?',(aid,)).fetchall()
        assert len(rows)==2
