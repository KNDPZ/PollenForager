# Upload PollenForager v0.1.9 directly to GitHub

Recommended: **FULL-GITHUB-ROOT-READY ZIP**. Your `KNDPZ/PollenForager` repository's visible README previously described v0.1.8, so the full source is safer than an incremental patch if you have not applied v0.1.8a yet.

1. Back up `/media/250/BioScrapper` or whatever host folder your current Portainer `BIOSCRAPPER_DOWNLOAD_HOST` points to. **Do not rename or remove that folder** as part of the application rename.
2. Extract the full ZIP; upload its files into `KNDPZ/PollenForager` using the same relative paths. For directories such as `app/static`, `app`, `tests`, and `.github/workflows`, preserve their paths. Do not upload the ZIP itself as a single GitHub file.
3. Commit to `main`, verify the Actions workflow, and make the new GHCR `pollenforager` package publicly pullable (or authenticate Portainer).
4. Edit the existing Portainer BioScrapper stack image to `ghcr.io/kndpz/pollenforager:latest`. **Keep** current bind mounts, stack name, service/container name, port, data, and credentials. Pull/redeploy.
5. Confirm `/health` returns `"app":"PollenForager","version":"0.1.9"`. Hard refresh the browser.
6. In Artists, open your intended master, fill the profile display name, multiple Last.fm URLs and optional alias lines, and save. Watch the priority queue; check combined photos and information.

The update-only ZIP is intended **only** for a repo whose source exactly matches the supplied v0.1.8a full source baseline. It does not include unchanged source files; use the full ZIP when uncertain.

No PowerShell commands or scripts are required. This package does not update WASP or reassign its tracks.
