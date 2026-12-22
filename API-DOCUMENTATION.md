## New in PollenForager v0.1.9: master artist profiles

Only an administrator may edit approved source profiles and alias names:

```http
PUT /api/admin/artists/{artist_id}/master-profile
Authorization: Bearer YOUR_ADMIN_SESSION
Content-Type: application/json

{
  "display_name": "+α / Alfakyun",
  "lastfm_profiles": [
    "https://www.last.fm/music/%2Ba",
    "https://www.last.fm/music/%252B%CE%B1%2F%E3%81%82%E3%82%8B%E3%81%B5%E3%81%81%E3%81%8D%E3%82%85%E3%82%93%E3%80%82"
  ],
  "wasp_aliases": ["+α/あるふぁきゅん。", "+a & Hatsune Miku"]
}
```

Clean Last.fm URLs are normalized and accepted in Unicode or percent-encoded form. The saving operation queues a manual-priority image/metadata job. It does not change WASP tracks, playlists or identities.

An authenticated server-side integration can read the administrator-approved proposed alias mapping:

```http
GET /api/v1/artist-merge-map
X-API-Key: YOUR_PRIVATE_API_KEY
```

This route is read-only and returns `wasp_updated:false`. It is not an instruction to automatically merge unrelated artists. The original WASP artist name remains in `wasp_name`; the editable public display name is in `name`. The artist-detail endpoint also includes `lastfm_profiles` and `wasp_aliases`. Cached information responses include per-source `section_profiles`/`source_profiles` and merged `sections`.

# PollenForager API — v0.1.9

Base URL: `http://YOUR_SERVER_IP:8787` or your configured reverse-proxy address.

## Public, read-only gallery endpoints

- `GET /health`: service status and version.
- `GET /api/public/artists?query=Hatsune&limit=30&offset=0`: saved-gallery artist listing only. Case-insensitive search. Limit 1–60, default 30. Response: `{ "items": [{ "id": "...", "name": "...", "image_count": 7, "cover_url": "..." }], "total": 1, "limit": 30, "offset": 0 }`.
- `GET /api/public/artists/{artist_id}`: saved-gallery details only. Returns `{ "id": "...", "name": "...", "count": 7, "items": [{ "url": "...", "source_url": "..." }] }`. Signed image links expire automatically; saved image files do not.

These endpoints **do not** reveal the complete WASP artist catalogue, administrator account data, or API credentials. Only artists with saved gallery images for the current verified identity are visible. There is no public signup or write API.

## Protected read API (WASP and other trusted server integrations)

Supply `X-API-Key: YOUR_PRIVATE_API_KEY` on the server side. Obtain the key from Dashboard → API Access. Do not put a private key into client-side JavaScript or public URLs.

```http
GET /api/v1/artists?query=System%20of%20a%20Down&limit=50&offset=0
X-API-Key: YOUR_PRIVATE_API_KEY

GET /api/v1/artists/{artist_id}
X-API-Key: YOUR_PRIVATE_API_KEY

GET /api/v1/artists/{artist_id}/information?enqueue=false
X-API-Key: YOUR_PRIVATE_API_KEY

GET /api/v1/artists/{artist_id}/gallery
X-API-Key: YOUR_PRIVATE_API_KEY
```

The information response includes cached biography, popular tracks, tags, similar artists, source provenance and missing sections. Set `enqueue=true` to queue missing information in the background; the request does not scrape synchronously. The gallery returns signed image URLs from the approved Last.fm source pages (up to 50 photos per configured source).

PowerShell example:

```powershell
$base = "http://YOUR_SERVER_IP:8787"
$key = "YOUR_PRIVATE_API_KEY"
Invoke-RestMethod -Uri "$base/api/v1/artists?query=Hatsune" -Headers @{ 'X-API-Key' = $key }
```

Public endpoints require no headers:

```powershell
Invoke-RestMethod -Uri "http://YOUR_SERVER_IP:8787/api/public/artists?query=Hatsune"
```

## Administrator endpoints (not public)

`POST /api/login` with JSON `{"username":"admin","password":"YOUR_CURRENT_PASSWORD"}` returns a bearer session. `GET /api/admin/account` returns current username. `PUT /api/admin/username` with JSON `{"current_password":"...","new_username":"..."}` changes username and revokes sessions. `PUT /api/admin/password` with `{"old_password":"...","new_password":"..."}` retains prior behavior. No account registration is available.

Never expose the admin session or read API key publicly. The initial administrator username is `admin` for both new and upgraded installations; previous password hashes and keys persist in `/download/state/credentials.json`.


## Public profile and tag browsing (v0.1.7)

No authentication is needed for these read-only public endpoints. The archive never includes artists discovered from WASP without saved images for the current verified identity.

```http
GET /api/public/artists?tag=Vocaloid&query=&limit=30&offset=0
GET /api/public/artists/{artist_id}
```

`tag` is an optional **exact, case-insensitive** filter against already-cached artist tags; `query` still filters names. The artist detail response includes the existing `id`, `name`, `count`, and signed `items` gallery URLs plus `information` and `similar_artists`:

```json
{
  "id": "ARTIST_ID",
  "name": "Example artist",
  "count": 3,
  "items": [{"url": "https://YOUR_SERVER/media/...", "source_url": "https://www.last.fm/..."}],
  "information": {
    "sections": {
      "biography": {"data": {"content": "...", "listeners": 100}, "source_url": "https://www.last.fm/...", "fetched_at": 1730000000},
      "popular_tracks": {"data": [{"rank": 1, "name": "Example track", "playcount": 1000}], "source_url": "https://www.last.fm/...", "fetched_at": 1730000000},
      "tags": {"data": [{"name": "rock"}], "source_url": "https://www.last.fm/...", "fetched_at": 1730000000},
      "similar_artists": {"data": [{"name": "Another artist"}], "source_url": "https://www.last.fm/...", "fetched_at": 1730000000}
    },
    "missing": [],
    "manual_biography": "",
    "manual_biography_source": ""
  },
  "similar_artists": [{"name": "Another artist", "artist_id": null}]
}
```

`similar_artists[].artist_id` is only populated when a unique matching artist already has saved images. A `null` value means no public profile link is available. These endpoints **never enqueue collection jobs**; the protected information API remains the supported way for WASP to request missing data. Signed media URLs can expire even though images are retained on disk.

## v0.1.8 — Identity-aware catalogue & matching endpoints

The legacy `/api/v1/artists` endpoint still returns one name-keyed WASP artist group. The new identity endpoints distinguish two real artists sharing that display name. Only the **administrator** can create or alter identity assignments.

### Read-only, X-API-Key protected (future WASP integration)

```http
GET /api/v1/artists/{artist_id}/identities
X-API-Key: YOUR_PRIVATE_API_KEY

GET /api/v1/identities/{identity_id}/information
X-API-Key: YOUR_PRIVATE_API_KEY

GET /api/v1/identities/{identity_id}/catalogue?limit=100&offset=0
X-API-Key: YOUR_PRIVATE_API_KEY

POST /api/v1/artists/{artist_id}/resolve
X-API-Key: YOUR_PRIVATE_API_KEY
Content-Type: application/json

{"track_key":"wasp-track-123","artist":"Kyla","title":"Do You Mind (Remix)","album":"Do You Mind (Remix)","isrc":"EEHU32600841","deezer_track_id":"3997559611","musicbrainz_artist_ids":[],"deezer_artist_ids":[]}

GET /api/v1/artists/{artist_id}/track-identity?track_key=wasp-track-123
X-API-Key: YOUR_PRIVATE_API_KEY
```

`/resolve` **never** contacts external sources or changes the database. It returns `verified` (only for unique exact provider ID matches), `suggested`, `unresolved`, or `approved` for a previously approved mapping. Non-unique artist names, similar artists, genres and fuzzy titles are **never** sufficient for automatic verification. An ISRC with title match alone is a suggestion unless the artist identifier is independently verified. For an unresolved result, WASP must continue its existing artist behavior. The `identity_id` remains `null` for unapproved suggestions.

The identity information endpoint contains a `sections` dictionary with provider attribution and collection time. It may include `facts` in addition to `biography`, `popular_tracks`, `tags`, and `similar_artists`. Last.fm (HTML, no API key) takes priority only when its page is verified against the MBID or manually pinned for that identity; otherwise name-only ambiguous Last.fm data is **not** copied into separate identities. MusicBrainz, identity-linked Wikipedia, Wikidata and Deezer fill missing fields.

### Administrator-only routes (bearer session)

```http
GET  /api/admin/identity/search?name=Kyla
POST /api/admin/identity/lookup-track
     {"deezer_track_id":"3997559611","isrc":"EEHU32600841"}
POST /api/admin/artists/{artist_id}/identities
     {"label":"Kyla","disambiguation":"British UK funky singer","musicbrainz_id":"...","deezer_artist_id":"...","lastfm_name":""}
POST /api/admin/identities/{identity_id}/collect
GET  /api/admin/artists/{artist_id}/wasp-tracks?limit=20&offset=0
POST /api/admin/artists/{artist_id}/matches
     {"track_key":"wasp-track-123","title":"Do You Mind (Remix)","album":"..."}
POST /api/admin/artists/{artist_id}/matches/approve
     {"track_key":"wasp-track-123","identity_id":"..."}
GET  /api/admin/artists/{artist_id}/matches
DELETE /api/admin/artists/{artist_id}/matches?track_key=wasp-track-123
```

Lookup suggestions require explicit administrator acceptance; they never create an identity by themselves. Catalogue jobs join the pre-existing manual-priority queue. The WASP track snapshot is sourced from the existing `/api/tracks` catalogue and refreshed only when WASP's catalogue revision changes, with atomic staging to preserve the prior snapshot on incomplete scans.

**Availability and backwards compatibility:** These new endpoints are optional. WASP remains unchanged and does not call them yet. A future WASP setting should prefer BioScrapper when reachable and gracefully fall back to WASP's current metadata system when unavailable. The original public artist/gallery APIs and signed image links are preserved.

## Storage directory change in v0.1.8a

The API and authentication mechanisms are unchanged. Artist data is now held in `/download/artist-info/bioscrapper.sqlite3` on the configured persistent mount. Images remain under `/download/images/` and the API key/admin credentials under `/download/state/credentials.json`. Existing `/download/state/bioscrapper.sqlite3` is migrated on first start, and retained as a rollback copy.

## Public WASP prioritization (v0.1.10)

This is an **outbound read-only** integration from PollenForager to its configured, validated WASP origin. PollenForager reads three fixed public routes: `GET /api/requests` (active demand), `GET /api/radio/top` (most-listened song chart), and `GET /api/telemetry?period=month&scope=hive` (aggregate top artists/tracks/albums). Existing WASP catalogue discovery provides native top-listened song counts. No listener identities, IPs, personal listening profiles, stream URLs or API keys are imported for ranking.

Administrator-only `POST /api/admin/priority-refresh` schedules an immediate priority refresh. The response is `{"queued":true}`. The existing `GET /api/admin/status` includes `priority_enabled`, `last_priority_sync`, `last_priority_error` and `priority` (signal counts and currently queued ranked artists); `GET /api/admin/queue` adds each job's `trend_priority`, `trend_reason`, `retry_at` and a `deferred_count`.

`PUT /api/admin/config` accepts optional `priority_enabled` (boolean, default true) alongside existing server settings. Changing this option does not reset the catalogue revision or trigger a full music scan.
