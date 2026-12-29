from __future__ import annotations

import re
import time
from datetime import date
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from common import (
    FilmEntry,
    Showtime,
    clean_display_title,
    extract_cert_and_runtime,
    normalize_time_hhmm,
    parse_flexible_date,
)

BASE_URL = "https://thecastlecinema.com"
CALENDAR_URL = f"{BASE_URL}/calendar/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}

_SOLD_OUT_CLASSES = {"sold-out", "soldout", "is-sold-out", "full", "no-seats"}
_FEW_LEFT_CLASSES = {"last-few", "few-left", "limited", "selling-fast"}
_HIDDEN_CLASSES = {"hidden", "d-none", "hide", "sr-only", "visually-hidden", "invisible"}


def _largest_srcset_url(srcset: str) -> Optional[str]:
    if not srcset:
        return None
    best_url = None
    best_w = -1
    for part in re.split(r",\s+", srcset.strip()):
        tokens = part.strip().split()
        if not tokens:
            continue
        url = tokens[0]
        w = 0
        if len(tokens) > 1 and tokens[1].lower().endswith("w"):
            try:
                w = int(tokens[1][:-1])
            except ValueError:
                w = 0
        else:
            wm = re.search(r"/w_(\d+)", url)
            if wm:
                w = int(wm.group(1))
        if w >= best_w:
            best_w = w
            best_url = url
    return best_url


def _extract_tile_poster(tile: Tag) -> list[str]:
    urls: list[str] = []
    for img in tile.select(".tile-img img, .programme-image-wrapper img, img"):
        parent_cls = " ".join(img.parent.get("class") or []) if img.parent else ""
        if "bbfc" in parent_cls.lower() or "bbfc" in (img.get("src") or "").lower():
            continue
        src = img.get("src") or img.get("data-src")
        if src:
            urls.append(urljoin(BASE_URL, src))
        srcset_best = _largest_srcset_url(img.get("srcset") or "")
        if srcset_best:
            urls.append(urljoin(BASE_URL, srcset_best))
    for source in tile.select("picture source[srcset]"):
        best = _largest_srcset_url(source.get("srcset") or "")
        if best:
            full = urljoin(BASE_URL, best)
            if full not in urls:
                urls.append(full)
    upgraded = []
    for u in urls:
        if "w_128,h_192" in u:
            upgraded.append(u.replace("w_128,h_192", "w_384,h_576").replace("f_webp", "f_jpg"))
        upgraded.append(u)
    return upgraded


def _extract_tile_title(tile: Tag, href: str) -> str:
    for sel in (".tile-title", ".programme-title", ".film-title", "h4", "h5", "h3", "h2"):
        el = tile.select_one(sel)
        if el and "date" not in (el.get("class") or []):
            t = clean_display_title(el.get_text(" ", strip=True))
            if t and len(t) >= 2:
                return t
    for a in tile.select("a[href*='/programme/']"):
        t = clean_display_title(a.get_text(" ", strip=True))
        if t and len(t) >= 2 and t.lower() not in {"more info", "book", "book tickets", "info"}:
            return t
    for img in tile.select(".tile-img img"):
        alt = clean_display_title(img.get("alt") or "")
        if alt and "bbfc" not in alt.lower() and len(alt) >= 2:
            return alt
    slug_m = re.search(r"/programme/\d+/([^/?#]+)/?", href)
    if slug_m:
        return slug_m.group(1).replace("-", " ").title()
    return ""


def _extract_tile_cert(tile: Tag) -> str:
    bbfc = tile.select_one(".bbfc img")
    if bbfc:
        alt = bbfc.get("alt") or ""
        m = re.search(r"\b(U|PG|12A|12|15|18|R18|TBC)\b", alt, re.IGNORECASE)
        if m:
            return m.group(1).upper()
    return ""


def _is_tag_hidden(tag: Tag) -> bool:
    if tag.get("hidden") is not None:
        return True
    if str(tag.get("aria-hidden") or "").lower() == "true":
        return True
    cls = {c.lower() for c in (tag.get("class") or [])}
    if cls & _HIDDEN_CLASSES:
        return True
    style = str(tag.get("style") or "").lower()
    if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", style):
        return True
    return False


def _extract_showtime_status_and_format(btn: Tag) -> tuple[bool, bool, str]:
    """
    Return (sold_out, sold_out_known, format_tags).
    FIX: The Castle Cinema places BOTH 'sold out' and '(last few seats)' template labels
    inside performance buttons and toggles visibility with CSS. Checking raw get_text()
    falsely marked EVERY screening as sold out. Rely on explicit CSS classes and visible
    spans only — and never treat 'off-sale'/'inactive' alone as sold out.
    """
    cls = {c.lower() for c in (btn.get("class") or [])}
    raw_low = btn.get_text(" ", strip=True).lower()
    has_both_template_labels = ("sold out" in raw_low) and ("last few" in raw_low)

    sold_out = bool(cls & _SOLD_OUT_CLASSES)
    sold_out_known = sold_out
    tags: list[str] = []

    if cls & _FEW_LEFT_CLASSES:
        tags.append("Few left")
        sold_out_known = True

    if not has_both_template_labels:
        # Safe to inspect non-hidden child spans when template dual-labels aren't present
        visible_parts: list[str] = []
        for child in btn.find_all(["span", "small", "em", "strong", "div"]):
            if not _is_tag_hidden(child):
                visible_parts.append(child.get_text(" ", strip=True).lower())
        visible_text = " ".join(visible_parts)
        if not sold_out and "sold out" in visible_text:
            sold_out = True
            sold_out_known = True
        if "last few" in visible_text and "Few left" not in tags:
            tags.append("Few left")
            sold_out_known = True
    else:
        # When both labels exist in DOM, we know the button is NOT sold out unless it carries a sold-out class
        if not sold_out:
            sold_out_known = True

    if re.search(r"\bsubtitled\b|\bsubs\b|\bhoh\b|\bcaptioned\b", raw_low):
        tags.append("SUB")
    if "35mm" in raw_low:
        tags.append("35mm")
    if "70mm" in raw_low:
        tags.append("70mm")
    return sold_out, sold_out_known, " · ".join(tags)


def _fetch_programme_meta(session: requests.Session, url: str) -> tuple[str, list[str], str, Optional[int]]:
    try:
        r = session.get(url, timeout=15)
        if r.status_code != 200:
            return "", [], "", None
        soup = BeautifulSoup(r.text, "lxml")

        title = ""
        h1 = soup.select_one("main h1, .programme-header h1, h1")
        if h1:
            title = clean_display_title(h1.get_text(" ", strip=True))
        if not title:
            og_t = soup.find("meta", property="og:title")
            if og_t and og_t.get("content"):
                title = re.sub(r"\s*[-|–]\s*Castle\b.*$", "", og_t["content"], flags=re.IGNORECASE).strip()

        posters: list[str] = []
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            posters.append(urljoin(url, og["content"]))
        for img in soup.select(".film-poster img, .programme-image img, main picture img, article img"):
            if "bbfc" in (img.get("src") or "").lower():
                continue
            src = img.get("src") or img.get("data-src")
            if src:
                full = urljoin(url, src)
                if full not in posters:
                    posters.append(full)

        text = soup.get_text(" ", strip=True)
        cert, runtime = extract_cert_and_runtime(text[:3000])
        return title, posters, cert, runtime
    except Exception as exc:
        print(f"  [castle] Programme fetch failed for {url}: {exc}")
        return "", [], "", None


def parse_castle_calendar_html(html: str, target_dates: list[date]) -> list[FilmEntry]:
    target_iso = {d.isoformat() for d in target_dates}
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one("#slim-tiles") or soup
    grouped: dict[tuple[str, str], FilmEntry] = {}
    current_date: Optional[date] = None

    for el in root.find_all(["h2", "h3", "h4", "div"]):
        classes = set(el.get("class") or [])
        if el.name in ("h2", "h3", "h4"):
            heading_text = el.get_text(" ", strip=True)
            if "date" in classes or (len(heading_text) <= 40 and parse_flexible_date(heading_text, target_dates) is not None):
                current_date = parse_flexible_date(heading_text, target_dates)
            continue

        if el.name == "div" and "programme-tile" in classes:
            if current_date is None:
                continue
            d_iso = current_date.isoformat()
            if d_iso not in target_iso:
                continue

            prog_link = el.select_one("a[href*='/programme/']")
            href = urljoin(BASE_URL, prog_link["href"]) if prog_link and prog_link.get("href") else CALENDAR_URL
            prog_id = el.get("data-prog-id") or href
            title = _extract_tile_title(el, href)
            if not title:
                continue

            poster_candidates = _extract_tile_poster(el)
            cert = _extract_tile_cert(el)
            buttons = el.select(".film-times a.performance-button, a.performance-button, a[href*='/bookings/']")
            if not buttons:
                continue

            key = (d_iso, str(prog_id))
            entry = grouped.setdefault(
                key,
                FilmEntry(
                    date=d_iso,
                    title=title,
                    url=href,
                    poster_url=poster_candidates[0] if poster_candidates else None,
                    poster_candidates=poster_candidates,
                    certificate=cert,
                ),
            )
            for btn in buttons:
                btn_text = btn.get_text(" ", strip=True)
                direct_text = " ".join(t.strip() for t in btn.find_all(string=True, recursive=False)).strip()
                hhmm = normalize_time_hhmm(direct_text) or normalize_time_hhmm(btn_text)
                if not hhmm:
                    continue
                book_url = urljoin(BASE_URL, btn.get("href") or href)
                sold_out, sold_out_known, fmt = _extract_showtime_status_and_format(btn)
                if not any(st.time == hhmm for st in entry.showtimes):
                    entry.showtimes.append(
                        Showtime(
                            time=hhmm,
                            url=book_url,
                            format=fmt,
                            sold_out=sold_out,
                            sold_out_known=sold_out_known,
                        )
                    )

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    return [e for e in entries if e.showtimes and e.date in target_iso]


def scrape_castle(target_dates: list[date]) -> list[FilmEntry]:
    """Scrape The Castle Cinema (Hackney) calendar HTML (#slim-tiles) + programme pages."""
    session = requests.Session()
    session.headers.update(HEADERS)

    resp = session.get(CALENDAR_URL, timeout=25)
    resp.raise_for_status()
    entries = parse_castle_calendar_html(resp.text, target_dates)

    meta_cache: dict[str, tuple[str, list[str], str, Optional[int]]] = {}
    unique_urls = sorted({e.url for e in entries if e.url and "/programme/" in e.url})
    for purl in unique_urls[:45]:
        meta_cache[purl] = _fetch_programme_meta(session, purl)
        time.sleep(0.15)

    for e in entries:
        if e.url in meta_cache:
            full_title, posters, cert, runtime = meta_cache[e.url]
            if full_title:
                e.title = full_title
            if posters:
                merged = list(posters)
                for old in e.all_poster_urls():
                    if old not in merged:
                        merged.append(old)
                e.poster_url = merged[0]
                e.poster_candidates = merged
            if cert and not e.certificate:
                e.certificate = cert
            if runtime and not e.runtime_mins:
                e.runtime_mins = runtime

    print(f"[castle] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries
