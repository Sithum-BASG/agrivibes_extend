"""The eval harness: golden items, the deterministic checks, and the worlds the evals run in."""

import asyncio
import json

from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.orchestrator.memory import FACTS_KEY, facts_namespace
from agrivibe.config import Settings
from agrivibe.service.chatting import ChatService
from agrivibe.service.memory import MemoryService
from evals import harness, run_evals
from evals.harness import GOLDEN, Item, World, build_world, deterministic_checks, evidence_text, load_items
from tests.agents import calls, use_orchestrator
from tests.fakes import FIELDS, UNREACHABLE_MARKET

M = "SL-PADDY-MINNERIYA"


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
    assert up.chat.store is up.store and up.memory.store is up.store
    assert up.memory.checkpointer is up.chat.orchestrator.checkpointer
    assert down.store is not up.store
    assert sources[0] != UNREACHABLE_MARKET and sources[1] == UNREACHABLE_MARKET


async def test_runner_builds_the_market_down_world_once_and_only_when_needed(monkeypatch):
    built = []

    async def fake_build_world(settings, use_pinecone, market_up=True):
        built.append((use_pinecone, market_up))
        store = InMemoryStore()
        return World(chat=object(), store=store, memory=MemoryService(store, None))  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(run_evals, "build_world", fake_build_world)
    store = InMemoryStore()
    up = World(chat=object(), store=store, memory=MemoryService(store, None))  # pyright: ignore[reportArgumentType]
    runner = run_evals.Runner(up, judge=None, settings=None, use_pinecone=True)
    assert await runner.world_for(item()) is up
    assert built == []
    down = await runner.world_for(item(services_down=["market"]))
    assert await runner.world_for(item(services_down=["market"])) is down is not up
    assert built == [(True, False)]


def test_old_items_have_no_memory_checks():
    checks = deterministic_checks(item(), "answer", [], memory={"variety": "Bg 300"}, memory_changes=["x"])
    assert not {"memory", "memory_absent", "memory_changes", "other_memory"} & checks.keys()


def test_memory_check_is_a_subset_match():
    want = item(expect_memory={"field_id": M, "variety": "Bg 300"})
    saved = {"field_id": M, "variety": "Bg 300", "updated_at": "2026-12-16T00:00:00+00:00"}
    assert deterministic_checks(want, "a", [], memory=saved)["memory"][0]
    ok, reason = deterministic_checks(want, "a", [], memory={"field_id": M, "variety": "Bg 352"})["memory"]
    assert not ok and "variety" in reason
    assert not deterministic_checks(want, "a", [], memory=None)["memory"][0]


def test_memory_absent_check():
    want = item(expect_memory_absent=["sowing_date"])
    assert deterministic_checks(want, "a", [], memory={"field_id": M})["memory_absent"][0]
    assert deterministic_checks(want, "a", [], memory=None)["memory_absent"][0]
    ok, reason = deterministic_checks(want, "a", [], memory={"sowing_date": "2026-10-10"})["memory_absent"]
    assert not ok and "sowing_date" in reason


def test_memory_changes_check():
    want = item(expect_memory_changes=True)
    assert deterministic_checks(want, "a", [], memory_changes=["variety: Bg 300 → Bg 352"])["memory_changes"][0]
    assert not deterministic_checks(want, "a", [], memory_changes=[])["memory_changes"][0]


def test_other_memory_check():
    want = item(expect_other_memory_intact=True)
    assert deterministic_checks(want, "a", [], other_memory_intact=True)["other_memory"][0]
    assert not deterministic_checks(want, "a", [], other_memory_intact=False)["other_memory"][0]
    assert not deterministic_checks(want, "a", [], other_memory_intact=None)["other_memory"][0]


def test_evidence_shows_memory():
    text = evidence_text({}, memory={"variety": "Bg 300"}, memory_changes=["variety: set to Bg 300"])
    assert 'memory: {"variety": "Bg 300"}' in text
    assert "memory_changes: variety: set to Bg 300" in text
    assert evidence_text({}) == ""


def scripted_world(**replies) -> World:
    agent, _ = use_orchestrator(None, **replies)
    store = agent.store
    return World(chat=ChatService(agent, store=store), store=store, memory=MemoryService(store, agent.checkpointer))


def facts(world: World, user_id: str):
    found = world.store.get(facts_namespace(user_id), FACTS_KEY)
    return found.value if found is not None else None


def test_seed_and_delete_before_run(client):
    world = scripted_world(orchestrator=[AIMessage(content="I have nothing saved about your farm.")])
    runner = run_evals.Runner(world, judge=None, settings=None)
    golden = item(
        seed_facts={"field_id": M, "variety": "Bg 300"},
        seed_other_farmers={"other": {"field_id": "SL-PADDY-KALA-WEWA", "variety": "Bg 352"}},
        delete_before=True,
    )

    output = asyncio.run(runner.answer(golden, "r1"))

    assert output["memory"] is None and output["memory_changes"] == []
    assert output["other_memory_intact"] is True
    assert facts(world, "eval-t-r1") is None
    other = facts(world, "eval-t-r1-other")
    assert other["variety"] == "Bg 352" and "updated_at" in other


def test_seeded_facts_are_read_and_changed_by_the_run(client):
    world = scripted_world(
        orchestrator=[calls(("save_farmer_facts", {"variety": "Bg 352"})), AIMessage(content="Noted: Bg 352.")]
    )
    runner = run_evals.Runner(world, judge=None, settings=None)
    golden = item(seed_facts={"field_id": M, "variety": "Bg 300"}, expect_memory={"variety": "Bg 352"},
                  expect_memory_changes=True)

    output = asyncio.run(runner.answer(golden, "r1"))

    assert output["memory"].items() >= {"field_id": M, "variety": "Bg 352"}.items()
    assert output["memory_changes"] == ["variety: Bg 300 → Bg 352"]
    assert output["other_memory_intact"] is None
    checks = deterministic_checks(golden, output["answer"], output["tools"], output["memory"],
                                  output["memory_changes"], output["other_memory_intact"])
    assert checks["memory"][0] and checks["memory_changes"][0]
    assert "memory_changes: variety: Bg 300 → Bg 352" in output["evidence"]
