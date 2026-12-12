"""Helpers for tests that run the real agents behind POST /chat, each with a scripted model."""

import asyncio

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.market import build_market_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.orchestrator.tools import make_market_tool
from agrivibe.agents.weather import build_weather_agent
from agrivibe.core.guardrails import advisory_guardrails, orchestrator_guardrails, specialist_guardrails
from agrivibe.core.mcp import MarketTools
from agrivibe.dependencies import get_chat_service, get_memory_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService
from agrivibe.service.memory import MemoryService
from tests.fakes import ScriptedChatModel, fake_market, load_fake_fieldsat


def calls(*tool_calls):
    """One model turn that calls one or more tools. Several calls run in parallel."""
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"{name}-{i}"} for i, (name, args) in enumerate(tool_calls)],
    )


def use_orchestrator(vector_store, settings=None, moderate=None, market=None, store=None, **replies):
    """Builds the real agents, each with a scripted model, and puts them behind POST /chat.

    Pass `settings` to add the guardrails those settings ask for (Lesson 3), and `moderate`
    to stand in for the moderation model. `market` defaults to the fake market server, not yet
    loaded: ask_market_agent loads it on first use, as the app does. `store` is the farmers'
    long-term memory, a fresh InMemoryStore by default; GET and DELETE /memory use it too.
    The Market Agent's scripted replies go in `market_agent`, since `market` is the server.

    Returns the orchestrator and the scripted models by name, so a test can read what
    each model was sent.
    """
    names = ["orchestrator", "weather", "farm_context", "knowledge", "market_agent", "advisory"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    specialist_guards = specialist_guardrails(settings) if settings else []
    market = market if market is not None else MarketTools(fake_market())
    market_tool = make_market_tool(market, lambda m: build_market_agent(models["market_agent"], m, specialist_guards))
    store = store if store is not None else InMemoryStore()
    checkpointer = InMemorySaver()
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        build_weather_agent(models["weather"], fieldsat, specialist_guards),
        build_farm_context_agent(models["farm_context"], fieldsat, specialist_guards),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        build_advisory_agent(models["advisory"], advisory_guardrails(settings) if settings else []),
        checkpointer=checkpointer,
        store=store,
        guardrails=orchestrator_guardrails(settings, moderate) if settings else [],
        market_tool=market_tool,
    )
    service = ChatService(agent, store=store)
    memory_service = MemoryService(store, checkpointer)
    app.dependency_overrides[get_chat_service] = lambda: service
    app.dependency_overrides[get_memory_service] = lambda: memory_service
    return agent, models


def chat(client, message, user_id="farmer-001", thread_id=None):
    return client.post("/chat", json={"message": message, "user_id": user_id, "thread_id": thread_id}).json()
