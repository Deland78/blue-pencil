"""Translate raw provider/internal exceptions into safe, human sentences.

Phase 6, P1 ("no raw provider errors"). Every user-facing boundary that can
surface a caught provider or unexpected exception — an ``HTTPException`` detail,
a background job's ``error`` field, a persisted review's ``error`` field — runs
the caught exception through :func:`to_user_message` first, so a writer never
sees ``"Anthropic SDK error: 529 overloaded"``, a stack trace, a model id, or a
filesystem path.

This generalizes the good pattern the generation pipelines already use (rewrite
a provider failure to a human sentence before persisting it).

Contract:

* **Pure.** No I/O, no logging, no database — the raw exception is logged at the
  boundary; this only produces the string shown to the user.
* **Total.** Every ``BaseException`` maps to exactly one sentence.
* **Leak-free.** The returned string is authored here, never interpolated from
  ``str(exc)``, so no provider text/traceback/model-id/path can escape through
  it. Only a coarse *category* is read from the message to pick the sentence.

It deliberately does NOT touch hand-authored domain messages (a 409 "concept
changed under you", a 422 "invalid importance"): callers apply it ONLY where the
caught error is a provider/internal exception, never at every ``str(exc)``.
"""
from __future__ import annotations

# One human sentence per category. Each is safe to show verbatim: it names "the
# AI service", never the provider, model, or any raw detail.
_TIMEOUT_MSG = (
    "The AI service took too long to respond and timed out — "
    "please try again in a moment."
)
_RATE_LIMIT_MSG = (
    "The AI service is handling too many requests right now — "
    "please wait a moment and try again."
)
_OVERLOADED_MSG = (
    "The AI service is temporarily overloaded — please try again in a moment."
)
_REFUSED_MSG = (
    "The AI declined to respond to this passage — try selecting a different "
    "or smaller part, or rephrasing the request."
)
_GENERIC_MSG = (
    "Something went wrong while contacting the AI service — please try again."
)


def to_user_message(exc: BaseException) -> str:
    """Map a caught provider/internal exception to one safe, human sentence.

    The exception's *text* is inspected only to choose a category (timeout /
    rate-limit / overloaded / generic); the returned string is always authored
    here, so nothing from ``str(exc)`` is ever echoed back to the user.
    """
    # Typed timeouts don't always carry a "timeout" string.
    if isinstance(exc, TimeoutError):
        return _TIMEOUT_MSG

    text = ""
    try:
        text = str(exc).lower()
    except Exception:  # a pathological __str__ — fall through to generic
        text = ""

    if "usable reply: refusal" in text:
        return _REFUSED_MSG
    if "timeout" in text or "timed out" in text or "deadline" in text:
        return _TIMEOUT_MSG
    if "rate limit" in text or "rate_limit" in text or "429" in text:
        return _RATE_LIMIT_MSG
    if "overloaded" in text or "529" in text or "503" in text:
        return _OVERLOADED_MSG
    return _GENERIC_MSG
