"""The MCP servers' tools, loaded as LangChain tools, and their instructions for using them.

FieldSat (built in Level 6 Lesson 3) and the market server run as their own processes. This
app never imports their code: it asks each server which tools it has, over MCP.

FieldSat is required and is loaded once, when the app starts. The market server is optional:
`MarketTools` loads it when a chat turn first needs it and tries again on later turns while it
is down. `fail_soft` wraps a tool so that a server that goes away mid-chat gives the model a
fixed "unavailable" message instead of ending the turn.

How to use the tools (which one to call first, what each argument means) is the server's
business, because only the server knows when its tools change. So the agents' own prompts
never describe the tools: each tool's description and argument schema come from the server,
and the server's instructions are added to the prompt of every agent that uses them.
"""

import asyncio
import logging
import warnings
from dataclasses import dataclass
from typing import Any, cast

from fastmcp import Client, FastMCP
from langchain.tools import BaseTool
from langchain_core.runnables import RunnableConfig

from agrivibe.core.guardrails import record

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # langchain.mcp is marked beta; the warning is expected
    from langchain.mcp import MCPAdapter

logger = logging.getLogger(__name__)

START_FIELDSAT = "uv run fieldsat --demo --transport http --port 8001"


async def load_mcp(source: str | FastMCP) -> tuple[list[BaseTool], str]:
    """Connects to an MCP server and reads its tools and its instructions.

    The tools remember where the server is, so they still work after this function
    returns: each call opens a session, runs the tool on the server and closes it.

    Args:
        source: The server's Streamable HTTP endpoint, for example http://127.0.0.1:8001/mcp.
            Tests pass a FastMCP server instead, which is reached in memory.

    Returns:
        One LangChain tool per server tool, and the instructions the server sent when the
        session started (empty if it sent none).

    Raises:
        Exception: Whatever the connection raised, unchanged, if the server cannot be reached.
    """
    async with MCPAdapter(source) as adapter:
        tools = await adapter.list_tools()
        # Sent once, when the session starts, so it is read while still connected.
        client = cast(Client, adapter.client)  # one server gives one client, never a ClientGroup
        return tools, client.instructions or ""


@dataclass
class FieldSat:
    """What the FieldSat server sent when the app connected."""

    tools: list[BaseTool]  # one LangChain tool per FieldSat tool, with the server's descriptions
    instructions: str  # the server's own guidance on its tools. Empty if it sent none.

    def prompt(self, system_prompt: str) -> str:
        """Returns an agent's system prompt with the server's instructions after it."""
        if not self.instructions:
            return system_prompt
        return (
            f"{system_prompt}\n\n"
            "The FieldSat server's instructions for its tools (you may have only some of them):\n"
            f"{self.instructions}"
        )


async def load_fieldsat(url: str | FastMCP) -> FieldSat:
    """Connects to the FieldSat MCP server and reads its tools and its instructions.

    The tools remember where the server is, so they still work after this function
    returns: each call opens a session, runs the tool on the server and closes it.

    Args:
        url: The server's Streamable HTTP endpoint, for example http://127.0.0.1:8001/mcp.
            Tests pass a FastMCP server instead, which is reached in memory.

    Returns:
        The server's tools (list_fields, get_satellite_analysis and get_weather_context)
        and the instructions it sent when the session started.

    Raises:
        RuntimeError: If the server cannot be reached.
    """
    try:
        tools, instructions = await load_mcp(url)
    except Exception as error:
        raise RuntimeError(
            f"Could not reach the FieldSat MCP server at {url}. "
            f"Start it from your Level 6 Lesson 3 repo with: {START_FIELDSAT}"
        ) from error
    return FieldSat(tools=tools, instructions=instructions)


class MarketTools:
    """The market MCP server's tools, loaded when first needed and retried until they load.

    Unlike FieldSat, the market server is optional: the app starts without it, and a chat
    turn that needs it calls `ensure` first. If the server is down, `ensure` logs a warning
    and returns False; the next call tries again, so the tools appear once the server is back.
    """

    def __init__(self, source: str | FastMCP, connect_timeout_s: float = 5.0):
        self.source = source  # the server's URL, or a FastMCP server in tests
        self.connect_timeout_s = connect_timeout_s  # a load that takes longer counts as unavailable
        self.tools: list[BaseTool] = []  # empty until the server has been reached
        self.instructions = ""
        self._lock = asyncio.Lock()  # one load at a time, so concurrent turns do not connect twice

    @property
    def available(self) -> bool:
        """True once the server's tools have been loaded."""
        return bool(self.tools)

    async def ensure(self) -> bool:
        """Loads the server's tools if they are not loaded yet. Never raises.

        Returns:
            Whether the tools are available now.
        """
        async with self._lock:
            if self.available:
                return True
            try:
                # Runs on every turn that needs prices while the server is down, so a hung server must not stall it.
                self.tools, self.instructions = await asyncio.wait_for(
                    load_mcp(self.source), timeout=self.connect_timeout_s
                )
            except TimeoutError:
                logger.warning(
                    "market MCP server at %s did not answer within %ss", self.source, self.connect_timeout_s
                )
            except Exception as error:  # noqa: BLE001 - the market is optional: warn and try again next time
                logger.warning("market MCP server unavailable at %s: %s", self.source, error)
            return self.available

    def prompt(self, system_prompt: str) -> str:
        """Returns an agent's system prompt with the server's instructions after it."""
        if not self.instructions:
            return system_prompt
        return f"{system_prompt}\n\nThe market server's instructions for its tools:\n{self.instructions}"


class _FailSoftTool(BaseTool):
    """Runs another tool. If it raises, records a tool_error and answers with a fixed message instead."""

    inner: BaseTool
    unavailable: str

    def _fallback(self, error: Exception) -> Any:
        record("tool_error", f"{self.inner.name}: {error}")
        return (self.unavailable, None) if self.response_format == "content_and_artifact" else self.unavailable

    def _run(self, *args: Any, config: RunnableConfig, run_manager: Any = None, **kwargs: Any) -> Any:
        try:
            return self.inner._run(*args, config=config, run_manager=run_manager, **kwargs)
        except Exception as error:  # noqa: BLE001 - any failure becomes the fixed message
            return self._fallback(error)

    async def _arun(self, *args: Any, config: RunnableConfig, run_manager: Any = None, **kwargs: Any) -> Any:
        # The inner tool's _arun, not its ainvoke: _arun returns the (content, artifact) pair, which this tool's
        # own ainvoke turns into the ToolMessage. ainvoke would hand back only the content and drop the artifact
        # (the server's structured reply, which the agents' reports are built from).
        try:
            return await self.inner._arun(*args, config=config, run_manager=run_manager, **kwargs)
        except Exception as error:  # noqa: BLE001 - any failure becomes the fixed message
            return self._fallback(error)


def fail_soft(tool: BaseTool, unavailable: str) -> BaseTool:
    """Wraps a tool so that a failure (a server that is down, for example) does not end the chat turn.

    Args:
        tool: The tool to wrap.
        unavailable: What the model reads instead of the tool's result when the tool raises.

    Returns:
        A tool with the same name, description and arguments. On any exception it records a
        tool_error event and returns `unavailable` as the tool's result.
    """
    return _FailSoftTool(
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema,
        response_format=tool.response_format,
        metadata=tool.metadata,
        inner=tool,
        unavailable=unavailable,
    )


def pick_tools(tools: list[BaseTool], *names: str) -> list[BaseTool]:
    """Returns the tools with these names, in that order.

    Each agent gets only the tools it needs. A name the server does not offer raises
    a KeyError, so a renamed tool fails at startup rather than in the middle of a chat.

    Args:
        tools: Every tool the server offers.
        names: The tools to keep.

    Returns:
        The named tools.
    """
    by_name = {tool.name: tool for tool in tools}
    return [by_name[name] for name in names]
