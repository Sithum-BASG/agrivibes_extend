"""The command line: defaults and transport choice."""

import pytest

from market_mcp.cli import parse_args


def test_parse_args_defaults() -> None:
    args = parse_args([])
    assert args.transport == "stdio"
    assert args.host == "127.0.0.1"
    assert args.port == 8002


def test_parse_args_http() -> None:
    args = parse_args(["--transport", "http", "--port", "9000"])
    assert args.transport == "http"
    assert args.port == 9000


def test_parse_args_rejects_unknown_transport() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--transport", "carrier-pigeon"])
