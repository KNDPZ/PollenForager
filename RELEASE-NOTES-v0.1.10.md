# PollenForager v0.1.10 — Smart WASP Priorities & Self-Recovering Collection

**Upgrade baseline:** PollenForager v0.1.9b. **Checked companion source:** WASP v18.10.2.

## New: collect the artists listeners actually want

PollenForager now prioritizes already-known artists and, where applicable, newly requested artists using these *public, read-only* WASP signals:

1. **Manual admin collections** remain first, most recent manual requests first.
2. **On-demand WASP artist-information requests** remain next.
3. **Active requests for songs, artists and albums** — artists whose songs are requested get priority; the request can arrive before that artist exists in the music catalogue.
4. **WASP top charts** — the local most-listened track-play counts captured during the existing catalogue scan, plus the public `/api/radio/top` top 100 songs.
5. **WASP telemetry rankings** — `topArtists`, artist credits from `topTracks` and `topAlbums` in the public 30-day HIVE telemetry summary.
6. **Ordinary automatic collection**, in its original order.

These are dynamic **queue priorities**, not artificial play-count additions. WASP's original statistics, users, playlist entries and streaming behavior are unchanged. Signal refresh does **not** require a repeated full `/api/tracks` download; it polls three small fixed, read-only endpoints at most every 10 minutes by default. The existing 6-hour WASP discovery and revision-aware cache are retained. Priority signals are matched to the existing artist-name index. Up to 10 new **request-only** artist records can be created per refresh, with `wasp_count=0`, for artists whose music has been requested but not yet catalogued; there is no automated identity merge.

The selected artists are queued only if they still lack images or saved metadata, with a limit of 15 new priority jobs per refresh, a six-hour recent-attempt guard, and existing-job deduplication. PollenForager continues using cached Last.fm information, never deleting it as rankings change.

## Reliability improvements

- **Outside-allowlist gallery redirects:** flag the specific job as failed and preserve its error, without treating it as a provider-wide rate limit. Unsafe redirects remain blocked (no arbitrary-host redirects).
- **429 rate limits:** respect bounded `Retry-After` when provided, persist an upstream cooldown and a per-job `retry_at`, and automatically retry up to five attempts. Never bypass upstream rate limits.
- **Transient provider 502/503/504 or network failures:** defer with bounded exponential backoff, rather than permanently losing the job after one failure. Other eligible work can continue when no provider-wide pause applies.
- **403 and robots restrictions:** remain blocked and honor a provider cooldown; the crawler does not try to circumvent access restrictions.
- **During external provider cooldowns:** WASP catalogue discovery and the public priority-signal refresh can still run; queued jobs are preserved.
- **Crash/restart:** `retry_at` and the global cooldown are persisted under the mounted `/download` database/state. Previously running jobs are recovered by the existing startup logic.

## Dashboard & settings

- New **WASP priority collection** overview card lists demand, chart and telemetry signals and the next queued prioritized artists.
- Queue rows show **Song in demand**, **WASP most listened**, **WASP chart**, or **WASP telemetry** rather than only “Automatic.”
- Queue totals show deferred jobs; their next retry time is displayed.
- **Connections & Settings:** opt-out checkbox for WASP trend priorities (enabled by default). Changing it no longer forces a full catalog rescan. The existing **Scan WASP now** button remains available for explicit discovery.
- **Refresh priorities** refreshes public WASP rankings without modifying WASP's APIs.
- Cache-busted UI assets, the `/health` endpoint and FastAPI version report `0.1.10`.

## Persistence, security and compatibility

- Small additive SQLite migration: `wasp_priority_signals`, plus `trend_priority`, `trend_reason` and `retry_at` columns on existing `jobs`.
- Stored in `/download/artist-info/bioscrapper.sqlite3` alongside the existing artist information. Credentials remain in `/download/state`. The existing `/download/images` and all manual source profiles, identity mappings, master-sync keys, account settings and existing queues are preserved.
- All upstream paths are hard-coded **on the already verified configured WASP origin**; no arbitrary URLs, stream sources, or listener-identifying telemetry are imported. No extra secrets or WASP code update are required.
- Compatible with the tested WASP v18.10.2 public endpoints. If a WASP endpoint is unavailable, previously captured signals are used for up to 24 hours (native catalog-chart snapshots persist until the next successful catalog scan). Other successful sources are still refreshed.
- Rate limits and robots decisions are respected. The collector can still legitimately idle when every permitted provider is paused and no safe local work is available.

## Tests

- **74/74 automated Python tests passed**, including seven original release test areas and new tests for signal selection, active requests, local charts, priority order, persistent rate-limit deferrals, failure isolation, unauthorized refreshes, and settings migration.
- Python bytecode compilation and Node JavaScript syntax checks passed.
- No live last.fm, ZimaOS, WASP server, Portainer, or GitHub deployment test was run here.

## Deployment

Use **PollenForager-v0.1.10-UPDATE-GITHUB-ROOT-READY.zip** only when the GitHub source is v0.1.9b. Extract it and replace the matching files at the repository root using GitHub's web uploader or GitHub Desktop. This is **not** a PowerShell installer. The full ZIP is a complete source backup / clean-source option. Commit to `main`; the existing GitHub Actions workflow tests and publishes `ghcr.io/kndpz/pollenforager:latest`. Then re-pull that *newly built* image and redeploy the **existing** Portainer stack, preserving the `BIOSCRAPPER_DOWNLOAD_HOST:/download` mount and volumes. A container restart without a new image does not install the update.

Verify `/health` says `0.1.10`; in Overview select **Refresh priorities** and check that prioritization badges appear. Keep your existing ports, admin credentials and WASP connection; no full music scan, WASP deployment, database reset, or PowerShell step is required.

**Suggested GitHub release title:** `PollenForager v0.1.10 — Smart WASP Priorities & Self-Recovering Collection`
