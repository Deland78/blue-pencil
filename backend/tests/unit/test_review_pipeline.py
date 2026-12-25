"""Tests for the review pipeline (Phase 2, Task 5).

The provider factory is monkeypatched everywhere — a scripted fake provider
stands in for the SDK, so no unit test makes a billed call. Two passes:
an Opus letter (always) and a Sonnet comments line pass (full depth only),
plus single-issue fix generation.
"""
from __future__ import annotations

import json

import mongomock
import pytest

from app.core.database import db
from app.models.review import ReviewIssue, IssueAnchor
from app.prompts.table_prompts import CONCEPT_MODE_PREAMBLE
from app.services.cancellation import JobCanceled
from app.services import (
    concept_service,
    document_service,
    review_pipeline,
    review_service,
)


# ---------------------------------------------------------------------------
# Fixtures + fakes
# ---------------------------------------------------------------------------

@pytest.fixture()
def review_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("review_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


class FakeCtx:
    def __init__(self, job_id="job-1"):
        self.job_id = job_id
        self.events = []

    def emit(self, kind, data=None):
        self.events.append((kind, data or {}))

    def kinds(self):
        return [k for k, _ in self.events]

    def of_kind(self, kind):
        return [d for k, d in self.events if k == kind]


class FakeResp:
    def __init__(self, content="", is_error=False, ledger_entry_id=None, deltas=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id
        self.deltas = deltas or []


class FakeProvider:
    """Pops a scripted FakeResp per chat() call; records call kwargs."""

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls = []

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None,
             cache_prefix=None):
        self.calls.append({
            "prompt": prompt, "system_prompt": system_prompt, "workflow": workflow,
            "project_id": project_id, "job_id": job_id,
        })
        resp = self.scripts.pop(0)
        if on_delta and resp.deltas:
            for d in resp.deltas:
                on_delta(d)
        return resp


class CancelingProvider:
    """The writer cancels while this call is running."""

    def chat(self, *args, **kwargs):
        raise JobCanceled()


def install_providers(monkeypatch, by_model):
    def fake_get_provider(model="opus", effort="high", timeout=600):
        return by_model[model]
    monkeypatch.setattr(review_pipeline, "get_provider", fake_get_provider)


def seed_manuscript(project_id, blocks, snapshot_name="v1 seed"):
    document_service.save_blocks(project_id, blocks)
    return document_service.snapshot(project_id, snapshot_name)


BLOCK_TEXT = "She walked slowly across the room."


def letter_json(letter="Dear writer, this is working.", score=7):
    return json.dumps({
        "letter_md": letter,
        "scorecard": [{
            "dimension": "pacing", "score": score,
            "anchor_sentence": "She walked slowly across the room.",
            "move_up": "Cut the walk.", "rule_ids": ["R-1"],
        }],
    })


def comments_json(issues):
    return json.dumps({"issues": issues})


# ---------------------------------------------------------------------------
# A. Provider ledger plumbing (real SDK provider + fake SDK client)
# ---------------------------------------------------------------------------

class TestProviderLedgerPlumbing:
    def test_chat_threads_project_and_job_ids_into_ledger(self, review_db):
        from tests.unit.test_anthropic_sdk_provider import FakeClient, FakeStreamCM, FakeMessage
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider

        provider = AnthropicSdkProvider(model="opus", client=FakeClient([FakeStreamCM(FakeMessage())]))
        provider.chat("hello", workflow="review.letter", project_id="p1", job_id="j1")

        entry = review_db.ledger_entries.find_one({"workflow": "review.letter"})
        assert entry is not None
        assert entry["project_id"] == "p1"
        assert entry["job_id"] == "j1"

    def test_response_carries_ledger_entry_id(self, review_db):
        from tests.unit.test_anthropic_sdk_provider import FakeClient, FakeStreamCM, FakeMessage
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider

        provider = AnthropicSdkProvider(model="opus", client=FakeClient([FakeStreamCM(FakeMessage())]))
        resp = provider.chat("hello", workflow="review.letter", project_id="p1", job_id="j1")

        assert resp.ledger_entry_id is not None
        entry = review_db.ledger_entries.find_one({"_id": resp.ledger_entry_id})
        assert entry is not None
        assert entry["job_id"] == "j1"


# ---------------------------------------------------------------------------
# E. Review pipeline — letter + comments
# ---------------------------------------------------------------------------

class TestRunReview:
    def _seed(self, project_id="proj-1", text=BLOCK_TEXT):
        seed_manuscript(project_id, [{"id": "b1", "type": "paragraph", "text": text}])

    def _review(self, project_id="proj-1", depth="letter"):
        return review_service.create_review(project_id, version_number=0, depth=depth, job_id="job-1")

    def test_letter_pass_uses_opus_persists_letter_scorecard(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        sonnet = FakeProvider([])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        ctx = FakeCtx()
        result = review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter")

        assert result["status"] == "done"
        assert opus.calls[0]["workflow"] == "review.letter"
        assert sonnet.calls == []  # letter depth never invokes the comments model
        saved = review_service.get_review_doc(review["_id"])
        assert saved["letter_md"] == "Dear writer, this is working."
        assert saved["scorecard"][0]["dimension"] == "pacing"
        assert saved["scorecard"][0]["score"] == 7
        assert saved["status"] == "done"
        assert "review_id" in ctx.of_kind("artifact")[0]

    def test_letter_row_auto_resolves_accepted(self, review_db, monkeypatch):
        """DM2: the DELIVERED letter row resolves to ``accepted`` at persist —
        the letter is informational, never "decided" (Binding 3)."""
        self._seed()
        review = self._review(depth="letter")
        review_db.ledger_entries.insert_one({
            "_id": "led-letter", "workflow": "review.letter", "is_error": False,
            "outcome": None, "outcome_events": []})
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        assert review_db.ledger_entries.find_one(
            {"_id": "led-letter"})["outcome"] == "accepted"

    def test_comments_pass_sonnet_only_at_full_depth(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        issue = {"severity": "must", "dimension": "pacing", "summary": "drags",
                 "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        sonnet = FakeProvider([FakeResp(content=comments_json([issue]), ledger_entry_id="led-comments")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        ctx = FakeCtx()
        result = review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter+comments")

        assert result["depth"] == "letter+comments"
        assert len(sonnet.calls) == 1
        assert sonnet.calls[0]["workflow"] == "review.comments"
        issues = review_service.list_issues(review["_id"])
        assert len(issues) == 1
        assert issues[0]["quote"] == "walked slowly"
        assert issues[0]["anchor"] is not None

    def test_quotes_validated_unmatched_go_general_notes(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        matched = {"severity": "should", "dimension": "voice", "summary": "ok",
                   "quote": "walked slowly", "proposed_fix": "", "rule_ids": []}
        unmatched = {"severity": "could", "dimension": "voice", "summary": "hmm",
                     "quote": "flew over the silver moon", "proposed_fix": "", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json([matched, unmatched]))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        joined = review_service.get_review(review["_id"])
        assert len(joined["anchored"]) == 1
        assert joined["anchored"][0]["quote"] == "walked slowly"
        assert len(joined["general_notes"]) == 1
        assert joined["general_notes"][0]["quote"] == "flew over the silver moon"
        assert joined["general_notes"][0]["anchor"] is None

    def test_letter_deltas_batched_events(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter")
        # The provider streams the raw JSON envelope; the emitter must decode
        # and forward ONLY the letter_md content, batched to ~80-char chunks.
        letter = "x" * 200
        envelope = letter_json(letter=letter)
        deltas = [envelope[i:i + 10] for i in range(0, len(envelope), 10)]
        opus = FakeProvider([FakeResp(content=envelope, deltas=deltas)])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        ctx = FakeCtx()
        review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter")

        delta_events = ctx.of_kind("delta")
        assert 1 <= len(delta_events) < len(deltas)      # coalesced, not 1:1
        assert len(delta_events[0]["text"]) >= 80        # first batch is full-size
        joined = "".join(d["text"] for d in delta_events)
        assert joined == letter                          # decoded stream is lossless

    def test_streamed_deltas_are_decoded_letter_text(self, review_db, monkeypatch):
        """The client must never see the JSON envelope: no braces, no keys, no
        escape sequences — only the decoded letter_md prose. Chunks are split
        mid-escape (between the backslash and its letter, and inside a \\uXXXX
        sequence) to exercise the decoder's cross-chunk state."""
        self._seed()
        review = self._review(depth="letter")
        letter = 'Dear writer,\nYour "voice" — strong.'
        envelope = json.dumps({
            "letter_md": letter,
            "scorecard": [{"dimension": "voice", "score": 8,
                           "anchor_sentence": "s", "move_up": "m", "rule_ids": []}],
        })  # ensure_ascii=True -> the em dash becomes a — escape
        # split points: right after the backslash of \n, and 2 chars into —
        i_n = envelope.index("\\n")
        i_u = envelope.index("\\u2014")
        cuts = sorted({i_n + 1, i_u + 2, i_u + 4})
        deltas, prev = [], 0
        for c in cuts:
            deltas.append(envelope[prev:c])
            prev = c
        deltas.append(envelope[prev:])

        opus = FakeProvider([FakeResp(content=envelope, deltas=deltas)])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        ctx = FakeCtx()
        review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter")

        joined = "".join(d["text"] for d in ctx.of_kind("delta"))
        assert joined == letter                  # decoded, incl. \n and the em dash
        assert "{" not in joined
        assert "letter_md" not in joined
        assert "\\" not in joined                # no escape sequences leak through
        # the parse contract is unchanged: the full letter still persisted
        saved = review_service.get_review_doc(review["_id"])
        assert saved["letter_md"] == letter

    def test_missing_issues_key_triggers_retry(self, review_db, monkeypatch):
        """A comments payload without a valid "issues" list is a contract
        violation, not an empty review — it must burn the bounded retry, not
        silently persist zero issues at full depth."""
        self._seed()
        review = self._review(depth="letter+comments")
        issue = {"severity": "must", "dimension": "pacing", "summary": "drags",
                 "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([
            FakeResp(content=json.dumps({"comments": [issue]})),   # wrong key
            FakeResp(content=comments_json([issue])),              # retry is valid
        ])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        result = review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        assert len(sonnet.calls) == 2                    # the retry happened
        assert result["depth"] == "letter+comments"
        assert len(review_service.list_issues(review["_id"])) == 1

    def test_empty_letter_triggers_retry(self, review_db, monkeypatch):
        """An empty/whitespace letter_md is a failed pass, not a blank letter
        billed and marked done."""
        self._seed()
        review = self._review(depth="letter")
        opus = FakeProvider([
            FakeResp(content=letter_json(letter="   ")),           # blank letter
            FakeResp(content=letter_json(letter="A real letter.")),
        ])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        assert len(opus.calls) == 2
        saved = review_service.get_review_doc(review["_id"])
        assert saved["letter_md"] == "A real letter."
        assert saved["status"] == "done"

    def test_any_pipeline_exception_sets_review_failed(self, review_db, monkeypatch):
        """No review may strand in "running": any exception anywhere in the
        pipeline (not just the provider call) must leave a terminal status."""
        self._seed()
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        def boom(*args, **kwargs):
            raise RuntimeError("db down")
        monkeypatch.setattr(review_pipeline.review_service, "persist_letter", boom)

        with pytest.raises(RuntimeError, match="db down"):
            review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "failed"

    def test_pipeline_provider_exception_stores_sanitized_error(self, review_db, monkeypatch):
        """P1 boundary 3: a provider/internal exception in the pipeline leaves the
        review ``failed`` with a leak-free human ``error`` (served whole by GET
        /reviews/{id}); the raw provider string goes only to logs."""
        self._seed()
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        def boom(*args, **kwargs):
            raise RuntimeError("Anthropic SDK error: 529 overloaded_error: Overloaded")
        monkeypatch.setattr(review_pipeline.review_service, "persist_letter", boom)

        with pytest.raises(RuntimeError):
            review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "failed"
        err = saved["error"]
        assert isinstance(err, str) and err.strip()
        for needle in ("Anthropic", "SDK error", "Traceback", "claude-", "/app/", "C:\\", "\\"):
            assert needle not in err, f"leaked {needle!r} in review error: {err!r}"

    def test_scorecard_duplicate_dimensions_deduped_keep_first(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter")
        payload = json.dumps({
            "letter_md": "Letter.",
            "scorecard": [
                {"dimension": "pacing", "score": 7, "anchor_sentence": "a",
                 "move_up": "m", "rule_ids": []},
                {"dimension": "voice", "score": 6, "anchor_sentence": "b",
                 "move_up": "m", "rule_ids": []},
                {"dimension": "pacing", "score": 3, "anchor_sentence": "c",
                 "move_up": "m", "rule_ids": []},   # duplicate: dropped
            ],
        })
        opus = FakeProvider([FakeResp(content=payload)])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        saved = review_service.get_review_doc(review["_id"])
        dims = [s["dimension"] for s in saved["scorecard"]]
        assert dims == ["pacing", "voice"]
        assert saved["scorecard"][0]["score"] == 7   # keep-first wins

    def test_snapshot_if_differs_before_review_version_recorded(self, review_db, monkeypatch):
        self._seed()  # creates v1
        # writer edits after the snapshot; the review must snapshot first
        document_service.save_blocks("proj-1", [{"id": "b1", "type": "paragraph",
                                                 "text": "She sprinted across the room."}])
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        versions = document_service.list_versions("proj-1")
        latest = versions[0]
        assert "before review" in latest["name"]
        saved = review_service.get_review_doc(review["_id"])
        assert saved["version_number"] == latest["number"]

    def test_provider_failure_letter_preserved_if_done(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        # comments model errors on both the first attempt and the retry
        sonnet = FakeProvider([FakeResp(is_error=True, content="sonnet down"),
                               FakeResp(is_error=True, content="sonnet down")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        ctx = FakeCtx()
        result = review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter+comments")

        assert result["status"] == "done"
        assert result["depth"] == "letter"           # delivered as letter only
        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "done"
        assert saved["letter_md"] == "Dear writer, this is working."  # letter not lost
        assert ctx.of_kind("warning")                # a warning was surfaced
        assert review_service.list_issues(review["_id"]) == []

    def test_cancel_during_letter_ends_the_review(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        install_providers(monkeypatch, {"opus": CancelingProvider()})

        with pytest.raises(JobCanceled):
            review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")
        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "failed" and "canceled" in saved["error"]

    def test_cancel_during_comments_still_delivers_the_letter(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": CancelingProvider()})

        ctx = FakeCtx()
        with pytest.raises(JobCanceled):
            review_pipeline.run_review(ctx, "proj-1", review["_id"], "letter+comments")
        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "done" and saved["depth"] == "letter"
        assert saved["letter_md"] == "Dear writer, this is working."
        assert [e["step"] for e in ctx.of_kind("progress")] == [1, 2]

    def test_review_ledger_ids_recorded(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter+comments")
        issue = {"severity": "must", "dimension": "pacing", "summary": "drags",
                 "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json(), ledger_entry_id="led-letter")])
        sonnet = FakeProvider([FakeResp(content=comments_json([issue]), ledger_entry_id="led-comments")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["ledger"]["letter"] == "led-letter"
        assert saved["ledger"]["comments"] == "led-comments"

    def test_malformed_json_one_retry_then_fail(self, review_db, monkeypatch):
        self._seed()
        review = self._review(depth="letter")
        # both the first attempt and the one retry return unparseable garbage
        opus = FakeProvider([FakeResp(content="not json at all"),
                             FakeResp(content="still not json")])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        with pytest.raises(Exception):
            review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        assert len(opus.calls) == 2  # one attempt + one bounded retry
        saved = review_service.get_review_doc(review["_id"])
        assert saved["status"] == "failed"


# ---------------------------------------------------------------------------
# GW3.2 Task 7 (c1): concept-basis reads — letter-only, concept-framed
# ---------------------------------------------------------------------------

class TestConceptBasis:
    def test_concept_read_is_letter_only_with_concept_framing(self, review_db, monkeypatch):
        pid = "p-concept"
        concept_service.save_concept_blocks(pid, [
            {"id": "c1", "type": "paragraph", "origin": "writer",
             "text": "A heist crew of retired priests robs the Vatican."}])
        letter = FakeProvider([FakeResp(letter_json())])
        comments = FakeProvider([])                       # must NEVER be consulted
        install_providers(monkeypatch, {"opus": letter, "sonnet": comments})
        review = review_service.create_review(
            pid, version_number=None, depth="letter", job_id="j1", basis="concept")
        review_pipeline.run_review(FakeCtx(), pid, review["_id"],
                                   depth="letter+comments", basis="concept")  # depth FORCED down
        assert comments.calls == []                       # letter pass only
        call = letter.calls[0]
        assert call["system_prompt"].startswith(CONCEPT_MODE_PREAMBLE)
        assert "heist crew of retired priests" in call["prompt"]
        stored = review_service.get_review_doc(review["_id"])
        assert stored["basis"] == "concept"
        assert stored.get("version_number") is None
        assert stored["depth"] == "letter"
        assert db.db[document_service.VERSIONS].count_documents({}) == 0   # no snapshot/promotion

    def test_default_manuscript_basis_is_unchanged(self, review_db, monkeypatch):
        # basis omitted → snapshot taken, set_version called, basis == "manuscript",
        # comments pass runs at letter+comments depth — today's behavior, unchanged.
        pid = "proj-manuscript"
        seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "text": BLOCK_TEXT}])
        review = review_service.create_review(
            pid, version_number=0, depth="letter+comments", job_id="j1")
        issue = {"severity": "must", "dimension": "pacing", "summary": "drags",
                 "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json([issue]))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), pid, review["_id"], depth="letter+comments")

        assert len(sonnet.calls) == 1                     # the comments pass ran
        # the letter system prompt is NOT concept-framed on the manuscript path
        assert not opus.calls[0]["system_prompt"].startswith(CONCEPT_MODE_PREAMBLE)
        stored = review_service.get_review_doc(review["_id"])
        assert stored["basis"] == "manuscript"
        assert stored["depth"] == "letter+comments"
        # a manuscript version was snapshotted + pinned (set_version effect)
        assert stored["version_number"] is not None
        assert stored["version_number"] == document_service.list_versions(pid)[0]["number"]


# ---------------------------------------------------------------------------
# E2. Voice-anchor injection + voice-drift dimension (Phase 5, Task V2)
# ---------------------------------------------------------------------------

def seed_anchor(project_id, anchor_id, text, status="approved", order=0, digest=""):
    """Insert a voice anchor directly (the injection filter reads status)."""
    db.db.voice_anchors.insert_one({
        "id": anchor_id, "project_id": project_id, "text": text,
        "digest": digest, "source": "manual", "status": status, "order": order,
    })


def drift_issue(anchor_id, contrast="This sounds like you.", quote="walked slowly"):
    return {"severity": "should", "dimension": "voice_drift",
            "summary": "reads AI-generic", "quote": quote,
            "contrast": contrast, "contrast_anchor_id": anchor_id,
            "proposed_fix": "", "rule_ids": []}


class TestVoiceAnchorInjection:
    def _seed(self, project_id="proj-1", text=BLOCK_TEXT):
        seed_manuscript(project_id, [{"id": "b1", "type": "paragraph", "text": text}])

    def _review(self, project_id="proj-1", depth="letter"):
        return review_service.create_review(project_id, version_number=0, depth=depth, job_id="job-1")

    def test_review_persists_voice_anchor_ids_in_context(self, review_db, monkeypatch):
        """DM1 disclosure: the review persists the approved anchor ids it was
        given (proposed anchors excluded)."""
        self._seed()
        seed_anchor("proj-1", "anc-1", "The rain came sideways.", status="approved", order=0)
        seed_anchor("proj-1", "anc-2", "He counted ceiling tiles.", status="approved", order=1)
        seed_anchor("proj-1", "anc-prop", "not yet approved", status="proposed", order=2)
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["context"]["voice_anchor_ids"] == ["anc-1", "anc-2"]

    def test_only_approved_anchors_injected(self, review_db, monkeypatch):
        """The injected exemplar block carries approved anchor text only —
        proposed/retired anchors never reach a prompt."""
        self._seed()
        seed_anchor("proj-1", "anc-ok", "APPROVED EXEMPLAR PROSE.", status="approved")
        seed_anchor("proj-1", "anc-prop", "PROPOSED CANDIDATE PROSE.", status="proposed")
        seed_anchor("proj-1", "anc-ret", "RETIRED EXEMPLAR PROSE.", status="retired")
        review = self._review(depth="letter")
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        prompt = opus.calls[0]["prompt"]
        assert "APPROVED EXEMPLAR PROSE." in prompt
        assert "PROPOSED CANDIDATE PROSE." not in prompt
        assert "RETIRED EXEMPLAR PROSE." not in prompt

    def test_drift_issue_maps_contrast_and_anchor_id(self, review_db, monkeypatch):
        """A voice_drift comment carries its contrast pairing onto the issue."""
        self._seed()
        seed_anchor("proj-1", "anc-1", "The rain came sideways.", status="approved")
        review = self._review(depth="letter+comments")
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json([drift_issue("anc-1")]))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        issues = review_service.list_issues(review["_id"])
        assert len(issues) == 1
        assert issues[0]["dimension"] == "voice_drift"
        assert issues[0]["contrast"] == "This sounds like you."
        assert issues[0]["contrast_anchor_id"] == "anc-1"

    def test_drift_hallucinated_contrast_anchor_id_dropped(self, review_db, monkeypatch):
        """A cited anchor id that is not an approved anchor is a hallucination —
        both contrast fields drop to None (ask_canon citation idiom); the note
        still lands as an ordinary comment."""
        self._seed()
        seed_anchor("proj-1", "anc-1", "The rain came sideways.", status="approved")
        review = self._review(depth="letter+comments")
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json([drift_issue("anc-BOGUS")]))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        issues = review_service.list_issues(review["_id"])
        assert len(issues) == 1                         # note NOT dropped
        assert issues[0]["contrast"] is None
        assert issues[0]["contrast_anchor_id"] is None

    def test_no_anchors_no_drift_instruction_and_empty_context(self, review_db, monkeypatch):
        """Honest zero-anchor path: empty context AND no drift instruction in the
        comments prompt (no anchors ⇒ no contrast basis ⇒ no fabricated band)."""
        self._seed()  # no anchors seeded
        review = self._review(depth="letter+comments")
        issue = {"severity": "must", "dimension": "pacing", "summary": "drags",
                 "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json([issue]))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["context"]["voice_anchor_ids"] == []
        assert "voice_drift" not in sonnet.calls[0]["prompt"]
        assert "voice_drift" not in opus.calls[0]["prompt"]

    def test_voice_anchor_load_exception_degrades_to_empty(self, review_db, monkeypatch):
        """§11 V4 follow-up (1): a _load_voice_anchors failure degrades to [] —
        the review still completes 'done' with an empty voice_anchor_ids context
        (an optional-context lookup never fails the review)."""
        self._seed()
        review = self._review(depth="letter")

        def boom(*a, **k):
            raise RuntimeError("voice store down")
        monkeypatch.setattr("app.services.voice_anchor_service.approved_anchors", boom)
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        result = review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        assert result["status"] == "done"
        saved = review_service.get_review_doc(review["_id"])
        assert saved["context"]["voice_anchor_ids"] == []

    def test_review_context_lists_rule_ids_content(self, review_db, monkeypatch):
        """§11 V4 follow-up (2): the persisted context.rule_ids carries the ACTUAL
        rule ids the review was given (a content assertion, not just key
        presence) — 'wired from ledger outcomes' downstream reads these ids."""
        self._seed()
        review = self._review(depth="letter")
        monkeypatch.setattr(
            review_pipeline, "_load_calibration",
            lambda pid: ([{"id": "R-7"}, {"_id": "R-9"}], []),
        )
        opus = FakeProvider([FakeResp(content=letter_json())])
        install_providers(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter")

        saved = review_service.get_review_doc(review["_id"])
        assert saved["context"]["rule_ids"] == ["R-7", "R-9"]


# ---------------------------------------------------------------------------
# F. review_service read shape (Task 8 builds on this)
# ---------------------------------------------------------------------------

class TestReviewServiceShape:
    def test_get_review_anchored_sorted_by_document_position(self, review_db, monkeypatch):
        """Anchored issues come back in manuscript order (block position, then
        start offset) so the frontend's J/K navigation is a plain iteration."""
        seed_manuscript("proj-1", [
            {"id": "b1", "type": "paragraph", "text": "First paragraph, walked slowly here."},
            {"id": "b2", "type": "paragraph", "text": "Second paragraph, another slow walk."},
        ])
        review = review_service.create_review("proj-1", version_number=1,
                                              depth="letter+comments", job_id="job-1")
        # insert out of document order: b2 first, then b1 late-start, b1 early-start
        for block_id, s, e in (("b2", 18, 30), ("b1", 17, 30), ("b1", 0, 5)):
            issue = ReviewIssue(
                review_id=review["_id"], project_id="proj-1", severity="should",
                dimension="pacing", summary="s", quote="q",
                anchor=IssueAnchor(block_id=block_id, start=s, end=e, matched_text="m"),
            )
            db.db[review_service.ISSUES].insert_one(issue.model_dump(by_alias=True))

        joined = review_service.get_review(review["_id"])
        order = [(i["anchor"]["block_id"], i["anchor"]["start"]) for i in joined["anchored"]]
        assert order == [("b1", 0), ("b1", 17), ("b2", 18)]

    def test_severity_normalized_and_empty_issues_skipped(self, review_db, monkeypatch):
        """' Must ' normalizes to must; an issue with neither summary nor quote
        carries no information and is skipped rather than persisted."""
        seed_manuscript("proj-1", [{"id": "b1", "type": "paragraph", "text": BLOCK_TEXT}])
        review = review_service.create_review("proj-1", version_number=1,
                                              depth="letter+comments", job_id="job-1")
        raw_issues = [
            {"severity": " Must ", "dimension": "pacing", "summary": "drags",
             "quote": "walked slowly", "proposed_fix": "", "rule_ids": []},
            {"severity": "should", "dimension": "voice", "summary": "",
             "quote": "   ", "proposed_fix": "", "rule_ids": []},   # empty: skipped
            {"severity": "banana", "dimension": "voice", "summary": "bad sev",
             "quote": "walked", "proposed_fix": "", "rule_ids": []},  # invalid: skipped
        ]
        opus = FakeProvider([FakeResp(content=letter_json())])
        sonnet = FakeProvider([FakeResp(content=comments_json(raw_issues))])
        install_providers(monkeypatch, {"opus": opus, "sonnet": sonnet})

        review_pipeline.run_review(FakeCtx(), "proj-1", review["_id"], "letter+comments")

        issues = review_service.list_issues(review["_id"])
        assert len(issues) == 1
        assert issues[0]["severity"] == "must"


# ---------------------------------------------------------------------------
# E. Fix generation
# ---------------------------------------------------------------------------

class TestLetterStreamDecoderCarries:
    def test_decoder_combines_surrogate_pair_escapes(self):
        """Astral-plane characters arrive as a surrogate pair (``\\uD83D\\uDE00``).
        A lone surrogate is not BSON-encodable and would waste a billed attempt;
        the decoder must recombine the pair into the real character even when the
        two escapes are split across feed() chunks."""
        decoder = review_pipeline._LetterStreamDecoder()
        envelope = json.dumps({"letter_md": "hi \U0001F600!"})  # ensure_ascii -> 😀
        out = "".join(decoder.feed(envelope[i:i + 3]) for i in range(0, len(envelope), 3))

        assert out == "hi \U0001F600!"          # the astral char round-trips
        out.encode("utf-8")                      # UTF-8 encodable (BSON-safe), no lone surrogate

    def test_lone_high_surrogate_dropped(self):
        """An unpaired high surrogate is dropped, not leaked as a lone surrogate."""
        decoder = review_pipeline._LetterStreamDecoder()
        # a high surrogate followed by a normal BMP char (no low half)
        stream = '{"letter_md": "a\\ud83db"}'
        out = "".join(decoder.feed(c) for c in stream)
        assert out == "ab"
        out.encode("utf-8")


class TestBuildIssuesSeverityCarry:
    def test_missing_severity_defaults_to_should(self, review_db):
        seed_manuscript("proj-1", [{"id": "b1", "type": "paragraph", "text": BLOCK_TEXT}])
        review = review_service.create_review("proj-1", version_number=1,
                                              depth="letter+comments", job_id="job-1")
        basis = document_service.get_version("proj-1", 1)["blocks"]
        raw = [{"dimension": "pacing", "summary": "drags",  # NO severity key
                "quote": "walked slowly", "proposed_fix": "", "rule_ids": []}]
        issues = review_pipeline._build_issues(review["_id"], "proj-1", raw, basis)
        assert len(issues) == 1
        assert issues[0].severity.value == "should"


class TestRunFixGeneration:
    def _seed_live(self, project_id="proj-1", text=BLOCK_TEXT):
        document_service.save_blocks(project_id, [{"id": "b1", "type": "paragraph", "text": text}])

    def _make_issue(self, project_id="proj-1", anchor=None, quote="walked slowly"):
        issue = ReviewIssue(
            review_id="rev-1", project_id=project_id, severity="must",
            dimension="pacing", summary="drags", quote=quote,
            anchor=anchor, proposed_fix="tighten it",
        )
        db.db[review_service.ISSUES].insert_one(issue.model_dump(by_alias=True))
        return issue

    def test_fix_job_prompts_full_block_outputs_span_replacement(self, review_db, monkeypatch):
        self._seed_live()
        start = BLOCK_TEXT.index("walked slowly")
        end = start + len("walked slowly")
        anchor = IssueAnchor(block_id="b1", start=start, end=end, matched_text="walked slowly")
        issue = self._make_issue(anchor=anchor)
        sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}), ledger_entry_id="led-fix")])
        install_providers(monkeypatch, {"sonnet": sonnet})

        result = review_pipeline.run_fix_generation(FakeCtx(), "proj-1", "rev-1", issue.id)

        prompt = sonnet.calls[0]["prompt"]
        assert "across the room" in prompt          # full block text is present
        assert "BEGIN-SELECTION" in prompt          # the span is marked
        assert sonnet.calls[0]["workflow"] == "review.fix"
        assert result["pending_fix"]["new_text"] == "strode"

    def test_fix_job_stores_pending_fix_with_refreshed_anchor(self, review_db, monkeypatch):
        self._seed_live()
        start = BLOCK_TEXT.index("walked slowly")
        end = start + len("walked slowly")
        anchor = IssueAnchor(block_id="b1", start=start, end=end, matched_text="walked slowly")
        issue = self._make_issue(anchor=anchor)
        sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}))])
        install_providers(monkeypatch, {"sonnet": sonnet})

        review_pipeline.run_fix_generation(FakeCtx("job-fix"), "proj-1", "rev-1", issue.id)

        stored = review_service.get_issue(issue.id)["pending_fix"]
        assert stored["block_id"] == "b1"
        assert stored["start"] == start
        assert stored["end"] == end
        assert stored["matched_text"] == "walked slowly"
        assert stored["new_text"] == "strode"
        assert stored["job_id"] == "job-fix"

    def test_fix_job_reanchors_against_live_block(self, review_db, monkeypatch):
        # Live block has moved the marked text; stored offsets are now stale but
        # the matched_text still exists elsewhere in the block.
        live = "The room was quiet. She walked slowly across it."
        self._seed_live(text=live)
        stale = IssueAnchor(block_id="b1", start=0, end=13, matched_text="walked slowly")
        issue = self._make_issue(anchor=stale, quote="NON-MATCHING QUOTE")
        sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}))])
        install_providers(monkeypatch, {"sonnet": sonnet})

        review_pipeline.run_fix_generation(FakeCtx(), "proj-1", "rev-1", issue.id)

        stored = review_service.get_issue(issue.id)["pending_fix"]
        expected_start = live.index("walked slowly")
        assert stored["start"] == expected_start     # re-anchored to the live position
        assert stored["end"] == expected_start + len("walked slowly")
        assert live[stored["start"]:stored["end"]] == "walked slowly"

    def test_fix_rejects_newline_and_identity_output(self, review_db, monkeypatch):
        """The fix prompt forbids newlines and a no-op replacement; the
        validator enforces that contract before apply_span ever sees it —
        each violation burns the bounded retry."""
        self._seed_live()
        start = BLOCK_TEXT.index("walked slowly")
        end = start + len("walked slowly")
        anchor = IssueAnchor(block_id="b1", start=start, end=end, matched_text="walked slowly")
        issue = self._make_issue(anchor=anchor)
        sonnet = FakeProvider([
            FakeResp(content=json.dumps({"new_text": "strode\nboldly"})),  # newline: invalid
            FakeResp(content=json.dumps({"new_text": "walked slowly"})),   # identity: invalid
        ])
        install_providers(monkeypatch, {"sonnet": sonnet})

        with pytest.raises(ValueError):
            review_pipeline.run_fix_generation(FakeCtx(), "proj-1", "rev-1", issue.id)

        assert len(sonnet.calls) == 2  # one attempt + one bounded retry
        assert review_service.get_issue(issue.id).get("pending_fix") is None

    def test_fix_job_fails_honestly_when_span_gone(self, review_db, monkeypatch):
        # The writer rewrote the sentence — neither offsets, matched_text, nor
        # the quote survive in the live block.
        self._seed_live(text="An entirely different sentence now stands here.")
        stale = IssueAnchor(block_id="b1", start=0, end=13, matched_text="walked slowly")
        issue = self._make_issue(anchor=stale, quote="walked slowly across the room")
        sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}))])
        install_providers(monkeypatch, {"sonnet": sonnet})

        with pytest.raises(RuntimeError, match="changed"):
            review_pipeline.run_fix_generation(FakeCtx(), "proj-1", "rev-1", issue.id)

        # issue untouched: no pending_fix, provider never called
        assert review_service.get_issue(issue.id).get("pending_fix") is None
        assert sonnet.calls == []

    def _dismissing_provider(self, issue_id, new_text="strode"):
        """A provider whose chat() dismisses the issue mid-generation, then
        returns a valid fix — models the writer closing the note while the
        model is drafting."""

        class DismissingProvider(FakeProvider):
            def chat(self, *args, **kwargs):
                db.db[review_service.ISSUES].update_one(
                    {"_id": issue_id}, {"$set": {"state": "dismissed"}}
                )
                return super().chat(*args, **kwargs)

        return DismissingProvider([FakeResp(content=json.dumps({"new_text": new_text}))])

    def test_dismiss_during_generation_discards_draft_with_warning(self, review_db, monkeypatch):
        """The state-filtered pending_fix store must not be silently discarded:
        when the note was closed mid-draft, the job says so (warning + discarded
        result), stores nothing, and emits no artifact."""
        self._seed_live()
        start = BLOCK_TEXT.index("walked slowly")
        anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                             matched_text="walked slowly")
        issue = self._make_issue(anchor=anchor)
        sonnet = self._dismissing_provider(issue.id)
        install_providers(monkeypatch, {"sonnet": sonnet})

        ctx = FakeCtx()
        result = review_pipeline.run_fix_generation(ctx, "proj-1", "rev-1", issue.id)

        assert result.get("discarded") is True
        assert "pending_fix" not in result or not result.get("pending_fix")
        assert review_service.get_issue(issue.id).get("pending_fix") is None
        warnings = ctx.of_kind("warning")
        assert warnings and "message" in warnings[0]
        assert not ctx.of_kind("artifact")          # no artifact for a discarded draft

    def test_dismiss_during_auto_apply_generation_never_touches_manuscript(
        self, review_db, monkeypatch
    ):
        """Writer-holds-the-pen: dismissing the note while an auto-apply fix is
        drafting must leave the manuscript byte-identical and the issue
        dismissed — the local pending dict must never reach apply_span once the
        store was refused."""
        self._seed_live()
        # AI-owned block, so request-time validation would have passed and
        # apply_span WOULD succeed if wrongly attempted.
        db.db[document_service.DOCUMENTS].update_one(
            {"project_id": "proj-1"}, {"$set": {"blocks.0.origin": "ai_draft"}}
        )
        blocks_before = db.db[document_service.DOCUMENTS].find_one(
            {"project_id": "proj-1"})["blocks"]
        start = BLOCK_TEXT.index("walked slowly")
        anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                             matched_text="walked slowly")
        issue = self._make_issue(anchor=anchor)
        sonnet = self._dismissing_provider(issue.id)
        install_providers(monkeypatch, {"sonnet": sonnet})

        ctx = FakeCtx()
        result = review_pipeline.run_fix_generation(
            ctx, "proj-1", "rev-1", issue.id, auto_apply=True
        )

        assert result.get("discarded") is True
        blocks_after = db.db[document_service.DOCUMENTS].find_one(
            {"project_id": "proj-1"})["blocks"]
        assert blocks_after == blocks_before          # manuscript byte-identical
        saved = review_service.get_issue(issue.id)
        assert saved["state"] == "dismissed"          # never flipped to applied
        assert saved.get("pending_fix") is None


# ---------------------------------------------------------------------------
# GW3 P0 review fix G: an auto basis version must survive pruning
# ---------------------------------------------------------------------------

class TestBasisVersionPromotion:
    def test_auto_basis_is_promoted_and_survives_25_autos(self, review_db):
        """_basis_version can select a kind="auto" row (the before-review
        snapshot may be a no-op when a fresh cadence checkpoint already
        captured the state). Pruning would later delete it — 404ing
        versions/{n} for the review and silently degrading _block_order to the
        live manuscript. The selected basis is promoted to kind="manual"
        (name intact) so the prune can never take it."""
        from datetime import datetime, timedelta, timezone

        document_service.save_blocks("proj-g", [{"text": "some manuscript text"}])
        # the newest version is an AUTO checkpoint — exactly what a rolling
        # cadence write leaves behind
        auto_v = document_service._snapshot_if_differs(
            "proj-g", "autosave checkpoint",
            kind=document_service.VersionKind.AUTO, auto_reason="cadence",
        )
        assert auto_v is not None and auto_v["kind"] == "auto"

        number, blocks = review_pipeline._basis_version("proj-g")

        assert number == auto_v["number"]
        promoted = review_db[document_service.VERSIONS].find_one(
            {"_id": auto_v["_id"]})
        assert promoted["kind"] == "manual"               # promoted in place
        assert promoted["name"] == auto_v["name"]         # name intact

        # 25 subsequent cadence autos + pruning: the basis row must survive
        stale = datetime.now(timezone.utc) - timedelta(minutes=11)
        for i in range(25):
            review_db[document_service.VERSIONS].update_many(
                {}, {"$set": {"created_at": stale}})
            document_service.save_blocks(
                "proj-g", [{"text": f"some manuscript text edit{i}"}])

        assert review_db[document_service.VERSIONS].find_one(
            {"_id": auto_v["_id"]}) is not None

    def test_manual_basis_untouched(self, review_db):
        document_service.save_blocks("proj-g2", [{"text": "hello there world"}])
        manual_v = document_service.snapshot("proj-g2", "writer snapshot")

        number, _ = review_pipeline._basis_version("proj-g2")

        assert number == manual_v["number"]
        row = review_db[document_service.VERSIONS].find_one({"_id": manual_v["_id"]})
        assert row["kind"] == "manual"
        assert row["name"] == "writer snapshot"
