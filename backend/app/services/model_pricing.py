"""Published Anthropic API rates — the single source for every dollar figure.

Checked 2026-12-10 against the published price list. An unknown model has no
rate (``None``): the ledger then records the cost as unknown, never as $0.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional


class Rates(NamedTuple):
    """Dollars per million tokens."""
    input: float
    output: float
    cache_read: float
    cache_write: float  # 5-minute TTL, the only one the app uses


def _rates(inp: float, out: float, read_multiple: float = 0.1) -> Rates:
    return Rates(inp, out, inp * read_multiple, inp * 1.25)


RATES = {
    "claude-fable-5-2": _rates(8.0, 40.0, 0.025),
    "claude-fable-5-1": _rates(10.0, 50.0, 0.025),
    "claude-fable-5": _rates(10.0, 50.0),
    "claude-opus-5-6": _rates(4.0, 20.0, 0.05),
    "claude-opus-5-5": _rates(4.0, 20.0, 0.05),
    "claude-opus-5": _rates(5.0, 25.0),
    "claude-opus-4-8": _rates(5.0, 25.0),
    "claude-opus-4-7": _rates(5.0, 25.0),
    "claude-opus-4-6": _rates(5.0, 25.0),
    "claude-sonnet-5-6": _rates(2.0, 10.0, 0.05),
    "claude-sonnet-5-5": _rates(2.0, 10.0, 0.05),
    "claude-sonnet-5": _rates(2.0, 10.0),
    "claude-sonnet-4-6": _rates(3.0, 15.0),
    "claude-haiku-5-5": _rates(0.10, 0.50),
    "claude-haiku-4-5": _rates(1.0, 5.0),
}

# Haiku 5.5 bills the whole request at a higher card once the prompt is long.
_LONG_PROMPT_TOKENS = 100_000
_LONG_PROMPT_RATES = {"claude-haiku-5-5": _rates(0.50, 2.50)}

# The API may report a dated snapshot ("claude-haiku-4-5-20251001"). Strip only
# a date: a plain prefix match would price claude-fable-5-2 as claude-fable-5.
_SNAPSHOT_RE = re.compile(r"-\d{8}$")


def rates_for(model_id: str, prompt_tokens: int = 0) -> Optional[Rates]:
    model = _SNAPSHOT_RE.sub("", model_id)
    if prompt_tokens > _LONG_PROMPT_TOKENS and model in _LONG_PROMPT_RATES:
        return _LONG_PROMPT_RATES[model]
    return RATES.get(model)


def cost_usd(model_id: str, input_tokens: int = 0, output_tokens: int = 0,
             cache_read: int = 0, cache_write: int = 0) -> Optional[float]:
    """Dollar cost of one call, or ``None`` when the model's price is unknown."""
    rates = rates_for(model_id, input_tokens + cache_read + cache_write)
    if rates is None:
        return None
    return (input_tokens * rates.input + output_tokens * rates.output
            + cache_read * rates.cache_read
            + cache_write * rates.cache_write) / 1e6
