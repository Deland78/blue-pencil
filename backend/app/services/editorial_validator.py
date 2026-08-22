"""
Validation and parsing utilities for editorial reviews.

Handles JSON parsing, validation against Pydantic schemas, and
graceful fallback for malformed responses.
"""

import json
import logging
import re
from typing import Union, Dict, Any
from pydantic import ValidationError

from app.models.editorial import ConceptReview, OutlineReview, ChapterReview

logger = logging.getLogger(__name__)

# Keys LLMs commonly wrap review responses in
_REVIEW_WRAPPER_KEYS = {
    "conceptreview", "concept_review", "outlinereview", "outline_review",
    "chapterreview", "chapter_review", "review", "result", "data", "output", "response",
}


def _unwrap_review(data: dict) -> dict:
    """Unwrap if LLM wrapped the review in a container key like {'ConceptReview': {...}}."""
    if len(data) == 1:
        key = next(iter(data))
        if key.lower().replace("_", "").replace("-", "") in {
            k.replace("_", "") for k in _REVIEW_WRAPPER_KEYS
        } and isinstance(data[key], dict):
            logger.info(f"Unwrapping review from container key: '{key}'")
            return data[key]
    return data


def _extract_json_text(response_text: str) -> str | None:
    """
    Try to extract a JSON object from an LLM response that may include prose or code fences.
    """
    if not response_text:
        return None

    # ```json ... ```
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", response_text, re.S)
    if fenced:
        return fenced.group(1)

    # First/last brace heuristic
    start = response_text.find("{")
    end = response_text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return response_text[start:end + 1]
    return None


def _coerce_review_data(data: dict) -> dict:
    """Coerce Opus's richer review JSON to match Pydantic model expectations.

    Opus tends to return structured objects where simpler models expect strings:
    - strengths: [{area, comment}] → ["area: comment"]
    - issues: [{area, concern, recommendation}] → [{issue, evidence, fix}]
    - rewrite_priorities: [{priority, item}] → ["item"]
    - per_criterion_scores: {name: {score: float, comment}} → {name: {criterion, score: int, comment}}
    - overall_rating: float → int
    """
    # overall_rating: float → int
    if "overall_rating" in data:
        try:
            data["overall_rating"] = int(round(float(data["overall_rating"])))
        except Exception:
            pass

    # strengths: List[dict] → List[str]
    strengths = data.get("strengths")
    if isinstance(strengths, list):
        coerced = []
        for item in strengths:
            if isinstance(item, str):
                coerced.append(item)
            elif isinstance(item, dict):
                # {area: "...", comment: "..."} → "area: comment"
                area = item.get("area", item.get("strength", ""))
                comment = item.get("comment", item.get("detail", item.get("description", "")))
                coerced.append(f"{area}: {comment}" if area else str(comment or item))
            else:
                coerced.append(str(item))
        data["strengths"] = coerced

    # issues: List[dict] → List[{issue, evidence, fix}]
    # Opus may use varied field names; map to CritiqueIssue shape.
    _ISSUE_KEYS = ("issue", "area", "problem", "concern", "weakness")
    _EVIDENCE_KEYS = ("evidence", "detail", "concern", "example", "context")
    _FIX_KEYS = ("fix", "recommendation", "suggestion", "action", "resolution")

    issues = data.get("issues")
    if isinstance(issues, list):
        coerced = []
        for item in issues:
            if isinstance(item, dict):
                # Already in correct form?
                if "issue" in item and "evidence" in item and "fix" in item:
                    coerced.append(item)
                    continue
                # Map issue field
                issue_val = ""
                for k in _ISSUE_KEYS:
                    if item.get(k):
                        issue_val = item[k]
                        break
                # Map evidence field (skip the key already used for issue)
                evidence_val = ""
                for k in _EVIDENCE_KEYS:
                    if item.get(k) and item[k] != issue_val:
                        evidence_val = item[k]
                        break
                # Map fix field
                fix_val = ""
                for k in _FIX_KEYS:
                    if item.get(k):
                        fix_val = item[k]
                        break
                coerced.append({
                    "issue": issue_val or str(item),
                    "evidence": evidence_val or issue_val or str(item),
                    "fix": fix_val or "No fix suggested",
                })
            elif isinstance(item, str):
                coerced.append({
                    "issue": item,
                    "evidence": item,
                    "fix": "No fix suggested",
                })
            else:
                coerced.append({
                    "issue": str(item),
                    "evidence": str(item),
                    "fix": "No fix suggested",
                })
        data["issues"] = coerced

    # rewrite_priorities: List[dict] → List[str]
    priorities = data.get("rewrite_priorities")
    if isinstance(priorities, list):
        coerced = []
        for item in priorities:
            if isinstance(item, str):
                coerced.append(item)
            elif isinstance(item, dict):
                coerced.append(item.get("item", item.get("description", str(item))))
            else:
                coerced.append(str(item))
        data["rewrite_priorities"] = coerced

    # revision_suggestions: same pattern (used by OutlineReview)
    suggestions = data.get("revision_suggestions")
    if isinstance(suggestions, list):
        coerced = []
        for item in suggestions:
            if isinstance(item, str):
                coerced.append(item)
            elif isinstance(item, dict):
                coerced.append(item.get("suggestion", item.get("item", str(item))))
            else:
                coerced.append(str(item))
        data["revision_suggestions"] = coerced

    # overall_assessment: dict → str (OutlineReview / ChapterReview)
    oa = data.get("overall_assessment")
    if isinstance(oa, dict):
        # Extract the text portion from {rating: ..., description/summary/assessment: ...}
        for k in ("description", "summary", "assessment", "comment", "text"):
            if k in oa and isinstance(oa[k], str):
                data["overall_assessment"] = oa[k]
                break
        else:
            # Combine rating + any string value
            parts = [str(v) for v in oa.values() if isinstance(v, str)]
            data["overall_assessment"] = " ".join(parts) if parts else str(oa)

    # Quality score fields: dict → int (extract 'rating' or 'score')
    _SCORE_FIELDS = (
        "structure_quality", "pacing_quality", "prose_quality", "character_authenticity",
    )
    for field in _SCORE_FIELDS:
        val = data.get(field)
        if isinstance(val, dict):
            for k in ("rating", "score", "value"):
                if k in val:
                    try:
                        data[field] = int(round(float(val[k])))
                    except (ValueError, TypeError):
                        pass
                    break

    # continuity_concerns / continuity_flags: List[dict] → List[str]
    for field in ("continuity_concerns", "continuity_flags"):
        items = data.get(field)
        if isinstance(items, list):
            coerced = []
            for item in items:
                if isinstance(item, str):
                    coerced.append(item)
                elif isinstance(item, dict):
                    # Extract 'concern', 'flag', 'issue', or first string value
                    for k in ("concern", "flag", "issue", "description", "text"):
                        if k in item and isinstance(item[k], str):
                            coerced.append(item[k])
                            break
                    else:
                        coerced.append(str(item))
                else:
                    coerced.append(str(item))
            data[field] = coerced

    # revision_priorities: List[dict] → List[str] (ChapterReview)
    rev_priorities = data.get("revision_priorities")
    if isinstance(rev_priorities, list):
        coerced = []
        for item in rev_priorities:
            if isinstance(item, str):
                coerced.append(item)
            elif isinstance(item, dict):
                coerced.append(item.get("priority", item.get("item", item.get("description", str(item)))))
            else:
                coerced.append(str(item))
        data["revision_priorities"] = coerced

    # issues: default to empty list if missing (LLM sometimes omits)
    if "issues" not in data:
        data["issues"] = []

    # per_criterion_scores: normalize each entry
    pcs = data.get("per_criterion_scores")
    if isinstance(pcs, dict):
        normalized = {}
        for name, val in pcs.items():
            if isinstance(val, dict):
                # Ensure 'criterion' field exists
                if "criterion" not in val:
                    val["criterion"] = name.replace("_", " ").title()
                # Coerce score to int
                if "score" in val:
                    try:
                        val["score"] = int(round(float(val["score"])))
                    except Exception:
                        pass
                normalized[name] = val
            else:
                # Bare number → wrapped dict
                try:
                    score_val = int(round(float(val)))
                except Exception:
                    score_val = val
                normalized[name] = {
                    "criterion": name.replace("_", " ").title(),
                    "score": score_val,
                    "comment": "Not provided",
                }
        data["per_criterion_scores"] = normalized

    return data


def parse_concept_review(response_text: str, fallback_to_dict: bool = True) -> Union[ConceptReview, Dict[str, Any]]:
    """
    Parse and validate a concept review response.

    Args:
        response_text: Raw response text from the LLM
        fallback_to_dict: If validation fails, return raw dict instead of raising

    Returns:
        ConceptReview object if validation succeeds, or dict if fallback enabled

    Raises:
        ValidationError: If validation fails and fallback_to_dict=False
        json.JSONDecodeError: If response is not valid JSON and fallback enabled
    """
    raw_json = _extract_json_text(response_text) or response_text
    try:
        # Try to parse JSON
        response_data = json.loads(raw_json)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse review as JSON: {str(e)}")
        if fallback_to_dict:
            # Return raw text as dict
            return {"raw_feedback": response_text, "parse_error": str(e)}
        raise

    # Unwrap if LLM wrapped in a container key
    if isinstance(response_data, dict):
        response_data = _unwrap_review(response_data)

    # Coerce Opus's richer JSON shapes to match Pydantic models
    if isinstance(response_data, dict):
        response_data = _coerce_review_data(response_data)

    try:
        review = ConceptReview(**response_data)
        logger.info(f"Concept review validated successfully. Score: {review.overall_rating}")
        return review
    except ValidationError as e:
        logger.warning(f"Concept review validation failed: {str(e)}")
        if fallback_to_dict:
            logger.debug(f"Validation errors: {e.errors()}")
            response_data["_validation_errors"] = [
                {"field": err["loc"][0], "error": err["msg"]} for err in e.errors()
            ]
            return response_data
        raise


def parse_outline_review(response_text: str, fallback_to_dict: bool = True) -> Union[OutlineReview, Dict[str, Any]]:
    """
    Parse and validate an outline review response.

    Args:
        response_text: Raw response text from the LLM
        fallback_to_dict: If validation fails, return raw dict instead of raising

    Returns:
        OutlineReview object if validation succeeds, or dict if fallback enabled
    """
    raw_json = _extract_json_text(response_text) or response_text
    try:
        response_data = json.loads(raw_json)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse outline review as JSON: {str(e)}")
        if fallback_to_dict:
            return {"raw_feedback": response_text, "parse_error": str(e)}
        raise

    if isinstance(response_data, dict):
        response_data = _unwrap_review(response_data)
        response_data = _coerce_review_data(response_data)

    try:
        review = OutlineReview(**response_data)
        logger.info("Outline review validated successfully.")
        return review
    except ValidationError as e:
        logger.warning(f"Outline review validation failed: {str(e)}")
        if fallback_to_dict:
            logger.debug(f"Validation errors: {e.errors()}")
            response_data["_validation_errors"] = [
                {"field": err["loc"][0], "error": err["msg"]} for err in e.errors()
            ]
            return response_data
        raise


def parse_chapter_review(response_text: str, fallback_to_dict: bool = True) -> Union[ChapterReview, Dict[str, Any]]:
    """
    Parse and validate a chapter review response.

    Args:
        response_text: Raw response text from the LLM
        fallback_to_dict: If validation fails, return raw dict instead of raising

    Returns:
        ChapterReview object if validation succeeds, or dict if fallback enabled
    """
    raw_json = _extract_json_text(response_text) or response_text
    try:
        response_data = json.loads(raw_json)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse chapter review as JSON: {str(e)}")
        if fallback_to_dict:
            return {"raw_feedback": response_text, "parse_error": str(e)}
        raise

    if isinstance(response_data, dict):
        response_data = _unwrap_review(response_data)
        response_data = _coerce_review_data(response_data)

    try:
        review = ChapterReview(**response_data)
        logger.info("Chapter review validated successfully.")
        return review
    except ValidationError as e:
        logger.warning(f"Chapter review validation failed: {str(e)}")
        if fallback_to_dict:
            logger.debug(f"Validation errors: {e.errors()}")
            response_data["_validation_errors"] = [
                {"field": err["loc"][0], "error": err["msg"]} for err in e.errors()
            ]
            return response_data
        raise


def analyze_score_distribution(reviews: list[Union[ConceptReview, Dict]]) -> Dict[str, Any]:
    """
    Analyze score distribution across multiple reviews.

    Useful for detecting if reviewer is too harsh or too lenient.

    Args:
        reviews: List of review objects or dicts

    Returns:
        Dict with statistics about score distribution
    """
    scores = []
    for review in reviews:
        if isinstance(review, ConceptReview):
            scores.append(review.overall_rating)
        elif isinstance(review, dict) and "overall_rating" in review:
            scores.append(review["overall_rating"])

    if not scores:
        return {"error": "No scoreable reviews found"}

    return {
        "count": len(scores),
        "mean": sum(scores) / len(scores),
        "median": sorted(scores)[len(scores) // 2],
        "min": min(scores),
        "max": max(scores),
        "typical_5_7_count": sum(1 for s in scores if 5 <= s <= 7),
        "typical_5_7_percent": (sum(1 for s in scores if 5 <= s <= 7) / len(scores)) * 100,
        "exceptional_8_count": sum(1 for s in scores if s == 8),
        "rare_9_plus_count": sum(1 for s in scores if s >= 9),
    }


def validate_evidence_in_reviews(reviews: list[Union[ConceptReview, Dict]]) -> Dict[str, Any]:
    """
    Validate that all reviews with issues include evidence.

    Args:
        reviews: List of review objects or dicts

    Returns:
        Dict with validation results
    """
    total_issues = 0
    issues_with_evidence = 0
    issues_without_evidence = 0

    for review in reviews:
        if isinstance(review, ConceptReview):
            for issue in review.issues:
                total_issues += 1
                if issue.evidence and len(issue.evidence.strip()) > 0:
                    issues_with_evidence += 1
                else:
                    issues_without_evidence += 1
        elif isinstance(review, dict) and "issues" in review:
            for issue in review.get("issues", []):
                total_issues += 1
                if isinstance(issue, dict) and issue.get("evidence"):
                    issues_with_evidence += 1
                else:
                    issues_without_evidence += 1

    return {
        "total_issues": total_issues,
        "with_evidence": issues_with_evidence,
        "without_evidence": issues_without_evidence,
        "evidence_percent": (issues_with_evidence / total_issues * 100) if total_issues > 0 else 0,
        "coverage_status": "GOOD" if total_issues == 0 or (issues_with_evidence / total_issues) >= 0.95 else "NEEDS_IMPROVEMENT",
    }
