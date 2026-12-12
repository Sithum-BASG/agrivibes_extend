"""MCP tool tests through an in-memory FastMCP client."""

from datetime import date

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from market_mcp.server import INSTRUCTIONS, create_server

SERVER = create_server(today=lambda: date(2026, 12, 16))


async def test_exactly_two_tools() -> None:
    async with Client(SERVER) as c:
        names = sorted(t.name for t in await c.list_tools())
    assert names == ["get_guaranteed_price", "get_market_price"]


async def test_last_week_nadu() -> None:
    async with Client(SERVER) as c:
        r = (
            await c.call_tool("get_market_price", {"variety": "Nadu", "week": "last week"})
        ).structured_content
    assert r is not None
    assert r["week_start"] == "2026-12-07"
    assert r["market_price_lkr_per_kg"] == 126
    assert r["market"] == "Dambulla (made-up)"
    assert r["source"] == "made-up data"
    assert len(r["recent_weeks"]) == 6
    assert r["recent_weeks"][0] == {"week_start": "2026-11-09", "market_price_lkr_per_kg": 121}
    assert r["recent_weeks"][-1] == {"week_start": "2026-12-14", "market_price_lkr_per_kg": 128}


async def test_week_defaults_to_this_week() -> None:
    async with Client(SERVER) as c:
        r = (await c.call_tool("get_market_price", {"variety": "samba"})).structured_content
    assert r is not None
    assert r["variety"] == "Samba"
    assert r["week_start"] == "2026-12-14"
    assert r["market_price_lkr_per_kg"] == 152


async def test_guaranteed_samba() -> None:
    async with Client(SERVER) as c:
        r = (await c.call_tool("get_guaranteed_price", {"variety": "samba"})).structured_content
    assert r == {
        "variety": "Samba",
        "guaranteed_price_lkr_per_kg": 125,
        "season": "2026/27 Maha",
        "source": "made-up data",
    }


async def test_unknown_variety_is_a_tool_error() -> None:
    async with Client(SERVER) as c:
        with pytest.raises(ToolError, match="Known varieties"):
            await c.call_tool("get_market_price", {"variety": "Suwandel"})
        with pytest.raises(ToolError, match="Known varieties"):
            await c.call_tool("get_guaranteed_price", {"variety": "Suwandel"})


async def test_unknown_week_is_a_tool_error() -> None:
    async with Client(SERVER) as c:
        with pytest.raises(ToolError, match="Cannot read week"):
            await c.call_tool("get_market_price", {"variety": "Nadu", "week": "next week"})


async def test_instructions_name_the_tools() -> None:
    async with Client(SERVER) as c:
        instructions = c.instructions
    assert instructions == INSTRUCTIONS
    for phrase in (
        "weekly average prices in LKR/kg",
        "made-up",
        "get_market_price",
        "get_guaranteed_price",
        "Nadu, Samba",
    ):
        assert phrase in INSTRUCTIONS
