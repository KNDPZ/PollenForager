# PollenForager v0.1.9b — WASP Master Mapping Synchronization

**Upgrade baseline:** PollenForager v0.1.9. **Companion:** WASP v18.9.7b.

## New

- Introduces a separately authorized, **write-scoped synchronization key**, created once and persisted in `/download/state/credentials.json` without changing the existing administrator password, read key or signing key.
- Under **Admin → API Access**, show/reveal/copy the sync key and list reviewed master mappings received from WASP.
- `PUT /api/v1/wasp-master-sync`: accepts explicitly approved master profile names and exact artist credits, authenticated with `X-Pollen-Sync-Key`; enforces bounded schema and safe input; can record the same joined collaboration credit under multiple masters. Repeated syncs update rather than duplicate a master ID.
- `GET /api/v1/wasp-master-sync`: lists the saved mappings using existing read API authentication.
- Maps are stored in a separate `wasp_master_sync` table within the existing `/download/artist-info/bioscrapper.sqlite3`. This does **not** alter Last.fm source profiles, manually curated PollenForager aliases, collected images, credentials, or existing artist information.
- Branding/version updated to PollenForager v0.1.9b.

## Security

The ordinary PollenForager read API key cannot perform write synchronization. Only the dedicated sync key can. Keep both keys private; use HTTPS or a private network for any remote integration. Writes must be deliberately triggered by a WASP administrator.

## Current scope

The synchronization **imports master mapping metadata**, not audio or artist photos. PollenForager's public artist profile pages still use their native scraped artist records. To attach more Last.fm galleries, link the required source profiles in PollenForager's existing master editor. This release does not automatically reparent gallery files.

## Tests

- **63/63** automated tests passed, including authorization, multiple-master collaboration mappings and storage isolation.
- Python compile and browser JavaScript syntax checks passed.
- Live ZimaOS/Portainer deployment and remote Last.fm access not tested.

## Deploy

Extract the full or update ZIP, upload the contents to `KNDPZ/PollenForager`, build/publish `ghcr.io/kndpz/pollenforager:latest`, and re-pull/redeploy in Portainer. Keep the **existing service name, `/download` mount and `BIOSCRAPPER_DOWNLOAD_HOST`** unchanged; do not reset data volumes. The database creates the small new table on startup.

**Release title:** `PollenForager v0.1.9b — WASP Master Mapping Synchronization`
