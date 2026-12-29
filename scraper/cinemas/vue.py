from __future__ import annotations

import re
from datetime import date
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common import FilmEntry, Showtime, clean_display_title, extract_cert_and_runtime, normalize_time_hhmm

BASE_URL = "https://www.myvue.com"
CINEMA_URL = f"{BASE_URL}/cinema/westfield-stratford-city/whats-on"


def _parse_vue_json_blob(blob: object, target_iso: set[str], grouped: dict[tuple[str, str], FilmEntry]) -> None:
    """Walk Vue's microservice JSON responses (showings/films/sessions) flexibly."""
    if isinstance(blob, dict):
        # Common Vue shape: {"films": [...]} or {"results": [...]} or {"showings": [...]}
        items = None
        for key in ("films", "results", "showings", "movies"):
            val = blob.get(key)
            if isinstance(val, list) and val:
                items = val
                break
        if items:
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = clean_display_title(
                    str(item.get("title") or item.get("filmTitle") or item.get("name") or "")
                )
                if not title:
                    continue
                poster = (
                    item.get("image_poster")
                    or item.get("posterUrl")
                    or item.get("imagePoster")
                    or item.get("image_hero")
                    or item.get("imageUrl")
                    or None
                )
                if isinstance(poster, str) and poster:
                    poster = urljoin(BASE_URL, poster)
                else:
                    poster = None
                cert = str(item.get("cert") or item.get("rating") or item.get("certificate") or "").strip()
                runtime = None
                rt_val = item.get("running_time") or item.get("runtime") or item.get("runTime")
                if rt_val:
                    try:
                        runtime = int(str(rt_val).strip())
                    except ValueError:
                        _, runtime = extract_cert_and_runtime(str(rt_val))
                info_link = item.get("info_link") or item.get("filmUrl") or item.get("url") or ""
                film_url = urljoin(BASE_URL, info_link) if info_link else CINEMA_URL

                # Showings list inside each film object
                show_groups = item.get("showing_groups") or item.get("sessions") or item.get("showtimes") or []
                for sg in show_groups:
                    if not isinstance(sg, dict):
                        continue
                    date_str = str(sg.get("date") or sg.get("sessionDate") or sg.get("start_time") or "")[:10]
                    # Nested sessions under a date group
                    nested = sg.get("sessions")
                    if isinstance(nested, list):
                        for ns in nested:
                            if not isinstance(ns, dict):
                                continue
                            sd = str(ns.get("start_time") or ns.get("date") or date_str)[:10]
                            hhmm = normalize_time_hhmm(str(ns.get("start_time_formatted") or ns.get("start_time") or ns.get("time") or ""))
                            if sd in target_iso and hhmm:
                                b_url = urljoin(BASE_URL, str(ns.get("booking_link") or ns.get("bookingUrl") or film_url))
                                fmt = str(ns.get("screen_name") or ns.get("format") or "").strip()
                                _add_showtime(grouped, sd, title, film_url, poster, cert, runtime, hhmm, b_url, fmt)
                    else:
                        hhmm = normalize_time_hhmm(
                            str(sg.get("start_time_formatted") or sg.get("start_time") or sg.get("time") or "")
                        )
                        if date_str in target_iso and hhmm:
                            b_url = urljoin(BASE_URL, str(sg.get("booking_link") or sg.get("bookingUrl") or film_url))
                            fmt = str(sg.get("screen_name") or sg.get("format") or "").strip()
                            _add_showtime(grouped, date_str, title, film_url, poster, cert, runtime, hhmm, b_url, fmt)
        else:
            for v in blob.values():
                if isinstance(v, (dict, list)):
                    _parse_vue_json_blob(v, target_iso, grouped)
    elif isinstance(blob, list):
        for el in blob:
            _parse_vue_json_blob(el, target_iso, grouped)


def _add_showtime(
    grouped: dict[tuple[str, str], FilmEntry],
    d_iso: str,
    title: str,
    film_url: str,
    poster: Optional[str],
    cert: str,
    runtime: Optional[int],
    hhmm: str,
    book_url: str,
    fmt: str,
) -> None:
    key = (d_iso, title.casefold())
    entry = grouped.setdefault(
        key,
        FilmEntry(
            date=d_iso,
            title=title,
            url=film_url,
            poster_url=poster,
            certificate=cert,
            runtime_mins=runtime,
        ),
    )
    if poster and not entry.poster_url:
        entry.poster_url = poster
    if not any(st.time == hhmm and st.format == fmt for st in entry.showtimes):
        entry.showtimes.append(Showtime(time=hhmm, url=book_url, format=fmt))


def scrape_vue(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape Vue Westfield Stratford using headless Chromium (Playwright) network capture."""
    from playwright.sync_api import sync_playwright

    target_iso = {d.isoformat() for d in target_dates}
    grouped: dict[tuple[str, str], FilmEntry] = {}
    captured_blobs: list[object] = []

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

        def handle_response(response):
            try:
                u = response.url.lower()
                if any(k in u for k in ("/api/microservice/", "showings", "films", "sessions")):
                    ct = response.headers.get("content-type", "")
                    if "json" in ct and response.status == 200:
                        captured_blobs.append(response.json())
            except Exception:
                pass

        page.on("response", handle_response)
        page.goto(CINEMA_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)

        # Dismiss cookie banner if displayed so day tabs are clickable
        for btn_text in ("Accept All", "Accept all", "Accept Cookies", "Allow all"):
            try:
                btn = page.get_by_role("button", name=btn_text)
                if btn.count() > 0:
                    btn.first.click(timeout=2000)
                    page.wait_for_timeout(1000)
                    break
            except Exception:
                pass

        # Allow initial microservice calls to settle
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass

        for blob in captured_blobs:
            _parse_vue_json_blob(blob, target_iso, grouped)

        # If not all 8 days arrived in the initial response, click date tabs / navigate ?date=
        covered = {d for d, _ in grouped.keys()}
        missing = [d for d in target_dates if d.isoformat() not in covered]
        if missing and len(captured_blobs) > 0:
            for md in missing[:7]:
                try:
                    captured_blobs.clear()
                    page.goto(f"{CINEMA_URL}?date={md.isoformat()}", wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(2500)
                    for blob in captured_blobs:
                        _parse_vue_json_blob(blob, {md.isoformat()}, grouped)
                except Exception as exc:
                    print(f"  [vue] Could not load date {md.isoformat()}: {exc}")

        # DOM fallback for visible cards if microservice JSON schema changed
        if not grouped:
            today_iso = target_dates[0].isoformat()
            soup = BeautifulSoup(page.content(), "lxml")
            for card in soup.select("[data-testid*='film'], .filmlist__item, article"):
                heading = card.find(["h2", "h3", "h4"])
                if not heading:
                    continue
                title = clean_display_title(heading.get_text(" ", strip=True))
                if not title or len(title) < 2:
                    continue
                img = card.find("img")
                poster = urljoin(BASE_URL, img.get("src") or img.get("data-src")) if img and (img.get("src") or img.get("data-src")) else None
                link = card.find("a", href=True)
                film_url = urljoin(BASE_URL, link["href"]) if link else CINEMA_URL
                for tl in card.select("a[href*='book'], .session-time, button"):
                    hhmm = normalize_time_hhmm(tl.get_text(" ", strip=True))
                    if hhmm:
                        bu = urljoin(BASE_URL, tl.get("href", "")) if tl.name == "a" and tl.get("href") else film_url
                        _add_showtime(grouped, today_iso, title, film_url, poster, "", None, hhmm, bu, "")

        browser.close()

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    print(f"[vue] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
