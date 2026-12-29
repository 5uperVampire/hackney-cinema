from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Optional
from urllib.parse import urljoin

import requests

from common import (
    LONDON_TZ,
    FilmEntry,
    Showtime,
    clean_display_title,
    extract_cert_and_runtime,
    normalize_time_hhmm,
    parse_flexible_date,
    parse_iso_datetime_london,
)

INDEX_URL = "https://clusterflick.com/datasets/index.json"
LATEST_URL = "https://clusterflick.com/datasets/latest.json"
HEADERS = {
    "User-Agent": "HackneyCinemaPersonalApp/1.1 (CC BY 4.0 consumer; https://clusterflick.com)",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-GB,en;q=0.9",
}

FORMAT_MAP = {
    "audio-described": "AD",
    "audio_described": "AD",
    "audiodescription": "AD",
    "ad": "AD",
    "subtitled": "SUB",
    "subtitles": "SUB",
    "subs": "SUB",
    "hoh": "SUB",
    "captioned": "SUB",
    "open-captioned": "SUB",
    "relaxed": "Relaxed",
    "parent-and-baby": "P&B",
    "parent_and_baby": "P&B",
    "silver-screen": "Silver",
    "silver": "Silver",
    "autism-friendly": "Relaxed",
    "dementia-friendly": "Relaxed",
    "q-and-a": "Q&A",
    "qa": "Q&A",
    "q&a": "Q&A",
    "35mm": "35mm",
    "70mm": "70mm",
    "imax": "IMAX",
    "4dx": "4DX",
    "3d": "3D",
    "4k": "4K",
    "vip": "VIP",
    "preview": "Preview",
}


def _norm_venue_text(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (val or "").lower()).strip()


def _match_target_cinema(label: str) -> Optional[str]:
    """
    Match a Clusterflick venue name/slug/URL to one of our 4 target cinema IDs,
    strictly avoiding similarly named venues (e.g. Castle Sidcup, Westfield White City).
    """
    t = _norm_venue_text(label)
    if not t:
        return None
    if "castle" in t and "sidcup" not in t and ("cinema" in t or "hackney" in t or "clapton" in t or "brooksby" in t or t.startswith("castle")):
        return "castle"
    if "hackney" in t and "picturehouse" in t:
        return "picturehouse"
    if re.search(r"\brio\b", t) and ("cinema" in t or "dalston" in t or "hackney" in t or "kingsland" in t or t == "rio" or t.startswith("rio ")):
        return "rio"
    if "stratford" in t and ("vue" in t or "westfield" in t):
        return "vue"
    return None


def _extract_json_url(obj: dict[str, Any], base_url: str) -> Optional[str]:
    """Find the per-venue JSON dataset URL inside an index.json venue entry."""
    direct_keys = (
        "json", "jsonUrl", "json_url", "screeningsJson", "datasetUrl", "dataset",
        "dataUrl", "data_url", "url", "href", "path", "file", "filePath",
    )
    for k in direct_keys:
        v = obj.get(k)
        if isinstance(v, str) and ".json" in v.lower():
            return urljoin(base_url, v.strip())

    # Nested dicts like files: { json: "venues/rio.json", ics: "venues/rio.ics" }
    for container_key in ("files", "formats", "links", "datasets", "downloads", "urls"):
        sub = obj.get(container_key)
        if isinstance(sub, dict):
            for sk, sv in sub.items():
                if isinstance(sv, str) and ".json" in sv.lower():
                    return urljoin(base_url, sv.strip())
                if isinstance(sv, dict):
                    nested = _extract_json_url(sv, base_url)
                    if nested:
                        return nested
        elif isinstance(sub, list):
            for item in sub:
                if isinstance(item, dict):
                    nested = _extract_json_url(item, base_url)
                    if nested:
                        return nested

    # Fallback: any string value ending in .json (skipping schema/index/latest)
    for k, v in obj.items():
        if isinstance(v, str) and v.strip().lower().endswith(".json"):
            if not any(x in v.lower() for x in ("index.json", "latest.json", "schema.json")):
                return urljoin(base_url, v.strip())
    return None


def _discover_venue_urls(index_data: Any, base_url: str) -> dict[str, tuple[str, str]]:
    """
    Walk index.json and return {cinema_id: (venue_label, json_url)}.
    Supports list of venue objects or dict keyed by venue slug/id.
    """
    found: dict[str, tuple[str, str]] = {}
    candidates_seen: list[str] = []

    def consider(obj: dict[str, Any], key_hint: str = ""):
        label_parts = [
            key_hint,
            str(obj.get("name") or ""),
            str(obj.get("title") or ""),
            str(obj.get("venueName") or ""),
            str(obj.get("slug") or ""),
            str(obj.get("id") or ""),
            str(obj.get("cinema") or ""),
        ]
        combined_label = " ".join(p for p in label_parts if p).strip()
        display_name = str(obj.get("name") or obj.get("title") or obj.get("venueName") or obj.get("slug") or key_hint).strip()
        json_url = _extract_json_url(obj, base_url)
        if not json_url:
            return
        if any(w in combined_label.lower() for w in ("castle", "hackney", "rio", "stratford", "vue", "picturehouse")):
            candidates_seen.append(f"{display_name} -> {json_url}")
        cid = _match_target_cinema(combined_label) or _match_target_cinema(json_url)
        if cid:
            # Prefer Hackney/Westfield if a better match arrives
            if cid not in found:
                found[cid] = (display_name, json_url)
            else:
                low = combined_label.lower()
                if (cid == "castle" and "hackney" in low) or (cid == "vue" and "westfield" in low):
                    found[cid] = (display_name, json_url)

    def walk(node: Any, key_hint: str = ""):
        if isinstance(node, dict):
            consider(node, key_hint)
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v, k if isinstance(v, dict) else "")
        elif isinstance(node, list):
            for el in node:
                if isinstance(el, dict):
                    walk(el, "")

    walk(index_data)

    if isinstance(index_data, dict):
        print(f"[clusterflick] index.json keys={list(index_data.keys())[:15]}")
    elif isinstance(index_data, list):
        print(f"[clusterflick] index.json list len={len(index_data)}")
    print(f"[clusterflick] matched {len(found)}/4 target venues: " + ", ".join(f"{k}='{v[0]}'" for k, v in sorted(found.items())))
    if len(found) < 4 and candidates_seen:
        print("[clusterflick] nearby venue candidates: " + " | ".join(candidates_seen[:15]))
    return found


def _parse_bool(val: Any) -> Optional[bool]:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes", "soldout", "sold out", "sold_out"):
            return True
        if low in ("false", "0", "no"):
            return False
    return None


def _parse_availability(obj: dict[str, Any]) -> tuple[bool, bool]:
    """Return (sold_out, sold_out_known) from a showing/performance dict."""
    for key in ("soldOut", "sold_out", "isSoldOut", "is_sold_out", "isFull", "full"):
        if key in obj and obj[key] is not None:
            b = _parse_bool(obj[key])
            if b is not None:
                return b, True

    # Status / availability text
    status_val = None
    for key in ("status", "availability", "bookingStatus", "booking_status", "ticketStatus", "state"):
        if key in obj and obj[key] is not None:
            status_val = obj[key]
            break
    if isinstance(status_val, dict):
        inner = _parse_availability(status_val)
        if inner[1]:
            return inner
        status_val = status_val.get("label") or status_val.get("status") or status_val.get("state")

    if isinstance(status_val, str) and status_val.strip():
        low = status_val.strip().lower()
        if any(t in low for t in ("sold out", "sold_out", "soldout", "full", "no seats")):
            return True, True
        if any(t in low for t in ("available", "on sale", "onsale", "booking", "few", "limited", "open", "selling")):
            return False, True

    for key in ("seatsAvailable", "seats_available", "remainingSeats", "remaining_seats", "ticketsRemaining"):
        if key in obj and obj[key] is not None:
            try:
                cnt = int(obj[key])
                return cnt <= 0, True
            except (TypeError, ValueError):
                pass

    for key in ("available", "isAvailable", "is_available"):
        if key in obj and obj[key] is not None:
            b = _parse_bool(obj[key])
            if b is not None:
                # Only treat explicit available=True reliably; available=False could be off-sale near start
                if b:
                    return False, True
                return True, True

    return False, False


def _extract_tags(obj: dict[str, Any], parent: Optional[dict[str, Any]] = None) -> str:
    tags: list[str] = []

    def add_tag(raw: str):
        s = raw.strip()
        if not s:
            return
        low = s.lower()
        if low in ("sold out", "soldout", "sold_out", "available", "standard", "2d", "normal", "general"):
            return
        mapped = FORMAT_MAP.get(low)
        if mapped:
            if mapped not in tags:
                tags.append(mapped)
            return
        # Handle concise readable format/screen tags
        if re.search(r"\b35mm\b", low) and "35mm" not in tags:
            tags.append("35mm")
        elif re.search(r"\b70mm\b", low) and "70mm" not in tags:
            tags.append("70mm")
        elif re.search(r"\bimax\b", low) and "IMAX" not in tags:
            tags.append("IMAX")
        elif re.search(r"\b4dx\b", low) and "4DX" not in tags:
            tags.append("4DX")
        elif re.search(r"\bsubtitled\b|\bopen captioned\b|\bcaptioned\b|\bhoh\b", low) and "SUB" not in tags:
            tags.append("SUB")
        elif re.search(r"\baudio desc", low) and "AD" not in tags:
            tags.append("AD")
        elif re.search(r"\bq\s*&\s*a\b", low) and "Q&A" not in tags:
            tags.append("Q&A")
        elif re.search(r"\brelaxed\b", low) and "Relaxed" not in tags:
            tags.append("Relaxed")
        elif re.search(r"\bfew left\b|\blast few\b|\blimited\b|\bselling fast\b", low) and "Few left" not in tags:
            tags.append("Few left")
        elif 1 < len(s) <= 8 and s.upper() in {"3D", "4K", "ATMOS", "DOLBY", "VIP", "SCREENX", "EPIC", "SUB", "AD"}:
            val = s.upper()
            if val not in tags:
                tags.append(val)

    def walk_attr(val: Any):
        if isinstance(val, str):
            for piece in re.split(r"[,;/|]", val):
                add_tag(piece)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    add_tag(item)
                elif isinstance(item, dict):
                    lbl = item.get("name") or item.get("label") or item.get("code") or item.get("type")
                    if isinstance(lbl, str):
                        add_tag(lbl)
        elif isinstance(val, dict):
            for k, v in val.items():
                if v is True:
                    add_tag(k)
                elif isinstance(v, str):
                    add_tag(v)

    for src in (obj, parent or {}):
        for key in (
            "format", "formats", "attributes", "attribute", "tags", "accessibility",
            "flags", "notes", "features", "labels", "bookingNotes", "statusText",
        ):
            if key in src and src[key] is not None:
                walk_attr(src[key])
        # Check direct boolean flags (e.g. subtitled: true)
        for flag_key, label in (
            ("subtitled", "SUB"),
            ("audioDescribed", "AD"),
            ("audio_described", "AD"),
            ("relaxed", "Relaxed"),
            ("qa", "Q&A"),
            ("qAndA", "Q&A"),
            ("fewLeft", "Few left"),
        ):
            if src.get(flag_key) is True and label not in tags:
                tags.append(label)

    return " · ".join(tags[:3])


def _extract_film_meta(obj: dict[str, Any]) -> tuple[str, str, Optional[str], str, Optional[int]]:
    """Return (title, url, poster_url, cert, runtime_mins)."""
    title = clean_display_title(str(obj.get("title") or obj.get("name") or obj.get("filmTitle") or obj.get("movieTitle") or ""))
    url = str(obj.get("url") or obj.get("infoUrl") or obj.get("info_url") or obj.get("pageUrl") or obj.get("link") or "").strip()
    poster = None
    for pk in ("poster", "posterUrl", "poster_url", "image", "imageUrl", "image_url", "artwork"):
        pv = obj.get(pk)
        if isinstance(pv, str) and pv.startswith(("http://", "https://")):
            poster = pv
            break
    cert = ""
    for ck in ("classification", "certificate", "cert", "rating", "bbfc"):
        cv = obj.get(ck)
        if isinstance(cv, str) and cv.strip():
            m = re.search(r"\b(U|PG|12A|12|15|18|R18|TBC)\b", cv, re.IGNORECASE)
            if m:
                cert = m.group(1).upper()
                break
    runtime = None
    for rk in ("duration", "runtime", "runtimeMins", "runtime_mins", "durationMinutes", "duration_minutes", "length", "runningTime"):
        rv = obj.get(rk)
        if rv is None or rv == "":
            continue
        if isinstance(rv, (int, float)):
            val = int(rv)
            # If value looks like seconds (e.g. 5400-24000), convert to minutes
            if 1800 <= val <= 24000:
                val = val // 60
            if 30 <= val <= 400:
                runtime = val
                break
        else:
            _, rt = extract_cert_and_runtime(str(rv))
            if rt:
                runtime = rt
                break
            m = re.search(r"\b(\d{2,3})\b", str(rv))
            if m and 30 <= int(m.group(1)) <= 400:
                runtime = int(m.group(1))
                break
    return title, url, poster, cert, runtime


def _extract_datetime(obj: dict[str, Any], target_dates: list[date], fallback_date: Optional[date] = None) -> tuple[Optional[date], Optional[str]]:
    """Extract (date_in_london, HH:MM_in_london) from a showing object."""
    dt_keys = (
        "time", "startTime", "start_time", "startsAt", "starts_at", "start",
        "datetime", "dateTime", "startDateTime", "start_date_time", "timestamp",
        "showtime", "showTime", "performanceTime", "when",
    )
    date_keys = ("date", "showDate", "show_date", "businessDate", "day")

    # 1. Try numeric epoch timestamp or full ISO datetime (handles Z / +00:00 -> Europe/London)
    for k in dt_keys:
        v = obj.get(k)
        if v is None or v == "":
            continue
        if isinstance(v, (int, float)) and v > 1_000_000_000:
            secs = v / 1000.0 if v > 10_000_000_000 else float(v)
            try:
                dt = datetime.fromtimestamp(secs, tz=LONDON_TZ)
                if dt.date() in set(target_dates):
                    return dt.date(), dt.strftime("%H:%M")
                return None, None
            except (ValueError, OSError):
                continue
        if isinstance(v, str):
            dt = parse_iso_datetime_london(v)
            if dt is not None:
                if dt.date() in set(target_dates):
                    return dt.date(), dt.strftime("%H:%M")
                return None, None

    # 2. Separate date + time fields
    d_obj = fallback_date
    for dk in date_keys:
        v = obj.get(dk)
        if v:
            parsed = parse_flexible_date(str(v), target_dates)
            if parsed:
                d_obj = parsed
                break
    hhmm = None
    for tk in dt_keys:
        v = obj.get(tk)
        if isinstance(v, str) and v.strip():
            hhmm = normalize_time_hhmm(v)
            if hhmm:
                break
    if d_obj and hhmm and d_obj in set(target_dates):
        return d_obj, hhmm
    return None, None


def _build_film_lookup(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for key in ("movies", "films", "events", "programmes", "titles"):
        val = data.get(key)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(v, dict):
                    lookup[str(k)] = v
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    for idk in ("id", "movieId", "filmId", "slug", "code", "key"):
                        if item.get(idk) is not None:
                            lookup[str(item[idk])] = item
    return lookup


def parse_venue_json(data: Any, venue_website: str, target_dates: list[date], label: str = "") -> list[FilmEntry]:
    """Parse a Clusterflick venue JSON file flexibly across common dataset shapes."""
    target_iso = {d.isoformat() for d in target_dates}
    grouped: dict[tuple[str, str], FilmEntry] = {}

    # Log concise schema info for debugging
    if isinstance(data, dict):
        keys = list(data.keys())[:15]
        print(f"[clusterflick:{label}] dict keys={keys}")
        for sample_k in ("performances", "showings", "screenings", "sessions", "movies", "films", "events", "days"):
            sv = data.get(sample_k)
            if isinstance(sv, list) and sv and isinstance(sv[0], dict):
                print(f"[clusterflick:{label}] {sample_k}[0] keys={list(sv[0].keys())[:15]}")
                break
            if isinstance(sv, dict) and sv:
                first_k = next(iter(sv))
                fv = sv[first_k]
                if isinstance(fv, dict):
                    print(f"[clusterflick:{label}] {sample_k}[{first_k}] keys={list(fv.keys())[:15]}")
                break
    elif isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            print(f"[clusterflick:{label}] list len={len(data)}, [0] keys={list(first.keys())[:15]}")

    film_lookup = _build_film_lookup(data) if isinstance(data, dict) else {}

    def record_showing(
        showing: dict[str, Any],
        film_meta: Optional[dict[str, Any]] = None,
        fallback_date: Optional[date] = None,
    ):
        # Resolve linked movie metadata if showing references an id
        resolved_film = film_meta
        if resolved_film is None:
            for fk in ("movie", "film", "event", "programme"):
                if isinstance(showing.get(fk), dict):
                    resolved_film = showing[fk]
                    break
        if resolved_film is None and film_lookup:
            for rk in ("movieId", "movie_id", "filmId", "film_id", "eventId", "event_id", "showingId"):
                ref = showing.get(rk)
                if ref is not None and str(ref) in film_lookup:
                    resolved_film = film_lookup[str(ref)]
                    break

        s_title, s_url, s_poster, s_cert, s_rt = _extract_film_meta(showing)
        if resolved_film:
            f_title, f_url, f_poster, f_cert, f_rt = _extract_film_meta(resolved_film)
        else:
            f_title = f_url = f_cert = ""
            f_poster = None
            f_rt = None

        title = s_title or f_title
        if not title:
            return

        d_obj, hhmm = _extract_datetime(showing, target_dates, fallback_date=fallback_date)
        if not d_obj or not hhmm:
            return
        d_iso = d_obj.isoformat()
        if d_iso not in target_iso:
            return

        film_url = f_url or s_url or venue_website
        book_url = str(
            showing.get("bookingUrl")
            or showing.get("booking_url")
            or showing.get("bookUrl")
            or showing.get("bookingLink")
            or showing.get("ticketsUrl")
            or showing.get("url")
            or showing.get("link")
            or film_url
        ).strip()
        if book_url and not book_url.startswith(("http://", "https://")):
            book_url = urljoin(venue_website, book_url)

        poster = s_poster or f_poster
        cert = s_cert or f_cert
        runtime = s_rt or f_rt
        sold_out, sold_out_known = _parse_availability(showing)
        fmt = _extract_tags(showing, parent=resolved_film)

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
        if cert and not entry.certificate:
            entry.certificate = cert
        if runtime and not entry.runtime_mins:
            entry.runtime_mins = runtime

        existing = next((st for st in entry.showtimes if st.time == hhmm and st.format == fmt), None)
        if existing is None:
            entry.showtimes.append(
                Showtime(
                    time=hhmm,
                    url=book_url,
                    format=fmt,
                    sold_out=sold_out,
                    sold_out_known=sold_out_known,
                )
            )
        elif sold_out_known and not existing.sold_out_known:
            existing.sold_out = sold_out
            existing.sold_out_known = True

    def walk_container(node: Any, fallback_date: Optional[date] = None, active_film: Optional[dict[str, Any]] = None):
        if isinstance(node, list):
            for el in node:
                if not isinstance(el, dict):
                    continue
                # If this element has nested showings/performances, treat it as a film object
                nested_key = next(
                    (k for k in ("performances", "showings", "screenings", "sessions") if isinstance(el.get(k), list)),
                    None,
                )
                if nested_key:
                    walk_container(el[nested_key], fallback_date=fallback_date, active_film=el)
                elif isinstance(el.get("days"), list):
                    walk_container(el["days"], fallback_date=fallback_date, active_film=active_film)
                else:
                    record_showing(el, film_meta=active_film, fallback_date=fallback_date)
        elif isinstance(node, dict):
            # Date-keyed dict like {"2026-12-29": [...]}
            date_keys_found = [k for k in node.keys() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(k))]
            if date_keys_found:
                for dk in date_keys_found:
                    d_parsed = parse_flexible_date(dk, target_dates)
                    if d_parsed:
                        walk_container(node[dk], fallback_date=d_parsed, active_film=active_film)
                return

            # Day wrapper object: {"date": "2026-12-29", "films": [...] / "performances": [...]}
            local_date = fallback_date
            if node.get("date"):
                parsed = parse_flexible_date(str(node["date"]), target_dates)
                if parsed:
                    local_date = parsed

            for list_key in ("performances", "showings", "screenings", "sessions", "events", "movies", "films", "days", "items", "data"):
                val = node.get(list_key)
                if isinstance(val, list) and val:
                    walk_container(val, fallback_date=local_date, active_film=active_film)
                    return
                if isinstance(val, dict) and val:
                    # Only recurse into movie dict if no flat performances key existed
                    if list_key in ("movies", "films", "data"):
                        for _, sub in val.items():
                            if isinstance(sub, dict):
                                walk_container([sub], fallback_date=local_date, active_film=active_film)
                        return

    walk_container(data)

    entries = list(grouped.values())
    for e in entries:
        e.showtimes.sort(key=lambda s: s.time)
    print(f"[clusterflick:{label}] Found {len(entries)} film-day entries across {len({e.date for e in entries})} days.")
    return entries


def scrape_clusterflick(cinemas: list[dict[str, str]], target_dates: list[date]) -> tuple[dict[str, list[FilmEntry]], Optional[str]]:
    """
    Fetch Clusterflick's public CC BY 4.0 datasets for all matched cinemas.
    Returns ({cinema_id: [FilmEntry, ...]}, latest_updated_str).
    """
    session = requests.Session()
    session.headers.update(HEADERS)
    latest_updated: Optional[str] = None

    try:
        lr = session.get(LATEST_URL, timeout=15)
        if lr.status_code == 200:
            ldata = lr.json()
            if isinstance(ldata, dict):
                latest_updated = str(
                    ldata.get("updatedAt") or ldata.get("updated_at") or ldata.get("generatedAt") or ldata.get("timestamp") or ""
                ).strip() or None
                print(f"[clusterflick] latest.json keys={list(ldata.keys())[:10]} updated={latest_updated}")
    except Exception as exc:
        print(f"[clusterflick] latest.json check skipped ({exc})")

    idx_resp = session.get(INDEX_URL, timeout=25)
    idx_resp.raise_for_status()
    index_data = idx_resp.json()
    venue_map = _discover_venue_urls(index_data, INDEX_URL)

    results: dict[str, list[FilmEntry]] = {}
    for c in cinemas:
        cid = c["id"]
        if cid not in venue_map:
            print(f"[clusterflick:{cid}] Venue not found in index.json.")
            continue
        venue_label, json_url = venue_map[cid]
        try:
            print(f"[clusterflick:{cid}] Fetching '{venue_label}' from {json_url}")
            vr = session.get(json_url, timeout=25)
            vr.raise_for_status()
            vdata = vr.json()
            entries = parse_venue_json(vdata, c["website"], target_dates, label=cid)
            if entries:
                results[cid] = entries
        except Exception as exc:
            print(f"[clusterflick:{cid}] ERROR fetching/parsing {json_url}: {exc}")

    return results, latest_updated
