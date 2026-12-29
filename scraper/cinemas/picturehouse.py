from __future__ import annotations

import json
import re
from datetime import date
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common import (
    FilmEntry,
    Showtime,
    clean_display_title,
    extract_cert_and_runtime,
    normalize_time_hhmm,
    parse_flexible_date,
)

BASE_URL = "https://www.picturehouses.com"
CINEMA_URL = f"{BASE_URL}/cinema/hackney-picturehouse"
API_URL = f"{BASE_URL}/api/scheduled-movies-ajax"
DEFAULT_CINEMA_ID = "010"


def _extract_cinema_id(html: str) -> str:
    patterns = [
        r"CINEMA_ID\s*=\s*['\"](\d{2,4})['\"]",
        r'data-cinema-id=["\'](\d{2,4})["\']',
        r'"cinemaId"\s*:\s*"?(\d{2,4})"?',
        r"/movie-details/(\d{3})/HO\d+",
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m and m.group(1) != "000":
            return m.group(1).zfill(3)
    return DEFAULT_CINEMA_ID


def _extract_poster_candidates(movie: dict, film_id: str) -> list[str]:
    urls: list[str] = []
    if film_id and film_id.startswith("HO"):
        urls.append(f"https://ph-digital-cdn.app.vista.co/media/entity/get/FilmPosterGraphic/{film_id}?allowPlaceHolder=false&width=480")
    for key in ("PosterUrl", "poster_url", "CinemaImageUrl", "ImageUrl", "image_url", "image", "Thumbnail"):
        val = movie.get(key)
        if isinstance(val, str) and val.strip():
            full = urljoin(BASE_URL, val.strip())
            if full not in urls and "icon-no-image" not in full.lower():
                urls.append(full)
    if film_id and film_id.startswith("HO"):
        fallback = f"https://ph-digital-cdn.app.vista.co/media/entity/get/FilmTitleGraphic/{film_id}?allowPlaceHolder=false&width=640&height=360"
        if fallback not in urls:
            urls.append(fallback)
    return urls


def _try_parse_json(raw_text: str) -> Optional[object]:
    if not raw_text:
        return None
    stripped = raw_text.lstrip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _parse_movies_payload(payload: object, cinema_id: str, target_dates: list[date]) -> list[FilmEntry]:
    target_iso = {d.isoformat() for d in target_dates}
    cid_norm = str(cinema_id).zfill(3)

    if isinstance(payload, dict):
        movies = payload.get("movies") or payload.get("Movies") or payload.get("data") or []
    elif isinstance(payload, list):
        movies = payload
    else:
        return []

    if not isinstance(movies, list) or not movies:
        return []

    if isinstance(movies[0], dict):
        sample_st = movies[0].get("show_times") or movies[0].get("ShowTimes") or movies[0].get("showtimes") or []
        print(f"[picturehouse] payload has {len(movies)} movies; movie keys={list(movies[0].keys())[:15]}")
        if isinstance(sample_st, list) and sample_st and isinstance(sample_st[0], dict):
            print(f"[picturehouse] sample showtime keys={list(sample_st[0].keys())[:15]}")

    grouped: dict[tuple[str, str], FilmEntry] = {}

    for m in movies:
        if not isinstance(m, dict):
            continue
        title = clean_display_title(str(m.get("Title") or m.get("title") or m.get("FilmTitle") or ""))
        if not title:
            continue
        film_id = str(m.get("ScheduledFilmId") or m.get("FilmId") or m.get("HO_code") or "").strip()
        slug = str(m.get("Slug") or m.get("slug") or "").strip()
        raw_url = str(m.get("FilmUrl") or m.get("film_url") or m.get("url") or "").strip()
        if raw_url:
            film_url = urljoin(BASE_URL, raw_url)
        elif film_id:
            film_url = f"{BASE_URL}/movie-details/{cid_norm}/{film_id}/{slug}".rstrip("/")
        else:
            film_url = CINEMA_URL

        poster_candidates = _extract_poster_candidates(m, film_id)
        cert = str(m.get("Rating") or m.get("rating") or m.get("Certificate") or "").strip()
        runtime = None
        rt_raw = m.get("RunTime") or m.get("runtime") or m.get("LengthInMinutes")
        if rt_raw:
            try:
                val = int(str(rt_raw).strip())
                if 30 <= val <= 400:
                    runtime = val
            except ValueError:
                _, runtime = extract_cert_and_runtime(str(rt_raw))

        show_list = m.get("show_times") or m.get("ShowTimes") or m.get("showtimes") or []
        if not isinstance(show_list, list):
            continue

        for s in show_list:
            if not isinstance(s, dict):
                continue
            st_cid = s.get("CinemaId") or s.get("cinema_id") or s.get("cinemaId")
            if st_cid is not None and str(st_cid).strip() != "":
                if str(st_cid).strip().zfill(3) != cid_norm:
                    continue

            d_obj = None
            for dk in ("ShowtimeDate", "ShowDate", "Date", "date", "show_date", "BusinessDate", "Showtime", "show_time"):
                val = s.get(dk)
                if val:
                    d_obj = parse_flexible_date(str(val), target_dates)
                    if d_obj:
                        break
            if not d_obj:
                continue
            d_iso = d_obj.isoformat()
            if d_iso not in target_iso:
                continue

            hhmm = None
            for tk in ("ShowtimeTime", "ShowTime", "Time", "time", "DisplayTime", "Showtime", "show_time", "StartTime"):
                val = s.get(tk)
                if val:
                    hhmm = normalize_time_hhmm(str(val))
                    if hhmm:
                        break
            if not hhmm:
                continue

            session_id = str(s.get("SessionId") or s.get("session_id") or s.get("id") or "").strip()
            raw_book = str(s.get("BookingUrl") or s.get("booking_url") or s.get("Url") or "").strip()
            if raw_book:
                book_url = urljoin(BASE_URL, raw_book)
            elif session_id:
                book_url = f"https://web.picturehouses.com/order/showtimes/{cid_norm}-{session_id}/seats"
            else:
                book_url = film_url

            tags: list[str] = []
            if str(s.get("SoldOut") or s.get("is_sold_out") or "").lower() in ("true", "1"):
                tags.append("Sold out")
            fmt_raw = str(s.get("Format") or s.get("format") or s.get("Attribute") or "").strip()
            if fmt_raw and len(fmt_raw) <= 10:
                tags.append(fmt_raw)
            fmt = " · ".join(tags)

            key = (d_iso, film_id or title.casefold())
            entry = grouped.setdefault(
                key,
                FilmEntry(
                    date=d_iso,
                    title=title,
                    url=film_url,
                    poster_url=poster_candidates[0] if poster_candidates else None,
                    poster_candidates=poster_candidates,
                    certificate=cert,
                    runtime_mins=runtime,
                ),
            )
            if not any(st.time == hhmm and st.format == fmt for st in entry.showtimes):
                entry.showtimes.append(Showtime(time=hhmm, url=book_url, format=fmt))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return entries


def _scrape_via_api(target_dates: list[date]) -> list[FilmEntry]:
    from curl_cffi import requests as cffi_requests

    session = cffi_requests.Session(impersonate="chrome")
    page = session.get(CINEMA_URL, timeout=25)
    if page.status_code != 200:
        raise RuntimeError(f"Cinema page HTTP {page.status_code}")

    html = page.text
    cinema_id = _extract_cinema_id(html)

    csrf_match = re.search(r'name=["\']_token["\']\s+value=["\']([^"\']+)["\']', html) or re.search(
        r'name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html
    )
    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Referer": CINEMA_URL,
        "Origin": BASE_URL,
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }
    if csrf_match:
        headers["X-CSRF-TOKEN"] = csrf_match.group(1)

    print(f"[picturehouse] Using CINEMA_ID={cinema_id}")
    resp = session.post(API_URL, data={"cinema_id": cinema_id}, headers=headers, timeout=25)
    if resp.status_code != 200:
        raise RuntimeError(f"API HTTP {resp.status_code}")

    payload = _try_parse_json(resp.text)
    if payload is None:
        raise RuntimeError(f"scheduled-movies-ajax returned non-JSON (len={len(resp.text)}, preview={resp.text[:120]!r})")

    entries = _parse_movies_payload(payload, cinema_id, target_dates)
    if not entries:
        raise RuntimeError("API JSON parsed cleanly but 0 showings matched Hackney cinema_id & 8-day window")
    return entries


def _scrape_via_playwright(target_dates: list[date]) -> list[FilmEntry]:
    from playwright.sync_api import sync_playwright

    captured_payloads: list[tuple[str, object]] = []
    cinema_id = DEFAULT_CINEMA_ID

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-GB",
            timezone_id="Europe/London",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()

        def on_response(response):
            try:
                u = response.url.lower()
                if any(k in u for k in ("scheduled-movies-ajax", "get-movies-ajax")):
                    if response.status == 200:
                        txt = response.text()
                        parsed = _try_parse_json(txt)
                        if parsed is not None:
                            captured_payloads.append((u, parsed))
                        else:
                            print(f"  [picturehouse-pw] Non-JSON from {u}: len={len(txt)} head={txt[:100]!r}")
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(CINEMA_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(5000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        html = page.content()
        cinema_id = _extract_cinema_id(html)
        browser.close()

    captured_payloads.sort(key=lambda pair: 0 if "scheduled-movies-ajax" in pair[0] else 1)
    for url, payload in captured_payloads:
        entries = _parse_movies_payload(payload, cinema_id, target_dates)
        if entries:
            return entries

    today_iso = target_dates[0].isoformat()
    soup = BeautifulSoup(html, "lxml")
    grouped: dict[tuple[str, str], FilmEntry] = {}

    for btn in soup.select("a.cinemaTime_listInner, a.movie_time_button"):
        span = btn.select_one(".timeBox")
        raw_t = span.get_text(" ", strip=True) if span else btn.get_text(" ", strip=True)
        hhmm = normalize_time_hhmm(raw_t)
        if not hhmm:
            continue
        book_url = urljoin(BASE_URL, btn.get("href") or CINEMA_URL)
        card = btn.find_parent(lambda tag: tag.name in ("div", "section", "article") and tag.select_one("a[href*='/movie-details/']"))
        if not card:
            continue
        mlink = card.select_one("a[href*='/movie-details/']")
        film_url = urljoin(BASE_URL, mlink["href"]) if mlink else CINEMA_URL
        fid_m = re.search(r"/(HO\d+)/", film_url)
        film_id = fid_m.group(1) if fid_m else ""
        title_el = card.select_one("h2, h3, h4, .movie-title, .film-title") or mlink
        title = clean_display_title(title_el.get_text(" ", strip=True)) if title_el else ""
        if not title or len(title) < 2:
            continue
        posters = _extract_poster_candidates({}, film_id)
        key = (today_iso, film_id or title.casefold())
        entry = grouped.setdefault(
            key,
            FilmEntry(
                date=today_iso,
                title=title,
                url=film_url,
                poster_url=posters[0] if posters else None,
                poster_candidates=posters,
            ),
        )
        fmt = "Fast" if btn.select_one(".selling_fastDiv") else ""
        if not any(st.time == hhmm for st in entry.showtimes):
            entry.showtimes.append(Showtime(time=hhmm, url=book_url, format=fmt))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return entries


def scrape_picturehouse(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape Hackney Picturehouse (Mare Street) via API first, then Playwright."""
    try:
        entries = _scrape_via_api(target_dates)
        print(f"[picturehouse] API found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
        return entries
    except Exception as api_exc:
        print(f"[picturehouse] API strategy failed ({api_exc}); trying Playwright fallback...")
        entries = _scrape_via_playwright(target_dates)
        print(f"[picturehouse] Playwright found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
        return entries
