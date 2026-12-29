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

_NOISE_PREFIX_RE = re.compile(
    r"^(?:preview|q&a|special screening|silver screen|parent\s*&\s*baby|"
    r"parent and baby|toddler time|autism friendly|subtitled|captioned|"
    r"relaxed screening|dementia friendly|watch party|members['’]? screening|"
    r"classic|restoration|4k restoration)\s*[:\-–—]\s*",
    re.IGNORECASE,
)

_TRAILING_TAG_RE = re.compile(
    r"\s*[\(\[](?:q&a|subtitled|subs|captioned|hoh|ad|relaxed|parent\s*&\s*baby|"
    r"silver screen|autism friendly|35mm|70mm|4k|imax|2d|3d|4dx|vip|preview|"
    r"encore|live|recorded|u|pg|12a|12|15|18|r18|tbc|\d{4})[\)\]]\s*",
    re.IGNORECASE,
)


def get_8_day_window(now: Optional[datetime] = None) -> list[date]:
    """Return today through the same day next week (8 dates) in Europe/London."""
    current = (now or datetime.now(LONDON_TZ)).astimezone(LONDON_TZ).date()
    return [current + timedelta(days=i) for i in range(8)]


def format_day_label(d: date, today: date) -> tuple[str, str]:
    """Return (primary_label, short_date) e.g. ('Today', 'Tue 29 Dec')."""
    short = d.strftime("%a %-d %b") if hasattr(d, "strftime") else d.isoformat()
    try:
        short = d.strftime("%a %-d %b")
    except ValueError:
        # Windows fallback if %-d isn't supported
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
    """Tidy whitespace and collapse obvious cinema noise prefixes for display."""
    t = re.sub(r"\s+", " ", (raw_title or "")).strip()
    return t


def normalize_match_key(title: str) -> str:
    """
    Normalize titles so minor differences across cinemas match the same film poster.
    Example: 'DUNE: PART 3' and 'Dune: Part Three' -> 'dune part 3'.
    """
    t = (title or "").strip()
    # Strip leading prefixes like 'Silver Screen:' repeatedly
    for _ in range(3):
        updated = _NOISE_PREFIX_RE.sub("", t).strip()
        if updated == t:
            break
        t = updated
    # Strip common parenthetical/bracketed tags
    t = _TRAILING_TAG_RE.sub(" ", t)
    # Remove trailing '+ Q&A' or 'with Q&A'
    t = re.sub(r"\s+(?:\+|with)\s+q&a.*$", "", t, flags=re.IGNORECASE)
    # Remove trailing certificate tokens or 4K/35mm/IMAX/2D/3D suffixes
    t = re.sub(r"\s+(?:2d|3d|imax|4k|35mm|70mm)$", "", t, flags=re.IGNORECASE)
    # Lowercase and replace '&' with 'and'
    t = t.lower().replace("&", " and ")
    # Strip leading articles
    t = strip_leading_article(t)
    # Strip apostrophes and replace non-alphanumeric with space
    t = re.sub(r"['’`]", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    tokens = t.split()
    normalized_tokens = []
    for tok in tokens:
        if tok in _WORD_NUMERALS:
            # Convert 'part three' / 'part iii' to 'part 3', or trailing numeral word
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


def normalize_time_hhmm(raw: str) -> Optional[str]:
    """Parse '7:30pm', '19.30', '19:30' etc. into 24-hour 'HH:MM'."""
    if not raw:
        return None
    s = raw.strip().lower()
    m = re.search(r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", s)
    if not m:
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
    hm = re.search(r"(\d+)\s*h(?:r|rs|our|ours)?\s*(\d+)?\s*m?", text or "", re.IGNORECASE)
    if hm:
        runtime = int(hm.group(1)) * 60 + (int(hm.group(2)) if hm.group(2) else 0)
    else:
        mm = re.search(r"(\d{2,3})\s*(?:min|mins|minute|minutes|m)\b", text or "", re.IGNORECASE)
        if mm:
            val = int(mm.group(1))
            if 30 <= val <= 400:
                runtime = val
    return cert, runtime


@dataclass
class Showtime:
    time: str  # HH:MM
    url: str = ""
    format: str = ""


@dataclass
class FilmEntry:
    date: str  # YYYY-MM-DD
    title: str
    url: str = ""
    poster_url: Optional[str] = None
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
