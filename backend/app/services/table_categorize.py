"""Best-effort Haiku categorize-from-dismiss-reason (GW3 Phase 5, Binding 5/6).

When a writer dismisses an informational turn WITH a reason, one tight Haiku call
maps that reason onto an EXISTING ledger category — or leaves it blank. It never
invents a category. The chosen label is written back onto the dismissed row's
``category`` (a display-only cue).

This is a MANAGED workflow: it HARDCODES ``get_provider("haiku")`` (Binding 6 — it
is NOT routed through ``get_route``, so effort-on-haiku never enters the picture)
and the call is itself ledgered (``workflow="table.categorize"``) by the provider.
Every failure is non-fatal: the dismiss stands, the category simply stays blank.
"""
from __future__ import annotations

import logging
from typing import Optional

from app.services import ledger_annotations_service, ledger_categories_service
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You map a writer's terse dismissal reason onto exactly ONE label from a "
    "fixed list, or leave it blank when none clearly fits. You never invent a "
    "label outside the list."
)


def _prompt(reason: str, categories: list[str]) -> str:
    listed = "\n".join(f"- {c}" for c in categories)
    return (
        "A writer dismissed an AI turn with this reason:\n\n"
        f"{reason}\n\n"
        "Choose the SINGLE best-fitting category from the list below, or leave "
        "it BLANK if none clearly fits. Do NOT invent a category outside the "
        "list.\n\n"
        f"{listed}\n\n"
        'Reply with STRICT JSON only: {"category": "<one label from the list, '
        'or an empty string>"}'
    )


def categorize_reason(project_id: str, reason: str,
                      entry_id: Optional[str]) -> Optional[str]:
    """Map a dismissal ``reason`` onto an existing ledger category (or ``None``)
    and write it onto ``entry_id``'s row. Returns the chosen category, or ``None``.

    Best-effort throughout: a provider error, a malformed JSON body, or a returned
    value NOT in the current set all coerce to ``None`` (the row's category stays
    blank — a hallucinated label is never stored)."""
    if not entry_id:
        return None
    categories = ledger_categories_service.get_categories()
    try:
        # Binding 6: hardcoded haiku, NOT get_route. The provider ledgers this
        # call under workflow="table.categorize".
        provider = get_provider(model="haiku")
        resp = provider.chat(
            prompt=_prompt(reason, categories),
            system_prompt=_SYSTEM,
            workflow="table.categorize",
            project_id=project_id,
            allowed_tools=[],
            max_turns=1,
        )
        if getattr(resp, "is_error", False):
            return None
        data = ClaudeCliProvider.extract_json(resp.content or "")
        raw = data.get("category")
        category = raw.strip() if isinstance(raw, str) else None
        # Never invent: anything outside the current set becomes None.
        if not category or category not in categories:
            return None
        ledger_annotations_service.set_annotation(entry_id, category=category)
        return category
    except Exception:
        logger.warning("table.categorize failed (non-fatal)", exc_info=True)
        return None
