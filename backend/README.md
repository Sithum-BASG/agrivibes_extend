# AgriVibe backend

The backend behind AgriVibe, an advisory app for farmers in Sri Lanka. It is a FastAPI app
built across the STEMLink AI Engineer Bootcamp. The code is kept small on purpose, but the
layout is the one you would use at work.

It started in Level 4 as FieldOracle, the knowledge service. You upload PDFs (cultivation
guides, government circulars, farm records) and FieldOracle splits them, embeds them and
stores them in Pinecone. You ask a question and a RAG agent searches that store and answers
with a citation after every sentence, so every sentence traces back to passages in a PDF.

In Level 6 it becomes a multi-agent backend. The farmer talks to an orchestrator, which
calls specialist agents as tools: FieldOracle for knowledge, a Weather Agent and a Farm
Context Agent that read field evidence from the FieldSat MCP server, and an Advisory Agent
that turns their evidence into one recommendation.

## Setup

You need an OpenAI API key and a Pinecone API key (the free Starter plan is enough).

### macOS

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # skip if you already have uv
uv sync
cp .env.example .env
```

### Windows (PowerShell)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # skip if you already have uv
uv sync
copy .env.example .env
```

Then open `.env` and paste in both keys.

The app also needs the FieldSat MCP server from Level 6 Lesson 3. In that repo, in a second
terminal, start it before you start this app:

```bash
uv run fieldsat --demo --transport http --port 8001
```

The code is a package, `agrivibe`, in `src/`. `uv sync` installs it into `.venv` in
editable mode, so `import agrivibe` works from anywhere and your edits apply without a
reinstall.

## Run

```bash
uv run fastapi dev
```

Open <http://127.0.0.1:8000/docs>. Every endpoint can be tried from that page.

## Settings

Every setting is read from the environment or `.env` by `src/agrivibe/config.py`. Only the two API keys
are required.

| Variable | Default | What it does |
|---|---|---|
| `OPENAI_API_KEY` | required | Chat models, embeddings, moderation and the eval judge |
| `PINECONE_API_KEY` | required | The vector index and the Pinecone reranker |
| `CHAT_MODEL` | `openai:gpt-6-luna` | The model every agent uses |
| `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION` | `text-embedding-3-small`, `1536` | Embeddings; the dimension must match the index |
| `PINECONE_INDEX`, `PINECONE_CLOUD`, `PINECONE_REGION` | `fieldoracle`, `aws`, `us-east-1` | The index, created on first use if it does not exist |
| `CHUNK_SIZE`, `CHUNK_OVERLAP` | `1000`, `150` | How uploaded PDFs are split |
| `SEARCH_K` | `4` | Chunks kept per search |
| `RERANKER`, `RERANK_MODEL`, `RERANK_CANDIDATES` | `pinecone`, `bge-reranker-v2-m3`, `20` | Two-stage retrieval (step 07) |
| `FIELDSAT_URL` | `http://127.0.0.1:8001/mcp` | FieldSat MCP server; required at startup |
| `MARKET_URL` | `http://127.0.0.1:8002/mcp` | Market MCP server; optional (step 15) |
| `MARKET_CONNECT_TIMEOUT_S` | `5` | Longest one attempt to reach the market server may take |
| `DATABASE_URL` | empty | Postgres for farmer facts; empty keeps them in memory (step 16) |
| `CORS_ORIGINS` | `["http://localhost:3000"]` | Browser origins allowed to call the API |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | empty | Tracing, on when both are set (step 14) |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` | Langfuse host |
| `LANGFUSE_ENVIRONMENT` | `development` | Trace environment; compose sets `production` |
| `GUARDRAILS` | `true` | `false` switches every guardrail off, for a before/after comparison |
| `MODERATION`, `MODERATION_MODEL` | `true`, `omni-moderation-latest` | OpenAI input moderation |
| `MAX_DOSE_KG_PER_HA` | `150` | A fertiliser dose above this per application is withheld |
| `MAX_MODEL_CALLS`, `MAX_TOOL_CALLS` | `12`, `10` | Limits per chat turn |
| `DAILY_COST_LIMIT_USD` | `10` | Estimated OpenAI spend per UTC day; once reached, `/chat` answers with a polite refusal until the next day. `0` turns it off |
| `INPUT_PRICE_PER_MILLION_USD`, `OUTPUT_PRICE_PER_MILLION_USD` | `0.50`, `2.00` | Token prices used for that estimate; kept above the chat model's list price so it errs high |
| `MAX_CHATS_PER_HOUR` | `60` | Chat turns one `user_id` may start in a rolling hour. `0` turns it off |
| `JUDGE_MODEL` | `openai:gpt-6-luna` | The model that grades golden items in `evals/` |

Two variables are read outside `config.py`: `EVALS_NO_PINECONE=1` runs the evals without Pinecone, the
same as `--no-pinecone`, and `SSM_PREFIX` makes `deploy/ssm_env.py` load secrets from AWS SSM before starting (an
earlier Lambda deployment; unset on EC2, where it does nothing).

## Build log

Each step is one branch and one pull request, merged in class.

### Step 01 · The app skeleton

`src/agrivibe/config.py` reads every setting from `.env` with pydantic-settings. The two API keys
have no default, so the app refuses to start without them. `src/agrivibe/main.py` creates the
FastAPI app, allows the AgriVibe frontend's origin (CORS), and serves `GET /health`.
`src/agrivibe/dependencies.py` is where every shared object gets built. It holds one function so
far.

### Step 02 · The vector store

`src/agrivibe/db/vectorstore.py` connects to Pinecone and creates the index on first run with
1536 dimensions and the cosine metric, which match `text-embedding-3-small`. It also defines
`Category`, the three document classes every chunk is tagged with, and `search_chunks`,
the one search function the rest of the app uses.

### Step 03 · Indexing and search

`POST /documents` takes a PDF and a category. `KnowledgeService.index_pdf` reads it page by
page with pypdf, splits it with `RecursiveCharacterTextSplitter`, tags each chunk with
its source, page, category and an id, then upserts it to Pinecone.

The id is the file name plus a hash of the file's bytes, plus the chunk number, for example
`paddy-cultivation-guide-a29d87-2`. Uploading the same PDF twice overwrites the same
ids rather than adding duplicates.

`POST /search` runs retrieval with no chat model involved, so you can see exactly what
retrieval returns before an agent ever reads it. (Step 07 adds a reranking stage to it.)

Try it with the three synthetic PDFs in `samples/`:

```bash
curl -X POST localhost:8000/documents -F "file=@samples/paddy_cultivation_guide.pdf" -F "category=cultivation_guide"
curl -X POST localhost:8000/documents -F "file=@samples/fertiliser_subsidy_circular_2026.pdf" -F "category=policy"
curl -X POST localhost:8000/documents -F "file=@samples/minneriya_field_records_2026.pdf" -F "category=farm_record"
curl -X POST localhost:8000/search -H "Content-Type: application/json" -d '{"query": "subsidy claim deadline", "category": "policy"}'
```

On Windows, type `curl.exe` instead of `curl`, or use the `/docs` page.

### Step 04 · The RAG agent

`src/agrivibe/agents/fieldoracle/` is the agent layer. It has no idea HTTP exists.

- `tools.py`: `search_knowledge` is the retriever wrapped as a tool. Its docstring is the
  prompt that tells the model when to filter by category. It returns two things
  (`response_format="content_and_artifact"`): text for the model to read, and the raw
  documents, which ride along on the `ToolMessage` so the code can return the cited
  passages later.
- `schemas.py`: `CitedAnswer` is a list of `CitedSentence` (a sentence plus the ids of the
  passages that support it) and a `found` flag for questions the documents do not cover.
- `prompts.py`: search first, answer only from passages, cite every passage each sentence
  uses (one sentence can combine several), say so when nothing covers the question.
- `agent.py`: `create_agent(..., response_format=CitedAnswer)` joins them.

### Step 05 · The ask endpoint

`POST /ask` calls `AnswerService.ask`, which invokes the agent and builds the response.
`answer` is the sentences joined, each followed by the ids of the passages it cites:
`Sentence [id-1, id-2]`. `sentences` has the same content as a list, and `sources` holds
the full text of every cited passage, taken from what the search tool returned.

The agent has a checkpointer (`InMemorySaver`), so a conversation can go on for several
turns. Every response carries a `thread_id`. Send it back with the next question and the
agent sees the earlier turns; leave it out and a new thread starts. `sources` and
`searches` only cover the latest turn. Threads live in process memory, so they are lost
when the app restarts.

```bash
curl -X POST localhost:8000/ask -H "Content-Type: application/json" \
  -d '{"question": "When is the first top dressing due on the Minneriya field, and can the farmer still claim the subsidy?"}'

# a follow-up in the same conversation
curl -X POST localhost:8000/ask -H "Content-Type: application/json" \
  -d '{"question": "Where does the farmer apply?", "thread_id": "<thread_id from the first answer>"}'
```

Your output will differ in wording. The shape is fixed:

```json
{
  "question": "...",
  "thread_id": "3f1c9a52-...",
  "found": true,
  "answer": "The field was sown with Bg 300 on 2 October 2026. [minneriya-field-records-2026-41c1b4-0] ...",
  "sentences": [
    {"sentence": "The field was sown with Bg 300 on 2 October 2026.", "citations": ["minneriya-field-records-2026-41c1b4-0"]}
  ],
  "sources": [
    {"id": "minneriya-field-records-2026-41c1b4-0", "source": "minneriya_field_records_2026.pdf", "page": 1, "category": "farm_record", "text": "...", "rerank_score": 0.94}
  ],
  "searches": ["Minneriya field sowing date variety", "top dressing timing three-month variety", "fertiliser subsidy eligibility deadline"]
}
```

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | | `{"status": "ok"}` |
| POST | `/documents` | form: `file` (PDF), `category` | `IndexResponse` |
| POST | `/search` | `{"query", "category"?, "k"?, "rerank"?}` | `SearchResponse` |
| POST | `/ask` | `{"question", "thread_id"?}` | `AskResponse` |
| POST | `/chat` | `{"message", "user_id", "thread_id"?}` | `ChatResponse`, including `memory` and `memory_changes` (step 16) |
| POST | `/feedback` | `{"trace_id", "positive", "comment"?}` | 204, no body |
| GET | `/memory/{user_id}` | | `FarmerMemory`: `{"user_id", "facts"}`, `facts` is `null` when nothing is saved |
| DELETE | `/memory/{user_id}` | | `ForgetResponse`: `{"user_id", "deleted_facts", "deleted_threads"}` |

The request and response models are in `src/agrivibe/models/`, one module per router. That
package is the contract a frontend codes against.

## How the code is layered

```
src/agrivibe/
├── main.py            the FastAPI app: lifespan, middleware and routers
├── config.py          settings from .env
├── dependencies.py    builds each shared object once; tests swap them for fakes
├── models/            request and response bodies, one module per router
│   ├── knowledge.py   IndexResponse, SearchRequest, SearchResponse, Source
│   ├── ask.py         AskRequest, AskResponse
│   ├── chat.py        ChatRequest, ChatResponse
│   └── memory.py      FarmerMemory, ForgetResponse
├── api/               HTTP layer: routes only, no logic
│   ├── knowledge.py   POST /documents, POST /search
│   ├── ask.py         POST /ask
│   ├── chat.py        POST /chat
│   ├── feedback.py    POST /feedback
│   └── memory.py      GET and DELETE /memory/{user_id}
├── service/           one class per use case
│   ├── knowledge.py   read PDF, split, tag, upsert; search
│   ├── answering.py   invoke the RAG agent, format the cited answer, collect sources
│   ├── chatting.py    invoke the orchestrator, report the tools it called and the saved facts
│   └── memory.py      show and delete what is saved about a farmer
├── agents/            agent layer: knows nothing about HTTP
│   ├── fieldoracle/   the RAG agent: tool, prompt, output schema
│   ├── fieldsat.py    what the FieldSat agents share: FieldContext, FieldReport, FieldSatReport
│   ├── weather/       rain for one field, from FieldSat
│   ├── farm_context/  satellite field health for one field, from FieldSat
│   ├── market/        weekly rice prices, from the market MCP server
│   ├── advisory/      one recommendation from the other agents' findings
│   └── orchestrator/  talks to the farmer, calls the specialists as tools, owns central memory
├── core/              clients shared by every layer
│   ├── llm.py         the chat model
│   ├── reranker.py    the cross-encoder that re-scores search hits
│   ├── mcp.py         the FieldSat and market tools, loaded over MCP
│   └── store.py       the farmers' long-term store: Postgres, or in memory
└── db/                data access: where the indexed chunks live
    └── vectorstore.py Pinecone, the Category type, search_chunks (search, then rerank)
```

Calls only go down: `api → service → agents → core, db`. A route never touches Pinecone and
an agent never sees a request.

### Step 06 · Tests without keys

`tests/fakes.py` swaps Pinecone for an in-memory store and OpenAI for a
`ScriptedChatModel` that replies with a fixed list of messages, tool calls included. The
tests replace the real objects through `app.dependency_overrides`, so the real routes,
service layer and agent graph run with no network and no cost.

```bash
uv run pytest
```

### Step 07 · Two-stage retrieval

A vector search embeds the question and each chunk separately, then compares the two
vectors. That is fast, because every chunk was embedded once at upload time, but the
question and the chunk never meet, so a chunk that shares the topic can outrank the one
that holds the answer.

A **cross-encoder** reads the question and the chunk together, as one input, and outputs
one relevance score. It sees which words of the question the chunk actually answers, so it
ranks better. The price is that it has to run once per chunk for every question; nothing
can be computed ahead of time. Running it over the whole index would take far too long.

So retrieval now runs in two stages:

1. **Recall.** Pinecone returns the `RERANK_CANDIDATES` closest chunks (default 20).
2. **Precision.** The cross-encoder scores those 20 against the question and the best
   `SEARCH_K` (default 4) are kept, best first.

Both stages live in `search_chunks` (`src/agrivibe/db/vectorstore.py`), so `POST /search`
and the agent's `search_knowledge` tool share them. The cross-encoder itself is
`Reranker` in `src/agrivibe/core/reranker.py`, built once in `dependencies.py` and passed
to `KnowledgeService` and the agent. Each hit keeps its vector `score` and gains a
`rerank_score`; each source in an `/ask` answer carries its `rerank_score` too.

Pick the cross-encoder with `RERANKER` in `.env`:

| `RERANKER` | Model | Runs | Notes |
|---|---|---|---|
| `pinecone` (default) | `RERANK_MODEL`, default `bge-reranker-v2-m3` | Pinecone's servers | Reuses `PINECONE_API_KEY`, installs nothing. The Starter plan has a monthly rerank quota; if a rerank fails, the log says so and the vector order is kept. |
| `none` | | | The Step 06 behaviour: one vector search for `SEARCH_K` chunks. |

Every rerank logs its cost, so you can see what the second stage adds to each search:

```
INFO:     agrivibe.core.reranker: Reranked 20 chunks with pinecone in <n> ms
```

To compare the two orders, send the same query with `"rerank": false`:

```bash
curl -X POST localhost:8000/search -H "Content-Type: application/json" -d '{"query": "subsidy claim deadline"}'
curl -X POST localhost:8000/search -H "Content-Type: application/json" -d '{"query": "subsidy claim deadline", "rerank": false}'
```

Chunks are always identified by their record id, `<doc_id>-<n>`. The `chunk_id` in the
metadata is only the chunk's position in its PDF, so every PDF has a chunk 0; it is never
used to tell chunks apart or to cite them.

The tests swap the real cross-encoder for `FakeReranker` in `tests/fakes.py`, which scores
a chunk by how many words of the query it contains.

### Step 08 · FieldSat tools over MCP

The Weather and Farm Context agents read field evidence from FieldSat, the MCP server you
built in Level 6 Lesson 3. This app never imports FieldSat's code. `core/mcp.py` asks the
server for its tools with `MCPAdapter` (from `langchain[mcp]`) and gets back ordinary
LangChain tools, with the names, descriptions and argument schemas the server published.
`pick_tools` gives each agent only the tools it needs.

How to use the tools is the server's job, not ours: only the server knows when its tools
change. So no agent prompt here names a tool, the order to call them in, or an argument value.
`load_fieldsat` returns a `FieldSat` with the tools and the `instructions` the server sends
when a session starts (such as "Call list_fields to find a field ID"), and
`fieldsat.prompt(SYSTEM_PROMPT)` adds those instructions to the end of every FieldSat agent's
prompt. Our prompts keep only what is ours: what each agent reports, and how.

Asking for the tools is async, so it happens in the app's `lifespan` in `main.py`, once at
startup. FieldSat is required in the same way as the API keys: if the server cannot be
reached, the app refuses to start and tells you how to start it. With FieldSat running,
`uv run fastapi dev` prints:

```
FieldSat tools: list_fields, get_satellite_analysis, get_weather_context
```

FieldSat listens on port 8001 because this app uses 8000. If your server runs elsewhere, set
`FIELDSAT_URL` in `.env`.

### Step 09 · The Weather Agent

`agents/weather/` has the same shape as `agents/fieldoracle/`: a prompt and one build
function. `build_weather_agent` takes the chat model and the `FieldSat` from startup, keeps
one tool, `get_weather_context`, and ends its prompt with the server's instructions.

The agent answers with a `FieldReport` under `structured_response`, with three parts:

- `field_id`: the field it was asked about.
- `summary`: two to four sentences in the agent's own words.
- `data`: FieldSat's reply, exactly as the server sent it. `None` if the tool failed.

The model writes only the summary. It never picks the field and never copies a number,
so it cannot get either wrong. `agents/fieldsat.py` holds the pieces that make this work:

- `FieldContext(field_id)`: the field, passed with each run as runtime context:
  `ainvoke({"messages": [...]}, context=FieldContext("SL-PADDY-MINNERIYA"))`.
- `FieldSatReport`: middleware with two hooks. `awrap_tool_call` runs before every tool
  call and replaces the `field_id` the model wrote with the one from the context.
  `after_agent` runs once at the end and builds the `FieldReport` from the context, the
  agent's last message and FieldSat's last reply.

```json
{
  "field_id": "SL-PADDY-MINNERIYA",
  "summary": "112 mm of rain fell on 5 of the last 7 days, 38 mm of it in the last 48 hours. Another 46 mm is forecast for the next 48 hours, so heavy rain is expected.",
  "data": {
    "rainfall_last_7_days_mm": 112.0,
    "rainy_days_last_7_days": 5,
    "rainfall_last_48_hours_mm": 38.0,
    "rainfall_forecast_next_48_hours_mm": 46.0,
    "average_humidity_last_7_days": 88.0,
    "heavy_rain_recent": true,
    "heavy_rain_expected": true
  }
}
```

MCP tools are async, so the agent is run with `ainvoke`. Try it before any endpoint uses it:

```bash
uv run python scripts/try_agent.py weather SL-PADDY-MINNERIYA "How much rain has the field had this week?"
```

The script prints each tool call the agent made, what FieldSat answered, and the report as
JSON.

### Step 10 · The Farm Context Agent

`agents/farm_context/` repeats the pattern with `get_satellite_analysis`, and the same
`FieldSatReport` middleware. Its prompt asks for the last 14 days against the 14 before
unless the request names another period, puts an unreliable reading first, and forbids naming a cause: NDVI says
the crop got less green, not why. Its `data` is FieldSat's satellite analysis: NDVI now and
before, the change and its `trend`, `field_uniformity`, `valid_observations`, cloud cover and
`data_quality`.

```bash
uv run python scripts/try_agent.py farm_context SL-PADDY-MINNERIYA "Is the field greener than two weeks ago?"
```

Two agents, one tool each, from the same server. Neither knows the other exists. Finding
the field from a place name such as Minneriya is the orchestrator's job, in step 11.

### Step 11 · The orchestrator

The farmer talks to one agent, the orchestrator, in `agents/orchestrator/`. It never measures
or looks anything up itself. It decides which specialists a question needs and calls them as
tools. This is LangChain's subagents pattern, also called a supervisor:
<https://docs.langchain.com/oss/python/langchain/multi-agent/subagents>.

- `tools.py`: each specialist wrapped as a tool: `ask_weather_agent`,
  `ask_farm_context_agent` and `ask_knowledge_agent`. The docstring is what the orchestrator
  reads when it chooses, so it says what the specialist does and when to use it. Inside, the
  tool runs the specialist on the orchestrator's task and reads its structured answer
  (`FieldReport` or `CitedAnswer`) into a finding with two parts: a `summary` to read and
  the `data` it is based on. The orchestrator reads the summary followed
  by the data as JSON, so it sees the exact numbers. FieldOracle's summary keeps the passage
  ids in brackets. If a specialist raises, the finding is a short failure note with empty
  data, so one broken specialist does not end the chat.
- `prompts.py`: the routing rules from the architecture diagram. Specialists that do not
  depend on each other are called in the same turn, and LangChain runs them in parallel.

  | Question | Specialists |
  |---|---|
  | Knowledge: "What is the urea rate for Bg 352?" | knowledge |
  | Field state: "Is my Minneriya field stressed?" | farm context and weather |
  | Decision: "Should I spray this week?" | all three |

- `agent.py`: `build_orchestrator` gives the orchestrator `list_fields`, to find the
  farmer's field, plus the three specialist tools and a checkpointer. Like the specialists,
  its prompt ends with FieldSat's instructions, which say how to find a field ID.

Only the orchestrator has a checkpointer, so only it remembers the conversation. Each
specialist starts with an empty message list on every call and sees only the task it was
given. That keeps each specialist's context small, and it is why a task must name the field.

`build_chat_service` in `dependencies.py` builds every agent once, in the lifespan, with one
shared chat model. FieldOracle is built a second time without a checkpointer for the
orchestrator; `/ask` keeps its own. Both search the same way: vector search, then the
step 07 reranker.

`POST /chat` is async because the MCP tools are:

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "Is my Minneriya paddy field stressed?"}'
```

```json
{
  "message": "Is my Minneriya paddy field stressed?",
  "thread_id": "8a1d0c3e-...",
  "answer": "Your field is less green than two weeks ago: NDVI fell 15.2% ...",
  "tools_called": ["list_fields", "ask_farm_context_agent", "ask_weather_agent"]
}
```

Send `thread_id` back to continue the conversation. `tools_called` lists the orchestrator's
own calls; the MCP calls a specialist made stay inside that specialist's run.

### Step 12 · Central memory

The diagram's central memory lives in `agents/orchestrator/memory.py`. Not every agent shares
everything: each kind of memory has one owner and one lifetime.

| Memory | Holds | Lives for | Written by | Read by |
|---|---|---|---|---|
| Context, `FarmerContext` | `user_id` | one run | the service | tools and middleware |
| `messages` | the chat with the farmer | the thread | the orchestrator | the orchestrator only |
| `requirements` | field, crop, problem, time frame | the thread | `save_requirements` | the specialist tools |
| `findings` | each specialist's `summary` and `data` | one message | the specialist tools | the API response (and the Advisory Agent in step 13) |
| Store, `("farmers", user_id)` | the farmer's field | across threads | `save_requirements` | `remember_the_farm` |

How it is wired:

- `AgriVibeState` extends `AgentState` with `requirements` and `findings`, and
  `build_orchestrator` passes `state_schema=AgriVibeState`, `context_schema=FarmerContext`
  and a `store` to `create_agent`.
- A tool that needs memory takes `runtime: ToolRuntime[FarmerContext, AgriVibeState]`. The
  model never sees that argument; LangChain fills it in with `runtime.state`,
  `runtime.context`, `runtime.store` and `runtime.tool_call_id`.
- A tool that changes state returns `Command(update=...)`, and the update must include the
  `ToolMessage` the model will read as the tool's result.
- `findings` has a reducer, `merge_findings`. The Farm Context and Weather agents run in
  parallel and finish in the same step; without a reducer LangGraph refuses two writes to one
  key in one step. An empty dict clears the findings, and the service sends one with every
  message, so evidence never carries over from the previous question.
- The specialists still get no messages. `brief` puts the saved requirements above the task,
  so a specialist knows the field without reading the chat. The Weather and Farm Context
  agents also get the saved `field_id` as `FieldContext` (step 09), so FieldSat is always
  asked about that field. With no saved field, their tools return a note instead of running.
- `remember_the_farm` is `@dynamic_prompt` middleware. Before each model call it looks up
  this `user_id` in the store and adds the farmer's saved field to the system prompt, so a
  new conversation already knows it.

`POST /chat` now needs a `user_id` and returns what memory holds:

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "Is my Minneriya paddy field stressed?", "user_id": "farmer-001"}'
```

```json
{
  "message": "Is my Minneriya paddy field stressed?",
  "user_id": "farmer-001",
  "thread_id": "8a1d0c3e-...",
  "answer": "Your field is less green than two weeks ago ...",
  "tools_called": ["list_fields", "save_requirements", "ask_farm_context_agent", "ask_weather_agent"],
  "requirements": {"field_id": "SL-PADDY-MINNERIYA", "crop": "paddy", "problem": "field stress", "timeframe": "now"},
  "findings": {
    "farm_context": {
      "summary": "NDVI fell 15.2% over 14 days, from 0.66 to 0.56, and the field is uneven ...",
      "data": {"field_id": "SL-PADDY-MINNERIYA", "trend": "significant_decline", "ndvi_change_percentage": -15.2, "data_quality": "good", "...": "..."}
    },
    "weather": {
      "summary": "112 mm of rain fell on 5 of the last 7 days ...",
      "data": {"rainfall_last_7_days_mm": 112.0, "heavy_rain_expected": true, "...": "..."}
    }
  }
}
```

Then leave out `thread_id` and ask "Has it rained on my field?" as the same `user_id`. The
new conversation uses the saved field without asking.

`InMemorySaver` and `InMemoryStore` forget everything when the app restarts. A production
app would use database-backed versions, take `user_id` from the login, and check that a
`thread_id` belongs to that user.

### Step 13 · The Advisory Agent

`agents/advisory/` is the last box in the diagram. It has no tools: everything it may use
arrives in its message. `ask_advisory_agent` builds that message from central memory: the
saved requirements, the decision, and every finding the other specialists wrote for this
question. The agent answers with a recommendation (go ahead,
wait, or do not) and one reason per line, each tagged with where it came from.

The tool is `return_direct=True`. When the orchestrator calls it, the run ends and the
Advisory Agent's answer is the reply, word for word, as in the diagram where the grounded
answer goes from the Advisory Agent to the farmer. That only works if the orchestrator calls
it last and on its own, after the evidence is in, which is what its prompt and the tool's
docstring tell it.

A decision now runs through every agent:

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "Should I spray fungicide on my Minneriya field this week?", "user_id": "farmer-001"}'
```

```json
{
  "tools_called": [
    "list_fields", "save_requirements",
    "ask_farm_context_agent", "ask_weather_agent", "ask_knowledge_agent",
    "ask_advisory_agent"
  ],
  "answer": "Wait. 46 mm of heavy rain is expected in the next 48 hours (weather) ...",
  "findings": {
    "farm_context": {"summary": "...", "data": {"...": "..."}},
    "weather": {"summary": "...", "data": {"...": "..."}},
    "knowledge": {"summary": "... [paddy-cultivation-guide-a29d87-3]", "data": {"found": true, "citations": ["paddy-cultivation-guide-a29d87-3"]}}
  }
}
```

With the FieldSat demo server, try the verification fields too. On `SL-PADDY-WEATHER-FAIL`
the Weather Agent reports that its data is missing and the Advisory Agent says what to check.
On `SL-PADDY-POOR` the satellite reading is flagged as unreliable.

### Step 14 · Tracing with Langfuse

A chat turn now runs many models: the orchestrator, then one or more specialists, each with
its own tool calls. The response shows only the orchestrator's tools. To see everything a
turn did, with each prompt, reply, tool call, time taken and token count, the app sends
every run to Langfuse.

It follows Langfuse's LangChain guide:
<https://langfuse.com/integrations/frameworks/langchain>. You create one `CallbackHandler` and
pass it in the run's config. LangChain gives the callbacks to everything that runs inside
that run, including the specialists the orchestrator's tools invoke, so one chat turn becomes
one trace with each specialist nested under its tool.

- `core/tracing.py`: `create_tracer` builds the handler, or returns None when the keys are
  not set, so tracing is optional and the tests never need it. `run_config` builds the
  run's config. It names the trace (`chat` or `ask`), sets the `thread_id` as the Langfuse
  session, so all turns of one conversation are grouped, and sets the farmer's `user_id` as
  the trace's user.
- `ChatService` and `AnswerService` take the tracer and use `run_config` for every run.
  `get_tracer` in `dependencies.py` builds it once.

To turn it on, create a project at <https://cloud.langfuse.com> (the free plan is enough),
then add its keys to `.env`:

```bash
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
# LANGFUSE_BASE_URL=https://us.cloud.langfuse.com   # for a project in the US region
```

Send a `POST /chat` and open the trace in Langfuse's Tracing page. The Sessions page shows
each conversation, turn by turn.

### Step 15 · The Market Agent

Farmers ask whether to sell now or wait, and no agent could see a price. Prices now come from a fifth
specialist backed by its own MCP server, `market-mcp` (in `../market-mcp`). Its data is two small CSV
files of made-up weekly prices for Nadu and Samba over six weeks, plus the guaranteed price, and every
reply says so (`"source": "made-up data"`).

- `core/mcp.py`: `load_mcp` is the generic loader that FieldSat and the market share. `MarketTools`
  holds the market's tools and instructions. Unlike FieldSat, the market server is optional:
  `ensure()` tries to load the tools, returns False instead of raising, and tries again on the next
  call, so the tools appear once the server is back. One attempt may take at most
  `MARKET_CONNECT_TIMEOUT_S` seconds.
- `agents/market/`: the Market Agent gets both server tools (`get_market_price`,
  `get_guaranteed_price`) and the server's instructions. `MarketReportMiddleware` builds a
  `MarketReport` after the run. The model writes the `summary`; `data` is every successful tool reply
  merged by code, with keys prefixed by variety (`nadu_market_price_lkr_per_kg`,
  `samba_guaranteed_price_lkr_per_kg`, `nadu_recent_weeks`).
- `agents/orchestrator/tools.py`: `make_market_tool` builds `ask_market_agent`. Each call runs
  `market.ensure()`, builds the agent the first time the tools load, and saves `findings["market"]`.
  If the server can't be reached, or goes away mid-call, the finding is
  "Market price information is unavailable right now (...)" with empty `data`, and `tool_error` is
  recorded.
- Routing (`agents/orchestrator/prompts.py`): a price question calls `ask_market_agent` only, with no
  saved field needed. A selling question calls `ask_market_agent` and `ask_weather_agent` together, then
  `ask_advisory_agent`. Nothing else calls the market. The Advisory prompt gains a rule for selling
  decisions: compare this week's price with the trend and the guaranteed price, think about rain for
  harvesting and drying, and advise per type when both were priced.
- `list_fields` is wrapped with `fail_soft`, so if FieldSat goes away after startup the orchestrator
  reads "FieldSat is unavailable, so the field list can't be checked right now." instead of the turn
  failing with a 500.

Start the market server in another terminal (from `../market-mcp`):

```bash
uv run market-mcp --transport http --port 8002
```

With it up, `uv run fastapi dev` also prints:

```
Market tools: get_market_price, get_guaranteed_price
```

Without it, the app logs a warning and starts anyway. Then:

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "What was the price of Nadu rice last week?", "user_id": "farmer-001"}'
```

`tools_called` is `["ask_market_agent"]` and `findings.market.data` holds the price, the week-start
date, the market (`Dambulla (made-up)`) and the six recent weeks.

### Step 16 · Persistent farmer memory

Step 12 kept the farmer's field in an `InMemoryStore`, so a restart forgot everyone, and
`save_requirements` could save a guess as a fact. Now facts are saved only when the farmer states them,
they live in Postgres, they can be corrected, and they can be deleted.

- `core/store.py`: `open_store(DATABASE_URL)` opens LangGraph's `AsyncPostgresStore` with a small
  connection pool and creates its tables on first use. If Postgres is set but can't be reached, the app
  refuses to start. With `DATABASE_URL` empty it uses an `InMemoryStore` and logs that facts won't
  survive a restart. `main.py` opens it in the lifespan and closes it on shutdown.
- `agents/orchestrator/memory.py`: facts live under `("farmers", user_id)`, key `facts`:
  `field_id`, `variety`, `sowing_date`, `updated_at`. `normalise_variety` writes `bg300` and `BG-300` as
  `Bg 300`. `parse_sowing_date` takes `YYYY-MM-DD`, or `MM-DD` as the most recent such date, and rejects
  impossible or future dates. `merge_facts` lists every change; a new field clears the old field's
  variety and sowing date unless they are given again.
- `save_farmer_facts` (`agents/orchestrator/tools.py`) is the only tool that writes facts. Its
  docstring says to call it only with facts the farmer stated, never a guess or a hedge.
  `save_requirements` no longer writes to the store.
- `remember_the_farm` is now an async `@dynamic_prompt`. It reads the facts before each model call
  and tells the orchestrator they are the farmer's own statements, which take precedence over farm
  records.
- `service/chatting.py`: `/chat` returns `memory` (the facts after this turn) and `memory_changes`
  (what this turn changed). Each conversation is indexed under `("farmers", user_id, "threads")`, and the
  checkpointer key is `user_id:thread_id`, so one farmer can't continue another farmer's conversation by
  sending its thread id. That is also why `user_id` allows only letters, digits, `-` and `_`.
- `service/memory.py` and `api/memory.py`: `GET /memory/{user_id}` shows the facts.
  `DELETE /memory/{user_id}` deletes the facts and every indexed conversation of that farmer, and is
  safe to repeat. Both return 503 if the store is down.
- If the store fails after startup, a chat turn still answers without saved facts and records the
  guardrail event `memory_unavailable`.

Conversations themselves stay in `InMemorySaver`, so a restart starts every conversation fresh; only the
facts persist. That is also why the app still runs with one worker.

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "I grow BG 300 on my Minneriya field, sown on 10 October.", "user_id": "farmer-101"}'
```

Abridged; the wording and the exact tools called can vary:

```json
{
  "tools_called": ["list_fields", "save_farmer_facts"],
  "memory": {"field_id": "SL-PADDY-MINNERIYA", "variety": "Bg 300", "sowing_date": "2026-10-10", "updated_at": "..."},
  "memory_changes": ["field_id: set to SL-PADDY-MINNERIYA", "variety: set to Bg 300", "sowing_date: set to 2026-10-10"],
  "...": "..."
}
```

```bash
curl localhost:8000/memory/farmer-101
curl -X DELETE localhost:8000/memory/farmer-101
```

`scripts/chat.py` does the same from the command line, and inside the compose stack:

```bash
uv run python scripts/chat.py --user farmer-101 "When is my top dressing due?"
uv run python scripts/chat.py --user farmer-101 --show
uv run python scripts/chat.py --user farmer-101 --forget
docker compose exec backend python scripts/chat.py --user farmer-101 --show
```

### Step 17 · Spending limits

The deployed frontend has no login, so `src/agrivibe/core/spending.py` puts two limits in front of
`POST /chat`. A callback on every model call, the specialists' included, adds the call's estimated cost
(its reported tokens at `INPUT_PRICE_PER_MILLION_USD` and `OUTPUT_PRICE_PER_MILLION_USD`) to the day's
total. Once that reaches `DAILY_COST_LIMIT_USD`, `/chat` replies with a short refusal until midnight UTC,
without calling the model. Separately, one `user_id` may start at most `MAX_CHATS_PER_HOUR` turns in a
rolling hour. A refused turn returns HTTP 200 with the reason in `guardrails` (`daily_cost_limit` or
`rate_limit`), so the frontend shows it like any other answer.

The counts are kept in memory. That is enough for one backend worker; a restart resets the day's total.
Embedding and moderation calls are not counted; they cost a small fraction of the chat calls.

## Using it from the AgriVibe frontend

The AgriVibe Lite frontend (Next.js) keeps all its knowledge in four Markdown files
pasted into one agent's prompt. FieldOracle replaces that with retrieval:

- Its Crop Knowledge agent calls `POST /ask` (or `POST /search`) instead of reading
  `KNOWLEDGE_BASE`.
- `answer` can be shown as is. For citation chips, render `sentences` instead: one chip
  per id in `citations`.
- Keep `thread_id` per chat and send it with each follow-up.
- `sources` render as an evidence panel: file, page, passage.
- `searches` render as live tool chips, the same way satellite and weather calls show today.
- Add the frontend's URL to `CORS_ORIGINS` if the browser calls FieldOracle directly.

For the multi-agent chat, call `POST /chat` instead:

- Send the signed-in farmer's id as `user_id`, and keep `thread_id` per chat.
- `tools_called` render as live chips: one per specialist the orchestrator asked.
- `findings` render as the evidence panel, one card per specialist: the `summary` as text,
  and `data` for the numbers and badges (rain in mm, NDVI change, data quality).
