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

BASE_URL = "https://www.myvue.com"
CINEMA_URL = f"{BASE_URL}/cinema/westfield-stratford-city/whats-on"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _is_cloudflare_challenge(html: str, title: str = "") -> bool:
    low_t = (title or "").lower()
    low_h = (html or "")[:20000].lower()
    return (
        "just a moment" in low_t
        or "attention required" in low_t
        or "cf-turnstile" in low_h
        or "challenge-platform" in low_h
        or "performing security verification" in low_h
    )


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


def _parse_vue_json_blob(blob: object, target_dates: list[date], grouped: dict[tuple[str, str], FilmEntry]) -> None:
    target_iso = {d.isoformat() for d in target_dates}
    if isinstance(blob, dict):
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
                title = clean_display_title(str(item.get("title") or item.get("filmTitle") or item.get("name") or ""))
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
                poster = urljoin(BASE_URL, poster) if isinstance(poster, str) and poster else None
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

                show_groups = item.get("showing_groups") or item.get("sessions") or item.get("showtimes") or []
                for sg in show_groups:
                    if not isinstance(sg, dict):
                        continue
                    g_date = parse_flexible_date(str(sg.get("date") or sg.get("sessionDate") or sg.get("start_time") or ""), target_dates)
                    nested = sg.get("sessions")
                    if isinstance(nested, list):
                        for ns in nested:
                            if not isinstance(ns, dict):
                                continue
                            sd_obj = parse_flexible_date(str(ns.get("start_time") or ns.get("date") or ""), target_dates) or g_date
                            hhmm = normalize_time_hhmm(str(ns.get("start_time_formatted") or ns.get("start_time") or ns.get("time") or ""))
                            if sd_obj and sd_obj.isoformat() in target_iso and hhmm:
                                b_url = urljoin(BASE_URL, str(ns.get("booking_link") or ns.get("bookingUrl") or film_url))
                                fmt = str(ns.get("screen_name") or ns.get("format") or "").strip()
                                _add_showtime(grouped, sd_obj.isoformat(), title, film_url, poster, cert, runtime, hhmm, b_url, fmt)
                    else:
                        hhmm = normalize_time_hhmm(str(sg.get("start_time_formatted") or sg.get("start_time") or sg.get("time") or ""))
                        if g_date and g_date.isoformat() in target_iso and hhmm:
                            b_url = urljoin(BASE_URL, str(sg.get("booking_link") or sg.get("bookingUrl") or film_url))
                            fmt = str(sg.get("screen_name") or sg.get("format") or "").strip()
                            _add_showtime(grouped, g_date.isoformat(), title, film_url, poster, cert, runtime, hhmm, b_url, fmt)
        else:
            for v in blob.values():
                if isinstance(v, (dict, list)):
                    _parse_vue_json_blob(v, target_dates, grouped)
    elif isinstance(blob, list):
        for el in blob:
            _parse_vue_json_blob(el, target_dates, grouped)


def scrape_vue(target_dates: list[date]) -> list[FilmEntry]:
    """
    Scrape Vue Westfield Stratford. Note: myvue.com uses Cloudflare Turnstile which
    may challenge datacenter IPs (such as GitHub Actions runners).
    """
    grouped: dict[tuple[str, str], FilmEntry] = {}

    try:
        from curl_cffi import requests as cffi_req
        s = cffi_req.Session(impersonate="chrome")
        r = s.get(CINEMA_URL, timeout=20)
        if r.status_code == 200 and not _is_cloudflare_challenge(r.text):
            print(f"[vue] curl_cffi bypassed challenge (len={len(r.text)})")
            for sc in BeautifulSoup(r.text, "lxml").find_all("script", type="application/json"):
                if sc.string:
                    try:
                        _parse_vue_json_blob(json.loads(sc.string), target_dates, grouped)
                    except json.JSONDecodeError:
                        pass
            if grouped:
                entries = list(grouped.values())
                for e in entries:
                    e.showtimes.sort(key=lambda x: x.time)
                print(f"[vue] curl_cffi found {len(entries)} film-day entries.")
                return entries
        else:
            print(f"[vue] curl_cffi status={r.status_code} (Cloudflare challenge detected); trying Playwright...")
    except Exception as exc:
        print(f"[vue] curl_cffi check skipped ({exc}); trying Playwright...")

    from playwright.sync_api import sync_playwright

    captured_blobs: list[object] = []
    blocked_by_cf = False

    with sync_playwright() as p:
        launch_kwargs = {
            "headless": True,
            "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        }
        try:
            browser = p.chromium.launch(channel="chrome", **launch_kwargs)
            print("[vue] Launched system Chrome channel.")
        except Exception:
            browser = p.chromium.launch(**launch_kwargs)
            print("[vue] Launched bundled Chromium.")

        context = browser.new_context(
            user_agent=UA,
            locale="en-GB",
            timezone_id="Europe/London",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()

        def handle_response(response):
            try:
                u = response.url.lower()
                if any(k in u for k in ("/api/microservice/", "showings", "films", "sessions")):
                    if response.status == 200:
                        txt = response.text().lstrip()
                        if txt.startswith(("{", "[")):
                            captured_blobs.append(json.loads(txt))
            except Exception:
                pass

        page.on("response", handle_response)
        page.goto(CINEMA_URL, wait_until="domcontentloaded", timeout=60000)

        try:
            page.wait_for_function(
                "() => !/just a moment|attention required/i.test(document.title)",
                timeout=25000,
            )
            page.wait_for_timeout(4000)
        except Exception:
            pass

        title = page.title()
        html = page.content()
        if _is_cloudflare_challenge(html, title):
            blocked_by_cf = True
            print(f"[vue] Still on Cloudflare challenge after waiting (title={title!r}).")
        else:
            for btn_text in ("Accept All", "Accept all", "Accept Cookies", "Allow all"):
                try:
                    btn = page.get_by_role("button", name=btn_text)
                    if btn.count() > 0:
                        btn.first.click(timeout=2000)
                        page.wait_for_timeout(1500)
                        break
                except Exception:
                    pass
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass

            for blob in captured_blobs:
                _parse_vue_json_blob(blob, target_dates, grouped)

            covered = {d for d, _ in grouped.keys()}
            missing = [d for d in target_dates if d.isoformat() not in covered]
            if missing and captured_blobs:
                for md in missing[:7]:
                    try:
                        captured_blobs.clear()
                        page.goto(f"{CINEMA_URL}?date={md.isoformat()}", wait_until="domcontentloaded", timeout=30000)
                        page.wait_for_timeout(2500)
                        for blob in captured_blobs:
                            _parse_vue_json_blob(blob, [md], grouped)
                    except Exception as exc:
                        print(f"  [vue] Could not load date {md.isoformat()}: {exc}")

            if not grouped:
                today_iso = target_dates[0].isoformat()
                soup = BeautifulSoup(page.content(), "lxml")
                for card in soup.select("[data-testid*='film'], .filmlist__item, article"):
                    heading = card.find(["h2", "h3", "h4"])
                    if not heading:
                        continue
                    t = clean_display_title(heading.get_text(" ", strip=True))
                    if not t or len(t) < 2:
                        continue
                    img = card.find("img")
                    poster = urljoin(BASE_URL, img.get("src") or img.get("data-src")) if img and (img.get("src") or img.get("data-src")) else None
                    link = card.find("a", href=True)
                    film_url = urljoin(BASE_URL, link["href"]) if link else CINEMA_URL
                    for tl in card.select("a[href*='book'], .session-time, button"):
                        hhmm = normalize_time_hhmm(tl.get_text(" ", strip=True))
                        if hhmm:
                            bu = urljoin(BASE_URL, tl.get("href", "")) if tl.name == "a" and tl.get("href") else film_url
                            _add_showtime(grouped, today_iso, t, film_url, poster, "", None, hhmm, bu, "")

        browser.close()

    if blocked_by_cf and not grouped:
        raise RuntimeError(
            "Vue website blocked GitHub's cloud server with a Cloudflare bot check (Turnstile)."
        )

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    print(f"[vue] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
