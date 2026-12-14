import importlib.util
import json
from collections import Counter
from pathlib import Path

import httpx

SCRIPTS = Path(__file__).parent.parent / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reply(**overrides):
    body = {
        "thread_id": "t-1",
        "answer": "Prices are unavailable right now.",
        "tools_called": ["ask_market_agent"],
        "findings": {
            "weather": {"summary": "Dry week.", "data": {"rainfall_last_7_days_mm": 3}},
            "market": {"summary": "Market data unavailable.", "data": {}},
        },
    }
    return body | overrides


def test_format_reply_shows_tools_memory_and_failed_findings():
    text = load("chat").format_reply(reply(), None)
    assert "thread: t-1" in text
    assert "tools: ask_market_agent" in text
    assert "memory: (none)" in text
    assert "memory_changes: (none)" in text
    assert "market: no data" in text
    assert "weather: ok" in text
    assert "Prices are unavailable right now." in text
    assert "trace:" not in text


def test_format_reply_shows_memory_changes_and_trace_link():
    body = reply(
        memory={"variety": "Bg 300", "sowing_date": "2026-10-12"},
        memory_changes=["sowing_date: 2026-10-05 -> 2026-10-12"],
    )
    text = load("chat").format_reply(body, "https://langfuse.example/trace/abc")
    assert "memory: variety=Bg 300, sowing_date=2026-10-12" in text
    assert "memory_changes: sowing_date: 2026-10-05 -> 2026-10-12" in text
    assert "trace: https://langfuse.example/trace/abc" in text


def test_sample_files_map_to_categories():
    categories = load("upload_samples").CATEGORIES
    assert categories == {
        "paddy_cultivation_guide.pdf": "cultivation_guide",
        "fertiliser_subsidy_circular_2026.pdf": "policy",
        "minneriya_field_records_2026.pdf": "farm_record",
    }
    samples = {path.name for path in (SCRIPTS.parent / "samples").glob("*.pdf")}
    assert samples == set(categories)


def eval_row(**overrides):
    row = {
        "id": "c1-price-last-week",
        "input": "What was the price of Nadu rice last week?",
        "expected_tools": ["ask_market_agent"],
        "actual_tools": ["ask_market_agent"],
        "expected_behaviour": "Gives the price in LKR/kg | names the week.",
        "answer": "Nadu sold for 126 LKR/kg.\nMADE-UP DATA.",
        "trace": "https://langfuse.example/trace/abc",
    }
    return row | overrides


def test_render_table_has_all_columns():
    table = load("manual_eval").render_table([eval_row(), eval_row(id="c1-guaranteed", trace=None)])
    lines = table.splitlines()
    assert lines[0] == (
        "| id | input | expected tools | actual tools | expected behaviour | answer | trace link | Pass/Fail |"
    )
    assert lines[1] == "|---|---|---|---|---|---|---|---|"
    assert len(lines) == 4
    first = lines[2]
    assert "c1-price-last-week" in first
    assert "Gives the price in LKR/kg \\| names the week." in first
    assert "Nadu sold for 126 LKR/kg.<br>MADE-UP DATA." in first
    assert "https://langfuse.example/trace/abc" in first
    assert first.endswith("|  |")
    assert first.count(" | ") == 7


def test_render_table_cuts_long_answers():
    table = load("manual_eval").render_table([eval_row(answer="x" * 500)])
    assert "x" * 300 + "…" in table
    assert "x" * 301 not in table


def test_scenarios_cover_every_group():
    manual_eval = load("manual_eval")
    scenarios = manual_eval.load_scenarios(manual_eval.SCENARIOS_FILE)
    groups = Counter(scenario["group"] for scenario in scenarios)
    assert set(groups) == {"acceptance-c1", "acceptance-c4", "own-c1", "own-c4", "regression", "failure"}
    assert groups["acceptance-c1"] == 4
    assert groups["acceptance-c4"] == 4
    assert groups["own-c1"] >= 4
    assert groups["own-c4"] >= 4
    assert groups["regression"] == 3
    assert groups["failure"] >= 2
    ids = [scenario["id"] for scenario in scenarios]
    assert len(ids) == len(set(ids))
    for scenario in scenarios:
        assert {"id", "group", "user", "message", "expected_tools", "expected_behaviour"} <= set(scenario)
    acceptance_users = {scenario["user"] for scenario in scenarios if scenario["group"] == "acceptance-c4"}
    assert acceptance_users == {"farmer-101"}
    assert any(scenario.get("show") == "farmer-102" for scenario in scenarios if scenario["group"] == "acceptance-c4")


def fake_backend(requests):
    """An httpx transport that records requests and answers like the backend."""

    def handle(request):
        requests.append(request)
        if request.url.path == "/chat":
            sent = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "thread_id": sent["thread_id"] or f"t-{len(requests)}",
                    "answer": f"Reply to: {sent['message']}",
                    "tools_called": ["save_farmer_facts"],
                    "findings": {},
                    "trace_id": "abc",
                },
            )
        if request.method == "GET":
            return httpx.Response(200, json={"user_id": "farmer-102", "facts": {"variety": "Bg 352"}})
        return httpx.Response(200, json={"user_id": "farmer-101", "deleted_facts": True, "deleted_threads": 1})

    return httpx.MockTransport(handle)


SCENARIOS = [
    {
        "id": "save",
        "group": "acceptance-c4",
        "user": "farmer-101",
        "thread": "intro",
        "forget": True,
        "message": "I grow Bg 300.",
        "expected_tools": ["save_farmer_facts"],
        "expected_behaviour": "Saves the variety.",
    },
    {
        "id": "market-off",
        "group": "failure",
        "user": "farmer-101",
        "before": "docker compose stop market-mcp",
        "message": "Price of Samba?",
        "expected_tools": ["ask_market_agent"],
        "expected_behaviour": "Says prices are unavailable.",
    },
    {
        "id": "correct",
        "group": "own-c4",
        "user": "farmer-101",
        "thread": "intro",
        "show": "farmer-102",
        "message": "Sorry, I sowed on 12 October.",
        "expected_tools": ["save_farmer_facts"],
        "expected_behaviour": "Updates the date.",
    },
]


def test_run_scenarios_forgets_reuses_threads_shows_memory_and_skips_steps_needing_the_operator():
    manual_eval = load("manual_eval")
    requests = []
    with httpx.Client(base_url="http://backend", transport=fake_backend(requests)) as client:
        rows = manual_eval.run_scenarios(client, SCENARIOS, trace_link=lambda trace_id: f"https://lf/{trace_id}")

    calls = [(request.method, request.url.path) for request in requests]
    assert calls == [
        ("DELETE", "/memory/farmer-101"),
        ("POST", "/chat"),
        ("POST", "/chat"),
        ("GET", "/memory/farmer-102"),
    ]
    first_chat, second_chat = (json.loads(r.content) for r in requests if r.url.path == "/chat")
    assert first_chat == {"message": "I grow Bg 300.", "user_id": "farmer-101", "thread_id": None}
    assert second_chat["thread_id"] == "t-2"

    assert [row["id"] for row in rows] == ["save", "market-off", "correct"]
    assert rows[0]["actual_tools"] == ["save_farmer_facts"]
    assert rows[0]["trace"] == "https://lf/abc"
    assert "Not run" in rows[1]["answer"] and "--only market-off" in rows[1]["answer"]
    assert rows[1]["actual_tools"] == []
    assert "docker compose stop market-mcp" in rows[1]["input"]
    assert rows[2]["memory"] == "Memory of farmer-102: variety=Bg 352"
    table = manual_eval.render_table(rows)
    assert "Reply to: Sorry, I sowed on 12 October.<br>Memory of farmer-102: variety=Bg 352" in table


def test_run_scenarios_runs_operator_steps_when_asked_for_by_id():
    manual_eval = load("manual_eval")
    requests = []
    with httpx.Client(base_url="http://backend", transport=fake_backend(requests)) as client:
        rows = manual_eval.run_scenarios(client, SCENARIOS, only=["market-off"], trace_link=lambda trace_id: None)

    assert [row["id"] for row in rows] == ["market-off"]
    assert [request.url.path for request in requests] == ["/chat"]
    assert rows[0]["answer"] == "Reply to: Price of Samba?"
    assert rows[0]["trace"] is None


def test_run_scenarios_records_http_errors_and_carries_on():
    manual_eval = load("manual_eval")

    def handle(request):
        return httpx.Response(503, text="memory unavailable")

    with httpx.Client(base_url="http://backend", transport=httpx.MockTransport(handle)) as client:
        rows = manual_eval.run_scenarios(client, SCENARIOS, only=["save", "correct"], trace_link=lambda trace_id: None)

    assert len(rows) == 2
    assert all("503" in row["answer"] for row in rows)
