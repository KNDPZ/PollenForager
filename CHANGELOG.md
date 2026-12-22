## v0.1.10 — Smart WASP priorities and non-idling retries

- Prioritize artist information from active music requests, native WASP most-listened tracks, public radio top songs and 30-day aggregate HIVE telemetry; preserve manual requests first.
- Add fixed-path, read-only WASP priority polling without repeatedly downloading the entire track catalogue; support up to 10 newly requested artists per refresh.
- Add persisted per-job retry scheduling, bounded provider cooldown on rate limits and bounded transient-failure retry/backoff; keep 403/robots restrictions enforced and prevent unsafe redirects from pausing unrelated jobs.
- Add priority Overview panel, queue reasons, deferred job count, and optional priority toggle.
- No music rescans when saving an unchanged WASP connection or toggling priorities. Additive SQLite migration under existing `/download`.
- Version/health/cache bust to v0.1.10. 74 Python tests passed.

## v0.1.9b — WASP master mapping sync



- Introduces a separately authorized, **write-scoped synchronization key**, created once and persisted in `/download/state/credentials.json` without changing the existing administrator password, read key or signing key.
- Under **Admin → API Access**, show/reveal/copy the sync key and list reviewed master mappings received from WASP.
- `PUT /api/v1/wasp-master-sync`: accepts explicitly approved master profile names and exact artist credits, authenticated with `X-Pollen-Sync-Key`; enforces bounded schema and safe input; can record the same joined collaboration credit under multiple masters. Repeated syncs update rather than duplicate a master ID.
- `GET /api/v1/wasp-master-sync`: lists the saved mappings using existing read API authentication.
- Maps are stored in a separate `wasp_master_sync` table within the existing `/download/artist-info/bioscrapper.sqlite3`. This does **not** alter Last.fm source profiles, manually curated PollenForager aliases, collected images, credentials, or existing artist information.
- Branding/version updated to PollenForager v0.1.9b.


---
## v0.1.9 — PollenForager Rebrand & Multi-Source Master Profiles
- Rebrand BioScrapper to PollenForager (UI, application, documentation and GHCR image) while preserving historical data filenames, service name and environment settings.
- Normalize Last.fm URL-encoded Unicode artist names, encoded slash `/`, literal plus `+`, and double-encoded `%252B`. Accept profile URLs and infer the `/+images` gallery automatically.
- Add up to eight admin-approved Last.fm source profiles per master artist, with separate persistent images and metadata and combined, deduplicated public information.
- Allow an administrator to change the public artist display name and register exact WASP artist/collaboration credit aliases without modifying WASP.
- Expose an authenticated read-only future WASP artist merge-map, with explicit `wasp_updated:false` and no automatic assignment of tracks.
- Preserve existing images, credentials, scanner cache, per-source provenance and metadata permanently in the same `/download` mount; identity-specific old images are never deleted during source changes.
- Add Unicode normalization, gallery, alias conflict, API and multi-source cache regression tests. No WASP code changes.

## v0.1.8a — Storage Organization: Artist Information Under /download
- Confirmed prior releases stored all images and artist information under the configured `/download` bind mount, not `/app`.
- Move the SQLite artist information bank from `/download/state/bioscrapper.sqlite3` to `/download/artist-info/bioscrapper.sqlite3` on first startup.
- Atomic, verified SQLite backup migration preserves all data including uncheckpointed WAL commits; never overwrites an existing database.
- Keep original SQLite at the old path as a rollback copy until admin checks the new instance. Credential hashes/API keys remain in `/download/state/credentials.json`.
- Update WebUI storage instructions and YAML comments. No changes to WASP, collectors, gallery, queue, or public APIs.

## v0.1.8 — Verified artist identities, catalogue matching & provider fallback (2026-12-19)

- Add a permanent identity registry to separate musicians sharing a WASP display name without modifying WASP or music files.
- Add fixed-host MusicBrainz, Deezer, Wikipedia and Wikidata provider fallback collectors with verified identities and source attribution; keep Last.fm HTML first where identity-safe.
- Preserve existing cached Last.fm metadata on provider failures; store artist-specific factual metadata and recording catalogue snapshots.
- Record Deezer track ID, ISRC, MusicBrainz artist ID and album/title supporting evidence; automatic assignment only when exact IDs uniquely identify a performer.
- Add admin manual approval and removal of ambiguous track mappings, plus administrator recording lookup and identity selection.
- Save a lightweight WASP public track snapshot during its existing catalogue scan using an on-disk SQLite staging file; incomplete scans never overwrite the prior snapshot.
- Keep manual-priority queue, artist photos, public profiles, credentials, settings, DB volume, and existing API routes unchanged.
- Extend protected API for a later optional WASP integration; WASP itself is not updated.
- All provider calls remain subject to source availability and content restrictions. Tests use offline fixtures; a live Docker trial is still needed.

## v0.1.7 — Public artist profiles, tag browsing & thumbnail-strip gallery

- Public archive artist cards now open a full artist information page rather than immediately opening a single-image viewer.
- Profiles display locally saved biographies, Last.fm listeners/play counts, up to 100 globally ranked popular tracks, artist tags, similar artists, source links and retrieval dates. Missing sections display a nonblocking empty state.
- Photo viewer now has a solid bottom thumbnail strip, large contained image, navigation arrows, keyboard controls and an image counter. The admin viewer is updated too.
- Clicking a tag filters the public scraped-only archive by exact saved tag. Clicking a similar artist opens that artist profile only if a unique exact already-scraped artist match exists.
- Added shareable public hash routes, extended read-only public profile JSON and tag-filtered public listing. Existing API-key-protected WASP API and admin routes remain unchanged.
- Zero migrations, no changes to `/download` mapping, password, collection queue or metadata crawler.
- Existing automated tests plus public profile access and filtering regression tests.

## v0.1.6 — Public Artist Archive, API Documentation & Admin Usernames
- Replace password-only startup with a public artist archive; only saved-image artists are listed, never the full WASP index.
- Provide a read-only public API for thumbnail listing and saved gallery previews; prevent public exposure of admin accounts, WASP connection, and private API credentials.
- Add browsable API documentation with public and protected endpoints, example calls, pagination, gallery links, and cached artist information.
- Add administrator username (defaults to `admin` on old and new installs), editable under Settings after current-password verification.
- Show login as an on-demand top-right modal with username and password; no user registration.
- Collapse username and password change forms until their buttons are clicked. Changing either credential revokes all existing admin sessions.
- Preserve stored password, API key, artist database, images and information cache in the original persistent /download mount.

## v0.1.5a — Last.fm Artist Tags Tile Parser Hotfix
- Fix the HTML scraper for artist `/+tags` pages that render tags as cover-art/image tiles instead of legacy `.tag-list` rows. The v0.1.5 parser only recognized legacy list selectors, leading to "No tags saved yet" despite Last.fm displaying tags.
- Extract canonical tag names from validated Last.fm `/tag/<name>` links, with support for textless image tiles, duplicate tile links, Unicode names, and legacy list counts. Avoid saving unrelated links or placeholder tag results.
- Add regression tests for tile layouts, URL validation, Unicode, persistence, repeat requests and the original list layout.
- No data migration and no change to images, user credentials, prioritized collection queue, information API or the `/download` mount. Existing saved artist records remain intact.
- After deploying, use **Refresh information** on affected artists; only missing tags are automatically fetched on subsequent artist-info requests. Live site scraping must be verified in deployment.

# Changelog

## v0.1.5 — HTML scraper for the permanent Artist Information Bank
- Replace the upstream Last.fm JSON API metadata client with the existing gallery collector's HTML scraping workflow, derived from the user's `lastfm-p-dw.py` approach.
- Fetch public artist biographies, top tracks, tags and similar artists from their respective Last.fm HTML pages with BeautifulSoup. No `LASTFM_API_KEY` required.
- Share safe source access: allowlisted Last.fm pages, robots policy checks, request pacing, bounded HTML response, restricted redirects, refusal handling.
- Keep previously saved metadata, gallery images, identity overrides and manual queue priority unchanged; preserve records on provider/selector failure.
- Update UI settings, documentation, compose YAMLs, package/version markers. BioScrapper's **own read API key** remains in place for future WASP integration.
- Offline automated tests: parser fixtures, cache and identity isolation, queue order, URL validation, robots checks, access refusals and regressions.
- Not yet live-validated against Last.fm HTML or Portainer deployment.


## v0.1.3a — Deployment and asset-cache correction
- Added Compose `pull_policy: always` for explicit redeploys and corrected JS/CSS cache versions.
- Synchronized app version display, FastAPI version and `/health` version to 0.1.3a.
- No database, password, collection, queue, API or storage changes.

## v0.1.3 — Searchable Scraped Artist Gallery
- Scraped Artists replaces the completed-row list with an alphabetically sorted gallery of circular artist images, names, and saved-image counts.
- Search input filters scraped artists by name, with debounce, pagination, and an empty-state message.
- Cover images use signed local media URLs for the current verified artist identity; completed jobs without images get an initials placeholder.
- Existing Scanned/Artists, Overview, connections, credentials, Portainer variables and downloaded images are unchanged.

## v0.1.2 — Completed Artists and Manual-Priority Queue
- Completed Artists tab: searchable list of current-identity artists with saved photos or successful collections, with a View gallery action.
- Overview shows WASP catalogue discovery, current running artist, provider cooldown, and the paginated collection queue.
- Manual Collect images requests jump ahead of all automatic jobs. Most recently manually requested artist runs first; earlier manual requests follow in reverse request order. Requests for already-queued artists are promoted without duplicates.
- The currently running download is never interrupted, avoiding partial image writes; manual jobs are processed at the next safe boundary.
- Manual artist collection now works even when automatic collection is disabled.
- Additive database migration for queue_kind and priority_at; existing `/download/state` credentials and images are preserved.
- Both Portainer and Compose YAML files support `${BIOSCRAPPER_DOWNLOAD_HOST:-/DATA/AppData/bioscrapper/download}`.

## v0.1.1 — Administrator Password Management
- Administrator password change form, backend verification and session invalidation.
