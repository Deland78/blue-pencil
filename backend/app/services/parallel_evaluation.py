"""Parallel dimension evaluation service.

Spawns 5 CLI processes (one per evaluation dimension), parses their
JSON results, merges them into a single MergedReview, and determines
which dimensions need revision.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from app.models.calibration import EvalDimension
from app.models.dimension_review import DimensionIssue, DimensionReview, MergedReview
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider

# Stable reference to the real static method — test patches on
# ClaudeCliProvider (for evaluate_dimension) must not break
# parse_dimension_review which needs real JSON extraction.
_extract_json = ClaudeCliProvider.extract_json

from app.services.context_assembly import assemble_dimension_context
from app.services.dimension_prompts import (
    DIMENSION_CONFIG,
    build_editor_system_prompt,
    build_editor_user_prompt,
    build_evaluator_system_prompt,
    build_evaluator_user_prompt,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_THRESHOLD: float = 7.0
MAX_REVISION_CYCLES: int = 2
_ALL_DIMENSIONS: list[str] = [d.value for d in EvalDimension]


# ---------------------------------------------------------------------------
# parse_dimension_review
# ---------------------------------------------------------------------------
def parse_dimension_review(dimension_key: str, raw_response: str) -> DimensionReview:
    """Parse a raw LLM response into a DimensionReview.

    Uses ClaudeCliProvider.extract_json() to pull JSON from the response.
    On parse failure, returns a fallback review with score=5.0 and
    a parse-failure issue.
    """
    try:
        data = _extract_json(raw_response)
    except (ValueError, TypeError) as exc:
        logger.warning("Failed to parse dimension review for %s: %s", dimension_key, exc)
        return DimensionReview(
            dimension=EvalDimension(dimension_key),
            score=5.0,
            issues=[DimensionIssue(
                description=f"Failed to parse evaluator response: {exc}",
                severity="major",
            )],
            summary=f"Parse failure for {dimension_key} evaluation.",
        )

    # Filter issues to only include dicts, strengths to only include strings
    raw_issues = data.get("issues", [])
    raw_strengths = data.get("strengths", [])

    issues: list[DimensionIssue] = []
    for item in raw_issues:
        if isinstance(item, dict):
            issues.append(DimensionIssue(
                description=item.get("description", str(item)),
                severity=item.get("severity", "minor"),
                line_hint=item.get("line_hint", ""),
            ))
        elif isinstance(item, str):
            # LLM sometimes returns plain string issues
            issues.append(DimensionIssue(description=item, severity="minor"))

    strengths = [s for s in raw_strengths if isinstance(s, str)]

    return DimensionReview(
        dimension=EvalDimension(dimension_key),
        score=data.get("score", 5.0),
        issues=issues,
        strengths=strengths,
        summary=data.get("summary", ""),
    )


# ---------------------------------------------------------------------------
# merge_dimension_reviews
# ---------------------------------------------------------------------------
def merge_dimension_reviews(
    reviews: list[DimensionReview],
    threshold: float = DEFAULT_THRESHOLD,
) -> MergedReview:
    """Merge multiple dimension reviews into a single MergedReview.

    Identifies below-threshold dimensions (score < threshold, strictly less
    than) and builds revision feedback that includes:
    - Failing dimensions: issues to fix
    - Passing dimensions: strengths to preserve (so the writer can resolve
      cross-dimension tensions)
    """
    dimension_scores: dict[str, float] = {}
    all_issues: list[dict] = []
    all_strengths: list[dict] = []
    revision_dimensions: list[str] = []
    feedback_parts: list[str] = []
    preserve_parts: list[str] = []

    for review in reviews:
        dim_key = review.dimension.value
        dimension_scores[dim_key] = review.score

        for issue in review.issues:
            all_issues.append({
                "dimension": dim_key,
                "severity": issue.severity,
                "description": issue.description,
                "line_hint": issue.line_hint,
            })

        for strength in review.strengths:
            all_strengths.append({
                "dimension": dim_key,
                "strength": strength,
            })

        if review.score < threshold:
            revision_dimensions.append(dim_key)
            dim_name = DIMENSION_CONFIG.get(dim_key, {}).get("name", dim_key)
            issue_lines = [
                f"  - [{issue.severity}] {issue.description}"
                for issue in review.issues
            ]
            block = f"### {dim_name} ({review.score}/10)\n"
            block += f"Summary: {review.summary}\n"
            if issue_lines:
                block += "Issues:\n" + "\n".join(issue_lines)
            feedback_parts.append(block)
        else:
            if review.strengths:
                dim_name = DIMENSION_CONFIG.get(dim_key, {}).get("name", dim_key)
                strength_lines = [f"  - {s}" for s in review.strengths]
                block = f"### {dim_name} ({review.score}/10)\n"
                block += "Strengths:\n" + "\n".join(strength_lines)
                preserve_parts.append(block)

    scores = list(dimension_scores.values())
    average_score = sum(scores) / len(scores) if scores else 0.0

    needs_revision = len(revision_dimensions) > 0

    combined = ""
    if feedback_parts:
        combined = "## REVISE — Fix these dimensions:\n\n" + "\n\n".join(feedback_parts)
    if preserve_parts and feedback_parts:
        combined += "\n\n## PRESERVE — These dimensions scored well. Do NOT degrade them:\n\n"
        combined += "\n\n".join(preserve_parts)

    revision_feedback = combined

    return MergedReview(
        dimension_scores=dimension_scores,
        average_score=average_score,
        all_issues=all_issues,
        all_strengths=all_strengths,
        needs_revision=needs_revision,
        revision_dimensions=revision_dimensions,
        revision_feedback=revision_feedback,
    )


# ---------------------------------------------------------------------------
# consolidate_editorial_feedback
# ---------------------------------------------------------------------------
def _format_reviews_for_editor(reviews: list[DimensionReview]) -> str:
    """Format all dimension reviews into a readable block for the editor."""
    parts: list[str] = []
    for review in reviews:
        dim_name = DIMENSION_CONFIG.get(
            review.dimension.value, {},
        ).get("name", review.dimension.value)
        lines = [f"### {dim_name} — {review.score}/10"]
        lines.append(f"Summary: {review.summary}")
        if review.strengths:
            lines.append("Strengths:")
            for s in review.strengths:
                lines.append(f"  - {s}")
        if review.issues:
            lines.append("Issues:")
            for issue in review.issues:
                lines.append(f"  - [{issue.severity}] {issue.description}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def consolidate_editorial_feedback(
    merged: MergedReview,
    reviews: list[DimensionReview],
    draft_text: str,
) -> MergedReview:
    """Run an editor consolidation call to reconcile the five dimension reviews.

    Replaces the mechanical ``revision_feedback`` in *merged* with a unified
    editorial letter produced by a Sonnet call that reads all five reviews
    plus the passage.  If the editor call fails, the original mechanical
    feedback is kept as a fallback.

    Returns the same MergedReview with ``revision_feedback`` overwritten.
    """
    if not merged.needs_revision:
        return merged

    provider = get_provider(model="sonnet", effort="high", timeout=300)

    system_prompt = build_editor_system_prompt()
    reviews_text = _format_reviews_for_editor(reviews)
    user_prompt = build_editor_user_prompt(reviews_text, draft_text)

    response = provider.chat(
        user_prompt,
        system_prompt=system_prompt,
        allowed_tools=[],
        max_turns=1,
        workflow="eval.editor_consolidation",
    )

    if response.is_error:
        logger.error(
            "Editor consolidation failed, falling back to mechanical merge: %s",
            response.content[:200],
        )
        return merged

    merged.revision_feedback = response.content
    merged.total_input_tokens += response.input_tokens
    merged.total_output_tokens += response.output_tokens
    merged.total_cost_usd += response.cost_for_totals()
    return merged


# ---------------------------------------------------------------------------
# evaluate_dimension
# ---------------------------------------------------------------------------
def evaluate_dimension(
    dimension_key: str,
    *,
    draft_text: str,
    genres: list[str],
    project_id: str,
    chapter_number: int,
    provider: Optional[ClaudeCliProvider] = None,
    contract: Optional[dict] = None,
) -> tuple[DimensionReview, dict]:
    """Evaluate a single dimension by calling the Claude CLI.

    Creates a ClaudeCliProvider if none is supplied. Returns a tuple of
    (DimensionReview, metadata_dict) with token counts and cost.

    When a chapter contract is provided, the relevant contract sections
    are injected into the calibration context for this dimension.
    """
    if provider is None:
        provider = get_provider(model="sonnet", effort="high", timeout=600)

    # Cap draft text to avoid oversized prompts. Evaluators need to read
    # the content, not process every byte of a huge JSON outline.
    _MAX_DRAFT_CHARS = 40_000  # ~10K tokens — generous for any chapter
    eval_draft = draft_text
    if len(draft_text) > _MAX_DRAFT_CHARS:
        eval_draft = (
            draft_text[:_MAX_DRAFT_CHARS]
            + f"\n\n[... truncated — {len(draft_text) - _MAX_DRAFT_CHARS} chars omitted ...]"
        )
        logger.info(
            "Draft text truncated for %s evaluation: %d -> %d chars",
            dimension_key, len(draft_text), _MAX_DRAFT_CHARS,
        )

    # Assemble calibration context for this dimension
    calibration_context = assemble_dimension_context(
        dimension=dimension_key,
        genres=genres,
        project_id=project_id,
        chapter_number=chapter_number,
        draft_text=eval_draft,
    )

    # Inject contract criteria relevant to this dimension
    if contract:
        from app.services.contract_service import format_contract_for_evaluator
        contract_ctx = format_contract_for_evaluator(contract, dimension_key)
        if contract_ctx:
            calibration_context = (
                f"{calibration_context}\n\n{contract_ctx}"
                if calibration_context
                else contract_ctx
            )

    system_prompt = build_evaluator_system_prompt(
        dimension_key, calibration_context=calibration_context,
    )
    user_prompt = build_evaluator_user_prompt(dimension_key, eval_draft)

    response = provider.chat(
        user_prompt,
        system_prompt=system_prompt,
        allowed_tools=[],
        max_turns=1,
        workflow=f"eval.{dimension_key}",
    )

    meta = {
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        # summable float (None-cost coerced) — this meta feeds the += totals
        "cost_usd": response.cost_for_totals(),
    }

    if response.is_error:
        logger.error(
            "CLI error for dimension %s: %s", dimension_key, response.content[:200],
        )
        review = DimensionReview(
            dimension=EvalDimension(dimension_key),
            score=5.0,
            issues=[DimensionIssue(
                description=f"CLI error: {response.content[:200]}",
                severity="major",
            )],
            summary=f"Evaluation failed for {dimension_key}.",
        )
        return review, meta

    review = parse_dimension_review(dimension_key, response.content)
    return review, meta


# ---------------------------------------------------------------------------
# evaluate_all_dimensions
# ---------------------------------------------------------------------------
def evaluate_all_dimensions(
    *,
    draft_text: str,
    genres: list[str],
    project_id: str,
    chapter_number: int,
    threshold: float = DEFAULT_THRESHOLD,
    dimensions: Optional[list[str]] = None,
    contract: Optional[dict] = None,
) -> MergedReview:
    """Run all dimension evaluators in parallel and merge results.

    Each thread creates its own ClaudeCliProvider -- no shared provider.
    On thread exception, a fallback DimensionReview with score=5.0 is used.

    When a chapter contract is provided, it is passed to each evaluator
    so that dimension-relevant contract sections are included in the
    evaluation context.
    """
    dims = dimensions or _ALL_DIMENSIONS

    reviews: list[DimensionReview] = []
    total_input_tokens = 0
    total_output_tokens = 0
    total_cost_usd = 0.0

    def _eval_with_event_loop(dim: str) -> tuple[DimensionReview, dict]:
        """Wrapper that gives each thread its own event loop.

        A library called from a ThreadPoolExecutor thread whose sync methods
        internally use ``asyncio.get_event_loop()`` + ``run_until_complete()``
        fails because the thread inherits the main thread's running loop.
        Setting a fresh loop per thread fixes the 'Timeout context manager
        should be used inside a task' error.
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return evaluate_dimension(
                dimension_key=dim,
                draft_text=draft_text,
                genres=genres,
                project_id=project_id,
                chapter_number=chapter_number,
                contract=contract,
            )
        finally:
            loop.close()

    with ThreadPoolExecutor(max_workers=len(dims)) as pool:
        futures = {
            pool.submit(_eval_with_event_loop, dim): dim
            for dim in dims
        }

        for future in as_completed(futures):
            dim = futures[future]
            try:
                review, meta = future.result()
                reviews.append(review)
                total_input_tokens += meta.get("input_tokens", 0)
                total_output_tokens += meta.get("output_tokens", 0)
                total_cost_usd += meta.get("cost_usd", 0.0)  # built via cost_for_totals()
            except Exception as exc:
                logger.error(
                    "Exception in dimension evaluator %s: %s", dim, exc,
                )
                reviews.append(DimensionReview(
                    dimension=EvalDimension(dim),
                    score=5.0,
                    issues=[DimensionIssue(
                        description=f"Evaluator thread failed: {exc}",
                        severity="major",
                    )],
                    summary=f"Thread failure for {dim}.",
                ))

    merged = merge_dimension_reviews(reviews, threshold=threshold)
    merged.total_input_tokens = total_input_tokens
    merged.total_output_tokens = total_output_tokens
    merged.total_cost_usd = total_cost_usd

    # Editor consolidation: reconcile contradictions across dimensions
    merged = consolidate_editorial_feedback(merged, reviews, draft_text)

    return merged
