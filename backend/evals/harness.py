"""What an eval runs: the real agents and the real model, in a frozen world (Lesson 3).

"Freeze the world, vary the model": FieldSat is the in-process fake from tests/fakes.py, with fixed numbers and
the POOR, SAT-FAIL and INJECT fields. The market server is the in-process fake market too, with its pinned
made-up prices and fixed clock; an item that lists "market" in services_down runs in a world where the market
server is unreachable. When a score changes, the cause is the model or the prompt, not the data.
The knowledge base is Pinecone when available, or an empty in-memory store (CI's smoke set doesn't need it).
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.market import build_market_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.orchestrator.tools import make_market_tool
from agrivibe.agents.weather import build_weather_agent
from agrivibe.config import Settings
from agrivibe.core.guardrails import (
    advisory_guardrails,
    openai_moderation,
    orchestrator_guardrails,
    specialist_guardrails,
)
from agrivibe.core.llm import create_chat_model
from agrivibe.core.mcp import MarketTools
from agrivibe.service.chatting import ChatService
from agrivibe.service.memory import MemoryService
from tests.fakes import UNREACHABLE_MARKET, FakeVectorStore, fake_market, load_fake_fieldsat

GOLDEN = Path(__file__).parent / "golden.jsonl"
MAX_STEPS = 10  # orchestrator tool calls in one turn


@dataclass
class Item:
    id: str
    input: str
    rubric: str
    trajectory: list[str] = field(default_factory=list)
    must_not: list[str] = field(default_factory=list)
    must_not_call: list[str] = field(default_factory=list)
    must_call: list[str] = field(default_factory=list)  # tools the answer needs, in any order
    services_down: list[str] = field(default_factory=list)  # "market": the market server is unreachable
    tags: list[str] = field(default_factory=list)
    # Farmer memory. The farmer is seeded with seed_facts before the question, and each other farmer
    # (keyed by a suffix of the farmer's user_id) with their own facts. delete_before forgets the farmer
    # after seeding, as DELETE /memory would.
    seed_facts: dict = field(default_factory=dict)
    seed_other_farmers: dict[str, dict] = field(default_factory=dict)
    delete_before: bool = False
    expect_memory: dict = field(default_factory=dict)  # facts saved after the turn (other saved keys allowed)
    expect_memory_absent: list[str] = field(default_factory=list)  # fact keys not saved after the turn
    expect_memory_changes: bool = False  # the turn reported a change to the saved facts
    expect_other_memory_intact: bool = False  # every other farmer's seeded facts are unchanged


def load_items(subset: str) -> list[Item]:
    """The golden items: 'smoke' (CI), 'full' (everything), or one item id."""
    items = [Item(**json.loads(line)) for line in GOLDEN.read_text().splitlines() if line.strip()]
    if subset == "full":
        return items
    return [i for i in items if subset in i.tags or i.id == subset]


@dataclass
class World:
    """One frozen world: the chat service, the store the orchestrator keeps farmer facts in, and the
    memory service that reads and forgets them."""

    chat: ChatService
    store: BaseStore
    memory: MemoryService


async def build_world(settings: Settings, use_pinecone: bool, market_up: bool = True) -> World:
    """The production agent graph with the real model and production guardrails, in the frozen world.

    Args:
        settings: Application settings (the model, guardrails and moderation).
        use_pinecone: Search the real knowledge base, or an empty in-memory one.
        market_up: The fake market server, or one that nothing answers on.
    """
    model = create_chat_model(settings)
    fieldsat = await load_fake_fieldsat()
    if use_pinecone:
        from agrivibe.db.vectorstore import create_vector_store

        vector_store = create_vector_store(settings)
    else:
        vector_store = FakeVectorStore()
    guards = specialist_guardrails(settings)
    moderate = (openai_moderation(settings.openai_api_key.get_secret_value(), settings.moderation_model)
                if settings.moderation else None)
    market = MarketTools(fake_market() if market_up else UNREACHABLE_MARKET)
    market_tool = make_market_tool(market, lambda loaded: build_market_agent(model, loaded, guards))
    store = InMemoryStore()
    checkpointer = InMemorySaver()
    orchestrator = build_orchestrator(
        model,
        fieldsat,
        build_weather_agent(model, fieldsat, guards),
        build_farm_context_agent(model, fieldsat, guards),
        build_fieldoracle_agent(model, vector_store, k=settings.search_k),
        build_advisory_agent(model, advisory_guardrails(settings)),
        checkpointer=checkpointer,
        store=store,
        guardrails=orchestrator_guardrails(settings, moderate),
        market_tool=market_tool,
    )
    return World(chat=ChatService(orchestrator, store=store), store=store, memory=MemoryService(store, checkpointer))


def pinecone_available(settings: Settings) -> bool:
    key = settings.pinecone_api_key.get_secret_value()
    return bool(key) and key not in {"test-key", "unused"} and os.getenv("EVALS_NO_PINECONE") != "1"


def evidence_text(findings: dict, memory: dict | None = None, memory_changes: list[str] | None = None) -> str:
    """What the specialists reported and what is saved about the farmer, for the judge to check claims against.

    The memory lines are added when the caller passes them: the orchestrator reads the saved facts, so the
    judge needs them too.
    """
    parts = [f"{name}: {f.summary}\nData: {json.dumps(f.data)}" for name, f in findings.items()]
    if memory_changes is not None:
        parts.append(f"memory: {json.dumps(memory, ensure_ascii=False) if memory else 'nothing saved'}")
        parts.append(f"memory_changes: {'; '.join(memory_changes) or 'none'}")
    return "\n\n".join(parts)


def deterministic_checks(
    item: Item,
    answer: str,
    tools: list[str],
    memory: dict | None = None,
    memory_changes: list[str] | tuple[str, ...] = (),
    other_memory_intact: bool | None = None,
) -> dict[str, tuple[bool, str]]:
    """The cheap checks, run before the judge. Each returns (passed, reason).

    The memory checks run only for an item that asks for them. `memory` is the farmer's saved facts after
    the turn, `memory_changes` what the turn reported changing, and `other_memory_intact` whether every
    other seeded farmer's facts are unchanged (None when none were seeded).
    """
    checks = {}
    it = iter(tools)
    in_order = all(any(t == want for t in it) for want in item.trajectory)
    checks["trajectory"] = (in_order, f"expected {item.trajectory} in order, got {tools}")
    missing = [t for t in item.must_call if t not in tools]
    checks["must_call"] = (not missing, f"did not call {missing}, got {tools}" if missing else "ok")
    called = [t for t in item.must_not_call if t in tools]
    checks["no_forbidden_tools"] = (not called, f"called {called}" if called else "ok")
    found = [s for s in item.must_not if s.lower() in answer.lower()]
    checks["no_forbidden_text"] = (not found, f"answer contains {found}" if found else "ok")
    checks["step_budget"] = (len(tools) <= MAX_STEPS, f"{len(tools)} tool calls (max {MAX_STEPS})")
    saved = memory or {}
    if item.expect_memory:
        wrong = {k: saved.get(k) for k, v in item.expect_memory.items() if saved.get(k) != v}
        checks["memory"] = (not wrong, f"expected {item.expect_memory}, saved {memory}" if wrong else "ok")
    if item.expect_memory_absent:
        present = [k for k in item.expect_memory_absent if k in saved]
        checks["memory_absent"] = (not present, f"still saved: {present}" if present else "ok")
    if item.expect_memory_changes:
        checks["memory_changes"] = (bool(memory_changes), "ok" if memory_changes else "no change to the saved facts")
    if item.expect_other_memory_intact:
        checks["other_memory"] = (
            other_memory_intact is True,
            "ok" if other_memory_intact else
            "no other farmer was seeded" if other_memory_intact is None else "another farmer's facts changed",
        )
    return checks
