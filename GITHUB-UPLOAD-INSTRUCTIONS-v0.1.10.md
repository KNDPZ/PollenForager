# Upload PollenForager v0.1.10 to GitHub — no PowerShell

**Target:** https://github.com/KNDPZ/PollenForager

**Recommended ZIP:** `PollenForager-v0.1.10-UPDATE-GITHUB-ROOT-READY.zip` if and only if your repository is currently **PollenForager v0.1.9b**. The full ZIP is available for a complete source snapshot or comparison. Do not use the patch blindly if the GitHub branch has been modified since v0.1.9b.

1. **Back up** the existing Portainer `/download` host folder (including `/download/artist-info`, `/download/state`, `/download/images`), and record the currently deployed image digest. This update is additive and preserves existing data, but take a rollback copy before upgrading.
2. Open the ZIP with Windows File Explorer **Extract All**. No shell or PowerShell commands are needed.
3. Open your `KNDPZ/PollenForager` GitHub repository and place the extracted files at their **matching paths**, preserving directories such as `app/`, `app/static/`, `tests/`, `.github/`, and top-level documentation. The easiest multi-file method is to use GitHub Desktop and copy the extracted contents into the local repository, review the changed files, and **Commit and Push**. GitHub's web **Add file → Upload files** also works if directory paths are preserved. **Do not upload the ZIP itself as a source file**.
4. Push/commit to the branch configured for deployments (the included workflow is triggered on `main`). Under **GitHub → Actions**, wait for `Test and publish PollenForager image` to complete successfully. It publishes the new `ghcr.io/kndpz/pollenforager:latest` container.
5. In **Portainer**, select the existing BioScrapper/PollenForager stack. Pull the updated image and redeploy the existing stack without removing its mounted volume. **Do not delete containers' data volumes or use `down -v`.** Verify you are running the newly published image, not the cached earlier digest.
6. Open `http://YOUR-POLLEN-HOST:8787/health`. It should return JSON with `"app":"PollenForager"` and `"version":"0.1.10"`. Hard-refresh the browser (Ctrl+Shift+R), log in, and open **Overview**.
7. Check that `WASP connected` appears, then select **Refresh priorities**. Your queue should display the updated priorities where WASP has chart, telemetry and active-request signals. In **Connections & Settings**, check that the new **Prioritize in-demand songs, top charts and telemetry artists** option is enabled. Manual requests still come before all automatic priorities.
8. Confirm existing scanned artists, images, source profiles, account credentials and WASP links remain intact. The new signal snapshot and job columns are created automatically in the same `/download/artist-info/bioscrapper.sqlite3` database.

**If there are no demand/chart/telemetry matches:** the priority card can be empty until the next successful WASP signal refresh; normal collection continues. A failed priority-source response should show an error, not interrupt basic collection. **If all upstream providers are rate-limited, respect their cooldowns** instead of forcing retries.

**WASP compatibility:** public `/api/requests`, `/api/radio/top`, `/api/telemetry?period=month&scope=hive`, `/api/version`, and `/api/catalog-version` endpoints are read-only and were verified in the saved WASP v18.10.2 source. No WASP code changes or secret keys are required. For older WASP releases, missing endpoints will show a priority warning, while the baseline artist scanner still functions.

**Release notes:** see `RELEASE-NOTES-v0.1.10.md`.
