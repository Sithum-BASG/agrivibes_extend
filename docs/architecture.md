# AgriVibe architecture

AgriVibe runs as five Docker Compose services on one virtual server: an EC2 instance in the deployment
guide, and an Azure VM for the live deployment (see [deployment.md](deployment.md#where-it-is-deployed)). Only the Gradio frontend is published
to the internet. Everything else talks over the private Compose network or calls out to cloud APIs.

```mermaid
flowchart LR
    farmer(["Farmer<br/>web browser"])

    subgraph ec2["Virtual server (EC2 or Azure VM)"]
        subgraph public["Published port"]
            frontend["frontend<br/>Gradio :7860"]
        end

        subgraph net["Compose network (private)"]

            subgraph backend["backend: FastAPI :8000"]
                limits["Spending limits<br/>daily cap, hourly per farmer"]
                orchestrator["Orchestrator"]
                memory[("Central memory<br/>requirements, findings")]
                weather["Weather Agent"]
                farmctx["Farm Context Agent"]
                knowledge["Knowledge Agent"]
                market["Market Agent"]
                advisory["Advisory Agent"]
            end

            fieldsat["fieldsat<br/>MCP server :8001"]
            marketmcp["market-mcp<br/>MCP server :8002<br/>made-up price CSVs"]
            postgres[("postgres :5432<br/>farmer facts<br/>volume pgdata")]
        end
    end

    subgraph cloud["Cloud services"]
        openai["OpenAI API<br/>models, embeddings, moderation"]
        pinecone[("Pinecone index<br/>guides, policies, farm records")]
        copernicus["Copernicus Data Space<br/>Sentinel-2 NDVI"]
        openmeteo["Open-Meteo<br/>rain history and forecast"]
        langfuse["Langfuse<br/>traces, environment production"]
    end

    farmer -- "HTTP :7860 (public)" --> frontend
    frontend -- "HTTP /chat, /feedback" --> limits
    limits --> orchestrator

    orchestrator --> weather
    orchestrator --> farmctx
    orchestrator --> knowledge
    orchestrator --> market
    orchestrator --> advisory
    weather -. "findings" .-> memory
    farmctx -. "findings" .-> memory
    knowledge -. "findings" .-> memory
    market -. "findings" .-> memory
    memory -. "evidence" .-> advisory

    orchestrator -- "list_fields (MCP)" --> fieldsat
    weather -- "MCP" --> fieldsat
    farmctx -- "MCP" --> fieldsat
    market -- "MCP" --> marketmcp
    orchestrator -- "read and save facts" --> postgres
    knowledge -- "search" --> pinecone

    fieldsat --> copernicus
    fieldsat --> openmeteo
    backend -- "LLM calls" --> openai
    backend -- "traces" --> langfuse
```

## Legend

| Shape or line | Meaning |
|---|---|
| Rectangle | A service or an agent |
| Cylinder | Stored data |
| "Published port" box | The frontend, the only service with a `ports:` entry in `compose.yaml`. It also joins the Compose network to reach the backend. |
| "Compose network (private)" box | Reachable only from other containers. These services have no published ports. |
| `HTTP :7860 (public)` | The only port open to the internet (EC2 security group or Azure NSG, and the compose `ports:` entry) |
| Solid arrow | A call: HTTP, MCP over HTTP, SQL or an external API |
| Dotted arrow | Data passed through the backend's central memory (the graph state of one chat turn) |

Central memory holds the current turn's requirements (field, crop, problem, time frame) and each
specialist's finding. It lives in the backend process. Farmer facts (field, variety, sowing date) are
separate: they are stored in Postgres and survive restarts.

## One sell-or-wait turn

A farmer opens `http://<elastic-ip>:7860` and asks "Should I sell my harvest now or wait two weeks? My
field is Minneriya." Gradio posts the message to the backend's `POST /chat` at `http://backend:8000` on
the Compose network. The backend runs the input guardrails, loads the farmer's saved facts from Postgres
into the orchestrator's prompt, and starts the orchestrator. The orchestrator finds the Minneriya field
with FieldSat's `list_fields`, saves the requirements to central memory, and then calls
`ask_market_agent` and `ask_weather_agent` in the same step, so they run in parallel. The Market Agent
calls `get_market_price` and `get_guaranteed_price` on market-mcp (weekly made-up prices for Nadu and
Samba) and writes a `market` finding. The Weather Agent calls FieldSat, which reads Open-Meteo, and
writes a `weather` finding. The orchestrator then calls `ask_advisory_agent` on its own. It reads both
findings from central memory and writes the recommendation, which goes straight back to the farmer. The
`/chat` response carries the answer, the tools called, the findings and the farmer's saved facts.
Gradio shows the answer, and the whole turn, with each specialist nested under it, appears as one trace
in Langfuse under the `production` environment. If market-mcp is down, the market finding is empty, a
`tool_error` is recorded, and the answer says prices are unavailable instead of giving a number.
