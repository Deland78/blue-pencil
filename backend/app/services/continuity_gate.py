"""Continuity verify-and-repair gate (Phase 3, Task 8 — canon-system plan §4 C6).

Runs on AI-GENERATED prose only (writer-authored text must never flow through —
the gate is opt-in via :func:`run_gate`, which only AI-generation targets call;
today the canon-crosscheck path in ``table_pipeline`` is its caller). Cheap-first
routing per FDD §5:

1. SKIP (no provider call, no bill) when the draft is trivially short
   (< :data:`MIN_WORDS` words) or links to no approved canon fact — a gate that
   can find nothing to check must never spend.
2. VERIFY: a Haiku pass flags contradictions against the entity-scoped canon
   block. Flags are validated server-side — a cited ``fact_id`` must exist in the
   scoped canon (hallucinated ids dropped) and the ``draft_quote`` must appear
   verbatim in the draft (unverifiable quotes are demoted to ``ambiguous``,
   never auto-repaired).
3. ESCALATE: any surviving flag re-verifies with Sonnet, whose result REPLACES
   the Haiku flags (cheap first, strong model confirms). No Haiku flags -> done.
4. REPAIR (opt-out via ``repair=False``): each CLEAR flag drives a bounded Sonnet
   rewrite of the flagged sentence ± 1 sentence; the rewritten span is spliced
   back only if it stays within size bounds. AMBIGUOUS flags are reported, never
   repaired. A repair that can't be spliced cleanly is skipped (text untouched,
   flag kept) — the gate never corrupts prose.

Every provider call carries ``project_id`` + ``job_id`` so the ledger attributes
the spend (workflows ``continuity.verify`` / ``continuity.repair``). No billed
calls in tests — the provider factory is monkeypatched with a scripted fake.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from app.models.canon import CanonFact, ContinuityFlag, ContinuityReport, FactStatus
from app.services import canon_service
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.prompts import continuity_repair_prompt, continuity_verify_prompt
from app.services.provider_factory import get_provider

logger = logging.getLogger(__name__)

# Below this word count the draft is a trivial expansion — not worth a billed
# continuity pass.
MIN_WORDS = 100

# A surgical repair must not balloon the located span. The slack (+40) keeps
# very short spans from a false rejection while still catching a model that
# returned the whole draft.
_MAX_REPAIR_GROWTH = 2.0
_REPAIR_LEN_SLACK = 40
# ...nor near-delete it: a repair shorter than this fraction of the original
# span (stripped lengths) is refused — a misbehaving model answering "ok." to a
# 200-char span must not splice (lower bound symmetric with the growth cap).
_MIN_REPAIR_FRACTION = 0.25

_VERIFY_SYSTEM = (
    "You are a story-continuity checker. Compare a draft against established "
    "canon and report only genuine contradictions as strict JSON. A fact merely "
    "being absent from the draft is never a violation."
)
_REPAIR_SYSTEM = (
    "You are a careful line editor. Rewrite only the span you are given so it no "
    "longer contradicts the canon fact, changing as little as possible. Return "
    "the rewritten span verbatim with no commentary."
)

# One sentence chunk INCLUDING its trailing punctuation/whitespace, so
# "".join(_split_sentences(t)) == t exactly (needed for lossless splicing).
_SENTENCE_RE = re.compile(r"[^.!?]*[.!?]+[\"')\]]*\s*|[^.!?]+")


@dataclass
class GateResult:
    """The gate's output: the (possibly repaired) text and its report."""
    report: ContinuityReport
    text: str


def _split_sentences(text: str) -> List[str]:
    """Split ``text`` into sentence chunks whose concatenation is exactly
    ``text`` (trailing punctuation and whitespace stay with each chunk). Used to
    locate a flagged sentence and to bound a repair to that sentence ± 1."""
    if not text:
        return []
    return _SENTENCE_RE.findall(text)


def _sentence_spans(sentences: List[str]) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    pos = 0
    for s in sentences:
        spans.append((pos, pos + len(s)))
        pos += len(s)
    return spans


# Shared with ask-the-canon: one normalizer for every server-side citation
# check (a model that echoes "[fact:<id>]"/"fact:<id>" still resolves to the
# bare id). Behavior identical to the original local helper.
_normalize_fact_id = canon_service.normalize_fact_id


def _validate_flags(raw_flags: object, by_id: dict, draft_text: str) -> List[ContinuityFlag]:
    """Turn the model's raw flags into validated :class:`ContinuityFlag` objects.

    Server-side rules (the model is never trusted): a cited ``fact_id`` must be a
    real scoped fact (else dropped and logged); ``fact_text`` is filled from
    canon (authoritative, not the model); a ``draft_quote`` that is not verbatim
    in the draft demotes the flag to ``ambiguous`` (never auto-repaired). Any
    per-flag error skips only that flag.
    """
    if not isinstance(raw_flags, list):
        raise ValueError("continuity verify: 'flags' is not a list")

    flags: List[ContinuityFlag] = []
    for raw in raw_flags:
        if not isinstance(raw, dict):
            continue
        try:
            fid = _normalize_fact_id(raw.get("fact_id"))
            fact = by_id.get(fid) if fid else None
            if fact is None:
                logger.info("continuity verify dropped hallucinated fact_id: %r",
                            raw.get("fact_id"))
                continue

            quote = raw.get("draft_quote")
            quote = quote if isinstance(quote, str) else ""
            explanation = raw.get("explanation")
            explanation = explanation if isinstance(explanation, str) else ""

            severity = raw.get("severity")
            severity = severity.strip().lower() if isinstance(severity, str) else ""
            severity = "clear" if severity == "clear" else "ambiguous"

            # An unverifiable quote can never be safely auto-repaired.
            if not quote or quote not in draft_text:
                severity = "ambiguous"

            flags.append(ContinuityFlag(
                fact_id=fact.id,
                fact_text=fact.text,
                draft_quote=quote,
                explanation=explanation,
                severity=severity,
            ))
        except Exception:
            logger.warning("continuity verify skipped malformed flag: %r", raw,
                           exc_info=True)
    return flags


def _verify_pass(model: str, effort: str, draft_text: str, canon_block: str,
                 by_id: dict, project_id: str, job_id: Optional[str]) -> List[ContinuityFlag]:
    provider = get_provider(model=model, effort=effort)
    resp = provider.chat(
        prompt=continuity_verify_prompt(draft_text, canon_block),
        system_prompt=_VERIFY_SYSTEM,
        workflow="continuity.verify",
        project_id=project_id,
        job_id=job_id,
        allowed_tools=[],
        max_turns=1,
    )
    if getattr(resp, "is_error", False):
        raise RuntimeError(
            f"continuity verify provider error: {(resp.content or '')[:200]}"
        )
    data = ClaudeCliProvider.extract_json(resp.content)  # raises ValueError on garbage
    if "flags" not in data:
        raise ValueError("continuity verify: response missing 'flags' key")
    return _validate_flags(data["flags"], by_id, draft_text)


def _repair_within_bounds(original_span: str, new_span: str) -> bool:
    """A repaired span must stay within size bounds of the original — a model
    that returned the whole draft (upper bound) or near-deleted the prose
    (lower bound: < 25% of the stripped original, e.g. "ok." for a 200-char
    span) is refused."""
    if len(new_span.strip()) < _MIN_REPAIR_FRACTION * len(original_span.strip()):
        return False
    return len(new_span) <= _MAX_REPAIR_GROWTH * len(original_span) + _REPAIR_LEN_SLACK


def _repair_flag(text: str, flag: ContinuityFlag, project_id: str,
                 job_id: Optional[str]) -> Tuple[str, bool]:
    """Attempt a bounded surgical repair for one CLEAR flag. Returns
    ``(new_text, applied)``; on any failure returns the text unchanged with
    ``applied=False`` (flag kept for the writer) — never raises, never corrupts."""
    quote = flag.draft_quote
    idx = text.find(quote)
    if idx == -1:  # defensive: quote was verified in-text at validation time
        return text, False

    sentences = _split_sentences(text)
    spans = _sentence_spans(sentences)
    si = next((i for i, (a, b) in enumerate(spans) if a <= idx < b), None)
    if si is None:
        return text, False

    lo = max(0, si - 1)
    hi = min(len(sentences), si + 2)
    span_start, span_end = spans[lo][0], spans[hi - 1][1]
    original_span = text[span_start:span_end]

    try:
        provider = get_provider(model="sonnet", effort="high")
        resp = provider.chat(
            prompt=continuity_repair_prompt(original_span, flag.fact_text, quote),
            system_prompt=_REPAIR_SYSTEM,
            workflow="continuity.repair",
            project_id=project_id,
            job_id=job_id,
            allowed_tools=[],
            max_turns=1,
        )
    except Exception:
        logger.warning("continuity repair provider call failed for fact %s",
                       flag.fact_id, exc_info=True)
        return text, False
    if getattr(resp, "is_error", False):
        logger.warning("continuity repair provider error for fact %s", flag.fact_id)
        return text, False

    # Preserve the located span's leading/trailing whitespace so the splice keeps
    # sentence spacing intact regardless of how the model padded its reply.
    core = (resp.content or "").strip()
    lead = original_span[:len(original_span) - len(original_span.lstrip())]
    trail = original_span[len(original_span.rstrip()):]
    new_span = f"{lead}{core}{trail}"

    if not _repair_within_bounds(original_span, new_span):
        logger.warning(
            "continuity repair for fact %s exceeded span bounds (orig %d, new %d) "
            "— skipped, flag kept", flag.fact_id, len(original_span), len(new_span),
        )
        return text, False

    return f"{text[:span_start]}{new_span}{text[span_end:]}", True


def run_gate(project_id: str, text: str, *, scene_ceiling: Optional[int] = None,
             repair: bool = True, job_id: Optional[str] = None,
             fact_ids: Optional[List[str]] = None) -> GateResult:
    """Verify (and optionally repair) an AI-generated draft against canon.

    See the module docstring for the full contract. Returns a :class:`GateResult`
    with the (possibly repaired) text and a :class:`ContinuityReport`.

    Report field semantics (§12 alignment — disambiguated for the Story rail so
    ``flags`` and ``repairs_applied`` are never conflated):

    * ``facts_checked`` — count of entity-scoped approved facts the draft was
      checked against (0 on a SKIP path).
    * ``repairs_applied`` — fact ids whose contradiction was successfully
      auto-repaired IN the returned text. These are the fixed ones; a repaired
      flag is NOT also listed in ``flags``.
    * ``flags`` — CLEAR contradictions that REMAIN unresolved in the returned
      text: a flag whose repair was skipped (unspliceable/out-of-bounds/near-
      deletion) or left a surviving duplicate. After ``repair=True`` these are
      exactly the CLEAR flags the writer must still resolve by hand; with
      ``repair=False`` they are every CLEAR flag (nothing was attempted).
      ``flags`` and ``repairs_applied`` are therefore DISJOINT.
    * ``ambiguous`` — flags demoted to ambiguous (unverifiable quote or the model
      marked them so); reported for the writer, never auto-repaired.

    The human-facing "auto-repair diff citing its canon source" the Story rail
    renders is built from ``(pre-gate draft, returned text, repairs_applied,
    fact.text)`` — ``repairs_applied`` names the fixed facts, ``flags`` the
    still-open ones.

    ``fact_ids`` (GW 3.4 crosscheck §4.2) scopes the pass to EXACTLY those
    approved facts, bypassing the entity-slug derivation entirely (a named fact
    is checked whether or not the draft mentions its entity). Retired / unknown
    ids are dropped; an empty resolved scope is an honest ``facts_checked=0``
    report with NO provider call. When ``fact_ids is None`` the behavior is
    unchanged (the SKIP-2 union below). SKIP-1 (too short) applies either way.
    """
    text = text or ""

    # SKIP 1: trivially short — not worth a billed pass.
    if len(text.split()) < MIN_WORDS:
        return GateResult(ContinuityReport(facts_checked=0), text)

    if fact_ids is not None:
        # Explicit scope (crosscheck): check EXACTLY the named approved facts, no
        # slug derivation, no nameless-global fold-in. A non-approved / unknown id
        # is silently dropped; an empty resolved scope never bills.
        scoped = []
        for fid in fact_ids:
            doc = canon_service.get_fact(fid)
            if doc is None or doc.get("status") != FactStatus.APPROVED.value:
                continue
            scoped.append(CanonFact.model_validate(doc))
        by_id = {f.id: f for f in scoped}
        if not scoped:
            return GateResult(ContinuityReport(facts_checked=0), text)
        canon_block = canon_service.render_facts_block(scoped)
        return _verify_and_repair(project_id, text, scoped, by_id, canon_block,
                                  repair=repair, job_id=job_id)

    # SKIP 2: no canon to check against. The checked set is the UNION of
    # name-matched entity facts AND the project's nameless/global facts (world
    # rules, timeline events, style guardrails — entity_slug None). Nameless
    # facts have no display name to match in the draft, so they must ALWAYS be
    # checked; skipping them meant a draft that named no canon entity was
    # checked against ZERO facts. (Pronoun-referenced named entities remain out
    # of scope — a harder NLP problem.)
    slugs = canon_service.entity_slugs_in_text(project_id, text)
    named: List[CanonFact] = (
        canon_service.facts_for_entities(project_id, slugs, scene_ceiling)
        if slugs else []
    )
    by_id = {f.id: f for f in named}
    for f in canon_service.global_facts(project_id, scene_ceiling):
        by_id.setdefault(f.id, f)
    scoped: List[CanonFact] = list(by_id.values())
    if not scoped:
        return GateResult(ContinuityReport(facts_checked=0), text)

    # Block mirrors the checked set: entity-scoped lines PLUS the nameless
    # globals (include_global), so every fact in by_id is visible to the model.
    canon_block = canon_service.render_canon_block(
        project_id, scene_ceiling=scene_ceiling, entity_slugs=slugs,
        include_global=True)

    return _verify_and_repair(project_id, text, scoped, by_id, canon_block,
                              repair=repair, job_id=job_id)


def _verify_and_repair(project_id: str, text: str, scoped: List[CanonFact],
                       by_id: dict, canon_block: str, *, repair: bool,
                       job_id: Optional[str]) -> GateResult:
    """Shared VERIFY -> ESCALATE -> (optional) REPAIR core, over an
    already-resolved checked set (``scoped`` / ``by_id`` / ``canon_block``). Both
    the entity-scoped path and the explicit ``fact_ids`` scope funnel here so the
    verify/repair/report contract is identical. See :func:`run_gate`."""
    # VERIFY (Haiku) -> ESCALATE (Sonnet) on any surviving flag.
    flags = _verify_pass("haiku", "low", text, canon_block, by_id, project_id, job_id)
    if flags:
        flags = _verify_pass("sonnet", "high", text, canon_block, by_id,
                             project_id, job_id)

    clear = [f for f in flags if f.severity == "clear"]
    ambiguous = [f for f in flags if f.severity != "clear"]

    # ``flags`` and ``repairs_applied`` are DISJOINT (see the docstring): a flag
    # whose repair fully landed moves to ``repairs_applied`` and is REMOVED from
    # the reported ``flags``; every other CLEAR flag (repair skipped, out of
    # bounds, or a surviving duplicate) stays in ``flags`` for the writer. With
    # repair=False nothing was attempted, so every CLEAR flag is reported open.
    repairs_applied: List[str] = []
    remaining: List[ContinuityFlag] = list(clear)
    if repair:
        remaining = []
        for flag in clear:
            text, applied = _repair_flag(text, flag, project_id, job_id)
            if not applied:
                remaining.append(flag)
                continue
            # Honest accounting: the splice fixed ONE occurrence of the quote;
            # if the contradiction survives verbatim elsewhere (duplicated
            # sentence) the report must not claim it repaired — the flag stays
            # for the writer instead (kept in flags, NOT in repairs_applied).
            if flag.draft_quote and flag.draft_quote in text:
                logger.warning(
                    "continuity repair for fact %s left a surviving duplicate "
                    "of the flagged quote — not counted as repaired, flag kept",
                    flag.fact_id,
                )
                remaining.append(flag)
                continue
            repairs_applied.append(flag.fact_id)

    report = ContinuityReport(
        facts_checked=len(scoped),
        flags=remaining,
        ambiguous=ambiguous,
        repairs_applied=repairs_applied,
    )
    return GateResult(report, text)
