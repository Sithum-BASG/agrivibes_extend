"""Limits on how much the deployed app may spend on the OpenAI API.

Two checks run before each chat turn:

- a daily spending cap: the estimated cost of every model call today, from the token usage the
  model reports, priced at INPUT_PRICE_PER_MILLION_USD and OUTPUT_PRICE_PER_MILLION_USD. Once it
  reaches DAILY_COST_LIMIT_USD, new turns are refused until the next UTC day;
- a per-farmer rate limit: at most MAX_CHATS_PER_HOUR turns per user_id in any rolling hour.

The counts live in process memory. The backend runs one worker, so one count covers every request;
a restart starts the day's count again.
"""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from agrivibe.config import Settings

DAILY_LIMIT_REACHED = (
    "AgriVibe has reached its usage limit for today, so it can't answer right now. "
    "Please try again tomorrow."
)
RATE_LIMIT_REACHED = (
    "You've sent a lot of messages in the last hour. Please wait a few minutes and try again."
)

HOUR_S = 3600.0


class SpendingLimits:
    """Tracks today's estimated OpenAI spend and each farmer's recent turns."""

    def __init__(
        self,
        daily_limit_usd: float,
        input_price_per_million_usd: float,
        output_price_per_million_usd: float,
        max_chats_per_hour: int,
        clock: Callable[[], float] = time.time,
    ):
        """Initializes the limits.

        Args:
            daily_limit_usd: The most to spend per UTC day. 0 or less turns the cap off.
            input_price_per_million_usd: Price of one million input tokens.
            output_price_per_million_usd: Price of one million output tokens.
            max_chats_per_hour: Turns one farmer may start per rolling hour. 0 or less turns it off.
            clock: Seconds since the epoch. Tests pass a fake one.
        """
        self.daily_limit_usd = daily_limit_usd
        self.input_price = input_price_per_million_usd / 1_000_000
        self.output_price = output_price_per_million_usd / 1_000_000
        self.max_chats_per_hour = max_chats_per_hour
        self.clock = clock
        self._lock = threading.Lock()
        self._day: date | None = None
        self._spent_usd = 0.0
        self._turns: dict[str, deque[float]] = defaultdict(deque)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SpendingLimits":
        """Builds the limits from DAILY_COST_LIMIT_USD, the token prices and MAX_CHATS_PER_HOUR."""
        return cls(
            settings.daily_cost_limit_usd,
            settings.input_price_per_million_usd,
            settings.output_price_per_million_usd,
            settings.max_chats_per_hour,
        )

    def _today(self) -> date:
        return datetime.fromtimestamp(self.clock(), UTC).date()

    def _roll_day(self) -> None:
        today = self._today()
        if self._day != today:
            self._day = today
            self._spent_usd = 0.0

    def record_usage(self, input_tokens: int, output_tokens: int) -> float:
        """Adds one model call's tokens to today's spend.

        Returns:
            The estimated cost of this call in USD.
        """
        cost = input_tokens * self.input_price + output_tokens * self.output_price
        with self._lock:
            self._roll_day()
            self._spent_usd += cost
        return cost

    def spent_today(self) -> float:
        """Today's estimated spend in USD."""
        with self._lock:
            self._roll_day()
            return self._spent_usd

    def refusal(self, user_id: str) -> tuple[str, str] | None:
        """Checks both limits before a turn, and counts the turn when it is allowed.

        Returns:
            None when the turn may run. Otherwise the guardrail name and the message for the farmer:
            ("daily_cost_limit", ...) or ("rate_limit", ...).
        """
        with self._lock:
            self._roll_day()
            if self.daily_limit_usd > 0 and self._spent_usd >= self.daily_limit_usd:
                return "daily_cost_limit", DAILY_LIMIT_REACHED
            if self.max_chats_per_hour > 0:
                now = self.clock()
                turns = self._turns[user_id]
                while turns and now - turns[0] >= HOUR_S:
                    turns.popleft()
                if len(turns) >= self.max_chats_per_hour:
                    return "rate_limit", RATE_LIMIT_REACHED
                turns.append(now)
            return None


def token_usage(response: LLMResult) -> tuple[int, int]:
    """Reads the input and output tokens of one model call.

    Chat models report them on each message's usage_metadata; older integrations put them in
    llm_output["token_usage"]. A call that reports neither counts as zero.
    """
    input_tokens = output_tokens = 0
    found = False
    for generations in response.generations:
        for generation in generations:
            usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
            if usage:
                found = True
                input_tokens += usage.get("input_tokens", 0) or 0
                output_tokens += usage.get("output_tokens", 0) or 0
    if not found and response.llm_output:
        usage = response.llm_output.get("token_usage") or {}
        input_tokens = usage.get("prompt_tokens", 0) or 0
        output_tokens = usage.get("completion_tokens", 0) or 0
    return input_tokens, output_tokens


class SpendTracker(BaseCallbackHandler):
    """Adds every model call in a run, the specialists' included, to the day's spend."""

    def __init__(self, limits: SpendingLimits):
        self.limits = limits

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        self.limits.record_usage(*token_usage(response))
