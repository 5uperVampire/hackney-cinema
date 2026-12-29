from datetime import datetime
from zoneinfo import ZoneInfo

from common import (
    get_8_day_window,
    normalize_match_key,
    normalize_time_hhmm,
    sort_key,
    sorted_cinemas_config,
)


def test_cinema_order_ignores_the():
    names = [c["name"] for c in sorted_cinemas_config()]
    assert names == [
        "The Castle Cinema",
        "Hackney Picturehouse",
        "Rio Cinema",
        "Vue Westfield Stratford",
    ], f"Unexpected cinema order: {names}"


def test_film_sort_ignores_leading_articles():
    films = ["The Brutalist", "Anora", "A Complete Unknown", "Dune: Part Three"]
    ordered = sorted(films, key=sort_key)
    assert ordered == ["Anora", "The Brutalist", "A Complete Unknown", "Dune: Part Three"], ordered


def test_cross_cinema_matching():
    assert normalize_match_key("DUNE: PART 3") == normalize_match_key("Dune: Part Three")
    assert normalize_match_key("The Brutalist (Q&A)") == normalize_match_key("Brutalist [4K]")
    assert normalize_match_key("Silver Screen: The Godfather Part II") == normalize_match_key("Godfather Part 2")


def test_8_day_window():
    now = datetime(2026, 12, 29, 4, 50, tzinfo=ZoneInfo("Europe/London"))
    days = get_8_day_window(now)
    assert len(days) == 8
    assert days[0].isoformat() == "2026-12-29"
    assert days[-1].isoformat() == "2027-01-05"


def test_time_normalization():
    assert normalize_time_hhmm("7:30pm") == "19:30"
    assert normalize_time_hhmm("12:00am") == "00:00"
    assert normalize_time_hhmm("14.15") == "14:15"
    assert normalize_time_hhmm("09:05") == "09:05"


if __name__ == "__main__":
    test_cinema_order_ignores_the()
    test_film_sort_ignores_leading_articles()
    test_cross_cinema_matching()
    test_8_day_window()
    test_time_normalization()
    print("All normalizer checks passed!")
