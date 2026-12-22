"""HTML-based artist gallery collector derived from the supplied experimental script.

No browser emulation or block circumvention. Respect robots decisions and HTTP 403/429.
Do not assume image rights from the ability to fetch an image.
"""
from __future__ import annotations
import hashlib
import html
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin,urlsplit,unquote,quote_plus,parse_qs
from urllib.robotparser import RobotFileParser
import httpx
from bs4 import BeautifulSoup
from PIL import Image,UnidentifiedImageError
from . import config, db as store

SITE_HOSTS={'www.last.fm','last.fm'}
SOURCE_USER_AGENT='PollenForager/0.1 (administrator-managed artist gallery archive; contact repo owner)'
MAX_HTML_BYTES=3_000_000

class ProviderError(Exception):pass
class AccessDenied(ProviderError):
    def __init__(self,message,retry_after=None):
        super().__init__(message)
        self.retry_after=retry_after


def retry_after_seconds(response):
    """Honor bounded HTTP Retry-After (seconds or date) for upstream HTTP 429."""
    from email.utils import parsedate_to_datetime
    from datetime import datetime,timezone
    raw=response.headers.get('retry-after','').strip()
    if raw.isdecimal():return max(300,min(21600,int(raw)))
    if raw:
        try:return max(300,min(21600,int((parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds())))
        except (ValueError,OverflowError,TypeError):pass
    return 1800


def _clean_gallery_url(url,allow_detail=False):
    """Validate and canonicalize artist gallery and image-detail URLs."""
    from . import profiles
    try:
        u=urlsplit(url)
        if (u.scheme!='https' or u.hostname not in SITE_HOSTS or u.username or u.password
                or u.port not in (None,443) or u.fragment):
            raise ValueError('Unsupported gallery host')
        m=re.fullmatch(r'(/(?:[a-z]{2}(?:-[a-z]{2})?/)?music/.+?)/\+images(?:/([A-Za-z0-9_-]{1,120}))?',u.path,re.I)
        if not m or (m.group(2) and not allow_detail):raise ValueError('Invalid gallery URL')
        if u.query:
            if m.group(2):raise ValueError('Detail URL query not allowed')
            q=parse_qs(u.query,keep_blank_values=True)
            if set(q)!={'page'} or len(q['page'])!=1 or not q['page'][0].isdecimal() or not 1<=int(q['page'][0])<=config.MAX_GALLERY_PAGES:
                raise ValueError('Invalid gallery pagination')
        artist=profiles.from_lastfm_url('https://www.last.fm'+m.group(1))
        normalized=artist['gallery_url']
        if m.group(2):normalized+='/'+m.group(2)
        if u.query:normalized+='?page='+q['page'][0]
        return normalized
    except (ValueError,TypeError,OverflowError):return ''


def is_gallery_url(url,allow_detail=False):
    return bool(_clean_gallery_url(url,allow_detail))


def gallery_url(artist):
    artist=str(artist).strip()
    if not artist or len(artist)>200 or any(ord(c)<32 for c in artist):raise ValueError('Artist name missing or invalid')
    return 'https://www.last.fm/music/'+quote_plus(artist,safe='')+'/+images'


def image_host_allowed(url):
    try:
        u=urlsplit(url)
        return (u.scheme=='https' and u.hostname in config.IMAGE_HOSTS and
                u.username is None and u.password is None and u.port in (None,443))
    except (TypeError,ValueError):return False


def pick_img(tag):
    if not tag:return ''
    for key in ('data-src','data-original','data-lazy-src','src','data-srcset','srcset'):
        s=str(tag.get(key,'')).strip()
        if not s:continue
        if key.endswith('srcset'):
            s=s.split(',')[-1].strip().split()[0]
        if s.startswith('//'):s='https:'+s
        s=html.unescape(s.split('#',1)[0])
        if image_host_allowed(s):return s
    return ''


def gallery_entries(page_html,url):
    soup=BeautifulSoup(page_html,'html.parser')
    out=[];seen=set()
    for a in soup.select('a.image-list-item[href]'):
        detail=_clean_gallery_url(urljoin(url,a.get('href','')),allow_detail=True)
        if not detail or detail.rstrip('/')==url.rstrip('/') or detail in seen:continue
        seen.add(detail)
        out.append({'page':detail,'thumb':pick_img(a.find('img'))})
    pages=1
    for a in soup.select('ul.pagination-list a[href]'):
        try:pages=max(pages,int(parse_qs(urlsplit(urljoin(url,a['href'])).query).get('page',['1'])[0]))
        except (TypeError,ValueError):pass
    return out,min(config.MAX_GALLERY_PAGES,pages)


def photo_url(html_text):
    soup=BeautifulSoup(html_text,'html.parser')
    return pick_img(soup.select_one('img.js-gallery-image')) or pick_img(soup.select_one('meta[property="og:image"]') and {'src':soup.select_one('meta[property="og:image"]').get('content','')})

class Provider:
    def __init__(self,client=None, interval=None):
        self.client=client or httpx.Client(timeout=config.SOURCE_TIMEOUT,follow_redirects=False)
        self.own=client is None
        self.interval=config.SOURCE_REQUEST_INTERVAL if interval is None else interval
        self.last_request=0.
        self.robots_cache={}

    def close(self):
        if self.own:self.client.close()

    def throttle(self):
        wait=self.interval-(time.monotonic()-self.last_request)
        if wait>0:time.sleep(wait)
        self.last_request=time.monotonic()

    def check_robots(self,url):
        hostname=urlsplit(url).hostname
        if hostname in config.IMAGE_HOSTS:return
        if hostname not in SITE_HOSTS:raise ProviderError('Unsupported source host')
        if hostname not in self.robots_cache:
            # Do not scrape when robots cannot be read; operator can correct access/permissions.
            robots_url='https://'+hostname+'/robots.txt'
            self.throttle()
            try:
                r=self.client.get(robots_url,follow_redirects=False,timeout=10)
                if r.status_code!=200:raise AccessDenied('Robots policy unavailable (HTTP %s)'%r.status_code)
                parser=RobotFileParser();parser.parse(r.text.splitlines())
                self.robots_cache[hostname]=parser
            except httpx.HTTPError as e:raise AccessDenied('Robots policy unreachable') from e
        if not self.robots_cache[hostname].can_fetch(SOURCE_USER_AGENT,url):
            raise AccessDenied('Source disallows automated access to this page')

    def request_page(self,url):
        for _ in range(4):
            if not is_gallery_url(url,allow_detail=True):raise ProviderError('Only supported gallery pages can be fetched')
            self.check_robots(url)
            self.throttle()
            try:r=self.client.get(url,headers={'User-Agent':SOURCE_USER_AGENT,'Accept':'text/html'},follow_redirects=False)
            except httpx.HTTPError as e:raise ProviderError('Source page request failed') from e
            if r.status_code in (301,302,303,307,308):
                next_url=urljoin(url,r.headers.get('location',''))
                if not is_gallery_url(next_url,allow_detail=True):raise AccessDenied('Source redirected outside allowed gallery pages')
                url=next_url;continue
            if r.status_code in (403,429):raise AccessDenied('Source denied collection (HTTP %s)'%r.status_code,retry_after_seconds(r) if r.status_code==429 else None)
            if r.status_code!=200:raise ProviderError('Source page HTTP %s'%r.status_code)
            if 'html' not in r.headers.get('content-type','').lower() or len(r.content)>MAX_HTML_BYTES:
                raise ProviderError('Source returned unexpected page content')
            return r.text
        raise ProviderError('Too many source page redirects')

    def request_artist_page(self,url):
        """Fetch ONLY allowlisted Last.fm artist HTML pages for metadata.

        Reuses the image collector's robots checks, throttling, size/type caps and
        no-cross-host-redirect policy. Never calls the Last.fm JSON API.
        """
        from .information import is_artist_information_url
        for _ in range(4):
            if not is_artist_information_url(url):
                raise ProviderError('Only supported Last.fm artist information pages can be fetched')
            self.check_robots(url)
            self.throttle()
            try:
                response=self.client.get(url,headers={'User-Agent':SOURCE_USER_AGENT,'Accept':'text/html'},follow_redirects=False)
            except httpx.HTTPError as e:
                raise ProviderError('Last.fm artist page request failed') from e
            if response.status_code in (301,302,303,307,308):
                dest=urljoin(url,response.headers.get('location',''))
                if not is_artist_information_url(dest):
                    raise AccessDenied('Artist page redirected outside supported Last.fm pages')
                url=dest
                continue
            if response.status_code in (403,429):
                raise AccessDenied('Last.fm refused artist page request (HTTP %s)'%response.status_code,retry_after_seconds(response) if response.status_code==429 else None)
            if response.status_code in (503,502,504):
                raise ProviderError('Last.fm temporarily unavailable (HTTP %s)'%response.status_code)
            if response.status_code!=200:
                raise ProviderError('Last.fm artist page HTTP %s'%response.status_code)
            if 'html' not in response.headers.get('content-type','').lower() or len(response.content)>MAX_HTML_BYTES:
                raise ProviderError('Unexpected or oversized Last.fm artist page')
            return response.text
        raise ProviderError('Too many Last.fm artist page redirects')

    def list_first(self,url,limit):
        if not is_gallery_url(url):raise ProviderError('Invalid gallery URL')
        result=[];seen=set();maxpages=1
        for i in range(1,config.MAX_GALLERY_PAGES+1):
            if i>maxpages or len(result)>=limit:break
            page=url if i==1 else url+'?page='+str(i)
            entries,count=gallery_entries(self.request_page(page),url)
            maxpages=max(maxpages,count)
            for item in entries:
                if item['page'] in seen:continue
                seen.add(item['page']);result.append(item)
                if len(result)>=limit:break
        return result[:limit]

    def get_photo(self,page):
        found=photo_url(self.request_page(page))
        if not found:raise ProviderError('No supported image URL on the photo page')
        return found

    def download(self,url,dest_path,maxbytes):
        if not image_host_allowed(url):raise ProviderError('Unapproved image CDN')
        try:
            for _ in range(4):
                self.throttle()
                with self.client.stream('GET',url,headers={'User-Agent':SOURCE_USER_AGENT},follow_redirects=False) as r:
                    if r.status_code in (301,302,303,307,308):
                        dest=urljoin(url,r.headers.get('location',''))
                        if not image_host_allowed(dest):raise AccessDenied('Image redirected to an unapproved host')
                        url=dest;continue
                    if r.status_code in (403,429):raise AccessDenied('Image host refused request (HTTP %s)'%r.status_code, retry_after_seconds(r) if r.status_code==429 else None)
                    if r.status_code!=200:raise ProviderError('Image request HTTP %s'%r.status_code)
                    declared=r.headers.get('content-type','').split(';')[0].strip().lower()
                    if declared not in ('image/jpeg','image/png','image/webp','image/gif'):
                        raise ProviderError('Image type unsupported: '+declared)
                    dest_path.parent.mkdir(parents=True,exist_ok=True)
                    size=0;digest=hashlib.sha256()
                    with open(dest_path,'wb') as f:
                        for chunk in r.iter_bytes():
                            size+=len(chunk)
                            if size>maxbytes:raise ProviderError('Image too large')
                            f.write(chunk);digest.update(chunk)
                    with Image.open(dest_path) as image:
                        if image.width*image.height>42_000_000:raise ProviderError('Image dimensions too large')
                        fmt=image.format
                        image.verify()
                    mime_by_format={'JPEG':'image/jpeg','WEBP':'image/webp','GIF':'image/gif','PNG':'image/png'}
                    mime=mime_by_format.get(fmt)
                    if not mime or mime!=declared:raise ProviderError('Image format mismatch')
                    suffix={'JPEG':'.jpg','WEBP':'.webp','GIF':'.gif','PNG':'.png'}[fmt]
                    return {'sha256':digest.hexdigest(),'bytes':size,'mime':mime,'extension':suffix}
            raise ProviderError('Too many image redirects')
        except (httpx.HTTPError,OSError,UnidentifiedImageError,Image.DecompressionBombError) as e:
            raise ProviderError('Image download failed or invalid') from e


def collect_artist(artist,provider=None):
    """Collect each approved source into one gallery, keeping saved files."""
    from . import profiles
    own=provider is None
    if own:provider=Provider()
    artist_id=artist['id']
    with store.db() as conn:
        sources=profiles.source_profiles(conn,artist)
    if not sources:raise ProviderError('Unsupported artist gallery URL')
    downloaded=0;found=0;failures=[];blocked=[]
    try:
        for source in sources:
            source_key=source['source_key']
            source_url=source['gallery_url']
            if not is_gallery_url(source_url):
                failures.append('Unsupported gallery URL: '+source_url[:100]);continue
            try:
                entries=provider.list_first(source_url,min(50,max(1,int(store.setting('max_images',str(config.MAX_IMAGES_PER_ARTIST))))))
            except AccessDenied as exc:
                blocked.append(str(exc));continue
            except ProviderError as exc:
                failures.append(str(exc));continue
            found+=len(entries)
            if not entries:failures.append('No images found for '+source['artist_name']);continue
            for ent in entries:
                with store.db() as conn:
                    if conn.execute('SELECT 1 FROM images WHERE artist_id=? AND identity_source=? AND source_page=?',
                                    (artist_id,source_key,ent['page'])).fetchone():continue
                    current=store.get_artist(conn,artist_id)
                    if not current or source_key not in profiles.active_keys(conn,current):
                        raise ProviderError('Artist source profiles changed while collecting')
                    used=conn.execute('SELECT COALESCE(SUM(size_bytes),0) FROM (SELECT MAX(size_bytes) AS size_bytes FROM images GROUP BY relative_path)').fetchone()[0]
                    if used>=config.MAX_STORAGE_BYTES:raise ProviderError('Storage limit reached')
                temp=None
                try:
                    preview_url=provider.get_photo(ent['page'])
                    with tempfile.NamedTemporaryFile(dir=config.DATA_DIR/'state',prefix='image-',delete=False) as fp:
                        temp=Path(fp.name)
                    image_urls=list(dict.fromkeys([preview_url.replace('/770x0',''),preview_url]))
                    for idx,image_url in enumerate(image_urls):
                        try:
                            meta=provider.download(image_url,temp,min(config.MAX_IMAGE_BYTES,config.MAX_STORAGE_BYTES-used))
                            break
                        except AccessDenied:raise
                        except ProviderError:
                            if idx==len(image_urls)-1:raise
                            temp.unlink(missing_ok=True)
                    filename=meta['sha256']+meta['extension']
                    path=config.DATA_DIR/'images'/artist_id/filename
                    path.parent.mkdir(parents=True,exist_ok=True)
                    if not path.exists():temp.replace(path)
                    else:temp.unlink(missing_ok=True)
                    rel=str(path.relative_to(config.DATA_DIR))
                    with store.db() as conn:
                        current=store.get_artist(conn,artist_id)
                        if not current or source_key not in profiles.active_keys(conn,current):
                            raise ProviderError('Artist source changed during image download')
                        conn.execute('INSERT OR IGNORE INTO images(id,artist_id,source_page,source_image,identity_source,relative_path,sha256,mime,size_bytes,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                            (str(__import__('uuid').uuid4()),artist_id,ent['page'],image_url,source_key,rel,meta['sha256'],meta['mime'],meta['bytes'],store.now()))
                    downloaded+=1
                except AccessDenied as exc:blocked.append(str(exc));break
                except ProviderError as exc:failures.append(str(exc))
                finally:
                    if temp and temp.exists():temp.unlink(missing_ok=True)
        if not found and blocked and not downloaded:raise AccessDenied(blocked[0])
        if not found and failures and not downloaded:raise ProviderError(failures[0])
        return {'new_images':downloaded,'found':found,'failed':len(failures)+len(blocked),
                'source_count':len(sources),'errors':(failures+blocked)[:5]}
    finally:
        if own:provider.close()
