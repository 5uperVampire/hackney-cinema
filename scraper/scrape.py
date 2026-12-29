from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

# Ensure sibling imports work regardless of working directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from artwork import prune_old_posters, resolve_and_share_artwork
from cinemas.castle import scrape_castle
from cinemas.picturehouse import scrape_picturehouse
from cinemas.rio import scrape_rio
from cinemas.vue import scrape_vue
from common import (
    LONDON_TZ,
    FilmEntry,
    Showtime,
    format_day_label,
    get_8_day_window,
    sort_key,
    sorted_cinemas_config,
)

REPO_ROOT = os.path.dirname(SCRIPT_DIR)
DOCS_DIR = os.path.join(REPO_ROOT, "docs")
OUTPUT_JSON = os.path.join(DOCS_DIR, "listings.json")
POSTERS_DIR = os.path.join(DOCS_DIR, "posters")

SCRAPERS = {
    "castle": scrape_castle,
    "picturehouse": scrape_picturehouse,
    "rio": scrape_rio,
    "vue": scrape_vue,
}


def _load_previous_listings() -> dict:
    if not os.path.exists(OUTPUT_JSON):
        return {}
    try:
        with open(OUTPUT_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _carry_forward_cinema(prev_data: dict, cid: str, target_iso: set[str]) -> list[FilmEntry]:
    """Keep previous still-valid dates for a cinema that temporarily errored today."""
    restored: list[FilmEntry] = []
    for day in prev_data.get("days") or []:
        d_iso = day.get("date")
        if d_iso not in target_iso:
            continue
        for c in day.get("cinemas") or []:
            if c.get("id") != cid:
                continue
            for fm in c.get("films") or []:
                showtimes = [
                    Showtime(
                        time=st.get("time", ""),
                        url=st.get("url", ""),
                        format=st.get("format", ""),
                    )
                    for st in (fm.get("showtimes") or [])
                    if st.get("time")
                ]
                if not showtimes:
                    continue
                entry = FilmEntry(
                    date=d_iso,
                    title=fm.get("title", ""),
                    url=fm.get("url", ""),
                    certificate=fm.get("certificate", ""),
                    runtime_mins=fm.get("runtime_mins"),
                    showtimes=showtimes,
                    poster=fm.get("poster"),
                    poster_source=fm.get("poster_source"),
                )
                restored.append(entry)
    return restored


def main() -> None:
    now_london = datetime.now(LONDON_TZ)
    target_dates = get_8_day_window(now_london)
    today = target_dates[0]
    target_iso = {d.isoformat() for d in target_dates}

    cinemas = sorted_cinemas_config()
    cinema_sites = {c["id"]: c["website"] for c in cinemas}
    prev_data = _load_previous_listings()

    cinema_entries: dict[str, list[FilmEntry]] = {}
    cinema_status: dict[str, tuple[str, str | None]] = {}

    print(f"=== Hackney Cinema scrape started at {now_london.isoformat()} ===")
    print(f"Window (8 days): {target_dates[0]} -> {target_dates[-1]}")

    for c in cinemas:
        cid = c["id"]
        print(f"\n--- Scraping {c['name']} ({cid}) ---")
        try:
            entries = SCRAPERS[cid](target_dates)
            if entries:
                cinema_entries[cid] = entries
                cinema_status[cid] = ("ok", None)
            else:
                # Preserve previous valid dates if today's scrape unexpectedly came back blank
                carried = _carry_forward_cinema(prev_data, cid, target_iso)
                if carried:
                    cinema_entries[cid] = carried
                    cinema_status[cid] = ("stale", "Scrape returned 0 screenings; showing previous cached listings.")
                    print(f"[{cid}] Returned 0 entries; carried forward {len(carried)} cached entries.")
                else:
                    cinema_entries[cid] = []
                    cinema_status[cid] = ("empty", "No screenings found in the next 8 days.")
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            print(f"[{cid}] ERROR: {err_msg}")
            carried = _carry_forward_cinema(prev_data, cid, target_iso)
            if carried:
                cinema_entries[cid] = carried
                cinema_status[cid] = ("stale", f"Temporary error ({err_msg}); showing previous cached listings.")
            else:
                cinema_entries[cid] = []
                cinema_status[cid] = ("error", err_msg)

    # Download & share poster artwork across all 4 cinemas
    keep_posters = resolve_and_share_artwork(cinema_entries, cinema_sites, POSTERS_DIR)
    # Also keep any poster files carried forward from stale cinemas
    for entries in cinema_entries.values():
        for e in entries:
            if e.poster:
                keep_posters.add(os.path.basename(e.poster))
    prune_old_posters(POSTERS_DIR, keep_posters)

    # Build cinema meta
    cinemas_meta = []
    for c in cinemas:
        cid = c["id"]
        st, err = cinema_status[cid]
        unique_films = {e.match_key_val for e in cinema_entries.get(cid, []) if e.match_key_val}
        cinemas_meta.append({
            "id": cid,
            "name": c["name"],
            "sort_name": sort_key(c["name"]),
            "subtitle": c["subtitle"],
            "website": c["website"],
            "status": st,
            "error": err,
            "film_count": len(unique_films),
        })

    # Assemble 8-day structure; every day has all 4 cinemas in alphabetical order ignoring 'The'
    days_payload = []
    for d in target_dates:
        d_iso = d.isoformat()
        label, short_date = format_day_label(d, today)
        day_cinemas = []
        for c in cinemas:
            cid = c["id"]
            st, err = cinema_status[cid]
            day_films = [e for e in cinema_entries.get(cid, []) if e.date == d_iso]
            day_films.sort(key=lambda e: (e.sort_key_val, e.title.casefold()))
            day_cinemas.append({
                "id": cid,
                "name": c["name"],
                "subtitle": c["subtitle"],
                "website": c["website"],
                "status": st,
                "error": err,
                "films": [
                    {
                        "title": f.title,
                        "sort_key": f.sort_key_val,
                        "match_key": f.match_key_val,
                        "poster": f.poster,
                        "poster_source": f.poster_source,
                        "certificate": f.certificate,
                        "runtime_mins": f.runtime_mins,
                        "url": f.url,
                        "showtimes": [
                            {"time": s.time, "format": s.format, "url": s.url}
                            for s in sorted(f.showtimes, key=lambda x: x.time)
                        ],
                    }
                    for f in day_films
                ],
            })
        days_payload.append({
            "date": d_iso,
            "label": label,
            "short_date": short_date,
            "cinemas": day_cinemas,
        })

    statuses = {s for s, _ in cinema_status.values()}
    overall_status = "ok" if statuses == {"ok"} else ("error" if statuses == {"error"} else "partial")

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "timezone": "Europe/London",
        "date_range": [d.isoformat() for d in target_dates],
        "status": overall_status,
        "cinemas_meta": cinemas_meta,
        "days": days_payload,
    }

    os.makedirs(DOCS_DIR, exist_ok=True)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"\n=== Done! Wrote {OUTPUT_JSON} (status: {overall_status}) ===")


if __name__ == "__main__":
    main()
