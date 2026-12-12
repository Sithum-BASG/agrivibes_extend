from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel

from agrivibe.agents.market.prompts import SYSTEM_PROMPT
from agrivibe.agents.market.report import MarketReportMiddleware
from agrivibe.core.mcp import MarketTools


def build_market_agent(model: BaseChatModel, market: MarketTools, guardrails=()):
    """Builds the Market Agent: weekly market and guaranteed paddy prices, from the market server.

    Args:
        model: The chat model that reads the prices and writes the summary.
        market: The market server's tools and instructions, already loaded (`await market.ensure()`).
            The agent gets every tool, and its prompt ends with the server's instructions.
        guardrails: Middleware around the market calls, such as the tool-output fence and the error counter.

    Returns:
        A compiled agent graph. Run it with `ainvoke`; MCP tools are async, so `invoke` cannot call them.
        The result holds a `MarketReport` under `structured_response`.
    """
    return create_agent(
        model,
        tools=market.tools,
        system_prompt=market.prompt(SYSTEM_PROMPT),
        middleware=[*guardrails, MarketReportMiddleware()],  # guardrails wrap the market calls
        name="market_agent",
    )
