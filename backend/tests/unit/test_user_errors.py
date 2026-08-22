"""Tests for the user-facing error translator (Phase 6, P1 kill-list).

``to_user_message`` turns a raw provider/internal exception into a single human
sentence that is safe to show a writer — never a raw provider string, a
traceback, a model id, an SDK class name, or a filesystem path. It is pure
(no I/O) and total (every exception maps to exactly one sentence).
"""
from __future__ import annotations

from app.services.user_errors import to_user_message


# Substrings that must NEVER appear in a user-facing message (the kill-list).
LEAK_BLOCKLIST = (
    "Anthropic",
    "anthropic",
    "Traceback",
    "SDK error",
    "claude-opus-4-8",
    "claude-sonnet",
    "claude-haiku",
    "claude-",
    "/app/",
    "C:\\",
    "\\",
)


def assert_leak_free(message: str) -> None:
    assert isinstance(message, str) and message.strip(), f"empty message: {message!r}"
    for needle in LEAK_BLOCKLIST:
        assert needle not in message, f"leaked {needle!r} in: {message!r}"


# The exact string the SDK provider embeds in a failed ClaudeCliResponse, then
# wrapped again by ask_canon / continuity_gate before it reaches a boundary.
def _provider_error(inner: str) -> RuntimeError:
    return RuntimeError(f"ask-canon provider error: Anthropic SDK error: {inner}")


def test_overloaded_provider_error_is_translated_and_leak_free():
    msg = to_user_message(_provider_error("529 overloaded_error: Overloaded"))
    assert_leak_free(msg)


def test_timeout_provider_error_says_timed_out():
    msg = to_user_message(_provider_error("request timed out after 600.0s"))
    assert "timed out" in msg.lower()
    assert_leak_free(msg)


def test_typed_timeout_error_says_timed_out():
    msg = to_user_message(TimeoutError("deadline exceeded"))
    assert "timed out" in msg.lower()
    assert_leak_free(msg)


def test_rate_limit_provider_error_is_translated_and_leak_free():
    msg = to_user_message(_provider_error("429 rate_limit_error: slow down"))
    assert_leak_free(msg)


def test_generic_exception_yields_one_leak_free_sentence():
    # A raw message stuffed with every forbidden token — none may survive.
    exc = ValueError(r"boom at C:\app\services\x.py using claude-opus-4-8")
    msg = to_user_message(exc)
    assert_leak_free(msg)
    assert msg.count(".") <= 1  # a single sentence, no transcript


def test_every_branch_is_leak_free():
    for exc in (
        _provider_error("529 overloaded"),
        _provider_error("request timed out"),
        _provider_error("429 rate limit exceeded"),
        RuntimeError(r"Traceback (most recent call last): File C:\app\x.py line 1"),
        ValueError("continuity verify: response missing 'flags' key"),
        Exception("claude-opus-4-8 exploded in /app/main.py"),
        KeyError("weird"),
    ):
        assert_leak_free(to_user_message(exc))
