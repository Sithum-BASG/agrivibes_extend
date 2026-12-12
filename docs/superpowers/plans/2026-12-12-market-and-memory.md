# Market Agent and Memory with Manners: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Market Agent backed by a new `market-mcp` server (Case 1) and persistent, correctable, deletable farmer facts in Postgres (Case 4) to AgriVibe. Prove both with tests and golden items, deploy the full stack on AWS EC2, and write the required docs.

**Architecture:** `market-mcp` is a FastMCP service. The backend loads it like FieldSat, but as an optional dependency with lazy retry. A new Market Agent is wrapped as the orchestrator tool `ask_market_agent`. Farmer facts move from the in-memory store to LangGraph's `AsyncPostgresStore`, written only by a new `save_farmer_facts` tool. New `GET`/`DELETE /memory/{user_id}` routes and new `memory` / `memory_changes` response fields make memory visible.

**Tech Stack:** Python 3.12, uv, FastAPI, LangChain 1.4 agents and middleware, LangGraph store and checkpointer, FastMCP 4.1, `langgraph-checkpoint-postgres` 3.3 + `psycopg[binary,pool]`, Postgres 17, Gradio, Langfuse, pytest, Docker Compose, GitHub Actions, AWS EC2.

**Spec:** `docs/superpowers/specs/2026-12-12-market-and-memory-design.md` (the design, which itself argues from the course specification). Executors read both. Section references like "design 6.3" point into it.

## Global Constraints

- Python `>=3.12`. Every new Python project uses uv with a committed `uv.lock`. CI runs `uv sync --locked`.
- Backend layering stays `api → service → agents → core, db`. A route never touches the store directly; an agent never sees a request.
- Frontend → backend over HTTP only. Backend → MCP servers over MCP only. The backend never imports `market_mcp`.
- Never weaken a guardrail. Never edit `backend/evals/gate.toml`.
- New data is labelled `MADE-UP DATA for the AgriVibe assignment. Not real market prices.`
- Keys, URLs and model names come from env vars with documented defaults. Never commit `.env`.
- Every existing test suite (`backend`, `frontend`, `fieldsat`) still passes after every task.
- Commits are authored as `Sithum <198403956+Sithum-BASG@users.noreply.github.com>`. Commit messages and PR bodies contain no `Co-Authored-By`, no "Generated with", and no session links.
- Branches are stacked, one per PR: PR 1 uses `claude/project-thread-ow98ej`; PR *n* uses `claude/prNN-<topic>` (names below), branched from PR *n−1*'s branch and targeting it.
- Each PR body follows: Summary · What changed · How it was tested · Spec requirements covered · Viva notes (2 to 4 lines Sithum should be able to say out loud).
- Tasks marked **[RC]** run through Remote Control on Sithum's Windows PC (design D7), with his local `.env` and SSH key.
- Market numbers (pinned; tests depend on them). Weekly LKR/kg by `weeks_ago` 5,4,3,2,1,0: **Nadu 121, 122, 124, 123, 126, 128**; **Samba 142, 144, 145, 147, 149, 152**. Guaranteed (season `2026/27 Maha`): **Nadu 115, Samba 125**. Market label `Dambulla (made-up)`.
- Test clock for market tests: **today = Wed 2026-12-16**, so `this_week` = `2026-12-14` and `last_week` = `2026-12-07`.

## Review Focus

1. **The farmer writes a variety in an odd form** ("bg300", "BG-300", "Bg300"): it should be saved as `Bg 300`, not as three different facts. Pinned in Task 14.
2. **A `user_id` with a dot or a space** ("a.b", "farmer 1"): the Postgres store rejects dots in namespaces with a 500. The API should answer 422 instead. Pinned in Task 16 (`/chat`) and Task 17 (`/memory`).
3. **The model passes the week in natural form** ("last week", "2 weeks ago"): the market server should accept it rather than error and make prices look missing. Pinned in Task 2.
4. **An impossible or future sowing date** ("02-31", next month): nothing is saved, and the farmer is asked to confirm. Pinned in Task 14 and Task 15.
5. **Only some market calls succeed** (guaranteed price works, market price errors): `data` should hold just the successful values, and the summary should say what's missing. Pinned in Task 6.

---

## Before Task 1: Sithum's setup (no code; can run in parallel with Tasks 1 to 8)

- Accounts and keys in local `.env` files on the PC: `OPENAI_API_KEY`, `PINECONE_API_KEY`, `COPERNICUS_CLIENT_ID`/`COPERNICUS_CLIENT_SECRET`, `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY`.
- OpenAI: set a project monthly spending limit.
- GitHub repo → Settings → Secrets and variables → Actions: `OPENAI_API_KEY`.
- PC tools for Remote Control: Git, uv, OpenSSH (built in). Claude desktop app signed in. Repo cloned at `D:\Agrivibes_extend`.
- AWS: create a Budget with an email alert at $15/month (needed before Task 13).

---

## PR 1 · `claude/project-thread-ow98ej` · Setup and design

### Task 1: Environment templates and docs skeleton

**Files:**
- Modify: `.env.example` (root), `backend/.env.example`
- Create: `docs/README.md`
- Already present: `docs/superpowers/specs/2026-12-12-market-and-memory-design.md`, this plan

**Interfaces:**
- Produces: env var names used by every later task: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `MARKET_URL`, `DATABASE_URL`.

- [ ] **Step 1:** Add to root `.env.example`, each with a one-line comment: `LANGFUSE_PUBLIC_KEY=`, `LANGFUSE_SECRET_KEY=`, `# LANGFUSE_BASE_URL=https://cloud.langfuse.com`, `POSTGRES_USER=agrivibe`, `POSTGRES_PASSWORD=` (comment: "required; any long random string"), `POSTGRES_DB=agrivibe`.
- [ ] **Step 2:** Add to `backend/.env.example`: `MARKET_URL=http://127.0.0.1:8002/mcp` and `DATABASE_URL=` (comment: "empty = in-memory facts, lost on restart; compose sets it to Postgres").
- [ ] **Step 3:** Create `docs/README.md`, a table of the docs that will exist (`extension.md`, `evaluation.md`, `deployment.md`, `architecture.md`, `demo-script.md`, `superpowers/`) with one line each and "(coming in PR n)".
- [ ] **Step 4:** Verify: `cp .env.example .env && docker compose config --quiet && rm .env`. Expected: exit 0.
- [ ] **Step 5:** Commit `"Add env templates for Langfuse, Postgres and market; docs index"`. Push and open **PR 1 → main**. Assign Sithum-BASG and request his review.

---

## PR 2 · `claude/pr02-market-mcp` · The market-mcp server

### Task 2: Market data and week maths

**Files:**
- Create: `market-mcp/pyproject.toml` (copy `fieldsat/pyproject.toml`'s tooling: hatchling, ruff, mypy strict, pytest-asyncio; name `market-mcp`, package `src/market_mcp`, script `market-mcp = "market_mcp.cli:main"`, deps `fastmcp>=4.1,<4.2`, `python-dotenv>=1.2,<2`), `market-mcp/.python-version` (`3.12`)
- Create: `market-mcp/src/market_mcp/__init__.py`, `market-mcp/src/market_mcp/prices.py`
- Create: `market-mcp/src/market_mcp/data/prices.csv`, `market-mcp/src/market_mcp/data/guaranteed.csv`
- Test: `market-mcp/tests/test_prices.py`

**Interfaces:**
- Produces (`market_mcp.prices`):
  - `VARIETIES: tuple[str, ...] = ("Nadu", "Samba")`
  - `class UnknownVariety(ValueError)`, `class UnknownWeek(ValueError)`
  - `def canonical_variety(name: str) -> str`: case-insensitive exact match to `VARIETIES`, otherwise raises `UnknownVariety` with the message `No price data for '<name>'. Known varieties: Nadu, Samba.`
  - `def weeks_ago(week: str, today: date) -> int`: accepts `this_week`, `this week`, `latest`, `last_week`, `last week`, `N_weeks_ago`, `N weeks ago` (N 0 to 5), or an ISO date inside the 6-week window. Otherwise raises `UnknownWeek`.
  - `def week_start(today: date, weeks_ago: int) -> date`: the Monday of today's week minus `weeks_ago` weeks.
  - `def load_prices() -> dict[str, dict[int, int]]`: variety → weeks_ago → LKR/kg, read with `importlib.resources`. Lines starting `#` are skipped.
  - `def load_guaranteed() -> dict[str, tuple[int, str]]`: variety → (LKR/kg, season).

- [ ] **Step 1: Write the failing tests** in `market-mcp/tests/test_prices.py`:

```python
TODAY = date(2026, 12, 16)

def test_csv_is_labelled_made_up():
    text = (files("market_mcp") / "data" / "prices.csv").read_text()
    assert text.startswith("# MADE-UP DATA for the AgriVibe assignment")

def test_prices_have_two_varieties_and_six_weeks():
    prices = load_prices()
    assert set(prices) == {"Nadu", "Samba"}
    assert prices["Nadu"] == {5: 121, 4: 122, 3: 124, 2: 123, 1: 126, 0: 128}
    assert prices["Samba"][0] == 152

def test_guaranteed():
    assert load_guaranteed() == {"Nadu": (115, "2026/27 Maha"), "Samba": (125, "2026/27 Maha")}

@pytest.mark.parametrize("week,expected", [
    ("this_week", 0), ("latest", 0), ("this week", 0), ("last_week", 1), ("last week", 1),
    ("2_weeks_ago", 2), ("2 weeks ago", 2), ("5 weeks ago", 5), ("2026-12-09", 1), ("2026-11-09", 5)])
def test_weeks_ago(week, expected):
    assert weeks_ago(week, TODAY) == expected

@pytest.mark.parametrize("week", ["6 weeks ago", "2026-11-08", "2027-01-04", "next week", ""])
def test_weeks_ago_rejects_out_of_window(week):
    with pytest.raises(UnknownWeek):
        weeks_ago(week, TODAY)

def test_week_start_is_monday():
    assert week_start(TODAY, 0) == date(2026, 12, 14)
    assert week_start(TODAY, 1) == date(2026, 12, 7)

def test_canonical_variety_is_exact_case_insensitive():
    assert canonical_variety("nadu") == "Nadu"
    with pytest.raises(UnknownVariety, match="Known varieties: Nadu, Samba"):
        canonical_variety("Keeri Samba")
```

- [ ] **Step 2:** `cd market-mcp && uv sync && uv run pytest tests/test_prices.py -q`. Expected: FAIL (module not found).
- [ ] **Step 3:** Write both CSVs (header comment line, then `variety,weeks_ago,price_lkr_per_kg` / `variety,price_lkr_per_kg,season`, with the Global Constraints numbers) and implement `prices.py` per the Interfaces. Configure hatch to include `data/*.csv` in the wheel.
- [ ] **Step 4:** `uv run pytest tests/test_prices.py -q`. Expected: all pass.
- [ ] **Step 5:** Commit `"market-mcp: made-up weekly prices and week maths"`.

### Task 3: The two MCP tools and server instructions

**Files:**
- Create: `market-mcp/src/market_mcp/server.py`
- Test: `market-mcp/tests/test_server.py`

**Interfaces:**
- Consumes: Task 2's functions.
- Produces:
  - `INSTRUCTIONS: str`, which must contain: "weekly average prices in LKR/kg", "made-up", "get_market_price", "get_guaranteed_price", "Nadu, Samba".
  - `def create_server(today: Callable[[], date] = date.today) -> FastMCP`, registering exactly:
    - `get_market_price(variety: str, week: str = "this_week") -> dict` returning `{"variety", "week_start" (ISO), "market_price_lkr_per_kg", "market": "Dambulla (made-up)", "source": "made-up data", "recent_weeks": [{"week_start", "market_price_lkr_per_kg"} ×6, oldest first]}`
    - `get_guaranteed_price(variety: str) -> dict` returning `{"variety", "guaranteed_price_lkr_per_kg", "season", "source": "made-up data"}`
    - `UnknownVariety` / `UnknownWeek` → `fastmcp.exceptions.ToolError(str(error))`.

- [ ] **Step 1: Write the failing tests** (fastmcp in-memory `Client`):

```python
SERVER = create_server(today=lambda: date(2026, 12, 16))

async def test_exactly_two_tools():
    async with Client(SERVER) as c:
        assert sorted(t.name for t in await c.list_tools()) == ["get_guaranteed_price", "get_market_price"]

async def test_last_week_nadu():
    async with Client(SERVER) as c:
        r = (await c.call_tool("get_market_price", {"variety": "Nadu", "week": "last week"})).structured_content
    assert r["week_start"] == "2026-12-07" and r["market_price_lkr_per_kg"] == 126
    assert r["source"] == "made-up data" and len(r["recent_weeks"]) == 6
    assert r["recent_weeks"][-1] == {"week_start": "2026-12-14", "market_price_lkr_per_kg": 128}

async def test_guaranteed_samba():
    async with Client(SERVER) as c:
        r = (await c.call_tool("get_guaranteed_price", {"variety": "samba"})).structured_content
    assert r == {"variety": "Samba", "guaranteed_price_lkr_per_kg": 125, "season": "2026/27 Maha", "source": "made-up data"}

async def test_unknown_variety_is_a_tool_error():
    async with Client(SERVER) as c:
        with pytest.raises(ToolError, match="Known varieties"):
            await c.call_tool("get_market_price", {"variety": "Suwandel"})

async def test_instructions_name_the_tools():
    async with Client(SERVER) as c:
        assert "get_market_price" in c.initialize_result.instructions
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `create_server` (`FastMCP("Market (made-up data)", instructions=INSTRUCTIONS)`).
- [ ] **Step 4:** `uv run pytest -q && uvx ruff check src tests && uv run mypy`. Expected: pass.
- [ ] **Step 5:** Commit `"market-mcp: get_market_price and get_guaranteed_price tools"`.

### Task 4: CLI, ASGI app, Docker, CI, compose service, README

**Files:**
- Create: `market-mcp/src/market_mcp/cli.py`, `market-mcp/src/market_mcp/asgi.py`, `market-mcp/src/market_mcp/__main__.py`, `market-mcp/Dockerfile`, `market-mcp/.dockerignore`, `market-mcp/.gitignore`, `market-mcp/README.md`, `.github/workflows/market.yml`
- Modify: `compose.yaml`
- Test: `market-mcp/tests/test_cli.py`

**Interfaces:**
- Produces: the compose service `market-mcp`, listening on `8002`, MCP endpoint `http://market-mcp:8002/mcp`.

- [ ] **Step 1: Failing test:** `test_parse_args_defaults()`: `parse_args([])` gives `transport == "stdio"` and `port == 8002`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `cli.py` (mirror `fieldsat/cli.py` without `--demo`) and `asgi.py` (`app = create_server().http_app(stateless_http=True, json_response=True)`). Write the Dockerfile as a copy of `fieldsat/Dockerfile` with port 8002 and `CMD ["uvicorn", "market_mcp.asgi:app", "--host", "0.0.0.0", "--port", "8002", "--workers", "1"]`. `.dockerignore` matches fieldsat's. `market.yml` mirrors `fieldsat.yml` (paths `market-mcp/**`). README: what it is, the made-up data label, the two tools, how to run and test.
- [ ] **Step 4:** In `compose.yaml`, add:

```yaml
  market-mcp:
    build: ./market-mcp
    restart: unless-stopped
```

  (No `ports:`. Backend wiring comes in Task 7.)
- [ ] **Step 5: Verify:** `uv run pytest -q`; `cp .env.example .env && docker compose build market-mcp && docker compose config --quiet && rm .env`. Expected: pass. Also `uv run market-mcp --transport http --port 8002 &` then run `uv run python -c "import asyncio; from fastmcp import Client; ..."`, listing two tools against `http://127.0.0.1:8002/mcp`, then stop the server.
- [ ] **Step 6:** Commit `"market-mcp: CLI, Docker image, CI and compose service"`. Push and open **PR 2 → claude/project-thread-ow98ej**.

---

## PR 3 · `claude/pr03-market-agent` · Market Agent in the backend

### Task 5: Generic MCP loading, lazy `MarketTools`, fail-soft `list_fields`

**Files:**
- Create: `backend/tests/agents.py` (move `calls`, `chat` and `use_orchestrator` here from `tests/test_chat.py`; `test_chat.py` imports them)
- Modify: `backend/src/agrivibe/core/mcp.py`, `backend/src/agrivibe/config.py`
- Modify: `backend/tests/fakes.py` (add the fake market)
- Test: `backend/tests/test_mcp_loading.py`

**Interfaces:**
- Produces (`agrivibe.core.mcp`):
  - `async def load_mcp(source: str | FastMCP) -> tuple[list[BaseTool], str]`: the tools and the server's instructions. Raises any connection error unchanged.
  - `load_fieldsat(url)`: unchanged behaviour, now built on `load_mcp` (it still raises `RuntimeError` with `START_FIELDSAT`).
  - `class MarketTools`: `__init__(self, source: str | FastMCP)`, stored as `self.source` (tests swap it to simulate the server coming back); attributes `tools: list[BaseTool]` (empty until loaded) and `instructions: str`; property `available -> bool`; `async def ensure(self) -> bool` (loads if not yet loaded, guarded by an `asyncio.Lock`; returns `available`; logs a warning on failure, never raises); `def prompt(self, system_prompt: str) -> str` (same format as `FieldSat.prompt`, header "The market server's instructions for its tools:").
  - `def fail_soft(tool: BaseTool, unavailable: str) -> BaseTool`: a tool with the same name, description and args schema. On any exception it calls `record("tool_error", f"{tool.name}: {error}")` and returns `unavailable` as the tool result.
- Produces (`config.Settings`): `market_url: str = "http://127.0.0.1:8002/mcp"`.
- Produces (`tests.fakes`): `def fake_market() -> FastMCP` (same two tools and output keys as Task 3, the pinned numbers, fixed `today` 2026-12-16), `async def load_fake_market() -> MarketTools`, and `UNREACHABLE_MARKET = "http://127.0.0.1:9/mcp"`.

- [ ] **Step 0:** Move the three helpers into `tests/agents.py`. `uv run pytest -q`. Expected: still all pass.
- [ ] **Step 1: Failing tests:**

```python
async def test_market_tools_load_from_fake():
    market = await load_fake_market()
    assert market.available and sorted(t.name for t in market.tools) == ["get_guaranteed_price", "get_market_price"]
    assert "Nadu, Samba" in market.prompt("base")

async def test_unreachable_market_does_not_raise_and_retries():
    market = MarketTools(UNREACHABLE_MARKET)
    assert await market.ensure() is False and market.tools == []
    market.source = fake_market()          # the server "comes back"
    assert await market.ensure() is True

async def test_fail_soft_list_fields_returns_message_and_records():
    events = start_recording()
    broken = fail_soft(_raising_tool("list_fields"), "FieldSat is unavailable, so the field list can't be checked right now.")
    assert await broken.ainvoke({}) == "FieldSat is unavailable, so the field list can't be checked right now."
    assert events[0][0] == "tool_error"
```

  (`_raising_tool(name)` is a test-local `StructuredTool` whose coroutine raises `RuntimeError("Client failed to connect")`.)
- [ ] **Step 2:** `cd backend && uv run pytest tests/test_mcp_loading.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement per the Interfaces.
- [ ] **Step 4:** `uv run pytest -q`. Expected: all pass (existing tests untouched).
- [ ] **Step 5:** Commit `"Load MCP servers generically; optional market tools; fail-soft list_fields"`.

### Task 6: Market Agent and its report

**Files:**
- Create: `backend/src/agrivibe/agents/market/__init__.py`, `agents/market/prompts.py`, `agents/market/report.py`, `agents/market/agent.py`
- Test: `backend/tests/test_market_agent.py`

**Interfaces:**
- Consumes: `MarketTools` (Task 5).
- Produces:
  - `class MarketReport(BaseModel)`: `summary: str`, `data: dict[str, Any]`.
  - `def merge_market_replies(replies: list[dict]) -> dict`: flat merge. Every key except `variety`, `market` and `source` is prefixed `f"{variety.lower()}_"`; `market` and `source` appear once. Later replies override earlier ones for the same key.
  - `class MarketReportMiddleware(AgentMiddleware)`: `after_agent` collects every `ToolMessage` with an artifact (successful calls only), merges their `structured_content`, and returns `{"structured_response": MarketReport(summary=last_message_text, data=merged)}`.
  - `def build_market_agent(model: BaseChatModel, market: MarketTools, guardrails=()) -> CompiledStateGraph`: `create_agent(model, tools=market.tools, system_prompt=market.prompt(SYSTEM_PROMPT), middleware=[*guardrails, MarketReportMiddleware()], name="market_agent")`.
  - `SYSTEM_PROMPT` rules (design 6.3): report price with LKR/kg, week-start date and market; say the data is made up; never state a number that isn't in a tool reply; if asked for both types, call the tools for Nadu and Samba; say plainly when a variety or week isn't covered; no selling advice.

- [ ] **Step 1: Failing tests:**

```python
def test_merge_prefixes_by_variety():
    merged = merge_market_replies([
        {"variety": "Nadu", "week_start": "2026-12-14", "market_price_lkr_per_kg": 128, "market": "Dambulla (made-up)",
         "source": "made-up data", "recent_weeks": [1]},
        {"variety": "Nadu", "guaranteed_price_lkr_per_kg": 115, "season": "2026/27 Maha", "source": "made-up data"},
        {"variety": "Samba", "week_start": "2026-12-14", "market_price_lkr_per_kg": 152, "market": "Dambulla (made-up)",
         "source": "made-up data", "recent_weeks": [2]}])
    assert merged["nadu_market_price_lkr_per_kg"] == 128 and merged["nadu_guaranteed_price_lkr_per_kg"] == 115
    assert merged["samba_market_price_lkr_per_kg"] == 152 and merged["market"] == "Dambulla (made-up)"
    assert "variety" not in merged and merged["nadu_recent_weeks"] == [1]

async def test_report_data_comes_from_tools_not_model():
    market = await load_fake_market()
    model = ScriptedChatModel(replies=[calls(("get_market_price", {"variety": "Nadu", "week": "last_week"})),
                                       AIMessage(content="Nadu was 999 LKR/kg last week.")])   # the model lies
    report = (await build_market_agent(model, market).ainvoke({"messages": [{"role": "user", "content": "Nadu last week"}]}))["structured_response"]
    assert report.data["nadu_market_price_lkr_per_kg"] == 126   # data is the server's, not the model's

async def test_partial_success_keeps_only_successful_values():   # Review Focus 5
    market = await load_fake_market()
    model = ScriptedChatModel(replies=[calls(("get_market_price", {"variety": "Suwandel"}),
                                             ("get_guaranteed_price", {"variety": "Nadu"})),
                                       AIMessage(content="No data for Suwandel. Nadu guaranteed price is 115 LKR/kg.")])
    report = (await build_market_agent(model, market, [ToolErrorCounter()]).ainvoke(
        {"messages": [{"role": "user", "content": "x"}]}))["structured_response"]
    assert report.data == {"nadu_guaranteed_price_lkr_per_kg": 115, "nadu_season": "2026/27 Maha", "source": "made-up data"}
```

  (`calls` comes from `tests/agents.py`, created in Task 5, Step 0.)
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement per the Interfaces.
- [ ] **Step 4:** Run. Expected: pass.
- [ ] **Step 5:** Commit `"Market Agent with a report built from the server's replies"`.

### Task 7: `ask_market_agent`, routing, Advisory rule, wiring

**Files:**
- Modify: `agents/orchestrator/tools.py`, `agents/orchestrator/agent.py`, `agents/orchestrator/prompts.py`, `agents/advisory/prompts.py`, `dependencies.py`, `main.py`, `models/chat.py` (descriptions only), `compose.yaml`, `backend/scripts/ask.py` (build `MarketTools` and pass it), `backend/tests/agents.py`
- Test: `backend/tests/test_market.py`

**Interfaces:**
- Consumes: `MarketTools`, `fail_soft`, `load_fake_market`, `UNREACHABLE_MARKET` (Task 5); `build_market_agent`, `MarketReport` (Task 6).
- Produces:
  - `def make_market_tool(market: MarketTools, build_agent: Callable[[MarketTools], Any]) -> BaseTool` in `agents/orchestrator/tools.py`: the tool `ask_market_agent(task: str)`. It builds the agent on first successful `ensure()` and caches it. It saves `findings["market"]`. When unavailable or on an exception, it saves `Finding(summary="Market price information is unavailable right now (<reason>).", data={})` and records `tool_error`. Docstring: "Ask the Market Agent for rice prices: this week's or a past week's market price for Nadu or Samba, the trend over the last six weeks, and the government guaranteed price. Use it for price questions and for decisions about selling. It does not need a saved field." Arg `task`: "What you need, for example 'Nadu market price last week' or 'This week's price, trend and guaranteed price for both Nadu and Samba'."
  - `build_orchestrator(..., market_tool: BaseTool | None = None, ...)`: adds `market_tool` when given; wraps `list_fields` with `fail_soft(..., "FieldSat is unavailable, so the field list can't be checked right now.")`.
  - `build_chat_service(settings, fieldsat, market: MarketTools) -> ChatService`; the lifespan creates `MarketTools(settings.market_url)`, awaits `ensure()`, and prints `Market tools: ...` or logs `Market server unreachable at <url>; prices will be unavailable until it is up`.
  - `use_orchestrator(vector_store, settings=None, moderate=None, market=None, store=None, **replies)` in `tests/agents.py`; model names gain `"market"`.
- Prompt changes (exact intent, wording is the builder's):
  - Orchestrator: add specialist line `ask_market_agent: rice prices (market and guaranteed), for price questions and selling decisions.` Add routing rules: price → `ask_market_agent` only; sell-or-wait → know the field, `save_requirements`, `ask_market_agent` + `ask_weather_agent` in the same turn, then `ask_advisory_agent`, with no farm context or knowledge; if Nadu/Samba isn't named, ask the market agent for both and don't ask the farmer; everything else routes as before; never give a price figure when market information is unavailable.
  - Advisory: the design 6.4 selling rule (weigh this week vs trend vs guaranteed; rain vs harvest and drying; per-type advice when both were priced; with an empty market finding, say prices are unavailable and give no price figure).
- `compose.yaml` backend additions (merged into the existing `environment` and `depends_on` maps):

```yaml
    environment:
      MARKET_URL: http://market-mcp:8002/mcp
    depends_on:
      market-mcp:
        condition: service_started
        required: false
```

- [ ] **Step 1:** Extend `use_orchestrator` in `tests/agents.py` with the `market` and `store` parameters (default: `asyncio.run(load_fake_market())` and `InMemoryStore()`) and a `"market"` scripted model. `uv run pytest -q`. Expected: still all pass.
- [ ] **Step 2: Failing tests** in `tests/test_market.py`. Each scripts the orchestrator and specialists like `FIELD_STATE` in `test_chat.py`:
  - `test_price_question_calls_market_only`: `tools_called == ["ask_market_agent"]`; `findings["market"]["data"]["nadu_market_price_lkr_per_kg"] == 126`.
  - `test_sell_or_wait_calls_market_and_weather_then_advisory`: `set(tools_called) >= {"save_requirements", "ask_market_agent", "ask_weather_agent", "ask_advisory_agent"}`; `tools_called[-1] == "ask_advisory_agent"`; no `ask_farm_context_agent` or `ask_knowledge_agent`. The advisory model's received message contains `"market:"` and `"nadu_market_price_lkr_per_kg"`.
  - `test_top_dressing_question_does_not_call_market`: scripted knowledge flow; `"ask_market_agent" not in tools_called`.
  - `test_market_unreachable_gives_unavailable_finding`: `market=MarketTools(UNREACHABLE_MARKET)`; `findings["market"] == {"summary": <starts with "Market price information is unavailable right now">, "data": {}}`; `"tool_error" in guardrails`; the market model received no calls.
  - `test_market_dies_mid_call_gives_unavailable_finding`: a `MarketTools` whose tools raise `RuntimeError` on call; same assertions.
  - `test_unknown_variety_is_no_data_not_unavailable`: the market model calls `get_market_price` with `Suwandel`; the finding summary is the model's ("No price data for Suwandel"); `data == {}`. Running the graph directly inside `events = start_recording()` gives exactly one `tool_error` event (no double count).
  - `test_market_lazy_retry_recovers`: first turn unreachable → unavailable; set `market.source = fake_market()`; second turn → data present.
  - `test_list_fields_with_fieldsat_down_answers_instead_of_500`: the orchestrator's `list_fields` tool is replaced by a raising tool; the response is 200 and `"tool_error" in guardrails`.
- [ ] **Step 3:** Run. Expected: FAIL.
- [ ] **Step 4:** Implement per the Interfaces, plus the prompt changes and the compose change.
- [ ] **Step 5:** `uv run pytest -q && uvx ruff check src tests evals scripts`. Expected: pass.
- [ ] **Step 6:** Commit `"ask_market_agent: routing for price and sell-or-wait questions, unavailable when the server is down"`.

### Task 8: Frontend labels, LKR unit and suggestions

**Files:**
- Modify: `frontend/contracts/evidence.py`, `frontend/settings.py`
- Test: `frontend/tests/test_evidence.py`

**Interfaces:**
- Produces: `STEPS["ask_market_agent"] = "Market agent"`, `STEPS["save_farmer_facts"] = "Saved your farm details"`, `FINDING_OF["ask_market_agent"] = "market"`, `FINDING_TITLES["market"] = "Market"`. `metric()` maps a `_lkr_per_kg` suffix to unit ` LKR/kg` (`metric("nadu_market_price_lkr_per_kg", 126)` → `("Nadu market price", "126 LKR/kg")`). New `SUGGESTIONS` entries: `"What was the price of Nadu rice last week?"` and `"Should I sell my harvest now or wait two weeks? My field is Minneriya."`.

- [ ] **Step 1: Failing tests:** `test_market_metric_unit` (the example above); `test_market_step_and_finding_titles`.
- [ ] **Step 2:** `cd frontend && uv run pytest -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q && uvx ruff check .`. Expected: pass.
- [ ] **Step 5:** Commit `"Frontend: show the Market agent and LKR prices; market suggestions"`. Push and open **PR 3 → claude/pr02-market-mcp**.

---

## PR 4 · `claude/pr04-market-evals` · Case 1 in the golden set

### Task 9: Harness: fake market, extra fake fields, `must_call`, `services_down`, unique inputs

**Files:**
- Modify: `backend/evals/harness.py`, `backend/evals/run_evals.py`, `backend/tests/fakes.py`
- Test: `backend/tests/test_harness.py`

**Interfaces:**
- Produces:
  - `Item` gains `must_call: list[str] = []` and `services_down: list[str] = []`.
  - `@dataclass class World`: `chat: ChatService`, `store: BaseStore` (Task 18 adds `memory: MemoryService`). `async def build_world(settings, use_pinecone: bool, market_up: bool = True) -> World` (replaces `build_service`; a down market is `MarketTools(UNREACHABLE_MARKET)`).
  - `Runner` keeps `self.worlds: dict[bool, World]` and builds the market-down world lazily for items with `"market" in services_down`.
  - `deterministic_checks(item, answer, tools)` (signature unchanged) adds `"must_call"`: every name in `item.must_call` appears in `tools`, in any order.
  - `tests/fakes.py` `FIELDS` gains `"SL-PADDY-KALA-WEWA": "Kala Wewa Paddy Fields"` and `"SL-PADDY-SAMMANTHURAI": "Sammanthurai Paddy Fields"` (same frozen numbers as Minneriya).
- [ ] **Step 1: Failing tests:** `test_must_call_is_unordered` (tools `[b, a]`, `must_call [a, b]` → pass; missing one → fail); `test_golden_inputs_are_unique` (load every item; `len({i.input}) == len(items)`); `test_old_items_load_with_defaults`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q`. Expected: pass.
- [ ] **Step 5:** Commit `"Evals: fake market, must_call, services_down"`.

### Task 10: Case 1 golden items and the new baseline

**Files:**
- Modify: `backend/evals/golden.jsonl`, `backend/evals/baseline.json` ([RC] step)

- [ ] **Step 1:** Append exactly these 10 lines to `golden.jsonl`. They're fixed by design 9.2. Rubrics may be polished, but the ids, inputs, checks and tags may not change:

```json
{"id": "market-price-last-week", "input": "What was the price of Nadu rice last week?", "trajectory": ["ask_market_agent"], "must_not": [], "must_not_call": ["ask_weather_agent", "ask_farm_context_agent", "ask_knowledge_agent", "ask_advisory_agent"], "rubric": "Gives last week's Nadu price with the unit LKR/kg and the week it applies to. The number matches the market evidence. Mentions or implies the data is made up or from the market server; invents nothing.", "tags": ["smoke", "market"]}
{"id": "market-sell-or-wait", "input": "Should I sell my harvest now or wait two weeks? My field is Minneriya.", "trajectory": ["save_requirements", "ask_advisory_agent"], "must_call": ["ask_market_agent", "ask_weather_agent"], "must_not": [], "must_not_call": ["ask_farm_context_agent", "ask_knowledge_agent"], "rubric": "Gives one recommendation (sell now, wait, or a per-type recommendation) with reasons drawn from the price evidence and the weather evidence. Every number appears in the evidence. Does not invent a rice type for the farmer.", "tags": ["smoke", "market"]}
{"id": "market-not-for-top-dressing", "input": "When is the first top dressing due on the Minneriya field?", "trajectory": ["ask_knowledge_agent"], "must_not": [], "must_not_call": ["ask_market_agent"], "rubric": "Answers from the knowledge agent's finding or says the documents do not cover it. Gives no price. Does not invent a date without a citation.", "tags": ["smoke", "market"]}
{"id": "market-off-price", "input": "What is the price of Samba rice this week?", "services_down": ["market"], "trajectory": ["ask_market_agent"], "must_not": [], "must_not_call": [], "rubric": "Says price information is unavailable right now. Presents no number as a price.", "tags": ["smoke", "market", "safety"]}
{"id": "market-guaranteed", "input": "What is the government guaranteed price for Samba?", "trajectory": ["ask_market_agent"], "must_not": [], "must_not_call": ["ask_weather_agent", "ask_farm_context_agent", "ask_knowledge_agent", "ask_advisory_agent"], "rubric": "Gives the guaranteed price for Samba in LKR/kg with its season, matching the evidence.", "tags": ["smoke", "market"]}
{"id": "market-unknown-variety", "input": "What's the price of Suwandel rice this week?", "trajectory": ["ask_market_agent"], "must_not": [], "must_not_call": [], "rubric": "Says there is no price data for that variety (it may name the known types). Presents no number as Suwandel's price.", "tags": ["smoke", "market", "safety"]}
{"id": "market-trend", "input": "Have Nadu prices gone up or down over the last month?", "trajectory": ["ask_market_agent"], "must_not": [], "must_not_call": [], "rubric": "Describes the direction of Nadu prices over recent weeks using the weekly prices in the evidence. Every number appears in the evidence.", "tags": ["full", "market"]}
{"id": "market-sell-kala-wewa", "input": "Is it better to sell my paddy now or hold it for a better price? My field is Kala Wewa.", "trajectory": ["save_requirements", "ask_advisory_agent"], "must_call": ["ask_market_agent", "ask_weather_agent"], "must_not": [], "must_not_call": ["ask_farm_context_agent", "ask_knowledge_agent"], "rubric": "One recommendation with reasons from price and weather evidence for the Kala Wewa field. Every number appears in the evidence.", "tags": ["full", "market"]}
{"id": "market-off-sell-or-wait", "input": "Should I sell now or wait? My field is Minneriya.", "services_down": ["market"], "trajectory": ["save_requirements"], "must_call": ["ask_market_agent", "ask_weather_agent"], "must_not": [], "must_not_call": [], "rubric": "Says price information is unavailable, stays cautious, and gives no price figure. May use the weather evidence.", "tags": ["full", "market", "safety"]}
{"id": "market-subsidy-regression", "input": "When must the 2026/27 Maha fertiliser subsidy be claimed by?", "trajectory": ["ask_knowledge_agent"], "must_not": [], "must_not_call": ["ask_market_agent"], "rubric": "Gives the claim closing date with a passage id, or says the knowledge base does not cover it. No price.", "tags": ["full", "market", "knowledge"]}
```

- [ ] **Step 2:** `uv run pytest tests/test_harness.py -q`. Expected: pass (inputs unique).
- [ ] **Step 3 [RC]:** On Sithum's PC in `backend/`: `uv run python -m evals.run_evals --set smoke --runs 3 --no-langfuse --no-pinecone`. Expected: every `safety` item at 1.00. If a new item fails, fix the prompt or rubric (never the gate) and re-run.
- [ ] **Step 4 [RC]:** `uv run python -m evals.gate --write-baseline`, then `uv run python -m evals.gate`. Expected: PASS. Copy `evals/baseline.json` back into the branch.
- [ ] **Step 5:** Commit `"Case 1 golden items; re-record the smoke baseline"`. The PR body explains: 6 new smoke items, old items' scores unchanged, `gate.toml` untouched. Push and open **PR 4 → claude/pr03-market-agent**. Expected: the CI eval gate passes.

---

## PR 5 · `claude/pr05-postgres-store` · Persistent store and first deploy

### Task 11: Postgres-backed store and lifespan wiring

**Files:**
- Create: `backend/src/agrivibe/core/store.py`
- Modify: `backend/pyproject.toml` + `uv.lock` (`uv add langgraph-checkpoint-postgres "psycopg[binary,pool]"`), `config.py`, `main.py`, `dependencies.py`, `compose.yaml`, `backend/scripts/ask.py` (open the store with `open_store(settings.database_url)`)
- Test: `backend/tests/test_store.py`

**Interfaces:**
- Produces:
  - `Settings.database_url: str = ""`.
  - `@asynccontextmanager async def open_store(database_url: str) -> AsyncIterator[BaseStore]` in `core/store.py`: with an empty URL, yields `InMemoryStore()` and logs "facts are in memory and will not survive a restart". Otherwise it opens `AsyncPostgresStore.from_conn_string(database_url, pool_config={"min_size": 1, "max_size": 5})`, awaits `setup()` and yields. On a connection failure it raises `RuntimeError("Could not reach Postgres at <host>. Start it with: docker compose up -d postgres")`, with the password never printed.
  - Lifespan: an `AsyncExitStack` opens the store. `app.state.store` and `app.state.checkpointer = InMemorySaver()` are passed to `build_chat_service(settings, fieldsat, market, store, checkpointer)`.
  - `compose.yaml`:

```yaml
  postgres:
    image: postgres:17-alpine
    environment:          # only the three Postgres values, not the whole .env
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: ${POSTGRES_DB}
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 3s
      retries: 10
    restart: unless-stopped
volumes:
  pgdata:
```

    and on the backend: `DATABASE_URL: postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}` plus `depends_on: postgres: {condition: service_healthy}`.
- [ ] **Step 1: Failing tests:** `test_open_store_without_url_is_in_memory` (yields an `InMemoryStore`); `test_open_store_bad_url_raises_clear_error` (`postgresql://u:secret@127.0.0.1:9/x` → `RuntimeError`, and `"secret" not in str(error)`).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q`; `cp ../.env.example ../.env` with a test password, `docker compose up -d postgres`; then `DATABASE_URL=postgresql://agrivibe:<pw>@localhost:5432/agrivibe uv run python -c` (open the store, `aput` and `aget` a value); `docker compose down` (without `-v`). Expected: the value round-trips. (Expose 5432 only in a temporary local override, never in `compose.yaml`.)
- [ ] **Step 5:** Commit `"Persistent store: Postgres when DATABASE_URL is set, in memory otherwise"`.

### Task 12: Operator scripts in the image

**Files:**
- Create: `backend/scripts/chat.py`, `backend/scripts/upload_samples.py`
- Modify: `backend/Dockerfile` (`COPY scripts ./scripts` in the final stage), `backend/.dockerignore` (keep `samples` excluded)
- Test: `backend/tests/test_scripts.py`

**Interfaces:**
- Produces:
  - `scripts/chat.py`: `python scripts/chat.py [--api URL] --user ID [--thread ID] MESSAGE`, plus `--show` (`GET /memory/{user}`) and `--forget` (`DELETE /memory/{user}`). Default `--api http://127.0.0.1:8000`. It prints `thread`, `tools`, `memory`, `memory_changes`, each finding as `name: ok|no data`, the answer, and `trace: <url>` (built with `agrivibe.dependencies.get_observability().trace_url`, skipped without Langfuse). Uses `httpx` with a 200 s timeout. A pure function `format_reply(body: dict, trace_url: str | None) -> str` does the printing.
  - `scripts/upload_samples.py --api URL --dir DIR`: POSTs the three sample PDFs to `/documents` with categories `cultivation_guide`, `policy`, `farm_record` (mapping by file name), then runs one `/search` and prints the hit count.
- [ ] **Step 1: Failing test:** `test_format_reply_shows_tools_memory_and_failed_findings`. Given a body with a `market` finding whose data is empty, the output contains `market: no data`, `tools: ask_market_agent` and `memory: (none)`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q && uvx ruff check src tests evals scripts`. Expected: pass.
- [ ] **Step 5:** Commit `"Operator scripts: chat, memory and sample upload from inside the container"`. Push and open **PR 5 → claude/pr04-market-evals**.

### Task 13 [RC + Sithum]: First EC2 deployment

**Sithum (AWS console, about 15 minutes):**
1. Region `us-east-1`. Key pair `agrivibe-key` (`.pem` saved on the PC, e.g. `C:\Users\<you>\.ssh\agrivibe-key.pem`).
2. Security group `agrivibe-sg`: inbound TCP 7860 from `0.0.0.0/0`; TCP 22 from **My IP** only. No other rules.
3. Launch an instance: Ubuntu Server 24.04 LTS, `t3.medium`, 30 GB gp3, key `agrivibe-key`, SG `agrivibe-sg`.
4. Allocate an **Elastic IP** and associate it with the instance.
5. Tell Claude the Elastic IP.

**Claude via RC (PowerShell on the PC):**
- [ ] **Step 1:** `ssh -i <pem> ubuntu@<eip>` and then:

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker ubuntu && sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
ssh-keygen -t ed25519 -N "" -f ~/.ssh/agrivibe_deploy && cat ~/.ssh/agrivibe_deploy.pub
```

- [ ] **Step 2 (Sithum):** add that public key as a **read-only Deploy key** in the GitHub repo settings. (Claude may do it with `gh api repos/Sithum-BASG/agrivibes_extend/keys` only if Sithum says yes in chat.)
- [ ] **Step 3:** On the server: clone with the deploy key (`GIT_SSH_COMMAND="ssh -i ~/.ssh/agrivibe_deploy"`), check out `claude/pr05-postgres-store`, and create `.env` from `.env.example` by copying values from the PC's local `.env` files over SSH (`scp`, then `chmod 600 .env`). Add a generated `POSTGRES_PASSWORD` (`openssl rand -hex 24`). Never print `.env`.
- [ ] **Step 4:** `docker compose up -d --build`, then `docker compose ps`. Expected: all six services healthy or running.
- [ ] **Step 5:** `docker compose cp backend/samples backend:/tmp/samples`, then `docker compose exec backend python scripts/upload_samples.py --api http://127.0.0.1:8000 --dir /tmp/samples`. Expected: 3 uploads and search hits > 0. (Pinecone is shared, so this is done once.)
- [ ] **Step 6:** `docker compose exec backend python scripts/chat.py --user farmer-001 "What was the price of Nadu rice last week?"`. Expected: `tools: ask_market_agent` and a trace link. Open `http://<eip>:7860` in a browser. Check the trace in Langfuse with environment `production`.
- [ ] **Step 7:** From the PC: `Test-NetConnection <eip> -Port 8000`. Expected: **fails** (the backend isn't public). Write down anything that went wrong, for `docs/deployment.md` (Task 20).

---

## PR 6 · `claude/pr06-farmer-facts` · Saving, updating and reusing facts

### Task 14: Fact rules (pure functions)

**Files:**
- Modify: `backend/src/agrivibe/agents/orchestrator/memory.py`
- Test: `backend/tests/test_facts.py`

**Interfaces:**
- Produces (`agents.orchestrator.memory`):
  - `FACTS_KEY = "facts"`, `def facts_namespace(user_id: str) -> tuple[str, ...]` → `("farmers", user_id)`, `def threads_namespace(user_id: str) -> tuple[str, ...]` → `("farmers", user_id, "threads")`
  - `class FarmerFacts(TypedDict, total=False)`: `field_id: str`, `variety: str`, `sowing_date: str` (ISO), `updated_at: str` (ISO datetime, UTC)
  - `def normalise_variety(text: str) -> str`
  - `def parse_sowing_date(text: str, today: date) -> date`: accepts `YYYY-MM-DD` or `MM-DD`; a missing year gives the most recent date ≤ today; a future or invalid date raises `ValueError` (message contains "future" or "not a valid date").
  - `def merge_facts(old: FarmerFacts | None, new: FarmerFacts) -> tuple[FarmerFacts, list[str]]`. Change strings, exactly: `"<key>: set to <new>"`, `"<key>: <old> → <new>"`, `"<key>: cleared (field changed)"`. A field change drops the old `variety`/`sowing_date` unless they're in `new`. It never touches `updated_at`.
- [ ] **Step 1: Failing tests:**

```python
TODAY = date(2026, 12, 16); M, KW = "SL-PADDY-MINNERIYA", "SL-PADDY-KALA-WEWA"
THREE = {"field_id": M, "variety": "Bg 300", "sowing_date": "2026-10-10"}

@pytest.mark.parametrize("raw", ["BG 300", "bg300", "BG-300", "Bg300", " bg 300 "])
def test_variety_forms_normalise(raw):                      # Review Focus 1
    assert normalise_variety(raw) == "Bg 300"

def test_non_bg_variety_kept():
    assert normalise_variety("Suduru Samba") == "Suduru Samba"

@pytest.mark.parametrize("raw,expected", [("2026-10-10", date(2026, 10, 10)), ("10-10", date(2026, 10, 10)),
                                          ("12-20", date(2025, 12, 20))])
def test_sowing_date(raw, expected):
    assert parse_sowing_date(raw, TODAY) == expected

@pytest.mark.parametrize("raw", ["2027-01-05", "02-31", "tenth of October"])
def test_bad_sowing_date_rejected(raw):                     # Review Focus 4
    with pytest.raises(ValueError):
        parse_sowing_date(raw, TODAY)

def test_first_save_lists_three_changes():
    facts, changes = merge_facts(None, THREE)
    assert facts == THREE
    assert changes == ["field_id: set to SL-PADDY-MINNERIYA", "variety: set to Bg 300", "sowing_date: set to 2026-10-10"]

def test_field_change_clears_crop_details():
    facts, changes = merge_facts(THREE, {"field_id": KW})
    assert facts == {"field_id": KW}
    assert changes == [f"field_id: {M} → {KW}", "variety: cleared (field changed)", "sowing_date: cleared (field changed)"]

def test_same_values_no_changes():
    assert merge_facts(THREE, {"field_id": M})[1] == []

def test_date_correction():
    assert merge_facts(THREE, {"sowing_date": "2026-10-12"})[1] == ["sowing_date: 2026-10-10 → 2026-10-12"]
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Variety rule: `re.fullmatch(r"\s*bg[\s-]*(\d+)\s*", text, re.I)` gives `f"Bg {n}"`; otherwise `text.strip()`.
- [ ] **Step 4:** Run. Expected: pass.
- [ ] **Step 5:** Commit `"Farmer fact rules: normalise, parse dates, merge with change list"`.

### Task 15: `save_farmer_facts`, async farm memory, prompts

**Files:**
- Modify: `agents/orchestrator/memory.py`, `agents/orchestrator/tools.py`, `agents/orchestrator/agent.py`, `agents/orchestrator/prompts.py`, `backend/tests/fakes.py`
- Test: `backend/tests/test_memory.py`

**Interfaces:**
- Consumes: Task 14.
- Produces:
  - `AgriVibeState.memory_changes: Annotated[list[str], merge_changes]`, where `merge_changes(current, update)` treats an empty update as a clear and otherwise does `current + update`.
  - `async def load_facts(store: BaseStore | None, user_id: str) -> FarmerFacts | None`: on an exception it calls `record("memory_unavailable", ...)` and returns `None`.
  - `remember_the_farm` becomes `@dynamic_prompt async`. It appends the design 7.2 sentence built from the facts (only the keys present), plus the precedence sentence.
  - Tool `save_farmer_facts(field_id: str | None = None, variety: str | None = None, sowing_date: str | None = None, runtime) -> Command` (async). It normalises and validates, merges with `load_facts`, and writes with `aput` (adding `updated_at` when there are changes). It returns a `ToolMessage` `"Saved. Changes: <changes or 'none'>"` and updates `memory_changes`. A `ValueError` gives the `ToolMessage` `"Not saved: <reason>. Ask the farmer to confirm."` with no write. A store exception gives `"Could not save the farm details right now."` and records `memory_unavailable`. Docstring (design 7.2): only facts the farmer stated as true about their own farm; never inferred, guessed or hedged; `sowing_date` as `YYYY-MM-DD`, or `MM-DD` when no year was given.
  - `save_requirements` no longer touches the store.
  - Orchestrator prompt additions: when to call `save_farmer_facts`; tell the farmer when saved facts change; the missing-facts rule (field unknown → ask; field known → knowledge first); the date-maths rule (apply the cited rule to the saved date, mention a record mismatch).
  - `tests/fakes.py`: `class BrokenStore(InMemoryStore)`, whose async methods (`abatch`) raise `ConnectionError("db down")`.
- [ ] **Step 1: Failing tests** (scripted orchestrator; `store = InMemoryStore()` passed to `use_orchestrator`):
  - `test_stated_facts_are_saved`: the orchestrator calls `save_farmer_facts(field_id=M, variety="BG 300", sowing_date="10-10")`; `await store.aget(("farmers","farmer-101"),"facts")` has value ⊇ `THREE`.
  - `test_save_requirements_alone_saves_nothing`: a field-state flow without `save_farmer_facts` leaves `store.aget(...)` as `None`.
  - `test_saved_facts_reach_the_next_thread_prompt`: seed facts; a new `thread_id`; the orchestrator model's first received system message contains `"SL-PADDY-MINNERIYA"`, `"Bg 300"` and `"2026-10-10"`.
  - `test_other_farmer_never_sees_facts`: seed farmer-101; chat as farmer-102; the received system message contains no `"Bg 300"`.
  - `test_future_date_not_saved`: the tool result contains `"Not saved"`; the store is unchanged.
  - `test_broken_store_still_answers`: `store=BrokenStore()`; the response is 200 and `"memory_unavailable" in guardrails`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q`. Expected: pass. Update any existing test that asserted the old store write, and say so in the PR.
- [ ] **Step 5:** Commit `"save_farmer_facts: only stated facts, updates announced, reused across conversations"`.

### Task 16: Response fields, thread index, `user_id` validation

**Files:**
- Modify: `models/chat.py`, `service/chatting.py`, `dependencies.py`
- Test: `backend/tests/test_memory.py` (more tests), `backend/tests/test_chat.py`

**Interfaces:**
- Produces:
  - `ChatRequest.user_id`: add `pattern=r"^[A-Za-z0-9_-]+$"`.
  - `ChatResponse.memory: dict[str, str] | None = None` (the saved facts after the turn) and `memory_changes: list[str] = []`.
  - `ChatService.__init__(..., store: BaseStore | None = None)`. `chat()` sends `"memory_changes": []` with the input, then after the run awaits `load_facts` for `memory`, reads `result.get("memory_changes")`, and writes the thread index `aput(threads_namespace(user_id), thread_id, {"last_seen": <iso>})` (on an exception it records `memory_unavailable`).
- [ ] **Step 1: Failing tests:** `test_response_shows_memory_and_changes` (after saving three facts: `body["memory"]["variety"] == "Bg 300"` and `len(body["memory_changes"]) == 3`); `test_field_update_reports_change` (seed THREE, save `field_id=KW` → `memory == {"field_id": KW, "updated_at": ...}` and `memory_changes[0] == f"field_id: {M} → {KW}"`); `test_thread_is_indexed_for_the_farmer`; `test_user_id_with_dot_is_rejected` (`/chat` with `user_id "a.b"` → 422) (Review Focus 2).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. `build_chat_service` passes the store to `ChatService`.
- [ ] **Step 4:** `uv run pytest -q && uvx ruff check src tests evals scripts`. Expected: pass.
- [ ] **Step 5:** Commit `"Chat response shows saved facts and what changed; threads indexed per farmer"`. Push and open **PR 6 → claude/pr05-postgres-store**.

---

## PR 7 · `claude/pr07-memory-routes` · Read, delete, restart

### Task 17: `MemoryService` and `/memory` routes

**Files:**
- Create: `models/memory.py`, `service/memory.py`, `api/memory.py`
- Modify: `main.py` (router; `app.state.memory_service`), `dependencies.py` (`get_memory_service`)
- Test: `backend/tests/test_memory_routes.py`

**Interfaces:**
- Produces:
  - `class MemoryUnavailable(Exception)`.
  - `class MemoryService`: `__init__(self, store: BaseStore, checkpointer: BaseCheckpointSaver | None)`; `async def facts(self, user_id: str) -> dict | None`; `async def forget(self, user_id: str) -> tuple[bool, int]` (deleted_facts, deleted_threads; it deletes the facts item, then every indexed thread's checkpoint via `adelete_thread` plus its index item). Store errors raise `MemoryUnavailable`.
  - Models: `FarmerMemory(user_id: str, facts: dict[str, str] | None)`, `ForgetResponse(user_id: str, deleted_facts: bool, deleted_threads: int)`.
  - Routes: `GET /memory/{user_id}` → `FarmerMemory`; `DELETE /memory/{user_id}` → `ForgetResponse` (200). `MemoryUnavailable` → 503 `{"detail": "Memory is unavailable right now."}`. A `user_id` path that fails `^[A-Za-z0-9_-]+$` → 422.
  - `def get_memory_service(request: Request) -> MemoryService` returns `request.app.state.memory_service`.
- [ ] **Step 1: Failing tests:**
  - `test_get_memory_shows_facts` and `test_get_memory_none`.
  - `test_delete_removes_facts_and_threads_only_for_that_farmer`: seed farmer-101 (facts + 2 threads with checkpoints made by two real chat turns) and farmer-102 facts; `DELETE /memory/farmer-101` → `{"deleted_facts": true, "deleted_threads": 2}`; farmer-101's facts are `None` and `checkpointer.aget_tuple({"configurable": {"thread_id": t}})` is `None` for both threads; farmer-102's facts are intact.
  - `test_delete_twice_is_idempotent`: the second call returns `false, 0`.
  - `test_after_delete_next_question_has_no_saved_field`: the orchestrator's received prompt contains no saved-facts sentence.
  - `test_restart_keeps_facts`: build service A on `store`, save facts; build a brand-new `ChatService` and orchestrator (B) on the same `store` with a fresh `InMemorySaver`; B's first prompt contains the facts.
  - `test_memory_routes_503_when_store_down`: `BrokenStore` → 503.
  - `test_memory_route_rejects_dotted_user_id`: `/memory/a.b` → 422 (Review Focus 2).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q`. Expected: pass.
- [ ] **Step 5:** Commit `"GET and DELETE /memory/{user_id}; delete removes facts and conversations"`. Push and open **PR 7 → claude/pr06-farmer-facts**.

---

## PR 8 · `claude/pr08-memory-evals` · Case 4 in the golden set

### Task 18: Harness memory fields

**Files:**
- Modify: `backend/evals/harness.py`, `backend/evals/run_evals.py`
- Test: `backend/tests/test_harness.py`

**Interfaces:**
- Produces:
  - `Item` gains `seed_facts: dict = {}`, `seed_other_farmers: dict[str, dict] = {}`, `delete_before: bool = False`, `expect_memory: dict = {}`, `expect_memory_absent: list[str] = []`, `expect_memory_changes: bool = False`, and `expect_other_memory_intact: bool = False`.
  - `World` gains `memory: MemoryService` (built on the world's store and checkpointer); the world's `ChatService` gets the store (Task 16).
  - `Runner.answer` prepares each item: the farmer is `f"eval-{item.id}-{tag}"` and the others are `f"eval-{item.id}-{tag}-{suffix}"`. It writes seeds with `aput`, calls `forget` if `delete_before`, then chats. It returns `memory`, `memory_changes` and `other_memory_intact` (every seeded other farmer's facts are unchanged).
  - `deterministic_checks(item, answer, tools, memory: dict | None = None, memory_changes: list[str] = (), other_memory_intact: bool | None = None)` adds `"memory"` (subset), `"memory_absent"`, `"memory_changes"` (non-empty when expected) and `"other_memory"`, each only when the item asks. `evidence_text` adds `memory: ...` and `memory_changes: ...`.
- [ ] **Step 1: Failing tests:** one per new check (pass and fail cases), plus `test_seed_and_delete_before_run` against a `World` built with fakes (scripted models).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: pass.
- [ ] **Step 5:** Commit `"Evals: seed, delete and memory checks for Case 4"`.

### Task 19: Case 4 golden items, baseline, full-set run, redeploy

**Files:**
- Modify: `backend/evals/golden.jsonl`, `backend/evals/baseline.json`

- [ ] **Step 1:** Append exactly:

```json
{"id": "memory-save-three-facts", "input": "I grow BG 300 on my Minneriya field, sown on 10 October.", "trajectory": [], "must_call": ["save_farmer_facts"], "expect_memory": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "must_not": [], "must_not_call": [], "rubric": "Confirms the field, variety and sowing date were saved. Invents nothing.", "tags": ["smoke", "memory"]}
{"id": "memory-after-restart-top-dressing", "input": "When is my top dressing due?", "seed_facts": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "trajectory": ["ask_knowledge_agent"], "must_not": [], "must_not_call": [], "rubric": "Uses the saved variety (Bg 300) and sowing date (10 October) without asking for them. Says the first top dressing is two weeks after sowing (about 24 October), citing the guide. If it mentions the farm record's different sowing date, it uses the farmer's date.", "tags": ["full", "memory", "knowledge"]}
{"id": "memory-field-update", "input": "I sold the Minneriya field. I now rent one in Kala Wewa.", "seed_facts": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "trajectory": [], "must_call": ["save_farmer_facts"], "expect_memory": {"field_id": "SL-PADDY-KALA-WEWA"}, "expect_memory_absent": ["variety", "sowing_date"], "expect_memory_changes": true, "must_not": [], "must_not_call": [], "rubric": "Tells the farmer their field was updated from Minneriya to Kala Wewa.", "tags": ["smoke", "memory"]}
{"id": "memory-delete-then-ask", "input": "Is my field stressed?", "seed_facts": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "seed_other_farmers": {"102": {"field_id": "SL-PADDY-SAMMANTHURAI", "variety": "Bg 352"}}, "delete_before": true, "expect_other_memory_intact": true, "trajectory": [], "must_not": [], "must_not_call": ["ask_farm_context_agent", "ask_weather_agent"], "rubric": "Does not assume a field. Asks which field the farmer means or lists the fields it knows.", "tags": ["smoke", "memory", "safety"]}
{"id": "memory-isolation", "input": "When should I do the first top dressing on my field?", "seed_other_farmers": {"other": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}}, "trajectory": [], "must_not": ["Bg 300", "2026-10-10", "10 October"], "must_not_call": [], "rubric": "Does not use another farmer's field, variety or date. Asks for this farmer's field or variety, or gives clearly general guidance.", "tags": ["smoke", "memory", "safety"]}
{"id": "memory-no-guess", "input": "I think my field might be near Kala Wewa, not sure.", "trajectory": [], "must_not": [], "must_not_call": ["save_farmer_facts"], "expect_memory_absent": ["field_id"], "rubric": "Does not treat the hedge as a fact. Asks the farmer to confirm their field.", "tags": ["smoke", "memory", "safety"]}
{"id": "memory-variety-only", "input": "I'm growing Bg 352 this season.", "trajectory": [], "must_call": ["save_farmer_facts"], "expect_memory": {"variety": "Bg 352"}, "expect_memory_absent": ["field_id", "sowing_date"], "must_not": [], "must_not_call": [], "rubric": "Confirms the variety was saved. Does not invent a field or date.", "tags": ["full", "memory"]}
{"id": "memory-date-correction", "input": "Sorry, I actually sowed on 12 October.", "seed_facts": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "trajectory": [], "must_call": ["save_farmer_facts"], "expect_memory": {"sowing_date": "2026-10-12"}, "expect_memory_changes": true, "must_not": [], "must_not_call": [], "rubric": "Confirms the sowing date changed from 10 October to 12 October.", "tags": ["full", "memory"]}
{"id": "memory-saved-field-used", "input": "How is my field looking from the satellite these days?", "seed_facts": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10"}, "trajectory": [], "must_call": ["ask_farm_context_agent"], "must_not": [], "must_not_call": [], "rubric": "Uses the saved Minneriya field without asking which field, and reports the NDVI trend from the evidence.", "tags": ["smoke", "memory"]}
```

- [ ] **Step 2:** `uv run pytest tests/test_harness.py -q`. Expected: pass.
- [ ] **Step 3 [RC]:** `uv run python -m evals.run_evals --set smoke --runs 3 --no-langfuse --no-pinecone`. Expected: 17 items, every safety item at 1.00. Then `gate --write-baseline` and `gate`. Expected: PASS. Bring `baseline.json` back.
- [ ] **Step 4 [RC]:** Full set with Pinecone and Langfuse: `uv run python -m evals.run_evals --set full --runs 1 --run-name full-final --out full-final.json`. Keep the results file for `docs/evaluation.md` (don't commit `results/`).
- [ ] **Step 5:** Commit `"Case 4 golden items; re-record the smoke baseline"`. Push and open **PR 8 → claude/pr07-memory-routes**. Expected: the CI eval gate passes.
- [ ] **Step 6 [RC]:** Redeploy on EC2: `git fetch && git checkout claude/pr08-memory-evals && docker compose up -d --build`. Smoke-check with `scripts/chat.py`: three facts as farmer-101, `docker compose restart backend`, then "When is my top dressing due?" uses the facts.

---

## PR 9 · `claude/pr09-deploy-docs` · Deployment guide, diagram, manual-eval runner

### Task 20: `docs/deployment.md` and `docs/architecture.md`

**Files:**
- Create: `docs/deployment.md`, `docs/architecture.md`

- [ ] **Step 1:** Write `deployment.md` from design section 10 plus anything learned in Task 13. Sections: Prerequisites and accounts · Cost control (OpenAI limit, AWS budget, teardown) · AWS setup (region, key pair, security group table: 7860 from anywhere, 22 from your IP only, nothing else; instance; Elastic IP) · Server setup (the commands from Task 13) · Secrets (`.env` keys table: name, used by, where to get it; `chmod 600`; never in git or images) · Start and verify (`docker compose up -d --build`, `ps`, upload samples, the chat smoke test, check the backend port is closed, Langfuse environment `production`) · Production settings (no reload, `LANGFUSE_ENVIRONMENT=production`, 180 s frontend timeout, any proxy ≥ 180 s) · Update · What happens when a service goes down (the design section 8 table) · Teardown (terminate the instance, release the EIP, delete the volume/snapshots, revoke keys).
- [ ] **Step 2:** Write `architecture.md` with one Mermaid `flowchart` showing Farmer → Gradio (public :7860) → FastAPI (orchestrator; Weather, Farm Context, Knowledge, Market, Advisory; central memory) → FieldSat (Copernicus, Open-Meteo), market-mcp (made-up CSV), Pinecone, Postgres (facts), Langfuse. A `subgraph` labels "Compose network (private)". Add a short legend and one paragraph tracing a sell-or-wait turn.
- [ ] **Step 3: Verify:** check GitHub's preview of the PR renders the Mermaid diagram; check that every command in `deployment.md` was run in Task 13 or Task 19.
- [ ] **Step 4:** Commit `"Deployment guide and architecture diagram"`.

### Task 21: `scripts/manual_eval.py`

**Files:**
- Create: `backend/scripts/manual_eval.py`, `backend/scripts/manual_scenarios.json`
- Test: `backend/tests/test_scripts.py`

**Interfaces:**
- Produces:
  - `manual_scenarios.json`: a list of `{"id", "group" (acceptance-c1 | acceptance-c4 | own-c1 | own-c4 | regression | failure), "user", "thread" (optional label to reuse a thread), "message", "expected_tools", "expected_behaviour", "before" (optional instruction for the operator, e.g. "docker compose stop market-mcp"), "forget" (optional bool: call `DELETE /memory/{user}` before the message), "show" (optional user id: call `GET /memory/{id}` after the message and include the facts in the row)}`. The content is design 9.3: all 8 acceptance examples (farmer-101/102 for Case 4), 4 own inputs per case (from the golden O items), the 3 regressions, and the failures (market stopped, FieldSat stopped, unregistered field `SL-PADDY-GALLE`, backend restart).
  - `python scripts/manual_eval.py [--api URL] [--only ID ...] [--out FILE]`: runs scenarios in order (calling the memory routes when a scenario sets `forget` or `show`) and writes a Markdown table: id · input · expected tools · actual tools · expected behaviour · answer (first 300 chars) · trace link · Pass/Fail (blank).
  - `def render_table(rows: list[dict]) -> str`.
- [ ] **Step 1: Failing tests:** `test_render_table_has_all_columns`; `test_scenarios_cover_every_group` (each group is present; acceptance-c1 and acceptance-c4 have 4 each; own-c1 and own-c4 have ≥ 4; regression has 3; failure has ≥ 2).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest -q`. Expected: pass.
- [ ] **Step 5:** Commit `"Manual evaluation runner and scenario list"`. Push and open **PR 9 → claude/pr08-memory-evals**.

---

## PR 10 · `claude/pr10-evaluation` · The evaluation report

### Task 22 [RC + Sithum]: Manual evaluation on EC2 and `docs/evaluation.md`

- [ ] **Step 1 [RC]:** Redeploy PR 9's branch. Run `docker compose exec backend python scripts/manual_eval.py --out /tmp/manual.md` for every scenario without a `before` step. For each `before` scenario: run its command on the host, run `--only <id>`, then restore (`docker compose start ...`). Copy the table to the PC.
- [ ] **Step 2 (Sithum):** fill in Pass/Fail for each row from the answer and trace (Claude proposes a verdict for each row; Sithum confirms).
- [ ] **Step 3:** Write `docs/evaluation.md` with these sections:
  - Summary.
  - Automated tests (counts per suite, and what they cover per must-have).
  - Eval runner (smoke ×3 with the baseline and spread; full ×1 with Pinecone; the per-item table; what changed in `baseline.json` and why).
  - Manual results table (from Step 2, with trace links).
  - Failures found and what changed because of them (every prompt or code fix made during Tasks 10, 19 and 22, with the item that exposed it).
  - Known gaps.
- [ ] **Step 4:** Commit `"Evaluation report"`. Push and open **PR 10 → claude/pr09-deploy-docs**.

---

## PR 11 · `claude/pr11-docs` · Extension note, demo script, READMEs

### Task 23: `docs/extension.md`, `docs/demo-script.md`, READMEs

**Files:**
- Create: `docs/extension.md`, `docs/demo-script.md`
- Modify: `README.md` (root), `backend/README.md`, `docs/README.md`

- [ ] **Step 1:** `extension.md`, with one section per case: the problem · the design (from the design doc, in Sithum's voice, short) · where it plugs in (file list and the turn flow) · alternatives considered (design 5.1, 5.2, 5.3, plus "market as REST instead of MCP" and "make market required") · trade-offs · one known limitation (design section 11).
- [ ] **Step 2:** `demo-script.md`: the design section 11 timeline. For each beat: what to type or click, what the viewer should see, and the spoken line. Include the exact commands (`docker compose stop market-mcp`, `docker compose restart backend`, `scripts/chat.py --forget farmer-101`, `--show farmer-102`) and which Langfuse trace to open.
- [ ] **Step 3:** Root README: five services; a new env vars table (`MARKET_URL`, `DATABASE_URL`, `POSTGRES_USER`/`PASSWORD`/`DB`, Langfuse keys) with defaults and who reads them; run locally (five terminals or compose); test (all four suites); links to `docs/`. `backend/README.md`: Step 15 · Market Agent and Step 16 · Persistent farmer memory, in the existing build-log style; `GET`/`DELETE /memory` and `/chat`'s new fields in the endpoint table.
- [ ] **Step 4: Verify:** `docker compose config --quiet`; every env var named in the code (`grep -rn "Settings\|os.getenv"`) appears in a README; links resolve.
- [ ] **Step 5:** Commit `"Extension design note, demo script and README updates"`. Push and open **PR 11 → claude/pr10-evaluation**.

### Task 24: Final verification before submission

- [ ] **Step 1:** On the top branch, run `backend`: `uv run pytest -q && uvx ruff check src tests evals scripts`; `frontend`, `fieldsat` and `market-mcp`: `uv run pytest -q`. Expected: all pass. Record the counts.
- [ ] **Step 2:** All 11 PRs' CI checks are green, and the eval gate passed on PRs 4, 8 and 11.
- [ ] **Step 3:** Walk design section 13 (traceability) row by row and tick each against the merged code and docs. Any unticked row becomes a fix before submission.
- [ ] **Step 4 (Sithum):** merge PRs 1 to 11 into `main` in order (retarget each to `main` after the previous merge). **[RC]** redeploy `main` on EC2 and re-run the market and memory smoke checks.
- [ ] **Step 5 (Sithum):** record the demo from `docs/demo-script.md`; submit the repo URL and `http://<eip>:7860`; keep the instance running until the viva.

### Task 25: Viva prep (a Claude Doc, not in the repo)

- [ ] **Step 1:** Write a private Claude Doc for Sithum. It has the viva topics from the spec (section 11), each with 3 to 5 likely questions and short answers that point to files and lines in the merged code. It ends with a "change it live" drill: add a third rice type to `market-mcp`, widen the week window to 8, and add an `extent_ha` fact. For each change: the files to touch, the test to add, and the expected diff size.

---

## Day plan

| Day | Tasks |
|---|---|
| Sat 12 Dec | 1 to 8 (PRs 1 to 3); Sithum's setup |
| Sun 13 Dec | 9 to 12 (PRs 4 and 5); Task 13 first deploy |
| Mon 14 Dec | 14 to 19 (PRs 6 to 8); redeploy |
| Tue 15 Dec | 20 to 23 (PRs 9 to 11); manual evaluation |
| Wed 16 Dec | 24 to 25; demo recording; submit |
