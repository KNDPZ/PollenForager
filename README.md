# PollenForager v0.1.10 — Smart WASP Priorities & Collection Recovery

The **current release is v0.1.10**, based on v0.1.9b. It prioritizes demand, local top-listened charts, public radio-top songs and 30-day HIVE telemetry after manual/on-demand requests, while keeping ordinary scans alive. HTTP 429 and transient provider outages get scheduled retries rather than permanently blocking the queue; unsafe redirects no longer pause unrelated jobs. All state remains on `/download`.

**Upgrade from v0.1.9b:** extract `PollenForager-v0.1.10-UPDATE-GITHUB-ROOT-READY.zip` into the existing repository root, commit/push via GitHub or GitHub Desktop and pull/redeploy the newly built image in Portainer. See [GitHub upload instructions](GITHUB-UPLOAD-INSTRUCTIONS-v0.1.10.md) and [release notes](RELEASE-NOTES-v0.1.10.md). Do not reset the database or delete volumes. `GET /health` reports `0.1.10`.

**New settings:** enable/disable public WASP trend priority under **Connections & Settings** (on by default); optional `PRIORITY_POLL_SECONDS=600`, minimum 300. Saving the checkbox does **not** trigger a full music rescan. The original v0.1.9 instructions below are retained for historical reference.

---

# PollenForager v0.1.9 — Multi-Profile Artist Information Bank

**Source:** https://github.com/KNDPZ/PollenForager

PollenForager (formerly BioScrapper) is an independent Docker artist-information and image bank for WASP. It collects approved Last.fm public HTML pages, saves photos and metadata under the mounted `/download` directory, and provides a public saved-artist archive plus a protected read API. It does not change or need a rebuilt WASP server.

## What's new in v0.1.9

- Rebranded the public website, dashboard, application metadata, documentation and Docker image to **PollenForager**.
- **Manual master artist name:** change a PollenForager artist's public display name without rewriting the original WASP artist credit or internal ID.
- **Multiple Last.fm sources:** save up to eight explicitly approved Last.fm artist-page or `+images` URLs under one master artist. Collect up to 50 gallery images **per source**, with per-source saved biographies, tracks, tags and similar artists. The combined profile deduplicates tracks/tags/similar artists while preserving source attribution and original biographies.
- **Unicode/URL correction:** accepts raw Japanese or other Unicode artist names, encoded slashes (`%2F`), literal plus signs (`%2B`), and accidental double-encoded plus signs (`%252B`) in Last.fm links. Converts valid artist/section URLs into canonical artist and gallery URLs before collection.
- **WASP alias preparation:** add exact artist-credit strings such as `Sabaton & Tina Guo` under the master. A protected `GET /api/v1/artist-merge-map` exposes administrator-approved mappings for a **future WASP release**. Alias strings do not prove musical identity; no WASP song, album, playlist, MP3 or profile is changed by this PollenForager update.
- Existing singular artists, previously collected images, manual biographies, identity registry, catalogue, API key, administrator account, queue priority, and artist-information database remain intact.

## Install with GitHub + Portainer (no PowerShell)

1. **Back up** the existing host directory mounted as `/download` (including `images`, `artist-info`, and `state`).
2. Extract the **PollenForager-v0.1.9-FULL-GITHUB-ROOT-READY.zip** and upload its contents to the root of `KNDPZ/PollenForager`, preserving folder paths including `.github/workflows`. Do **not** upload the ZIP as a single repository file.
3. Commit on `main`. Confirm **Actions → Test and publish PollenForager image** passes; the workflow builds `ghcr.io/kndpz/pollenforager:latest`. If this GHCR package is private, make it public or configure Portainer registry credentials.
4. In your existing Portainer stack, update the **image field** to `ghcr.io/kndpz/pollenforager:latest` (or use the included updated compose YAML). Keep the **existing** stack service/container name, host port `8787` and `/download` bind mount. **Do not remove, prune or recreate the volume.**
5. Re-pull the image and redeploy. Open `http://HOST:8787/health` and verify `"app":"PollenForager","version":"0.1.9"`. Hard-refresh the WebUI.
6. Log in using your **existing** username/password. Open **Artists → select an artist → Master artist profile**. Choose the display name, add a primary Last.fm URL, additional Last.fm URLs (one per line), optional WASP alias names (one per line), and click **Save master profile & source links**.
7. The manual queue collects each chosen profile's missing images/metadata. Existing cached records remain until manually deleted. You can view the merged gallery and profile on the public website. Check `Overview` for blocked/failed sources.

**Data continuity:** The data directory stays `/download`; the actual SQLite database remains `/download/artist-info/bioscrapper.sqlite3`, preserving all existing IDs and foreign-key relationships. The historical `bioscrapper.sqlite3` filename and old `BIOSCRAPPER_*` environment variables remain accepted intentionally, to avoid losing data or breaking existing Portainer configurations. The brand and new Docker image name are PollenForager. The old `/download/state/bioscrapper.sqlite3` is an optional rollback copy from pre-v0.1.8a installations.

**Container compatibility:** The stack YAML keeps the legacy `bioscrapper` service/container name for in-place upgrades and existing internal Docker DNS references. The published image and WebUI are renamed. You can choose a new container/stack name later as a separate deployment operation, but must avoid running both containers on port 8787 with the same SQLite directory.

## How master profiles work

For a real musician known as both `+a` and `+α/あるふぁきゅん。`, select the original WASP artist in the admin **Artists** list. Set the master display name, and register both Last.fm pages (including the Japanese link). Each Last.fm source is fetched independently, with its own saved source key. PollenForager merges unique tags, related artists, globally ranked tracks and gallery images **for display**. The primary biography remains authoritative; optional secondary biographies appear separately and can be expanded.

You may also type exact WASP artist/album-credit strings in **WASP artist/album-credit names to group**. These links are explicit administrative grouping proposals and are **not automatically applied to WASP**. An administrator should review collaborations and ambiguous same-name performers; do not link two unrelated artists merely because their names or tags match. The existing MusicBrainz/Deezer real-artist identity registry remains available independently.

## API / compatibility

| Route | Access | Purpose |
|---|---|---|
| `GET /api/public/artists` | Public | Saved-image artists only, searchable and tag-filtered |
| `GET /api/public/artists/{id}` | Public | Combined saved photos, biography, tracks, tags and similar artists |
| `GET /api/v1/artists/{id}` | `X-API-Key` | Stable artist ID, original WASP credit, display name, approved source URLs, name aliases |
| `GET /api/v1/artists/{id}/gallery` | `X-API-Key` | Signed photo URLs from all active approved sources |
| `GET /api/v1/artists/{id}/information?enqueue=false` | `X-API-Key` | Merged cached information with per-source provenance |
| `GET /api/v1/artist-merge-map` | `X-API-Key` | Approved master/alias hints **for a future WASP update** |
| `PUT /api/admin/artists/{id}/master-profile` | Administrator | Set manual name, profile links, and exact WASP aliases |

The original authenticated APIs, image link signatures, login, WASP scan, queue and recording identification remain available. No Last.fm API key is required. Remote Last.fm HTML access remains subject to provider availability and robots/HTTP restrictions.

## Storage

```
/download/
├── images/                   locally saved photos (existing artist IDs)
├── artist-info/
│   └── bioscrapper.sqlite3  metadata + source links + alias mappings
├── albums/
└── state/
    ├── credentials.json     existing administrator and read API credentials
    └── ...                  transient work and optional old DB backup
```

For ZimaOS, continue pointing `BIOSCRAPPER_DOWNLOAD_HOST` at your current physical host folder, e.g. `/media/250/BioScrapper`. The application **does not** move artist downloads onto the boot drive when this bind mount is correct. Do not change the existing host mount just to change the app name.

## Validation and limitations

Tests exercise migrations, legacy APIs, Unicode normalization, multi-source metadata/image saving, public profiles, alias conflict rejection, and the read-only future WASP mapping contract. Live Last.fm responses and Portainer/GHCR deployment must still be verified by the operator. No WASP code changed.


## v0.1.9b companion: WASP master mapping synchronization

Use the separately scoped write-sync key under Admin → API Access when enabling optional master-credit synchronization from WASP. It stores reviewed artist-credit mappings; no music, galleries, or original PollenForager artist sources are automatically changed. See RELEASE-NOTES-v0.1.9b.md.
