"""Made-up price data and week maths tests."""

from datetime import date
from importlib.resources import files

import pytest

from market_mcp.prices import (
    UnknownVariety,
    UnknownWeek,
    canonical_variety,
    load_guaranteed,
    load_prices,
    week_start,
    weeks_ago,
)

TODAY = date(2026, 12, 16)


def test_csv_is_labelled_made_up() -> None:
    text = (files("market_mcp") / "data" / "prices.csv").read_text()
    assert text.startswith("# MADE-UP DATA for the AgriVibe assignment")


def test_prices_have_two_varieties_and_six_weeks() -> None:
    prices = load_prices()
    assert set(prices) == {"Nadu", "Samba"}
    assert prices["Nadu"] == {5: 121, 4: 122, 3: 124, 2: 123, 1: 126, 0: 128}
    assert prices["Samba"][0] == 152


def test_guaranteed() -> None:
    assert load_guaranteed() == {"Nadu": (115, "2026/27 Maha"), "Samba": (125, "2026/27 Maha")}


@pytest.mark.parametrize(
    ("week", "expected"),
    [
        ("this_week", 0),
        ("latest", 0),
        ("this week", 0),
        ("last_week", 1),
        ("last week", 1),
        ("2_weeks_ago", 2),
        ("2 weeks ago", 2),
        ("5 weeks ago", 5),
        ("2026-12-09", 1),
        ("2026-11-09", 5),
        ("2026-12-18", 0),
        ("  Last Week ", 1),
    ],
)
def test_weeks_ago(week: str, expected: int) -> None:
    assert weeks_ago(week, TODAY) == expected


@pytest.mark.parametrize(
    "week",
    [
        "6 weeks ago",
        "2026-11-08",
        "2027-01-04",
        "2026-02-31",
        "9999999999999999999999 weeks ago",
        "next week",
        "",
    ],
)
def test_weeks_ago_rejects_out_of_window(week: str) -> None:
    with pytest.raises(UnknownWeek):
        weeks_ago(week, TODAY)


def test_week_start_is_monday() -> None:
    assert week_start(TODAY, 0) == date(2026, 12, 14)
    assert week_start(TODAY, 1) == date(2026, 12, 7)


def test_canonical_variety_is_exact_case_insensitive() -> None:
    assert canonical_variety("nadu") == "Nadu"
    with pytest.raises(UnknownVariety, match="Known varieties: Nadu, Samba"):
        canonical_variety("Keeri Samba")
