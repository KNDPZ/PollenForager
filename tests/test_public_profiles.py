"""BioScrapper public profile: locally stored data, scraped-only related links."""
import json
from fastapi.testclient import TestClient
from app import main,db,jobs


def test_public_profile_shows_all_saved_sections_and_does_not_enqueue(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as client:
        page=client.get('/')
        assert page.status_code==200
        for identifier in ('publicProfile','profileInformation','profilePhotoGrid','viewerThumbs','profileBack'):
            assert 'id="'+identifier+'"' in page.text
        assert '/static/main.js?v=0.1.10' in page.text
        with db.db() as conn:
            artist_id=db.upsert_artist(conn,'Hatsune Miku',16)
            scraped_related=db.upsert_artist(conn,'Kasane Teto',12)
            unsaved=db.upsert_artist(conn,'Not yet scraped',120)
            artist=db.get_artist(conn,artist_id)
            saved=db.get_artist(conn,scraped_related)
            for image_id,aid,row in (('miku-img',artist_id,artist),('teto-img',scraped_related,saved)):
                conn.execute('INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?)',(
                    image_id,aid,'https://www.last.fm/music/'+row['name'].replace(' ','+')+'/+images',
                    'https://example.org/image.jpg',db.source_key(row),'images/'+image_id+'.jpg',
                    'sha','image/jpeg',8,db.now()))
            for section,content in (
                ('biography',{'summary':'A virtual singer','content':'A virtual singer from Japan',
                              'listeners':32,'playcount':195,'mbid':'1234'}),
                ('popular_tracks',[{'rank':1,'name':'World is Mine','playcount':500}]),
                ('tags',[{'name':'Vocaloid','count':40},{'name':'J-pop','count':20}]),
                ('similar_artists',[{'name':'Kasane Teto'},{'name':'Not yet scraped'}]),
            ):
                conn.execute('INSERT INTO artist_information VALUES (?,?,?,?,?,?)',(
                    artist_id,db.source_key(artist),section,json.dumps(content),
                    'https://www.last.fm/music/Hatsune+Miku',db.now()))
            # An unscraped artist with a matching tag must never appear publicly.
            conn.execute('INSERT INTO artist_information VALUES (?,?,?,?,?,?)',(
                unsaved,db.source_key(db.get_artist(conn,unsaved)),'tags',
                json.dumps([{'name':'Vocaloid'}]),'https://www.last.fm/music/Not+yet+scraped',db.now()))
            prior_jobs=conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
        endpoint='/api/public/artists/'+artist_id
        detail=client.get(endpoint)
        assert detail.status_code==200
        payload=detail.json()
        assert payload['name']=='Hatsune Miku' and payload['count']==1
        assert '/media/miku-img?' in payload['items'][0]['url']
        assert payload['information']['sections']['biography']['data']['content']=='A virtual singer from Japan'
        assert payload['information']['sections']['popular_tracks']['data'][0]['name']=='World is Mine'
        assert payload['information']['sections']['tags']['data'][0]['name']=='Vocaloid'
        assert payload['similar_artists']==[
            {'name':'Kasane Teto','artist_id':scraped_related},
            {'name':'Not yet scraped','artist_id':None},
        ]
        r=client.get('/api/public/artists?tag=vOcAlOiD')
        assert r.status_code==200 and r.json()['total']==1
        assert r.json()['items'][0]['id']==artist_id
        assert client.get('/api/public/artists?tag=J-pop').json()['total']==1
        assert client.get('/api/public/artists?tag=Japanese').json()['total']==0
        assert client.get('/api/public/artists/'+unsaved).status_code==404
        with db.db() as conn:
            assert conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]==prior_jobs
        assert client.get('/api/v1/artists').status_code==401
        assert client.get('/api/admin/connection').status_code==401


def test_public_profile_never_leaks_stale_identity(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as client:
        with db.db() as conn:
            artist_id=db.upsert_artist(conn,'One name',4)
            artist=db.get_artist(conn,artist_id)
            identity=db.source_key(artist)
            conn.execute('INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?)',(
                'stale',artist_id,'https://www.last.fm/music/One+name/+images','https://example.org/1',
                identity,'images/one.jpg','sha','image/jpeg',2,db.now()))
            conn.execute('INSERT INTO artist_information VALUES (?,?,?,?,?,?)',(
                artist_id,identity,'biography',json.dumps({'content':'Stale identity'}),
                'https://www.last.fm/music/One+name',db.now()))
        assert client.get('/api/public/artists/'+artist_id).json()['information']['sections']['biography']['data']['content']=='Stale identity'
        with db.db() as conn:
            conn.execute("UPDATE artists SET source_name='Different identity' WHERE id=?",(artist_id,))
        assert client.get('/api/public/artists/'+artist_id).status_code==404
        assert client.get('/api/public/artists').json()['total']==0
