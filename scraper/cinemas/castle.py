from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from common import FilmEntry, Showtime, clean_display_title, extract_cert_and_runtime, normalize_time_hhmm

BASE_URL = "https://thecastlecinema.com"
CALENDAR_URL = f"{BASE_URL}/calendar/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}


def _parse_date_heading(text: str, target_dates: dict[tuple[int, int], date]) -> Optional[date]:
    """Match headings like 'Tuesday 29 December', '29 Dec', 'Tue 29th Dec', or '2026-12-29'."""
    iso_m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if iso_m:
        try:
            d = date.fromisoformat(iso_m.group(1))
            if (d.month, d.day) in target_dates:
                return target_dates[(d.month, d.day)]
        except ValueError:
            pass
    dm = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*",
        text,
        re.IGNORECASE,
    )
    if not dm:
        return None
    day_num = int(dm.group(1))
    month_map = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    mon = month_map[dm.group(2)[:3].lower()]
    return target_dates.get((mon, day_num))


def _fetch_programme_meta(session: requests.Session, url: str) -> tuple[Optional[str], str, Optional[int]]:
    try:
        r = session.get(url, timeout=15)
        if r.status_code != 200:
            return None, "", None
        soup = BeautifulSoup(r.text, "lxml")
        poster = None
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            poster = urljoin(url, og["content"])
        if not poster:
            img = soup.select_one("main img, article img, .programme-image img, .hero img")
            if img and (img.get("src") or img.get("data-src")):
                poster = urljoin(url, img.get("src") or img.get("data-src"))
        text = soup.get_text(" ", strip=True)
        cert, runtime = extract_cert_and_runtime(text[:2500])
        return poster, cert, runtime
    except Exception as exc:
        print(f"  [castle] Programme fetch failed for {url}: {exc}")
        return None, "", None


def scrape_castle(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape The Castle Cinema (Chatsworth Road) calendar + programme pages."""
    date_lookup = {(d.month, d.day): d for d in target_dates}
    target_iso = {d.isoformat() for d in target_dates}
    session = requests.Session()
    session.headers.update(HEADERS)

    resp = session.get(CALENDAR_URL, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    grouped: dict[tuple[str, str], FilmEntry] = {}
    current_date: Optional[date] = None

    # Walk structured calendar sections or headings + sibling blocks
    containers = soup.select("[data-date], .calendar-day, .day-group, section")
    found_structured = False

    for container in containers:
        data_date = container.get("data-date", "")
        day_obj = _parse_date_heading(data_date, date_lookup) if data_date else None
        if not day_obj:
            heading = container.find(["h1", "h2", "h3", "h4"])
            if heading:
                day_obj = _parse_date_heading(heading.get_text(" ", strip=True), date_lookup)
        if not day_obj:
            continue
        links = container.select("a[href*='/programme/']")
        if not links:
            continue
        found_structured = True
        d_iso = day_obj.isoformat()
        for link in links:
            title = clean_display_title(link.get_text(" ", strip=True))
            href = urljoin(BASE_URL, link.get("href", ""))
            if not title or len(title) < 2 or "book" in title.lower() and len(title) < 10:
                continue
            parent = link.parent
            block_text = parent.get_text(" ", strip=True) if parent else ""
            if parent and parent.parent and not normalize_time_hhmm(block_text):
                block_text = parent.parent.get_text(" ", strip=True)
            img = (parent.find("img") if parent else None) or link.find("img")
            poster_url = urljoin(BASE_URL, img.get("src") or img.get("data-src")) if img and (img.get("src") or img.get("data-src")) else None
            key = (d_iso, href)
            entry = grouped.setdefault(
                key, FilmEntry(date=d_iso, title=title, url=href, poster_url=poster_url)
            )
            for tm in re.findall(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm)?\b", block_text, re.IGNORECASE):
                hhmm = normalize_time_hhmm(tm)
                if hhmm and not any(st.time == hhmm for st in entry.showtimes):
                    entry.showtimes.append(Showtime(time=hhmm, url=href))

    # Linear fallback scan over headings and programme links
    if not found_structured or not grouped:
        for el in soup.find_all(["h1", "h2", "h3", "h4", "li", "div", "article", "tr"]):
            if el.name in ("h1", "h2", "h3", "h4"):
                maybe_d = _parse_date_heading(el.get_text(" ", strip=True), date_lookup)
                if maybe_d:
                    current_date = maybe_d
                continue
            if not current_date:
                continue
            prog = el.find("a", href=re.compile(r"/programme/"))
            if not prog or el.find("h2") or el.find("h3"):
                continue
            title = clean_display_title(prog.get_text(" ", strip=True))
            if not title or len(title) < 2:
                continue
            href = urljoin(BASE_URL, prog.get("href", ""))
            text = el.get_text(" ", strip=True)
            times = [normalize_time_hhmm(t) for t in re.findall(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm)?\b", text, re.IGNORECASE)]
            times = [t for t in times if t]
            if not times:
                continue
            d_iso = current_date.isoformat()
            if d_iso not in target_iso:
                continue
            img = el.find("img")
            poster_url = urljoin(BASE_URL, img.get("src") or img.get("data-src")) if img and (img.get("src") or img.get("data-src")) else None
            key = (d_iso, href)
            entry = grouped.setdefault(key, FilmEntry(date=d_iso, title=title, url=href, poster_url=poster_url))
            for hhmm in times:
                if not any(st.time == hhmm for st in entry.showtimes):
                    entry.showtimes.append(Showtime(time=hhmm, url=href))

    # Enrich each unique programme URL once for high-res og:image, cert, runtime
    meta_cache: dict[str, tuple[Optional[str], str, Optional[int]]] = {}
    unique_urls = {e.url for e in grouped.values() if e.url and "/programme/" in e.url}
    for purl in sorted(unique_urls)[:40]:
        meta_cache[purl] = _fetch_programme_meta(session, purl)
        time.sleep(0.25)

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
        if e.url in meta_cache:
            poster, cert, runtime = meta_cache[e.url]
            if poster:
                e.poster_url = poster
            if cert and not e.certificate:
                e.certificate = cert
            if runtime and not e.runtime_mins:
                e.runtime_mins = runtime

    entries = [e for e in entries if e.showtimes and e.date in target_iso]
    print(f"[castle] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
