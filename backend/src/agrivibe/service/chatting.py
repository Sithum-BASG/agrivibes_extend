import logging
from datetime import UTC, datetime
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.store.base import BaseStore

from agrivibe.agents.orchestrator.memory import (
    FarmerContext,
    checkpoint_thread_id,
    load_facts,
    threads_namespace,
)
from agrivibe.core.guardrails import record, start_recording
from agrivibe.core.spending import SpendingLimits, SpendTracker
from agrivibe.core.tracing import Observability, run_config
from agrivibe.models.chat import ChatResponse
from agrivibe.service.answering import current_turn

logger = logging.getLogger(__name__)


def tools_called(messages: list[BaseMessage]) -> list[str]:
    """Lists the tools the orchestrator called, in order.

    Args:
        messages: The orchestrator's messages for one turn.

    Returns:
        The tool names. A specialist's own tool calls are not here: they stay inside
        the specialist's run.
    """
    return [call["name"] for message in messages if isinstance(message, AIMessage) for call in message.tool_calls]


class ChatService:
    """Runs the farmer's messages through the orchestrator."""

    def __init__(
        self,
        orchestrator,
        tracer: BaseCallbackHandler | None = None,
        observability: Observability | None = None,
        tags: list[str] | None = None,
        store: BaseStore | None = None,
        limits: SpendingLimits | None = None,
    ):
        """Initializes the service.

        Args:
            orchestrator: The agent built by `build_orchestrator`.
            tracer: A callback handler to trace with, or None. Tests pass a recording one.
            observability: Langfuse, one trace per turn with a known id (Lesson 3). Takes precedence over `tracer`.
            tags: Tags for every trace, for example ["guardrails:on"].
            store: The farmers' long-term memory, the same one the orchestrator uses. Read for the
                saved facts after each turn, and written with the farmer's list of conversations.
            limits: The daily spending cap and per-farmer rate limit, or None for no limits.
        """
        self.orchestrator = orchestrator
        self.tracer = tracer
        self.observability = observability
        self.tags = tags or []
        self.store = store
        self.limits = limits

    async def chat(self, message: str, user_id: str, thread_id: str | None = None) -> ChatResponse:
        """Sends one message to the orchestrator and returns its reply.

        Args:
            message: What the farmer wrote.
            user_id: Who wrote it. Keys the farmer's long-term memory.
            thread_id: The conversation to continue. A new one is started when empty. It is only
                looked up among this farmer's own conversations.

        Returns:
            The reply, the tools the orchestrator called for it, the saved requirements and
            findings, and the farmer's saved facts with what this turn changed in them.
        """
        thread_id = thread_id or str(uuid4())
        if self.limits is not None and (refusal := self.limits.refusal(user_id)) is not None:
            guardrail, answer = refusal
            logger.warning("Chat refused for %s: %s", user_id, guardrail)
            return ChatResponse(
                message=message,
                user_id=user_id,
                thread_id=thread_id,
                answer=answer,
                tools_called=[],
                requirements=None,
                findings={},
                guardrails=[guardrail],
            )
        trace_id, tracer = None, self.tracer
        if self.observability is not None:
            trace_id, tracer = self.observability.new_trace()
        events = start_recording()  # guardrails and tool errors append here during the run
        config = run_config(
            "chat", checkpoint_thread_id(user_id, thread_id), tracer, user_id, self.tags, session_id=thread_id
        )
        if self.limits is not None:
            config["callbacks"] = [*config.get("callbacks", []), SpendTracker(self.limits)]
        result = await self.orchestrator.ainvoke(
            # The empty findings and changes clear the last turn's (see merge_findings and merge_changes).
            {"messages": [{"role": "user", "content": message}], "findings": {}, "memory_changes": []},
            config,
            context=FarmerContext(user_id=user_id),
        )
        memory = await load_facts(self.store, user_id)
        await self.index_thread(user_id, thread_id)
        if self.observability is not None and trace_id is not None:
            self.observability.record_events(trace_id, events)
        return ChatResponse(
            message=message,
            user_id=user_id,
            thread_id=thread_id,
            answer=result["messages"][-1].text,
            tools_called=tools_called(current_turn(result["messages"])),
            requirements=result.get("requirements"),
            findings=result.get("findings") or {},
            memory=dict(memory) if memory else None,
            memory_changes=result.get("memory_changes") or [],
            trace_id=trace_id,
            guardrails=sorted({name for name, _ in events}),
        )

    async def index_thread(self, user_id: str, thread_id: str) -> None:
        """Notes the conversation under the farmer, so their threads can be found later.

        A store that fails is recorded as memory_unavailable; the reply is still sent.
        """
        if self.store is None:
            return
        try:
            await self.store.aput(threads_namespace(user_id), thread_id, {"last_seen": datetime.now(UTC).isoformat()})
        except Exception as error:
            logger.exception("Could not index the thread")
            record("memory_unavailable", f"index_thread: {error}")
