"""Central memory: what the orchestrator and the specialists share, and for how long.

- Context (`FarmerContext`): who is asking. The app passes it with every run. Agents read it
  and never change it.
- State (`AgriVibeState`): one conversation, saved by the checkpointer under
  `checkpoint_thread_id(user_id, thread_id)`.
  `messages` belong to the orchestrator alone. `requirements` and `findings` are the shared
  workflow state: specialist tools read the requirements and write their findings.
- Store: what outlives a conversation. Each farmer's stated facts (field, variety, sowing date),
  under ("farmers", user_id), key "facts". Only save_farmer_facts writes them.
"""

import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, NotRequired, TypedDict, cast

from langchain.agents import AgentState
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langgraph.store.base import BaseStore

from agrivibe.core.guardrails import record

logger = logging.getLogger(__name__)

FACTS_KEY = "facts"


def facts_namespace(user_id: str) -> tuple[str, ...]:
    """Where one farmer's saved facts live in the store."""
    return ("farmers", user_id)


def threads_namespace(user_id: str) -> tuple[str, ...]:
    """Where the list of one farmer's conversations lives in the store."""
    return ("farmers", user_id, "threads")


def checkpoint_thread_id(user_id: str, thread_id: str) -> str:
    """The checkpointer's key for one farmer's conversation.

    The farmer's thread_id is chosen by the client, so it is scoped by user_id: a farmer who
    sends another farmer's thread_id starts a fresh conversation instead of reading theirs.
    A user_id never contains ":", so two farmers can never share a key.
    """
    return f"{user_id}:{thread_id}"


class FarmerFacts(TypedDict, total=False):
    """What the app remembers about one farmer between conversations."""

    field_id: str
    variety: str
    sowing_date: str  # ISO date
    updated_at: str  # ISO datetime, UTC


_FACT_KEYS = ("field_id", "variety", "sowing_date")
_CROP_KEYS = ("variety", "sowing_date")


def normalise_variety(text: str) -> str:
    """Writes a rice variety one way, so "bg300", "BG-300" and "Bg 300" are the same fact."""
    match = re.fullmatch(r"\s*bg[\s-]*(\d+)\s*", text, re.IGNORECASE)
    return f"Bg {match.group(1)}" if match else text.strip()


def parse_sowing_date(text: str, today: date) -> date:
    """Reads `YYYY-MM-DD` or `MM-DD`. Without a year, takes the most recent such date up to today.

    Raises ValueError for a date that does not exist or has not happened yet.
    """
    text = text.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            parsed = date.fromisoformat(text)
        elif match := re.fullmatch(r"(\d{2})-(\d{2})", text):
            month, day = int(match.group(1)), int(match.group(2))
            # Walk back a few years so 02-29 finds the last leap year.
            parsed = next(
                date(year, month, day)
                for year in range(today.year, today.year - 9, -1)
                if _exists(year, month, day) and date(year, month, day) <= today
            )
        else:
            raise ValueError
    except (ValueError, StopIteration):
        raise ValueError(f"{text!r} is not a valid date; use YYYY-MM-DD or MM-DD") from None
    if parsed > today:
        raise ValueError(f"{parsed.isoformat()} is in the future")
    return parsed


def _exists(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def merge_facts(old: FarmerFacts | None, new: FarmerFacts) -> tuple[FarmerFacts, list[str]]:
    """Applies new facts over the saved ones and lists what changed, for the farmer to see.

    Changing the field drops the old variety and sowing date, which belonged to the old field,
    unless the new facts give them again. `updated_at` is left for the caller to set.
    """
    old = old or {}
    merged: FarmerFacts = dict(old)  # type: ignore[assignment]
    changes: list[str] = []
    field_changed = "field_id" in old and "field_id" in new and old["field_id"] != new["field_id"]
    for key in _FACT_KEYS:
        if key in new:
            if key not in old:
                changes.append(f"{key}: set to {new[key]}")
            elif old[key] != new[key]:
                changes.append(f"{key}: {old[key]} → {new[key]}")
            merged[key] = new[key]  # type: ignore[literal-required]
        elif field_changed and key in _CROP_KEYS and key in old:
            changes.append(f"{key}: cleared (field changed)")
            del merged[key]  # type: ignore[misc]
    return merged, changes


@dataclass
class FarmerContext:
    """Who is asking. Passed with every run."""

    user_id: str


class Requirements(TypedDict):
    """What the orchestrator gathered from the farmer before calling a specialist."""

    field_id: str
    crop: str
    problem: str
    timeframe: str


class Finding(TypedDict):
    """One specialist's report: a summary to read, and the data it is based on."""

    summary: str
    data: dict[str, Any]  # FieldSat's reply, or FieldOracle's found and citations; empty if it failed


def merge_findings(current: dict[str, Finding], update: dict[str, Finding]) -> dict[str, Finding]:
    """Combines the findings that specialists write.

    Specialists called in parallel finish in the same step, each under its own key, so
    their updates are merged instead of one replacing the other. An empty update clears
    the findings: the service sends one with every new message, so the evidence gathered
    for one question never leaks into the next.
    """
    if not update:
        return {}
    return current | update


def merge_changes(current: list[str], update: list[str]) -> list[str]:
    """Collects the changes to the farmer's saved facts made in one turn.

    An empty update clears the list, the same way as for findings, so a turn only reports its own changes.
    """
    if not update:
        return []
    return current + update


class AgriVibeState(AgentState):
    """The orchestrator's state: its messages, plus the shared workflow state."""

    requirements: NotRequired[Requirements]
    findings: Annotated[dict[str, Finding], merge_findings]
    memory_changes: Annotated[list[str], merge_changes]


async def load_facts(store: BaseStore | None, user_id: str) -> FarmerFacts | None:
    """Reads one farmer's saved facts. None when nothing is saved or the store can't be reached.

    A store that fails is recorded as memory_unavailable, and the conversation carries on without it.
    """
    if store is None:
        return None
    try:
        return await read_facts(store, user_id)
    except Exception as error:
        logger.exception("Could not read the saved facts")
        record("memory_unavailable", f"load_facts: {error}")
        return None


async def read_facts(store: BaseStore, user_id: str) -> FarmerFacts | None:
    """Reads one farmer's saved facts, letting a store error through.

    Used before a write: merging over facts that failed to load would overwrite them.
    """
    item = await store.aget(facts_namespace(user_id), FACTS_KEY)
    return cast(FarmerFacts, item.value) if item is not None else None


def describe_facts(facts: FarmerFacts) -> str:
    """The saved facts as one sentence for the orchestrator's prompt, naming only the facts that are saved."""
    parts = []
    if "field_id" in facts:
        parts.append(f"field {facts['field_id']}")
    if "variety" in facts:
        parts.append(f"variety {facts['variety']}")
    if "sowing_date" in facts:
        parts.append(f"sown {facts['sowing_date']}")
    return (
        f"This farmer's saved facts: {', '.join(parts)}. Use them when the farmer does not say otherwise. "
        "They are the farmer's own statements and take precedence over farm records."
    )


@dynamic_prompt
async def remember_the_farm(request: ModelRequest[FarmerContext]) -> str:
    """Adds the farmer's saved facts, from the store, to the orchestrator's system prompt.

    This runs before every model call, so a new conversation already knows what the farmer
    said about their farm last time.
    """
    prompt = request.system_prompt or ""
    facts = await load_facts(request.runtime.store, request.runtime.context.user_id)
    if not facts or not any(key in facts for key in _FACT_KEYS):
        return prompt
    return f"{prompt}\n\n{describe_facts(facts)}"
