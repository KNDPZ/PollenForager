"""WASP-first, bounded, read-only public signal importer for the collection queue.

The existing catalogue scanner owns artist identity discovery. This importer never
creates artists or trusts arbitrary URLs supplied by a remote JSON payload.
"""
from __future__ import annotations
from collections import Counter
import logging
import time
from . import db as store, wasp

LOG=logging.getLogger('pollenforager.priorities')
SOURCES=('demand','chart','catalog_chart','telemetry')
ENDPOINTS={
    'demand':'/api/requests',
    'chart':'/api/radio/top',
    'telemetry':'/api/telemetry?period=month&scope=hive',
}
WEIGHTS={'demand':300_000,'chart':200_000,'telemetry':100_000}
MAX_RESPONSE=2_500_000


def name_key(value):
    if not isinstance(value,str):return ''
    name=' '.join(value.split())
    if not name or len(name)>200 or name.casefold() in ('unknown artist','various artists'):return ''
    return store.identity_key(name)


def evidence(payload,source):
    """Public aggregate signals only; avoid personal-listening or private-profile APIs."""
    counts=Counter()
    if source=='demand':
        if not isinstance(payload,list):raise ValueError('Invalid active requests response')
        if len(payload)>5000:raise ValueError('Too many request records')
        for row in payload:
            if not isinstance(row,dict):continue
            kind=str(row.get('kind') or '').lower()
            if kind not in ('song','artist','album'):continue
            # Artist requests can have their artist name in title.
            key=name_key(row.get('artist') or (row.get('title') if kind=='artist' else ''))
            if key:counts[key]+=1
    elif source=='chart':
        if not isinstance(payload,list) or len(payload)>150:raise ValueError('Invalid chart response')
        for row in payload:
            if not isinstance(row,dict):continue
            key=name_key(row.get('artist'))
            if key:counts[key]+=max(1,min(200_000,int(row.get('plays') or 0)))
    elif source=='telemetry':
        if not isinstance(payload,dict) or not isinstance(payload.get('topArtists'),list):
            raise ValueError('Invalid telemetry summary')
        # Listed artists AND the artist credits of charted tracks and albums.
        for field in ('topArtists','topTracks','topAlbums'):
            values=payload.get(field) or []
            if not isinstance(values,list) or len(values)>100:raise ValueError('Invalid telemetry ranking')
            for row in values:
                if not isinstance(row,dict):continue
                key=name_key(row.get('name') if field=='topArtists' else row.get('artist'))
                if key:counts[key]+=max(1,min(200_000,int(row.get('plays') or 0)))
    else:raise ValueError('Unknown source')
    return {k:(WEIGHTS[source]+min(50_000,v),{'demand':'Song in demand','chart':'WASP chart','telemetry':'WASP telemetry'}[source]) for k,v in counts.items()}


def requested_names(payload):
    """Bounded artist names from active, public WASP music requests only."""
    names={}
    if not isinstance(payload,list):return names
    for row in payload[:5000]:
        if not isinstance(row,dict) or row.get('kind') not in ('song','artist','album'):continue
        raw=row.get('artist') or (row.get('title') if row.get('kind')=='artist' else '')
        key=name_key(raw)
        if key and key not in names:
            name=' '.join(raw.split())
            if not any(ord(char)<32 for char in name):names[key]=name
    return names


def fetch_public(client,origin,path):
    r=client.get(origin+path,timeout=12,follow_redirects=False,headers={'Accept':'application/json'})
    if r.status_code!=200:raise ValueError('WASP priority HTTP %s'%r.status_code)
    if 'json' not in r.headers.get('content-type','').lower():raise ValueError('WASP priority response is not JSON')
    if len(r.content)>MAX_RESPONSE:raise ValueError('WASP priority response too large')
    return r.json()


def refresh(client=None,origin=None):
    """Refresh each successful source atomically. Failed sources keep a 24h snapshot."""
    import httpx
    own=client is None
    if own:client=httpx.Client(timeout=12,trust_env=False)
    try:
        target=origin or store.setting('detected_origin')
        if not target:return {'ok':False,'error':'Waiting for WASP catalogue discovery','updated':[]}
        target=wasp.normalize_server_url(target)
        # Never turn this into an open URL fetcher; revalidate the known WASP endpoint.
        if not wasp.validate_wasp(client,target):return {'ok':False,'error':'WASP identity validation failed','updated':[]}
        succeeded={};errors=[];demand_names={}
        for source,path in ENDPOINTS.items():
            try:
                payload=fetch_public(client,target,path)
                succeeded[source]=evidence(payload,source)
                if source=='demand':demand_names=requested_names(payload)
            except (httpx.HTTPError,ValueError,TypeError,OverflowError) as e:
                errors.append(source+': '+str(e)[:110])
        stamp=store.now()
        if succeeded:
            with store.db() as conn:
                if 'demand' in succeeded:
                    # A song request can precede the song's arrival on WASP.
                    # Cap new artist records so untrusted request text cannot
                    # flood persistent storage. Existing catalogue counts remain unchanged.
                    new_requests=0
                    for key,display_name in demand_names.items():
                        if new_requests>=10:break
                        if not conn.execute('SELECT 1 FROM artists WHERE name_key=?',(key,)).fetchone():
                            store.upsert_artist(conn,display_name,0)
                            new_requests+=1
                for source,rows in succeeded.items():
                    conn.execute('DELETE FROM wasp_priority_signals WHERE source=?',(source,))
                    conn.executemany('INSERT INTO wasp_priority_signals(name_key,source,priority,note,updated_at) VALUES(?,?,?,?,?)',
                        [(name,source,int(data[0]),data[1],stamp) for name,data in rows.items()])
                # Snapshot-only signals are allowed to expire. Older ranks cannot
                # continue to outrank fresh items forever if an endpoint fails.
                conn.execute("DELETE FROM wasp_priority_signals WHERE updated_at<? AND source<>'catalog_chart'",(stamp-86400,))
                conn.execute("""UPDATE jobs SET trend_priority=COALESCE((SELECT s.priority FROM
                     wasp_priority_signals s JOIN artists a ON a.name_key=s.name_key
                     WHERE a.id=jobs.artist_id ORDER BY s.priority DESC LIMIT 1),0),
                     trend_reason=COALESCE((SELECT s.note FROM wasp_priority_signals s
                     JOIN artists a ON a.name_key=s.name_key WHERE a.id=jobs.artist_id
                     ORDER BY s.priority DESC LIMIT 1),'') WHERE status='queued' AND
                     (trend_priority<>COALESCE((SELECT MAX(priority) FROM wasp_priority_signals s
                       JOIN artists a ON a.name_key=s.name_key WHERE a.id=jobs.artist_id),0)
                       OR trend_reason<>COALESCE((SELECT note FROM wasp_priority_signals s
                       JOIN artists a ON a.name_key=s.name_key WHERE a.id=jobs.artist_id
                       ORDER BY priority DESC LIMIT 1),'')) """)
                if store.setting('auto_collect','1')=='1' and store.setting('priority_enabled','1')=='1':
                    # Avoid aggressive provider scraping on repeat syncs. Queue at most
                    # 15 newly eligible, already-known WASP artists per refresh.
                    artists=conn.execute("""SELECT a.id,a.name,a.source_name,a.source_url,a.wasp_count,
                       (SELECT MAX(priority) FROM wasp_priority_signals WHERE name_key=a.name_key) AS rank
                       FROM artists a WHERE rank IS NOT NULL ORDER BY rank DESC LIMIT 120""").fetchall()
                    added=0
                    for a in artists:
                        if added>=15:break
                        source_key=store.source_key(a)
                        have_images=conn.execute('SELECT 1 FROM images WHERE artist_id=? AND identity_source=? LIMIT 1',(a['id'],source_key)).fetchone()
                        sections=conn.execute('SELECT COUNT(DISTINCT section) FROM artist_information WHERE artist_id=?',(a['id'],)).fetchone()[0]
                        if have_images and sections>=4:continue
                        if conn.execute("SELECT 1 FROM jobs WHERE artist_id=? AND status IN ('queued','running') LIMIT 1",(a['id'],)).fetchone():continue
                        if conn.execute("SELECT 1 FROM jobs WHERE artist_id=? AND finished_at>? LIMIT 1",(a['id'],stamp-6*3600)).fetchone():continue
                        store.queue_job(conn,a['id'],source_key,job_type='information' if have_images else 'full')
                        added+=1
                conn.execute("INSERT INTO settings(key,value) VALUES('last_priority_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(stamp),))
                conn.execute("INSERT INTO settings(key,value) VALUES('last_priority_error',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",('; '.join(errors)[:350],))
        elif errors:store.set_setting('last_priority_error','; '.join(errors)[:350])
        return {'ok':bool(succeeded),'updated':list(succeeded),'errors':errors,
                'count':sum(len(x) for x in succeeded.values())}
    except (ValueError,httpx.HTTPError) as e:
        store.set_setting('last_priority_error',str(e)[:350])
        return {'ok':False,'error':str(e)[:350],'updated':[]}
    finally:
        if own:client.close()


def summary(limit=12):
    with store.db() as conn:
        counts={r['source']:r['total'] for r in conn.execute('SELECT source,COUNT(*) AS total FROM wasp_priority_signals GROUP BY source')}
        top=conn.execute("""SELECT a.name,a.id,j.trend_reason,j.trend_priority,j.status,j.job_type
             FROM jobs j JOIN artists a ON a.id=j.artist_id WHERE j.status='queued' AND j.trend_priority>0
             GROUP BY j.artist_id ORDER BY """+store.QUEUE_ORDER+' LIMIT ?', (max(1,min(30,limit)),)).fetchall()
    return {'sources':counts,'queued':[dict(x) for x in top]}
