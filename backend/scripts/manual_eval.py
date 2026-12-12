"""Run the manual evaluation scenarios against a running AgriVibe backend and write a Markdown table.

The scenarios live in scripts/manual_scenarios.json and run in file order, because the memory ones build on
each other (farmer-101 saves facts, uses them, corrects them, then deletes them). For each scenario the script
can delete the farmer's memory first ("forget"), continue an earlier conversation ("thread"), and show a
farmer's saved facts afterwards ("show"). The table has a blank Pass/Fail column to fill in by hand.

Scenarios with a "before" step (stop a container, restart the backend) are listed but not run in a full run.
Do the step, then run just that scenario with --only. Restarting the backend stops this script when it runs
inside the backend container, so run the restart scenario on its own after the restart.

Expected tools are the orchestrator's main calls in order; specialists asked in the same turn may come in
either order, and FieldSat lookups such as list_fields may appear in between.

    python scripts/manual_eval.py --out manual_eval.md
    docker compose stop market-mcp
    python scripts/manual_eval.py --only c1-market-off-price failure-market-stopped --out market_off.md
Inside the container: docker compose exec backend python scripts/manual_eval.py ...
Locally: uv run python scripts/manual_eval.py ...
"""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

import httpx

SCENARIOS_FILE = Path(__file__).with_name("manual_scenarios.json")
ANSWER_CHARS = 300
COLUMNS = [
    "id",
    "input",
    "expected tools",
    "actual tools",
    "expected behaviour",
    "answer",
    "trace link",
    "Pass/Fail",
]


def load_scenarios(path: Path) -> list[dict]:
    """The scenario list, in run order."""
    return json.loads(path.read_text(encoding="utf-8"))


def cell(text: str) -> str:
    """Text that stays inside one Markdown table cell."""
    return text.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")


def short(answer: str) -> str:
    """The first ANSWER_CHARS characters of an answer, marked when cut."""
    return answer if len(answer) <= ANSWER_CHARS else answer[:ANSWER_CHARS] + "…"


def render_table(rows: list[dict]) -> str:
    """A Markdown table with one row per scenario run and an empty Pass/Fail column."""
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for row in rows:
        values = [
            row["id"],
            row["input"],
            ", ".join(row["expected_tools"]) or "(none)",
            ", ".join(row["actual_tools"]) or "(none)",
            row["expected_behaviour"],
            short(row["answer"]) + (f"\n{row['memory']}" if row.get("memory") else ""),
            row.get("trace") or "",
            "",
        ]
        lines.append("| " + " | ".join(cell(value) for value in values) + " |")
    return "\n".join(lines) + "\n"


def describe_facts(user_id: str, body: dict) -> str:
    """One line with what is saved for a farmer, from GET /memory/{user_id}."""
    facts = body.get("facts")
    saved = ", ".join(f"{key}={value}" for key, value in facts.items()) if facts else "(nothing saved)"
    return f"Memory of {user_id}: {saved}"


def run_scenario(
    client: httpx.Client, scenario: dict, threads: dict[str, str], trace_link: Callable[[str | None], str | None]
) -> dict:
    """Run one scenario: the tools called, the answer, the shown farmer's facts and the trace link."""
    user = scenario["user"]
    if scenario.get("forget"):
        client.delete(f"/memory/{user}").raise_for_status()

    label = scenario.get("thread")
    payload = {"message": scenario["message"], "user_id": user, "thread_id": threads.get(label) if label else None}
    response = client.post("/chat", json=payload)
    response.raise_for_status()
    body = response.json()
    if label:
        threads[label] = body["thread_id"]

    result = {"actual_tools": body["tools_called"], "answer": body["answer"], "trace": trace_link(body.get("trace_id"))}
    if shown := scenario.get("show"):
        memory = client.get(f"/memory/{shown}")
        memory.raise_for_status()
        result["memory"] = describe_facts(shown, memory.json())
    return result


def run_scenarios(
    client: httpx.Client,
    scenarios: list[dict],
    only: list[str] | None = None,
    trace_link: Callable[[str | None], str | None] = lambda trace_id: None,
) -> list[dict]:
    """Run the scenarios in order and return one table row for each.

    With only, just those ids run, including ones with a "before" step (the operator has done it). Without
    only, scenarios with a "before" step are listed as not run.
    """
    threads: dict[str, str] = {}
    rows = []
    for scenario in scenarios:
        if only and scenario["id"] not in only:
            continue
        before = scenario.get("before")
        row = {
            "id": scenario["id"],
            "input": f"(after: {before}) {scenario['message']}" if before else scenario["message"],
            "expected_tools": scenario["expected_tools"],
            "expected_behaviour": scenario["expected_behaviour"],
            "actual_tools": [],
            "trace": None,
        }
        if before and not only:
            row["answer"] = f"Not run: do this first, then run --only {scenario['id']}: {before}"
            rows.append(row)
            continue

        print(f"{scenario['id']}: {scenario['message']}", file=sys.stderr)
        try:
            row |= run_scenario(client, scenario, threads, trace_link)
        except httpx.HTTPStatusError as error:
            row["answer"] = f"Error: {error.response.status_code} from {error.request.url}: {error.response.text}"
        except httpx.HTTPError as error:
            row["answer"] = f"Error: could not reach the backend: {error!r}"
        rows.append(row)
    return rows


def main() -> int:
    from chat import TIMEOUT_S, trace_url_for

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="Backend URL (default: %(default)s).")
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run just these scenarios.")
    parser.add_argument("--out", type=Path, help="Write the table to this file. Leave out to print it.")
    args = parser.parse_args()

    scenarios = load_scenarios(SCENARIOS_FILE)
    if args.only:
        unknown = set(args.only) - {scenario["id"] for scenario in scenarios}
        if unknown:
            parser.error(f"unknown scenario ids: {', '.join(sorted(unknown))}")

    with httpx.Client(base_url=args.api, timeout=TIMEOUT_S) as client:
        rows = run_scenarios(client, scenarios, args.only, trace_url_for)

    table = render_table(rows)
    if args.out:
        args.out.write_text(table, encoding="utf-8")
        print(f"Wrote {len(rows)} rows to {args.out}", file=sys.stderr)
    else:
        print(table, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
