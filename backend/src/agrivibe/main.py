import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import InMemorySaver

from agrivibe.api import ask, chat, feedback, knowledge, memory
from agrivibe.core.mcp import MarketTools, load_fieldsat
from agrivibe.core.store import open_store
from agrivibe.dependencies import build_chat_service, get_settings
from agrivibe.service.memory import MemoryService

# Print our own INFO lines, such as how long each rerank took. Libraries stay at WARNING.
logging.basicConfig(format="%(levelname)s:     %(name)s: %(message)s")
logging.getLogger("agrivibe").setLevel(logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the app starts, before the first request.

    Asking an MCP server for its tools is async, so it happens here rather than in an
    lru_cache function in dependencies.py. Like the API keys, FieldSat is required:
    the app refuses to start if the server cannot be reached. The market server is
    optional: if it is down, the app starts anyway and tries again on each price question.
    Farmer facts live in Postgres when DATABASE_URL is set; the store stays open until shutdown.
    """
    settings = get_settings()
    fieldsat = await load_fieldsat(settings.fieldsat_url)
    print("FieldSat tools:", ", ".join(tool.name for tool in fieldsat.tools))
    market = MarketTools(settings.market_url, settings.market_connect_timeout_s)
    if await market.ensure():
        print("Market tools:", ", ".join(tool.name for tool in market.tools))
    else:
        logger.warning(
            "Market server unreachable at %s; prices will be unavailable until it is up", settings.market_url
        )
    async with AsyncExitStack() as stack:
        app.state.store = await stack.enter_async_context(open_store(settings.database_url))
        # Conversation threads stay in process memory: only farmer facts need to survive a restart.
        app.state.checkpointer = InMemorySaver()
        app.state.chat_service = build_chat_service(
            settings, fieldsat, market, app.state.store, app.state.checkpointer
        )
        app.state.memory_service = MemoryService(app.state.store, app.state.checkpointer)
        yield


app = FastAPI(
    title="AgriVibe",
    description="The AgriVibe backend: FieldOracle's cited answers, and the agents that read FieldSat over MCP.",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(knowledge.router)
app.include_router(ask.router)
app.include_router(chat.router)
app.include_router(feedback.router)
app.include_router(memory.router)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Reports that the service is up."""
    return {"status": "ok"}
