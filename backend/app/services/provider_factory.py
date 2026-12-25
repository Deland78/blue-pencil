"""Provider factory — single switch between the CLI and SDK providers.

``settings.AI_PROVIDER`` selects the backend ("sdk" default, "cli" rollback).
When "sdk" is selected but no Anthropic credential is available, the factory
falls back to the CLI provider with a warning so the app keeps working.
"""

from __future__ import annotations

import logging
import os

from app.core.config import settings
from app.services.claude_cli_provider import ClaudeCliProvider

logger = logging.getLogger(__name__)

_warned_fallback = False


def _sdk_credentials_available() -> bool:
    return bool(settings.ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY"))


def get_provider(model: str = "opus", effort: str = "high", timeout: int = 600):
    """Return the configured LLM provider (ClaudeCliProvider-compatible)."""
    global _warned_fallback
    choice = (settings.AI_PROVIDER or "sdk").lower()

    if choice == "sdk":
        if _sdk_credentials_available():
            from app.services.anthropic_sdk_provider import AnthropicSdkProvider
            return AnthropicSdkProvider(model=model, effort=effort, timeout=timeout)
        if not _warned_fallback:
            logger.warning(
                "AI_PROVIDER=sdk but no ANTHROPIC_API_KEY configured — "
                "falling back to the Claude CLI provider. Set ANTHROPIC_API_KEY "
                "in backend/.env to use the SDK provider."
            )
            _warned_fallback = True
        return ClaudeCliProvider(model=model, effort=effort, timeout=timeout)

    return ClaudeCliProvider(model=model, effort=effort, timeout=timeout)


def warm_up() -> None:
    """Load the SDK ahead of the first message (importing it takes over a second).

    Makes no network call. Run it on a background thread at startup.
    """
    if (settings.AI_PROVIDER or "sdk").lower() != "sdk" or not _sdk_credentials_available():
        return
    try:
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        AnthropicSdkProvider()._get_client().messages  # resolved lazily by the SDK
    except Exception:
        logger.warning("AI provider warm-up failed (non-fatal)", exc_info=True)
