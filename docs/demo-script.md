# Demo script

A 7 to 8 minute recording on the deployed app. It shows every acceptance example of both cases, one
failure (the market server stopped) and one Langfuse trace.

Two windows are on screen: the browser at `http://<eip>:7860`, and a terminal with an SSH session on the
EC2 instance in `~/agrivibes_extend`. The browser always chats as `farmer-001`, because compose runs the
frontend with `AGRIVIBE_BACKEND_MODE: lesson2`, which sends the fixed demo user id. Other farmers are
driven from the terminal with `scripts/chat.py` inside the backend container.

In the commands below, `chat` is short for:

```bash
docker compose exec backend python scripts/chat.py
```

(Type it out in the recording, or define it first with `alias chat='docker compose exec backend python scripts/chat.py'`.)

## Before recording

Run these off camera, so the demo starts from a known state:

```bash
cd ~/agrivibes_extend
docker compose ps                                  # five services, all Up (healthy)
chat --user farmer-001 --forget                    # the browser's farmer starts with nothing saved
chat --user farmer-102 --forget
chat --user farmer-102 "I'm growing Bg 352 this season."   # the other farmer, who must stay untouched
chat --user farmer-102 --show                      # "variety": "Bg 352"
```

Open Langfuse in a third tab on the project's Tracing page, filtered to environment `production`.

## Timeline

### 1. Intro and architecture (0:00 to 0:40)

- **Show:** `docs/architecture.md` on GitHub (the Mermaid diagram).
- **Viewer sees:** the five services, with only the frontend published.
- **Say:** "This is AgriVibe running on one EC2 instance with Docker Compose. The farmer only reaches the
  Gradio frontend on port 7860. Behind it, the backend runs an orchestrator and five specialists. I
  added two things: a Market Agent backed by its own MCP server, market-mcp, and farmer facts that live
  in Postgres, so they survive restarts and can be corrected and deleted."

### 2. Case 1: price, sell-or-wait, and a question that must not touch the market (0:40 to 2:40)

1. **Type in the browser:** `What was the price of Nadu rice last week?` (or click the suggestion chip).
   - **Viewer sees:** the evidence shows only "Market agent" was asked; the answer gives a price in
     LKR/kg, the week-start date and `Dambulla (made-up)`, and says the data is made up.
   - **Say:** "A price question goes to the Market Agent only. The number is copied from the market
     server's reply by code, never typed by the model, and the data is labelled as made up."
2. **Click the chip:** `Should I sell my harvest now or wait two weeks? My field is Minneriya.`
   - **Viewer sees:** Market agent and Weather agent, then Advisory agent. The answer weighs this week's
     price against the trend and the guaranteed price, mentions rain for harvesting or drying, and gives
     advice per type (Nadu and Samba) because the farmer didn't say which.
   - **Say:** "A selling decision needs prices and weather. They run in parallel, then the Advisory
     Agent turns both findings into one recommendation. I didn't invent a mapping from Bg cultivars to
     market types, so it advises per type."
3. **Type:** `When is the first top dressing due on the Minneriya field?`
   - **Viewer sees:** the Knowledge agent, no Market agent, a cited answer with no price in it.
   - **Say:** "Every other question routes exactly as before. The market is never asked about fertiliser."

### 3. Failure: the market server is stopped (2:40 to 3:40)

1. **Terminal:**

   ```bash
   docker compose stop market-mcp
   docker compose ps
   ```

   - **Viewer sees:** `market-mcp` exited, everything else still healthy.
2. **Browser, new chat:** `What is the price of Samba rice this week?`
   - **Viewer sees:** the answer says price information is unavailable right now, with no figure; the
     evidence says "No data from Market".
   - **Say:** "The market server is optional. The backend keeps running, the market finding is empty,
     a tool_error is recorded, and the orchestrator says prices are unavailable instead of making one up."
3. **Terminal:** `docker compose start market-mcp`, then ask the same question again in the browser.
   - **Viewer sees:** a price again, without restarting the backend.
   - **Say:** "It retries on the next price question, so it recovers by itself."

### 4. Case 4: save, restart, reuse, update, delete (3:40 to 6:10)

1. **Browser, new chat:** `I grow BG 300 on my Minneriya field, sown on 10 October.`
   - **Viewer sees:** the reply confirms the field, variety and sowing date were saved.
   - **Terminal:** `chat --user farmer-001 --show`
   - **Viewer sees:** the saved facts as JSON: `"field_id": "SL-PADDY-MINNERIYA"`, `"variety": "Bg 300"`,
     `"sowing_date": "2026-10-10"` and an `updated_at`.
   - **Say:** "Only facts the farmer states are saved, through one tool. 'BG 300' is stored as 'Bg 300',
     the spelling in the guide, and the date gets the most recent past year."
2. **Terminal:**

   ```bash
   docker compose restart backend
   docker compose ps          # wait until backend is (healthy) again
   ```

   - **Say:** "Restarting the backend wipes its process memory, so conversations start fresh. Facts are
     in Postgres."
3. **Browser, reload the page, new chat:** `When is my top dressing due?`
   - **Viewer sees:** no question about the field or variety. The answer uses Bg 300 and 10 October,
     cites the guide's rule, and gives a date about two weeks after sowing.
   - **Say:** "This is a brand-new conversation after a restart. The saved facts are added to the
     orchestrator's prompt, and the farmer's date wins over the farm record, which says 2 October."
4. **Same chat:** `I sold the Minneriya field. I now rent one in Kala Wewa.`
   - **Viewer sees:** the reply says the field changed from Minneriya to Kala Wewa.
   - **Terminal:** `chat --user farmer-001 --show`
   - **Viewer sees:** `"field_id": "SL-PADDY-KALA-WEWA"`, and no variety or sowing date.
   - **Say:** "New facts replace old ones and the answer says what changed. The old variety and date
     belonged to the old field, so they're cleared rather than guessed."
5. **Terminal:**

   ```bash
   chat --user farmer-001 --forget
   chat --user farmer-102 --show
   ```

   - **Viewer sees:** `deleted_facts: true` and the number of deleted conversations for farmer-001;
     farmer-102 still has `"variety": "Bg 352"`.
6. **Browser, new chat:** `Is my field stressed?`
   - **Viewer sees:** AgriVibe asks which field, and no satellite or weather agent was called.
   - **Say:** "DELETE /memory removes the facts and every conversation for that farmer, and only that
     farmer."

### 5. One Langfuse trace (6:10 to 7:10)

- **Open:** in Langfuse, the `chat` trace for the sell-or-wait question (user `farmer-001`, from step 2.2).
- **Viewer sees:** the orchestrator, with `ask_market_agent` and `ask_weather_agent` side by side, the
  `market_agent` run nested under `ask_market_agent` with its `get_market_price` and
  `get_guaranteed_price` calls, then `ask_advisory_agent`.
- **Then open:** the trace for the price question asked while market-mcp was stopped (step 3.2).
- **Viewer sees:** the trace's `tool_errors` score is 1 (it is 0 on a normal turn).
- **Say:** "Every turn is one trace in the production environment. You can see the market specialist's
  own tool calls, and the outage shows up as a score you can count and alert on."

### 6. Wrap-up (7:10 to 7:30)

- **Say:** "Two cases: a fifth specialist that answers price and selling questions from its own MCP
  server and fails safely when that server is down, and farmer facts that are saved only when stated,
  survive restarts, can be corrected, and can be deleted. Tests, golden items and the manual run are in
  docs/evaluation.md."

## After recording

```bash
docker compose ps        # market-mcp is running again, all healthy
```
