"""Tests for the ``table.turn`` job pipeline (GW3 Phase 2, Task 4).

The provider factory is monkeypatched everywhere — a scripted fake provider
stands in for the SDK, so NO unit test makes a billed call. The pipeline runs the
Editor and/or Writer personas at the desk: ``addressed="both"`` is ONE job with
TWO provider calls (editor then writer), the writer seeing the editor's completed
turn and any author interjection persisted in between.

Uses the shared ``table_db`` fixture (mongomock swap + unique (project_id, seq)
index) from tests/unit/conftest.py.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import mongomock
import pytest

from app.core.database import db
from app.models.canon import SourceKind
from app.services import table_pipeline, table_service
from app.services.cancellation import JobCanceled

# Shared desk fakes live in conftest (Group M) — imported relatively so pytest's
# package-loaded conftest module is reused (no duplicate class objects).
from .conftest import FakeCtx, FakeProvider, FakeResp

PID = "proj-1"


def _install(monkeypatch, provider):
    monkeypatch.setattr(table_pipeline, "get_provider",
                        lambda model="opus", effort="high", timeout=600: provider)


# GW3.2 Component 1b: the pipeline now calls the ``*_split`` builders and threads
# the substrate as ``cache_prefix``. The patched splits return a (prefix, tail)
# marker tuple, so ``system_prompt`` stays the persona tail (the old marker) and a
# separate cache_prefix carries the substrate — every legacy assertion on
# ``system_prompt == "EDITOR_SYS_MARKER"`` still holds.
EDITOR_PREFIX_MARKER = "EDITOR_SUBSTRATE_MARKER"
WRITER_PREFIX_MARKER = "WRITER_SUBSTRATE_MARKER"


def _patch_prompts(monkeypatch, editor="EDITOR_SYS_MARKER", writer="WRITER_SYS_MARKER"):
    monkeypatch.setattr(table_pipeline, "editor_system_prompt_split",
                        lambda project, ctx=None: (EDITOR_PREFIX_MARKER, editor))
    monkeypatch.setattr(table_pipeline, "writer_system_prompt_split",
                        lambda project, ctx=None: (WRITER_PREFIX_MARKER, writer))
    # Group D: the pipeline builds persona context once and threads it into both
    # prompts. Stub it so the patched prompts (which ignore it) stay in control.
    monkeypatch.setattr(table_pipeline, "load_persona_context",
                        lambda project, context_doc="manuscript": {
                            "rules": [], "examples": [], "anchors": [],
                            "canon": "", "concept": ""})


def _patch_known_ids(monkeypatch, known):
    monkeypatch.setattr(table_pipeline, "_known_ids",
                        lambda project_id, canon_block=None: known)


# ---------------------------------------------------------------------------
# (a) addressed=editor — one call, streamed, bracketed, persisted, cited
# ---------------------------------------------------------------------------


def test_editor_only_single_call_streams_persists_and_cites(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": {"F1"}, "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="Nice work here. [cite:canon:F1]", ledger_entry_id="led-1",
                 deltas=["Nice ", "work here. ", "[cite:canon:F1]"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "How is this?", addressed="editor")
    ctx = FakeCtx()

    out = table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"],
                                        addressed="editor")

    # Exactly ONE provider call, the editor system prompt + workflow.
    assert len(provider.calls) == 1
    assert provider.calls[0]["workflow"] == "table.editor"
    assert provider.calls[0]["system_prompt"] == "EDITOR_SYS_MARKER"
    assert provider.calls[0]["job_id"] == "job1"

    # Deltas emitted, batched (one flush at end for this sub-threshold stream).
    delta_text = "".join(d["text"] for d in ctx.of_kind("delta"))
    assert delta_text == "Nice work here. [cite:canon:F1]"

    # turn start (with reserved seq) then turn end (after persist, with ledger id).
    turns = ctx.turn_events()
    assert turns[0]["state"] == "start"
    assert turns[-1]["state"] == "end"
    assert turns[0]["seq"] == turns[-1]["seq"]
    assert turns[-1]["ledger_entry_id"] == "led-1"

    # Exactly ONE persisted editor turn, citation validated + marker stripped.
    persisted = [t for t in table_service.list_turns(PID) if t["speaker"] == "editor"]
    assert len(persisted) == 1
    turn = persisted[0]
    assert turn["text"] == "Nice work here."
    assert turn["citations"] == [{"doc": "canon", "ref_id": "F1"}]
    assert turn["ledger_entry_id"] == "led-1"
    assert turn["job_id"] == "job1"
    assert out["turns"] == [turn["seq"]]


# ---------------------------------------------------------------------------
# GW3.2 Component 1b: the editor/writer legs pass their per-project SUBSTRATE as
# cache_prefix and the persona TAIL (not the substrate) as system_prompt.
# ---------------------------------------------------------------------------


def test_editor_leg_passes_substrate_as_cache_prefix_and_persona_tail(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "hi", addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    call = provider.calls[0]
    assert call["cache_prefix"] == EDITOR_PREFIX_MARKER   # substrate cached
    assert call["system_prompt"] == "EDITOR_SYS_MARKER"   # persona tail, not substrate


def test_both_legs_pass_their_own_substrate_as_cache_prefix(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="e", ledger_entry_id="e1", deltas=["e"]),
        FakeResp(content="w", ledger_entry_id="w1", deltas=["w"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "go", addressed="both")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="both")

    # editor leg carries the editor substrate + editor persona tail
    assert provider.calls[0]["cache_prefix"] == EDITOR_PREFIX_MARKER
    assert provider.calls[0]["system_prompt"] == "EDITOR_SYS_MARKER"
    # writer leg carries the writer substrate + writer persona tail
    assert provider.calls[1]["cache_prefix"] == WRITER_PREFIX_MARKER
    assert provider.calls[1]["system_prompt"] == "WRITER_SYS_MARKER"


def test_concept_preamble_rides_the_tail_not_the_cache_prefix(table_db, monkeypatch):
    """Concept-mode framing prepends to the system_prompt TAIL only — the cached
    substrate stays byte-identical to a normal-mode turn (so both share the cache
    entry). The preamble is small and lives on the non-cached side."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="shaping", ledger_entry_id="e1", deltas=["shaping"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "shape this",
        quotes=[{"doc": "concept", "block_id": "c1", "text": "A premise."}],
        addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    call = provider.calls[0]
    assert _CONCEPT_PHRASE in call["system_prompt"]       # preamble on the tail
    assert "EDITOR_SYS_MARKER" in call["system_prompt"]
    assert call["cache_prefix"] == EDITOR_PREFIX_MARKER    # substrate unpolluted


# ---------------------------------------------------------------------------
# (DM2) a delivered chat leg auto-resolves its informational ledger row
# ---------------------------------------------------------------------------


def test_chat_leg_auto_resolves_ledger_row_accepted(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    # the ledger row the delivered leg should resolve (the fake provider carries
    # its id on the response, exactly as the real provider does).
    table_db.ledger_entries.insert_one({
        "_id": "led-1", "workflow": "table.editor", "is_error": False,
        "outcome": None, "outcome_events": []})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="led-1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "hi", addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    assert table_db.ledger_entries.find_one({"_id": "led-1"})["outcome"] == "accepted"


def test_accept_resolves_before_persist_order(table_db, monkeypatch):
    """Bug fix (Group D): the informational ledger row must resolve to
    ``accepted`` BEFORE the turn is persisted. Resolving first closes the
    persist->resolve clobber window (a concurrent dismiss landing in that gap
    would otherwise be overwritten back to "accepted"), and it means the
    persist checkpoint (turn exists => leg is skipped on retry) now covers the
    accept resolve too — a crash between persist and resolve can no longer
    strand the row at outcome:null forever."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    table_db.ledger_entries.insert_one({
        "_id": "led-1", "workflow": "table.editor", "is_error": False,
        "outcome": None, "outcome_events": []})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="led-1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    order = []
    real_resolve = table_pipeline.ledger.resolve_informational
    real_append = table_pipeline.table_service.append_ai_turn

    def spy_resolve(entry_id, action):
        order.append("resolve_informational")
        return real_resolve(entry_id, action)

    def spy_append(*args, **kwargs):
        order.append("append_ai_turn")
        return real_append(*args, **kwargs)

    monkeypatch.setattr(table_pipeline.ledger, "resolve_informational", spy_resolve)
    monkeypatch.setattr(table_pipeline.table_service, "append_ai_turn", spy_append)

    author = table_service.append_author_turn(PID, "hi", addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    assert order == ["resolve_informational", "append_ai_turn"]


def test_errored_leg_leaves_ledger_outcome_null(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    # an error leg raises BEFORE the persist/resolve step, so its row stays
    # outcome:null + is_error (it displays as `error`, never resolved).
    table_db.ledger_entries.insert_one({
        "_id": "err-1", "workflow": "table.editor", "is_error": True,
        "outcome": None, "outcome_events": []})
    provider = FakeProvider([
        FakeResp(content="boom", is_error=True, ledger_entry_id="err-1"),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "hi", addressed="editor")
    with pytest.raises(RuntimeError):
        table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                      addressed="editor")

    row = table_db.ledger_entries.find_one({"_id": "err-1"})
    assert row["outcome"] is None and row["is_error"] is True


# ---------------------------------------------------------------------------
# (Group A) every leg locks the CLI rollback path down: allowed_tools=[], max_turns=1
# ---------------------------------------------------------------------------


def test_every_leg_passes_no_tools_and_single_turn(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="e", ledger_entry_id="e1", deltas=["e"]),
        FakeResp(content="w", ledger_entry_id="w1", deltas=["w"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "go", addressed="both")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="both")

    # BOTH legs (editor + writer) must lock tools off and cap at a single turn.
    assert len(provider.calls) == 2
    for call in provider.calls:
        assert call["allowed_tools"] == []
        assert call["max_turns"] == 1


# ---------------------------------------------------------------------------
# (b) addressed=both — editor then writer in ONE run; writer sees editor's turn
# ---------------------------------------------------------------------------


def test_both_runs_editor_then_writer_and_writer_sees_editor_turn(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="EDITOR_REPLY_TEXT_MARKER", ledger_entry_id="e1",
                 deltas=["EDITOR_REPLY_TEXT_MARKER"]),
        FakeResp(content="WRITER_REPLY_MARKER", ledger_entry_id="w1",
                 deltas=["WRITER_REPLY_MARKER"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "What next?", addressed="both")
    ctx = FakeCtx()

    out = table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"],
                                        addressed="both")

    # TWO calls: editor first, writer second.
    assert [c["workflow"] for c in provider.calls] == ["table.editor", "table.writer"]
    # The writer's prompt carries the editor's just-persisted turn text.
    assert "EDITOR_REPLY_TEXT_MARKER" in provider.calls[1]["prompt"]

    # TWO persisted turns, editor before writer, ascending seq.
    persisted = [t for t in table_service.list_turns(PID)
                 if t["speaker"] in ("editor", "writer")]
    assert [t["speaker"] for t in persisted] == ["editor", "writer"]
    assert persisted[0]["seq"] < persisted[1]["seq"]
    assert out["turns"] == [persisted[0]["seq"], persisted[1]["seq"]]

    # FOUR turn events total (start+end for each leg).
    states = [t["state"] for t in ctx.turn_events()]
    assert states == ["start", "end", "start", "end"]


# ---------------------------------------------------------------------------
# (c) interjection — an author turn between the legs lands in the writer prompt
# ---------------------------------------------------------------------------


def test_author_interjection_between_legs_reaches_writer_prompt(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})

    def interject(call_idx):
        # After the EDITOR leg's provider call (idx 0), the author interjects —
        # persisted immediately, BEFORE the writer leg rebuilds history.
        if call_idx == 0:
            table_service.append_author_turn(PID, "INTERJECT_MARKER wait — make it colder.")

    provider = FakeProvider([
        FakeResp(content="EDITOR_OK", ledger_entry_id="e1", deltas=["EDITOR_OK"]),
        FakeResp(content="WRITER_OK", ledger_entry_id="w1", deltas=["WRITER_OK"]),
    ], on_call=interject)
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "What next?", addressed="both")
    ctx = FakeCtx()

    table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"], addressed="both")

    # The writer's rebuilt history includes the interjection (no queue needed).
    assert "INTERJECT_MARKER" in provider.calls[1]["prompt"]


# ---------------------------------------------------------------------------
# (d) provider error — RuntimeError, no persist, no turn-end, sanitized message
# ---------------------------------------------------------------------------


def test_provider_error_raises_sanitized_and_persists_nothing(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="raw provider 500 internal boom trace", is_error=True),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "How is this?", addressed="editor")
    ctx = FakeCtx()

    with pytest.raises(RuntimeError) as exc:
        table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"],
                                      addressed="editor")

    # Sanitized: no raw provider internals leak through the message.
    msg = str(exc.value)
    assert "boom" not in msg and "trace" not in msg
    assert "AI service" in msg

    # Durable failure honesty (Group B): NO editor turn, but a ``system`` error
    # turn IS persisted carrying the sanitized text + payload.error.
    turns = table_service.list_turns(PID)
    assert [t["speaker"] for t in turns] == ["author", "system"]
    sys_turn = turns[-1]
    assert sys_turn["payload"] == {"error": True, "reply_to": author["seq"]}
    assert "boom" not in sys_turn["text"] and "AI service" in sys_turn["text"]
    # The system turn is NOT a persona reply — a retry re-runs the editor leg.
    assert table_service.find_reply(PID, "editor", author["seq"]) is None

    # A turn "start" fired, but NO turn "end" for the failed leg.
    states = [t["state"] for t in ctx.turn_events()]
    assert "end" not in states
    assert states == ["start"]


# ---------------------------------------------------------------------------
# (Group B) retry checkpoint — a "both" whose writer failed re-runs ONLY writer
# ---------------------------------------------------------------------------


def test_retry_skips_persisted_editor_leg_no_double_bill(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})

    author = table_service.append_author_turn(PID, "What next?", addressed="both")

    # First run: editor succeeds (persists), writer errors → job raises.
    p1 = FakeProvider([
        FakeResp(content="EDITOR_DONE", ledger_entry_id="e1", deltas=["EDITOR_DONE"]),
        FakeResp(content="writer boom", is_error=True),
    ])
    _install(monkeypatch, p1)
    with pytest.raises(RuntimeError):
        table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                      addressed="both")
    assert len(p1.calls) == 2  # editor + writer both attempted
    # editor reply landed; writer did not
    assert table_service.find_reply(PID, "editor", author["seq"]) is not None
    assert table_service.find_reply(PID, "writer", author["seq"]) is None

    # Retry the SAME "both": editor is checkpointed (skipped) — ONLY writer runs.
    p2 = FakeProvider([
        FakeResp(content="WRITER_DONE", ledger_entry_id="w1", deltas=["WRITER_DONE"]),
    ])
    _install(monkeypatch, p2)
    ctx2 = FakeCtx(job_id="job2")
    out = table_pipeline.run_table_turn(ctx2, PID, author_seq=author["seq"],
                                        addressed="both")

    assert len(p2.calls) == 1                       # NO editor re-bill
    assert p2.calls[0]["workflow"] == "table.writer"
    # Only the writer leg emitted turn events on the retry (editor skipped).
    assert [d["speaker"] for d in ctx2.turn_events()] == ["writer", "writer"]
    # Summary carries both legs' seqs (editor via checkpoint, writer fresh).
    editor_seq = table_service.find_reply(PID, "editor", author["seq"])["seq"]
    writer_seq = table_service.find_reply(PID, "writer", author["seq"])["seq"]
    assert out["turns"] == [editor_seq, writer_seq]


# ---------------------------------------------------------------------------
# (Group D) canon + calibration loaded ONCE per job (not per leg)
# ---------------------------------------------------------------------------


def test_context_loaders_called_once_for_both_run(table_db, monkeypatch):
    """A "both" run reads canon and calibration EXACTLY ONCE each — persona
    context is loaded once and threaded into both legs' prompts AND the known-id
    canon parse, killing the old 3× canon / 2× calibration re-reads."""
    from app.services import calibration_service, canon_service, voice_anchor_service

    canon_calls = {"n": 0}
    rules_calls = {"n": 0}

    def spy_canon(project_id):
        canon_calls["n"] += 1
        return "[fact:F1] a fact."

    def spy_rules(genres=None, project_id=None):
        rules_calls["n"] += 1
        return []

    monkeypatch.setattr(canon_service, "render_canon_block", spy_canon)
    monkeypatch.setattr(calibration_service, "get_applicable_rules", spy_rules)
    monkeypatch.setattr(calibration_service, "list_calibration_examples",
                        lambda *a, **k: [])
    monkeypatch.setattr(voice_anchor_service, "approved_anchors", lambda *a, **k: [])

    provider = FakeProvider([
        FakeResp(content="e", ledger_entry_id="e1", deltas=["e"]),
        FakeResp(content="w", ledger_entry_id="w1", deltas=["w"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "go", addressed="both")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="both")

    assert canon_calls["n"] == 1   # ONE canon render for the whole job
    assert rules_calls["n"] == 1   # ONE calibration read for the whole job


# ---------------------------------------------------------------------------
# (e) empty-canon / no-anchors project degrades gracefully
# ---------------------------------------------------------------------------


def test_degrades_when_context_loads_fail(table_db, monkeypatch):
    _patch_prompts(monkeypatch)

    def boom(project_id, canon_block=None):
        raise RuntimeError("canon/manuscript down")

    monkeypatch.setattr(table_pipeline, "_known_ids", boom)
    provider = FakeProvider([
        FakeResp(content="still works", ledger_entry_id="e1", deltas=["still works"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "hi", addressed="editor")
    ctx = FakeCtx()

    out = table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"],
                                        addressed="editor")

    persisted = [t for t in table_service.list_turns(PID) if t["speaker"] == "editor"]
    assert len(persisted) == 1
    assert persisted[0]["text"] == "still works"
    assert persisted[0]["citations"] == []  # empty known ids → nothing validates
    assert out["turns"] == [persisted[0]["seq"]]


# ---------------------------------------------------------------------------
# (f) every provider call passes the right workflow
# ---------------------------------------------------------------------------


def test_every_call_passes_table_workflow(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="e", ledger_entry_id="e1", deltas=["e"]),
        FakeResp(content="w", ledger_entry_id="w1", deltas=["w"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "go", addressed="both")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="both")

    assert {c["workflow"] for c in provider.calls} == {"table.editor", "table.writer"}
    assert all(c["workflow"] in ("table.editor", "table.writer")
               for c in provider.calls)


# ---------------------------------------------------------------------------
# (g) concurrent seq collision — reserve_seq + append_ai_turn stay distinct
# ---------------------------------------------------------------------------


def test_concurrent_reserve_and_append_distinct_seqs(table_db, monkeypatch):
    """Two threads each reserve a seq then persist an AI turn; both land with
    DISTINCT seqs — the atomic $inc counter guarantees it (mongomock doesn't
    lock, so we wrap find_one_and_update to emulate the server-side guarantee)."""
    lock = threading.Lock()
    raw = mongomock.collection.Collection.find_one_and_update

    def locked(self, *args, **kwargs):
        with lock:
            return raw(self, *args, **kwargs)

    monkeypatch.setattr(mongomock.collection.Collection,
                        "find_one_and_update", locked)

    def push(i):
        seq = table_service.reserve_seq(PID)
        speaker = "editor" if i % 2 == 0 else "writer"
        return table_service.append_ai_turn(PID, seq=seq, speaker=speaker,
                                             text=f"turn {i}")["seq"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        seqs = list(pool.map(push, range(40)))

    assert len(seqs) == 40
    assert len(set(seqs)) == 40  # all distinct — no shared seq
    # both persisted for real
    persisted = table_service.list_turns(PID, limit=100)
    assert len(persisted) == 40
    assert len({t["seq"] for t in persisted}) == 40


# ---------------------------------------------------------------------------
# addressed=writer — single writer leg (symmetry with editor-only)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# (Group E) _known_ids populates concept + letter pids from the real stores
# ---------------------------------------------------------------------------


def test_known_ids_populates_concept_and_letter(table_db, monkeypatch):
    """The real _known_ids builds its keys from CITABLE_DOCS and fills concept
    (galley block ids) + letter (latest review's rendered pids), so the model can
    cite across the galley, not just manuscript/canon."""
    from app.services import canon_service, concept_service, document_service, review_service

    # canon block → one fact id.
    monkeypatch.setattr(canon_service, "render_canon_block",
                        lambda *a, **k: "[fact:FCANON] a fact.")

    # A manuscript block.
    document_service.get_or_create_manuscript(PID)
    table_db.documents.update_one(
        {"project_id": PID, "kind": "manuscript"},
        {"$set": {"blocks": [{"id": "mblk-1", "text": "hi", "origin": "writer"}]}},
    )
    # A concept doc with two blocks AND two outline entries (beats live on it).
    concept_service.get_or_create_concept(PID)
    table_db.documents.update_one(
        {"project_id": PID, "kind": "concept"},
        {"$set": {"blocks": [{"id": "cblk-1", "text": "c1", "origin": "writer"},
                             {"id": "cblk-2", "text": "c2", "origin": "writer"}],
                  "beats": [{"id": "beat-1", "title": "Opening", "summary": "",
                             "status": "idea", "order": 0, "kind": "scene",
                             "expanded_job_ids": []},
                            {"id": "beat-2", "title": "Turn", "summary": "",
                             "status": "idea", "order": 1, "kind": "beat",
                             "expanded_job_ids": []}]}},
    )
    # A persisted review with a letter.
    table_db[review_service.REVIEWS].insert_one({
        "_id": "revX", "project_id": PID, "status": "done",
        "created_at": __import__("datetime").datetime(2026, 6, 1),
        "letter_md": "## Read\nprose.", "scorecard": [{"dimension": "voice"}],
    })

    known = table_pipeline._known_ids(PID)

    assert set(known) == set(table_pipeline.CITABLE_DOCS)
    assert known["canon"] == {"FCANON"}
    assert known["manuscript"] == {"mblk-1"}
    assert known["concept"] == {"cblk-1", "cblk-2"}
    assert known["outline"] == {"beat-1", "beat-2"}   # beat ids are the outline pids
    assert "score-voice" in known["letter"]
    assert "lt-revX-sign" in known["letter"]


def test_writer_only_single_call(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="a draft", ledger_entry_id="w1", deltas=["a draft"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "draft me a line", addressed="writer")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="writer")

    assert len(provider.calls) == 1
    assert provider.calls[0]["workflow"] == "table.writer"
    assert provider.calls[0]["system_prompt"] == "WRITER_SYS_MARKER"
    persisted = [t for t in table_service.list_turns(PID) if t["speaker"] == "writer"]
    assert len(persisted) == 1


# ---------------------------------------------------------------------------
# Phase 3 Task 1: turn start/end events carry ``kind`` (so the UI can show an
# honest "drafting…" state per leg). Text legs carry kind="text" (regression).
# ---------------------------------------------------------------------------


def test_turn_events_carry_kind_text_for_persona_legs(table_db, monkeypatch):
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="e", ledger_entry_id="e1", deltas=["e"]),
        FakeResp(content="w", ledger_entry_id="w1", deltas=["w"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "go", addressed="both")
    ctx = FakeCtx()
    table_pipeline.run_table_turn(ctx, PID, author_seq=author["seq"],
                                  addressed="both")

    events = ctx.turn_events()
    # every turn start AND end event carries kind (default "text" for personas)
    assert all("kind" in e for e in events)
    assert {e["kind"] for e in events} == {"text"}
    # order preserved: editor start/end then writer start/end
    assert [e["state"] for e in events] == ["start", "end", "start", "end"]


# ---------------------------------------------------------------------------
# Phase 3 Task 4: the letter from the table — run the review pipeline inner,
# then append a `letter` turn referencing the persisted review.
# ---------------------------------------------------------------------------


def test_run_table_letter_appends_letter_turn(table_db, monkeypatch):
    import app.services.review_pipeline as review_pipeline

    def fake_run_review(ctx, project_id, review_id, depth, basis="manuscript"):
        return {"review_id": review_id, "status": "done", "depth": depth}

    monkeypatch.setattr(review_pipeline, "run_review", fake_run_review)

    ctx = FakeCtx()
    out = table_pipeline.run_table_letter(ctx, PID, "rev-1", "letter+comments")

    letters = [t for t in table_service.list_turns(PID) if t["kind"] == "letter"]
    assert len(letters) == 1
    assert letters[0]["payload"]["review_id"] == "rev-1"
    assert letters[0]["speaker"] == "editor"
    assert out["review_id"] == "rev-1"
    # the letter turn's start/end events carry kind="letter"
    assert any(e.get("kind") == "letter" for e in ctx.turn_events())


def test_run_table_letter_failure_persists_system_turn(table_db, monkeypatch):
    import app.services.review_pipeline as review_pipeline

    def boom(ctx, project_id, review_id, depth, basis="manuscript"):
        raise RuntimeError("letter blew up")

    monkeypatch.setattr(review_pipeline, "run_review", boom)

    with pytest.raises(RuntimeError):
        table_pipeline.run_table_letter(FakeCtx(), PID, "rev-1", "letter+comments")

    sys_turns = [t for t in table_service.list_turns(PID) if t["speaker"] == "system"]
    assert len(sys_turns) == 1
    assert sys_turns[0]["payload"].get("error") is True
    # no letter turn on failure
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "letter"]


def test_letter_payload_carries_hook_and_note_counts(table_db, monkeypatch):
    """Group G (P3 review): the letter turn's payload carries the opening hook +
    severity counts at creation, so the delivery card renders without a full
    review fetch."""
    import app.services.review_pipeline as review_pipeline

    monkeypatch.setattr(review_pipeline, "run_review",
                        lambda ctx, project_id, review_id, depth, basis="manuscript": {"status": "done"})
    monkeypatch.setattr(
        table_pipeline.review_service, "get_review",
        lambda review_id: {
            "letter_md": "# Dear writer\n\nThe opening pulls hard and true.\n\nMore…",
            "anchored": [{"severity": "must"}, {"severity": "should"},
                         {"severity": "strength"}],
            "general_notes": [{"severity": "should"}],
        })

    table_pipeline.run_table_letter(FakeCtx(), PID, "rev-9", "letter+comments")

    (lt,) = [t for t in table_service.list_turns(PID) if t["kind"] == "letter"]
    assert lt["payload"]["review_id"] == "rev-9"
    assert lt["payload"]["hook"] == "Dear writer"
    assert lt["payload"]["note_counts"] == {"must": 1, "should": 2, "strength": 1}


def test_letter_receipt_data_read_failure_is_non_fatal(table_db, monkeypatch):
    import app.services.review_pipeline as review_pipeline

    monkeypatch.setattr(review_pipeline, "run_review",
                        lambda ctx, project_id, review_id, depth, basis="manuscript": {"status": "done"})

    def boom(review_id):
        raise RuntimeError("review read failed")

    monkeypatch.setattr(table_pipeline.review_service, "get_review", boom)
    out = table_pipeline.run_table_letter(FakeCtx(), PID, "rev-9", "letter")
    (lt,) = [t for t in table_service.list_turns(PID) if t["kind"] == "letter"]
    assert lt["payload"]["review_id"] == "rev-9"
    assert "hook" not in lt["payload"]  # absent, never a crash
    assert out["review_id"] == "rev-9"


# ---------------------------------------------------------------------------
# Phase 3 Task 5: post-accept enrichment — canon facts + (above threshold)
# voice anchors surface as approval slips. Best-effort: failures never raise.
# ---------------------------------------------------------------------------


def _seed_manuscript_wc(word_count):
    from app.core.database import db as _db

    _db.db.documents.insert_one({
        "_id": "doc-pa", "project_id": PID, "kind": "manuscript",
        "blocks": [], "word_count": word_count})


def test_run_post_accept_posts_fact_and_anchor_slips(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction
    import app.services.voice_anchor_service as vas

    _seed_manuscript_wc(5000)  # above VOICE_PROPOSE_THRESHOLD
    monkeypatch.setattr(
        canon_extraction, "extract_facts",
        lambda project_id, source_text, source_ref, source_kind, job_id=None:
            [{"id": "f1"}, {"id": "f2"}])
    monkeypatch.setattr(vas, "propose_anchors",
                        lambda ctx, project_id: [{"id": "a1"}])

    table_service.queue_post_accept_item(PID, "applied text", "b1")
    out = table_pipeline.run_post_accept(FakeCtx(), PID)

    facts = [t for t in table_service.list_turns(PID) if t["kind"] == "fact"]
    anchors = [t for t in table_service.list_turns(PID) if t["kind"] == "anchor"]
    assert [f["payload"]["fact_id"] for f in facts] == ["f1", "f2"]
    assert all(f["payload"]["state"] == "proposed" for f in facts)
    assert [a["payload"]["anchor_id"] for a in anchors] == ["a1"]
    assert out == {"facts": 2, "anchors": 1, "extracted": 1, "deduped": 0}


def test_run_post_accept_below_threshold_no_anchor_call(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction
    import app.services.voice_anchor_service as vas

    _seed_manuscript_wc(100)  # below threshold
    monkeypatch.setattr(
        canon_extraction, "extract_facts",
        lambda project_id, source_text, source_ref, source_kind, job_id=None: [])
    called = {"n": 0}

    def _spy(ctx, project_id):
        called["n"] += 1
        return []

    monkeypatch.setattr(vas, "propose_anchors", _spy)
    table_service.queue_post_accept_item(PID, "t", "b1")
    out = table_pipeline.run_post_accept(FakeCtx(), PID)
    assert called["n"] == 0  # DM6 trigger gated by the word threshold
    assert out["anchors"] == 0


def test_run_post_accept_extraction_failure_is_swallowed(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction
    import app.services.voice_anchor_service as vas

    _seed_manuscript_wc(5000)

    def _boom(project_id, source_text, source_ref, source_kind, job_id=None):
        raise RuntimeError("extraction blew up")

    monkeypatch.setattr(canon_extraction, "extract_facts", _boom)
    monkeypatch.setattr(vas, "propose_anchors",
                        lambda ctx, project_id: [{"id": "a1"}])

    # canon fails, but anchors still run AND the accept-side job never raises
    table_service.queue_post_accept_item(PID, "t", "b1")
    out = table_pipeline.run_post_accept(FakeCtx(), PID)
    assert out["facts"] == 0 and out["anchors"] == 1


def test_post_accept_slips_carry_their_prose_as_text(table_db, monkeypatch):
    """Group D (P3 review): the frontend renders turn.text as the slip body — a
    fact/anchor turn must carry the proposed prose, never a blank line."""
    import app.services.canon_extraction as canon_extraction
    import app.services.voice_anchor_service as vas

    _seed_manuscript_wc(5000)
    monkeypatch.setattr(
        canon_extraction, "extract_facts",
        lambda project_id, source_text, source_ref, source_kind, job_id=None:
            [{"id": "f1", "text": "Corin lives in Graywater."}])
    monkeypatch.setattr(vas, "propose_anchors",
                        lambda ctx, project_id:
                            [{"id": "a1", "text": "The tide went out."}])

    table_service.queue_post_accept_item(PID, "applied text", "b1")
    table_pipeline.run_post_accept(FakeCtx(), PID)

    (fact,) = [t for t in table_service.list_turns(PID) if t["kind"] == "fact"]
    (anchor,) = [t for t in table_service.list_turns(PID) if t["kind"] == "anchor"]
    assert fact["text"] == "Corin lives in Graywater."
    assert anchor["text"] == "The tide went out."


# --- R1 (P4 deferral): registry-driven post-accept enrichment -----------------


def test_enrichment_registries_drive_run(table_db, monkeypatch):
    """R1: post-accept enrichment is registry-driven. Batch steps run once per
    drained batch INSIDE the drain loop (a mid-run requeue produces a 2nd batch);
    finalizers run exactly once AFTER the queue is dry; an exception in any step
    is swallowed so siblings still run and the job succeeds."""
    batch_calls = []
    finalizer_calls = []

    def fake_batch(ctx, project_id, items):
        batch_calls.append([i["ref"] for i in items])
        if len(batch_calls) == 1:
            # requeue mid-run → the drain loop must step a SECOND batch
            table_service.queue_post_accept_item(project_id, "more", "ref-2")
        return {"facts": len(items)}

    def boom_batch(ctx, project_id, items):
        raise RuntimeError("batch step blew up")

    def fake_finalizer(ctx, project_id):
        finalizer_calls.append(project_id)
        return {"anchors": 1}

    def boom_finalizer(ctx, project_id):
        raise RuntimeError("finalizer blew up")

    monkeypatch.setattr(table_pipeline, "ENRICHMENT_BATCH_STEPS",
                        [("boom", boom_batch), ("fake", fake_batch)])
    monkeypatch.setattr(table_pipeline, "ENRICHMENT_FINALIZERS",
                        [("boom", boom_finalizer), ("fake", fake_finalizer)])

    table_service.queue_post_accept_item(PID, "first", "ref-1")
    out = table_pipeline.run_post_accept(FakeCtx(), PID)

    assert batch_calls == [["ref-1"], ["ref-2"]]  # once per drained batch
    assert len(finalizer_calls) == 1              # once, after the drain
    assert out == {"facts": 2, "anchors": 1}      # siblings ran despite boom steps


# --- Group E (P3 review): post-accept honesty — drain, dedupe, isolate --------


def _no_anchors(monkeypatch):
    import app.services.voice_anchor_service as vas

    monkeypatch.setattr(vas, "propose_anchors", lambda ctx, project_id: [])


def test_post_accept_drains_all_queued_items_in_one_run(table_db, monkeypatch):
    """Coalescing: rapid accepts queue items; ONE job drains them all — one
    extraction call per queued ref, all in a single run."""
    import app.services.canon_extraction as canon_extraction

    _seed_manuscript_wc(100)  # below anchor threshold
    _no_anchors(monkeypatch)
    calls = []

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        calls.append(source_ref)
        return [{"id": f"f-{source_ref}", "text": f"fact from {source_ref}"}]

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)
    for i in range(3):
        table_service.queue_post_accept_item(PID, f"text {i}", f"ref-{i}")

    out = table_pipeline.run_post_accept(FakeCtx(), PID)

    assert sorted(calls) == ["ref-0", "ref-1", "ref-2"]
    assert out["facts"] == 3
    facts = [t for t in table_service.list_turns(PID) if t["kind"] == "fact"]
    assert len(facts) == 3
    # queue fully drained
    assert table_service.drain_post_accept_items(PID) == []


def test_post_accept_skips_already_processed_refs(table_db, monkeypatch):
    """Idempotency: a source_ref already processed is never re-extracted."""
    import app.services.canon_extraction as canon_extraction

    _seed_manuscript_wc(100)
    _no_anchors(monkeypatch)
    calls = []

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        calls.append(source_ref)
        return []

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)
    table_service.queue_post_accept_item(PID, "text", "ref-x")
    table_pipeline.run_post_accept(FakeCtx(), PID)
    # a retry / duplicate accept queues the SAME ref again
    table_service.queue_post_accept_item(PID, "text", "ref-x")
    table_pipeline.run_post_accept(FakeCtx(), PID)

    assert calls == ["ref-x"]  # extracted exactly once


def test_post_accept_one_bad_slip_never_drops_the_rest(table_db, monkeypatch):
    """Per-slip isolation: one malformed fact (payload reject) is logged and
    skipped; the remaining slips still land."""
    import app.services.canon_extraction as canon_extraction

    _seed_manuscript_wc(100)
    _no_anchors(monkeypatch)
    monkeypatch.setattr(
        canon_extraction, "extract_facts",
        lambda project_id, source_text, source_ref, source_kind, job_id=None: [
            {"id": "good-1", "text": "ok one"},
            {"id": None, "text": "bad — fact_id must be a string"},
            {"id": "good-2", "text": "ok two"},
        ])
    table_service.queue_post_accept_item(PID, "text", "ref-1")

    out = table_pipeline.run_post_accept(FakeCtx(), PID)

    facts = [t for t in table_service.list_turns(PID) if t["kind"] == "fact"]
    assert [f["payload"]["fact_id"] for f in facts] == ["good-1", "good-2"]
    assert out["facts"] == 2


# ---------------------------------------------------------------------------
# GW3 P6 A3: concept-aware Editor/Writer framing — a prompt-framing change fired
# ONLY when EVERY quote a turn brings to the table is from the CONCEPT doc.
# ---------------------------------------------------------------------------

_CONCEPT_PHRASE = "CONCEPT MODE"


def test_concept_quotes_trigger_concept_mode_framing(table_db, monkeypatch):
    """All-concept quotes → the concept-mode preamble is prepended to the persona
    system prompt (the marker AND the preamble both reach the provider)."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="shaping the concept", ledger_entry_id="e1",
                 deltas=["shaping the concept"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "shape this",
        quotes=[{"doc": "concept", "block_id": "c1",
                 "text": "A city that forgets its dead."}],
        addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE in sys_prompt          # concept framing prepended
    assert "EDITOR_SYS_MARKER" in sys_prompt      # persona prompt still present


def test_manuscript_quotes_no_concept_framing(table_db, monkeypatch):
    """All-manuscript quotes → normal manuscript behavior, no concept preamble."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "tighten this",
        quotes=[{"doc": "manuscript", "block_id": "m1",
                 "text": "The kettle screamed."}],
        addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE not in sys_prompt
    assert sys_prompt == "EDITOR_SYS_MARKER"      # marker only, unwrapped


def test_concept_tab_with_manuscript_quote_no_concept_framing(table_db, monkeypatch):
    """UNION-trigger guard (ultra review, #32): on the Concept tab BUT with a
    MANUSCRIPT quote brought, the concept preamble must NOT fire — it would tell
    the personas not to do the line-level edit the writer asked for. The brought
    quote's doc wins over the tab signal."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "tighten this line",
        quotes=[{"doc": "manuscript", "block_id": "m1",
                 "text": "The kettle screamed."}],
        addressed="editor", context_doc="concept")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE not in sys_prompt       # manuscript quote wins over the tab
    assert sys_prompt == "EDITOR_SYS_MARKER"


def test_concept_tab_no_quotes_gets_concept_framing(table_db, monkeypatch):
    """The tab trigger's genuine purpose (the UAT GW3-1 repro): on the Concept tab
    with NO quotes brought, the concept preamble fires."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "give me feedback on the concept", addressed="editor",
        context_doc="concept")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE in sys_prompt           # tab trigger fires with no quotes


# ---------------------------------------------------------------------------
# GW3 P6 A4: run_canon_extract — the DEDICATED canon-extract job for
# writer-selected text (#1) and concept sections (#2). Posts fact slips via the
# SAME slip path as post-accept, but runs NO voice-anchor pass (no extra bill),
# and dedupes on (source_ref, content_hash) so an edit re-extracts.
# ---------------------------------------------------------------------------


def test_run_canon_extract_posts_fact_slips_and_no_anchor_pass(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction
    import app.services.voice_anchor_service as vas

    seen = {}

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        seen["source_kind"] = source_kind
        return [{"id": "f1", "text": "Corin lives in Graywater."}]

    anchor_calls = {"n": 0}

    def spy_anchors(ctx, project_id):
        anchor_calls["n"] += 1
        return [{"id": "a1", "text": "The tide went out."}]

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)
    monkeypatch.setattr(vas, "propose_anchors", spy_anchors)

    out = table_pipeline.run_canon_extract(
        FakeCtx(), PID, "some concept text", SourceKind.CONCEPT, "c1")

    # a fact slip landed, proposed, carrying its prose as text.
    (fact,) = [t for t in table_service.list_turns(PID) if t["kind"] == "fact"]
    assert fact["payload"]["state"] == "proposed"
    assert fact["text"] == "Corin lives in Graywater."
    # the concept source_kind flowed through to extraction.
    assert seen["source_kind"] is SourceKind.CONCEPT
    # NO voice-anchor pass — the dedicated extract job never runs the finalizer.
    assert anchor_calls["n"] == 0
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "anchor"]
    assert out == {"facts": 1, "extracted": 1, "deduped": 0}


def test_run_canon_extract_idempotent_same_text_noop(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction

    calls = {"n": 0}

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        calls["n"] += 1
        return [{"id": "f1", "text": "a fact."}]

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)

    table_pipeline.run_canon_extract(FakeCtx(), PID, "same text",
                                     SourceKind.CONCEPT, "c1")
    table_pipeline.run_canon_extract(FakeCtx(), PID, "same text",
                                     SourceKind.CONCEPT, "c1")

    assert calls["n"] == 1  # unchanged re-extract is a dedupe no-op


def test_run_canon_extract_reextracts_after_edit_same_ref(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction

    calls = {"n": 0}

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        calls["n"] += 1
        return []

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)

    # same stable ref, but the section text CHANGED (an edit) → re-extract.
    table_pipeline.run_canon_extract(FakeCtx(), PID, "A", SourceKind.CONCEPT, "c1")
    table_pipeline.run_canon_extract(FakeCtx(), PID, "B", SourceKind.CONCEPT, "c1")

    assert calls["n"] == 2  # changed content under the stable ref re-extracts


def test_run_canon_extract_result_distinguishes_deduped_from_empty(table_db, monkeypatch):
    """The job result must tell an ALREADY-COMMITTED no-op apart from a genuine run
    that found no durable facts — both used to report facts:0 (A4 review #4). The
    `extracted`/`deduped` counts disambiguate so the desk can render an honest
    'already committed' acknowledgement instead of a misleading 'extracted 0'."""
    import app.services.canon_extraction as canon_extraction

    def spy_extract(project_id, source_text, source_ref, source_kind, job_id=None):
        return []  # a genuine extraction that yields no durable facts

    monkeypatch.setattr(canon_extraction, "extract_facts", spy_extract)

    # First run: a real extraction that found nothing — extracted, NOT deduped.
    first = table_pipeline.run_canon_extract(
        FakeCtx(), PID, "text", SourceKind.CONCEPT, "c1")
    assert first == {"facts": 0, "extracted": 1, "deduped": 0}

    # Second identical run: a dedupe no-op — deduped, NOT extracted.
    second = table_pipeline.run_canon_extract(
        FakeCtx(), PID, "text", SourceKind.CONCEPT, "c1")
    assert second == {"facts": 0, "extracted": 0, "deduped": 1}


def test_concept_mode_predicate_normalizes_doc_case_and_whitespace():
    """A3 defense-in-depth: TableQuote.doc is free-form (not a Literal), so a
    client can send 'Concept' / 'CONCEPT' / 'concept ' — those render as concept
    chips, so the concept-mode trigger must match them too (case- and space-
    insensitive) while staying strict about the doc IDENTITY."""
    cm = table_pipeline._concept_mode
    assert cm([{"doc": "concept"}]) is True
    assert cm([{"doc": "Concept"}]) is True
    assert cm([{"doc": "CONCEPT"}]) is True
    assert cm([{"doc": "  concept "}]) is True
    assert cm([{"doc": "concept"}, {"doc": "Concept"}]) is True
    # still strict: any non-concept doc, a mix, an empty list, or a null doc → off
    assert cm([{"doc": "manuscript"}]) is False
    assert cm([{"doc": "concept"}, {"doc": "manuscript"}]) is False
    assert cm([]) is False
    assert cm([{"doc": None}]) is False


def test_mixed_quotes_no_concept_framing(table_db, monkeypatch):
    """A mix of concept + manuscript quotes → NOT all-concept, so no preamble."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "look at both",
        quotes=[{"doc": "concept", "block_id": "c1", "text": "A premise."},
                {"doc": "manuscript", "block_id": "m1", "text": "A drafted line."}],
        addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE not in sys_prompt
    assert sys_prompt == "EDITOR_SYS_MARKER"


def test_no_quote_turn_no_concept_framing(table_db, monkeypatch):
    """A no-quote turn stays neutral — concept mode is triggered ONLY by bringing
    concept text to the table, never by an empty quote list."""
    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "concept": set(), "letter": set(),
                                   "continuity": set()})
    provider = FakeProvider([
        FakeResp(content="ok", ledger_entry_id="e1", deltas=["ok"]),
    ])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(PID, "just a question",
                                              addressed="editor")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    sys_prompt = provider.calls[0]["system_prompt"]
    assert _CONCEPT_PHRASE not in sys_prompt
    assert sys_prompt == "EDITOR_SYS_MARKER"


# ---------------------------------------------------------------------------
# GW 3.4 crosscheck (PR 2): continuity turn payload + run_canon_crosscheck
# ---------------------------------------------------------------------------


def test_continuity_turn_kind_validates():
    from app.models.table import TableTurn

    t = TableTurn(project_id="p", seq=1, speaker="system", kind="continuity",
                  text="Crosschecked a fact — no conflicts.")
    assert t.kind == "continuity"


def test_continuity_payload_accepts_shape_and_rejects_bad_outcome():
    from app.models.table import validate_turn_payload

    p = validate_turn_payload("continuity", {
        "fact_id": "f1", "fact_text": "Mina has a daughter.",
        "outcome": "clean", "report": {"facts_checked": 1}})
    assert p["fact_id"] == "f1"
    assert p["outcome"] == "clean"
    assert p["report"] == {"facts_checked": 1}

    # a bad outcome is a ValueError (the service turns it into a 422)
    with pytest.raises(ValueError):
        validate_turn_payload("continuity", {"fact_id": "f1", "outcome": "nope"})


# A ~120-word manuscript body so concept+manuscript clears MIN_WORDS (100).
_XCHECK_QUOTE = "Her daughter was seventeen and lived in Toronto, far below the station."
_LONG_MANUSCRIPT = (
    "The orbital station hummed in the dark like a sleeping animal all through the night. "
    + _XCHECK_QUOTE + " "
    "Mina Park checked the airlock seals twice before the long shift began in earnest. "
    "She thought about the silence that had grown between them over the slow passing years. "
    "The reactor lights flickered once and then held steady again above the humming panels. "
    "Outside the viewport the planet turned slowly beneath a heavy veil of drifting cloud. "
    "She logged the pressure readings and moved down the narrow corridor toward the galley. "
    "The recycled air tasted of warm metal and the burnt remains of old coffee grounds. "
    "She had not slept properly in three long days and the fatigue pulled at her hands. "
    "Somewhere a loose fan rattled against its housing, a small complaint in the wide quiet. "
    "She promised herself that she would finally call home the moment this shift ended."
)


def _install_gate_provider(monkeypatch, script):
    """Patch continuity_gate.get_provider with a model-aware scripted factory.
    Returns the shared recorder list (one dict per provider call)."""
    from app.services import continuity_gate

    recorder: list = []

    class _Resp:
        def __init__(self, content, is_error=False):
            self.content = content
            self.is_error = is_error
            self.ledger_entry_id = "led-x"

    class _Prov:
        def __init__(self, model):
            self.model = model

        def chat(self, **kwargs):
            recorder.append({"model": self.model, **kwargs})
            content, is_error = script(self.model, kwargs)
            return _Resp(content, is_error)

    monkeypatch.setattr(continuity_gate, "get_provider",
                        lambda model="opus", effort="high", timeout=600: _Prov(model))
    return recorder


def _seed_approved_fact(pid, name, text):
    from app.models.canon import EntityType, FactSource, Importance, SourceKind
    from app.services import canon_service

    proposed = canon_service.propose_fact(
        pid, EntityType.CHARACTER, text, entity_name=name,
        importance=Importance.NORMAL, source=FactSource(kind=SourceKind.MANUAL))
    return canon_service.approve_fact(proposed["id"])["id"]


def _seed_story(pid, manuscript="", concept=""):
    from app.services import concept_service, document_service

    document_service.get_or_create_manuscript(pid)
    db.db.documents.update_one(
        {"project_id": pid, "kind": "manuscript"},
        {"$set": {"blocks": [{"id": "m1", "text": manuscript, "origin": "writer"}]}})
    concept_service.get_or_create_concept(pid)
    db.db.documents.update_one(
        {"project_id": pid, "kind": "concept"},
        {"$set": {"blocks": [{"id": "c1", "text": concept, "origin": "writer"}]}})


def _continuity_slip(pid):
    return db.db.table_turns.find_one({"project_id": pid, "kind": "continuity"})


def test_crosscheck_conflicts_posts_one_slip(table_db, monkeypatch):
    import json

    fid = _seed_approved_fact(
        PID, "Mina Park",
        "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    _seed_story(PID, manuscript=_LONG_MANUSCRIPT)

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return json.dumps({"flags": [{
                "fact_id": fid, "draft_quote": _XCHECK_QUOTE,
                "explanation": "Draft says seventeen/Toronto; canon says nine/Vancouver.",
                "severity": "clear"}]}), False
        return ("{}", False)

    recorder = _install_gate_provider(monkeypatch, script)
    ctx = FakeCtx(job_id="job-xc-1")
    out = table_pipeline.run_canon_crosscheck(ctx, PID, fid)

    assert out["outcome"] == "conflicts"
    assert out["facts_checked"] == 1
    # exactly ONE continuity slip, read-only system speaker, tied to the job
    slips = list(db.db.table_turns.find({"project_id": PID, "kind": "continuity"}))
    assert len(slips) == 1
    slip = slips[0]
    assert slip["speaker"] == "system"
    assert slip["job_id"] == "job-xc-1"
    assert slip["payload"]["outcome"] == "conflicts"
    assert slip["payload"]["fact_id"] == fid
    assert slip["payload"]["report"]["flags"]
    # spend rode continuity.verify (no new billed workflow id); repair never runs
    assert any(c["workflow"] == "continuity.verify" for c in recorder)
    assert all(c.get("workflow") != "continuity.repair" for c in recorder)


def test_crosscheck_clean_posts_receipt(table_db, monkeypatch):
    fid = _seed_approved_fact(
        PID, "Mina Park",
        "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    _seed_story(PID, manuscript=_LONG_MANUSCRIPT)

    recorder = _install_gate_provider(
        monkeypatch, lambda m, k: ('{"flags": []}', False))
    ctx = FakeCtx(job_id="job-xc-2")
    out = table_pipeline.run_canon_crosscheck(ctx, PID, fid)

    assert out["outcome"] == "clean"
    slip = _continuity_slip(PID)
    assert slip is not None
    assert slip["payload"]["outcome"] == "clean"
    assert "no conflicts" in slip["text"]
    assert any(c["workflow"] == "continuity.verify" for c in recorder)


def test_crosscheck_skipped_short_makes_no_provider_call(table_db, monkeypatch):
    fid = _seed_approved_fact(
        PID, "Mina Park",
        "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    _seed_story(PID, manuscript="Just a few words here.")  # well under MIN_WORDS

    recorder = _install_gate_provider(
        monkeypatch, lambda m, k: ('{"flags": []}', False))
    ctx = FakeCtx(job_id="job-xc-3")
    out = table_pipeline.run_canon_crosscheck(ctx, PID, fid)

    assert out["outcome"] == "skipped_short"
    assert recorder == [], "too little story must never bill"
    slip = _continuity_slip(PID)
    assert slip["payload"]["outcome"] == "skipped_short"


def test_crosscheck_skipped_gone_when_fact_not_approved(table_db, monkeypatch):
    from app.services import canon_service

    fid = _seed_approved_fact(
        PID, "Mina Park",
        "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    canon_service.retire_fact(fid)                 # no longer in canon
    _seed_story(PID, manuscript=_LONG_MANUSCRIPT)

    recorder = _install_gate_provider(
        monkeypatch, lambda m, k: ('{"flags": []}', False))
    ctx = FakeCtx(job_id="job-xc-4")
    out = table_pipeline.run_canon_crosscheck(ctx, PID, fid)

    assert out["outcome"] == "skipped_gone"
    assert recorder == [], "a gone fact must never bill"
    slip = _continuity_slip(PID)
    assert slip["payload"]["outcome"] == "skipped_gone"
    assert slip["payload"]["fact_id"] == fid


def test_crosscheck_skipped_gone_on_toctou_retire_mid_flight(table_db, monkeypatch):
    """The fact is APPROVED when run_canon_crosscheck checks at the top, but is
    retired while the basis is assembled — the gate's own re-read drops it
    (facts_checked=0). The honest outcome is skipped_gone, NOT a false 'clean'."""
    from app.services import canon_service

    fid = _seed_approved_fact(
        PID, "Mina Park", "Mina Park has a nine-year-old daughter in Vancouver.")
    _seed_story(PID, manuscript=_LONG_MANUSCRIPT)

    real_basis = table_pipeline._crosscheck_basis

    def racing_basis(pid):
        result = real_basis(pid)
        canon_service.retire_fact(fid)  # retired between top-check and gate re-read
        return result

    monkeypatch.setattr(table_pipeline, "_crosscheck_basis", racing_basis)
    recorder = _install_gate_provider(monkeypatch, lambda m, k: ('{"flags": []}', False))
    out = table_pipeline.run_canon_crosscheck(FakeCtx(job_id="job-xc-toctou"), PID, fid)

    assert out["outcome"] == "skipped_gone"
    assert recorder == [], "a fact that vanished mid-flight must never bill"
    assert _continuity_slip(PID)["payload"]["outcome"] == "skipped_gone"


def test_crosscheck_word_count_excludes_structural_headers(table_db, monkeypatch):
    """The MIN_WORDS skip counts STORY prose only — not the '## Concept' /
    '## Manuscript' header tokens the basis prepends. 96 real words: raw
    basis.split() would be 100 (== MIN_WORDS) and NOT skip; the honest count is
    96 < 100 → skipped_short, no bill."""
    fid = _seed_approved_fact(PID, "Mina Park", "Mina Park has a daughter in Vancouver.")
    _seed_story(PID, manuscript=" ".join(["word"] * 96))  # 96 words of prose

    recorder = _install_gate_provider(monkeypatch, lambda m, k: ('{"flags": []}', False))
    out = table_pipeline.run_canon_crosscheck(FakeCtx(job_id="job-xc-hdr"), PID, fid)

    assert out["outcome"] == "skipped_short"
    assert recorder == [], "96 real words is under MIN_WORDS — the headers must not count"


# --- doc-aware concept context (GW3.5 B) -------------------------------------


def _patch_empty_loaders(monkeypatch):
    """Real prompt builders, but hermetic loaders (no DB) so load_persona_context
    runs for real and we can assert the concept reaches the provider."""
    from app.prompts import table_prompts
    from app.services import persona_context
    monkeypatch.setattr(persona_context.calibration_service, "get_applicable_rules",
                        lambda *a, **k: [])
    monkeypatch.setattr(persona_context.calibration_service, "list_calibration_examples",
                        lambda *a, **k: [])
    monkeypatch.setattr(table_prompts.canon_service, "render_canon_block",
                        lambda *a, **k: "")
    monkeypatch.setattr(persona_context.voice_anchor_service, "approved_anchors",
                        lambda *a, **k: [])
    return table_prompts


def test_concept_tab_turn_injects_concept_into_editor_prompt(table_db, monkeypatch):
    """The repro (UAT GW3-1): a Concept-tab author turn with NO quotes now puts the
    concept in the Editor's system prompt (the cacheable prefix)."""
    table_prompts = _patch_empty_loaders(monkeypatch)
    monkeypatch.setattr(table_prompts, "_load_concept",
                        lambda project: "CONCEPT_PROSE_MARKER the whole premise")
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([FakeResp(content="Here's my read.", ledger_entry_id="l1")])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "give me feedback on the concept", addressed="editor",
        context_doc="concept")
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    assert "CONCEPT_PROSE_MARKER" in provider.calls[0]["cache_prefix"]   # full concept present


def test_manuscript_tab_turn_gets_light_concept_excerpt(table_db, monkeypatch):
    """A manuscript-tab turn (the default) gets a LIGHT excerpt, not the full
    concept — the premise orients while the body stays quote-driven."""
    from app.core.config import settings

    table_prompts = _patch_empty_loaders(monkeypatch)
    monkeypatch.setattr(table_prompts, "_load_concept",
                        lambda project: " ".join(f"c{i}" for i in range(300)))
    _patch_known_ids(monkeypatch, {"canon": set(), "manuscript": set(),
                                   "letter": set(), "continuity": set()})
    provider = FakeProvider([FakeResp(content="ok", ledger_entry_id="l1")])
    _install(monkeypatch, provider)

    author = table_service.append_author_turn(
        PID, "how's the draft", addressed="editor")   # no context_doc -> manuscript
    table_pipeline.run_table_turn(FakeCtx(), PID, author_seq=author["seq"],
                                  addressed="editor")

    prefix = provider.calls[0]["cache_prefix"]
    assert "c0" in prefix and "…" in prefix                           # truncated excerpt
    assert f"c{settings.CONCEPT_LIGHT_WORD_BUDGET + 50}" not in prefix


def test_canceled_extract_can_be_run_again(table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction

    calls = []

    def cancel_first_time(project_id, source_text, source_ref, source_kind,
                          job_id=None):
        calls.append(source_ref)
        if len(calls) == 1:
            raise JobCanceled()
        return [{"id": "f1", "text": "a fact."}]

    monkeypatch.setattr(canon_extraction, "extract_facts", cancel_first_time)

    with pytest.raises(JobCanceled):
        table_pipeline.run_canon_extract(FakeCtx(), PID, "same text",
                                         SourceKind.CONCEPT, "c1")
    out = table_pipeline.run_canon_extract(FakeCtx(), PID, "same text",
                                           SourceKind.CONCEPT, "c1")

    assert out == {"facts": 1, "extracted": 1, "deduped": 0}


def test_canceled_post_accept_keeps_the_unfinished_sections_queued(
        table_db, monkeypatch):
    import app.services.canon_extraction as canon_extraction

    _seed_manuscript_wc(100)
    _no_anchors(monkeypatch)
    calls = []

    def cancel_on_second(project_id, source_text, source_ref, source_kind,
                         job_id=None):
        calls.append(source_ref)
        if len(calls) == 2:
            raise JobCanceled()
        return []

    monkeypatch.setattr(canon_extraction, "extract_facts", cancel_on_second)
    for i in range(3):
        table_service.queue_post_accept_item(PID, f"text {i}", f"ref-{i}")

    with pytest.raises(JobCanceled):
        table_pipeline.run_post_accept(FakeCtx(), PID)
    out = table_pipeline.run_post_accept(FakeCtx(), PID)

    # ref-0 finished before the cancel and is not billed again; the interrupted
    # section and the one never reached are both picked up.
    assert calls == ["ref-0", "ref-1", "ref-1", "ref-2"]
    assert out["extracted"] == 2 and out["deduped"] == 1


@pytest.mark.parametrize("request_payload", [
    None,                  # a chat reply
    {"mode": "append"},    # a draft, e.g. after taking a riff pitch
    {"mode": "riff"},
])
def test_canceled_reply_leaves_a_retry_behind(table_db, monkeypatch,
                                              request_payload):
    import app.services.table_proposals as table_proposals
    import app.services.table_riff as table_riff

    _patch_prompts(monkeypatch)
    _patch_known_ids(monkeypatch, {"canon": set()})

    def canceled(*_a, **_k):
        raise JobCanceled()

    provider = FakeProvider([FakeResp(content="never delivered")],
                            on_call=canceled)
    _install(monkeypatch, provider)
    monkeypatch.setattr(table_proposals, "run_proposal_turn", canceled)
    monkeypatch.setattr(table_riff, "run_riff", canceled)
    author = table_service.append_author_turn(
        PID, "go", addressed="writer", request=request_payload)

    with pytest.raises(JobCanceled):
        table_pipeline.run_table_turn(FakeCtx(), PID, author["seq"], "writer")

    last = table_service.list_turns(PID)[-1]
    # The desk renders a system turn with payload.error as a slip with Retry.
    assert last["speaker"] == "system"
    assert last["payload"] == {"error": True, "reply_to": author["seq"]}
    assert "canceled" in last["text"]


@pytest.mark.parametrize("delivered, cards", [(True, 1), (False, 0)])
def test_canceled_read_shows_the_letter_only_if_it_was_delivered(
        table_db, monkeypatch, delivered, cards):
    import app.services.review_pipeline as review_pipeline
    import app.services.review_service as review_service

    review = review_service.create_review(
        PID, version_number=0, depth="letter+comments", job_id="job1")

    def cancel_during_read(ctx, project_id, review_id, depth, basis="manuscript"):
        if delivered:  # canceled during the line comments: the letter stands
            review_service.set_status(review_id, "done", depth="letter")
        raise JobCanceled()

    monkeypatch.setattr(review_pipeline, "run_review", cancel_during_read)

    with pytest.raises(JobCanceled):  # the job still ends canceled
        table_pipeline.run_table_letter(FakeCtx(), PID, review["_id"],
                                        "letter+comments")

    letters = [t for t in table_service.list_turns(PID) if t["kind"] == "letter"]
    assert len(letters) == cards
