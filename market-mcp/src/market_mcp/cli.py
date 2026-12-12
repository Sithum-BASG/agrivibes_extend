"""Command line entry point: pick the transport, then serve."""

import argparse
import logging
import sys

from dotenv import find_dotenv, load_dotenv

from market_mcp.server import create_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="market-mcp", description="Serve made-up paddy prices over MCP."
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "sse"],
        default="stdio",
        help="stdio: the client starts this process. http: serve on a URL. sse: legacy HTTP.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Address to listen on (http, sse)")
    parser.add_argument("--port", type=int, default=8002, help="Port to listen on (http, sse)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    # Read .env from the working directory. Variables already set in the environment win.
    load_dotenv(find_dotenv(usecwd=True))
    args = parse_args(argv)
    # Logs go to stderr. With stdio, stdout carries the protocol and nothing else.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    mcp = create_server()
    if args.transport == "stdio":
        mcp.run(transport="stdio", show_banner=False)
    else:
        mcp.run(transport=args.transport, host=args.host, port=args.port)
