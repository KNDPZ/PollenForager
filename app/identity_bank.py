"""Persistent identity-aware artist catalogue and conservative track resolution.

A shared display name is NOT an identity. Names/tags/similarity are never proof.
External adapters use fixed HTTPS hosts; no arbitrary user-supplied URL fetching.
Metadata collection is explicit or queued, and only complete successful records
replace older snapshots. Existing BioScrapper images/metadata remain untouched.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
import uuid
from difflib import SequenceMatcher
from urllib.parse import quote

import httpx
from . import config, db as store

LOG=logging.getLogger('bioscrapper.identity')
MBID_RE=re.compile(r'^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$',re.I)
ISRC_RE=re.compile(r'^[A-Z]{2}[A-Z0-9]{3}\d{7}$',re.I)
MAX_RECORDINGS=min(2000,max(100,int(os.getenv('MAX_CATALOGUE_RECORDINGS','1000'))))


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC',str(value or '')).casefold().split())


def same_title(a,b):
    x=normalize(a);y=normalize(b)
    if not x or not y:return False
    if x==y:return True
    # Remixes and alternate recordings are not equivalent to their originals.
    return SequenceMatcher(None,x,y).ratio()>=0.94


def create_identity(artist_id, *, label, disambiguation='', musicbrainz_id='', deezer_artist_id='', lastfm_name=''):
    label=' '.join(str(label).split())[:200]
    disambiguation=' '.join(str(disambiguation).split())[:250]
    musicbrainz_id=str(musicbrainz_id or '').strip().lower()
    deezer_artist_id=str(deezer_artist_id or '').strip()
    lastfm_name=' '.join(str(lastfm_name or '').split())[:200]
    if not label:raise ValueError('Artist display name required')
    if musicbrainz_id and not MBID_RE.fullmatch(musicbrainz_id):raise ValueError('Invalid MusicBrainz artist ID')
    if deezer_artist_id and (not deezer_artist_id.isdecimal() or len(deezer_artist_id)>18 or int(deezer_artist_id)<1):
        raise ValueError('Invalid Deezer artist ID')
    if not musicbrainz_id and not deezer_artist_id:
        raise ValueError('Supply a verified MusicBrainz or Deezer artist ID to avoid name-only merges')
    with store.db() as conn:
        parent=store.get_artist(conn,artist_id)
        if not parent:raise ValueError('WASP artist not found')
        # Cross-parent aliases are not silently merged. Provider IDs must be globally unique.
        existing=None
        for provider,identifier in [('musicbrainz',musicbrainz_id),('deezer',deezer_artist_id)]:
            if not identifier:continue
            other=conn.execute(f'SELECT * FROM artist_identities WHERE {provider+"_id" if provider=="musicbrainz" else "deezer_artist_id"}=?',(identifier,)).fetchone()
            if other:
                if other['artist_id']!=artist_id:raise ValueError('Provider ID is assigned to a different WASP artist')
                if existing and other['id']!=existing['id']:raise ValueError('Provider identifiers belong to different identities')
                existing=other
        if existing:
            # An existing identity may acquire an extra provider ID; never clear an earlier ID.
            if (musicbrainz_id and existing['musicbrainz_id'] and existing['musicbrainz_id']!=musicbrainz_id) or (deezer_artist_id and existing['deezer_artist_id'] and existing['deezer_artist_id']!=deezer_artist_id):
                raise ValueError('Conflicting provider ID; create a distinct artist identity')
            conn.execute('''UPDATE artist_identities SET label=?,disambiguation=?,musicbrainz_id=?,deezer_artist_id=?,lastfm_name=?,updated_at=? WHERE id=?''',(
                label,disambiguation,musicbrainz_id or existing['musicbrainz_id'],deezer_artist_id or existing['deezer_artist_id'],
                lastfm_name or existing['lastfm_name'],store.now(),existing['id']))
            ident=existing['id']
        else:
            ident=str(uuid.uuid4())
            conn.execute('''INSERT INTO artist_identities(id,artist_id,label,disambiguation,musicbrainz_id,deezer_artist_id,lastfm_name,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?)''',(ident,artist_id,label,disambiguation,musicbrainz_id,deezer_artist_id,lastfm_name,store.now(),store.now()))
        return dict(conn.execute('SELECT * FROM artist_identities WHERE id=?',(ident,)).fetchone())


def list_identities(artist_id):
    with store.db() as conn:
        rows=conn.execute('''SELECT ai.*,(SELECT COUNT(*) FROM identity_recordings r WHERE r.identity_id=ai.id) AS recording_count,
          (SELECT COUNT(*) FROM identity_information i WHERE i.identity_id=ai.id) AS information_count
          FROM artist_identities ai WHERE ai.artist_id=? ORDER BY ai.created_at,ai.id''',(artist_id,)).fetchall()
    return [dict(x) for x in rows]


def get_identity(identity_id):
    with store.db() as conn:
        row=conn.execute('SELECT * FROM artist_identities WHERE id=?',(identity_id,)).fetchone()
    return dict(row) if row else None


class ProviderUnavailable(Exception):pass


class CatalogueClient:
    """Rate limited provider HTTP client, independent of Last.fm's API key."""
    def __init__(self,transport=None):
        agent='PollenForager/0.1.9b ('+os.getenv('METADATA_CONTACT','https://github.com/KNDPZ/PollenForager')+')'
        self.client=httpx.Client(timeout=12.0,follow_redirects=False,transport=transport,headers={'User-Agent':agent})
        self._lock=threading.Lock();self._last=0.0

    def close(self):self.client.close()

    def get_json(self,kind,path,params=None):
        if kind not in ('musicbrainz','deezer','wikipedia','wikidata'):raise ValueError('Unknown metadata provider')
        if path.startswith('/') or '..' in path or '//' in path:raise ValueError('Invalid provider path')
        # Keep paths constructed only from validated IDs and fixed literal strings.
        hosts={'musicbrainz':'https://musicbrainz.org/ws/2/',
               'deezer':'https://api.deezer.com/',
               'wikipedia':'https://en.wikipedia.org/w/api.php',
               'wikidata':'https://www.wikidata.org/w/api.php'}
        if kind=='musicbrainz' and not (re.fullmatch(r'(?:artist|recording)/[0-9a-f-]{36}',path) or re.fullmatch(r'isrc/[A-Z]{2}[A-Z0-9]{3}[0-9]{7}',path) or path in ('recording','artist')):
            raise ValueError('Invalid MusicBrainz path')
        if kind=='deezer' and not (re.fullmatch(r'(?:artist|track)/\d+(?:/(?:top|related))?',path) or path=='search/artist'):
            raise ValueError('Invalid Deezer path')
        if kind in ('wikipedia','wikidata') and path:raise ValueError('Invalid Wikipedia/Wikidata path')
        if kind=='musicbrainz':
            with self._lock:
                delay=1.15-(time.monotonic()-self._last)
                if delay>0:time.sleep(delay)
                self._last=time.monotonic()
        url=hosts[kind]+path
        try:
            r=self.client.get(url,params=params or {})
            if r.status_code==429 or r.status_code>=500:raise ProviderUnavailable(f'{kind} temporarily unavailable: HTTP {r.status_code}')
            if r.status_code>=300:raise ProviderUnavailable(f'{kind} returned HTTP {r.status_code}')
            if len(r.content)>3_000_000:raise ProviderUnavailable(f'{kind} response too large')
            data=r.json()
            if not isinstance(data,dict):raise ProviderUnavailable(f'{kind} invalid JSON')
            if kind=='deezer' and data.get('error'):raise ProviderUnavailable(f'{kind} error: {str(data["error"])[:120]}')
            return data
        except (httpx.RequestError,ValueError) as exc:
            raise ProviderUnavailable(f'{kind} request failed: {str(exc)[:160]}') from exc

    def musicbrainz_artist(self,mbid):
        if not MBID_RE.fullmatch(mbid):raise ValueError('Invalid MBID')
        return self.get_json('musicbrainz','artist/'+mbid,{'fmt':'json','inc':'tags+genres+url-rels'})

    def recordings(self,mbid,limit=MAX_RECORDINGS):
        if not MBID_RE.fullmatch(mbid):raise ValueError('Invalid MBID')
        all_rows=[]
        for offset in range(0,min(MAX_RECORDINGS,max(1,limit)),100):
            count=min(100,limit-offset)
            data=self.get_json('musicbrainz','recording',{'artist':mbid,'fmt':'json','limit':count,'offset':offset,'inc':'artist-credits+isrcs'})
            rows=data.get('recordings') or []
            if not isinstance(rows,list):raise ProviderUnavailable('MusicBrainz recordings were malformed')
            all_rows.extend(rows)
            if len(rows)<count:break
        return all_rows[:limit]

    def deezer_top(self,artist_id,limit=100):
        if not str(artist_id).isdecimal():raise ValueError('Invalid Deezer artist ID')
        return self.get_json('deezer',f'artist/{artist_id}/top',{'limit':min(limit,100)})

    def deezer_related(self,artist_id):
        if not str(artist_id).isdecimal():raise ValueError('Invalid Deezer artist ID')
        return self.get_json('deezer',f'artist/{artist_id}/related',{'limit':40})

    def deezer_track(self,track_id):
        if not str(track_id).isdecimal():raise ValueError('Invalid Deezer track ID')
        return self.get_json('deezer',f'track/{track_id}')

    def by_isrc(self,isrc):
        isrc=str(isrc or '').upper()
        if not ISRC_RE.fullmatch(isrc):raise ValueError('Invalid ISRC')
        return self.get_json('musicbrainz','isrc/'+isrc,{'fmt':'json','inc':'artist-credits'})

    def search_artist(self,name):
        name=' '.join(str(name or '').split())[:120]
        if len(name)<2:raise ValueError('Artist search requires at least 2 characters')
        # Returned names are only candidates, never automatically accepted identities.
        return self.get_json('musicbrainz','artist',{'fmt':'json','query':'artist:"'+name.replace('"',' ')+'"','limit':10})

    def deezer_search_artist(self,name):
        name=' '.join(str(name or '').split())[:120]
        if len(name)<2:raise ValueError('Artist search requires at least 2 characters')
        return self.get_json('deezer','search/artist',{'q':name,'limit':10})

    def wikidata_entity(self,qid):
        if not re.fullmatch(r'Q[1-9][0-9]{0,15}',str(qid)):raise ValueError('Invalid Wikidata QID')
        return self.get_json('wikidata','',{'action':'wbgetentities','format':'json','ids':qid,
              'props':'labels|descriptions|claims','languages':'en'})

    def wikipedia_extract(self,title):
        if not title or len(title)>200:raise ValueError('Invalid Wikipedia title')
        return self.get_json('wikipedia','',{'action':'query','format':'json','prop':'extracts',
            'explaintext':'1','exintro':'1','redirects':'1','titles':title})


def mb_metadata(identity,client):
    """Use *verified MBID*, not an ambiguous name search."""
    result={};meta={}
    mbid=identity['musicbrainz_id']
    if not mbid:return result,meta
    data=client.musicbrainz_artist(mbid)
    if data.get('id','').lower()!=mbid:raise ProviderUnavailable('MusicBrainz artist ID mismatch')
    disambig=str(data.get('disambiguation') or '')[:400]
    meta={'name':str(data.get('name') or '')[:200],'disambiguation':disambig,
          'type':data.get('type',''),'country':data.get('country',''),'life_span':data.get('life-span') or {},
          'musicbrainz_id':mbid}
    url=f'https://musicbrainz.org/artist/{mbid}'
    tags=[]
    for row in (data.get('tags') or data.get('genres') or []):
        if not isinstance(row,dict) or not row.get('name'):continue
        tags.append({'name':str(row['name'])[:120],'count':int(row.get('count') or 0), 'url':url})
    if tags:result['tags']=(tags[:75],url)
    wiki_title=''
    for rel in data.get('relations',[]):
        target=rel.get('url',{}).get('resource','') if isinstance(rel,dict) else ''
        if re.fullmatch(r'https?://en\.wikipedia\.org/wiki/[^?#]+',target):
            wiki_title=target.split('/wiki/',1)[-1].replace('_',' ')
            from urllib.parse import unquote
            wiki_title=unquote(wiki_title)
            break
    wikidata_id=''
    for rel in data.get('relations',[]):
        target=rel.get('url',{}).get('resource','') if isinstance(rel,dict) else ''
        m=re.fullmatch(r'https?://www\.wikidata\.org/wiki/(Q[1-9][0-9]{0,15})',target)
        if m:wikidata_id=m.group(1);break
    if wikidata_id:
        try:
            response=client.wikidata_entity(wikidata_id)
            record=(response.get('entities') or {}).get(wikidata_id) or {}
            if record and not record.get('missing'):
                details={'wikidata_id':wikidata_id,'description':(record.get('descriptions',{}).get('en') or {}).get('value','')[:400]}
                meta['wikidata']=details
        except (ProviderUnavailable,ValueError,AttributeError) as exc:
            LOG.info('Wikidata fallback not available for %s: %s',identity['label'],exc)
    factual={k:v for k,v in meta.items() if v not in ('',None,{})}
    if factual:result['facts']=(factual,url)
    if wiki_title:
        try:
            wiki=client.wikipedia_extract(wiki_title)
            pages=list((wiki.get('query') or {}).get('pages',{}).values())
            desc=str(pages[0].get('extract','')).strip() if pages else ''
            if desc:
                result['biography']=({'name':identity['label'],'summary':desc[:1200], 'content':desc[:16000],
                                      'mbid':mbid,'listeners':0,'playcount':0,'url':f'https://en.wikipedia.org/wiki/{quote(wiki_title.replace(" ","_"))}'},
                                      f'https://en.wikipedia.org/wiki/{quote(wiki_title.replace(" ","_"))}')
        except (ProviderUnavailable,ValueError) as exc:
            LOG.info('Wikipedia fallback not available for %s: %s',identity['label'],exc)
    return result,meta


def _from_deezer_top(data,identity):
    rows=data.get('data') or []
    if not isinstance(rows,list):raise ProviderUnavailable('Invalid Deezer tracks')
    tracks=[]
    for row in rows:
        if not isinstance(row,dict) or not row.get('title'):continue
        own_id=str((row.get('artist') or {}).get('id') or '')
        contributors=row.get('contributors') or []
        credited={own_id}|{str(a.get('id')) for a in contributors if isinstance(a,dict)}
        if identity['deezer_artist_id'] not in credited:continue
        tracks.append({'rank':len(tracks)+1,'name':str(row['title'])[:300],
            'playcount':0,'listeners':0,'provider_rank':row.get('rank',0),
            'url':f'https://www.deezer.com/track/{row["id"]}' if str(row.get('id','')).isdecimal() else ''})
    return tracks


def lastfm_verified_sections(identity,html_client=None):
    """Use Last.fm HTML only after identity validation; never name-merge variants.

    Admin-pinned lastfm_name represents an explicit human verification.
    Otherwise the page must expose an artist MBID matching this identity.
    """
    from . import information as lf
    own=html_client is None
    html_client=html_client or lf.LastfmHtmlClient()
    sections={};errors={}
    try:
        name=identity.get('lastfm_name') or identity['label']
        try:
            page=html_client.fetch('biography',name)
            biography=lf.PARSERS['biography'](page,name)
            found_mbid=str(biography.get('mbid') or '').lower()
            confirmed=bool(identity.get('lastfm_name')) or (
                bool(identity.get('musicbrainz_id')) and found_mbid==identity['musicbrainz_id'])
            if found_mbid and identity.get('musicbrainz_id') and found_mbid!=identity['musicbrainz_id']:
                raise ValueError('Last.fm page links a DIFFERENT MusicBrainz artist ID')
            if not confirmed:
                return {},{'identity':'Last.fm page lacks a matching MusicBrainz ID; pin the correct artist page manually'}
            sections['biography']=(biography,lf.section_url('biography',name))
        except (lf.LastfmError, ValueError, AttributeError) as exc:
            if not identity.get('lastfm_name'):
                return {},{'identity':str(exc)}
            errors['biography']=str(exc)
        # Admin explicitly verified a Last.fm name; the biography may not be present.
        for section in ('popular_tracks','tags','similar_artists'):
            try:
                pages=html_client.fetch(section,name)
                parsed=lf.PARSERS[section](pages,name)
                if parsed:sections[section]=(parsed,lf.section_url(section,name))
            except (lf.LastfmError,ValueError,AttributeError) as exc:errors[section]=str(exc)
        return sections,errors
    except (Exception,) as exc:
        # Restricted HTML collector may refuse/timeout; fallback sources still run.
        LOG.info('Last.fm unavailable for verified %s: %s',identity['label'],exc)
        return sections,{'lastfm':str(exc)[:160]}
    finally:
        if own:html_client.close()


def identity_metadata(identity,client=None,lastfm_client=None):
    """Identity-safe fallback. Last.fm name-only pages intentionally not trusted for duplicate names."""
    own=client is None;client=client or CatalogueClient()
    sections={};details={};errors={}
    try:
        # Prefer Last.fm when the page is confirmed against this exact identity.
        # Explicit injection allows offline tests without making network calls.
        if identity.get('lastfm_name') or lastfm_client is not None or (own and identity.get('musicbrainz_id')):
            lastfm,lf_errors=lastfm_verified_sections(identity,html_client=lastfm_client)
            sections.update(lastfm);errors.update({'lastfm_'+k:v for k,v in lf_errors.items()})
        if identity.get('musicbrainz_id'):
            try:
                supplemental,details=mb_metadata(identity,client)
                for key,value in supplemental.items():sections.setdefault(key,value)
            except (ProviderUnavailable,ValueError) as exc:errors['musicbrainz']=str(exc)
        if identity.get('deezer_artist_id'):
            try:
                top=client.deezer_top(identity['deezer_artist_id'])
                ranked=_from_deezer_top(top,identity)
                if ranked:sections.setdefault('popular_tracks',(ranked,f'https://www.deezer.com/artist/{identity["deezer_artist_id"]}'))
            except (ProviderUnavailable,ValueError) as exc:errors['deezer_top']=str(exc)
            try:
                related=client.deezer_related(identity['deezer_artist_id']).get('data') or []
                if isinstance(related,list):
                    similar=[{'name':str(x.get('name'))[:200],'url':f'https://www.deezer.com/artist/{x["id"]}',
                        'deezer_artist_id':str(x['id']),'match':0.0} for x in related if isinstance(x,dict) and x.get('name') and str(x.get('id','')).isdecimal()]
                    if similar:sections.setdefault('similar_artists',(similar[:40],f'https://www.deezer.com/artist/{identity["deezer_artist_id"]}/related'))
            except (ProviderUnavailable,ValueError) as exc:errors['deezer_related']=str(exc)
        with store.db() as conn:
            current=conn.execute('SELECT * FROM artist_identities WHERE id=?',(identity['id'],)).fetchone()
            if not current or current['musicbrainz_id']!=identity['musicbrainz_id'] or current['deezer_artist_id']!=identity['deezer_artist_id']:
                raise ValueError('Artist identity changed during collection')
            for name,(data,url) in sections.items():
                if not data:continue
                previous=conn.execute('SELECT source_url FROM identity_information WHERE identity_id=? AND section=?',
                                      (identity['id'],name)).fetchone()
                # A provider outage never downgrades a previously saved, higher-priority result.
                if previous and 'last.fm' not in url and 'last.fm' in previous['source_url']:
                    continue
                conn.execute('''INSERT INTO identity_information(identity_id,section,data,source_url,fetched_at) VALUES(?,?,?,?,?)
                ON CONFLICT(identity_id,section) DO UPDATE SET data=excluded.data,source_url=excluded.source_url,fetched_at=excluded.fetched_at''',
                (identity['id'],name,json.dumps(data,ensure_ascii=False),url,store.now()))
            if details:
                conn.execute('UPDATE artist_identities SET source_details=?,updated_at=? WHERE id=?',
                    (json.dumps(details,ensure_ascii=False),store.now(),identity['id']))
        return {'saved':list(sections),'details':bool(details),'errors':errors}
    finally:
        if own:client.close()


def collect_catalogue(identity,client=None):
    """Fetch verified MB recordings and/or Deezer artist's top tracks, persist per identity."""
    own=client is None;client=client or CatalogueClient()
    collected=[];errors={};sources=[]
    try:
        if identity['musicbrainz_id']:
            try:
                for rec in client.recordings(identity['musicbrainz_id']):
                    if not isinstance(rec,dict) or not rec.get('title'):continue
                    artist_ids=[x.get('artist',{}).get('id','') for x in (rec.get('artist-credit') or []) if isinstance(x,dict)]
                    # Artist browse includes collaborations, but only accept recordings whose credits name this exact ID.
                    if identity['musicbrainz_id'] not in artist_ids:continue
                    rec_id=str(rec.get('id','')).lower()
                    if not MBID_RE.fullmatch(rec_id):continue
                    isrcs=[str(x).upper() for x in rec.get('isrcs',[]) if ISRC_RE.fullmatch(str(x))]
                    collected.append(('musicbrainz',rec_id,str(rec['title'])[:300],isrcs,
                                      '', '', '', [str(x) for x in artist_ids if x]))
                sources.append('musicbrainz')
            except (ProviderUnavailable,ValueError) as exc:errors['musicbrainz']=str(exc)
        if identity['deezer_artist_id']:
            try:
                for rec in (client.deezer_top(identity['deezer_artist_id'],100).get('data') or []):
                    if not isinstance(rec,dict) or not str(rec.get('id','')).isdecimal() or not rec.get('title'):continue
                    credited={str((rec.get('artist') or {}).get('id') or '')}|{str(x.get('id')) for x in rec.get('contributors',[]) if isinstance(x,dict)}
                    if identity['deezer_artist_id'] not in credited:continue
                    isrc=str(rec.get('isrc') or '').upper()
                    collected.append(('deezer',str(rec['id']),str(rec['title'])[:300],
                                      [isrc] if ISRC_RE.fullmatch(isrc) else [],str((rec.get('album') or {}).get('title') or '')[:300],
                                      '',str(rec.get('duration') or ''),list(credited)))
                sources.append('deezer')
            except (ProviderUnavailable,ValueError) as exc:errors['deezer']=str(exc)
        # A provider returning an empty valid catalogue should not erase previous data.
        with store.db() as conn:
            current=conn.execute('SELECT * FROM artist_identities WHERE id=?',(identity['id'],)).fetchone()
            if not current or current['musicbrainz_id']!=identity['musicbrainz_id'] or current['deezer_artist_id']!=identity['deezer_artist_id']:
                raise ValueError('Artist identity changed during catalogue collection')
            for p,provider_id,title,isrcs,album,barcode,duration,credits in collected:
                conn.execute('''INSERT INTO identity_recordings(identity_id,provider,recording_id,title,title_key,isrcs,album,barcode,duration,artist_ids,collected_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(identity_id,provider,recording_id) DO UPDATE SET title=excluded.title,
                    title_key=excluded.title_key,isrcs=excluded.isrcs,album=excluded.album,barcode=excluded.barcode,
                    duration=excluded.duration,artist_ids=excluded.artist_ids,collected_at=excluded.collected_at''',
                    (identity['id'],p,provider_id,title,normalize(title),json.dumps(isrcs),album,barcode,duration,json.dumps(credits),store.now()))
        return {'new_or_updated':len(collected),'providers':sources,'errors':errors}
    finally:
        if own:client.close()


def collect_identity(identity,client=None):
    """Collect catalogue and missing metadata; job may finish partially."""
    cat=collect_catalogue(identity,client=client)
    meta=identity_metadata(identity,client=client)
    return {'catalogue':cat,'information':meta}


def information_for(identity_id):
    with store.db() as conn:
        identity=conn.execute('SELECT * FROM artist_identities WHERE id=?',(identity_id,)).fetchone()
        if not identity:return None
        info=conn.execute('SELECT * FROM identity_information WHERE identity_id=?',(identity_id,)).fetchall()
        count=conn.execute('SELECT COUNT(*) FROM identity_recordings WHERE identity_id=?',(identity_id,)).fetchone()[0]
    return {'identity':dict(identity),'recording_count':count,
            'sections':{r['section']:{'data':json.loads(r['data']),'source_url':r['source_url'],'fetched_at':r['fetched_at']} for r in info},
            'missing':[x for x in ('biography','popular_tracks','tags','similar_artists') if x not in {r['section'] for r in info}]}


def saved_match(artist_id,track_key):
    with store.db() as conn:
        row=conn.execute('SELECT * FROM track_identity_matches WHERE artist_id=? AND track_key=?',(artist_id,str(track_key or ''))).fetchone()
    if not row:return None
    return {**dict(row),'evidence':json.loads(row['evidence']),'track_metadata':json.loads(row['track_metadata'])}


def match_recording(artist_id,track):
    """Local-only conservative resolver, no provider HTTP requests in the WASP path.

    Caller supplies actual embedded IDs or previously verified external credits.
    A single name/title/genre/tag match can never produce verified status.
    """
    if not isinstance(track,dict):raise ValueError('Track object required')
    title=str(track.get('title') or '').strip()[:300]
    isrc=str(track.get('isrc') or '').strip().upper()
    mbids={str(x).lower() for x in (track.get('musicbrainz_artist_ids') or []) if MBID_RE.fullmatch(str(x))}
    deezer_ids={str(x) for x in (track.get('deezer_artist_ids') or []) if str(x).isdecimal()}
    deezer_track=str(track.get('deezer_track_id') or '').strip()
    artist_credit=str(track.get('artist') or '').strip()
    album=str(track.get('album') or '').strip()
    candidates=[]
    with store.db() as conn:
        identities=conn.execute('SELECT * FROM artist_identities WHERE artist_id=?',(artist_id,)).fetchall()
        recordings=conn.execute('''SELECT r.* FROM identity_recordings r JOIN artist_identities i ON i.id=r.identity_id WHERE i.artist_id=?''',(artist_id,)).fetchall()
    by_id={r['id']:[] for r in identities}
    for r in recordings:by_id[r['identity_id']].append(r)
    for i in identities:
        reasons=[];confidence=0;verified=False
        if i['musicbrainz_id'] and i['musicbrainz_id'] in mbids:
            reasons.append('Exact MusicBrainz artist ID in track metadata');confidence=100;verified=True
        if i['deezer_artist_id'] and i['deezer_artist_id'] in deezer_ids:
            reasons.append('Exact Deezer credited artist ID');confidence=100;verified=True
        matching_title=[r for r in by_id[i['id']] if title and same_title(title,r['title'])]
        if deezer_track and any(r['provider']=='deezer' and r['recording_id']==deezer_track for r in matching_title):
            reasons.append('Exact Deezer track ID plus title in verified artist catalogue');confidence=max(confidence,99);verified=True
        if title and isrc and ISRC_RE.fullmatch(isrc) and any(isrc in json.loads(r['isrcs']) for r in matching_title):
            reasons.append('ISRC plus title in verified artist catalogue');confidence=max(confidence,90)
        if matching_title:
            reasons.append('Track title appears in the artist catalogue');confidence=max(confidence,58)
            if album and any(normalize(r['album'])==normalize(album) for r in matching_title if r['album']):
                reasons.append('Album also matches');confidence=max(confidence,72)
        # Name, tags and similar artists deliberately do not contribute evidence.
        if reasons:candidates.append({'identity_id':i['id'],'label':i['label'],
            'disambiguation':i['disambiguation'],'confidence':confidence,
            'verified':verified,'reasons':reasons})
    candidates.sort(key=lambda x:(-x['confidence'],x['label'].casefold()))
    verified=[x for x in candidates if x['verified']]
    if len(verified)==1:
        return {'status':'verified','identity_id':verified[0]['identity_id'], 'confidence':verified[0]['confidence'],
                'candidates':candidates,'requires_review':False}
    if len(verified)>1:
        return {'status':'suggested','identity_id':None,'confidence':0,'candidates':candidates,
                'requires_review':True,'reason':'Multiple credited artist identities; do not silently select one'}
    return {'status':'suggested' if candidates else 'unresolved','identity_id':None,
            'confidence':candidates[0]['confidence'] if candidates else 0,
            'candidates':candidates,'requires_review':bool(candidates),
            'reason':'Catalogue-based suggestions require admin approval' if candidates else 'No verified identifiers or catalogue evidence'}


def save_match(artist_id,track_key,track,result):
    """Retain reviewer-approved decisions across future scans and fresh suggestions."""
    track_key=str(track_key or '').strip()
    if not 1<=len(track_key)<=300:raise ValueError('Stable WASP track ID or hash required')
    with store.db() as conn:
        current=conn.execute('SELECT * FROM track_identity_matches WHERE track_key=?',(track_key,)).fetchone()
        if current and current['artist_id']!=artist_id:raise ValueError('Track key already belongs to a different WASP name group')
        if current and current['status']=='approved':return dict(current)
        state=result['status']
        conn.execute('''INSERT INTO track_identity_matches(track_key,artist_id,identity_id,status,evidence,track_metadata,updated_at)
           VALUES(?,?,?,?,?,?,?) ON CONFLICT(track_key) DO UPDATE SET artist_id=excluded.artist_id,identity_id=excluded.identity_id,
           status=excluded.status,evidence=excluded.evidence,track_metadata=excluded.track_metadata,updated_at=excluded.updated_at''',
           (track_key,artist_id,result.get('identity_id'),state,json.dumps(result,ensure_ascii=False),
            json.dumps(track,ensure_ascii=False),store.now()))
    return result


def approve_match(artist_id,track_key,identity_id):
    with store.db() as conn:
        identity=conn.execute('SELECT id FROM artist_identities WHERE id=? AND artist_id=?',(identity_id,artist_id)).fetchone()
        if not identity:raise ValueError('Identity does not belong to the artist')
        previous=conn.execute('SELECT * FROM track_identity_matches WHERE track_key=? AND artist_id=?',(track_key,artist_id)).fetchone()
        if not previous:raise ValueError('Match must be evaluated before approval')
        conn.execute('UPDATE track_identity_matches SET identity_id=?,status=?,updated_at=? WHERE track_key=?',
            (identity_id,'approved',store.now(),track_key))
    return {'track_key':track_key,'identity_id':identity_id,'status':'approved'}


def fallback_for_artist(artist, sections):
    """Missing-section fallback ONLY for one verified identity.

    If a WASP name maps to multiple people, a fallback by shared name would
    merge them again, so we deliberately return nothing until resolved.
    """
    identities=list_identities(artist['id'])
    if len(identities)!=1:return {}
    ident=identities[0]
    stored=information_for(ident['id'])
    wanted=[s for s in sections if s not in stored['sections']]
    if wanted:
        try:identity_metadata(ident)
        except (ProviderUnavailable,ValueError) as exc:
            LOG.warning('Identity-safe metadata fallback unavailable for %s: %s',artist['name'],exc)
        stored=information_for(ident['id'])
    return {s:stored['sections'][s] for s in sections if s in stored['sections']}
