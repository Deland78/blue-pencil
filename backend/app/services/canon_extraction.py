"""Canon fact extraction (Phase 3, Task 4 — canon-system plan §4 C2, §5b).

Turns an APPROVED artifact (concept / outline / chapter) into PROPOSED canon
facts in the review queue. This is the ONLY replacement for the retired
``orchestrator.extract_continuity`` → ``story_bible`` append path: extraction
now proposes, and the writer decides in the queue. Nothing here ever approves.

Every extracted fact carries a supporting quote that is validated VERBATIM
against the source text (the same anchoring discipline as the review pipeline).
A quote that does not appear in the source does NOT drop the fact — the fact is
still proposed with ``quote_verified=False`` so the queue UI can badge it.

Provider calls run Sonnet-class (plan §2 model routing) and pass
``project_id`` + ``job_id`` so the ledger attributes the spend. No billed calls
in tests — the provider factory is monkeypatched with a scripted fake.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from app.models.canon import EntityType, FactSource, Importance, SourceKind
from app.services import canon_service
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.prompts import canon_extraction_prompt
from app.services.provider_factory import get_provider
from app.services.table_citations import has_citation_markers, validate_citations

logger = logging.getLogger(__name__)

# GW3.6 slice 1a: a text field that is ONLY a bare ObjectId (optionally bracketed)
# is leaked-marker debris, not a real fact/quote — reject text, drop quote.
_OBJECTID_ONLY_RE = re.compile(r"^\[?[0-9a-f]{24}\]?$")


def _scrub_leaked_ids(text: str, project_id: str) -> str:
    """Strip any leaked citation debris (a [cite:...] marker or a bare
    [<24-hex>] ObjectId) from extraction input, so a token that slipped into
    approved prose can't ride into the SOURCE(...) block or a fact's quote.
    Byte-identical fast path when there's nothing to strip."""
    if not text or not has_citation_markers(text):
        return text or ""
    clean, _ = validate_citations(text, project_id, {})
    return clean

_EXTRACTION_SYSTEM = (
    "You are a story-continuity archivist. Extract durable, checkable facts "
    "from approved story text and return them as strict JSON. Never invent "
    "facts the text does not support; prefer fewer, high-confidence facts."
)


def _existing_entity_names(project_id: str) -> List[str]:
    """Distinct display names of the project's APPROVED facts (order-stable),
    handed to the prompt so the model reuses canonical names."""
    names: List[str] = []
    seen: set = set()
    for fact in canon_service.list_approved(project_id):
        name = fact.get("entity_name")
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _normalize_ws(s: str) -> str:
    return " ".join(s.split())


def _quote_matches(quote: str, source_text: str) -> bool:
    """True iff ``quote`` appears in ``source_text``. Exact substring first,
    then a whitespace-collapsed containment so reflowed spacing/newlines don't
    falsely flag an otherwise-verbatim quote. An empty quote never matches."""
    if not quote or not source_text:
        return False
    if quote in source_text:
        return True
    return _normalize_ws(quote) in _normalize_ws(source_text)


def extract_facts(
    project_id: str,
    source_text: str,
    source_ref: str,
    source_kind: SourceKind,
    *,
    job_id: Optional[str] = None,
) -> List[dict]:
    """Extract PROPOSED canon facts from ``source_text`` and queue them.

    Returns the list of stored proposed-fact dicts (may be empty if the model
    found nothing durable). Raises on a provider error or unparseable response
    — a silent empty return would be indistinguishable from "no facts" and hide
    breakage. Individual malformed facts are skipped-and-logged, not fatal.
    Never approves: every fact lands ``status=proposed`` regardless of what the
    model claims.
    """
    # Defense in depth (downstream of the citation strip): scrub any leaked
    # bare-ObjectId / cite debris from the prose and ref BEFORE they reach the
    # SOURCE(...) block, so canon.extraction never embeds a raw ObjectId.
    source_text = _scrub_leaked_ids(source_text or "", project_id)
    source_ref = _scrub_leaked_ids(source_ref or "", project_id)
    existing = _existing_entity_names(project_id)

    provider = get_provider(model="sonnet", effort="high")
    resp = provider.chat(
        prompt=canon_extraction_prompt(source_text, source_ref, existing),
        system_prompt=_EXTRACTION_SYSTEM,
        workflow="canon.extraction",
        project_id=project_id,
        job_id=job_id,
        allowed_tools=[],
        max_turns=1,
    )
    if getattr(resp, "is_error", False):
        raise RuntimeError(
            f"canon extraction provider error: {(resp.content or '')[:200]}"
        )

    # Ledger row for THIS extraction call (set by the provider after recording);
    # stamped onto every fact it proposes so approve/reject can record the
    # decision back on it (Task 9.5).
    ledger_entry_id = getattr(resp, "ledger_entry_id", None)

    data = ClaudeCliProvider.extract_json(resp.content)  # raises ValueError on garbage
    if "facts" not in data:
        # Valid JSON without the contract key is still a contract violation —
        # treating it as zero facts would be indistinguishable from a clean
        # extraction (and billed). An explicit {"facts": []} stays legitimate.
        raise ValueError("canon extraction: response missing 'facts' key")
    raw_facts = data["facts"]
    if not isinstance(raw_facts, list):
        raise ValueError("canon extraction: response 'facts' is not a list")

    proposed: List[dict] = []
    for raw in raw_facts:
        if not isinstance(raw, dict):
            continue
        # Per-fact resilience: ANY malformed field from the model (wrong types
        # included — AttributeError/TypeError, not just ValueError) skips only
        # that fact, never the whole billed batch. Optional string fields are
        # isinstance-coerced first so a bad quote/entity_name doesn't cost a
        # fact whose text is fine.
        try:
            text = raw.get("text")
            if not isinstance(text, str) or not text.strip():
                logger.warning(
                    "canon extraction skipped fact without prose text: %r", raw)
                continue
            text = text.strip()
            # A fact whose entire "prose" is a bare ObjectId is leaked-marker
            # debris, not a durable fact — skip it (GW3.6 slice 1a).
            if _OBJECTID_ONLY_RE.match(text):
                logger.warning(
                    "canon extraction skipped ObjectId-only fact text: %r", text)
                continue

            try:
                entity_type = EntityType(raw.get("entity_type", "other"))
            except (ValueError, TypeError):
                entity_type = EntityType.OTHER
            try:
                importance = Importance(raw.get("importance", "normal"))
            except (ValueError, TypeError):
                importance = Importance.NORMAL

            effective_from = raw.get("effective_from")
            if not isinstance(effective_from, int) or isinstance(effective_from, bool):
                effective_from = None

            quote = raw.get("quote")
            if not isinstance(quote, str):
                quote = ""  # unverifiable, but the fact itself survives
            # An ObjectId-only quote is leaked debris, never a real supporting
            # quote — drop it (the fact still survives, unverified).
            elif _OBJECTID_ONLY_RE.match(quote.strip()):
                quote = ""
            verified = _quote_matches(quote, source_text)

            entity_name = raw.get("entity_name")
            if not isinstance(entity_name, str) or not entity_name.strip():
                entity_name = None

            stored = canon_service.propose_fact(
                project_id,
                entity_type,
                text,
                entity_name=entity_name,
                importance=importance,
                effective_from=effective_from,
                source=FactSource(kind=source_kind, ref=source_ref, quote=quote),
                quote_verified=verified,
                ledger_entry_id=ledger_entry_id,
            )
        except Exception:
            # e.g. a JSON-blob text the model slipped in, or a field shape the
            # coercions above didn't anticipate — reject that one fact, keep
            # extracting the rest (never fatal to the batch).
            logger.warning("canon extraction skipped invalid fact: %r", raw,
                           exc_info=True)
            continue
        proposed.append(stored)

    return proposed
