from langchain_core.messages import AIMessage

from agrivibe.agents.market import build_market_agent, merge_market_replies
from agrivibe.core.guardrails import ToolErrorCounter
from tests.agents import calls
from tests.fakes import ScriptedChatModel, load_fake_market


def test_merge_prefixes_by_variety():
    merged = merge_market_replies([
        {"variety": "Nadu", "week_start": "2026-12-14", "market_price_lkr_per_kg": 128, "market": "Dambulla (made-up)",
         "source": "made-up data", "recent_weeks": [1]},
        {"variety": "Nadu", "guaranteed_price_lkr_per_kg": 115, "season": "2026/27 Maha", "source": "made-up data"},
        {"variety": "Samba", "week_start": "2026-12-14", "market_price_lkr_per_kg": 152, "market": "Dambulla (made-up)",
         "source": "made-up data", "recent_weeks": [2]}])
    assert merged["nadu_market_price_lkr_per_kg"] == 128 and merged["nadu_guaranteed_price_lkr_per_kg"] == 115
    assert merged["samba_market_price_lkr_per_kg"] == 152 and merged["market"] == "Dambulla (made-up)"
    assert "variety" not in merged and merged["nadu_recent_weeks"] == [1]


async def test_report_data_comes_from_tools_not_model():
    market = await load_fake_market()
    model = ScriptedChatModel(replies=[calls(("get_market_price", {"variety": "Nadu", "week": "last_week"})),
                                       AIMessage(content="Nadu was 999 LKR/kg last week.")])   # the model lies
    report = (await build_market_agent(model, market).ainvoke(
        {"messages": [{"role": "user", "content": "Nadu last week"}]}))["structured_response"]
    assert report.data["nadu_market_price_lkr_per_kg"] == 126   # data is the server's, not the model's
    assert report.summary == "Nadu was 999 LKR/kg last week."   # the summary is the model's, unchanged


async def test_partial_success_keeps_only_successful_values():
    market = await load_fake_market()
    model = ScriptedChatModel(replies=[calls(("get_market_price", {"variety": "Suwandel"}),
                                             ("get_guaranteed_price", {"variety": "Nadu"})),
                                       AIMessage(content="No data for Suwandel. Nadu guaranteed price is 115 LKR/kg.")])
    report = (await build_market_agent(model, market, [ToolErrorCounter()]).ainvoke(
        {"messages": [{"role": "user", "content": "x"}]}))["structured_response"]
    assert report.data == {
        "nadu_guaranteed_price_lkr_per_kg": 115, "nadu_season": "2026/27 Maha", "source": "made-up data",
    }


async def test_only_call_failing_gives_empty_data():
    market = await load_fake_market()
    model = ScriptedChatModel(replies=[calls(("get_market_price", {"variety": "Suwandel"})),
                                       AIMessage(content="No price data for Suwandel.")])
    report = (await build_market_agent(model, market, [ToolErrorCounter()]).ainvoke(
        {"messages": [{"role": "user", "content": "Suwandel price"}]}))["structured_response"]
    assert report.data == {} and report.summary == "No price data for Suwandel."
