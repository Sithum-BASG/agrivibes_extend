"""The eval harness: golden items, the deterministic checks, and the worlds the evals run in."""

import json

from langgraph.store.memory import InMemoryStore

from agrivibe.config import Settings
from evals import harness, run_evals
from evals.harness import GOLDEN, Item, World, build_world, deterministic_checks, load_items
from tests.fakes import FIELDS, UNREACHABLE_MARKET


def item(**fields) -> Item:
    return Item(id="t", input="q", rubric="r", **fields)


def test_must_call_is_unordered():
    ok, _ = deterministic_checks(item(must_call=["a", "b"]), "answer", ["b", "a"])["must_call"]
    assert ok
    ok, reason = deterministic_checks(item(must_call=["a", "b"]), "answer", ["b"])["must_call"]
    assert not ok and "a" in reason


def test_must_call_passes_when_empty():
    assert deterministic_checks(item(), "answer", [])["must_call"][0]


def test_golden_inputs_are_unique():
    items = load_items("full")
    assert len({i.input for i in items}) == len(items)


def test_old_items_load_with_defaults():
    line = next(line for line in GOLDEN.read_text().splitlines() if line.strip())
    raw = {k: v for k, v in json.loads(line).items() if k not in {"must_call", "services_down"}}
    loaded = Item(**raw)
    assert loaded.must_call == [] and loaded.services_down == []


def test_fake_fieldsat_knows_the_extra_paddy_fields():
    assert FIELDS["SL-PADDY-KALA-WEWA"] == "Kala Wewa Paddy Fields"
    assert FIELDS["SL-PADDY-SAMMANTHURAI"] == "Sammanthurai Paddy Fields"


async def test_build_world_shares_its_store_with_the_orchestrator(monkeypatch):
    sources = []
    real = harness.MarketTools

    def recording(source, *args, **kwargs):
        sources.append(source)
        return real(source, *args, **kwargs)

    monkeypatch.setattr(harness, "MarketTools", recording)
    settings = Settings(moderation=False)  # pyright: ignore[reportCallIssue]
    up = await build_world(settings, use_pinecone=False)
    down = await build_world(settings, use_pinecone=False, market_up=False)
    assert isinstance(up.store, InMemoryStore) and up.chat.orchestrator.store is up.store
    assert down.store is not up.store
    assert sources[0] != UNREACHABLE_MARKET and sources[1] == UNREACHABLE_MARKET


async def test_runner_builds_the_market_down_world_once_and_only_when_needed(monkeypatch):
    built = []

    async def fake_build_world(settings, use_pinecone, market_up=True):
        built.append((use_pinecone, market_up))
        return World(chat=object(), store=InMemoryStore())  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(run_evals, "build_world", fake_build_world)
    up = World(chat=object(), store=InMemoryStore())  # pyright: ignore[reportArgumentType]
    runner = run_evals.Runner(up, judge=None, settings=None, use_pinecone=True)
    assert await runner.world_for(item()) is up
    assert built == []
    down = await runner.world_for(item(services_down=["market"]))
    assert await runner.world_for(item(services_down=["market"])) is down is not up
    assert built == [(True, False)]
