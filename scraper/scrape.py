from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from artwork import prune_old_posters, resolve_and_share_artwork
from cinemas.castle import scrape_castle
from cinemas.picturehouse import scrape_picturehouse
from cinemas.rio import scrape_rio
from cinemas.vue import scrape_vue
from clusterflick import scrape_clusterflick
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

DIRECT_SCRAPERS = {
    "castle": scrape_castle,
    "picturehouse": scrape_picturehouse,
    "rio": scrape_rio,
    "vue": scrape_vue,
}

ATTRIBUTION_TEXT = "Screening data from Clusterflick (CC BY 4.0)"
ATTRIBUTION_URL = "https://clusterflick.com"


def _load_previous_listings() -> dict:
    if not os.path.exists(OUTPUT_JSON):
        return {}
    try:
        with open(OUTPUT_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _carry_forward_cinema(prev_data: dict, cid: str, target_iso: set[str]) -> list[FilmEntry]:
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
                        sold_out=bool(st.get("sold_out", False)),
                        sold_out_known=bool(st.get("sold_out", False)),
                    )
                    for st in (fm.get("showtimes") or [])
                    if st.get("time")
                ]
                if not showtimes:
                    continue
                restored.append(
                    FilmEntry(
                        date=d_iso,
                        title=fm.get("title", ""),
                        url=fm.get("url", ""),
                        certificate=fm.get("certificate", ""),
                        runtime_mins=fm.get("runtime_mins"),
                        showtimes=showtimes,
                        poster=fm.get("poster"),
                        poster_source=fm.get("poster_source"),
                    )
                )
    return restored


def _enrich_from_direct(primary_entries: dict[str, list[FilmEntry]], direct_entries: dict[str, list[FilmEntry]]) -> None:
    """
    Share poster candidates, missing certs/runtimes, and explicit sold-out status
    (when Clusterflick didn't supply availability) from direct cinema pages.
    """
    # Index poster candidates and meta by normalized match_key across all direct cinemas
    shared_posters: dict[str, list[str]] = {}
    shared_cert: dict[str, str] = {}
    shared_runtime: dict[str, int] = {}
    # Index venue-specific showtime availability: (cid, date, match_key, time) -> (sold_out, sold_out_known)
    venue_avail: dict[tuple[str, str, str, str], tuple[bool, bool]] = {}

    for cid, entries in direct_entries.items():
        for e in entries:
            mk = e.match_key_val
            if not mk:
                continue
            bucket = shared_posters.setdefault(mk, [])
            for u in e.all_poster_urls():
                if u not in bucket:
                    bucket.append(u)
            if e.certificate and mk not in shared_cert:
                shared_cert[mk] = e.certificate
            if e.runtime_mins and mk not in shared_runtime:
                shared_runtime[mk] = e.runtime_mins
            for st in e.showtimes:
                if st.sold_out_known:
                    venue_avail[(cid, e.date, mk, st.time)] = (st.sold_out, True)

    for cid, entries in primary_entries.items():
        for e in entries:
            mk = e.match_key_val
            if not mk:
                continue
            # Prefer direct cinema posters when matching across venues (since Clusterflick doesn't host posters)
            extra = shared_posters.get(mk) or []
            if extra:
                merged = list(e.all_poster_urls())
                for u in extra:
                    if u not in merged:
                        merged.append(u)
                e.poster_url = merged[0]
                e.poster_candidates = merged
            if not e.certificate and mk in shared_cert:
                e.certificate = shared_cert[mk]
            if not e.runtime_mins and mk in shared_runtime:
                e.runtime_mins = shared_runtime[mk]
            for st in e.showtimes:
                if not st.sold_out_known:
                    hit = venue_avail.get((cid, e.date, mk, st.time))
                    if hit:
                        st.sold_out, st.sold_out_known = hit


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
    cinema_source: dict[str, str] = {}

    print(f"=== Hackney Cinema scrape started at {now_london.isoformat()} ===")
    print(f"Window (8 days): {target_dates[0]} -> {target_dates[-1]}")

    # 1. Primary timetable source: Clusterflick (CC BY 4.0) — avoids Vue Cloudflare block!
    cf_results: dict[str, list[FilmEntry]] = {}
    cf_updated: str | None = None
    try:
        print("\n--- Fetching Clusterflick CC BY 4.0 datasets ---")
        cf_results, cf_updated = scrape_clusterflick(cinemas, target_dates)
    except Exception as exc:
        print(f"[clusterflick] ERROR: {type(exc).__name__}: {exc}")

    # 2. Direct cinema scrapers: run Castle, Picturehouse & Rio to harvest poster artwork
    #    (plus Castle's fixed sold-out detection & fallback if Clusterflick lacks any venue).
    #    Only hit Vue directly if Clusterflick returned nothing for Vue.
    direct_results: dict[str, list[FilmEntry]] = {}
    direct_errors: dict[str, str] = {}

    for c in cinemas:
        cid = c["id"]
        need_fallback = cid not in cf_results or not cf_results[cid]
        if cid == "vue" and not need_fallback:
            print(f"\n--- Skipping direct Vue scrape (Clusterflick supplied {len(cf_results['vue'])} entries) ---")
            continue
        purpose = "fallback" if need_fallback else "artwork/availability enrichment"
        print(f"\n--- Direct scrape for {c['name']} ({cid}) [{purpose}] ---")
        try:
            direct_results[cid] = DIRECT_SCRAPERS[cid](target_dates)
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            direct_errors[cid] = err_msg
            print(f"[{cid}] Direct scrape error: {err_msg}")

    # 3. Choose final listings per cinema (Clusterflick -> Direct -> Stale cache)
    used_clusterflick = False
    for c in cinemas:
        cid = c["id"]
        if cf_results.get(cid):
            cinema_entries[cid] = cf_results[cid]
            cinema_status[cid] = ("ok", None)
            cinema_source[cid] = "clusterflick"
            used_clusterflick = True
        elif direct_results.get(cid):
            cinema_entries[cid] = direct_results[cid]
            cinema_status[cid] = ("ok", None)
            cinema_source[cid] = "direct"
        else:
            carried = _carry_forward_cinema(prev_data, cid, target_iso)
            err_msg = direct_errors.get(cid) or "No screenings found in the next 8 days."
            if carried:
                cinema_entries[cid] = carried
                cinema_status[cid] = ("stale", f"Temporary issue ({err_msg}); showing previous cached listings.")
                cinema_source[cid] = "cached"
                print(f"[{cid}] Carried forward {len(carried)} cached entries.")
            else:
                cinema_entries[cid] = []
                cinema_status[cid] = ("error" if cid in direct_errors else "empty", err_msg)
                cinema_source[cid] = "none"

    # 4. Attach poster artwork, missing metadata, and availability from direct scrapers across ALL 4 venues
    _enrich_from_direct(cinema_entries, direct_results)

    # 5. Download one optimized portrait JPEG per film and share it across cinemas (including Vue!)
    keep_posters = resolve_and_share_artwork(cinema_entries, cinema_sites, POSTERS_DIR)
    for entries in cinema_entries.values():
        for e in entries:
            if e.poster:
                keep_posters.add(os.path.basename(e.poster))
    prune_old_posters(POSTERS_DIR, keep_posters)

    # 6. Build cinemas_meta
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
            "source": cinema_source[cid],
            "status": st,
            "error": err,
            "film_count": len(unique_films),
        })

    # 7. Assemble 8-day payload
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
                "source": cinema_source[cid],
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
                            {
                                "time": s.time,
                                "format": s.format,
                                "url": s.url,
                                "sold_out": bool(s.sold_out),
                            }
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
        "clusterflick_updated_at": cf_updated,
        "attribution": ATTRIBUTION_TEXT if used_clusterflick else "Cinema website listings",
        "attribution_url": ATTRIBUTION_URL if used_clusterflick else "",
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

    print(f"\n=== Done! Wrote {OUTPUT_JSON} (status: {overall_status}, sources: {cinema_source}) ===")


if __name__ == "__main__":
    main()
