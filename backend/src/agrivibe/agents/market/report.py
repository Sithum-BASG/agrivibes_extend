"""The Market Agent's report: the model writes the summary, the numbers come from the market server's replies."""

from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import ToolMessage
from langgraph.runtime import Runtime
from pydantic import BaseModel

SHARED_KEYS = ("market", "source")  # the same in every reply, so kept once and without a prefix


class MarketReport(BaseModel):
    """The Market Agent's answer, found under `structured_response`."""

    summary: str  # the agent's last message, in its own words
    data: dict[str, Any]  # every successful tool reply, merged. Empty if no call succeeded.


def merge_market_replies(replies: list[dict]) -> dict:
    """Merges the market server's replies into one flat dict.

    Each key is prefixed with the reply's variety in lower case (`nadu_market_price_lkr_per_kg`), so
    prices for both varieties sit side by side. `variety` itself is dropped, and `market` and `source`
    appear once, unprefixed. A later reply overrides an earlier one for the same key.

    Args:
        replies: The server's structured replies, in the order the tools returned them.

    Returns:
        The merged values, copied unchanged.
    """
    merged: dict[str, Any] = {}
    for reply in replies:
        variety = str(reply.get("variety", "")).lower()
        prefix = f"{variety}_" if variety else ""
        for key, value in reply.items():
            if key == "variety":
                continue
            merged[key if key in SHARED_KEYS else f"{prefix}{key}"] = value
    return merged


class MarketReportMiddleware(AgentMiddleware):
    """Builds the MarketReport once the agent has finished."""

    def after_agent(self, state: AgentState, runtime: Runtime) -> dict:
        """Merges the replies of the successful tool calls; failed calls carry no artifact and are skipped."""
        replies = [
            m.artifact["structured_content"]
            for m in state["messages"]
            if isinstance(m, ToolMessage) and m.artifact and m.artifact.get("structured_content")
        ]
        report = MarketReport(summary=state["messages"][-1].text, data=merge_market_replies(replies))
        return {"structured_response": report}
