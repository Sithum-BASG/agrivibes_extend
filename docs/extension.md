# Extension: the Market Agent and persistent farmer memory

We extended the AgriVibe baseline with two cases:

- **Case 1, the fifth specialist.** A Market Agent backed by its own MCP server, `market-mcp`, so
  AgriVibe can answer price questions and "sell now or wait?" decisions.
- **Case 4, memory with manners.** Farmer facts (field, variety, sowing date) are saved in Postgres,
  survive a restart, can be corrected, and can be deleted with `DELETE /memory/{user_id}`.

The system diagram is in [architecture.md](architecture.md), and [evaluation.md](evaluation.md)
describes how we tested both cases.

## Case 1: the Market Agent

### The problem

Farmers ask "Should I sell my rice now or wait?" and "What was Nadu selling for last week?". The
baseline had four specialists (weather, farm context, knowledge, advisory) and none of them could see a
price. The orchestrator had to either admit it didn't know or, worse, guess.

### The design

Prices come from a separate MCP server, `market-mcp`, just as field data comes from FieldSat. The
backend never imports its code and talks to it only over MCP.

- **Data.** Two small CSV files in `market-mcp/src/market_mcp/data/`: weekly average prices for Nadu
  and Samba over six weeks (`prices.csv`) and the government guaranteed price for the `2026/27 Maha`
  season (`guaranteed.csv`). Both start with the comment
  `# MADE-UP DATA for the AgriVibe assignment. Not real market prices.`, and every tool reply carries
  `"source": "made-up data"` and the market `Dambulla (made-up)`.
- **Rolling weeks.** The CSV stores `weeks_ago` (0 to 5), not dates. The server converts it to real
  Monday week-start dates based on today, so "last week" exists whenever the app runs.
- **Two tools.** `get_market_price(variety, week="this_week")` returns the price for one week plus all
  six weekly prices (for trend questions). `week` accepts `this_week`, `last_week`, `N_weeks_ago`,
  natural forms such as "2 weeks ago", or a date in the window. `get_guaranteed_price(variety)` returns
  the guaranteed price and season. An unknown variety or a week outside the window is an error with a
  clear message; the server never falls back to a nearby value.
- **The Market Agent** (`backend/src/agrivibe/agents/market/`) has both tools and a short prompt:
  report the price with unit, week and market exactly as the tool gave them, say the data is made up,
  never state a number that isn't in a tool reply, and give no selling advice (that is the Advisory
  Agent's job).
- **The report is built by code.** `MarketReportMiddleware` builds a `MarketReport` after the agent
  finishes. The model writes only the `summary`. The `data` is a flat merge of every successful tool
  reply, with keys prefixed by variety (`nadu_market_price_lkr_per_kg`, `samba_guaranteed_price_lkr_per_kg`,
  `nadu_recent_weeks`), so a sell-or-wait question that prices both types keeps them side by side, and
  no number in `data` was ever typed by the model.
- **Routing.** The orchestrator prompt gains `ask_market_agent` and two rules. A price question calls
  `ask_market_agent` only, with no saved field needed. A selling question needs the field, then calls
  `ask_market_agent` and `ask_weather_agent` in the same turn (they run in parallel), then
  `ask_advisory_agent`. Every other question routes as before and never calls the market.
- **Advisory.** The Advisory Agent already reads every finding from central memory, so market evidence
  reaches it without new wiring. Its prompt gains one rule: weigh this week's price against the recent
  trend and the guaranteed price, say whether rain affects harvesting or drying, and if both Nadu and
  Samba were priced, advise per type instead of guessing which type the farmer grows.
- **Optional server.** FieldSat is still required at startup, but the market server is not. If it is
  down, the backend starts anyway and price questions get a reply saying prices are unavailable.

### Where it plugs in

| File | What it does |
|---|---|
| `market-mcp/src/market_mcp/server.py`, `prices.py`, `data/*.csv` | The FastMCP server, the week maths and the made-up data |
| `market-mcp/Dockerfile`, `compose.yaml` (`market-mcp` service) | Runs it on port 8002 inside the Compose network, with no published port |
| `backend/src/agrivibe/config.py` | `MARKET_URL` and `MARKET_CONNECT_TIMEOUT_S` |
| `backend/src/agrivibe/core/mcp.py` | `load_mcp` (shared with FieldSat), `MarketTools` (lazy load and retry), `fail_soft` |
| `backend/src/agrivibe/agents/market/` | The Market Agent, its prompt and `MarketReport` |
| `backend/src/agrivibe/agents/orchestrator/tools.py` | `make_market_tool` builds `ask_market_agent` |
| `backend/src/agrivibe/agents/orchestrator/prompts.py`, `agents/advisory/prompts.py` | Routing rules and the selling rule |
| `backend/src/agrivibe/main.py` | Tries the market server once at startup and logs whether it is there |
| `frontend/contracts/evidence.py`, `frontend/settings.py` | The "Market agent" label and two suggestion chips |

A sell-or-wait turn:

1. The farmer asks "Should I sell my harvest now or wait two weeks? My field is Minneriya."
2. The orchestrator finds the field with `list_fields` and calls `save_requirements`.
3. It calls `ask_market_agent` and `ask_weather_agent` in the same step.
4. `ask_market_agent` calls `MarketTools.ensure()`. If the tools are loaded (or load now), it builds the
   Market Agent once, runs it on the task, and saves `findings["market"] = {summary, data}`.
5. The orchestrator calls `ask_advisory_agent`, which reads the market and weather findings and writes
   the reply. The reply goes to the farmer word for word.
6. The response shows `ask_market_agent` in `tools_called` and the prices in `findings.market.data`.

### Alternatives considered

| Option | Why not |
|---|---|
| **Market server optional with lazy retry (chosen)** | Covers both "off at startup" and "died mid-question", and recovers by itself when the server comes back. Slightly more code than the next option. |
| Optional, but loaded at startup only | If the market container starts after the backend, prices stay off until someone restarts the backend. |
| Required, like FieldSat | The app would refuse to start without the market server, which breaks the "market server off" case outright. One missing price feed shouldn't take down weather, satellite and knowledge answers too. |
| Market data as a plain REST service (or a module inside the backend) | It would work, but every other external data source here is an MCP server, and MCP gives us tool names, descriptions, argument schemas and server instructions for free. Keeping it out of the backend process also keeps "the backend never imports the data server" true. |
| Fixed dates in the CSV | The data goes stale: a few weeks after it was written, "last week" would have no row and the main example would fail. Rolling `weeks_ago` avoids that, and tests pin the clock. |

### Trade-offs

- **Two kinds of "no price".** An unknown variety (say Suwandel) is not an outage: the agent gets the
  server's error, says it has no data for that variety and names Nadu and Samba, and `data` stays empty.
  A server that can't be reached gives the fixed summary "Market price information is unavailable right
  now (...)" and records `tool_error`. Both end with empty `data`, which the frontend shows as
  "No data from Market".
- **Lazy retry costs a little time when the server is down.** Each price question makes a fresh
  connection attempt. `MARKET_CONNECT_TIMEOUT_S` (default 5 s) caps how long one attempt can take, so a hung server
  can't stall the turn.
- **Market types, not cultivars.** The market prices Nadu and Samba, while farmers name cultivars such as
  Bg 300. Nothing in our documents maps one to the other, so we don't invent a mapping: when the
  farmer doesn't say which type, both are priced and the advice is given per type.
- **The "made-up" label confused the orchestrator.** In evaluation, the orchestrator sometimes refused to
  repeat prices because the tool said they were made-up data, which it read as "unverified". We added
  one prompt line: the label marks a demo data set, it is not a reason to withhold the price, and the
  answer should give the price and say it is made up.

### Known limitation

The prices are made-up weekly averages for one market and two types of paddy. A real deployment would
need a dated price feed (and probably more markets and a cultivar-to-type mapping from an authoritative
source). The agent and the routing would stay the same; only the server behind `MARKET_URL` would change.

## Case 4: memory with manners

### The problem

In the baseline, the farmer's field was kept in LangGraph's `InMemoryStore`, so every restart forgot
every farmer. Saved facts could not be corrected or deleted. The only writer was
`save_requirements`, and it could save the orchestrator's working guess about the field as if the farmer
had said it.

### The design

- **Storage.** Facts live in Postgres through LangGraph's `AsyncPostgresStore`, which has the same
  `BaseStore` interface the code already used, so little of the code had to change. `open_store` in
  `backend/src/agrivibe/core/store.py` opens it with a small connection pool (so it recovers after a
  Postgres restart) and creates its tables on first use. With `DATABASE_URL` empty it falls back to
  `InMemoryStore` and logs that facts won't survive a restart; tests and evals use that.
- **What is saved.** One item per farmer, namespace `("farmers", user_id)`, key `facts`, holding
  `field_id`, `variety`, `sowing_date` and `updated_at`.
- **Only stated facts.** A new orchestrator tool, `save_farmer_facts`, is the only writer. Its docstring
  and the orchestrator prompt say to call it only with facts the farmer stated about their own farm, and
  to ask for confirmation on a hedge ("I think it might be..."). `save_requirements` no longer writes to
  the store.
- **Clean values.** The tool normalises the variety (`bg300`, `BG-300` and `Bg 300` all become `Bg 300`)
  and checks the sowing date. A date without a year takes the most recent past one; an impossible date
  (`02-31`) or a future one is not saved, and the tool tells the orchestrator to ask the farmer to confirm.
- **Updates.** New values are merged over old ones and every change is listed, for example
  `field_id: SL-PADDY-MINNERIYA → SL-PADDY-KALA-WEWA`. Changing the field clears the old variety and
  sowing date unless they are restated, because carrying one field's crop to another would be a guess.
  The orchestrator tells the farmer what changed.
- **Reuse.** `remember_the_farm`, an async `@dynamic_prompt` middleware, reads the farmer's facts before
  each orchestrator model call and adds them to the system prompt, saying they are the farmer's own
  statements and take precedence over farm records. (The sample Minneriya record says sown 2 October;
  a farmer can say 10 October, and their date wins.)
- **Visible in the response.** `/chat` returns `memory` (the facts after this turn) and `memory_changes`
  (what this turn changed).
- **Delete.** `DELETE /memory/{user_id}` deletes the facts and every conversation of that farmer. To make
  "every conversation" possible, `ChatService` indexes each thread under
  `("farmers", user_id, "threads")` after each turn. `GET /memory/{user_id}` shows what is saved; it
  isn't strictly needed, but it makes "three facts saved" checkable from the command line
  (`scripts/chat.py --show`).
- **Scope.** Only facts persist. Conversations stay in the in-memory checkpointer, so a backend restart
  starts every conversation fresh but keeps every farmer's facts.

### Where it plugs in

| File | What it does |
|---|---|
| `compose.yaml` (`postgres` service, `pgdata` volume) | Postgres 17, internal only, with a `pg_isready` health check. Compose builds the backend's `DATABASE_URL` from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` |
| `backend/src/agrivibe/config.py` | `DATABASE_URL` (default empty: in memory) |
| `backend/src/agrivibe/core/store.py` | `open_store`: Postgres or in memory; refuses to start if Postgres is set but unreachable |
| `backend/src/agrivibe/main.py` | Opens the store in the lifespan and shares it with the chat and memory services |
| `backend/src/agrivibe/agents/orchestrator/memory.py` | Namespaces, `normalise_variety`, `parse_sowing_date`, `merge_facts`, `remember_the_farm` |
| `backend/src/agrivibe/agents/orchestrator/tools.py` | `save_farmer_facts` |
| `backend/src/agrivibe/service/chatting.py` | `memory`, `memory_changes`, the thread index, per-farmer checkpoint keys |
| `backend/src/agrivibe/service/memory.py`, `api/memory.py`, `models/memory.py` | `GET` and `DELETE /memory/{user_id}` |
| `backend/scripts/chat.py` | Chat as one farmer, `--show` their facts, `--forget` them |

A turn that saves facts:

1. farmer-101 says "I grow BG 300 on my Minneriya field, sown on 10 October."
2. `remember_the_farm` finds nothing saved, so the prompt is unchanged.
3. The orchestrator resolves "Minneriya" with `list_fields` and calls, for example,
   `save_farmer_facts(field_id="SL-PADDY-MINNERIYA", variety="BG 300", sowing_date="10-10")`.
4. The tool cleans the values (`Bg 300`, `2026-10-10`), reads the saved facts, merges, writes them, and
   adds three lines to `memory_changes`.
5. `ChatService` reads the facts back into `memory` and indexes the thread for farmer-101.

After a restart, farmer-101 opens a new conversation and asks "When is my top dressing due?". The
middleware adds the saved facts to the prompt, so the orchestrator asks the knowledge agent a complete
question about Bg 300 sown on 10 October, then applies the cited rule to that date.

### Alternatives considered

| Option | Why not |
|---|---|
| **Postgres with `AsyncPostgresStore` (chosen)** | Same interface as before, one internal container, no new key or cost, and we decide exactly what is saved, so "never guessed" is testable. |
| Mem0 | An LLM extracts the memories, which adds a key, cost and a second model deciding what is true. "Only what the farmer stated" would be hard to guarantee or test. |
| SQLite on a Docker volume | Simpler to run, but it is a file inside the backend container's volume rather than a database service, which is the weakest story for deployment and for ever running more than one backend. |
| A persistent checkpointer as well | Conversations would survive restarts too, but it wasn't required, it doubles what has to be migrated and deleted, and facts are what the farmer actually expects to be remembered. |

### Trade-offs

- **The model still decides when to call `save_farmer_facts`.** We can't prove it never saves a guess.
  What we can do is make the tool the only writer, word its docstring and the prompt carefully, reject bad dates in
  code, and test the hedged case with a golden item. A turn where the model doesn't call the tool saves
  nothing.
- **Postgres is required when configured.** If `DATABASE_URL` is set and Postgres is down at startup,
  the backend refuses to start, because silently falling back to memory would lose facts without anyone
  noticing. After startup, a store failure is caught: the turn still answers without saved facts,
  records `memory_unavailable`, and the memory routes return 503.
- **Conversations are keyed per farmer.** The client chooses `thread_id`. In testing we saw that one
  farmer could continue, or delete, another farmer's conversation by reusing their thread id. The
  checkpointer key is now `user_id:thread_id`, so the same thread id from another farmer starts a fresh
  conversation. That is also why `user_id` may only contain letters, digits, `-` and `_` (a `:` would
  make keys ambiguous, and the Postgres store rejects `.` in a namespace); other ids get a 422.
- **Facts beat records.** The farmer's own statement takes precedence over the farm record. That is the
  right default for "my" questions, but a typo by the farmer will win over a correct record until they
  correct it.

### Known limitation

There is no authentication. `user_id` comes from the client, so `/chat` and the memory routes trust
whoever calls them. This is acceptable here only because the backend is not published: the frontend is
the one public service and always sends its configured demo farmer. A real deployment would take
`user_id` from the login. Also, deleting a farmer does not erase Langfuse traces that already recorded
their earlier messages.
