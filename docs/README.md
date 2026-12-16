# AgriVibe documentation

| Document | What it covers |
|---|---|
| [architecture.md](architecture.md) | The five services, the agents inside the backend, and which parts are public |
| [deployment.md](deployment.md) | Deploying the full stack on one VM (the live deployment is on Azure; the step-by-step guide is written for AWS EC2 with an Azure mapping), from an empty account to a working URL, plus updates, failure behaviour and teardown |
| [extension.md](extension.md) | The two extension cases (Market Agent, persistent farmer memory): design, where they plug in, alternatives, trade-offs and limitations |
| [demo-script.md](demo-script.md) | The recorded demo, beat by beat, with the exact commands |
| [evaluation.md](evaluation.md) | Test and golden-set results, the manual evaluation table, and what changed because of them |

Setup, environment variables and test commands are in the [root README](../README.md). Each service has
its own README: [backend](../backend/README.md), [frontend](../frontend/README.md),
[fieldsat](../fieldsat/README.md) and [market-mcp](../market-mcp/README.md).
