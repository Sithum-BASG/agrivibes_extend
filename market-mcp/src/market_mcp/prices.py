"""Made-up weekly paddy prices and the week maths that goes with them.

MADE-UP DATA for the AgriVibe assignment. Not real market prices.
"""

import csv
import re
from datetime import date, timedelta
from importlib.resources import files

VARIETIES: tuple[str, ...] = ("Nadu", "Samba")
WINDOW_WEEKS = 6  # weeks_ago runs 0 (this week) to 5

_THIS_WEEK = {"this_week", "this week", "latest"}
_LAST_WEEK = {"last_week", "last week"}
_N_WEEKS_AGO = re.compile(r"(\d{1,2})[ _]weeks?[ _]ago")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class UnknownVariety(ValueError):
    """The variety is not one of the two we hold prices for."""


class UnknownWeek(ValueError):
    """The week is not one we can place inside the 6-week window."""


def canonical_variety(name: str) -> str:
    """Return the canonical variety for a case-insensitive exact match."""
    wanted = name.strip().casefold()
    for variety in VARIETIES:
        if variety.casefold() == wanted:
            return variety
    raise UnknownVariety(f"No price data for '{name}'. Known varieties: {', '.join(VARIETIES)}.")


def week_start(today: date, weeks_ago: int) -> date:
    """Monday of today's week, minus ``weeks_ago`` weeks."""
    return today - timedelta(days=today.weekday()) - timedelta(weeks=weeks_ago)


def weeks_ago(week: str, today: date) -> int:
    """Turn a week as the model may phrase it into a ``weeks_ago`` number from 0 to 5."""
    text = week.strip().casefold()
    if text in _THIS_WEEK:
        return 0
    if text in _LAST_WEEK:
        return 1
    if match := _N_WEEKS_AGO.fullmatch(text):
        return _checked(int(match.group(1)), week)
    if _ISO_DATE.fullmatch(text):
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise _unknown_week(week) from None
        return _checked(
            (week_start(today, 0) - (day - timedelta(days=day.weekday()))).days // 7, week
        )
    raise _unknown_week(week)


def _checked(n: int, week: str) -> int:
    if not 0 <= n < WINDOW_WEEKS:
        raise _unknown_week(week)
    return n


def _unknown_week(week: str) -> UnknownWeek:
    return UnknownWeek(
        f"Cannot read week '{week}'. Use this_week, last_week, N_weeks_ago (N 0 to "
        f"{WINDOW_WEEKS - 1}) or a date from the last {WINDOW_WEEKS} weeks."
    )


def _rows(name: str) -> list[dict[str, str]]:
    text = (files("market_mcp") / "data" / name).read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return list(csv.DictReader(lines))


def load_prices() -> dict[str, dict[int, int]]:
    """Variety to weeks_ago to LKR/kg."""
    prices: dict[str, dict[int, int]] = {}
    for row in _rows("prices.csv"):
        prices.setdefault(row["variety"], {})[int(row["weeks_ago"])] = int(row["price_lkr_per_kg"])
    return prices


def load_guaranteed() -> dict[str, tuple[int, str]]:
    """Variety to (guaranteed LKR/kg, season)."""
    return {
        row["variety"]: (int(row["price_lkr_per_kg"]), row["season"])
        for row in _rows("guaranteed.csv")
    }
