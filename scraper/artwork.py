from __future__ import annotations

import hashlib
import io
import os
import re
from typing import Optional
from urllib.parse import urlparse

import requests
from PIL import Image

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
}

MIN_IMAGE_WIDTH = 100
MAX_IMAGE_WIDTH = 480


def _looks_like_bad_image(url: str) -> bool:
    u = url.lower()
    return any(
        tok in u
        for tok in (
            "placeholder",
            "default-poster",
            "no-image",
            "icon-no-image",
            "blank.",
            "spacer.",
            "/bbfc/",
            "bbfc_",
            "film-rating",
            "/static/images/menu",
            "/static/images/cross",
            "instagram",
            "facebook",
            "twitter",
            "logo",
        )
    )


def _fetch_optimized_bytes(url: str, referer: str) -> Optional[tuple[bytes, bool]]:
    """Download image URL, optimize to JPEG bytes, return (jpeg_bytes, is_portrait)."""
    if not url or not url.startswith(("http://", "https://")) or _looks_like_bad_image(url):
        return None
    headers = dict(BROWSER_HEADERS)
    if referer:
        parsed = urlparse(referer)
        headers["Referer"] = f"{parsed.scheme}://{parsed.netloc}/"
    try:
        resp = requests.get(url, headers=headers, timeout=15, allow_redirects=True)
        if resp.status_code != 200 or not resp.content:
            return None
        content_type = resp.headers.get("Content-Type", "").lower()
        if "svg" in content_type or "html" in content_type:
            return None
        img = Image.open(io.BytesIO(resp.content))
        if img.width < MIN_IMAGE_WIDTH or img.height < MIN_IMAGE_WIDTH:
            return None
        is_portrait = img.height >= img.width * 1.05
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            bg = Image.new("RGB", img.size, (20, 20, 22))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        if img.width > MAX_IMAGE_WIDTH:
            ratio = MAX_IMAGE_WIDTH / float(img.width)
            new_h = max(1, int(img.height * ratio))
            img = img.resize((MAX_IMAGE_WIDTH, new_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82, optimize=True)
        return buf.getvalue(), is_portrait
    except Exception as exc:
        print(f"  [artwork] Failed downloading {url}: {exc}")
        return None


def _save_jpeg(data: bytes, out_dir: str, match_key: str) -> str:
    key_hash = hashlib.sha1(match_key.encode("utf-8")).hexdigest()[:8]
    img_hash = hashlib.sha1(data).hexdigest()[:6]
    filename = f"{key_hash}-{img_hash}.jpg"
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, filename)
    with open(out_path, "wb") as f:
        f.write(data)
    return f"posters/{filename}"


def _tmdb_fallback(title: str, api_key: str) -> Optional[str]:
    try:
        clean = re.sub(r"\s*\([^)]*\)", "", title).strip()
        resp = requests.get(
            "https://api.themoviedb.org/3/search/movie",
            params={"api_key": api_key, "query": clean, "region": "GB"},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        results = resp.json().get("results") or []
        for item in results:
            poster_path = item.get("poster_path")
            if poster_path:
                return f"https://image.tmdb.org/t/p/w500{poster_path}"
    except Exception as exc:
        print(f"  [artwork] TMDB fallback failed for '{title}': {exc}")
    return None


def resolve_and_share_artwork(cinema_entries: dict[str, list], cinema_sites: dict[str, str], posters_dir: str) -> set[str]:
    """
    Collect candidate poster URLs across all 4 cinemas keyed by normalized match_key.
    Prefer portrait posters (matching the app's 2:3 slots) and reuse one JPEG across venues.
    """
    candidates: dict[str, list[tuple[str, str, str]]] = {}
    all_keys: dict[str, str] = {}

    for cid, entries in cinema_entries.items():
        for entry in entries:
            mk = entry.match_key_val
            if not mk:
                continue
            if mk not in all_keys:
                all_keys[mk] = entry.title
            for url in entry.all_poster_urls():
                bucket = candidates.setdefault(mk, [])
                if not any(u == url for _, u, _ in bucket):
                    bucket.append((cid, url, entry.title))

    tmdb_key = os.environ.get("TMDB_API_KEY", "").strip()
    url_cache: dict[str, Optional[tuple[bytes, bool]]] = {}
    resolved: dict[str, tuple[str, str]] = {}
    referenced_files: set[str] = set()

    for mk, sample_title in all_keys.items():
        best_landscape: Optional[tuple[bytes, str]] = None
        picked: Optional[tuple[bytes, str]] = None

        for cid, url, _ in candidates.get(mk, []):
            if url not in url_cache:
                url_cache[url] = _fetch_optimized_bytes(url, cinema_sites.get(cid, ""))
            res = url_cache[url]
            if not res:
                continue
            data, is_portrait = res
            if is_portrait:
                picked = (data, cid)
                break
            if best_landscape is None:
                best_landscape = (data, cid)

        if picked is None and tmdb_key:
            tmdb_url = _tmdb_fallback(sample_title, tmdb_key)
            if tmdb_url:
                if tmdb_url not in url_cache:
                    url_cache[tmdb_url] = _fetch_optimized_bytes(tmdb_url, "https://www.themoviedb.org/")
                res = url_cache[tmdb_url]
                if res:
                    picked = (res[0], "tmdb")

        final = picked or best_landscape
        if final:
            data, src_cid = final
            rel = _save_jpeg(data, posters_dir, mk)
            resolved[mk] = (rel, src_cid)
            referenced_files.add(os.path.basename(rel))

    matched = 0
    for cid, entries in cinema_entries.items():
        for entry in entries:
            hit = resolved.get(entry.match_key_val)
            if hit:
                entry.poster, entry.poster_source = hit
                matched += 1
    print(f"[artwork] Downloaded {len(resolved)} unique posters; matched across {matched} day/film entries.")
    return referenced_files


def prune_old_posters(posters_dir: str, keep_filenames: set[str]) -> None:
    if not os.path.isdir(posters_dir):
        return
    removed = 0
    for fname in os.listdir(posters_dir):
        if fname == ".gitkeep" or fname in keep_filenames:
            continue
        if fname.endswith((".jpg", ".jpeg", ".png", ".webp")):
            try:
                os.remove(os.path.join(posters_dir, fname))
                removed += 1
            except OSError:
                pass
    if removed:
        print(f"[artwork] Pruned {removed} unreferenced poster files.")
