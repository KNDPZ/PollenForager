"""WASP-to-PollenForager master sync is optional and independently authorized."""
from fastapi.testclient import TestClient
from app import db, main, jobs


def test_sync_requires_write_key_and_preserves_collaboration_membership(monkeypatch):
    monkeypatch.setattr(jobs.worker, 'start', lambda:None)
    monkeypatch.setattr(jobs.worker, 'close', lambda:None)
    payload={'instance_id':'wasp_test_instance','items':[
      {'master_artist_id':'wasp_taylor','master_name':'Taylor Swift','primary_wasp_name':'Taylor Swift',
       'wasp_aliases':['Taylor Swift','Taylor Swift & Keith Urban']},
      {'master_artist_id':'wasp_keith','master_name':'Keith Urban','primary_wasp_name':'Keith Urban',
       'wasp_aliases':['Keith Urban','Taylor Swift & Keith Urban']}]}
    with TestClient(main.app) as c:
        ordinary=db.credentials()['api_key']
        sync=db.credentials()['sync_key']
        assert c.put('/api/v1/wasp-master-sync',json=payload,headers={'X-API-Key':ordinary}).status_code==401
        response=c.put('/api/v1/wasp-master-sync',json=payload,headers={'X-Pollen-Sync-Key':sync})
        assert response.status_code==200,response.text
        assert response.json()['received']==2
        fetched=c.get('/api/v1/wasp-master-sync?instance_id=wasp_test_instance',headers={'X-API-Key':ordinary})
        assert fetched.status_code==200
        assert len(fetched.json()['items'])==2
        assert all('Taylor Swift & Keith Urban' in row['wasp_aliases'] for row in fetched.json()['items'])
        # No gallery or original Last.fm profiles created by synchronizing names.
        with db.db() as conn:
            assert conn.execute('SELECT COUNT(*) FROM artists').fetchone()[0]==0
            assert conn.execute('SELECT COUNT(*) FROM artist_profile_sources').fetchone()[0]==0
            assert conn.execute('SELECT COUNT(*) FROM images').fetchone()[0]==0
        assert c.put('/api/v1/wasp-master-sync',json=payload,headers={'X-Pollen-Sync-Key':sync}).json()['received']==2
        assert len(c.get('/api/v1/wasp-master-sync',headers={'X-API-Key':ordinary}).json()['items'])==2
