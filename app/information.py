"""Persistent Last.fm artist information from PUBLIC HTML pages, never the API.

The gallery collector was based on the user-supplied lastfm-p-dw.py script.
We reuse its BeautifulSoup + restricted HTML fetch pipeline for artist metadata.
Successful sections are never automatically refetched or deleted. Errors
leave previous copies untouched; administrator refresh is explicit.
"""
from __future__ import annotations
import html
import json
import logging
import re
from urllib.parse import parse_qs, quote_plus, unquote, unquote_plus, urljoin, urlsplit
from bs4 import BeautifulSoup
from . import db as store, provider

LOG = logging.getLogger('bioscrapper.information')
SECTIONS = ('biography', 'popular_tracks', 'tags', 'similar_artists')
SECTION_PATHS = {'biography': '', 'popular_tracks': '/+tracks', 'tags': '/+tags',
                 'similar_artists': '/+similar'}
LIMITS = {'biography': 1, 'popular_tracks': 100, 'tags': 75, 'similar_artists': 40}

class LastfmError(Exception):
    pass

class RateLimited(LastfmError):
    pass


def configured():
    """HTML scraper needs no Last.fm API key."""
    return True


def artist_page(name):
    name = str(name or '').strip()
    if not name or len(name)>200 or any(ord(c)<32 for c in name):
        raise ValueError('Artist name missing or invalid')
    return 'https://www.last.fm/music/' + quote_plus(name, safe='')


def section_url(section, name):
    if section not in SECTION_PATHS: raise ValueError('Unknown information section')
    return artist_page(name) + SECTION_PATHS[section]


def is_artist_information_url(url):
    """Block SSRF, redirects off-host, and arbitrary paths/query strings."""
    try:
        p=urlsplit(url)
        if p.scheme!='https' or p.hostname not in provider.SITE_HOSTS or p.username or p.password or p.port not in (None,443) or p.fragment:
            return False
        m=re.fullmatch(r'/music/([^/]{1,600})(?:/\+(tracks|tags|similar))?',p.path)
        if not m: return False
        name=unquote_plus(m.group(1))
        if not name or len(name)>200 or '..' in name or any(ord(x)<32 for x in name):
            return False
        if p.query:
            if m.group(2) not in ('tracks','tags','similar'): return False
            q=parse_qs(p.query,keep_blank_values=True)
            if set(q)!={'page'} or len(q['page'])!=1: return False
            value=q['page'][0]
            if not value.isdecimal() or not 1<=int(value)<=10:return False
        return True
    except (TypeError,ValueError,OverflowError):
        return False


def information_for(artist):
    """Aggregate saved sections from explicitly linked Last.fm profiles."""
    from . import profiles
    with store.db() as conn:
        sources=profiles.source_profiles(conn,artist)
        keys=[src['source_key'] for src in sources]
        if keys:
            placeholders=','.join('?'*len(keys))
            rows=conn.execute('SELECT section,identity_source,data,source_url,fetched_at FROM artist_information WHERE artist_id=? AND identity_source IN ('+placeholders+')',(artist['id'],*keys)).fetchall()
        else:rows=[]
    raw={(r['identity_source'],r['section']):{
        'data':json.loads(r['data']),'source_url':r['source_url'],'fetched_at':r['fetched_at']}
        for r in rows}
    combined={};details={}
    for section in SECTIONS:
        candidates=[(src,raw[(src['source_key'],section)]) for src in sources if (src['source_key'],section) in raw]
        details[section]=[{'artist_name':src['artist_name'],'profile_url':src['profile_url'],**entry} for src,entry in candidates]
        if not candidates:continue
        first=candidates[0][1]
        if section=='biography':
            combined[section]={**first,'sources':[src['profile_url'] for src,_ in candidates]}
            continue
        unique=[];seen=set()
        for _,entry in candidates:
            if not isinstance(entry['data'],list):continue
            for item in entry['data']:
                if not isinstance(item,dict):continue
                key=str(item.get('name','')).strip().casefold()
                if not key or key in seen:continue
                unique.append(dict(item));seen.add(key)
                if len(unique)>=LIMITS[section]:break
            if len(unique)>=LIMITS[section]:break
        if section=='popular_tracks':
            for i,item in enumerate(unique):item['rank']=i+1
        combined[section]={**first,'data':unique,'sources':[src['profile_url'] for src,_ in candidates]}
    return {
        'artist_id':artist['id'],'artist_name':profiles.display_name(artist),
        'verified_provider_name':artist['source_name'],'identity_status':artist['identity_status'],
        'configured':True,'sections':combined,'section_profiles':details,
        'source_profiles':[{'artist_name':p['artist_name'],'profile_url':p['profile_url']} for p in sources],
        'missing':[section for section in SECTIONS if section not in combined],
        'complete':all(section in combined for section in SECTIONS),
        'manual_biography':artist['bio'],'manual_biography_source':artist['bio_source'],
        'source':'Last.fm public artist pages (HTML)','permanent_storage':True,
    }


def _text(node,limit=16000):
    if node is None:return ''
    if hasattr(node,'get_text'):
        return re.sub(r'\s+',' ',html.unescape(node.get_text(' ',strip=True))).strip()[:limit]
    return re.sub(r'\s+',' ',html.unescape(str(node))).strip()[:limit]


def _num(text):
    m=re.search(r'([\d,.]+)\s*([KMB])?',str(text or ''),re.I)
    if not m:return 0
    try:
        n=float(m.group(1).replace(',',''))
        unit=(m.group(2) or '').upper()
        return int(n*{'K':1_000,'M':1_000_000,'B':1_000_000_000}.get(unit,1))
    except ValueError:return 0


def _absolute(href,page):
    result=urljoin(page,html.unescape(str(href or '')))
    p=urlsplit(result)
    if p.scheme=='https' and p.hostname in provider.SITE_HOSTS and not p.username and not p.password and p.port in (None,443):
        return result[:900]
    return ''


def _markup(page_html):
    soup=BeautifulSoup(page_html,'html.parser')
    for item in soup.select('script,style,noscript'):
        item.decompose()
    return soup


def _biography(pages,name):
    soup=_markup(pages[0]);url=section_url('biography',name)
    for selector in ('.wiki-content', '.wiki-block-inner', '.wiki-block .wiki-content',
                     '[itemprop="description"]', '.artist-wiki', '.wiki-block'):
        element=soup.select_one(selector)
        if element and _text(element):
            text=_text(element)
            # Strip generic footer text, but retain actual artist biography.
            text=re.sub(r'\s*Read more on Last\.fm\s*$', '', text, flags=re.I)
            break
    else:
        meta=soup.select_one('meta[name="description"]')
        text=_text(meta.get('content','') if meta else '')
        # Avoid mistaking generic site navigation for a biographical description.
        if 'listen' in text[:30].lower() and 'music' in text[:90].lower():text=''
    if not text:
        raise LastfmError('Artist biography not found in page HTML; selector may have changed')
    artist_name=_text(soup.select_one('h1.header-new-title, h1.artist-header, h1'),200) or name
    mbid=''
    for a in soup.select('a[href*="musicbrainz.org/artist/"]'):
        m=re.search(r'musicbrainz\.org/artist/([0-9a-f-]{36})',a.get('href',''),re.I)
        if m:mbid=m.group(1);break
    # Artist statistics are optional and may be absent on newer page layouts.
    listeners=0;playcount=0
    for elem in soup.select('.catalogue-metadata-item, .header-metadata-item, .artist-header-stats li'):
        text_part=_text(elem,200)
        if re.search(r'listeners?',text_part,re.I):listeners=_num(text_part)
        if re.search(r'(?:scrobbles|plays)',text_part,re.I):playcount=_num(text_part)
    return {'summary':text[:1200], 'content':text[:16000], 'name':artist_name,
            'mbid':mbid, 'listeners':listeners, 'playcount':playcount, 'url':url}


def _popular_tracks(pages,name):
    base=section_url('popular_tracks',name)
    out=[];seen=set()
    for body in pages:
        soup=_markup(body)
        rows=soup.select('.chartlist-row') or soup.select('table.chartlist tbody tr') or soup.select('.chartlist > li')
        for row in rows:
            track=row.select_one('.chartlist-name a[href], .chartlist-name')
            if track is None:continue
            title=_text(track,300)
            if not title or title.casefold() in seen:continue
            href=track.get('href') if track.name=='a' else ((track.select_one('a[href]') or {}).get('href',''))
            if href and '/_/' not in unquote(href):continue
            seen.add(title.casefold())
            counts=row.select_one('.chartlist-count-bar, .chartlist-count-bar-value, .chartlist-count')
            count_text=_text(counts,120)
            out.append({'rank':len(out)+1, 'name':title, 'playcount':_num(count_text),
                        'listeners':0, 'url':_absolute(href,base)})
            if len(out)>=100:return out
    if not out:raise LastfmError('Popular-track rows not found in Last.fm HTML')
    return out


def _tags(pages,name):
    """Parse BOTH Last.fm tag tiles and legacy list rows.

    The /+tags page now commonly renders tags as image/cover-art tiles,
    rather than ``.tag-list-item`` rows. In those tiles the visible link can
    be empty or contain descriptive text ("including other artists"), so the
    canonical /tag/<name> link is the reliable identity and fallback label.
    Only links to actual Last.fm tag pages within the main content qualify.
    """
    base=section_url('tags',name)
    out=[];seen=set()
    for body in pages:
        soup=_markup(body)
        main=soup.select_one('main') or soup
        for anchor in main.select('a[href]'):
            url=_absolute(anchor.get('href',''),base)
            if not url:continue
            path=urlsplit(url).path
            match=re.fullmatch(r'/tag/([^/]{1,600})/?',path)
            if not match:continue
            # Last.fm links can use %20, + and percent-encoded Unicode names.
            canonical=unquote_plus(match.group(1)).strip()
            if not canonical or len(canonical)>120 or any(ord(c)<32 for c in canonical):continue
            key=canonical.casefold()
            if key in seen:continue

            # Use a specific displayed title where present; otherwise avoid
            # picking up the "Including ..." artist description of a tile.
            parent=anchor.find_parent(['li','article'])
            heading=parent.select_one('.cover-art-list-name, .tag-name, .tag-title, .tag-list-item-name') if parent else None
            title=_text(heading,120) if heading else ''
            if not title:
                title=_text(anchor,200)
                if (not title or len(title)>120 or re.search(r'\b(?:including|featuring)\b',title,re.I)
                        or title.casefold().count(canonical.casefold())>1):
                    title=canonical
            # The destination URL is authoritative in case the anchor is an
            # oversized tile containing other text (e.g. suggested artists).
            if title.casefold()!=canonical.casefold() and (len(title)>len(canonical)+20 or '\n' in title):
                title=canonical
            if not title:title=canonical

            count_el=parent.select_one('.tag-list-count, .tag-list-item-count') if parent else None
            seen.add(key)
            out.append({'name':title[:120],'count':_num(_text(count_el,60)),'url':url})
            if len(out)>=75:return out
    if not out:raise LastfmError('Artist tags not found in Last.fm HTML (tag tiles or lists)')
    return out


def _similar(pages,name):
    base=section_url('similar_artists',name)
    out=[];seen=set();artist_key=name.casefold()
    for body in pages:
        soup=_markup(body)
        main=soup.select_one('main') or soup
        cards=main.select('.similar-artists-item, .artist-list-item, .cover-art-list-item, .similar-artists li')
        for card in cards:
            # Prefer title-specific anchors, not cover-art image alt descriptions.
            a=card.select_one('a[href^="/music/"], a[href*="last.fm/music/"]')
            if a is None:continue
            href=a.get('href','')
            url=_absolute(href,base)
            if not url:continue
            path=urlsplit(url).path
            m=re.search(r'/music/([^/]+)$',path)
            if not m:continue
            parsed=unquote_plus(m.group(1)).strip()
            title=_text(a,200) or _text(card.select_one('.cover-art-list-name, .artist-list-name'),200) or parsed
            if title.casefold() in seen or title.casefold()==artist_key:continue
            seen.add(title.casefold())
            out.append({'name':title[:200], 'mbid':'', 'match':0.0, 'url':url})
            if len(out)>=40:return out
    if not out:raise LastfmError('Similar artists not found in Last.fm HTML')
    return out


PARSERS={'biography':_biography,'popular_tracks':_popular_tracks,
         'tags':_tags,'similar_artists':_similar}


def _next_page(html_text,base,current):
    soup=BeautifulSoup(html_text,'html.parser')
    for a in soup.select('a.pagination-next[href], .pagination-next a[href], a[rel="next"][href]'):
        href=urljoin(base,a['href'])
        if not is_artist_information_url(href):continue
        if urlsplit(href).path!=urlsplit(base).path:continue
        query=parse_qs(urlsplit(href).query)
        if query.get('page')==[str(current+1)]:return href
    return ''


class LastfmHtmlClient:
    """HTML metadata adapter sharing the image scraper's safe fetch pipeline."""
    def __init__(self,client=None,interval=None):
        self.provider=provider.Provider(client=client,interval=interval)

    def close(self):self.provider.close()

    def fetch(self,section,artist_name):
        url=section_url(section,artist_name)
        pages=[]
        for page in range(1,6):
            page_url=url if page==1 else next_url
            body=self.provider.request_artist_page(page_url)
            pages.append(body)
            if section=='biography':break
            next_url=_next_page(body,url,page)
            if not next_url:break
        return pages


def collect_information(artist, *, force=False, client=None):
    """Collect and cache distinct sections from each approved Last.fm profile."""
    from . import profiles
    with store.db() as conn:
        sources=profiles.source_profiles(conn,artist)
        old_rows=conn.execute('SELECT identity_source,section FROM artist_information WHERE artist_id=?',(artist['id'],)).fetchall()
    old={(r['identity_source'],r['section']) for r in old_rows}
    missing=[(src,section) for src in sources for section in SECTIONS
             if force or (src['source_key'],section) not in old]
    if not missing:return {'status':'cached','saved':[],'errors':{}}
    own=client is None
    client=client or LastfmHtmlClient()
    saved=[];errors={};retry_after=0
    try:
        for src,section in missing:
            with store.db() as conn:
                current=store.get_artist(conn,artist['id'])
                if not current or src['source_key'] not in profiles.active_keys(conn,current):
                    raise LastfmError('Artist profile sources changed during metadata collection')
            try:
                pages=client.fetch(section,src['artist_name'])
                parsed=PARSERS[section](pages,src['artist_name'])
                url=section_url(section,src['artist_name'])
                with store.db() as conn:
                    current=store.get_artist(conn,artist['id'])
                    if not current or src['source_key'] not in profiles.active_keys(conn,current):
                        raise LastfmError('Artist source changed during metadata fetch')
                    conn.execute('INSERT INTO artist_information(artist_id,identity_source,section,data,source_url,fetched_at) VALUES(?,?,?,?,?,?) ON CONFLICT(artist_id,identity_source,section) DO UPDATE SET data=excluded.data,source_url=excluded.source_url,fetched_at=excluded.fetched_at',
                        (artist['id'],src['source_key'],section,json.dumps(parsed,ensure_ascii=False),url,store.now()))
                saved.append(section)
            except provider.AccessDenied as exc:
                errors[section if len(sources)==1 else src['artist_name']+':'+section]=str(exc)[:250]
                retry_after=max(retry_after,getattr(exc,'retry_after',None) or 1800) if 'HTTP 429' in str(exc) else retry_after
                LOG.warning('Last.fm refused %s for %s',section,src['artist_name'])
                break
            except (LastfmError,provider.ProviderError,ValueError,TypeError,AttributeError) as exc:
                errors[section if len(sources)==1 else src['artist_name']+':'+section]=str(exc)[:250]
                LOG.warning('Last.fm HTML %s for %s: %s',section,src['artist_name'],str(exc)[:200])
        remaining=information_for(artist)['missing']
        if remaining:
            from . import identity_bank
            try:alternatives=identity_bank.fallback_for_artist(artist,remaining)
            except Exception as exc:
                LOG.warning('Identity-safe fallback failed: %s',str(exc)[:200]);alternatives={}
            for section,entry in alternatives.items():
                if not entry.get('data') or not sources:continue
                primary=sources[0]['source_key']
                with store.db() as conn:
                    current=store.get_artist(conn,artist['id'])
                    if not current or primary not in profiles.active_keys(conn,current):break
                    conn.execute('INSERT OR IGNORE INTO artist_information(artist_id,identity_source,section,data,source_url,fetched_at) VALUES(?,?,?,?,?,?)',
                        (artist['id'],primary,section,json.dumps(entry['data'],ensure_ascii=False),entry['source_url'],store.now()))
                saved.append(section)
                errors={k:v for k,v in errors.items() if not k.endswith(':'+section)}
        return {'status':'partial' if errors else 'collected','saved':saved,'errors':errors,'retry_after':retry_after}
    finally:
        if own:client.close()
