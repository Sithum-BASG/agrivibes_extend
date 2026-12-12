"""Farmer facts through POST /chat: saved only by save_farmer_facts, reused in later conversations."""

from datetime import date

import pytest
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.orchestrator import tools
from agrivibe.agents.orchestrator.memory import FACTS_KEY, facts_namespace, merge_changes, threads_namespace
from tests.agents import calls, chat, use_orchestrator
from tests.fakes import BrokenStore
from tests.test_chat import FIELD_STATE

M = "SL-PADDY-MINNERIYA"
KW = "SL-PADDY-KALA-WEWA"
THREE = {"field_id": M, "variety": "Bg 300", "sowing_date": "2026-10-10"}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(tools, "today", lambda: date(2026, 12, 16))


def saved(store, user_id="farmer-101"):
    item = store.get(facts_namespace(user_id), FACTS_KEY)
    return item.value if item is not None else None


def tool_result(model, call=1):
    """The tool message the orchestrator model read on its `call`-th call."""
    return model.received[call][-1].text


def test_merge_changes_clears_on_empty_update():
    assert merge_changes(["a"], ["b"]) == ["a", "b"]
    assert merge_changes(["a"], []) == []


def test_stated_facts_are_saved(client, vector_store):
    store = InMemoryStore()
    _, models = use_orchestrator(
        vector_store,
        store=store,
        orchestrator=[
            calls(("save_farmer_facts", {"field_id": M, "variety": "BG 300", "sowing_date": "10-10"})),
            AIMessage(content="Noted: Minneriya, Bg 300, sown 10 October."),
        ],
    )

    body = chat(client, "My field is Minneriya, Bg 300, sown 10 October.", user_id="farmer-101")

    assert body["tools_called"] == ["save_farmer_facts"]
    facts = saved(store)
    assert facts.items() >= THREE.items()
    assert "updated_at" in facts
    assert tool_result(models["orchestrator"]) == (
        f"Saved. Changes: field_id: set to {M}; variety: set to Bg 300; sowing_date: set to 2026-10-10"
    )


def test_same_facts_again_change_nothing(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, {**THREE, "updated_at": "2026-12-01T00:00:00+00:00"})
    _, models = use_orchestrator(
        vector_store,
        store=store,
        orchestrator=[calls(("save_farmer_facts", {"variety": "bg300", "field_id": None})), AIMessage(content="Ok.")],
    )

    chat(client, "It's Bg 300.", user_id="farmer-101")

    assert tool_result(models["orchestrator"]) == "Saved. Changes: none"
    assert saved(store)["updated_at"] == "2026-12-01T00:00:00+00:00"


def test_save_requirements_alone_saves_nothing(client, vector_store):
    store = InMemoryStore()
    use_orchestrator(vector_store, store=store, **FIELD_STATE)

    chat(client, "Is my Minneriya field stressed?", user_id="farmer-101")

    assert saved(store) is None


def test_saved_facts_reach_the_next_thread_prompt(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    _, models = use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello again.")])

    chat(client, "Hi", user_id="farmer-101")  # a new thread_id

    system = models["orchestrator"].received[0][0].text
    assert f"This farmer's saved facts: field {M}, variety Bg 300, sown 2026-10-10." in system
    assert "take precedence over farm records" in system


def test_only_saved_facts_are_described(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, {"variety": "Bg 300"})
    _, models = use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello.")])

    chat(client, "Hi", user_id="farmer-101")

    system = models["orchestrator"].received[0][0].text
    assert "This farmer's saved facts: variety Bg 300. Use them" in system


def test_other_farmer_never_sees_facts(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    _, models = use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello.")])

    chat(client, "Hi", user_id="farmer-102")

    system = models["orchestrator"].received[0][0].text
    assert "Bg 300" not in system
    assert "saved facts" not in system


def test_future_date_not_saved(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    _, models = use_orchestrator(
        vector_store,
        store=store,
        orchestrator=[
            calls(("save_farmer_facts", {"variety": "Bg 352", "sowing_date": "2027-01-05"})),
            AIMessage(content="Can you confirm the sowing date?"),
        ],
    )

    chat(client, "I sowed Bg 352 on 5 January 2027.", user_id="farmer-101")

    result = tool_result(models["orchestrator"])
    assert result.startswith("Not saved: 2027-01-05 is in the future.")
    assert result.endswith("Ask the farmer to confirm.")
    assert saved(store) == THREE


def test_broken_store_still_answers(client, vector_store):
    _, models = use_orchestrator(
        vector_store,
        store=BrokenStore(),
        orchestrator=[
            calls(("save_farmer_facts", {"field_id": M})),
            AIMessage(content="I could not save that, but here is my answer."),
        ],
    )

    response = client.post("/chat", json={"message": "My field is Minneriya.", "user_id": "farmer-101"})

    assert response.status_code == 200
    assert response.json()["answer"] == "I could not save that, but here is my answer."
    assert "memory_unavailable" in response.json()["guardrails"]
    assert tool_result(models["orchestrator"]) == "Could not save the farm details right now."


def test_broken_store_without_a_save_still_answers(client, vector_store):
    use_orchestrator(vector_store, store=BrokenStore(), orchestrator=[AIMessage(content="Hello.")])

    response = client.post("/chat", json={"message": "Hi", "user_id": "farmer-101"})

    assert response.status_code == 200
    assert response.json()["answer"] == "Hello."
    assert "memory_unavailable" in response.json()["guardrails"]
    assert response.json()["memory"] is None


def test_response_shows_memory_and_changes(client, vector_store):
    use_orchestrator(
        vector_store,
        store=InMemoryStore(),
        orchestrator=[
            calls(("save_farmer_facts", {"field_id": M, "variety": "bg300", "sowing_date": "10-10"})),
            AIMessage(content="Noted."),
        ],
    )

    body = chat(client, "My field is Minneriya, Bg 300, sown 10 October.", user_id="farmer-101")

    assert body["memory"]["variety"] == "Bg 300"
    assert body["memory"].items() >= THREE.items()
    assert len(body["memory_changes"]) == 3


def test_field_update_reports_change(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    use_orchestrator(
        vector_store,
        store=store,
        orchestrator=[calls(("save_farmer_facts", {"field_id": KW})), AIMessage(content="Updated.")],
    )

    body = chat(client, "My field is Kala Wewa now.", user_id="farmer-101")

    assert body["memory"] == {"field_id": KW, "updated_at": body["memory"]["updated_at"]}
    assert body["memory_changes"][0] == f"field_id: {M} → {KW}"


def test_changes_are_reported_only_for_their_turn(client, vector_store):
    use_orchestrator(
        vector_store,
        store=InMemoryStore(),
        orchestrator=[
            calls(("save_farmer_facts", {"field_id": M})),
            AIMessage(content="Noted."),
            AIMessage(content="Hello."),
        ],
    )

    first = chat(client, "My field is Minneriya.", user_id="farmer-101")
    second = chat(client, "Hi", user_id="farmer-101", thread_id=first["thread_id"])

    assert first["memory_changes"] == [f"field_id: set to {M}"]
    assert second["memory_changes"] == []
    assert second["memory"]["field_id"] == M


def test_thread_is_indexed_for_the_farmer(client, vector_store):
    store = InMemoryStore()
    use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello.")])

    body = chat(client, "Hi", user_id="farmer-101")

    item = store.get(threads_namespace("farmer-101"), body["thread_id"])
    assert item is not None
    assert "last_seen" in item.value
    assert store.search(threads_namespace("farmer-102")) == []
