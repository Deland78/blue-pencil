"""Tests for model_routing_service (Phase 5, Task V4 — voice-studio plan §4).

Model routing is DATA-in-Mongo: a single ``model_routes`` doc holds writer
overrides, ``DEFAULT_MODEL_ROUTES`` is the single source of code defaults, and
``get_route(workflow)`` reads the doc at EVERY call (per-dispatch, uncached —
DM3 "for that pass only").

The rewired call sites (review letter/comments/fix, table editor/writer,
table.writer, voice.digest/propose) consult ``get_route`` at
dispatch. The provider factory is monkeypatched everywhere with a scripted fake
that RECORDS the resolved model — so a route change is observable at the call
site with zero billed calls.
"""
from __future__ import annotations

import json
import logging

import mongomock
import pytest

from app.core.database import db
from app.services import (
    document_service,
    model_routing_service as mrs,
    review_pipeline,
    review_service,
)


@pytest.fixture()
def routing_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("routing_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


# ---------------------------------------------------------------------------
# Recording fake provider (records the resolved model per dispatch)
# ---------------------------------------------------------------------------

class FakeResp:
    def __init__(self, content="", is_error=False, ledger_entry_id=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id


class _RecProvider:
    """Returns per-workflow canned content and records the (model, effort,
    workflow) it was dispatched with, into a shared sink."""

    def __init__(self, model, effort, sink, content_for):
        self.model, self.effort, self.sink, self.content_for = model, effort, sink, content_for

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None,
             cache_prefix=None):
        self.sink.append({"model": self.model, "effort": self.effort, "workflow": workflow})
        return FakeResp(content=self.content_for(workflow))


def _install(monkeypatch, module, sink, content_for):
    def factory(model="opus", effort="high", timeout=600):
        return _RecProvider(model, effort, sink, content_for)
    monkeypatch.setattr(module, "get_provider", factory)


class _RecCtx:
    def __init__(self, job_id="job-1"):
        self.job_id = job_id
        self.events = []

    def emit(self, kind, data=None):
        self.events.append((kind, data or {}))


def _letter_json():
    return json.dumps({"letter_md": "Dear writer.", "scorecard": []})


def _comments_json():
    return json.dumps({"issues": [
        {"severity": "must", "dimension": "pacing", "summary": "drags",
         "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": []}]})


def _review_content(workflow):
    if workflow == "review.letter":
        return _letter_json()
    if workflow == "review.comments":
        return _comments_json()
    return "{}"


def _seed_review(depth="letter", text="She walked slowly across the room."):
    document_service.save_blocks("proj-1", [{"id": "b1", "type": "paragraph", "text": text}])
    document_service.snapshot("proj-1", "v1")
    return review_service.create_review("proj-1", version_number=0, depth=depth, job_id="job-1")


# ---------------------------------------------------------------------------
# get_route — defaults, override, uncached, unknown fallback
# ---------------------------------------------------------------------------

class TestGetRoute:
    def test_default_route_when_no_override(self, routing_db):
        assert mrs.get_route("review.letter") == ("opus", "high")
        assert mrs.get_route("review.comments") == ("sonnet", "high")
        assert mrs.get_route("review.fix") == ("sonnet", "high")
        assert mrs.get_route("table.editor") == ("opus", "high")
        assert mrs.get_route("table.writer") == ("opus", "high")
        # Phase 4 riff routes — render from the registry, Models panel picks them
        # up with zero UI changes.
        assert mrs.get_route("table.riff.editor") == ("opus", "high")
        assert mrs.get_route("table.riff.writer") == ("opus", "high")
        assert mrs.get_route("table.riff.pitches") == ("opus", "high")
        # voice.digest carries NO effort — haiku routes are effort=None (Binding 7).
        assert mrs.get_route("voice.digest") == ("haiku", None)
        # §2.5 convergence: propose's default is sonnet/high, NOT V1's haiku.
        assert mrs.get_route("voice.propose") == ("sonnet", "high")

    def test_override_wins(self, routing_db):
        # a valid override wins over the default (haiku carries no effort).
        mrs.set_route("review.comments", "haiku")
        assert mrs.get_route("review.comments") == ("haiku", None)
        # an effort-bearing override on an effort-capable alias too
        mrs.set_route("review.fix", "sonnet", "low")
        assert mrs.get_route("review.fix") == ("sonnet", "low")

    def test_unknown_workflow_safe_default(self, routing_db, caplog):
        with caplog.at_level(logging.WARNING):
            route = mrs.get_route("bogus.workflow")
        assert route == ("sonnet", "high")            # never KeyError
        assert "bogus.workflow" in caplog.text        # the warning names the workflow

    def test_get_route_reads_doc_each_call_uncached(self, routing_db):
        """DM3: the doc is read at EVERY call — a change is visible on the very
        next lookup, with no in-process cache to stale it out."""
        assert mrs.get_route("review.comments") == ("sonnet", "high")
        mrs.set_route("review.comments", "haiku")
        assert mrs.get_route("review.comments") == ("haiku", None)
        mrs.reset_route("review.comments")
        assert mrs.get_route("review.comments") == ("sonnet", "high")

    def test_get_route_falls_back_to_defaults_on_db_error(
        self, routing_db, monkeypatch, caplog
    ):
        """GW3 P0 lock-in (the guard itself already landed in PR #9): when the
        model_routes read raises, get_route degrades to the code default with a
        warning — a DB blip must never take down a live dispatch path."""
        def boom(*args, **kwargs):
            raise RuntimeError("mongo unreachable")

        monkeypatch.setattr(mrs._coll(), "find_one", boom)
        with caplog.at_level(logging.WARNING):
            route = mrs.get_route("review.letter")

        assert route == ("opus", "high")                  # code default, no raise
        assert "falling back to code defaults" in caplog.text


# ---------------------------------------------------------------------------
# Per-workflow max_tokens (GW3.2 Component 3) — small workflows get shrunk
# ceilings resolved in the provider; unmapped workflows fall back to the 32K
# default (spec §4.3: "only shrink demonstrably-small workflows").
# ---------------------------------------------------------------------------


def test_max_tokens_resolves_per_workflow():
    from app.services import model_routing_service as mr
    assert mr.max_tokens_for("table.categorize") == 256
    assert mr.max_tokens_for("review.letter") >= 16000
    assert mr.max_tokens_for("unknown.workflow") == mr.settings.SDK_MAX_TOKENS  # default fallback


# ---------------------------------------------------------------------------
# Per-workflow display metadata (GW3.2 b) — the Models panel shows a role +
# description + advisory recommendation per workflow. ADVISORY ONLY: the
# recommendation never changes routing. role is a FACT pinned by the dispatch
# site, not a guess.
# ---------------------------------------------------------------------------


def test_workflow_meta_covers_every_routable_and_managed_workflow():
    expected = set(mrs.DEFAULT_MODEL_ROUTES) | set(mrs.MANAGED_WORKFLOWS)
    assert set(mrs.WORKFLOW_META) == expected
    for wf, meta in mrs.WORKFLOW_META.items():
        assert meta["role"] in ("editor", "writer", "both", "system")
        assert meta["description"].strip()
        assert meta["recommended_model"] in mrs._VALID_ALIASES
        # F13 — the advisory effort must be in-vocab (or None for haiku rows).
        assert meta.get("recommended_effort") in (None, "low", "medium", "high", "xhigh", "max")


def test_roles_are_the_dispatch_site_facts():
    m = mrs.WORKFLOW_META
    assert m["review.letter"]["role"] == "editor"
    assert m["table.writer"]["role"] == "writer"
    assert m["table.riff.pitches"]["role"] == "both"
    assert m["canon.extraction"]["role"] == "system"


# ---------------------------------------------------------------------------
# set_route / reset_route — alias + routable validation
# ---------------------------------------------------------------------------

class TestSetRoute:
    def test_set_route_valid(self, routing_db):
        doc = mrs.set_route("table.writer", "sonnet", "high")
        assert doc["overrides"]["table.writer"] == {"model": "sonnet", "effort": "high"}

    def test_set_route_managed_workflow_refused(self, routing_db):
        # continuity/extraction are read-only "managed" rows — not routable.
        assert mrs.set_route("continuity.verify", "opus") is None
        assert mrs.set_route("canon.extraction", "sonnet") is None

    def test_set_route_unknown_workflow_refused(self, routing_db):
        assert mrs.set_route("bogus.flow", "opus") is None

    def test_set_route_bad_model_alias_refused(self, routing_db):
        # only opus|sonnet|haiku are storable aliases (§1.3)
        assert mrs.set_route("review.letter", "gpt-4") is None
        assert mrs.set_route("review.letter", "claude-opus-4-8") is None

    def test_reset_route(self, routing_db):
        mrs.set_route("review.comments", "haiku")
        mrs.reset_route("review.comments")
        assert mrs.get_route("review.comments") == ("sonnet", "high")

    def test_managed_workflows_never_in_default_routes(self, routing_db):
        # a managed workflow must never leak into the editable routes table.
        for wf in mrs.MANAGED_WORKFLOWS:
            assert wf not in mrs.DEFAULT_MODEL_ROUTES


class TestFableAndEffortGating:
    """Phase 5 (Binding 7/8): the fable alias, xhigh effort, and the effort gate
    (effort only on opus/sonnet/fable — never haiku)."""

    def test_fable_alias_is_routable_at_xhigh(self, routing_db):
        assert mrs.route_is_valid("table.editor", "fable", "xhigh") is True
        doc = mrs.set_route("table.editor", "fable", "xhigh")
        assert doc["overrides"]["table.editor"] == {"model": "fable", "effort": "xhigh"}
        assert mrs.get_route("table.editor") == ("fable", "xhigh")

    def test_effort_on_haiku_is_invalid_and_refused(self, routing_db):
        assert mrs.route_is_valid("table.editor", "haiku", "high") is False
        assert mrs.set_route("table.editor", "haiku", "high") is None
        assert mrs.get_route("table.editor") == ("opus", "high")   # nothing persisted

    def test_haiku_without_effort_is_valid(self, routing_db):
        assert mrs.route_is_valid("table.editor", "haiku", None) is True
        assert mrs.set_route("table.editor", "haiku") is not None
        assert mrs.get_route("table.editor") == ("haiku", None)

    def test_unknown_effort_is_invalid(self, routing_db):
        assert mrs.route_is_valid("table.editor", "opus", "turbo") is False

    def test_xhigh_valid_on_every_effort_alias(self, routing_db):
        for alias in ("opus", "sonnet", "fable"):
            assert mrs.route_is_valid("table.editor", alias, "xhigh") is True

    def test_voice_digest_default_passes_its_own_gate(self, routing_db):
        model, effort = mrs.DEFAULT_MODEL_ROUTES["voice.digest"]
        assert (model, effort) == ("haiku", None)
        assert mrs.route_is_valid("voice.digest", model, effort) is True

    def test_table_categorize_is_managed_not_routable(self, routing_db):
        assert "table.categorize" in mrs.MANAGED_WORKFLOWS
        assert mrs.route_is_valid("table.categorize", "haiku", None) is False


# ---------------------------------------------------------------------------
# Store-time effort normalization (Fix B) — an OMITTED effort for an
# effort-capable alias (opus/sonnet/fable) must not silently persist
# effort=None (route_is_valid allows None on ANY model, so an unnormalized
# None would clear the intended "high" and run the SDK at its own default).
# haiku (not effort-capable) is untouched — it keeps effort=None.
# ---------------------------------------------------------------------------

class TestEffortNormalization:
    def test_omitted_effort_normalizes_to_high_for_opus(self, routing_db):
        mrs.set_route("table.writer", "opus")
        assert mrs.get_route("table.writer") == ("opus", "high")

    def test_omitted_effort_normalizes_to_high_for_sonnet(self, routing_db):
        mrs.set_route("review.comments", "sonnet")
        assert mrs.get_route("review.comments") == ("sonnet", "high")

    def test_omitted_effort_stays_none_for_haiku(self, routing_db):
        mrs.set_route("voice.digest", "haiku")
        assert mrs.get_route("voice.digest") == ("haiku", None)

    def test_explicit_falsy_effort_is_not_the_normalization_trigger_for_low(
        self, routing_db
    ):
        # normalization only fills a FALSY effort — an explicit non-falsy
        # choice (e.g. "low") is stored/returned as given, never coerced to
        # "high".
        mrs.set_route("table.writer", "opus", "low")
        assert mrs.get_route("table.writer") == ("opus", "low")


# ---------------------------------------------------------------------------
# Atomic per-workflow writes (Fix #1) — dotted ids + no clobber of concurrent
# single-workflow saves; targeted $set / $unset, never a whole-dict rewrite.
# ---------------------------------------------------------------------------

class TestAtomicWrites:
    def test_overrides_roundtrip_dotted_workflow_ids(self, routing_db):
        """A dotted workflow id ('review.comments') round-trips through the
        store: the persisted key is dot-safe (no Mongo nested-path leakage), yet
        _overrides()/get_route() read it back under the dotted id unchanged."""
        # effort-bearing overrides use effort-capable aliases (haiku carries no
        # effort, so it can't exercise the dotted-key roundtrip with an effort).
        mrs.set_route("review.comments", "sonnet", "medium")
        mrs.set_route("table.writer", "sonnet", "low")

        ov = mrs._overrides()
        assert ov["review.comments"] == {"model": "sonnet", "effort": "medium"}
        assert ov["table.writer"] == {"model": "sonnet", "effort": "low"}
        assert mrs.get_route("review.comments") == ("sonnet", "medium")
        assert mrs.get_route("table.writer") == ("sonnet", "low")

        # Stored dot-safe: the raw overrides subdoc must NOT carry a dotted key
        # (Mongo would read a dotted $set path as nesting) and must NOT have
        # nested 'review'/'story' documents.
        raw = mrs._coll().find_one({"_id": mrs._DOC_ID})["overrides"]
        assert "review.comments" not in raw
        assert mrs._encode_wf("review.comments") in raw
        assert "review" not in raw and "story" not in raw

    def test_set_route_targeted_does_not_clobber_concurrent(self, routing_db, monkeypatch):
        """Two overlapping single-workflow saves must both survive. Writer B
        persists 'review.fix'; writer A read the overrides BEFORE B existed
        (stale empty snapshot). A read-modify-write that $sets the ENTIRE dict
        from A's stale snapshot would drop B; a targeted subfield write cannot."""
        mrs.set_route("review.fix", "opus")           # writer B lands first
        # Force any residual read-modify-write path to see a stale (empty)
        # snapshot, exactly as a concurrent reader would.
        monkeypatch.setattr(mrs, "_overrides", lambda: {})
        mrs.set_route("review.comments", "haiku")      # writer A lands second
        monkeypatch.undo()

        # both overrides survive. haiku (not effort-capable) stores effort=None;
        # opus (effort-capable) normalizes an omitted effort to "high" (Fix B).
        assert mrs.get_route("review.comments") == ("haiku", None)
        assert mrs.get_route("review.fix") == ("opus", "high")   # B survived

    def test_reset_route_targeted_unset_keeps_siblings(self, routing_db):
        mrs.set_route("review.comments", "haiku")
        mrs.set_route("review.fix", "opus")
        mrs.reset_route("review.comments")
        ov = mrs._overrides()
        assert "review.comments" not in ov
        # opus is effort-capable — the omitted effort normalizes to "high" (Fix B).
        assert ov["review.fix"] == {"model": "opus", "effort": "high"}

    def test_set_routes_bulk_single_write(self, routing_db):
        doc = mrs.set_routes({
            "review.comments": ("haiku", None),          # haiku carries no effort
            "table.writer": ("sonnet", "high"),
        })
        assert doc["overrides"]["review.comments"] == {"model": "haiku", "effort": None}
        assert doc["overrides"]["table.writer"] == {"model": "sonnet", "effort": "high"}
        assert mrs.get_route("review.comments") == ("haiku", None)

    def test_set_routes_bulk_rejects_any_invalid(self, routing_db):
        # a bulk write with one invalid entry persists NOTHING and returns None.
        # The first entry is genuinely valid (opus/high, differs from the default)
        # so this proves the WHOLE batch is rejected, not just the bad entry.
        assert mrs.set_routes({
            "review.comments": ("opus", "high"),
            "bogus.flow": ("haiku", None),
        }) is None
        assert mrs.get_route("review.comments") == ("sonnet", "high")  # unchanged


# ---------------------------------------------------------------------------
# Backward-compat: legacy RAW dotted-key overrides (Fix #3) — pre-encoding docs
# written by master's whole-dict $set stored the workflow id as a LITERAL dotted
# field ('review.comments'). reset/set must clear BOTH the raw and encoded forms
# so a pre-fix override can still be reset/overwritten and get_route stays
# unambiguous.
# ---------------------------------------------------------------------------

def _seed_raw_override(**pairs):
    """Insert the route doc exactly as master's ``$set:{overrides:{...}}`` did —
    each workflow id stored as a LITERAL dotted field name (no encoding)."""
    mrs._coll().insert_one({
        "_id": mrs._DOC_ID,
        "overrides": {wf: {"model": m, "effort": e} for wf, (m, e) in pairs.items()},
    })


class TestLegacyRawDottedKeys:
    def test_pre_fix_raw_override_is_honored_on_read(self, routing_db):
        # a raw-dotted override written before this fix must still win on read.
        _seed_raw_override(**{"review.comments": ("haiku", "high")})
        assert mrs.get_route("review.comments") == ("haiku", "high")

    def test_reset_clears_legacy_raw_dotted_override(self, routing_db):
        """(a) reset_route on a raw-dotted (pre-fix) override actually removes it —
        the raw key is GONE and the route falls back to its code default."""
        _seed_raw_override(**{"review.comments": ("haiku", "high")})
        mrs.reset_route("review.comments")
        assert mrs.get_route("review.comments") == ("sonnet", "high")  # back to default
        raw = mrs._coll().find_one({"_id": mrs._DOC_ID}).get("overrides", {})
        assert "review.comments" not in raw                       # raw key cleared
        assert mrs._encode_wf("review.comments") not in raw

    def test_reset_legacy_keeps_other_overrides(self, routing_db):
        _seed_raw_override(**{
            "review.comments": ("haiku", "high"),
            "review.fix": ("opus", "high"),
        })
        mrs.reset_route("review.comments")
        assert mrs.get_route("review.comments") == ("sonnet", "high")  # cleared
        assert mrs.get_route("review.fix") == ("opus", "high")          # sibling survives

    def test_set_overwrites_legacy_raw_no_duplicate(self, routing_db):
        """(b) set_route over a raw-dotted (pre-fix) override writes the encoded
        key AND removes the raw one — no stale duplicate, get_route unambiguous."""
        _seed_raw_override(**{"review.comments": ("haiku", "high")})
        mrs.set_route("review.comments", "opus", "high")
        assert mrs.get_route("review.comments") == ("opus", "high")
        raw = mrs._coll().find_one({"_id": mrs._DOC_ID}).get("overrides", {})
        assert "review.comments" not in raw                       # no raw duplicate
        assert raw[mrs._encode_wf("review.comments")] == {"model": "opus", "effort": "high"}

    def test_reset_clears_both_raw_and_encoded_stale_duplicate(self, routing_db):
        """The exact pre-fix broken state: master wrote the RAW key, round-1's
        set_route then wrote the ENCODED key — leaving a stale duplicate. reset
        must clear BOTH forms."""
        mrs._coll().insert_one({
            "_id": mrs._DOC_ID,
            "overrides": {
                "review.comments": {"model": "haiku", "effort": "high"},               # raw
                mrs._encode_wf("review.comments"): {"model": "opus", "effort": "high"},  # encoded dup
            },
        })
        mrs.reset_route("review.comments")
        raw = mrs._coll().find_one({"_id": mrs._DOC_ID}).get("overrides", {})
        assert "review.comments" not in raw
        assert mrs._encode_wf("review.comments") not in raw
        assert mrs.get_route("review.comments") == ("sonnet", "high")

    def test_set_clears_raw_when_encoded_stale_duplicate_exists(self, routing_db):
        mrs._coll().insert_one({
            "_id": mrs._DOC_ID,
            "overrides": {
                "review.comments": {"model": "haiku", "effort": "high"},
                mrs._encode_wf("review.comments"): {"model": "haiku", "effort": "high"},
            },
        })
        mrs.set_route("review.comments", "sonnet", "low")
        raw = mrs._coll().find_one({"_id": mrs._DOC_ID}).get("overrides", {})
        assert "review.comments" not in raw
        assert raw[mrs._encode_wf("review.comments")] == {"model": "sonnet", "effort": "low"}
        assert mrs.get_route("review.comments") == ("sonnet", "low")


# ---------------------------------------------------------------------------
# Routing never raises on a DB blip (Fix #2) — degrade to code defaults.
# ---------------------------------------------------------------------------

class TestRoutingDbGuard:
    def test_get_route_falls_back_when_db_none(self, monkeypatch):
        """A background dispatch calls get_route every turn; if db.db is None
        (not connected) routing must degrade to DEFAULT_MODEL_ROUTES, never
        raise — a regression from the infallible in-memory Phase-4 dicts."""
        monkeypatch.setattr(db, "db", None)
        assert mrs.get_route("review.letter") == ("opus", "high")
        assert mrs.get_route("table.editor") == ("opus", "high")
        assert mrs.get_route("voice.digest") == ("haiku", None)   # haiku → no effort
        assert mrs.get_route("bogus.flow") == ("sonnet", "high")  # unknown fallback, no raise

    def test_get_route_falls_back_when_read_raises(self, routing_db, monkeypatch):
        class _Boom:
            def find_one(self, *a, **k):
                raise RuntimeError("mongo transiently unreachable")

        monkeypatch.setattr(mrs, "_coll", lambda: _Boom())
        assert mrs.get_route("review.comments") == ("sonnet", "high")
        assert mrs.get_route("table.writer") == ("opus", "high")
        assert mrs._overrides() == {}   # guarded read degrades to empty


# ---------------------------------------------------------------------------
# Review pipeline dispatch reads its routes (per-pass, per-dispatch — DM3)
# ---------------------------------------------------------------------------

class TestReviewPipelineRoutes:
    def test_review_pipeline_dispatch_uses_routes(self, routing_db, monkeypatch):
        """Both passes resolve their model through get_route at dispatch."""
        review = _seed_review(depth="letter+comments")
        mrs.set_route("review.letter", "haiku")
        mrs.set_route("review.comments", "opus")
        sink = []
        _install(monkeypatch, review_pipeline, sink, _review_content)

        review_pipeline.run_review(_RecCtx(), "proj-1", review["_id"], "letter+comments")

        by_wf = {c["workflow"]: c["model"] for c in sink}
        assert by_wf["review.letter"] == "haiku"
        assert by_wf["review.comments"] == "opus"

    def test_letter_pass_reads_its_route_at_dispatch(self, routing_db, monkeypatch):
        review = _seed_review(depth="letter")
        mrs.set_route("review.letter", "sonnet")
        sink = []
        _install(monkeypatch, review_pipeline, sink, _review_content)

        review_pipeline.run_review(_RecCtx(), "proj-1", review["_id"], "letter")

        assert [c["model"] for c in sink if c["workflow"] == "review.letter"] == ["sonnet"]

    def test_comments_pass_reads_its_route_at_dispatch(self, routing_db, monkeypatch):
        """The comments override is scoped to the comments pass — the letter pass
        keeps its own (default opus) route."""
        review = _seed_review(depth="letter+comments")
        mrs.set_route("review.comments", "haiku")
        sink = []
        _install(monkeypatch, review_pipeline, sink, _review_content)

        review_pipeline.run_review(_RecCtx(), "proj-1", review["_id"], "letter+comments")

        by_wf = {c["workflow"]: c["model"] for c in sink}
        assert by_wf["review.comments"] == "haiku"
        assert by_wf["review.letter"] == "opus"

    def test_route_change_between_reviews_affects_only_next(self, routing_db, monkeypatch):
        """DM3 end-to-end: an override set BETWEEN two reviews reaches only the
        later review. Each pass reads its own route at its own dispatch — an
        in-flight review is never mutated mid-run; the NEXT review re-reads."""
        sink = []
        _install(monkeypatch, review_pipeline, sink, _review_content)

        r1 = _seed_review(depth="letter+comments")
        review_pipeline.run_review(_RecCtx(), "proj-1", r1["_id"], "letter+comments")
        by_wf1 = {c["workflow"]: c["model"] for c in sink}
        assert by_wf1["review.comments"] == "sonnet"      # default before the change
        assert by_wf1["review.letter"] == "opus"

        # writer changes the comments route AFTER review 1 completes
        mrs.set_route("review.comments", "haiku")
        sink.clear()
        r2 = review_service.create_review("proj-1", version_number=0,
                                          depth="letter+comments", job_id="job-2")
        review_pipeline.run_review(_RecCtx("job-2"), "proj-1", r2["_id"], "letter+comments")

        by_wf2 = {c["workflow"]: c["model"] for c in sink}
        assert by_wf2["review.comments"] == "haiku"       # next review sees the change
        assert by_wf2["review.letter"] == "opus"          # letter route untouched


# ---------------------------------------------------------------------------
# Voice service dispatch reads its routes (§2.5 V1-hardcode → V4-rewire)
# ---------------------------------------------------------------------------

def _voice_content(workflow):
    if workflow == "voice.digest":
        return json.dumps({"digest": "Terse, image-forward."})
    if workflow == "voice.propose":
        return json.dumps({"anchors": [
            {"text": "The rain came sideways.", "digest": "clipped"}]})
    return "{}"


class TestVoiceServiceRoutes:
    def test_voice_service_digest_and_propose_use_routes(self, routing_db, monkeypatch):
        """digest → voice.digest (default haiku); propose → voice.propose (default
        sonnet — CHANGED from V1's hardcoded haiku, the §2.5 planned convergence)."""
        from app.services import voice_anchor_service as vs
        sink = []
        _install(monkeypatch, vs, sink, _voice_content)

        vs.add_manual_anchor("proj-1", "The rain came sideways.")
        digest_calls = [c for c in sink if c["workflow"] == "voice.digest"]
        assert digest_calls and digest_calls[0]["model"] == "haiku"

        document_service.save_blocks("proj-1", [{"id": "b1", "text": "The rain came sideways."}])
        sink.clear()
        vs.propose_anchors(_RecCtx(), "proj-1")
        propose_calls = [c for c in sink if c["workflow"] == "voice.propose"]
        assert propose_calls and propose_calls[0]["model"] == "sonnet"

    def test_voice_digest_override_respected(self, routing_db, monkeypatch):
        from app.services import voice_anchor_service as vs
        mrs.set_route("voice.digest", "sonnet")
        sink = []
        _install(monkeypatch, vs, sink, _voice_content)

        vs.add_manual_anchor("proj-1", "The rain came sideways.")

        digest_calls = [c for c in sink if c["workflow"] == "voice.digest"]
        assert digest_calls and digest_calls[0]["model"] == "sonnet"
