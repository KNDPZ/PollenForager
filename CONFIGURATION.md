# PollenForager v0.1.10 — Configuration

This service was previously named BioScrapper. The application and GHCR image are now **PollenForager**; existing persistent files, environment variables, local container service name and port stay compatible.

## Portainer

The included `PORTAINER-STACK.yml` and `docker-compose.yml` use:

```yaml
image: ghcr.io/kndpz/pollenforager:latest
ports:
  - "8787:8787"
volumes:
  - ${BIOSCRAPPER_DOWNLOAD_HOST:-/DATA/AppData/bioscrapper/download}:/download
```

For your existing installation, **keep `BIOSCRAPPER_DOWNLOAD_HOST` unchanged**. On ZimaOS, an example is `/media/250/BioScrapper`. This is a compatibility variable name, not a new folder requirement. The new code reads `/download/artist-info/bioscrapper.sqlite3` and `/download/state/credentials.json`; it will not create a replacement empty database because the app was renamed. If the old v0.1.8 database remains at `/download/state/bioscrapper.sqlite3`, the existing v0.1.8a SQLite migration still handles it.

`POLLENFORAGER_PUBLIC_BASE_URL` optionally replaces `BIOSCRAPPER_PUBLIC_BASE_URL` for signed public image links (the legacy name still works). Both must be a reachable HTTPS origin if the service is exposed through HTTPS. The source does not automatically provision TLS certificates or reverse proxies.

## Master profiles

Go to **Admin → Artists → select artist → Master artist profile**. Enter a display name, primary Last.fm profile URL, up to seven additional profile URLs (one URL per line), and optionally up to 50 exact WASP artist-name / album-credit aliases. This operation is admin-only and enqueues a manual priority collection.

Example URLs:

```text
https://www.last.fm/music/%2Ba
https://www.last.fm/music/%252B%CE%B1%2F%E3%81%82%E3%82%8B%E3%81%B5%E3%81%81%E3%81%8D%E3%82%85%E3%82%93%E3%80%82
```

Links are normalized to canonical `https://www.last.fm/music/<encoded>` and gallery routes `.../+images`; unsafe URLs, unexpected hosts, query parameters and invalid path traversals are rejected. The collector respects robots policies, rate limits and access refusals. No upstream Last.fm API key is required.

The artist's WASP display credit and stable ID remain untouched. An alias expresses *manual grouping intent* for the future WASP update, not verified identity evidence. To separate distinct musicians with identical names, continue using the identity registry with MusicBrainz/Deezer identifiers.

## Authenticated read API

Use `X-API-Key` from **API Access** on trusted WASP server-side requests. The master endpoint and collection jobs require an administrator bearer session. Public `/api/public/...` endpoints show only artists with saved current-source photos, not the full WASP catalogue or aliases. `GET /api/v1/artist-merge-map` exposes approved master/alias hints to authenticated readers, but does not mutate WASP.

## Docker safety

Keep one service instance attached to `/download`, preserve existing credentials and image files, and avoid `docker volume prune`. The shipped compose service name remains `bioscrapper` to avoid creating a second side-by-side container during an upgrade, although the image and WebUI are PollenForager. The Docker image layer is separate from the persistent `/download` storage.

## WASP demand, chart and telemetry priorities (v0.1.10)

In Admin → Connections & Settings, the **Prioritize in-demand songs, top charts and telemetry artists** checkbox is enabled by default. Uncheck it to stop priority polling and clear priority ranks from queued automatic jobs; it does not remove stored metadata or any artist. The **Refresh priorities** button in Overview runs an on-demand signal refresh without resetting the full WASP catalog scan.

`PRIORITY_POLL_SECONDS` controls the interval (default 600s, minimum 300s). PollenForager uses its configured WASP server origin and these fixed read-only paths: `/api/requests`, `/api/radio/top`, and `/api/telemetry?period=month&scope=hive`. Native chart play counts come from the normal revision-aware `/api/tracks` scan. All priority signals live in the existing `/download/artist-info/bioscrapper.sqlite3` database; no API key, new mount, or manual database migration is needed.
