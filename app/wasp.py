"""Read-only, revision-aware WASP artist discovery."""
from __future__ import annotations
import ipaddress
import json
import os
import re
import socket
import sqlite3
import tempfile
from pathlib import Path
import time
from collections import Counter
from json import JSONDecodeError
from urllib.parse import urlsplit
import httpx
from . import config, db as store

class WaspscanError(Exception): pass


def normalize_server_url(value):
    value=value.strip().rstrip('/')
    u=urlsplit(value)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.path not in ('','/') or u.query or u.fragment:
        raise WaspscanError('Enter a server origin like http://192.168.1.38:8080 (no path).')
    try:port=u.port
    except ValueError as e:raise WaspscanError('Invalid server port') from e
    if port is not None and not 1<=port<=65535:raise WaspscanError('Invalid port')
    return value


def candidates():
    manual=store.setting('server_url','').strip()
    if manual:return [normalize_server_url(manual)]
    # host-gateway alias is added by docker-compose; inside Docker 127.0.0.1 is the container.
    arr=['http://host.docker.internal:8080']
    try:
        with open('/proc/net/route',encoding='ascii') as f:
            next(f)
            for line in f:
                fields=line.strip().split()
                if len(fields)>3 and fields[1]=='00000000':
                    import struct
                    gateway=socket.inet_ntoa(struct.pack('<L',int(fields[2],16)))
                    arr.append('http://'+gateway+':8080')
    except (OSError,ValueError,StopIteration):pass
    arr.append('http://127.0.0.1:8080') # works in host-network mode
    return list(dict.fromkeys(arr))


def validate_wasp(client,origin):
    try:
        v=client.get(origin+'/api/version',timeout=8,follow_redirects=False)
        c=client.get(origin+'/api/catalog-version',timeout=8,follow_redirects=False)
        if v.status_code!=200 or c.status_code!=200:return None
        ver=v.json();cat=c.json()
        if not isinstance(ver,dict) or not isinstance(ver.get('version'),str) or not re.fullmatch(r'[\w.\-]{1,40}',ver['version']):return None
        if not isinstance(cat,dict) or not isinstance(cat.get('revision'),str) or not cat['revision']:return None
        return {'origin':origin,'version':ver['version'],'revision':cat['revision']}
    except (httpx.HTTPError,ValueError,TypeError):return None


def detect_wasp(client=None):
    own=client is None
    if own:client=httpx.Client(trust_env=False)
    try:
        for origin in candidates():
            found=validate_wasp(client,origin)
            if found:return found
        return None
    finally:
        if own:client.close()


def stream_json_items(text_chunks, *, max_item_chars=2_000_000):
    """Bounded-memory incremental parser for the full public JSON-array catalogue."""
    decoder=json.JSONDecoder()
    buffer='';state='start';finished=False
    for chunk in text_chunks:
        buffer+=chunk
        while True:
            buffer=buffer.lstrip()
            if state=='start':
                if not buffer:break
                if buffer[0]=='\ufeff':buffer=buffer[1:];continue
                if buffer[0]!='[':raise WaspscanError('Catalogue is not a JSON array')
                buffer=buffer[1:];state='item';continue
            if state=='end':
                if buffer.strip():raise WaspscanError('Unexpected trailing catalogue content')
                buffer='';break
            if not buffer:break
            if buffer[0]==']':
                finished=True;state='end';buffer=buffer[1:];continue
            if buffer[0]==',':
                buffer=buffer[1:];continue
            try:item,off=decoder.raw_decode(buffer)
            except JSONDecodeError:
                if len(buffer)>max_item_chars:raise WaspscanError('Oversized or malformed track record')
                break
            if not isinstance(item,dict):raise WaspscanError('Unexpected catalogue record type')
            yield item
            buffer=buffer[off:]
    if not finished or buffer.strip():raise WaspscanError('Incomplete catalogue JSON')


def artist_names(row):
    raw=row.get('artists')
    if not isinstance(raw,list) or not raw:raw=[row.get('artist','')]
    names=[];seen=set()
    for n in raw:
        if not isinstance(n,str):continue
        n=' '.join(n.split())[:200]
        if not n or n.casefold() in seen or n.lower() in ('unknown artist','various artists'):continue
        seen.add(n.casefold());names.append(n)
    return names


def track_evidence(row):
    """Take only playable-track identity facts; never cache stream URLs or files."""
    key=str(row.get('id') or '').strip()[:300]
    title=str(row.get('title') or '').strip()[:300]
    if not key or not title:return []
    item={'track_key':key,'title':title,'album':str(row.get('album') or '')[:300],
          'artist':str(row.get('artist') or '')[:300],'duration':row.get('duration') or 0}
    for field in ('isrc','deezer_track_id','source_id','sourceid','musicbrainz_artist_ids','deezer_artist_ids'):
        if field in row and isinstance(row[field],(str,int,list)):
            dest='deezer_track_id' if field in ('source_id','sourceid') else field
            item[dest]=row[field]
    return [(key,store.identity_key(name),title,item['album'],json.dumps(item,ensure_ascii=False))
            for name in artist_names(row)]


def scan_wasp(force=False,client=None):
    own=client is None
    stage=None
    stage_path=None
    if own:client=httpx.Client(timeout=httpx.Timeout(45,read=280),trust_env=False)
    try:
        info=detect_wasp(client)
        if not info:
            store.set_setting('last_wasp_error','No WASP detected. Set the WASP address in Settings if the Docker host gateway is unavailable.')
            return {'ok':False,'error':store.setting('last_wasp_error')}
        old_origin=store.setting('detected_origin')
        old_revision=store.setting('catalogue_revision')
        if (not force and old_origin==info['origin'] and old_revision==info['revision']
                and store.setting('track_evidence_revision')==info['revision']):
            store.set_setting('last_wasp_sync',store.now())
            return {'ok':True,'skipped':True,'count':0,**info}
        counts=Counter()
        local_chart=Counter()  # Existing catalogue fetch, no extra /api/tracks call.
        state_dir=config.DATA_DIR/'state'
        state_dir.mkdir(parents=True,exist_ok=True)
        # On-disk staging avoids storing tens of thousands of complete rows in RAM.
        temp=tempfile.NamedTemporaryFile(prefix='wasp-evidence-',suffix='.sqlite',dir=state_dir,delete=False)
        stage_path=Path(temp.name)
        temp.close()
        stage=sqlite3.connect(str(stage_path))
        stage.execute('CREATE TABLE evidence(track_key TEXT,name_key TEXT,title TEXT,album TEXT,metadata TEXT,PRIMARY KEY(track_key,name_key))')
        batch=[]
        url=info['origin']+'/api/tracks'
        with client.stream('GET',url,follow_redirects=False,timeout=httpx.Timeout(25,read=280)) as r:
            if r.status_code!=200 or 'json' not in r.headers.get('content-type','').lower():
                raise WaspscanError('WASP catalogue request returned HTTP %s or non-JSON' % r.status_code)
            n=0
            for row in stream_json_items(r.iter_text()):
                n+=1
                if n>config.MAX_TRACKS:raise WaspscanError('Catalogue exceeds safety limit')
                credited=artist_names(row)
                for name in credited:counts[name]+=1
                # Native WASP most-listened figures, independent of federated telemetry.
                if not row.get('delisted'):
                    try:plays=min(100_000,max(0,int(row.get('plays') or 0)))
                    except (TypeError,ValueError,OverflowError):plays=0
                    if plays:
                        for name in credited:local_chart[store.identity_key(name)]+=plays
                batch.extend(track_evidence(row))
                if len(batch)>=500:
                    stage.executemany('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?,?)',batch)
                    stage.commit()
                    batch.clear()
        if batch:stage.executemany('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?,?)',batch)
        stage.commit()
        evidence_count=stage.execute('SELECT COUNT(*) FROM evidence').fetchone()[0]
        with store.db() as conn:
            # Promote the new snapshot transactionally only after the complete read.
            cursor=stage.execute('SELECT track_key,name_key,title,album,metadata FROM evidence')
            while True:
                batch=cursor.fetchmany(500)
                if not batch:break
                conn.executemany('INSERT INTO wasp_track_evidence(track_key,name_key,title,album,metadata,revision,updated_at) '
                    'VALUES(?,?,?,?,?,?,?) ON CONFLICT(track_key,name_key) DO UPDATE SET title=excluded.title, '
                    'album=excluded.album,metadata=excluded.metadata,revision=excluded.revision,updated_at=excluded.updated_at',
                    [(*row,info['revision'],store.now()) for row in batch])
            conn.execute('DELETE FROM wasp_track_evidence WHERE revision<>?',(info['revision'],))
            for name,count in counts.items():
                artist_id=store.upsert_artist(conn,name,count)
                if artist_id and config.AUTO_COLLECT:
                    artist=store.get_artist(conn,artist_id)
                    has_images=conn.execute('SELECT 1 FROM images WHERE artist_id=? AND identity_source=? LIMIT 1',(artist_id,store.source_key(artist))).fetchone()
                    if not has_images:store.queue_job(conn,artist_id,store.source_key(artist))
            # Local WASP top-listened chart votes are folded into this existing
            # catalogue scan. No extra full-catalogue downloads are triggered.
            conn.execute("DELETE FROM wasp_priority_signals WHERE source='catalog_chart'")
            if local_chart:
                conn.executemany('INSERT INTO wasp_priority_signals(name_key,source,priority,note,updated_at) VALUES(?,?,?,?,?)',
                    [(key,'catalog_chart',220_000+min(50_000,plays),'WASP most listened',store.now())
                     for key,plays in local_chart.most_common(150)])
            for key,value in [('detected_origin',info['origin']),('catalogue_revision',info['revision']),
                              ('detected_version',info['version']),('track_evidence_revision',info['revision']),
                              ('last_wasp_sync',str(store.now())),('last_wasp_error','')]:
                conn.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value)))
        return {'ok':True,'count':len(counts),'tracks':n,'saved_track_evidence':evidence_count,**info}
    except (httpx.HTTPError,WaspscanError,ValueError,sqlite3.Error,OSError) as e:
        store.set_setting('last_wasp_error',str(e)[:350])
        return {'ok':False,'error':str(e)[:350]}
    finally:
        if stage is not None:stage.close()
        if stage_path is not None:
            try:stage_path.unlink(missing_ok=True)
            except OSError:pass
        if own:client.close()
