# AgriVibe

An advisory app for paddy farmers in Sri Lanka. The farmer chats with an orchestrator agent that calls
specialists: weather and satellite evidence from FieldSat, cited answers from cultivation guides and
farm records, weekly rice prices from a market server, and an Advisory Agent that turns the evidence
into one recommendation. Facts the farmer states about their farm are saved in Postgres.

## Demo

A 5 to 8 minute walkthrough of the deployed system: both extension cases, the market server failing and
recovering, and a Langfuse trace. [Watch the demo video](https://drive.google.com/file/d/1NnK-dKIcUZueyLbbibFRq54BfNU5LRfM/view?usp=sharing)
(Google Drive).

## Services

`compose.yaml` runs five services:

| Service | What it is | Port | Published |
|---|---|---|---|
| `frontend` | Gradio chat page (`frontend/`) | 7860 | Yes (`FRONTEND_PORT`, default 7860) |
| `backend` | FastAPI app with the orchestrator and five specialists (`backend/`) | 8000 | No |
| `fieldsat` | FieldSat MCP server: Sentinel-2 NDVI and weather per field (`fieldsat/`) | 8001 | No |
| `market-mcp` | Market MCP server: made-up weekly paddy prices (`market-mcp/`) | 8002 | No |
| `postgres` | Postgres 17, holds farmer facts in the `pgdata` volume | 5432 | No |

Only the frontend is reachable from outside the Compose network. The backend loads FieldSat at startup
and refuses to start without it; the market server is optional and retried when a price question needs
it. See [docs/architecture.md](docs/architecture.md) for the diagram.

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose v2
- OpenAI and Pinecone API keys
- Copernicus Data Space OAuth client credentials (for live FieldSat data)
- A Langfuse project (optional, for traces)

## Environment variables

Compose reads the root `.env`, which you copy from `.env.example`. Each service folder also has its own
`.env.example` for running that service by itself.

| Variable | Default | Read by | Notes |
|---|---|---|---|
| `OPENAI_API_KEY` | none (required) | backend | Chat models, embeddings, moderation |
| `PINECONE_API_KEY` | none (required) | backend | Knowledge search and reranking |
| `COPERNICUS_CLIENT_ID`, `COPERNICUS_CLIENT_SECRET` | none | fieldsat | Required for live data; not needed with `fieldsat --demo` |
| `MARKET_URL` | `http://127.0.0.1:8002/mcp` | backend | Compose sets `http://market-mcp:8002/mcp` |
| `MARKET_CONNECT_TIMEOUT_S` | `5` | backend | Maximum time for one attempt to reach the market server |
| `FIELDSAT_URL` | `http://127.0.0.1:8001/mcp` | backend | Compose sets `http://fieldsat:8001/mcp` |
| `DATABASE_URL` | empty | backend | Postgres URL for farmer facts. Empty keeps facts in memory (lost on restart). Compose builds it from the three `POSTGRES_` values |
| `POSTGRES_USER` | `agrivibe` (in `.env.example`) | postgres, compose | Database user |
| `POSTGRES_PASSWORD` | none (required by compose) | postgres, compose | Letters and digits only, for example `openssl rand -hex 24` |
| `POSTGRES_DB` | `agrivibe` (in `.env.example`) | postgres, compose | Database name |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | empty | backend | Tracing is off unless both are set |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` | backend | Your Langfuse region |
| `LANGFUSE_ENVIRONMENT` | `development` | backend | Compose sets `production` |
| `CHAT_MODEL`, `JUDGE_MODEL` | `openai:gpt-6-luna` | backend | The agents' model and the eval judge |
| `DAILY_COST_LIMIT_USD` | `10` | backend | Estimated OpenAI spend per UTC day; `/chat` politely refuses once it is reached. `0` turns it off |
| `MAX_CHATS_PER_HOUR` | `60` | backend | How many chat turns one `user_id` may start in a rolling hour. `0` turns it off |
| `INPUT_PRICE_PER_MILLION_USD`, `OUTPUT_PRICE_PER_MILLION_USD` | `0.50`, `2.00` | backend | Token prices for the spend estimate |
| `MODERATION` | `true` | backend | `false` skips OpenAI input moderation |
| `FRONTEND_PORT` | `7860` | compose | Host port for the frontend |
| `AGRIVIBE_API` | `http://127.0.0.1:8000` | frontend | Compose sets `http://backend:8000` |
| `AGRIVIBE_BACKEND_MODE` | `fullstack` | frontend | Compose sets `lesson2`: the frontend sends a fixed `user_id` with every chat |
| `AGRIVIBE_LESSON2_USER_ID` | `farmer-001` | frontend | The `user_id` sent in `lesson2` mode |
| `AGRIVIBE_TIMEOUT` | `180` | frontend | Seconds to wait for one chat turn |

The backend's other settings (models, Pinecone index, retrieval, guardrails, call limits, judge model)
are listed in [backend/README.md](backend/README.md#settings). The frontend's display settings
(`FARMER_ID`, `FARMER_NAME`) are in [frontend/README.md](frontend/README.md), and FieldSat's
`STEMLINK_MCP_DEMO` in [fieldsat/README.md](fieldsat/README.md).

Never commit a `.env` file. Every service's `.dockerignore` keeps it out of the images.

## Run with Docker Compose

```bash
cp .env.example .env      # fill in the keys and a POSTGRES_PASSWORD
docker compose up -d --build
docker compose ps         # five services, all Up
```

The app runs at http://localhost:7860.

## Run locally (one terminal per service)

1. **Postgres (optional).** Without it, leave `DATABASE_URL` empty and facts stay in memory. The
   compose `postgres` service publishes no port, so for a local backend run a separate container:

   ```bash
   docker run -d --name agrivibe-pg -p 5432:5432 \
     -e POSTGRES_USER=agrivibe -e POSTGRES_PASSWORD=<password> -e POSTGRES_DB=agrivibe postgres:17-alpine
   ```

   Then set `DATABASE_URL=postgresql://agrivibe:<password>@127.0.0.1:5432/agrivibe` in `backend/.env`.

2. **FieldSat** (add `--demo` to use fixtures instead of live Copernicus data):

   ```bash
   cd fieldsat && uv sync && cp .env.example .env
   uv run fieldsat --transport http --port 8001
   ```

3. **Market server** (optional; the backend starts without it):

   ```bash
   cd market-mcp && uv sync
   uv run market-mcp --transport http --port 8002
   ```

4. **Backend:**

   ```bash
   cd backend && uv sync && cp .env.example .env
   uv run fastapi dev
   ```

   The startup log lists `FieldSat tools:` and, if the market server is up, `Market tools:`.

5. **Frontend:**

   ```bash
   cd frontend && uv sync && cp .env.example .env
   AGRIVIBE_BACKEND_MODE=lesson2 uv run python app.py
   ```

To talk to the backend as a specific farmer, or to see and delete what is saved about them:

```bash
cd backend
uv run python scripts/chat.py --user farmer-101 "I grow BG 300 on my Minneriya field, sown on 10 October."
uv run python scripts/chat.py --user farmer-101 --show
uv run python scripts/chat.py --user farmer-101 --forget
```

## Tests

There are four suites, and none of them needs keys or network access:

```bash
cd backend && uv run pytest
cd frontend && uv run pytest
cd fieldsat && uv run pytest
cd market-mcp && uv run pytest
```

The backend's golden-set evaluation calls the real chat model, so it needs `OPENAI_API_KEY` and spends
credit. CI runs it on every pull request that changes the agent:

```bash
cd backend
uv run python -m evals.run_evals --set smoke --no-langfuse --no-pinecone
uv run python -m evals.gate
```

## Documentation

[docs/README.md](docs/README.md) links to the architecture, the deployment guide, the extension design note
and the evaluation results.
