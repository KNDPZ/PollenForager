"""Administrator-curated artist profiles and Last.fm source URL normalization.

A name alias is a proposed grouping for future WASP use, NOT proof that two
real-world musicians are the same. Only an administrator can author one.
"""
from __future__ import annotations
import html
import re
from urllib.parse import urlsplit, unquote, quote_plus

LASTFM_HOSTS = {'www.last.fm', 'last.fm'}
MAX_PROFILES = 8
MAX_ALIASES = 50


class ProfileError(ValueError):
    pass


def _valid_name(name):
    name=html.unescape(str(name or '')).strip()
    if not name or len(name)>200 or any(ord(c)<32 or ord(c)==127 for c in name) or '..' in name:
        raise ProfileError('Artist name is missing or invalid')
    if name in {'.','..'}:
        raise ProfileError('Invalid artist name')
    return name


def canonical_name(name):
    return _valid_name(name)


def from_lastfm_url(value):
    """Accept artist or gallery page, raw Unicode, encoded / and double-encoded +.

    Return a clean, https://www.last.fm/music/<quoted name> canonical pair.
    No arbitrary URLs, queries, or HTTP host redirects are accepted.
    """
    value=str(value or '').strip()
    if len(value)>1200: raise ProfileError('Last.fm URL is too long')
    try:
        u=urlsplit(value)
        if (u.scheme!='https' or u.hostname not in LASTFM_HOSTS or u.username or u.password
                or u.port not in (None,443) or u.query or u.fragment):
            raise ProfileError('Use a clean HTTPS last.fm artist URL without query parameters')
    except ValueError as exc:
        raise ProfileError('Invalid Last.fm URL') from exc
    m=re.fullmatch(r'/(?:[a-z]{2}(?:-[a-z]{2})?/)?music/(.+)',u.path,re.I)
    if not m:raise ProfileError('Use a Last.fm artist page under /music/')
    token=m.group(1).rstrip('/')
    # Artist links can end in a section or the image-detail view.
    token=re.sub(r'/\+(?:images(?:/[A-Za-z0-9_-]{1,120})?|tracks|tags|similar)$','',token,flags=re.I)
    if not token or len(token)>800 or re.search(r'%(?![0-9A-Fa-f]{2})',token):
        raise ProfileError('Invalid encoded Last.fm artist name')
    # Recover URLs in which a literal '+' has been double-encoded (%252B).
    # Limit decoding to two layers so ambiguous arbitrary escapes stay rejected.
    for _ in range(2):
        if re.search(r'%25(?:[0-9A-Fa-f]{2})',token,re.I):
            token=unquote(token)
        else:break
    # Protect literal percent-encoded + from the Last.fm convention where a
    # raw '+' separates words; allow a leading raw '+' in artist names such as +a.
    literal_plus='\uE000'
    token=re.sub(r'%2B',literal_plus,token,flags=re.I)
    if token.startswith('+'):token=literal_plus+token[1:]
    name=unquote(token).replace('+',' ').replace(literal_plus,'+')
    name=_valid_name(name)
    # Treat encoded path traversal and misleading nested sections as invalid.
    if '/+' in name or name.startswith('/') or name.endswith('/') or '// ' in name:
        raise ProfileError('Invalid Last.fm artist page path')
    canonical='https://www.last.fm/music/'+quote_plus(name,safe='')
    return {'artist_name':name,'profile_url':canonical,'gallery_url':canonical+'/+images',
            'source_key':(canonical+'/+images').casefold()}


def from_name(name):
    name=_valid_name(name)
    return from_lastfm_url('https://www.last.fm/music/'+quote_plus(name,safe=''))


def source_profiles(conn,artist):
    rows=conn.execute('SELECT artist_name,profile_url,gallery_url,source_key,position FROM artist_profile_sources '
                      'WHERE artist_id=? ORDER BY position,id',(artist['id'],)).fetchall()
    if rows:return [dict(r) for r in rows]
    # Old v0.1.8a records work without any migration of image/source keys.
    try:
        if artist['source_url']:
            p=from_lastfm_url(artist['source_url'])
        else:p=from_name(artist['source_name'])
        p['source_key']=(artist['source_url'] or artist['source_name']).strip().casefold()
        p['position']=0
        return [p]
    except ProfileError:
        return []


def active_keys(conn,artist):
    return [p['source_key'] for p in source_profiles(conn,artist)]


def aliases(conn,artist_id):
    return [r['alias_name'] for r in conn.execute('SELECT alias_name FROM artist_aliases '
        'WHERE artist_id=? ORDER BY rowid',(artist_id,)).fetchall()]


def display_name(artist):
    return str(artist['display_name'] or artist['name']).strip()


def save_profile(conn,artist,*,name,profile_urls,wasp_aliases):
    """Atomically change admin-curated source pages and alias mappings.

    Never delete images, recording evidence, artist records, or MP3s.
    Image and information rows from deselected sources become inaccessible but
    remain stored for rollback. No WASP catalogue changes are made here.
    """
    name=_valid_name(name)
    if not 1<=len(profile_urls)<=MAX_PROFILES:raise ProfileError('Provide 1 to 8 Last.fm artist URLs')
    parsed=[];seen=set()
    for url in profile_urls:
        p=from_lastfm_url(url)
        if p['source_key'] not in seen:
            seen.add(p['source_key']);parsed.append(p)
    if not parsed:raise ProfileError('At least one valid Last.fm source is required')
    if len(wasp_aliases)>MAX_ALIASES:raise ProfileError('Maximum 50 WASP artist aliases')
    new_aliases=[];known=set()
    for label in wasp_aliases:
        label=_valid_name(label)
        key=label.casefold()
        if key in known or key==str(artist['name_key']):continue
        known.add(key);new_aliases.append((key,label))
    for key,label in new_aliases:
        taken=conn.execute('SELECT artist_id FROM artist_aliases WHERE alias_key=?',(key,)).fetchone()
        if taken and taken['artist_id']!=artist['id']:
            raise ProfileError('WASP alias already assigned to another master: '+label)
    now=int(__import__('time').time())
    old_key=(artist['source_url'] or artist['source_name']).strip().casefold()
    # If this profile is the same as the old auto-discovered source, migrate its
    # old identity key so the existing gallery remains visible after pinning.
    try:
        old=from_lastfm_url(artist['source_url']) if artist['source_url'] else from_name(artist['source_name'])
    except ProfileError:old=None
    if old and old['gallery_url']==parsed[0]['gallery_url'] and old_key!=parsed[0]['source_key']:
        conn.execute('UPDATE OR IGNORE images SET identity_source=? WHERE artist_id=? AND identity_source=?',
                     (parsed[0]['source_key'],artist['id'],old_key))
        conn.execute('INSERT OR IGNORE INTO artist_information(artist_id,identity_source,section,data,source_url,fetched_at) '
                     'SELECT artist_id,?,section,data,source_url,fetched_at FROM artist_information WHERE artist_id=? AND identity_source=?',
                     (parsed[0]['source_key'],artist['id'],old_key))
    conn.execute('DELETE FROM artist_profile_sources WHERE artist_id=?',(artist['id'],))
    for position,p in enumerate(parsed):
        conn.execute('INSERT INTO artist_profile_sources(artist_id,artist_name,profile_url,gallery_url,source_key,position,created_at) '
                     'VALUES(?,?,?,?,?,?,?)',(artist['id'],p['artist_name'],p['profile_url'],p['gallery_url'],p['source_key'],position,now))
    conn.execute('DELETE FROM artist_aliases WHERE artist_id=?',(artist['id'],))
    for key,label in new_aliases:
        conn.execute('INSERT INTO artist_aliases(artist_id,alias_key,alias_name,created_at) VALUES(?,?,?,?)',
                     (artist['id'],key,label,now))
    conn.execute("UPDATE artists SET display_name=?,source_name=?,source_url=?,identity_status='pinned',updated_at=? WHERE id=?",
                 (name,parsed[0]['artist_name'],parsed[0]['gallery_url'],now,artist['id']))
    return parsed
