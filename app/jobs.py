"""Single-thread queue for periodic WASP synchronisation and rate-limited gallery collection."""
from __future__ import annotations
import logging
import threading
import time
from . import config, db as store, provider, information, wasp, identity_bank, priorities

log=logging.getLogger('bioscrapper.worker')

class Worker:
    def __init__(self):
        self.stop=threading.Event()
        self.wakeup=threading.Event()
        self.thread=None
        self.next_wasp_sync=0
        self.next_priority_sync=0
        self.force_sync=False
        self.cooldown_until=0
        self._state_lock=threading.Lock()
        self._discovery={'state':'idle','started_at':None,'message':'No WASP scan running'}

    def discovery_status(self):
        with self._state_lock:return dict(self._discovery)

    def _set_discovery(self,state,message,started_at=None):
        with self._state_lock:
            self._discovery={'state':state,'started_at':started_at,'message':message}

    def start(self):
        if self.thread is not None:return
        self.thread=threading.Thread(target=self.loop,name='bioscrapper-collector',daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set();self.wakeup.set()
        if self.thread:self.thread.join(timeout=10)

    def trigger_sync(self):
        self.next_wasp_sync=0
        self.next_priority_sync=0
        self.force_sync=True
        self.wakeup.set()

    def loop(self):
        time.sleep(3)
        try:self.cooldown_until=max(self.cooldown_until,int(store.setting('provider_cooldown_until','0') or 0))
        except ValueError:pass
        while not self.stop.is_set():
            try:
                now=time.time()
                # Manual requests already in the queue take priority over a
                # periodic catalogue scan. A scan in progress cannot be aborted.
                if time.time()>=self.cooldown_until and store.has_priority_jobs():
                    self.process_one()
                if (config.AUTO_DISCOVER or self.force_sync) and now>=self.next_wasp_sync and (not store.has_priority_jobs() or now<self.cooldown_until):
                    self.force_sync=False
                    started=store.now()
                    self._set_discovery('running','Reading WASP artist catalogue',started)
                    try:
                        result=wasp.scan_wasp()
                        if not result.get('ok'):log.warning('WASP discovery: %s',result.get('error'))
                        else:log.info('WASP discovery: %s',result)
                    finally:
                        self._set_discovery('idle','Last WASP catalogue scan finished')
                    self.next_wasp_sync=time.time()+config.WASP_SCAN_HOURS*3600
                    # New WASP artists should be ranked without waiting for another polling cycle.
                    self.next_priority_sync=0
                if store.setting('priority_enabled','1')=='1' and time.time()>=self.next_priority_sync:
                    result=priorities.refresh()
                    if result.get('errors') or result.get('error'):
                        log.warning('WASP trend refresh: %s',result)
                    self.next_priority_sync=time.time()+config.PRIORITY_POLL_SECONDS
                if time.time()>=self.cooldown_until and (
                    store.setting('auto_collect','1')=='1' or store.has_priority_jobs()
                ):
                    self.process_one()
            except Exception:
                log.exception('Uncaught worker error')
            self.wakeup.wait(4)
            self.wakeup.clear()

    def process_one(self):
        with store.db() as conn:
            row=conn.execute("""SELECT j.* FROM jobs j WHERE j.status='queued' AND j.retry_at<=? ORDER BY """+store.QUEUE_ORDER+" LIMIT 1",(store.now(),)).fetchone()
            if not row:return
            job=dict(row)
            artist=store.get_artist(conn,job['artist_id'])
            if not artist or store.source_key(artist)!=job['identity_source']:
                conn.execute("UPDATE jobs SET status='cancelled',finished_at=?,error='Artist identity changed' WHERE id=?",(store.now(),job['id']))
                return
            conn.execute("UPDATE jobs SET status='running',started_at=?,attempts=attempts+1 WHERE id=?",(store.now(),job['id']))
        try:
            if job.get('job_type')=='identity':
                ident=identity_bank.get_identity(job.get('identity_id',''))
                if not ident or ident['artist_id']!=artist['id']:
                    raise ValueError('Artist identity no longer exists')
                result=identity_bank.collect_identity(ident)
                if result['catalogue']['errors'] and not result['catalogue']['new_or_updated'] and not result['information']['saved']:
                    raise identity_bank.ProviderUnavailable('All catalogue/metadata providers failed: '+str(result)[:180])
            elif job.get('job_type','full')=='information':
                result=information.collect_information(artist,force=bool(job.get('force_metadata')))
                if result.get('retry_after') and result['status']=='partial':
                    if any('HTTP 429' in str(err) for err in result.get('errors',{}).values()):
                        raise provider.AccessDenied('Last.fm information HTTP 429',retry_after=result['retry_after'])
                if result['status']=='partial' and not result['saved']:
                    raise information.LastfmError('Information request failed: '+str(result['errors'])[:220])
            else:
                info_result={}
                try:info_result=information.collect_information(artist,force=bool(job.get('force_metadata')))
                except Exception as exc:
                    # Images and metadata are independent; do not discard either on partial failure.
                    log.warning('Artist metadata failed for %s: %s',artist['name'],exc)
                    info_result={'status':'error'}
                if info_result.get('retry_after') and any('HTTP 429' in str(err) for err in info_result.get('errors',{}).values()):
                    # Same upstream hosts: do not immediately hit the gallery
                    # after a Last.fm metadata 429 response.
                    raise provider.AccessDenied('Last.fm information HTTP 429',retry_after=info_result['retry_after'])
                result=provider.collect_artist(artist)
                result['information']=info_result
            with store.db() as conn:
                conn.execute("UPDATE jobs SET status='done',finished_at=?,error=? WHERE id=?",(store.now(),str(result),job['id']))
            log.info('Collected %s: %s',artist['name'],result)
        except provider.AccessDenied as exc:
            # An out-of-policy redirect is specific to that source URL, not
            # evidence that Last.fm rate-limited every other artist.
            is_redirect=('redirected outside' in str(exc).lower() or 'redirected to an unapproved' in str(exc).lower())
            is_rate_limit='HTTP 429' in str(exc)
            delay=max(300,min(21600,int(getattr(exc,'retry_after',None) or 1800))) if is_rate_limit else 0
            if is_rate_limit:self.cooldown_until=max(self.cooldown_until,time.time()+delay)
            elif not is_redirect and any(x in str(exc).lower() for x in ('http 403','robots policy','disallows automated')):
                self.cooldown_until=max(self.cooldown_until,time.time()+3600)
            if self.cooldown_until>time.time():store.set_setting('provider_cooldown_until',int(self.cooldown_until))
            with store.db() as conn:
                if is_rate_limit and job['attempts']+1<5:
                    conn.execute("UPDATE jobs SET status='queued',retry_at=?,finished_at=?,error=? WHERE id=?",
                        (store.now()+delay,store.now(),'Rate limited; scheduled retry: '+str(exc)[:285],job['id']))
                else:
                    conn.execute("UPDATE jobs SET status=?,finished_at=?,error=? WHERE id=?",
                        ('failed' if is_redirect else 'blocked',store.now(),str(exc)[:350],job['id']))
            store.set_setting('collection_error',str(exc))
            log.warning('Provider collection blocked: %s',exc)
        except Exception as exc:
            transient=isinstance(exc,(provider.ProviderError,information.LastfmError,identity_bank.ProviderUnavailable)) and any(
                mark in str(exc).lower() for mark in ('http 502','http 503','http 504','temporarily unavailable',
                'request failed','source page request failed','failed for','provider failed'))
            delay=min(21600,600*(2**max(0,int(job['attempts']))))
            with store.db() as conn:
                if transient and int(job['attempts'])+1<5:
                    conn.execute("UPDATE jobs SET status='queued',retry_at=?,finished_at=?,error=? WHERE id=?",
                        (store.now()+delay,store.now(),'Temporary provider failure; retry scheduled: '+str(exc)[:260],job['id']))
                else:
                    conn.execute("UPDATE jobs SET status='failed',finished_at=?,error=? WHERE id=?",(store.now(),str(exc)[:350],job['id']))
            store.set_setting('collection_error',str(exc))
            log.warning('Collection failed for %s: %s',artist['name'],exc)

worker=Worker()
