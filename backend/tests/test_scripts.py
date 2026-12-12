import importlib.util
from pathlib import Path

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
