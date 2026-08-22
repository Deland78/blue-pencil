"""Tests for review + issue models (Phase 2, Task 1).

Reviews carry an editorial letter and a scorecard; issues carry a severity, an
optional text anchor, a proposed fix, and a lifecycle state. Both persist with
Mongo's ``_id`` alias like the Phase-1 document models.
"""
from datetime import datetime

import pytest
from pydantic import ValidationError

from app.models.review import (
    IssueAnchor,
    IssueState,
    Review,
    ReviewIssue,
    ScoreEntry,
    Severity,
)


def test_score_bounds_reject_out_of_range():
    # in-range scores are fine, including the endpoints
    assert ScoreEntry(dimension="pacing", score=1, anchor_sentence="s", move_up="m").score == 1
    assert ScoreEntry(dimension="pacing", score=10, anchor_sentence="s", move_up="m").score == 10
    for bad in (0, 11, -3):
        with pytest.raises(ValidationError):
            ScoreEntry(dimension="pacing", score=bad, anchor_sentence="s", move_up="m")


def test_anchor_offsets_validated():
    # start must be >= 0 and end must be >= start
    ok = IssueAnchor(block_id="b1", start=0, end=0, matched_text="")
    assert ok.end == ok.start
    with pytest.raises(ValidationError):
        IssueAnchor(block_id="b1", start=-1, end=3, matched_text="abc")
    with pytest.raises(ValidationError):
        IssueAnchor(block_id="b1", start=5, end=2, matched_text="x")


def test_issue_defaults_and_anchor_optional():
    issue = ReviewIssue(
        review_id="r1",
        project_id="p1",
        severity="must",
        dimension="pacing",
        summary="The scene drags",
        quote="She walked slowly across the room.",
    )

    assert issue.severity == Severity.MUST
    assert issue.anchor is None
    assert issue.proposed_fix is None
    assert issue.pending_fix is None
    assert issue.rule_ids == []
    assert issue.state == IssueState.OPEN
    assert issue.dismiss_reason is None
    assert issue.thread == []
    assert isinstance(issue.created_at, datetime)
    assert len(issue.id) == 32

    # mutable defaults are per-instance, not shared
    other = ReviewIssue(
        review_id="r1", project_id="p1", severity="could",
        dimension="voice", summary="s", quote="q",
    )
    issue.rule_ids.append("R-1")
    assert other.rule_ids == []

    # an anchor can be attached
    anchored = ReviewIssue(
        review_id="r1", project_id="p1", severity="should",
        dimension="voice", summary="s", quote="q",
        anchor=IssueAnchor(block_id="b1", start=0, end=5, matched_text="hello"),
    )
    assert anchored.anchor.block_id == "b1"
    assert anchored.anchor.start == 0
    assert anchored.anchor.end == 5
    assert anchored.anchor.matched_text == "hello"


def test_review_context_defaults_empty():
    review = Review(
        project_id="p1",
        version_number=1,
        depth="deep",
        job_id="job-1",
    )

    assert review.context == {}

    # mutable default isolation
    other = Review(project_id="p2", version_number=1, depth="deep", job_id="job-2")
    review.context["voice_anchor_ids"] = ["a1"]
    assert other.context == {}


def test_issue_contrast_defaults_none_and_old_docs_deserialize():
    issue = ReviewIssue(
        review_id="r1",
        project_id="p1",
        severity="must",
        dimension="voice_drift",
        summary="Reads AI-generic here.",
        quote="It was a moment of profound significance.",
    )

    assert issue.contrast is None
    assert issue.contrast_anchor_id is None

    # a Phase-2 doc persisted before these fields existed deserializes unchanged
    old_doc = {
        "review_id": "r1",
        "project_id": "p1",
        "severity": "should",
        "dimension": "pacing",
        "summary": "The scene drags",
        "quote": "She walked slowly across the room.",
    }
    restored = ReviewIssue(**old_doc)
    assert restored.contrast is None
    assert restored.contrast_anchor_id is None


def test_review_roundtrip_by_alias():
    review = Review(
        project_id="p1",
        version_number=3,
        depth="deep",
        job_id="job-1",
        scorecard=[
            ScoreEntry(
                dimension="pacing", score=7,
                anchor_sentence="She walked slowly.", move_up="Cut the walk.",
            )
        ],
    )

    dumped = review.model_dump(by_alias=True)
    assert dumped["_id"] == review.id

    restored = Review(**dumped)
    assert restored.id == review.id
    assert restored.project_id == "p1"
    assert restored.version_number == 3
    assert restored.depth == "deep"
    assert restored.persona == "house-editor"
    assert restored.status == "running"
    assert restored.letter_md == ""
    assert restored.ledger == {}
    assert restored.scorecard[0].dimension == "pacing"
    assert restored.scorecard[0].score == 7
    assert restored.scorecard[0].rule_ids == []
