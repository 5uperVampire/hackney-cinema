# Hackney Cinema (8-Day Listings + Android App)

Automatically scrapes **The Castle Cinema**, **Hackney Picturehouse**, **Rio Cinema**, and **Vue Westfield Stratford** every morning at **04:45 Europe/London** (handles GMT and BST automatically), shares poster artwork across cinemas when titles match (e.g. `DUNE: PART 3` ↔ `Dune: Part Three`), publishes an 8-day JSON + poster bundle via **GitHub Pages**, and builds an installable **Android APK** on **GitHub Actions**.

## Folder Layout
- `.github/workflows/scrape.yml` — Daily 04:45 UK scraper workflow (also runnable manually).
- `.github/workflows/build-android.yml` — Builds `HackneyCinema.apk` and attaches it to the `latest` Release.
- `scraper/` — Python scrapers (`castle.py`, `picturehouse.py`, `rio.py`, `vue.py`) + cross-cinema artwork caching (`artwork.py`).
- `docs/` — Published by GitHub Pages (`listings.json` and cached `posters/*.jpg`).
- `android/` — Native Kotlin + Jetpack Compose Android app.

## Customising Cinema Colours
Open `android/app/src/main/java/com/hackneycinema/app/ui/CinemaTheme.kt`, adjust any hex colour, commit & push, and GitHub Actions will rebuild `HackneyCinema.apk` automatically.

## Optional: TMDB Poster Backup
If a Vue-only or niche release has no usable artwork on any cinema site, you can add a free TMDB API key under **Settings → Secrets and variables → Actions → New repository secret** named `TMDB_API_KEY`. The scraper uses it only as a last-resort backup.
