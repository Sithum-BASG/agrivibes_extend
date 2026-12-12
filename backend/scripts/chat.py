"""Talk to a running AgriVibe backend as one farmer, and see what it did.

Prints the thread, the tools the orchestrator called, the farmer's saved facts, what changed this turn, whether
each specialist found data, the answer and the Langfuse trace link (when Langfuse keys are set).
    python scripts/chat.py --user farmer-101 "I sowed Bg 300 on 5 October in field SL-PADDY-INJECT."
    python scripts/chat.py --user farmer-101 --thread <thread id> "What is Nadu selling for this week?"
    python scripts/chat.py --user farmer-101 --show      # what is saved about this farmer
    python scripts/chat.py --user farmer-101 --forget    # delete everything saved about this farmer
Inside the container: docker compose exec backend python scripts/chat.py ...
Locally: uv run python scripts/chat.py ...
"""

import argparse
import json
import sys

import httpx

TIMEOUT_S = 200


def format_reply(body: dict, trace_url: str | None) -> str:
    """The lines printed for one /chat reply."""
    memory = body.get("memory")
    memory_text = ", ".join(f"{key}={value}" for key, value in memory.items()) if memory else "(none)"
    changes = body.get("memory_changes") or []
    lines = [
        f"thread: {body['thread_id']}",
        f"tools: {' → '.join(body['tools_called']) or '(none)'}",
        f"memory: {memory_text}",
        f"memory_changes: {'; '.join(changes) or '(none)'}",
    ]
    lines += [f"{name}: {'ok' if finding['data'] else 'no data'}" for name, finding in body["findings"].items()]
    lines += ["", body["answer"]]
    if trace_url:
        lines += ["", f"trace: {trace_url}"]
    return "\n".join(lines)


def trace_url_for(trace_id: str | None) -> str | None:
    """The Langfuse link for a trace, or None when there is no trace or no Langfuse keys."""
    if not trace_id:
        return None
    from pydantic import ValidationError

    from agrivibe.dependencies import get_observability

    try:
        observability = get_observability()
    except ValidationError:
        return None
    return observability.trace_url(trace_id) if observability is not None else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("message", nargs="?", help="What the farmer says. Not needed with --show or --forget.")
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="Backend URL (default: %(default)s).")
    parser.add_argument("--user", required=True, help="The farmer's user_id.")
    parser.add_argument("--thread", help="Continue this conversation. Leave out to start a new one.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show", action="store_true", help="Print the facts saved for this farmer.")
    mode.add_argument("--forget", action="store_true", help="Delete everything saved for this farmer.")
    args = parser.parse_args()
    if not (args.show or args.forget or args.message):
        parser.error("give a message, or use --show or --forget")

    with httpx.Client(base_url=args.api, timeout=TIMEOUT_S) as client:
        try:
            if args.show:
                response = client.get(f"/memory/{args.user}")
            elif args.forget:
                response = client.delete(f"/memory/{args.user}")
            else:
                payload = {"message": args.message, "user_id": args.user, "thread_id": args.thread}
                response = client.post("/chat", json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            print(f"{error.response.status_code} from {error.request.url}: {error.response.text}", file=sys.stderr)
            return 1
        except httpx.HTTPError as error:
            print(f"Could not reach {args.api}: {error!r}", file=sys.stderr)
            return 1

    body = response.json()
    if args.show or args.forget:
        print(json.dumps(body, indent=2))
    else:
        print(format_reply(body, trace_url_for(body.get("trace_id"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
