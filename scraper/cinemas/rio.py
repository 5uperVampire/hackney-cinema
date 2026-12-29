from __future__ import annotations

import re
from datetime import date
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from common import FilmEntry, Showtime, clean_display_title, extract_cert_and_runtime, normalize_time_hhmm

BASE_URL = "https://riocinema.org.uk"
WHATSON_URL = f"{BASE_URL}/Rio.dll/WhatsOn"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _match_date(text: str, date_lookup: dict[tuple[int, int], date]) -> Optional[date]:
    iso_m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if iso_m:
        try:
            d = date.fromisoformat(iso_m.group(1))
            return date_lookup.get((d.month, d.day))
        except ValueError:
            pass
    dm = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*",
        text,
        re.IGNORECASE,
    )
    if dm:
        day_num = int(dm.group(1))
        mon = _MONTHS[dm.group(2)[:3].lower()]
        return date_lookup.get((mon, day_num))
    return None


def scrape_rio(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape Rio Cinema (Kingsland Road) server-rendered WhatsOn HTML."""
    date_lookup = {(d.month, d.day): d for d in target_dates}
    target_iso = {d.isoformat() for d in target_dates}

    session = requests.Session()
    session.headers.update(HEADERS)
    resp = session.get(WHATSON_URL, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    grouped: dict[tuple[str, str], FilmEntry] = {}

    # Strategy 1: Each film block with title, poster <img>, and dated performance links
    film_blocks = soup.select(".whats-on-film, .film, .event, .movie, article, li.programme")
    if not film_blocks:
        # Generic fallback: parent blocks of links to Rio.dll/WhatsOn?Film= or Booking
        seen_parents = set()
        for a in soup.select("a[href*='Rio.dll/WhatsOn?'], a[href*='Film='], a[href*='Booking']"):
            p = a.find_parent(["div", "li", "article", "section", "tr"])
            if p and id(p) not in seen_parents:
                seen_parents.add(id(p))
                film_blocks.append(p)

    for block in film_blocks:
        heading = block.find(["h1", "h2", "h3", "h4"])
        title = clean_display_title(heading.get_text(" ", strip=True)) if heading else ""
        if not title:
            fl = block.find("a", href=re.compile(r"Film=|WhatsOn\?f=", re.IGNORECASE))
            if fl:
                title = clean_display_title(fl.get_text(" ", strip=True))
        if not title or len(title) < 2:
            continue

        img = block.find("img")
        poster = None
        if img:
            raw_src = img.get("src") or img.get("data-src")
            if raw_src:
                poster = urljoin(BASE_URL, raw_src)

        film_link = block.find("a", href=re.compile(r"Film=|WhatsOn\?", re.IGNORECASE))
        film_url = urljoin(BASE_URL, film_link["href"]) if film_link else WHATSON_URL
        cert, runtime = extract_cert_and_runtime(block.get_text(" ", strip=True)[:500])

        # Look for individual dated performance rows/links inside the film block
        found_any_time = False
        perf_links = block.select("a[href*='Booking'], a[href*='Perf'], a[href*='perf'], .time, .performance")
        for pl in perf_links:
            ptext = pl.get_text(" ", strip=True)
            hhmm = normalize_time_hhmm(ptext)
            if not hhmm:
                continue
            parent_text = pl.parent.get_text(" ", strip=True) if pl.parent else ptext
            matched_date = _match_date(ptext, date_lookup) or _match_date(parent_text, date_lookup)
            if not matched_date and pl.get("href"):
                matched_date = _match_date(pl["href"], date_lookup)
            if not matched_date:
                # Check nearest preceding heading in block
                prev_h = pl.find_previous(["h2", "h3", "h4", "th", "dt", "strong"])
                if prev_h:
                    matched_date = _match_date(prev_h.get_text(" ", strip=True), date_lookup)
            if not matched_date:
                continue
            d_iso = matched_date.isoformat()
            if d_iso not in target_iso:
                continue
            book_url = urljoin(BASE_URL, pl.get("href", "")) if pl.name == "a" and pl.get("href") else film_url
            key = (d_iso, title.casefold())
            entry = grouped.setdefault(
                key,
                FilmEntry(
                    date=d_iso, title=title, url=film_url, poster_url=poster,
                    certificate=cert, runtime_mins=runtime,
                ),
            )
            if not any(st.time == hhmm for st in entry.showtimes):
                entry.showtimes.append(Showtime(time=hhmm, url=book_url))
                found_any_time = True

        # Handle simple day-heading layout if performance links had dates on the parent block
        if not found_any_time:
            parent_h = block.find_previous(["h2", "h3", "h4"])
            if parent_h:
                md = _match_date(parent_h.get_text(" ", strip=True), date_lookup)
                if md:
                    d_iso = md.isoformat()
                    for tm in re.findall(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm)?\b", block.get_text(" ", strip=True), re.IGNORECASE):
                        hhmm = normalize_time_hhmm(tm)
                        if hhmm:
                            key = (d_iso, title.casefold())
                            entry = grouped.setdefault(
                                key,
                                FilmEntry(
                                    date=d_iso, title=title, url=film_url, poster_url=poster,
                                    certificate=cert, runtime_mins=runtime,
                                ),
                            )
                            if not any(st.time == hhmm for st in entry.showtimes):
                                entry.showtimes.append(Showtime(time=hhmm, url=film_url))

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    print(f"[rio] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
