"""Bodies for POST /chat."""

from typing import Any

from pydantic import BaseModel, Field

# Letters, digits, "-" and "_". The Postgres store rejects a "." in a namespace, and a ":"
# would make the checkpointer's per-farmer keys ambiguous.
USER_ID_PATTERN = r"^[A-Za-z0-9_-]+$"


class ChatRequest(BaseModel):
    """A message from the farmer to AgriVibe."""

    message: str = Field(min_length=1, max_length=2000)
    user_id: str = Field(
        min_length=1,
        max_length=100,
        pattern=USER_ID_PATTERN,
        description=(
            "Who is asking: letters, digits, '-' and '_'. A real app takes this from the login; "
            "here the client sends it."
        ),
        examples=["farmer-001"],
    )
    thread_id: str | None = Field(
        default=None,
        max_length=200,
        description="The conversation to continue. Leave empty to start a new one; the response returns its id.",
    )


class Finding(BaseModel):
    """What one specialist reported for this message."""

    summary: str = Field(description="The specialist's report in a few sentences. Knowledge cites passage ids in brackets.")
    data: dict[str, Any] = Field(
        description=(
            "weather and farm_context: FieldSat's reply as the server sent it, such as rainfall_last_7_days_mm "
            "or ndvi_change_percentage. knowledge: found and citations. market: the market server's replies, "
            "keys prefixed by variety, such as nadu_market_price_lkr_per_kg. "
            "Empty if the specialist or its tool failed, or the market had no data."
        )
    )


class ChatResponse(BaseModel):
    """AgriVibe's reply, the tools the orchestrator called, and what central memory holds."""

    message: str
    user_id: str
    thread_id: str = Field(description="The conversation this reply belongs to. Send it back to continue.")
    answer: str
    tools_called: list[str] = Field(
        description="Every tool the orchestrator called for this message, in order. The specialists are the ask_* tools."
    )
    requirements: dict[str, str] | None = Field(
        description="What the orchestrator saved about the farmer's need: field_id, crop, problem, timeframe."
    )
    findings: dict[str, Finding] = Field(
        description=(
            "What each specialist reported for this message, by name: weather, farm_context, knowledge, market."
        )
    )
    memory: dict[str, str] | None = Field(
        default=None,
        description=(
            "The facts saved about the farmer after this turn: field_id, variety, sowing_date, updated_at. "
            "None when nothing is saved or memory could not be read."
        ),
    )
    memory_changes: list[str] = Field(
        default_factory=list,
        description="What this turn changed in the saved facts, for example \"variety: Bg 300 → Bg 352\".",
    )
    trace_id: str | None = Field(
        default=None, description="The Langfuse trace of this turn. Send it to POST /feedback. None without tracing."
    )
    guardrails: list[str] = Field(
        default_factory=list,
        description="Guardrails that fired on this turn, and tool_error when a tool failed (Lesson 3).",
    )


class FeedbackRequest(BaseModel):
    """A farmer's 👍 or 👎 on one reply."""

    trace_id: str = Field(min_length=1, max_length=100, description="The trace_id from the reply's ChatResponse.")
    positive: bool = Field(description="True for 👍, False for 👎.")
    comment: str | None = Field(default=None, max_length=1000)
