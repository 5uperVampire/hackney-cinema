from __future__ import annotations

import re
from datetime import date
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common import FilmEntry, Showtime, clean_display_title, extract_cert_and_runtime, normalize_time_hhmm

BASE_URL = "https://www.picturehouses.com"
CINEMA_URL = f"{BASE_URL}/cinema/hackney-picturehouse"
API_URL = f"{BASE_URL}/api/scheduled-movies-ajax"


def _scrape_via_api(target_dates: list[date]) -> list[FilmEntry]:
    """Attempt structured JSON extraction via Picturehouse scheduled-movies endpoint."""
    from curl_cffi import requests as cffi_requests

    session = cffi_requests.Session(impersonate="chrome")
    page = session.get(CINEMA_URL, timeout=20)
    if page.status_code != 200:
        raise RuntimeError(f"Cinema page HTTP {page.status_code}")

    html = page.text
    # Dynamically extract cinemaId for Hackney Picturehouse if present
    cid_match = re.search(r'data-cinema-id=["\'](\d{2,4})["\']', html) or re.search(
        r'"cinemaId"\s*:\s*"?(\d{2,4})"?', html
    )
    cinema_id = cid_match.group(1) if cid_match else None
    if not cinema_id:
        # Fallback: look up cinema slug in page
        soup = BeautifulSoup(html, "lxml")
        opt = soup.find("option", string=re.compile("Hackney", re.IGNORECASE))
        if opt and opt.get("value"):
            cinema_id = opt["value"]
    if not cinema_id:
        raise RuntimeError("Could not determine Hackney Picturehouse cinema ID")

    # Fetch CSRF token if present
    csrf_match = re.search(r'name=["\']_token["\']\s+value=["\']([^"\']+)["\']', html) or re.search(
        r'name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html
    )
    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Referer": CINEMA_URL,
        "Accept": "application/json, text/plain, */*",
    }
    if csrf_match:
        headers["X-CSRF-TOKEN"] = csrf_match.group(1)

    target_iso = {d.isoformat() for d in target_dates}
    resp = session.post(API_URL, data={"cinema_id": cinema_id}, headers=headers, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"API HTTP {resp.status_code}")

    payload = resp.json()
    movies = payload.get("movies") or []
    grouped: dict[tuple[str, str], FilmEntry] = {}

    for m in movies:
        title = clean_display_title(m.get("Title") or m.get("title") or "")
        if not title:
            continue
        film_url = urljoin(BASE_URL, m.get("FilmUrl") or m.get("Slug") or "")
        poster = m.get("CinemaImageUrl") or m.get("ImageUrl") or m.get("image") or None
        if poster:
            poster = urljoin(BASE_URL, poster)
        cert = str(m.get("Rating") or m.get("rating") or "").strip()
        runtime = None
        rt_raw = m.get("RunTime") or m.get("runtime")
        if rt_raw:
            try:
                runtime = int(str(rt_raw).strip())
            except ValueError:
                _, runtime = extract_cert_and_runtime(str(rt_raw))

        for s in (m.get("show_times") or m.get("ShowTimes") or []):
            sd = str(s.get("ShowtimeDate") or s.get("date") or "")[:10]
            if sd not in target_iso:
                continue
            hhmm = normalize_time_hhmm(str(s.get("Showtime") or s.get("time") or ""))
            if not hhmm:
                continue
            book_url = urljoin(BASE_URL, s.get("BookingUrl") or s.get("booking_url") or film_url or CINEMA_URL)
            fmt = str(s.get("Format") or s.get("format") or "").strip()
            key = (sd, title.casefold())
            entry = grouped.setdefault(
                key,
                FilmEntry(
                    date=sd,
                    title=title,
                    url=film_url or CINEMA_URL,
                    poster_url=poster,
                    certificate=cert,
                    runtime_mins=runtime,
                ),
            )
            if not any(st.time == hhmm and st.format == fmt for st in entry.showtimes):
                entry.showtimes.append(Showtime(time=hhmm, url=book_url, format=fmt))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    if not entries:
        raise RuntimeError("API returned 0 matching entries")
    return entries


def _scrape_via_playwright(target_dates: list[date]) -> list[FilmEntry]:
    """Fallback: render Hackney Picturehouse page in headless Chromium and capture API/DOM."""
    from playwright.sync_api import sync_playwright

    target_iso = {d.isoformat() for d in target_dates}
    captured_json: list[dict] = []
    grouped: dict[tuple[str, str], FilmEntry] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-GB",
            timezone_id="Europe/London",
        )
        page = context.new_page()

        def on_response(response):
            try:
                u = response.url.lower()
                if any(k in u for k in ("scheduled-movies", "showtimes", "sessions", "movies")):
                    ct = response.headers.get("content-type", "")
                    if "json" in ct and response.status == 200:
                        captured_json.append(response.json())
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(CINEMA_URL, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(2500)

        # Parse intercepted JSON if present
        for blob in captured_json:
            movies = blob.get("movies") if isinstance(blob, dict) else None
            if not isinstance(movies, list):
                continue
            for m in movies:
                title = clean_display_title(m.get("Title") or m.get("title") or "")
                if not title:
                    continue
                poster = m.get("CinemaImageUrl") or m.get("ImageUrl") or m.get("image")
                if poster:
                    poster = urljoin(BASE_URL, poster)
                film_url = urljoin(BASE_URL, m.get("FilmUrl") or CINEMA_URL)
                for s in (m.get("show_times") or m.get("ShowTimes") or []):
                    sd = str(s.get("ShowtimeDate") or s.get("date") or "")[:10]
                    hhmm = normalize_time_hhmm(str(s.get("Showtime") or s.get("time") or ""))
                    if sd in target_iso and hhmm:
                        key = (sd, title.casefold())
                        entry = grouped.setdefault(
                            key, FilmEntry(date=sd, title=title, url=film_url, poster_url=poster)
                        )
                        book_url = urljoin(BASE_URL, s.get("BookingUrl") or film_url)
                        if not any(st.time == hhmm for st in entry.showtimes):
                            entry.showtimes.append(Showtime(time=hhmm, url=book_url))

        # DOM fallback for today/visible cards if API JSON shape changed
        if not grouped:
            today_iso = target_dates[0].isoformat()
            html = page.content()
            soup = BeautifulSoup(html, "lxml")
            for card in soup.select(".movie-item, .film-item, [class*='movie'], article"):
                heading = card.find(["h2", "h3", "h4"])
                if not heading:
                    continue
                title = clean_display_title(heading.get_text(" ", strip=True))
                if not title or len(title) < 2:
                    continue
                img = card.find("img")
                poster = None
                if img:
                    poster = img.get("src") or img.get("data-src")
                    if poster:
                        poster = urljoin(BASE_URL, poster)
                link = card.find("a", href=True)
                film_url = urljoin(BASE_URL, link["href"]) if link else CINEMA_URL
                show_links = card.select("a[href*='book'], a[href*='ticketing'], .showtime, button")
                times = []
                for sl in show_links:
                    hhmm = normalize_time_hhmm(sl.get_text(" ", strip=True))
                    if hhmm:
                        su = urljoin(BASE_URL, sl.get("href", "")) if sl.name == "a" and sl.get("href") else film_url
                        times.append(Showtime(time=hhmm, url=su))
                if times:
                    key = (today_iso, title.casefold())
                    entry = grouped.setdefault(key, FilmEntry(date=today_iso, title=title, url=film_url, poster_url=poster))
                    for st in times:
                        if not any(x.time == st.time for x in entry.showtimes):
                            entry.showtimes.append(st)

        browser.close()

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return entries


def scrape_picturehouse(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape Hackney Picturehouse (Mare Street) via API first, then Playwright."""
    try:
        entries = _scrape_via_api(target_dates)
        print(f"[picturehouse] API found {len(entries)} film-day entries.")
        return entries
    except Exception as api_exc:
        print(f"[picturehouse] API strategy failed ({api_exc}); trying Playwright fallback...")
        entries = _scrape_via_playwright(target_dates)
        print(f"[picturehouse] Playwright found {len(entries)} film-day entries.")
        return entries
