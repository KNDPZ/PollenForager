# PollenForager v0.1.9 — Deployment verification

1. Back up `/download` on the actual host disk and verify the bind mount has not changed.
2. Confirm GitHub Actions publishes `ghcr.io/kndpz/pollenforager:latest` and Portainer pulls this **new** image.
3. `GET /health` returns `{"status":"ok","app":"PollenForager","version":"0.1.9"}`.
4. The public site, login, artist image viewer and API docs use the PollenForager name.
5. Your prior admin username/password and WASP read API key still work. The database remains `/download/artist-info/bioscrapper.sqlite3`.
6. In Artists, select an original WASP artist; existing pictures and bio remain present.
7. Enter a manual public display name, two Last.fm pages, and one or more exact WASP artist/album-credit names; save.
8. Confirm the newly linked Unicode URL is normalized, for example `%252B...%2F...` becomes `%2B...%2F...`.
9. The queue attempts each approved source. If HTTP restrictions block a source, the other saved information remains available.
10. Open the public artist profile. It should show images from all selected sources and combined tags/tracks/similar artists, with secondary biographies available to expand.
11. The private API `/api/v1/artists/{id}` shows `lastfm_profiles` and `wasp_aliases`; the private `/api/v1/artist-merge-map` is denied without a read API key.
12. Confirm `GET /api/public/artists` does **not** expose unscripted WASP artists or private aliases, and unrelated old-identity photos are not shown after changing an artist's source.
13. Confirm the existing WASP site, playback, playlists and artist grouping are **unchanged**. Alias registration only prepares a future WASP code update.
14. Do not run two PollenForager/BioScrapper containers against the same SQLite volume.
15. Browser hard-refresh to receive v0.1.9 JS/CSS assets.

Validation scope: Python/HTTP regression tests and JavaScript syntax tests in the authoring environment; live GHCR/Portainer deployment and external Last.fm requests require verification after release.
