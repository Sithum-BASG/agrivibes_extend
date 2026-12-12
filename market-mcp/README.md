# Market MCP (server)

Weekly paddy prices for AgriVibe, served over MCP with [FastMCP](https://gofastmcp.com).

**MADE-UP DATA for the AgriVibe assignment. Not real market prices.**

The numbers live in two small CSV files under `src/market_mcp/data/`. They cover two
varieties (Nadu and Samba), a market labelled `Dambulla (made-up)`, and the last six
weeks. Every tool answer carries `"source": "made-up data"`. Any other variety is an error.

## Tools

| Name | Arguments | What it gives |
|---|---|---|
| `get_market_price` | `variety`, `week` (default `this_week`) | Weekly average market price in LKR/kg, plus the last six weekly prices, oldest first |
| `get_guaranteed_price` | `variety` | The government guaranteed price in LKR/kg and its season (`2026/27 Maha`) |

`week` accepts `this_week`, `last_week`, `N_weeks_ago` (N from 0 to 5), natural forms
such as "last week" or "2 weeks ago", or a date inside the last six weeks. Weeks start
on Monday.

## Run

```bash
uv sync
uv run market-mcp                              # stdio
uv run market-mcp --transport http --port 8002 # http://127.0.0.1:8002/mcp
uv run uvicorn market_mcp.asgi:app --port 8002 # the same app the Docker image runs
```

With stdio, stdout is the protocol channel, so logs go to stderr.

In Docker Compose the service is `market-mcp`, listening on port 8002 inside the compose
network: `http://market-mcp:8002/mcp`. It publishes no port on the host.

## Test

```bash
uv run pytest
uvx ruff check src tests
uv run mypy
```

The tests pin the clock to Wednesday 2026-12-16, so `this_week` is `2026-12-14`.
