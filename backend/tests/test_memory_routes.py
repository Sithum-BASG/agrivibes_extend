"""GET and DELETE /memory/{user_id}: what is saved about a farmer, and forgetting it."""

import asyncio

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.orchestrator.memory import FACTS_KEY, checkpoint_thread_id, facts_namespace, threads_namespace
from tests.agents import calls, chat, use_orchestrator
from tests.fakes import BrokenStore

M = "SL-PADDY-MINNERIYA"
THREE = {"field_id": M, "variety": "Bg 300", "sowing_date": "2026-10-10"}


def saved(store, user_id):
    item = store.get(facts_namespace(user_id), FACTS_KEY)
    return item.value if item is not None else None


def checkpoint(agent, user_id, thread_id):
    config = {"configurable": {"thread_id": checkpoint_thread_id(user_id, thread_id)}}
    return asyncio.run(agent.checkpointer.aget_tuple(config))


def human_texts(messages):
    return [m.text for m in messages if m.type == "human"]


def test_get_memory_shows_facts(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    use_orchestrator(vector_store, store=store)

    response = client.get("/memory/farmer-101")

    assert response.status_code == 200
    assert response.json() == {"user_id": "farmer-101", "facts": THREE}


def test_get_memory_none(client, vector_store):
    use_orchestrator(vector_store, store=InMemoryStore())

    response = client.get("/memory/farmer-101")

    assert response.status_code == 200
    assert response.json() == {"user_id": "farmer-101", "facts": None}


def test_delete_removes_facts_and_threads_only_for_that_farmer(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    store.put(facts_namespace("farmer-102"), FACTS_KEY, {"variety": "Bg 352"})
    agent, _ = use_orchestrator(
        vector_store, store=store, orchestrator=[AIMessage(content="Hello."), AIMessage(content="Hello again.")]
    )
    threads = [chat(client, "Hi", user_id="farmer-101")["thread_id"] for _ in range(2)]
    assert all(checkpoint(agent, "farmer-101", t) is not None for t in threads)

    response = client.delete("/memory/farmer-101")

    assert response.status_code == 200
    assert response.json() == {"user_id": "farmer-101", "deleted_facts": True, "deleted_threads": 2}
    assert saved(store, "farmer-101") is None
    assert all(checkpoint(agent, "farmer-101", t) is None for t in threads)
    assert store.search(threads_namespace("farmer-101")) == []
    assert saved(store, "farmer-102") == {"variety": "Bg 352"}


def test_delete_twice_is_idempotent(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello.")])
    chat(client, "Hi", user_id="farmer-101")

    first = client.delete("/memory/farmer-101")
    second = client.delete("/memory/farmer-101")

    assert first.json() == {"user_id": "farmer-101", "deleted_facts": True, "deleted_threads": 1}
    assert second.status_code == 200
    assert second.json() == {"user_id": "farmer-101", "deleted_facts": False, "deleted_threads": 0}


def test_after_delete_next_question_has_no_saved_field(client, vector_store):
    store = InMemoryStore()
    store.put(facts_namespace("farmer-101"), FACTS_KEY, THREE)
    _, models = use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Which field?")])

    client.delete("/memory/farmer-101")
    body = chat(client, "Is my field stressed?", user_id="farmer-101")

    system = models["orchestrator"].received[0][0].text
    assert "saved facts" not in system
    assert M not in system
    assert body["memory"] is None


def test_restart_keeps_facts(client, vector_store):
    store = InMemoryStore()
    use_orchestrator(
        vector_store,
        store=store,
        orchestrator=[calls(("save_farmer_facts", {"field_id": M, "variety": "Bg 300"})), AIMessage(content="Noted.")],
    )
    chat(client, "My field is Minneriya, Bg 300.", user_id="farmer-101")

    # A restart: new agents, new service, a fresh checkpointer; only the store is the same.
    agent, models = use_orchestrator(vector_store, store=store, orchestrator=[AIMessage(content="Hello again.")])
    assert isinstance(agent.checkpointer, InMemorySaver)
    chat(client, "Hi", user_id="farmer-101")

    system = models["orchestrator"].received[0][0].text
    assert f"This farmer's saved facts: field {M}, variety Bg 300." in system


def test_memory_routes_503_when_store_down(client, vector_store):
    use_orchestrator(vector_store, store=BrokenStore())

    for response in (client.get("/memory/farmer-101"), client.delete("/memory/farmer-101")):
        assert response.status_code == 503
        assert response.json() == {"detail": "Memory is unavailable right now."}


def test_memory_route_rejects_dotted_user_id(client, vector_store):
    use_orchestrator(vector_store, store=InMemoryStore())

    assert client.get("/memory/a.b").status_code == 422
    assert client.delete("/memory/a.b").status_code == 422


def test_other_farmer_cannot_continue_or_delete_a_thread(client, vector_store):
    store = InMemoryStore()
    agent, models = use_orchestrator(
        vector_store, store=store, orchestrator=[AIMessage(content="Hello, 101."), AIMessage(content="Hello, 102.")]
    )
    thread_id = chat(client, "I am farmer 101.", user_id="farmer-101")["thread_id"]

    body = chat(client, "What did I say before?", user_id="farmer-102", thread_id=thread_id)

    assert body["thread_id"] == thread_id
    assert human_texts(models["orchestrator"].received[1]) == ["What did I say before?"]  # a fresh conversation

    response = client.delete("/memory/farmer-102")

    assert response.json()["deleted_threads"] == 1
    assert checkpoint(agent, "farmer-102", thread_id) is None
    kept = checkpoint(agent, "farmer-101", thread_id)
    assert kept is not None
    assert human_texts(kept.checkpoint["channel_values"]["messages"]) == ["I am farmer 101."]
    assert store.get(threads_namespace("farmer-101"), thread_id) is not None
