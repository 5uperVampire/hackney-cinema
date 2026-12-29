from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

LONDON_TZ = ZoneInfo("Europe/London")

CINEMAS_CONFIG = [
    {
        "id": "castle",
        "name": "The Castle Cinema",
        "subtitle": "Chatsworth Road, Hackney",
        "website": "https://thecastlecinema.com/calendar/",
    },
    {
        "id": "picturehouse",
        "name": "Hackney Picturehouse",
        "subtitle": "Mare Street, Hackney",
        "website": "https://www.picturehouses.com/cinema/hackney-picturehouse",
    },
    {
        "id": "rio",
        "name": "Rio Cinema",
        "subtitle": "Kingsland Road, Hackney",
        "website": "https://riocinema.org.uk/Rio.dll/WhatsOn",
    },
    {
        "id": "vue",
        "name": "Vue Westfield Stratford",
        "subtitle": "Westfield Stratford City",
        "website": "https://www.myvue.com/cinema/westfield-stratford-city/whats-on",
    },
]

_WORD_NUMERALS = {
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

_NOISE_PREFIX_RE = re.compile(
    r"^(?:preview|q&a|special screening|silver screenings?|parent\s*&\s*baby|"
    r"parent and baby|carers\s*(?:&|and)\s*babies|toddler time|autism friendly|"
    r"subtitled|captioned|relaxed screening|dementia friendly|watch party|"
    r"members['’]? screening|family flicks|kids club|classic|restoration|"
    r"4k restoration|nt live|roh live|met opera)\s*[:\-–—]\s*",
    re.IGNORECASE,
)

_TRAILING_TAG_RE = re.compile(
    r"\s*[\(\[](?:q&a|subtitled|subs|captioned|hoh|ad|relaxed|parent\s*&\s*baby|"
    r"silver screenings?|autism friendly|35mm|70mm|4k|imax|2d|3d|4dx|vip|preview|"
    r"encore|live|recorded|u|pg|12a|12|15|18|r18|tbc|\d{4})[\)\]]\s*",
    re.IGNORECASE,
)


def get_8_day_window(now: Optional[datetime] = None) -> list[date]:
    """Return today through the same day next week (8 dates) in Europe/London."""
    current = (now or datetime.now(LONDON_TZ)).astimezone(LONDON_TZ).date()
    return [current + timedelta(days=i) for i in range(8)]


def format_day_label(d: date, today: date) -> tuple[str, str]:
    """Return (primary_label, short_date) e.g. ('Today', 'Tue 29 Dec')."""
    try:
        short = d.strftime("%a %-d %b")
    except ValueError:
        short = f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"
    diff = (d - today).days
    if diff == 0:
        return "Today", short
    if diff == 1:
        return "Tomorrow", short
    return d.strftime("%A"), short


def strip_leading_article(text: str) -> str:
    """Strip leading 'The ', 'A ', or 'An ' for alphabetical sorting."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    return re.sub(r"^(?:the|a|an)\s+", "", cleaned, flags=re.IGNORECASE).strip()


def sort_key(title: str) -> str:
    """Case-insensitive alphabetical sort key ignoring leading articles."""
    return strip_leading_article(title).casefold()


def clean_display_title(raw_title: str) -> str:
    """Tidy whitespace in film titles."""
    return re.sub(r"\s+", " ", (raw_title or "")).strip()


def normalize_match_key(title: str) -> str:
    """
    Normalize titles so minor differences across cinemas match the same film poster.
    Example: 'DUNE: PART 3' and 'Dune: Part Three' -> 'dune part 3'.
    """
    t = (title or "").strip()
    for _ in range(3):
        updated = _NOISE_PREFIX_RE.sub("", t).strip()
        if updated == t:
            break
        t = updated
    t = _TRAILING_TAG_RE.sub(" ", t)
    t = re.sub(r"\s+(?:\+|with)\s+q&a.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+[-–—]\s+(?:preview|q&a|special screening).*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+(?:2d|3d|imax|4k|35mm|70mm)$", "", t, flags=re.IGNORECASE)
    t = t.lower().replace("&", " and ")
    t = strip_leading_article(t)
    t = re.sub(r"['’`]", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    tokens = t.split()
    normalized_tokens = []
    for tok in tokens:
        if tok in _WORD_NUMERALS:
            if normalized_tokens and normalized_tokens[-1] in {"part", "chapter", "vol", "volume", "act"}:
                normalized_tokens.append(_WORD_NUMERALS[tok])
            elif tok in {"ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}:
                normalized_tokens.append(_WORD_NUMERALS[tok])
            elif tok == tokens[-1]:
                normalized_tokens.append(_WORD_NUMERALS[tok])
            else:
                normalized_tokens.append(tok)
        else:
            normalized_tokens.append(tok)
    return " ".join(normalized_tokens).strip()


def sorted_cinemas_config() -> list[dict]:
    """Return cinemas sorted alphabetically ignoring leading 'The'."""
    return sorted(CINEMAS_CONFIG, key=lambda c: sort_key(c["name"]))


def parse_iso_datetime_london(raw: object) -> Optional[datetime]:
    """
    Parse an ISO datetime string (with or without Z / offset) into Europe/London.
    Also handles ASP.NET '/Date(ms)/'. Returns None if not a datetime with time.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None

    ms_m = re.search(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/", s)
    if ms_m:
        try:
            return datetime.fromtimestamp(int(ms_m.group(1)) / 1000.0, tz=LONDON_TZ)
        except (ValueError, OSError):
            return None

    if "T" not in s and not re.search(r"\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}", s):
        return None

    iso_candidate = s.replace(" ", "T", 1) if "T" not in s else s
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is not None:
            return dt.astimezone(LONDON_TZ)
        return dt.replace(tzinfo=LONDON_TZ)
    except ValueError:
        return None


def parse_flexible_date(raw: str, target_dates: list[date]) -> Optional[date]:
    """
    Parse dates from ISO ('2026-12-29', '2026-12-29T14:30:00Z'), ASP.NET '/Date(ms)/',
    UK numeric ('29/12/2026'), compact ('20261229'), or human ('Tue, 29 Dec', 'Fri 01 Jan').
    Converts timezone-aware datetimes to Europe/London first.
    Returns a date only if it falls inside target_dates.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    target_set = set(target_dates)
    lookup_md = {(d.month, d.day): d for d in target_dates}

    dt = parse_iso_datetime_london(s)
    if dt is not None:
        return dt.date() if dt.date() in target_set else None

    low = s.lower()
    if "today" in low and target_dates:
        return target_dates[0]
    if "tomorrow" in low and len(target_dates) > 1:
        return target_dates[1]

    iso_m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if iso_m:
        try:
            d = date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3)))
            return d if d in target_set else None
        except ValueError:
            pass

    uk_m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", s)
    if uk_m:
        day_num, mon, yr = int(uk_m.group(1)), int(uk_m.group(2)), int(uk_m.group(3))
        if yr < 100:
            yr += 2000
        try:
            d = date(yr, mon, day_num)
            return d if d in target_set else None
        except ValueError:
            pass

    comp_m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    if comp_m:
        try:
            d = date(int(comp_m.group(1)), int(comp_m.group(2)), int(comp_m.group(3)))
            return d if d in target_set else None
        except ValueError:
            pass

    dm = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\b(?:\s+(\d{4}))?",
        s,
        re.IGNORECASE,
    )
    if dm:
        day_num = int(dm.group(1))
        mon = _MONTHS[dm.group(2)[:3].lower()]
        if dm.group(3):
            try:
                d = date(int(dm.group(3)), mon, day_num)
                return d if d in target_set else None
            except ValueError:
                return None
        return lookup_md.get((mon, day_num))

    md = re.search(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:\s*,?\s*(\d{4}))?",
        s,
        re.IGNORECASE,
    )
    if md:
        mon = _MONTHS[md.group(1)[:3].lower()]
        day_num = int(md.group(2))
        if md.group(3):
            try:
                d = date(int(md.group(3)), mon, day_num)
                return d if d in target_set else None
            except ValueError:
                return None
        return lookup_md.get((mon, day_num))

    return None


def normalize_time_hhmm(raw: str, allow_compact: bool = False) -> Optional[str]:
    """Parse '7:30pm', '19.30', '19:30:00', '2026-12-29T19:30:00Z', or '/Date(ms)/' into 'HH:MM' in Europe/London."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None

    dt = parse_iso_datetime_london(s)
    if dt is not None:
        return dt.strftime("%H:%M")

    sl = s.lower()
    m = re.search(r"\b(\d{1,2})[:.](\d{2})(?::\d{2})?\s*(am|pm)?\b", sl)
    if not m:
        if allow_compact:
            cm = re.fullmatch(r"(\d{2})(\d{2})", sl)
            if cm:
                h, mn = int(cm.group(1)), int(cm.group(2))
                if 0 <= h <= 23 and 0 <= mn <= 59:
                    return f"{h:02d}:{mn:02d}"
        return None
    hour, minute, meridiem = int(m.group(1)), int(m.group(2)), m.group(3)
    if minute > 59:
        return None
    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    if hour > 23:
        return None
    return f"{hour:02d}:{minute:02d}"


def extract_cert_and_runtime(text: str) -> tuple[str, Optional[int]]:
    """Extract UK BBFC certificate and runtime in minutes from a snippet."""
    cert = ""
    cm = re.search(r"\b(U|PG|12A|12|15|18|R18|TBC)\b", text or "")
    if cm:
        cert = cm.group(1)
    runtime = None
    hm = re.search(r"\b(\d+)\s*h(?:r|rs|our|ours)?\s*(\d{1,2})?\s*m?\b", text or "", re.IGNORECASE)
    if hm:
        val = int(hm.group(1)) * 60 + (int(hm.group(2)) if hm.group(2) else 0)
        if 30 <= val <= 400:
            runtime = val
    if runtime is None:
        mm = re.search(r"\b(\d{2,3})\s*(?:min|mins|minute|minutes|m)\b", text or "", re.IGNORECASE)
        if mm:
            val = int(mm.group(1))
            if 30 <= val <= 400:
                runtime = val
    return cert, runtime


@dataclass
class Showtime:
    time: str  # HH:MM (Europe/London)
    url: str = ""
    format: str = ""
    sold_out: bool = False
    sold_out_known: bool = False  # True when source explicitly reports availability


@dataclass
class FilmEntry:
    date: str  # YYYY-MM-DD (Europe/London)
    title: str
    url: str = ""
    poster_url: Optional[str] = None
    poster_candidates: list[str] = field(default_factory=list)
    certificate: str = ""
    runtime_mins: Optional[int] = None
    showtimes: list[Showtime] = field(default_factory=list)
    poster: Optional[str] = None  # relative path in docs/, filled by artwork.py
    poster_source: Optional[str] = None

    @property
    def sort_key_val(self) -> str:
        return sort_key(self.title)

    @property
    def match_key_val(self) -> str:
        return normalize_match_key(self.title)

    def all_poster_urls(self) -> list[str]:
        urls: list[str] = []
        if self.poster_url:
            urls.append(self.poster_url)
        for u in self.poster_candidates:
            if u and u not in urls:
                urls.append(u)
        return urls
