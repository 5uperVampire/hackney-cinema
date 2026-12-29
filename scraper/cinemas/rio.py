from __future__ import annotations

import json
import re
from datetime import date
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from common import (
    FilmEntry,
    Showtime,
    clean_display_title,
    extract_cert_and_runtime,
    normalize_time_hhmm,
    parse_flexible_date,
)

BASE_URL = "https://riocinema.org.uk"
RIO_DLL_BASE = f"{BASE_URL}/Rio.dll/"
WHATSON_URL = f"{RIO_DLL_BASE}WhatsOn"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}


def _extract_events_json(html: str) -> Optional[dict]:
    """Extract embedded `var Events = {...};` JSON from Savoy Systems WhatsOn HTML."""
    m = re.search(r"var\s+Events\s*=\s*\{", html)
    if not m:
        return None
    brace_pos = html.find("{", m.start())
    if brace_pos == -1:
        return None
    decoder = json.JSONDecoder()
    try:
        obj, _ = decoder.raw_decode(html, brace_pos)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError as exc:
        print(f"  [rio] JSON decode error on var Events: {exc}")
        return None


def _is_bad_rio_img(url: str) -> bool:
    low = url.lower()
    return any(t in low for t in ("/bbfc/", "film-rating", "placeholder", "no-image"))


def _extract_poster_urls(evt: dict) -> list[str]:
    urls: list[str] = []

    def push(val: object):
        if not val or not isinstance(val, str):
            return
        src_m = re.search(r'src=["\']([^"\']+)["\']', val, re.IGNORECASE)
        candidate = src_m.group(1) if src_m else val.strip()
        if not candidate:
            return
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        if not candidate.startswith(("http://", "https://")):
            if re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", candidate, re.IGNORECASE):
                candidate = urljoin(RIO_DLL_BASE, candidate)
            else:
                return
        if not _is_bad_rio_img(candidate) and candidate not in urls:
            urls.append(candidate)

    for key in (
        "ImageURL", "ImageUrl", "Image", "PosterURL", "PosterUrl", "Poster",
        "ThumbnailURL", "ThumbnailUrl", "Thumbnail", "ArtworkURL", "ImagePath",
        "BannerURL", "MainImage", "Images",
    ):
        if key not in evt:
            continue
        val = evt[key]
        if isinstance(val, str):
            push(val)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    push(item)
                elif isinstance(item, dict):
                    for subv in item.values():
                        push(subv)
        elif isinstance(val, dict):
            for subv in val.values():
                push(subv)

    if not urls:
        for k, v in evt.items():
            if k.lower() in {"rating", "performances", "sessions", "synopsis"}:
                continue
            if isinstance(v, str) and "savoysystems.co.uk/ril/" in v.lower():
                push(v)
    return urls


def _extract_rating(evt: dict) -> str:
    raw = str(evt.get("Rating") or evt.get("Certificate") or evt.get("BBFC") or "")
    alt_m = re.search(r'alt=["\'][^"\']*\b(U|PG|12A|12|15|18|R18|TBC)\b', raw, re.IGNORECASE)
    if alt_m:
        return alt_m.group(1).upper()
    plain = BeautifulSoup(raw, "lxml").get_text(" ", strip=True)
    cm = re.search(r"\b(U|PG|12A|12|15|18|R18|TBC)\b", plain, re.IGNORECASE)
    if cm:
        return cm.group(1).upper()
    return ""


def _extract_runtime(evt: dict) -> Optional[int]:
    for key in ("RunningTime", "RunTime", "Runtime", "Duration", "Length", "RunningTimeMinutes"):
        val = evt.get(key)
        if val is None or val == "":
            continue
        if isinstance(val, (int, float)) and 30 <= int(val) <= 400:
            return int(val)
        _, rt = extract_cert_and_runtime(str(val))
        if rt:
            return rt
        m = re.search(r"\b(\d{2,3})\b", str(val))
        if m and 30 <= int(m.group(1)) <= 400:
            return int(m.group(1))
    return None


def _find_performances(evt: dict) -> list[dict]:
    for key in ("Performances", "Performance", "Showtimes", "Sessions", "PerformancesList"):
        val = evt.get(key)
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return val
    for k, val in evt.items():
        if isinstance(val, list) and val and isinstance(val[0], dict):
            keys_low = " ".join(str(x).lower() for x in val[0].keys())
            if any(t in keys_low for t in ("start", "date", "perf", "time")):
                return val
    return []


def _parse_perf_datetime(perf: dict, target_dates: list[date]) -> tuple[Optional[date], Optional[str]]:
    date_keys = (
        "StartDateAndTime", "StartDateTime", "PerformanceDateTime", "ISODate",
        "StartDateISO", "StartDate", "Date", "PerfDate", "PerformanceDate",
        "ShowDate", "DateString", "StartDateString", "StartDateAndTimeString",
        "StartDateAndTimeFormatted", "DisplayDate",
    )
    time_keys = (
        "StartTime", "Time", "StartTimeAndNotes", "StartTimeFormatted",
        "PerformanceTime", "ShowTime", "StartTimeString", "DisplayTime",
    )
    matched_date: Optional[date] = None
    matched_time: Optional[str] = None

    for k in date_keys:
        v = perf.get(k)
        if not v:
            continue
        if matched_date is None:
            d = parse_flexible_date(str(v), target_dates)
            if d:
                matched_date = d
        if matched_time is None:
            t = normalize_time_hhmm(str(v))
            if t:
                matched_time = t

    for k in time_keys:
        if matched_time is not None:
            break
        v = perf.get(k)
        if v:
            t = normalize_time_hhmm(str(v), allow_compact=True)
            if t:
                matched_time = t

    if matched_date is None or matched_time is None:
        for k, v in perf.items():
            if not isinstance(v, (str, int)):
                continue
            sv = str(v)
            if matched_date is None and any(tok in k.lower() for tok in ("date", "start", "when")):
                d = parse_flexible_date(sv, target_dates)
                if d:
                    matched_date = d
            if matched_time is None and any(tok in k.lower() for tok in ("time", "start")):
                t = normalize_time_hhmm(sv, allow_compact=False)
                if t:
                    matched_time = t

    return matched_date, matched_time


def _parse_perf_format(perf: dict) -> str:
    tags: list[str] = []
    sold = str(perf.get("IsSoldOut") or perf.get("SoldOut") or "").lower()
    if sold in ("true", "1", "yes") or "sold out" in str(perf.get("Availability") or perf.get("Status") or "").lower():
        tags.append("Sold out")
    notes = " ".join(
        str(perf.get(k) or "")
        for k in ("StartTimeAndNotes", "Notes", "Note", "Format", "Subtitled", "Flags", "Attributes", "Tag", "TypeDescription")
    )
    low = notes.lower()
    if "subtitled" in low or re.search(r"\bsub\b|\bhoh\b", low):
        tags.append("SUB")
    if "35mm" in low:
        tags.append("35mm")
    if "70mm" in low:
        tags.append("70mm")
    if "q&a" in low:
        tags.append("Q&A")
    return " · ".join(tags)


def _parse_events_object(data: dict, target_dates: list[date]) -> list[FilmEntry]:
    events = data.get("Events") or []
    if not isinstance(events, list):
        return []
    target_iso = {d.isoformat() for d in target_dates}
    grouped: dict[tuple[str, str], FilmEntry] = {}

    if events and isinstance(events[0], dict):
        print(f"[rio] var Events has {len(events)} items; sample keys={list(events[0].keys())[:15]}")
        sample_perfs = _find_performances(events[0])
        if sample_perfs:
            print(f"[rio] sample perf keys={list(sample_perfs[0].keys())[:15]}")

    for evt in events:
        if not isinstance(evt, dict):
            continue
        title = clean_display_title(str(evt.get("Title") or evt.get("Name") or ""))
        if not title:
            continue
        perfs = _find_performances(evt)
        if not perfs:
            continue

        evt_id = evt.get("ID") or ""
        raw_url = str(evt.get("URL") or evt.get("Url") or "")
        film_url = urljoin(RIO_DLL_BASE, raw_url) if raw_url else (f"{WHATSON_URL}?f={evt_id}" if evt_id else WHATSON_URL)
        posters = _extract_poster_urls(evt)
        cert = _extract_rating(evt)
        runtime = _extract_runtime(evt)

        for p in perfs:
            if not isinstance(p, dict):
                continue
            d_obj, hhmm = _parse_perf_datetime(p, target_dates)
            if not d_obj or not hhmm:
                continue
            d_iso = d_obj.isoformat()
            if d_iso not in target_iso:
                continue

            raw_book = str(p.get("URL") or p.get("BookingURL") or p.get("BookingUrl") or p.get("BookingLink") or p.get("Link") or "")
            if raw_book:
                book_url = urljoin(RIO_DLL_BASE, raw_book)
            elif p.get("ID"):
                book_url = f"{RIO_DLL_BASE}Booking?Booking=TSelectItems.waSelectItemsPrompt.TcsWebMenuItem_0.TcsWebTab_0.TcsPerformance_{p['ID']}"
            else:
                book_url = film_url

            fmt = _parse_perf_format(p)
            key = (d_iso, str(evt_id or title.casefold()))
            entry = grouped.setdefault(
                key,
                FilmEntry(
                    date=d_iso,
                    title=title,
                    url=film_url,
                    poster_url=posters[0] if posters else None,
                    poster_candidates=posters,
                    certificate=cert,
                    runtime_mins=runtime,
                ),
            )
            if not any(st.time == hhmm for st in entry.showtimes):
                entry.showtimes.append(Showtime(time=hhmm, url=book_url, format=fmt))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return entries


def _scrape_via_playwright_fallback(target_dates: list[date]) -> list[FilmEntry]:
    from playwright.sync_api import sync_playwright

    target_iso = {d.isoformat() for d in target_dates}
    grouped: dict[tuple[str, str], FilmEntry] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="en-GB",
            timezone_id="Europe/London",
        )
        page = context.new_page()
        page.goto(WHATSON_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(4000)
        html = page.content()
        browser.close()

    data = _extract_events_json(html)
    if data:
        entries = _parse_events_object(data, target_dates)
        if entries:
            return entries

    soup = BeautifulSoup(html, "lxml")
    for card in soup.select("[id^='FilmWrapper_']"):
        h = card.select_one(".film-title, h3, h2")
        if not h:
            continue
        title = clean_display_title(h.get_text(" ", strip=True))
        if not title:
            continue
        poster = None
        for img in card.select(".card-image img, figure img"):
            src = img.get("src") or img.get("data-src")
            if src and not _is_bad_rio_img(src):
                poster = urljoin(RIO_DLL_BASE, src)
                break
        cert_img = card.select_one(".rating-image img")
        cert = ""
        if cert_img:
            m = re.search(r"\b(U|PG|12A|12|15|18|R18|TBC)\b", cert_img.get("alt") or "", re.IGNORECASE)
            if m:
                cert = m.group(1).upper()
        link = card.select_one("a[href*='WhatsOn?f=']")
        film_url = urljoin(RIO_DLL_BASE, link["href"]) if link else WHATSON_URL
        for node in card.select(".content, a[href*='TcsPerformance_']"):
            txt = node.get_text(" ", strip=True)
            d_obj = parse_flexible_date(txt, target_dates)
            hhmm = normalize_time_hhmm(txt)
            if d_obj and hhmm and d_obj.isoformat() in target_iso:
                d_iso = d_obj.isoformat()
                b_link = node if node.name == "a" else node.find("a", href=True)
                book_url = urljoin(RIO_DLL_BASE, b_link["href"]) if b_link and b_link.get("href") else film_url
                key = (d_iso, title.casefold())
                entry = grouped.setdefault(
                    key, FilmEntry(date=d_iso, title=title, url=film_url, poster_url=poster, certificate=cert)
                )
                if not any(st.time == hhmm for st in entry.showtimes):
                    entry.showtimes.append(Showtime(time=hhmm, url=book_url))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return entries


def scrape_rio(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape Rio Cinema (Kingsland Road) via embedded Savoy Systems `var Events` JSON."""
    session = requests.Session()
    session.headers.update(HEADERS)
    resp = session.get(WHATSON_URL, timeout=25)
    resp.raise_for_status()

    data = _extract_events_json(resp.text)
    if data:
        entries = _parse_events_object(data, target_dates)
        if entries:
            print(f"[rio] JSON found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
            return entries
        print("[rio] var Events decoded, but 0 performances matched target dates; trying Playwright fallback...")
    else:
        print("[rio] var Events not found in raw HTML; trying Playwright fallback...")

    entries = _scrape_via_playwright_fallback(target_dates)
    print(f"[rio] Playwright fallback found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
