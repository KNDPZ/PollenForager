"""PollenForager WebUI, protected management endpoints, and future WASP API."""
from __future__ import annotations
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import logging
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI,Request,HTTPException,Depends
from fastapi.responses import JSONResponse,HTMLResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from . import config, db as store, jobs, provider, information, wasp, identity_bank, profiles, priorities

logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(name)s %(message)s')
_sessions:dict[str,float]={}
_login_attempts:dict[str,list[float]]={}

@asynccontextmanager
async def lifespan(app:FastAPI):
    store.init_db()
    with store.db() as conn:
        conn.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES ('auto_collect',?)",('1' if config.AUTO_COLLECT else '0',))
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES ('max_images',?)",(str(config.MAX_IMAGES_PER_ARTIST),))
    jobs.worker.start()
    yield
    jobs.worker.close()

app=FastAPI(title='PollenForager',version='0.1.10',docs_url=None,redoc_url=None,openapi_url='/openapi.json',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=str(Path(__file__).parent/'static')),name='static')

@app.middleware('http')
async def headers(request:Request,call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Cache-Control']=response.headers.get('Cache-Control','no-store')
    return response


def admin(request:Request):
    h=request.headers.get('authorization','')
    token=h[7:] if h.lower().startswith('bearer ') else ''
    expiry=_sessions.get(token,0)
    if not token or expiry<time.time():raise HTTPException(401,'Admin session required')
    return True


def reader(request:Request):
    api_key=request.headers.get('x-api-key','')
    if api_key and store.valid_api_key(api_key):return True
    return admin(request)

class WasPGroup(BaseModel):
    master_artist_id:str=Field(min_length=1,max_length=90,pattern=r'^[A-Za-z0-9_-]+$')
    master_name:str=Field(min_length=1,max_length=200)
    primary_wasp_name:str=Field(min_length=1,max_length=200)
    wasp_aliases:list[str]=Field(max_length=70)
class WASPMasterBatch(BaseModel):
    instance_id:str=Field(min_length=1,max_length=90,pattern=r'^[A-Za-z0-9_-]+$')
    items:list[WasPGroup]=Field(max_length=120)

def wasp_sync_authorized(request:Request):
    supplied=request.headers.get('x-pollen-sync-key','')
    correct=store.credentials().get('sync_key','')
    if not supplied or not correct or not hmac.compare_digest(supplied,correct):
        raise HTTPException(401,'Invalid write synchronization credential')
    return True

class Login(BaseModel):username:str='admin';password:str
class UsernameUpdate(BaseModel):current_password:str;new_username:str
class ConfigUpdate(BaseModel):server_url:str='';auto_collect:bool=True;priority_enabled:bool=True;max_images:int=Field(50,ge=1,le=50)
class IdentityUpdate(BaseModel):source_name:str=Field('',max_length=200);source_url:str=Field('',max_length=800);bio:str=Field('',max_length=10000);bio_source:str=Field('',max_length=800)
class PasswordUpdate(BaseModel):old_password:str;new_password:str
class MasterProfileUpdate(BaseModel):
    display_name:str=Field(min_length=1,max_length=200)
    lastfm_profiles:list[str]=Field(min_length=1,max_length=profiles.MAX_PROFILES)
    wasp_aliases:list[str]=Field(default_factory=list,max_length=profiles.MAX_ALIASES)


class IdentityVariant(BaseModel):
    label:str=Field(min_length=1,max_length=200)
    disambiguation:str=Field('',max_length=250)
    musicbrainz_id:str=Field('',max_length=36)
    deezer_artist_id:str=Field('',max_length=18)
    lastfm_name:str=Field('',max_length=200)

class TrackMatchRequest(BaseModel):
    track_key:str=Field('',max_length=300)
    artist:str=Field('',max_length=300)
    title:str=Field('',max_length=300)
    album:str=Field('',max_length=300)
    isrc:str=Field('',max_length=32)
    deezer_track_id:str=Field('',max_length=25)
    musicbrainz_artist_ids:list[str]=Field(default_factory=list,max_length=30)
    deezer_artist_ids:list[str]=Field(default_factory=list,max_length=30)

class MatchApproval(BaseModel):
    track_key:str=Field(min_length=1,max_length=300)
    identity_id:str=Field(min_length=1,max_length=80)

class TrackLookupRequest(BaseModel):
    deezer_track_id:str=Field('',max_length=25)
    isrc:str=Field('',max_length=32)


@app.get('/',response_class=HTMLResponse)
def home():
    return FileResponse(Path(__file__).parent/'static'/'index.html',media_type='text/html',headers={
        'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        'Cache-Control':'no-store'})

@app.get('/health')
def health():return {'status':'ok','app':'PollenForager','version':'0.1.10'}

@app.post('/api/login')
def login(payload:Login,request:Request):
    ip=request.client.host if request.client else 'unknown'
    t=time.time()
    attempts=[a for a in _login_attempts.get(ip,[]) if t-a<300]
    if len(attempts)>=8:raise HTTPException(429,'Too many attempts. Try again later.')
    if not store.verify_login(payload.username,payload.password):
        attempts.append(t);_login_attempts[ip]=attempts
        raise HTTPException(401,'Incorrect password')
    _login_attempts.pop(ip,None)
    token=secrets.token_urlsafe(32)
    _sessions[token]=t+12*3600
    return {'token':token,'expires_in':43200}

@app.post('/api/logout')
def logout(request:Request,_=Depends(admin)):
    token=request.headers.get('authorization','')[7:]
    _sessions.pop(token,None)
    return {'ok':True}

@app.get('/api/admin/status')
def status(_=Depends(admin)):
    with store.db() as conn:
        n=conn.execute('SELECT COUNT(*) FROM artists').fetchone()[0]
        stats={r['status']:r['n'] for r in conn.execute('SELECT status,COUNT(*) n FROM jobs GROUP BY status')}
        media=store.image_counts(conn)
    return {'artist_count':n,'images':media,'jobs':stats,
      'source_url':store.setting('server_url'),
      'detected_origin':store.setting('detected_origin'),
      'detected_version':store.setting('detected_version'),
      'catalogue_revision':store.setting('catalogue_revision'),
      'last_wasp_sync':store.setting('last_wasp_sync','0'),
      'last_wasp_error':store.setting('last_wasp_error'),
      'collection_error':store.setting('collection_error'),
      'priority_enabled':store.setting('priority_enabled','1')=='1',
      'last_priority_sync':store.setting('last_priority_sync','0'),
      'last_priority_error':store.setting('last_priority_error'),
      'priority':priorities.summary(),
      'auto_collect':store.setting('auto_collect','1')=='1',
      'max_images':int(store.setting('max_images',str(config.MAX_IMAGES_PER_ARTIST))),
      'limit_bytes':config.MAX_STORAGE_BYTES, 'lastfm_configured':information.configured()}

@app.get('/api/admin/connection')
def connection(_=Depends(admin)):
    return {'api_key':store.credentials()['api_key'],'api_base':'/api/v1','image_route':'/media/{image_id}','sync_key':store.credentials().get('sync_key','')}

@app.put('/api/admin/config')
def set_config(payload:ConfigUpdate,_=Depends(admin)):
    try:u=wasp.normalize_server_url(payload.server_url) if payload.server_url.strip() else ''
    except (wasp.WaspscanError,ValueError) as e:raise HTTPException(422,str(e)) from e
    server_changed=store.setting('server_url')!=u
    store.set_setting('server_url',u)
    if server_changed:store.set_setting('catalogue_revision','')
    store.set_setting('auto_collect','1' if payload.auto_collect else '0')
    store.set_setting('priority_enabled','1' if payload.priority_enabled else '0')
    if not payload.priority_enabled:
        with store.db() as conn:conn.execute("UPDATE jobs SET trend_priority=0,trend_reason='' WHERE status='queued'")
    store.set_setting('max_images',str(payload.max_images))
    # A priority-toggle change must not force a costly /api/tracks rescan.
    if server_changed:jobs.worker.trigger_sync()
    else:
        jobs.worker.next_priority_sync=0
        jobs.worker.wakeup.set()
    return {'ok':True,'server_url':u,'catalogue_rescan_scheduled':server_changed}

@app.post('/api/admin/sync')
def sync(_=Depends(admin)):
    jobs.worker.trigger_sync()
    return {'queued':True,'message':'Read-only WASP discovery requested. Watch Status.'}

@app.post('/api/admin/priority-refresh')
def refresh_priority(_=Depends(admin)):
    if store.setting('priority_enabled','1')=='0':
        raise HTTPException(409,'Enable WASP trend priorities in Connections & Settings first')
    # Trigger the existing worker rather than making the HTTP request block.
    jobs.worker.next_priority_sync=0
    jobs.worker.wakeup.set()
    return {'queued':True,'message':'WASP demand, chart and telemetry refresh scheduled'}


@app.get('/api/admin/account')
def account(_=Depends(admin)):
    return {'username':store.admin_username()}

@app.put('/api/admin/username')
def change_username(payload:UsernameUpdate,_=Depends(admin)):
    if not store.verify_password(payload.current_password):
        raise HTTPException(403,'Current password incorrect')
    try:
        changed=store.set_username(payload.new_username)
    except ValueError as e:
        raise HTTPException(422,str(e)) from e
    if not changed:raise HTTPException(422,'Choose a different username')
    _sessions.clear()
    return {'ok':True,'username':store.admin_username(),'message':'Username changed; sign in again'}

@app.put('/api/admin/password')
def change_password(payload:PasswordUpdate,_=Depends(admin)):
    if not store.verify_password(payload.old_password):raise HTTPException(403,'Current password incorrect')
    if hmac.compare_digest(payload.old_password,payload.new_password):raise HTTPException(422,'Choose a different password')
    try:store.set_password(payload.new_password)
    except ValueError as e:raise HTTPException(422,str(e)) from e
    _sessions.clear()
    return {'ok':True,'message':'Password changed; sign in again'}


def build_artist(artist,conn=None):
    result={'id':artist['id'],'name':profiles.display_name(artist),
      'wasp_name':artist['name'],'wasp_songs':artist['wasp_count'],
      'source_name':artist['source_name'],
      'source_url':artist['source_url'] or provider.gallery_url(artist['source_name']),
      'identity_status':artist['identity_status'],'bio':artist['bio'],
      'bio_source':artist['bio_source'],'updated_at':artist['updated_at']}
    if conn is not None:
        result['lastfm_profiles']=[x['profile_url'] for x in profiles.source_profiles(conn,artist)]
        result['wasp_aliases']=profiles.aliases(conn,artist['id'])
    return result


def _artist_images(conn,artist,limit=400):
    """Return only images from currently approved profiles; never expose stale identities."""
    keys=profiles.active_keys(conn,artist)
    if not keys:return []
    placeholders=','.join('?'*len(keys))
    rows=conn.execute('SELECT * FROM images WHERE artist_id=? AND identity_source IN ('+placeholders+') '
                      'ORDER BY created_at,id LIMIT ?',(artist['id'],*keys,limit)).fetchall()
    # One stored photo may be independently discovered on more than one page.
    seen=set();out=[]
    for row in rows:
        key=row['sha256'] or row['id']
        if key in seen:continue
        seen.add(key);out.append(row)
    return out

@app.put('/api/admin/artists/{artist_id}/master-profile')
def save_master_profile(artist_id:str,payload:MasterProfileUpdate,_=Depends(admin)):
    """Administrator's explicit display-name, source and alias grouping decision."""
    with store.db() as conn:
        artist=store.get_artist(conn,artist_id)
        if not artist:raise HTTPException(404,'Artist not found')
        running=conn.execute("SELECT 1 FROM jobs WHERE artist_id=? AND status='running' LIMIT 1",(artist_id,)).fetchone()
        if running:raise HTTPException(409,'Wait for the active artist collection to finish before changing source profiles')
        try:
            linked=profiles.save_profile(conn,artist,name=payload.display_name,
                profile_urls=payload.lastfm_profiles,wasp_aliases=payload.wasp_aliases)
        except profiles.ProfileError as exc:raise HTTPException(422,str(exc)) from exc
        current=store.get_artist(conn,artist_id)
        conn.execute("UPDATE jobs SET status='cancelled',finished_at=?,error='Artist sources changed' WHERE artist_id=? AND status='queued' AND identity_source<>?",
                     (store.now(),artist_id,store.source_key(current)))
        jid=store.queue_job(conn,artist_id,store.source_key(current),manual=True)
        result=build_artist(current,conn)
    jobs.worker.wakeup.set()
    return {'ok':True,'artist':result,'profile_count':len(linked),'job_id':jid,
            'wasp_updated':False,'message':'Profile saved. Images and missing metadata queued.'}

@app.put('/api/v1/wasp-master-sync')
def synchronize_wasp_masters(payload:WASPMasterBatch,_=Depends(wasp_sync_authorized)):
    """Store verified administrator-approved WASP master definitions.

    This is a separate sync projection: never rewrites existing PollenForager
    source galleries, artist aliases, images, or Last.fm identity assignments.
    Collaboration credits may occur in multiple master rows.
    """
    import re
    ids=set()
    for item in payload.items:
        if item.master_artist_id in ids:raise HTTPException(422,'Duplicate master ID')
        ids.add(item.master_artist_id)
        for label in [item.master_name,item.primary_wasp_name,*item.wasp_aliases]:
            if not label.strip() or len(label)>200 or any(ord(ch)<32 for ch in label):
                raise HTTPException(422,'Invalid artist credit')
    with store.db() as conn:
        # Upsert only; never destructively delete older approved source mappings.
        for item in payload.items:
            conn.execute('''INSERT INTO wasp_master_sync
                 (instance_id,master_artist_id,master_name,primary_wasp_name,aliases_json,updated_at)
                 VALUES (?,?,?,?,?,?) ON CONFLICT(instance_id,master_artist_id) DO UPDATE SET
                 master_name=excluded.master_name,primary_wasp_name=excluded.primary_wasp_name,
                 aliases_json=excluded.aliases_json,updated_at=excluded.updated_at''',
                 (payload.instance_id,item.master_artist_id,item.master_name,
                  item.primary_wasp_name,json.dumps(item.wasp_aliases,ensure_ascii=False),store.now()))
    return {'ok':True,'received':len(payload.items),'instance_id':payload.instance_id,
            'scope':'WASP artist-credit mapping only; no audio or artist-source modification'}

@app.get('/api/v1/wasp-master-sync')
def wasp_master_sync(instance_id:str='',_=Depends(reader)):
    with store.db() as conn:
        if instance_id:
            rows=conn.execute('SELECT * FROM wasp_master_sync WHERE instance_id=? ORDER BY master_name',(instance_id,)).fetchall()
        else:
            rows=conn.execute('SELECT * FROM wasp_master_sync ORDER BY instance_id,master_name LIMIT 300').fetchall()
    return {'items':[{'instance_id':r['instance_id'],'master_artist_id':r['master_artist_id'],
          'master_name':r['master_name'],'primary_wasp_name':r['primary_wasp_name'],
          'wasp_aliases':json.loads(r['aliases_json']),'updated_at':r['updated_at']} for r in rows]}

@app.get('/api/v1/artist-merge-map')
def artist_merge_map(_=Depends(reader)):
    """Read-only contract for a future, separately authorized WASP update.

    These are admin-approved *name aliases*, not external identity verification,
    and do not change existing WASP tracks or artist pages.
    """
    with store.db() as conn:
        rows=conn.execute('SELECT DISTINCT a.* FROM artists a JOIN artist_aliases al ON al.artist_id=a.id ORDER BY a.name COLLATE NOCASE').fetchall()
        items=[{'master_artist_id':r['id'],'master_name':profiles.display_name(r),
                'primary_wasp_name':r['name'],'wasp_aliases':profiles.aliases(conn,r['id']),
                'lastfm_profiles':[{'artist_name':p['artist_name'],'url':p['profile_url']} for p in profiles.source_profiles(conn,r)],
                'mapping_kind':'administrator-approved-name-group','automatic_identity_verification':False}
               for r in rows]
    return {'items':items,'wasp_updated':False,'note':'Apply only after a separate WASP update and administrator review.'}


@app.get('/api/v1/artists')
def artists(query:str='',limit:int=50,offset:int=0,_=Depends(reader)):
    limit=max(1,min(limit,100));offset=max(0,offset)
    needle='%'+query[:150].replace('!','!!').replace('%','!%').replace('_','!_')+'%'
    with store.db() as conn:
        rows=conn.execute("SELECT a.* FROM artists a WHERE a.name LIKE ? ESCAPE '!' COLLATE NOCASE "
            "OR a.display_name LIKE ? ESCAPE '!' COLLATE NOCASE "
            "OR EXISTS(SELECT 1 FROM artist_aliases al WHERE al.artist_id=a.id AND al.alias_name LIKE ? ESCAPE '!' COLLATE NOCASE) "
            "ORDER BY a.name COLLATE NOCASE LIMIT ? OFFSET ?",(needle,needle,needle,limit,offset)).fetchall()
    return {'items':[build_artist(r) for r in rows],'limit':limit,'offset':offset}

@app.get('/api/v1/artists/{artist_id}')
def artist_detail(artist_id:str,_=Depends(reader)):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        count=len(_artist_images(conn,a))
        last=conn.execute('SELECT * FROM jobs WHERE artist_id=? ORDER BY id DESC LIMIT 1',(artist_id,)).fetchone()
    return {**build_artist(a),'gallery_count':count,'last_job':dict(last) if last else None,
            'lastfm_profiles':_artist_profile_urls(artist_id),'wasp_aliases':_artist_aliases(artist_id)}

def _artist_profile_urls(artist_id):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        return [x['profile_url'] for x in profiles.source_profiles(conn,a)] if a else []

def _artist_aliases(artist_id):
    with store.db() as conn:return profiles.aliases(conn,artist_id)

def _media_url(request,image_id):
    expiry=int(time.time())+7*86400
    secret=bytes.fromhex(store.credentials()['signing_secret'])
    msg=f'{image_id}:{expiry}'.encode()
    signature=hmac.new(secret,msg,hashlib.sha256).hexdigest()
    return (config.PUBLIC_BASE_URL or str(request.base_url).rstrip('/'))+f'/media/{image_id}?expires={expiry}&sig={signature}'

@app.get('/api/v1/artists/{artist_id}/information')
def artist_information(artist_id:str,enqueue:bool=True,_=Depends(reader)):
    """Cached info first; a missing section can be queued, never fetched in the request."""
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
    response=information.information_for(a)
    response['queued']=False
    if enqueue and response['missing'] and information.configured():
        with store.db() as conn:
            a=store.get_artist(conn,artist_id)
            if not a:raise HTTPException(404,'Artist not found')
            jid=store.queue_job(conn,artist_id,store.source_key(a),job_type='information',on_demand=True)
            state=conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()
        jobs.worker.wakeup.set()
        response['queued']=state['status']=='queued'
        response['running']=state['status']=='running'
    return response

@app.post('/api/admin/artists/{artist_id}/information/refresh')
def refresh_information(artist_id:str,_=Depends(admin)):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        jid=store.queue_job(conn,artist_id,store.source_key(a),manual=True,
            job_type='information',force_metadata=True)
    jobs.worker.wakeup.set()
    return {'queued':True,'job_id':jid,'message':'Manual priority metadata refresh queued'}

@app.delete('/api/admin/artists/{artist_id}/information')
def delete_information(artist_id:str,_=Depends(admin)):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        identity=store.source_key(a)
        keys=profiles.active_keys(conn,a)
        running=conn.execute("SELECT 1 FROM jobs WHERE artist_id=? AND identity_source=? AND status='running' LIMIT 1",(artist_id,identity)).fetchone()
        if running:raise HTTPException(409,'Wait until the running collection finishes before deleting metadata')
        conn.execute("UPDATE jobs SET status='cancelled',finished_at=?,error='Metadata deleted by administrator' "
            "WHERE artist_id=? AND identity_source=? AND job_type='information' AND status='queued'",
            (store.now(),artist_id,identity))
        if keys:
            result=conn.execute('DELETE FROM artist_information WHERE artist_id=? AND identity_source IN ('+','.join('?'*len(keys))+')',(artist_id,*keys))
        else:result=conn.execute('DELETE FROM artist_information WHERE artist_id=? AND identity_source=?',(artist_id,identity))
    return {'deleted_sections':result.rowcount,'images_untouched':True}

@app.get('/api/v1/artists/{artist_id}/gallery')
def gallery(artist_id:str,request:Request,_=Depends(reader)):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        rows=_artist_images(conn,a)
    return {'artist_id':artist_id,'count':len(rows),'items':[
        {'id':r['id'],'url':_media_url(request,r['id']),'source_url':r['source_page'],
         'mime':r['mime'],'bytes':r['size_bytes']} for r in rows]}

@app.get('/media/{image_id}')
def media(image_id:str,expires:int,sig:str):
    if not 0<expires<int(time.time())+8*86400 or expires<int(time.time()):raise HTTPException(403,'Expired image URL')
    secret=bytes.fromhex(store.credentials()['signing_secret'])
    expected=hmac.new(secret,f'{image_id}:{expires}'.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,sig):raise HTTPException(403,'Invalid image URL')
    with store.db() as conn:
        img=conn.execute('SELECT relative_path,mime FROM images WHERE id=?',(image_id,)).fetchone()
    if not img:raise HTTPException(404,'Image not found')
    resolved=(config.DATA_DIR/img['relative_path']).resolve()
    if not resolved.is_relative_to(config.DATA_DIR) or not resolved.is_file():raise HTTPException(404,'Image file unavailable')
    return FileResponse(resolved,media_type=img['mime'],headers={'Cache-Control':'private, max-age=86400'})

@app.post('/api/admin/artists/{artist_id}/collect')
def collect(artist_id:str,_=Depends(admin)):
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        jid=store.queue_job(conn,artist_id,store.source_key(a),manual=True)
        queued=conn.execute('SELECT status,queue_kind FROM jobs WHERE id=?',(jid,)).fetchone()
    jobs.worker.wakeup.set()
    return {'queued':queued['status']=='queued','running':queued['status']=='running',
            'manual_priority':queued['queue_kind']=='manual','job_id':jid}

@app.put('/api/admin/artists/{artist_id}/identity')
def identity(artist_id:str,payload:IdentityUpdate,_=Depends(admin)):
    name=payload.source_name.strip()
    source_url=payload.source_url.strip()
    if not name and not source_url:raise HTTPException(422,'Enter a source artist name or gallery URL')
    if source_url:
        try:source_url=profiles.from_lastfm_url(source_url)['gallery_url']
        except profiles.ProfileError as exc:raise HTTPException(422,str(exc)) from exc
    with store.db() as conn:
        a=store.get_artist(conn,artist_id)
        if not a:raise HTTPException(404,'Artist not found')
        name=name or a['source_name']
        linked=conn.execute('SELECT 1 FROM artist_profile_sources WHERE artist_id=? LIMIT 1',(artist_id,)).fetchone()
        if linked:
            # Once a master has approved multiple sources, only the dedicated
            # profile editor may modify their identities. This legacy form
            # still edits the manually curated biography without dropping links.
            conn.execute('UPDATE artists SET bio=?,bio_source=?,updated_at=? WHERE id=?',
                         (payload.bio,payload.bio_source,store.now(),artist_id))
            current=store.get_artist(conn,artist_id)
            jid=store.queue_job(conn,artist_id,store.source_key(current),manual=True)
            jobs.worker.wakeup.set()
            return {'ok':True,'job_id':jid,'artist':build_artist(current,conn),
                    'message':'Manual biography saved; curated source links preserved'}
        conn.execute('''UPDATE artists SET source_name=?,source_url=?,bio=?,bio_source=?,identity_status='pinned',updated_at=? WHERE id=?''',
            (name,source_url,payload.bio,payload.bio_source,store.now(),artist_id))
        current=store.get_artist(conn,artist_id)
        conn.execute("UPDATE jobs SET status='cancelled',finished_at=?,error='Identity changed' WHERE artist_id=? AND status='queued' AND identity_source<>?",(store.now(),artist_id,store.source_key(current)))
        jid=store.queue_job(conn,artist_id,store.source_key(current),manual=True)
    jobs.worker.wakeup.set()
    return {'ok':True,'job_id':jid,'artist':build_artist(current)}

# Artist identities are independent of the single legacy WASP name grouping.
# None of these endpoints changes WASP files or its playback catalogue.
@app.get('/api/admin/identity/search')
def search_identity_candidates(name:str,_=Depends(admin)):
    if not 2<=len(name.strip())<=120:raise HTTPException(422,'Enter a name between 2 and 120 characters')
    client=identity_bank.CatalogueClient()
    found=[];errors={}
    try:
        try:
            result=client.search_artist(name)
            found.extend([{'provider':'musicbrainz','id':x['id'],'name':x.get('name',''),
                'disambiguation':x.get('disambiguation',''), 'country':x.get('country',''),
                'score':x.get('score',0)} for x in result.get('artists',[]) if x.get('id') and identity_bank.MBID_RE.fullmatch(x['id'])][:10])
        except (identity_bank.ProviderUnavailable,ValueError) as exc:errors['musicbrainz']=str(exc)
        try:
            result=client.deezer_search_artist(name)
            found.extend([{'provider':'deezer','id':str(x['id']),'name':x.get('name',''),
                'disambiguation':'', 'score':0} for x in result.get('data',[]) if str(x.get('id','')).isdecimal()][:10])
        except (identity_bank.ProviderUnavailable,ValueError) as exc:errors['deezer']=str(exc)
    finally:client.close()
    return {'items':found,'errors':errors,'automatic_assignment':False}

@app.post('/api/admin/identity/lookup-track')
def lookup_identity_from_track(payload:TrackLookupRequest,_=Depends(admin)):
    if not payload.deezer_track_id and not payload.isrc:raise HTTPException(422,'Provide a Deezer track ID or ISRC')
    client=identity_bank.CatalogueClient()
    matches=[];errors={}
    try:
        if payload.deezer_track_id:
            if not payload.deezer_track_id.isdecimal():raise HTTPException(422,'Invalid Deezer track ID')
            try:
                hit=client.deezer_track(payload.deezer_track_id)
                artists={}
                for a in [hit.get('artist') or {},*(hit.get('contributors') or [])]:
                    if isinstance(a,dict) and str(a.get('id','')).isdecimal():
                        artists[str(a['id'])]=a.get('name','')
                matches.append({'provider':'deezer','track_id':str(hit.get('id','')),
                    'title':hit.get('title',''),'isrc':hit.get('isrc',''),
                    'artists':[{'provider_artist_id':k,'name':v} for k,v in artists.items()]})
            except (identity_bank.ProviderUnavailable,ValueError) as exc:errors['deezer']=str(exc)
        if payload.isrc:
            if not identity_bank.ISRC_RE.fullmatch(payload.isrc.upper()):raise HTTPException(422,'Invalid ISRC')
            try:
                hits=client.by_isrc(payload.isrc.upper())
                for recording in (hits.get('recordings') or [])[:20]:
                    artists=[{'provider_artist_id':r.get('artist',{}).get('id',''),
                        'name':r.get('artist',{}).get('name','')}
                        for r in recording.get('artist-credit',[]) if isinstance(r,dict) and isinstance(r.get('artist'),dict)]
                    matches.append({'provider':'musicbrainz','recording_id':recording.get('id',''),
                        'title':recording.get('title',''),'isrc':payload.isrc.upper(),'artists':artists})
            except (identity_bank.ProviderUnavailable,ValueError) as exc:errors['musicbrainz']=str(exc)
    finally:client.close()
    return {'recordings':matches,'errors':errors,'automatic_assignment':False}

@app.get('/api/v1/artists/{artist_id}/identities')
def artist_identities(artist_id:str,_=Depends(reader)):
    with store.db() as conn:
        if not store.get_artist(conn,artist_id):raise HTTPException(404,'Artist not found')
    return {'artist_id':artist_id,'items':identity_bank.list_identities(artist_id)}

@app.post('/api/admin/artists/{artist_id}/identities')
def register_identity(artist_id:str,payload:IdentityVariant,_=Depends(admin)):
    try:
        ident=identity_bank.create_identity(artist_id,**payload.model_dump())
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return {'identity':ident,'existing_catalogue_preserved':True}

@app.get('/api/v1/identities/{identity_id}/information')
def identity_information(identity_id:str,_=Depends(reader)):
    result=identity_bank.information_for(identity_id)
    if not result:raise HTTPException(404,'Artist identity not found')
    return result

@app.get('/api/v1/identities/{identity_id}/catalogue')
def identity_catalogue(identity_id:str,limit:int=100,offset:int=0,_=Depends(reader)):
    identity=identity_bank.get_identity(identity_id)
    if not identity:raise HTTPException(404,'Artist identity not found')
    limit=max(1,min(limit,100));offset=max(0,offset)
    with store.db() as conn:
        total=conn.execute('SELECT COUNT(*) FROM identity_recordings WHERE identity_id=?',(identity_id,)).fetchone()[0]
        rows=conn.execute('SELECT * FROM identity_recordings WHERE identity_id=? ORDER BY provider,title_key LIMIT ? OFFSET ?',(
            identity_id,limit,offset)).fetchall()
    return {'identity_id':identity_id,'total':total,'offset':offset,'limit':limit,
        'items':[{**dict(row),'isrcs':json.loads(row['isrcs']),'artist_ids':json.loads(row['artist_ids'])} for row in rows]}

@app.post('/api/admin/identities/{identity_id}/collect')
def collect_identity(identity_id:str,_=Depends(admin)):
    identity=identity_bank.get_identity(identity_id)
    if not identity:raise HTTPException(404,'Artist identity not found')
    with store.db() as conn:
        artist=store.get_artist(conn,identity['artist_id'])
        if not artist:raise HTTPException(404,'WASP artist not found')
        jid=store.queue_job(conn,artist['id'],store.source_key(artist),manual=True,
                job_type='identity',identity_id=identity_id)
    jobs.worker.wakeup.set()
    return {'job_id':jid,'queued':True,'priority':'manual','identity_id':identity_id}

@app.get('/api/v1/artists/{artist_id}/track-identity')
def stored_track_identity(artist_id:str,track_key:str,_=Depends(reader)):
    if not track_key or len(track_key)>300:raise HTTPException(422,'Valid track key required')
    with store.db() as conn:
        if not store.get_artist(conn,artist_id):raise HTTPException(404,'Artist not found')
    match=identity_bank.saved_match(artist_id,track_key)
    return {'artist_id':artist_id,'track_key':track_key,'match':match,
            'fallback':'Use existing WASP artist rendering when no verified or approved match is present'}

@app.post('/api/v1/artists/{artist_id}/resolve')
def resolve_track(artist_id:str,payload:TrackMatchRequest,_=Depends(reader)):
    with store.db() as conn:
        if not store.get_artist(conn,artist_id):raise HTTPException(404,'Artist not found')
    # No automatic upstream lookup or storage mutation in the WASP-facing route.
    if payload.track_key:
        saved=identity_bank.saved_match(artist_id,payload.track_key)
        if saved and saved['status']=='approved':
            return {'status':'approved','identity_id':saved['identity_id'],
                    'confidence':100,'candidates':[], 'requires_review':False, 'source':'administrator'}
    return identity_bank.match_recording(artist_id,payload.model_dump())

@app.post('/api/admin/artists/{artist_id}/matches')
def evaluate_and_save_track(artist_id:str,payload:TrackMatchRequest,_=Depends(admin)):
    with store.db() as conn:
        if not store.get_artist(conn,artist_id):raise HTTPException(404,'Artist not found')
    track=payload.model_dump()
    result=identity_bank.match_recording(artist_id,track)
    if not track.get('track_key'):
        return {'saved':False,**result,'message':'Provide stable WASP track ID/hash to store this decision'}
    try:identity_bank.save_match(artist_id,track['track_key'],track,result)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return {'saved':True,**result}

@app.post('/api/admin/artists/{artist_id}/matches/approve')
def approve_track_match(artist_id:str,payload:MatchApproval,_=Depends(admin)):
    try:return identity_bank.approve_match(artist_id,payload.track_key,payload.identity_id)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc

@app.get('/api/admin/artists/{artist_id}/wasp-tracks')
def scan_track_matches(artist_id:str,limit:int=20,offset:int=0,_=Depends(admin)):
    limit=max(1,min(limit,50));offset=max(0,offset)
    with store.db() as conn:
        artist=store.get_artist(conn,artist_id)
        if not artist:raise HTTPException(404,'Artist not found')
        key=store.identity_key(artist['name'])
        count=conn.execute('SELECT COUNT(*) FROM wasp_track_evidence WHERE name_key=?',(key,)).fetchone()[0]
        records=conn.execute('SELECT * FROM wasp_track_evidence WHERE name_key=? ORDER BY title,track_key LIMIT ? OFFSET ?',
                             (key,limit,offset)).fetchall()
    items=[]
    for row in records:
        metadata=json.loads(row['metadata'])
        saved=identity_bank.saved_match(artist_id,row['track_key'])
        if saved and saved['status']=='approved':
            match={'status':'approved','identity_id':saved['identity_id'],'confidence':100,'candidates':[]}
        else:match=identity_bank.match_recording(artist_id,metadata)
        items.append({'track_key':row['track_key'],'title':row['title'],'album':row['album'],
                      'metadata':metadata,'match':match})
    return {'artist_id':artist_id,'items':items,'total':count,'limit':limit,'offset':offset,
            'note':'Existing WASP track metadata usually lacks embedded Deezer and ISRC IDs; name/title matches need review.'}

@app.delete('/api/admin/artists/{artist_id}/matches')
def delete_track_match(artist_id:str,track_key:str,_=Depends(admin)):
    if not track_key or len(track_key)>300:raise HTTPException(422,'Valid track key required')
    with store.db() as conn:
        row=conn.execute('SELECT 1 FROM track_identity_matches WHERE artist_id=? AND track_key=?',
            (artist_id,track_key)).fetchone()
        if not row:raise HTTPException(404,'Track mapping not found')
        conn.execute('DELETE FROM track_identity_matches WHERE artist_id=? AND track_key=?',(artist_id,track_key))
    return {'deleted':True,'track_key':track_key}

@app.get('/api/admin/artists/{artist_id}/matches')
def track_matches(artist_id:str,limit:int=50,offset:int=0,_=Depends(admin)):
    limit=max(1,min(limit,100));offset=max(0,offset)
    with store.db() as conn:
        rows=conn.execute('SELECT * FROM track_identity_matches WHERE artist_id=? ORDER BY updated_at DESC,track_key LIMIT ? OFFSET ?',(
            artist_id,limit,offset)).fetchall()
        count=conn.execute('SELECT COUNT(*) FROM track_identity_matches WHERE artist_id=?',(artist_id,)).fetchone()[0]
    return {'items':[{**dict(row),'evidence':json.loads(row['evidence']),'track_metadata':json.loads(row['track_metadata'])} for row in rows],
        'total':count,'limit':limit,'offset':offset}

@app.get('/api/admin/jobs')
def job_list(limit:int=25,_=Depends(admin)):
    with store.db() as conn:
        rows=conn.execute('SELECT j.*,a.name FROM jobs j JOIN artists a ON j.artist_id=a.id ORDER BY j.id DESC LIMIT ?',(max(1,min(limit,100)),)).fetchall()
    return {'items':[dict(r) for r in rows]}


@app.get('/api/admin/queue')
def queue_status(limit:int=40,offset:int=0,_=Depends(admin)):
    limit=max(1,min(limit,100));offset=max(0,offset)
    with store.db() as conn:
        active=conn.execute("""SELECT j.*,a.name FROM jobs j JOIN artists a ON a.id=j.artist_id
            WHERE j.status='running' ORDER BY j.started_at,j.id LIMIT 1""").fetchone()
        total=conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0]
        manual=conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND queue_kind='manual'").fetchone()[0]
        deferred=conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND retry_at>?",(store.now(),)).fetchone()[0]
        queued=conn.execute("SELECT j.*,a.name FROM jobs j JOIN artists a ON a.id=j.artist_id "
            "WHERE j.status='queued' ORDER BY "+store.QUEUE_ORDER+' LIMIT ? OFFSET ?', 
            (limit,offset)).fetchall()
    return {'active':dict(active) if active else None,'discovery':jobs.worker.discovery_status(),
            'queued':[dict(x) for x in queued],'total':total,'manual_count':manual,'deferred_count':deferred,
            'limit':limit,'offset':offset,'cooldown_until':int(jobs.worker.cooldown_until)}

def _public_artist_predicate():
    """Public: scanned profiles with photos only from active approved sources."""
    key="artist_source_key(CASE WHEN TRIM(a.source_url)<>'' THEN a.source_url ELSE a.source_name END)"
    active=("((EXISTS (SELECT 1 FROM artist_profile_sources p WHERE p.artist_id=a.id) "
        "AND i.identity_source IN (SELECT p.source_key FROM artist_profile_sources p WHERE p.artist_id=a.id)) "
        "OR (NOT EXISTS (SELECT 1 FROM artist_profile_sources p WHERE p.artist_id=a.id) "
        f"AND i.identity_source={key}))")
    return (f'EXISTS (SELECT 1 FROM images i WHERE i.artist_id=a.id AND {active})',active)


@app.get('/api/public/artists')
def public_artists(request:Request,query:str='',tag:str='',limit:int=30,offset:int=0):
    """Public collection: saved photos only; no live scraping or private API keys."""
    limit=max(1,min(limit,60));offset=max(0,min(offset,1000000))
    term='%'+query[:120].replace('!','!!').replace('%','!%').replace('_','!_')+'%'
    match,active=_public_artist_predicate()
    predicate=f"(COALESCE(NULLIF(a.display_name,''),a.name) LIKE ? ESCAPE '!' COLLATE NOCASE OR a.name LIKE ? ESCAPE '!' COLLATE NOCASE) AND {match}"
    with store.db() as conn:
        if tag:
            rows=conn.execute('SELECT a.* FROM artists a WHERE '+predicate+' ORDER BY a.name COLLATE NOCASE',(term,term)).fetchall()
            # Public archive is bounded by the already-scraped artist list.
            tag_key=tag.strip()[:120].casefold()
            matches=[]
            for artist in rows:
                info=information.information_for(artist)
                tags=info['sections'].get('tags',{}).get('data',[])
                if any(isinstance(t,dict) and str(t.get('name','')).strip().casefold()==tag_key for t in tags):
                    matches.append(artist)
            total=len(matches);selected=matches[offset:offset+limit]
        else:
            total=conn.execute('SELECT COUNT(*) FROM artists a WHERE '+predicate,(term,term)).fetchone()[0]
            selected=conn.execute('SELECT a.* FROM artists a WHERE '+predicate+
                                  ' ORDER BY a.name COLLATE NOCASE LIMIT ? OFFSET ?',
                                  (term,term,limit,offset)).fetchall()
        items=[]
        for artist in selected:
            rows=_artist_images(conn,artist)
            if not rows:continue
            items.append({'id':artist['id'],'name':profiles.display_name(artist),
                         'image_count':len(rows),'cover_url':_media_url(request,rows[0]['id'])})
    return {'items':items,'total':total,'limit':limit,'offset':offset,'tag':tag[:120] if tag else ''}


@app.get('/api/public/artists/{artist_id}')
def public_artist_gallery(artist_id:str,request:Request):
    """Public scraped-artist profile: stored data only, no credentials or scraping."""
    match,key=_public_artist_predicate()
    with store.db() as conn:
        artist=conn.execute(f'SELECT a.* FROM artists a WHERE a.id=? AND {match}',
                            (artist_id,)).fetchone()
        if not artist:raise HTTPException(404,'Scraped artist not found')
        images=_artist_images(conn,artist)
        # Identify only gallery-eligible artists for similar-artist profile links.
        candidates=conn.execute(f'SELECT a.id,a.name,a.source_name,a.display_name FROM artists a WHERE {match}').fetchall()
    payload=information.information_for(artist)
    similar_section=payload['sections'].get('similar_artists')
    related=[]
    # A name must match exactly and unambiguously. Never guess an artist identity.
    lookup={}
    for candidate in candidates:
        for label in (candidate['name'],candidate['source_name'],candidate['display_name']):
            key_name=str(label or '').strip().casefold()
            if key_name:
                lookup.setdefault(key_name,set()).add(candidate['id'])
    with store.db() as conn:
        for row in conn.execute('SELECT artist_id,alias_key FROM artist_aliases').fetchall():
            if row['artist_id'] in {a['id'] for a in candidates}:
                lookup.setdefault(row['alias_key'],set()).add(row['artist_id'])
    for item in (similar_section['data'] if similar_section and
                 isinstance(similar_section.get('data'),list) else [])[:40]:
        if not isinstance(item,dict) or not item.get('name'):continue
        title=str(item['name'])[:200]
        matches=lookup.get(title.strip().casefold(),set())
        match_id=next(iter(matches)) if len(matches)==1 else None
        if match_id==artist_id:match_id=None
        related.append({'name':title,'artist_id':match_id})
    return {'id':artist_id,'name':profiles.display_name(artist),'count':len(images),
            'items':[{'url':_media_url(request,r['id']),'source_url':r['source_page']} for r in images],
            'information':{'sections':payload['sections'],'missing':payload['missing'],
                'manual_biography':payload['manual_biography'],
                'manual_biography_source':payload['manual_biography_source'],
                'source_profiles':payload['source_profiles'],'section_profiles':payload['section_profiles']},
            'similar_artists':related}

@app.get('/api/admin/completed')
def completed_artists(request:Request,query:str='',limit:int=50,offset:int=0,_=Depends(admin)):
    """Artists with current-identity images OR a successful completed scrape."""
    limit=max(1,min(limit,100));offset=max(0,offset)
    term='%'+query[:150].replace('!','!!').replace('%','!%').replace('_','!_')+'%'
    key="artist_source_key(CASE WHEN TRIM(a.source_url)<>'' THEN a.source_url ELSE a.source_name END)"
    predicate=f"""a.name LIKE ? ESCAPE '!' COLLATE NOCASE AND (
        EXISTS (SELECT 1 FROM images i WHERE i.artist_id=a.id AND i.identity_source={key})
        OR EXISTS (SELECT 1 FROM jobs j WHERE j.artist_id=a.id AND j.identity_source={key} AND j.status='done')
    )"""
    with store.db() as conn:
        count=conn.execute('SELECT COUNT(*) FROM artists a WHERE '+predicate,(term,)).fetchone()[0]
        items=conn.execute(f"""SELECT a.id,a.name,a.source_name,a.wasp_count,
            (SELECT COUNT(*) FROM images i WHERE i.artist_id=a.id AND i.identity_source={key}) AS image_count,
            (SELECT i.id FROM images i WHERE i.artist_id=a.id AND i.identity_source={key} ORDER BY i.created_at,i.id LIMIT 1) AS cover_image_id,
            (SELECT MAX(j.finished_at) FROM jobs j WHERE j.artist_id=a.id AND j.identity_source={key} AND j.status='done') AS last_collected_at
            FROM artists a WHERE {predicate} ORDER BY a.name COLLATE NOCASE LIMIT ? OFFSET ?""",
            (term,limit,offset)).fetchall()
    return {'items':[{**dict(x), 'cover_url':_media_url(request,x['cover_image_id']) if x['cover_image_id'] else None} for x in items],
            'total':count,'limit':limit,'offset':offset}
