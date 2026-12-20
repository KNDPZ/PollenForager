# PollenForager v0.1.9 — Rebrand, Multi-Source Artist Profiles & Unicode Last.fm URLs

PollenForager is the new name for BioScrapper. This release enables administrators to combine information from multiple approved Last.fm profiles into one curated artist record and prepare exact name aliases for a future WASP merge update.

## Added
- PollenForager branding across the public site, dashboard, service metadata, API documentation and GHCR image.
- Master artist display name, separate from the original WASP credit and original stable artist ID.
- Up to eight manually approved Last.fm artist URLs per master, each with its own saved image and metadata provenance.
- Unicode-safe artist/profile/gallery URL normalization, including Japanese characters, encoded `/` and `+`, and double-encoded `%252B` links.
- Combined gallery and cached information from multiple Last.fm profiles: popular tracks, tags and similar artists deduplicated; secondary biographies retained and visible separately.
- Exact WASP artist/album-credit alias editor; authenticated, read-only `GET /api/v1/artist-merge-map` contract for a future WASP update.
- New regression tests for URL security, Unicode normalization, source preservation, name grouping, and multiple-provider cache behavior.

## Preserved
- Full original WASP artist catalogue, playback, playlist contents, and MP3 files. No WASP repository or deployed server changes.
- PollenForager administrator username/password, read API key, saved images, MusicBrainz/Deezer identity registry, queue priority, and earlier Last.fm metadata.
- Persistent `/download` storage and original SQLite filename (`/download/artist-info/bioscrapper.sqlite3`), old Portainer `BIOSCRAPPER_DOWNLOAD_HOST` setting and existing service name (upgrade compatibility).
- Source access safeguards, Last.fm HTML scraping without a Last.fm API key, per-section cache retention, and provider fallbacks.

## Important limitations
- WASP track grouping does **not** change in v0.1.9. Exact name aliases are an administrator-approved proposal exposed via a protected read-only API for a later, separately coded WASP update. They do not automatically verify artist identity or merge tracks.
- Links must be accessible public Last.fm artist pages; HTTP/robots/rate-limit denials are still respected. The collector does not bypass restrictions.
- Changing an artist's approved source list hides older unrelated-source photos from the current profile but keeps the files on disk for rollback. Approved source photos remain subject to the configured storage limit.

## Tests
- 62 Python and HTTP tests passed, including 5 new master/alias and Unicode tests.
- Python compilation and JavaScript syntax checks passed.
- Live Last.fm HTML fetching, GitHub Actions/GHCR publication, actual Portainer deployment and visual interaction in a production browser were not performed in the authoring environment.

## Deployment (GitHub / Portainer, no PowerShell)
1. Back up the existing mounted `/download` host folder.
2. Extract `PollenForager-v0.1.9-FULL-GITHUB-ROOT-READY.zip` and upload its contents to the root of [KNDPZ/PollenForager](https://github.com/KNDPZ/PollenForager). Preserve directories and hidden `.github/workflows`.
3. Commit on `main`, then verify Actions tests and image publication.
4. In your existing Portainer stack, change the image to `ghcr.io/kndpz/pollenforager:latest` (or apply the included updated compose files). Keep your service/container name, TCP port 8787 and `/download` bind mount unchanged. Re-pull and redeploy.
5. Verify `/health` shows PollenForager v0.1.9; hard-refresh the browser, log in with the existing credentials and test a master profile.

**Compatibility:** Based on BioScrapper v0.1.8a source with the additive v0.1.8a storage migration retained. The new `ghcr.io/kndpz/pollenforager:latest` GHCR package may need to be made public or configured with registry credentials.
