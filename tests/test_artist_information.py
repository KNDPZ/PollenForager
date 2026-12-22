"""Offline HTML scraper, caching, provenance, and queue tests."""
import httpx
from fastapi.testclient import TestClient
from app import db, information, jobs, main, provider

HTML = {
 'biography': '''<html><main><h1 class="header-new-title">Hatsune Miku</h1>
   <div class="wiki-content"><p>Japanese virtual singer with turquoise hair.</p></div>
   <a href="https://musicbrainz.org/artist/12345678-1234-1234-1234-123456789012">MusicBrainz</a>
   <div class="catalogue-metadata-item">2.5M listeners</div>
   </main></html>''',
 'popular_tracks': '''<main><table class="chartlist"><tr class="chartlist-row"><td class="chartlist-name"><a href="/music/Hatsune+Miku/_/Track+Z">Track Z</a></td>
   <td class="chartlist-count-bar">12,400 plays</td></tr><tr class="chartlist-row"><td class="chartlist-name"><a href="/music/Hatsune+Miku/_/Track+A">Track A</a></td></tr></table></main>''',
 'tags': '''<main><ol class="tag-list"><li class="tag-list-item"><a href="/tag/vocaloid">vocaloid</a><span class="tag-list-count">100</span></li>
   <li class="tag-list-item"><a href="/tag/j-pop">j-pop</a></li></ol></main>''',
 'similar_artists': '''<main><ul class="cover-art-list"><li class="cover-art-list-item"><a href="/music/Kagamine+Rin">Kagamine Rin</a></li>
   <li class="cover-art-list-item"><a href="/music/KAITO">KAITO</a></li></ul></main>''',
}

class MockScraper:
    def __init__(self,fail=None):self.calls=[];self.fail=fail
    def fetch(self,section,artist_name):
        self.calls.append((section,artist_name))
        if self.fail==section:raise information.LastfmError('Temporary provider outage')
        return [HTML[section]]


def test_persisted_sections_idempotent_and_manual_refresh():
    with db.db() as conn:
        ident=db.upsert_artist(conn,'Hatsune Miku',16)
        artist=db.get_artist(conn,ident)
    scraper=MockScraper()
    r=information.collect_information(artist,client=scraper)
    assert r['status']=='collected' and len(r['saved'])==4
    assert len(scraper.calls)==4
    assert information.collect_information(artist,client=scraper)['status']=='cached'
    assert len(scraper.calls)==4
    data=information.information_for(artist)
    assert data['complete'] and data['configured']
    assert data['sections']['popular_tracks']['data'][0]['rank']==1
    assert data['sections']['popular_tracks']['data'][1]['name']=='Track A'
    assert data['sections']['biography']['data']['summary'].startswith('Japanese virtual singer')
    assert data['sections']['biography']['data']['listeners']==2500000
    assert data['sections']['tags']['data'][0]['name']=='vocaloid'
    assert data['sections']['similar_artists']['data'][0]['name']=='Kagamine Rin'
    db.init_db()
    assert information.information_for(artist)['complete']
    with db.db() as conn:
        conn.execute("UPDATE artists SET source_name='Different Miku' WHERE id=?",(ident,))
        different=db.get_artist(conn,ident)
    assert not information.information_for(different)['sections']
    with db.db() as conn:
        conn.execute("UPDATE artists SET source_name='Hatsune Miku' WHERE id=?",(ident,))
    assert information.information_for(artist)['complete']
    scraper.fail='popular_tracks'
    result=information.collect_information(artist,force=True,client=scraper)
    assert result['status']=='partial' and 'popular_tracks' in result['errors']
    assert information.information_for(artist)['sections']['popular_tracks']['data'][0]['name']=='Track Z'


def test_reader_cache_on_demand_queue_manual_and_delete(monkeypatch):
    monkeypatch.setattr(jobs.worker,'start',lambda:None)
    monkeypatch.setattr(jobs.worker,'close',lambda:None)
    with TestClient(main.app) as c:
        bearer='Bearer '+c.post('/api/login',json={'password':'test-admin-password-1234'}).json()['token']
        admin={'Authorization':bearer}
        reader={'X-API-Key':db.credentials()['api_key']}
        with db.db() as conn:
            auto=db.upsert_artist(conn,'Old automatic',1)
            aid=db.upsert_artist(conn,'Information requested',4)
            manual=db.upsert_artist(conn,'Latest manual',1)
            db.queue_job(conn,auto,db.source_key(db.get_artist(conn,auto)))
        route=f'/api/v1/artists/{aid}/information'
        assert c.get(route).status_code==401
        r=c.get(route,headers=reader).json()
        assert r['queued'] and r['missing']==list(information.SECTIONS)
        assert c.get(route,headers=reader).json()['queued']
        with db.db() as conn:
            db.queue_job(conn,manual,db.source_key(db.get_artist(conn,manual)),manual=True)
        q=c.get('/api/admin/queue',headers=admin).json()
        assert q['queued'][0]['name']=='Latest manual'
        assert q['queued'][1]['job_type']=='information'
        refreshed=c.post(f'/api/admin/artists/{aid}/information/refresh',headers=admin)
        assert refreshed.status_code==200
        with db.db() as conn:
            artist=db.get_artist(conn,aid)
        assert information.collect_information(artist,client=MockScraper())['status']=='collected'
        result=c.delete(f'/api/admin/artists/{aid}/information',headers=admin)
        assert result.status_code==200 and result.json()['deleted_sections']==4
        assert c.get('/health').json()['version']== '0.1.10'
        assert c.get(route,headers=reader).json()['missing']==list(information.SECTIONS)


def test_scraped_artist_html_urls_are_allowlisted():
    good='https://www.last.fm/music/System+of+a+Down/+tags'
    assert information.is_artist_information_url(good)
    assert information.is_artist_information_url(good+'?page=2')
    assert information.is_artist_information_url('https://www.last.fm/music/AC%2FDC/+tracks')
    for bad in ['http://www.last.fm/music/X/+tags',
                'https://evil.example/music/X/+tags',
                'https://www.last.fm@evil.example/music/X/+tags',
                'https://www.last.fm/music/../secret/+tags',
                'https://www.last.fm/music/X/+tags?callback=http://127.0.0.1',
                'https://www.last.fm/music/X/+tags?page=999',
                'https://www.last.fm/music/X/+images',
                'https://www.last.fm/api/show/artist.getInfo']:
        assert not information.is_artist_information_url(bad),bad


def test_broken_html_does_not_save_blank_sections():
    for section in information.SECTIONS:
        try:information.PARSERS[section](['<html><body>Empty</body></html>'],'Unknown Artist')
        except information.LastfmError:pass
        else:raise AssertionError('Empty '+section+' should not be saved permanently')


def test_scraper_html_fetches_no_api_keys_and_honors_denials():
    visited=[]
    def handler(request):
        visited.append(str(request.url))
        if request.url.path=='/robots.txt':
            return httpx.Response(200,text='User-agent: *\nAllow: /music/\n')
        assert 'api_key' not in str(request.url) and 'ws.audioscrobbler.com' not in str(request.url)
        return httpx.Response(200,headers={'content-type':'text/html'},text=HTML['tags'])
    client=httpx.Client(transport=httpx.MockTransport(handler))
    scraper=information.LastfmHtmlClient(client=client,interval=0)
    assert scraper.fetch('tags','Hatsune Miku')==[HTML['tags']]
    assert visited[0].endswith('/robots.txt')
    assert visited[1].endswith('/music/Hatsune+Miku/+tags')
    scraper.close();client.close()
    deny=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(403,headers={'content-type':'text/html'})))
    blocked=information.LastfmHtmlClient(client=deny,interval=0)
    try:
        try:blocked.fetch('tags','Hatsune Miku')
        except provider.AccessDenied:pass
        else:raise AssertionError('HTTP 403 must block')
    finally:blocked.close();deny.close()


def test_modern_lastfm_tag_tiles_with_cover_art_and_descriptions():
    """Regression: Last.fm /+tags shows tile cards, not .tag-list rows."""
    markup='''<main><section class="cover-art-list">
      <div class="cover-art-list-item"><a class="cover-art-image" href="/tag/vocaloid"><img src="/a.jpg" alt=""></a>
        <h3 class="cover-art-list-name"><a href="/tag/vocaloid">vocaloid</a></h3>
        <p>Including Hatsune Miku</p></div>
      <div class="cover-art-list-item"><a class="cover-art-image" href="/tag/j-pop" aria-label="J-pop"></a>
        <h3 class="cover-art-list-name">j-pop</h3></div>
      <div class="cover-art-list-item"><a class="cover-art-image" href="/tag/japanese">japanese</a></div>
      <div class="cover-art-list-item"><a class="cover-art-image" href="/tag/synthesized">synthesized</a></div>
      <div class="cover-art-list-item"><a class="cover-art-image" href="/tag/i+want+her+ass">i want her ass</a></div>
      <a href="/music/Hatsune+Miku/+similar">not a tag</a>
      <a href="/tag/vocaloid/images">not a tag detail link</a>
      </section></main>'''
    items=information._tags([markup],'Hatsune Miku')
    assert [x['name'] for x in items]==['vocaloid','j-pop','japanese','synthesized','i want her ass']
    assert all(x['url'].startswith('https://www.last.fm/tag/') for x in items)
    assert all(x['count']==0 for x in items)  # image tiles don't publish vote totals


def test_tag_parser_accepts_link_only_cards_and_unicode_names():
    markup='''<html><body><main>
      <a href="/tag/vocaloid" aria-label="">Including Hatsune Miku and other singers</a>
      <a href="/tag/%E6%97%A5%E6%9C%AC%E8%AA%9E" class="link-block-target"></a>
      <a href="https://other.example/tag/malicious">invalid</a>
      <a href="/tag/vocaloid">duplicate</a>
    </main></body></html>'''
    got=information._tags([markup],'Hatsune Miku')
    assert [x['name'] for x in got]==['vocaloid','日本語']
    assert got[0]['count']==0


def test_tile_tags_are_persisted_and_not_recollected():
    with db.db() as conn:
        artist_id=db.upsert_artist(conn,'Tile Artist',2)
        artist=db.get_artist(conn,artist_id)
    class TileScraper(MockScraper):
        def fetch(self,section,artist_name):
            self.calls.append((section,artist_name))
            if section=='tags':
                return ['<main><div class="cover-art-list"><a href="/tag/vocaloid">vocaloid</a><a href="/tag/j-pop">j-pop</a></div></main>']
            return [HTML[section]]
    scraper=TileScraper()
    first=information.collect_information(artist,client=scraper)
    assert first['status']=='collected' and 'tags' in first['saved']
    assert [x['name'] for x in information.information_for(artist)['sections']['tags']['data']]==['vocaloid','j-pop']
    second=information.collect_information(artist,client=scraper)
    assert second['status']=='cached' and len(scraper.calls)==4
