"""ask_market_agent: price and sell-or-wait routing, and what the farmer gets when the market server is down."""

import asyncio

from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from agrivibe.agents.orchestrator.memory import FarmerContext
from agrivibe.config import Settings
from agrivibe.core.guardrails import start_recording
from agrivibe.core.mcp import FieldSat, MarketTools
from tests.agents import calls, chat, use_orchestrator
from tests.fakes import UNREACHABLE_MARKET, fake_market, load_fake_fieldsat

MINNERIYA = "SL-PADDY-MINNERIYA"
UNAVAILABLE = "Market price information is unavailable right now"
UNAVAILABLE_ANSWER = "I can't get market prices right now, so I can't tell you last week's Nadu price."


def price_question(answer: str = "Nadu was 126 LKR/kg last week at Dambulla (made-up data).") -> dict:
    """Scripted replies for "What was the price of Nadu rice last week?". Fresh messages on each call."""
    return {
        "orchestrator": [
            calls(("ask_market_agent", {"task": "Nadu market price last week"})),
            AIMessage(content=answer),
        ],
        "market_agent": [
            calls(("get_market_price", {"variety": "Nadu", "week": "last_week"})),
            AIMessage(content="Nadu was 126 LKR/kg in the week of 2026-12-07 at Dambulla (made-up data)."),
        ],
    }


def _raising_tool(name: str) -> StructuredTool:
    """A market tool whose server has gone away: every call fails the way the MCP client does."""

    async def unreachable(variety: str, week: str = "this_week") -> str:
        raise RuntimeError("Client failed to connect")

    return StructuredTool.from_function(coroutine=unreachable, name=name, description=f"The {name} tool.")


def test_price_question_calls_market_only(client, vector_store):
    use_orchestrator(vector_store, **price_question())

    body = chat(client, "What was the price of Nadu rice last week?")

    assert body["tools_called"] == ["ask_market_agent"]
    assert body["findings"]["market"]["data"]["nadu_market_price_lkr_per_kg"] == 126
    assert body["findings"]["market"]["summary"].startswith("Nadu was 126 LKR/kg")


def test_sell_or_wait_calls_market_and_weather_then_advisory(client, vector_store):
    requirements = {"field_id": MINNERIYA, "crop": "paddy", "problem": "sell now or wait", "timeframe": "two weeks"}
    _, models = use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("save_requirements", requirements)),
            calls(("ask_market_agent", {"task": "This week's price, trend and guaranteed price for Nadu and Samba"}),
                  ("ask_weather_agent", {"task": "Rain in the next 48 hours"})),
            calls(("ask_advisory_agent", {"decision": "Should the farmer sell now or wait two weeks?"})),
        ],
        market_agent=[
            calls(("get_market_price", {"variety": "Nadu"}), ("get_guaranteed_price", {"variety": "Nadu"}),
                  ("get_market_price", {"variety": "Samba"}), ("get_guaranteed_price", {"variety": "Samba"})),
            AIMessage(content="Nadu is 128 and Samba 152 LKR/kg this week, both rising (made-up data)."),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="46 mm of rain expected in 48 hours."),
        ],
        advisory=[AIMessage(content="If your paddy sells as Nadu, wait: prices are rising (market).")],
    )

    body = chat(client, "Should I sell now or wait two weeks? My field is Minneriya.")

    tools = body["tools_called"]
    assert set(tools) >= {"save_requirements", "ask_market_agent", "ask_weather_agent", "ask_advisory_agent"}
    assert tools[-1] == "ask_advisory_agent"
    assert "ask_farm_context_agent" not in tools and "ask_knowledge_agent" not in tools
    assert body["findings"]["market"]["data"]["samba_guaranteed_price_lkr_per_kg"] == 125
    evidence = models["advisory"].received[0][-1].text
    assert "market:" in evidence and "nadu_market_price_lkr_per_kg" in evidence
    assert body["answer"].startswith("If your paddy sells as Nadu")


def test_top_dressing_question_does_not_call_market(client, vector_store):
    _, models = use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("ask_knowledge_agent", {"question": "When is the first top dressing due for Bg 300?"})),
            AIMessage(content="The knowledge base does not say."),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "first top dressing Bg 300"})),
            calls(("CitedAnswer", {"found": False, "sentences": []})),
        ],
    )

    body = chat(client, "When is the first top dressing due?")

    assert "ask_market_agent" not in body["tools_called"]
    assert "market" not in body["findings"]
    assert models["market_agent"].calls == 0


def test_market_unreachable_gives_unavailable_finding(client, vector_store):
    _, models = use_orchestrator(vector_store, market=MarketTools(UNREACHABLE_MARKET), **price_question(UNAVAILABLE_ANSWER))

    body = chat(client, "What was the price of Nadu rice last week?")

    market = body["findings"]["market"]
    assert market["summary"].startswith(UNAVAILABLE) and market["data"] == {}
    assert "tool_error" in body["guardrails"]  # the response lists each guardrail once, so no count here
    assert body["answer"] == UNAVAILABLE_ANSWER
    assert models["market_agent"].calls == 0


def test_market_dies_mid_call_gives_unavailable_finding(client, vector_store):
    market = MarketTools(fake_market())
    market.tools = [_raising_tool("get_market_price"), _raising_tool("get_guaranteed_price")]  # loaded, then gone
    use_orchestrator(vector_store, market=market, **price_question(UNAVAILABLE_ANSWER))

    body = chat(client, "What was the price of Nadu rice last week?")

    finding = body["findings"]["market"]
    assert finding["summary"].startswith(UNAVAILABLE) and finding["data"] == {}
    assert "tool_error" in body["guardrails"]  # the response lists each guardrail once, so no count here
    assert body["answer"] == UNAVAILABLE_ANSWER


def test_unknown_variety_is_no_data_not_unavailable(vector_store):
    agent, _ = use_orchestrator(
        vector_store,
        settings=Settings(_env_file=None),  # the Market Agent gets the specialists' error counter
        orchestrator=[
            calls(("ask_market_agent", {"task": "Suwandel market price this week"})),
            AIMessage(content="I have no price data for Suwandel. I know Nadu and Samba."),
        ],
        market_agent=[
            calls(("get_market_price", {"variety": "Suwandel"})),
            AIMessage(content="No price data for Suwandel; known types are Nadu and Samba."),
        ],
    )

    events = start_recording()
    result = asyncio.run(agent.ainvoke(
        {"messages": [{"role": "user", "content": "What is the price of Suwandel?"}], "findings": {}},
        {"configurable": {"thread_id": "suwandel"}},
        context=FarmerContext(user_id="farmer-001"),
    ))

    assert result["findings"]["market"] == {
        "summary": "No price data for Suwandel; known types are Nadu and Samba.",
        "data": {},
    }
    assert [name for name, _ in events] == ["tool_error"]  # counted once, by the Market Agent's counter


def test_market_lazy_retry_recovers(client, vector_store):
    market = MarketTools(UNREACHABLE_MARKET)
    use_orchestrator(
        vector_store,
        market=market,
        orchestrator=price_question()["orchestrator"] + price_question()["orchestrator"],
        market_agent=price_question()["market_agent"],  # only the second turn reaches the Market Agent
    )

    first = chat(client, "What was the price of Nadu rice last week?")
    market.source = fake_market()  # the server comes back
    second = chat(client, "What was the price of Nadu rice last week?", thread_id=first["thread_id"])

    assert first["findings"]["market"]["summary"].startswith(UNAVAILABLE)
    assert second["findings"]["market"]["data"]["nadu_market_price_lkr_per_kg"] == 126
    assert "tool_error" not in second["guardrails"]


def test_list_fields_with_fieldsat_down_answers_instead_of_500(client, vector_store, monkeypatch):
    async def fieldsat_without_list_fields() -> FieldSat:
        fieldsat = await load_fake_fieldsat()

        async def unreachable() -> str:
            raise RuntimeError("Client failed to connect")

        broken = StructuredTool.from_function(coroutine=unreachable, name="list_fields", description="List fields.")
        return FieldSat(tools=[broken if t.name == "list_fields" else t for t in fieldsat.tools],
                        instructions=fieldsat.instructions)

    monkeypatch.setattr("tests.agents.load_fake_fieldsat", fieldsat_without_list_fields)
    use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("list_fields", {})),
            AIMessage(content="I can't check your fields right now. Which field do you mean?"),
        ],
    )

    response = client.post("/chat", json={"message": "Is my field stressed?", "user_id": "farmer-001"})

    assert response.status_code == 200
    body = response.json()
    assert body["tools_called"] == ["list_fields"] and "tool_error" in body["guardrails"]
