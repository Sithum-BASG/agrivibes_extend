# Deploying AgriVibe on AWS EC2

This guide walks through deploying the full AgriVibe stack (frontend, backend, FieldSat, market-mcp and
Postgres) on one EC2 instance with Docker Compose. It assumes you are doing this for the first time and
takes you from an empty AWS account to a working URL.

When you finish, the Gradio app is at `http://<elastic-ip>:7860`, and nothing else is reachable from the
internet except SSH from your own IP.

## Where it is deployed

The live deployment runs on an **Azure VM**, not EC2. We could not activate the AWS account in time: the
sign-up verification never completed. The stack, the Compose file and every step from
[Secrets](#secrets) onwards are the same; only the cloud console steps differ.

| Setting | Value |
|---|---|
| URL | http://48.198.73.164:7860 |
| Region | Southeast Asia |
| Size | `Standard_D2s_v5` (2 vCPU, 8 GB) |
| Image | Ubuntu Server 24.04 LTS |
| Network security group | Inbound 7860 from anywhere; 22 from the operator's IP only. Nothing else, so the backend (8000) is not reachable from outside |

How the AWS steps in this guide map to Azure:

| AWS step in this guide | Azure equivalent |
|---|---|
| [Key pair](#key-pair) | An SSH key pair created at VM creation (Authentication type: SSH public key). Download the `.pem` when offered |
| [Security group](#security-group) | A network security group (NSG) on the VM's network interface, with the same two inbound rules |
| [Elastic IP](#elastic-ip) | A public IP address resource with assignment set to **Static** |
| User `ubuntu` (`ssh ... ubuntu@<eip>`, `usermod -aG docker ubuntu`) | `azureuser` |
| [Deploy key](#deploy-key) and [Clone](#clone) | No deploy key. The code is copied from a local checkout over SSH (below) |
| [Update](#update) with `git pull` | Copy the code again the same way, then `docker compose up -d --build` |
| [Teardown](#teardown) | Delete the resource group, which removes the VM, disk, NSG and public IP together |
| [AWS Budget](#cost-control) | Cost Management → Budgets → Add, scoped to the subscription: monthly budget of **$100** with an email alert at 80% and 100%. The `Standard_D2s_v5` VM costs about $3 a day, so $15 would alert within a week |

Copying the code from a checkout on your computer (run it in a bash shell, such as Git Bash on Windows):

```bash
git fetch origin
git -c core.autocrlf=false archive origin/main \
  | ssh -i ~/.ssh/agrivibe_key.pem azureuser@48.198.73.164 "mkdir -p ~/agrivibes_extend && tar -x -C ~/agrivibes_extend"
```

The files must have Linux line endings (LF). `core.autocrlf=false` stops Git on Windows from converting
them to CRLF on the way out, which can break scripts and Dockerfile commands on the server.

For the live deployment:

- **OpenAI key:** the key was issued by our institute, so its spending limit is set on the institute's
  OpenAI project, not by us. The institute also controls which models the key may call; see
  [evaluation.md](evaluation.md#model-used) for how that affected the deployed model.
- **Azure credit:** the subscription runs on the free account's $200 credit, valid for 30 days. The budget
  `agrivibe-monthly` (US$100 a month on the subscription, email alerts at 80% and 100%) warns before the
  credit is used up; the VM costs about $3 a day.
- **Teardown:** after the assessment, delete the `agrivibe-rg` resource group. This removes the VM, disk,
  NSG and public IP together and stops all charges.

If your home IP changes, SSH stops working. To fix it, edit the SSH inbound rule in the NSG and select
**My IP address** as the source again.

## Prerequisites and accounts

| Account | What you need from it |
|---|---|
| AWS | Permission to create EC2 instances, security groups, Elastic IPs and Budgets |
| GitHub | Admin access to the repository, to add a deploy key |
| OpenAI | An API key, in a project with a monthly spending limit |
| Pinecone | An API key. The backend creates the index (default name `fieldoracle`, serverless on AWS `us-east-1`) the first time it connects, if it does not exist yet |
| Copernicus Data Space | An OAuth client (client ID and secret) for Sentinel-2 data |
| Langfuse | A project with a public and a secret API key (optional, but needed for traces) |

On your own computer you need an SSH client (OpenSSH is built into Windows, macOS and Linux) and the
repository's `.env` values.

## Cost control

Set these up before you launch anything.

- **OpenAI:** in the OpenAI dashboard, set a monthly budget on the project the key belongs to. A runaway
  loop then stops at the limit instead of at your card's limit. It is especially important here because port
  7860 has no login, so anyone who finds the URL can chat, and every chat turn spends OpenAI credit.
- **App limits:** the backend estimates its own OpenAI spend and stops answering for the rest of the UTC
  day once it reaches `DAILY_COST_LIMIT_USD` (default $10). Each `user_id` is also limited to
  `MAX_CHATS_PER_HOUR` turns (default 60). Set both in the server's `.env`; see the backend README. This
  is a second line of defence: it is an estimate, so keep the OpenAI project budget as well.
- **AWS free plan:** new AWS accounts get free-plan credits, and the instance type used below,
  `m7i-flex.large`, is free-plan eligible. What the credits cover and for how long changes, so check the
  AWS free tier page when you sign up, and keep an eye on Billing and Cost Management → Free tier.
- **AWS Budget:** Billing and Cost Management → Budgets → Create budget → monthly cost budget of **$15**
  with an email alert. Once the credits run out, an instance left running for a whole month costs more
  than this, so the alert is also your reminder to tear down.
- **Elastic IP:** AWS charges for a public IPv4 address whether or not the instance is running. Release it
  when you tear down.
- **Teardown:** when the deployment is no longer needed, follow [Teardown](#teardown). Stopping the
  instance stops the compute charge but not the storage or Elastic IP charges.

## AWS setup

Do all of this in region **us-east-1** (N. Virginia). The Pinecone index is in AWS us-east-1, so this keeps
retrieval traffic in one region.

### Key pair

EC2 → Key pairs → Create key pair. Name `agrivibe-key`, type ED25519 or RSA, format `.pem`. Save the file
somewhere private on your computer, for example `~/.ssh/agrivibe-key.pem` (on Windows,
`C:\Users\<you>\.ssh\agrivibe-key.pem`). On macOS or Linux, run `chmod 400 ~/.ssh/agrivibe-key.pem`.

### Security group

EC2 → Security groups → Create security group. Name `agrivibe-sg`. Inbound rules:

| Type | Protocol | Port | Source | Why |
|---|---|---|---|---|
| Custom TCP | TCP | 7860 | `0.0.0.0/0` (anywhere) | The Gradio frontend |
| SSH | TCP | 22 | My IP (your address `/32`) | Administration |

No other inbound rules. Leave the default outbound rule (all traffic), which the containers need to reach
OpenAI, Pinecone, Copernicus, Open-Meteo, Langfuse, GitHub and the Docker registries.

The backend (8000), FieldSat (8001), market-mcp (8002) and Postgres (5432) have no `ports:` entry in
`compose.yaml`, so Docker does not publish them on the host at all. The security group is a second layer
on top of that.

If your home IP changes, edit the SSH rule and choose My IP again.

### Instance

EC2 → Launch instance:

| Setting | Value |
|---|---|
| Name | `agrivibe` |
| AMI | Ubuntu Server 24.04 LTS (64-bit x86) |
| Instance type | `m7i-flex.large` (2 vCPU, 8 GB) |
| Key pair | `agrivibe-key` |
| Security group | `agrivibe-sg` (select existing) |
| Storage | 30 GB gp3 |

### Elastic IP

EC2 → Elastic IPs → Allocate Elastic IP address, then Actions → Associate Elastic IP address and pick the
instance. The address stays the same across stop and start, so the URL you share keeps working. The rest
of this guide calls it `<eip>`.

## Server setup

Connect from your computer:

```bash
ssh -i ~/.ssh/agrivibe-key.pem ubuntu@<eip>
```

Install Docker, the Compose plugin and Git, add a 2 GB swap file (a safety margin for the image builds,
which run while four Python services may already be up), and make a deploy key for GitHub:

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker ubuntu && sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
ssh-keygen -t ed25519 -N "" -f ~/.ssh/agrivibe_deploy && cat ~/.ssh/agrivibe_deploy.pub
```

Log out (`exit`) and SSH in again, so the `docker` group membership takes effect. Check with
`docker compose version`.

### Deploy key

In GitHub: the repository → Settings → Deploy keys → Add deploy key. Paste the `agrivibe_deploy.pub` line
printed above, name it `agrivibe-ec2`, and leave **Allow write access** unticked. The server can then
clone and pull, but never push.

### Clone

```bash
cd ~
GIT_SSH_COMMAND="ssh -i ~/.ssh/agrivibe_deploy -o IdentitiesOnly=yes" \
  git clone git@github.com:Sithum-BASG/agrivibes_extend.git
cd agrivibes_extend
git config core.sshCommand "ssh -i ~/.ssh/agrivibe_deploy -o IdentitiesOnly=yes"
```

Answer `yes` to GitHub's host key prompt. The `core.sshCommand` setting makes later `git pull` and
`git fetch` use the deploy key too. The clone is on `main`; to deploy another branch, run
`git checkout <branch>`.

## Secrets

All secrets live in one file, `~/agrivibes_extend/.env`, next to `compose.yaml`. Create it from the example
and lock it down before you put anything in it:

```bash
cd ~/agrivibes_extend
cp .env.example .env
chmod 600 .env
```

Fill in the values either by editing on the server (`nano .env`) or by copying a filled-in `.env` from your
computer and locking it again:

```bash
# on your computer
scp -i ~/.ssh/agrivibe-key.pem .env ubuntu@<eip>:~/agrivibes_extend/.env
# on the server
chmod 600 ~/agrivibes_extend/.env
```

Generate the Postgres password on the server. This writes it into `.env` without printing it:

```bash
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" .env
```

The password must be letters and digits only, because it is placed in the `DATABASE_URL` connection
string unescaped; `openssl rand -hex 24` gives exactly that.

### `.env` keys

| Key | Used by | Where to get it |
|---|---|---|
| `OPENAI_API_KEY` | backend (chat models, embeddings, moderation) | OpenAI platform → API keys |
| `PINECONE_API_KEY` | backend (knowledge search) | Pinecone console → API keys |
| `COPERNICUS_CLIENT_ID` | fieldsat (Sentinel-2 data) | Copernicus Data Space dashboard → User settings → OAuth clients |
| `COPERNICUS_CLIENT_SECRET` | fieldsat | Shown once when you create the OAuth client |
| `MODERATION` | backend. `true` checks input with OpenAI moderation; set `false` only if the key cannot call it | Not a secret; leave `true` |
| `FRONTEND_PORT` | compose: host port for Gradio | Not a secret; leave `7860` to match the security group |
| `LANGFUSE_PUBLIC_KEY` | backend (tracing) | Langfuse → project settings → API keys |
| `LANGFUSE_SECRET_KEY` | backend (tracing) | Same page, shown once |
| `LANGFUSE_BASE_URL` | backend. Optional; defaults to `https://cloud.langfuse.com` | Your Langfuse region's URL, if it is not the default |
| `POSTGRES_USER` | postgres container, and the backend's `DATABASE_URL` | Not a secret; leave `agrivibe` |
| `POSTGRES_PASSWORD` | postgres container, and the backend's `DATABASE_URL` | Generated on the server, above |
| `POSTGRES_DB` | postgres container, and the backend's `DATABASE_URL` | Not a secret; leave `agrivibe` |

Compose sets `DATABASE_URL`, `FIELDSAT_URL`, `MARKET_URL` and `LANGFUSE_ENVIRONMENT` for the backend
itself, so don't put them in `.env`. Any other backend setting from `backend/.env.example` (for example
`CHAT_MODEL` or `PINECONE_INDEX`) can be added to this `.env` if you need a non-default value. The
backend and fieldsat containers read the whole file. Postgres gets only the three `POSTGRES_` values, and
frontend and market-mcp get none of it.

Rules:

- `.env` stays on the server with mode `600`. It is in `.gitignore`, so it is never committed, and every
  service's `.dockerignore` excludes it, so it is never copied into an image.
- Never print it (`cat .env`) in a shared terminal or a screen recording.
- Postgres stores the password when the `pgdata` volume is first created. Changing `POSTGRES_PASSWORD` in
  `.env` later does not change it in the database, and the backend then fails to connect. To rotate it,
  change it inside Postgres first:
  `docker compose exec postgres psql -U agrivibe -d agrivibe -c "ALTER USER agrivibe PASSWORD '<new>'"`,
  then update `.env` and run `docker compose up -d`.

## Start and verify

### Start

```bash
cd ~/agrivibes_extend
docker compose up -d --build
docker compose ps
```

The first build takes several minutes. When it is done, `docker compose ps` lists five services:
`postgres`, `fieldsat`, `market-mcp`, `backend` and `frontend`, all `Up` and `(healthy)`. Only `frontend`
shows a published port (`0.0.0.0:7860->7860/tcp`).

The backend starts only after FieldSat and Postgres are healthy. Its log should show both MCP servers:

```bash
docker compose logs backend | grep -E "FieldSat tools|Market tools"
```

If a service is not healthy, read its log with `docker compose logs <service>`.

### Upload the knowledge documents

The three sample PDFs in `backend/samples` go into the Pinecone index. The index is shared by every
backend that uses the same `PINECONE_API_KEY` and `PINECONE_INDEX`, so do this once per index, not on
every deploy. The PDFs are not in the backend image, so copy them in first:

```bash
docker compose cp backend/samples backend:/tmp/samples
docker compose exec backend python scripts/upload_samples.py --api http://127.0.0.1:8000 --dir /tmp/samples
```

Expected: one line per PDF with its pages and chunks, then `search: N hits` with N greater than 0.

### Chat smoke test

```bash
docker compose exec backend python scripts/chat.py --user farmer-001 "What was the price of Nadu rice last week?"
```

Expected output includes `tools: ask_market_agent`, `market: ok`, an answer with a price in LKR/kg, and a
`trace:` link to Langfuse.

Then open `http://<eip>:7860` in a browser and ask the same question. `compose.yaml` sets
`AGRIVIBE_BACKEND_MODE: lesson2` for the frontend, which makes it send a fixed `user_id` with every chat
(`farmer-001`, the default of `AGRIVIBE_LESSON2_USER_ID`). Every browser therefore chats as the same
farmer.

### Langfuse

Open the `trace:` link, or go to the Langfuse project's Traces page and filter by environment
`production`. The chat turn should be there, with the specialist calls nested inside it.

### The backend is not public

From your computer (not the server), check that the backend port is closed:

```bash
nc -vz -w 5 <eip> 8000
```

On Windows PowerShell:

```powershell
Test-NetConnection <eip> -Port 8000
```

Expected: the connection **fails** or times out. Port 7860 should succeed with the same command.

### Manual evaluation (optional)

The manual scenarios in `backend/scripts/manual_scenarios.json` can be run against the deployed backend.
They call the real models, so they spend OpenAI credit. They only read, save or delete the facts of their
own scenario farmers (`farmer-101` to `farmer-104`, `farmer-201`, `farmer-301`, `farmer-302`), never the
browser's `farmer-001`. The container's `/app` folder is read-only for the app user, so write the table to `/tmp` and copy it out:

```bash
docker compose exec backend python scripts/manual_eval.py --out /tmp/manual_eval.md
docker compose cp backend:/tmp/manual_eval.md ./manual_eval.md
```

Scenarios that need a step first (stopping a container, restarting the backend) are skipped in a full run.
Do the step, then run just those scenarios with `--only <id> ...`.

## Production settings

| Setting | Value | Where it is set |
|---|---|---|
| No auto-reload | The backend, FieldSat and market-mcp run `uvicorn` with `--workers 1` and no `--reload`; the frontend runs `python app.py`, not `gradio app.py` | Each service's `Dockerfile` `CMD` |
| One backend worker | Conversation threads are kept in the backend process, so there must be exactly one | `backend/Dockerfile` |
| Langfuse environment | `LANGFUSE_ENVIRONMENT=production`, so deployed traces are separate from local `development` ones | `compose.yaml` (default `production`) |
| Frontend timeout | 180 s per chat turn (`AGRIVIBE_TIMEOUT: "180"`); a decision question can take two minutes | `compose.yaml`, frontend service |
| Reverse proxy | None; Gradio is served directly on 7860 over HTTP. If you add one (for HTTPS), its read timeout must be at least 180 s, or long turns fail at the proxy | n/a |
| FieldSat data | Live Copernicus and Open-Meteo data | `fieldsat` service, Copernicus keys in `.env` |
| Restart policy | `unless-stopped` on every service, so the stack comes back after a reboot | `compose.yaml` |
| Farmer facts | Postgres volume `pgdata` | `compose.yaml` |

## Update

```bash
cd ~/agrivibes_extend
git pull
docker compose up -d --build
docker compose ps
```

To switch branches: `git fetch && git checkout <branch> && docker compose up -d --build`. Then repeat the
chat smoke test.

Farmer facts are in the `pgdata` volume and survive rebuilds, restarts and `docker compose down`.
**Never run `docker compose down -v`** unless you mean to erase the database: `-v` deletes the volume and
every saved farmer fact with it.

Conversation threads are kept in the backend's memory, so a backend restart or rebuild starts every
conversation fresh. Saved facts are not affected.

Useful commands:

```bash
docker compose logs -f backend          # follow the backend log
docker compose restart backend          # restart one service
docker compose stop market-mcp          # stop one service (start it with: docker compose start market-mcp)
docker image prune -f                   # free disk space from old image builds
```

## What happens when a service goes down

| Down | Effect |
|---|---|
| market-mcp | The backend keeps working. Price questions say prices are unavailable (empty market finding, `tool_error` recorded). It recovers by itself on the next price question after market-mcp is back. |
| FieldSat (after startup) | Weather and Farm Context findings fail with empty data, and the answer says which data is missing. `list_fields` returns "FieldSat is unavailable" instead of crashing the turn. It recovers by itself, because each MCP call opens a new session. If the backend restarts while FieldSat is down, the backend refuses to start; the restart policy keeps retrying until FieldSat is back. |
| Postgres (after startup) | Fact reads and writes are caught: the turn continues without saved facts, records the guardrail event `memory_unavailable`, and the answer still comes. `GET` and `DELETE /memory/{user_id}` return 503. It recovers by itself when Postgres is back (connection pool). The backend refuses to start without Postgres when `DATABASE_URL` is set, which compose always does. |
| Backend | The frontend shows its error message ("AgriVibe's advisory service is not reachable right now."). Facts survive in Postgres. Conversations restart. |
| OpenAI or Pinecone | No special handling. A failed knowledge search gives an empty knowledge finding and the answer says what is missing; a failed orchestrator model call fails the turn, and the frontend shows its error message. |

## Teardown

When the deployment is no longer needed:

1. **Terminate the instance:** EC2 → Instances → select `agrivibe` → Instance state → Terminate.
2. **Release the Elastic IP:** EC2 → Elastic IPs → select it → Actions → Release Elastic IP address. (It
   is disassociated automatically when the instance terminates, but keeps costing money until released.)
3. **Delete storage:** EC2 → Volumes: delete any volume left from the instance (the root volume is
   normally deleted on termination; check). EC2 → Snapshots: delete any snapshots you made.
4. **Delete the security group and key pair** (`agrivibe-sg`, `agrivibe-key`) if you won't redeploy.
5. **Revoke keys:**
   - GitHub: repository → Settings → Deploy keys → delete `agrivibe-ec2`.
   - OpenAI, Pinecone, Langfuse: delete the API keys used on the server.
   - Copernicus Data Space: delete the OAuth client.
6. Leave the AWS Budget in place until the next bill shows no EC2 charges.
