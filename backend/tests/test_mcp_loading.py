import asyncio

from langchain_core.tools import StructuredTool

from agrivibe.core.guardrails import start_recording
from agrivibe.core.mcp import MarketTools, fail_soft, pick_tools
from tests.fakes import FIELDS, UNREACHABLE_MARKET, fake_market, load_fake_fieldsat, load_fake_market

FIELDSAT_UNAVAILABLE = "FieldSat is unavailable, so the field list can't be checked right now."


def _raising_tool(name: str) -> StructuredTool:
    """A tool whose server has gone away: every call fails the way the MCP client does."""

    async def unreachable() -> str:
        raise RuntimeError("Client failed to connect")

    return StructuredTool.from_function(coroutine=unreachable, name=name, description=f"The {name} tool.")


async def test_market_tools_load_from_fake():
    market = await load_fake_market()
    assert market.available and sorted(t.name for t in market.tools) == ["get_guaranteed_price", "get_market_price"]
    assert "Nadu, Samba" in market.prompt("base")


async def test_unreachable_market_does_not_raise_and_retries():
    market = MarketTools(UNREACHABLE_MARKET)
    assert await market.ensure() is False and market.tools == []
    market.source = fake_market()  # the server "comes back"
    assert await market.ensure() is True


async def test_a_market_server_that_hangs_counts_as_unavailable(monkeypatch, caplog):
    async def hangs(source):
        await asyncio.sleep(60)

    monkeypatch.setattr("agrivibe.core.mcp.load_mcp", hangs)
    market = MarketTools("http://market.test/mcp", connect_timeout_s=0.01)
    assert await market.ensure() is False and market.tools == []
    assert "did not answer within 0.01s" in caplog.text


async def test_fail_soft_list_fields_returns_message_and_records():
    events = start_recording()
    broken = fail_soft(_raising_tool("list_fields"), FIELDSAT_UNAVAILABLE)
    assert await broken.ainvoke({}) == FIELDSAT_UNAVAILABLE
    assert events[0][0] == "tool_error"


async def test_fail_soft_keeps_the_name_description_and_schema():
    tool = _raising_tool("list_fields")
    wrapped = fail_soft(tool, FIELDSAT_UNAVAILABLE)
    assert (wrapped.name, wrapped.description) == (tool.name, tool.description)
    assert wrapped.tool_call_schema.model_json_schema() == tool.tool_call_schema.model_json_schema()


async def test_market_prompt_adds_the_server_instructions():
    market = await load_fake_market()
    prompt = market.prompt("base")
    assert prompt.startswith("base\n\nThe market server's instructions for its tools:")
    assert MarketTools(UNREACHABLE_MARKET).prompt("base") == "base"


async def test_fail_soft_passes_a_working_tool_through_with_its_artifact():
    events = start_recording()
    (list_fields,) = pick_tools((await load_fake_fieldsat()).tools, "list_fields")
    reply = await fail_soft(list_fields, FIELDSAT_UNAVAILABLE).ainvoke(
        {"type": "tool_call", "id": "call-1", "name": "list_fields", "args": {}}
    )
    ids = [field["id"] for field in reply.artifact["structured_content"]["fields"]]
    assert ids == list(FIELDS) and reply.tool_call_id == "call-1" and events == []


async def test_fake_market_serves_the_pinned_numbers():
    market = await load_fake_market()
    price, guaranteed = pick_tools(market.tools, "get_market_price", "get_guaranteed_price")
    reply = await price.ainvoke({"type": "tool_call", "id": "1", "name": price.name, "args": {"variety": "nadu"}})
    data = reply.artifact["structured_content"]
    assert (data["variety"], data["week_start"], data["market_price_lkr_per_kg"]) == ("Nadu", "2026-12-14", 128)
    assert [week["market_price_lkr_per_kg"] for week in data["recent_weeks"]] == [121, 122, 124, 123, 126, 128]
    reply = await guaranteed.ainvoke(
        {"type": "tool_call", "id": "2", "name": guaranteed.name, "args": {"variety": "Samba"}}
    )
    assert reply.artifact["structured_content"]["guaranteed_price_lkr_per_kg"] == 125
