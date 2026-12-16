from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from agrivibe.core.spending import (
    DAILY_LIMIT_REACHED,
    RATE_LIMIT_REACHED,
    SpendingLimits,
    token_usage,
)
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from tests.agents import calls, chat, use_orchestrator

DAY_S = 86_400.0


class FakeClock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def limits(clock, daily=1.0, per_hour=3, input_price=1.0, output_price=4.0):
    return SpendingLimits(daily, input_price, output_price, per_hour, clock=clock)


def used(input_tokens, output_tokens, content="ok"):
    return AIMessage(
        content=content,
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    )


def test_usage_is_priced_per_million_tokens():
    spending = limits(FakeClock())

    cost = spending.record_usage(1_000_000, 500_000)

    assert cost == 1.0 + 2.0
    assert spending.spent_today() == 3.0


def test_turns_are_refused_once_the_daily_limit_is_reached():
    spending = limits(FakeClock(), daily=1.0, per_hour=0)
    spending.record_usage(999_999, 0)
    assert spending.refusal("farmer-001") is None

    spending.record_usage(1, 0)

    assert spending.refusal("farmer-001") == ("daily_cost_limit", DAILY_LIMIT_REACHED)
    assert spending.refusal("farmer-002") == ("daily_cost_limit", DAILY_LIMIT_REACHED)


def test_the_daily_spend_starts_again_on_the_next_utc_day():
    clock = FakeClock()
    spending = limits(clock, daily=1.0, per_hour=0)
    spending.record_usage(2_000_000, 0)

    clock.now += DAY_S

    assert spending.spent_today() == 0.0
    assert spending.refusal("farmer-001") is None


def test_each_farmer_gets_their_own_hourly_allowance():
    clock = FakeClock()
    spending = limits(clock, per_hour=2)

    assert spending.refusal("farmer-001") is None
    assert spending.refusal("farmer-001") is None
    assert spending.refusal("farmer-001") == ("rate_limit", RATE_LIMIT_REACHED)
    assert spending.refusal("farmer-002") is None


def test_the_hourly_allowance_frees_up_as_turns_age_out():
    clock = FakeClock()
    spending = limits(clock, per_hour=1)
    assert spending.refusal("farmer-001") is None
    assert spending.refusal("farmer-001") is not None

    clock.now += 3600

    assert spending.refusal("farmer-001") is None


def test_a_refused_turn_does_not_use_up_the_allowance():
    clock = FakeClock()
    spending = limits(clock, per_hour=1)
    spending.refusal("farmer-001")
    for _ in range(5):
        spending.refusal("farmer-001")

    clock.now += 3600

    assert spending.refusal("farmer-001") is None


def test_zero_turns_both_limits_off():
    spending = limits(FakeClock(), daily=0, per_hour=0)
    spending.record_usage(10**9, 10**9)

    for _ in range(100):
        assert spending.refusal("farmer-001") is None


def test_token_usage_reads_usage_metadata_and_falls_back_to_llm_output():
    with_metadata = LLMResult(generations=[[ChatGeneration(message=used(120, 30))]])
    legacy = LLMResult(
        generations=[[ChatGeneration(message=AIMessage(content="ok"))]],
        llm_output={"token_usage": {"prompt_tokens": 50, "completion_tokens": 7}},
    )
    nothing = LLMResult(generations=[[ChatGeneration(message=AIMessage(content="ok"))]])

    assert token_usage(with_metadata) == (120, 30)
    assert token_usage(legacy) == (50, 7)
    assert token_usage(nothing) == (0, 0)


def with_limits(spending):
    service = app.dependency_overrides[get_chat_service]()
    service.limits = spending
    return service


def test_chat_counts_every_model_call_including_the_specialists(client, vector_store):
    use_orchestrator(
        vector_store,
        orchestrator=[
            calls(("ask_market_agent", {"task": "Nadu price last week"})),
            used(1_000, 100, "Nadu was LKR 126/kg last week (made-up data)."),
        ],
        market_agent=[used(400_000, 0, "LKR 126/kg at Dambulla.")],
    )
    spending = limits(FakeClock(), daily=10.0, per_hour=0)
    with_limits(spending)

    body = chat(client, "What was the price of Nadu rice last week?")

    assert body["answer"].startswith("Nadu was LKR 126/kg")
    # orchestrator 1,000 in + 100 out, market agent 400,000 in, at $1 in and $4 out per million.
    assert round(spending.spent_today(), 6) == round(0.401 + 0.0004, 6)


def test_chat_over_the_daily_limit_answers_politely_without_calling_the_model(client, vector_store):
    _, models = use_orchestrator(vector_store, orchestrator=[AIMessage(content="should not be sent")])
    spending = limits(FakeClock(), daily=1.0, per_hour=0)
    spending.record_usage(1_000_000, 0)
    with_limits(spending)

    response = client.post("/chat", json={"message": "Is my field stressed?", "user_id": "farmer-001"})

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == DAILY_LIMIT_REACHED
    assert body["guardrails"] == ["daily_cost_limit"]
    assert body["tools_called"] == []
    assert models["orchestrator"].calls == 0


def test_chat_over_the_hourly_limit_is_refused_for_that_farmer_only(client, vector_store):
    _, models = use_orchestrator(
        vector_store, orchestrator=[AIMessage(content="First answer."), AIMessage(content="Other farmer.")]
    )
    with_limits(limits(FakeClock(), daily=0, per_hour=1))

    first = chat(client, "Hello", user_id="farmer-001")
    second = chat(client, "Hello again", user_id="farmer-001")
    other = chat(client, "Hello", user_id="farmer-002")

    assert first["answer"] == "First answer."
    assert second["answer"] == RATE_LIMIT_REACHED
    assert second["guardrails"] == ["rate_limit"]
    assert other["answer"] == "Other farmer."
    assert models["orchestrator"].calls == 2
