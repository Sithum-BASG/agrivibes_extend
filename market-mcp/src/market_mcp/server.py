"""The MCP server: two read-only tools over made-up weekly paddy prices.

MADE-UP DATA for the AgriVibe assignment. Not real market prices.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from market_mcp.prices import (
    VARIETIES,
    UnknownVariety,
    UnknownWeek,
    canonical_variety,
    load_guaranteed,
    load_prices,
    week_start,
    weeks_ago,
)

MARKET = "Dambulla (made-up)"
SOURCE = "made-up data"
INSTRUCTIONS = (
    "Sri Lankan paddy: weekly average prices in LKR/kg, a made-up data set for a "
    "learning project (not real market prices). "
    "Call get_market_price for the market price of a variety in a given week "
    "(this_week, last_week, N_weeks_ago or a date) with the last six weeks for trend. "
    "Call get_guaranteed_price for the government guaranteed price this season. "
    f"Varieties: {', '.join(VARIETIES)}. Other varieties have no data."
)


def create_server(today: Callable[[], date] = date.today) -> FastMCP:
    mcp = FastMCP("Market (made-up data)", instructions=INSTRUCTIONS)
    prices = load_prices()
    guaranteed = load_guaranteed()

    @mcp.tool(annotations={"readOnlyHint": True})
    def get_market_price(variety: str, week: str = "this_week") -> dict[str, Any]:
        """Weekly average market price (LKR/kg) of Nadu or Samba paddy in Dambulla.

        week is this_week, last_week, N_weeks_ago (N 0 to 5) or a date in the last six weeks.
        Also returns the last six weekly prices, oldest first. Made-up data.
        """
        now = today()  # read the clock once, so ago and the week dates cannot straddle midnight
        try:
            name = canonical_variety(variety)
            ago = weeks_ago(week, now)
        except (UnknownVariety, UnknownWeek) as error:
            raise ToolError(str(error)) from error
        return {
            "variety": name,
            "week_start": week_start(now, ago).isoformat(),
            "market_price_lkr_per_kg": prices[name][ago],
            "market": MARKET,
            "source": SOURCE,
            "recent_weeks": [
                {
                    "week_start": week_start(now, n).isoformat(),
                    "market_price_lkr_per_kg": prices[name][n],
                }
                for n in sorted(prices[name], reverse=True)
            ],
        }

    @mcp.tool(annotations={"readOnlyHint": True})
    def get_guaranteed_price(variety: str) -> dict[str, Any]:
        """Government guaranteed price (LKR/kg) of Nadu or Samba paddy this season. Made-up data."""
        try:
            name = canonical_variety(variety)
        except UnknownVariety as error:
            raise ToolError(str(error)) from error
        price, season = guaranteed[name]
        return {
            "variety": name,
            "guaranteed_price_lkr_per_kg": price,
            "season": season,
            "source": SOURCE,
        }

    return mcp
