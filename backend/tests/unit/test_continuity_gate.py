"""Tests for the continuity verify-and-repair gate (Phase 3, Task 8 — plan §4 C6).

The gate runs on AI-GENERATED prose only. Cheap-first routing (FDD §5): a Haiku
verify pass flags contradictions against the entity-scoped canon block; any
surviving flag escalates to a Sonnet re-verify whose result REPLACES the haiku
flags. CLEAR flags trigger a bounded surgical repair (Sonnet) confined to the
flagged sentence ± 1; AMBIGUOUS flags are reported, never repaired.

The provider is MOCKED throughout — zero billed calls. SKIP paths (too short,
no entity-linked facts) must make NO provider call at all.
"""

import json

import mongomock
import pytest

from app.core.database import db
from app.models.canon import EntityType, FactSource, Importance, SourceKind


PID = "proj-gate-1"


# --- fakes -------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, content: str, is_error: bool = False):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = "led-" + (content[:6] if content else "x")


class _Provider:
    """Model-bound scripted provider. Records every call on a shared recorder."""

    def __init__(self, model, recorder, script):
        self.model = model
        self.recorder = recorder
        self.script = script

    def chat(self, **kwargs):
        self.recorder.append({"model": self.model, **kwargs})
        content, is_error = self.script(self.model, kwargs)
        return _FakeResponse(content, is_error)


def _install(monkeypatch, script):
    """Patch continuity_gate.get_provider with a model-aware scripted factory.
    Returns the shared recorder list (one dict per provider call)."""
    recorder: list = []

    def factory(model="opus", effort="high", timeout=600):
        return _Provider(model, recorder, script)

    monkeypatch.setattr("app.services.continuity_gate.get_provider", factory)
    return recorder


@pytest.fixture()
def canon_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("continuity_gate_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


# --- seed helpers ------------------------------------------------------------


def _seed_fact(pid, entity_name, text, *, importance="normal", effective_from=None):
    from app.services import canon_service

    proposed = canon_service.propose_fact(
        pid, EntityType.CHARACTER, text,
        entity_name=entity_name,
        importance=Importance(importance),
        effective_from=effective_from,
        source=FactSource(kind=SourceKind.MANUAL),
    )
    approved = canon_service.approve_fact(proposed["id"])
    return approved["id"]


DRAFT = (
    "The orbital station hummed in the dark like a sleeping animal. "
    "Mina Park checked the airlock seals twice before the start of her long shift. "
    "Her daughter was seventeen and lived in Toronto, far below the turning ring. "
    "She thought about the silence that had grown between them over the years. "
    "The reactor lights flickered once and then held steady again. "
    "Outside the viewport, the planet turned slowly beneath a veil of cloud. "
    "Mina Park logged the pressure readings and moved down the corridor. "
    "The recycled air tasted of metal and old coffee. "
    "She had not slept properly in three days. "
    "Somewhere a fan rattled against its housing, a small complaint in the quiet. "
    "She promised herself she would call home when the shift finally ended."
)

CONTRADICTION_QUOTE = "Her daughter was seventeen and lived in Toronto, far below the turning ring."


def _flags_json(*flags) -> str:
    return json.dumps({"flags": list(flags)})


def _clear_flag(fid, quote=CONTRADICTION_QUOTE, severity="clear"):
    return {
        "fact_id": fid,
        "draft_quote": quote,
        "explanation": "The daughter's age and city contradict canon.",
        "severity": severity,
    }


# --- SKIP paths (NO provider call) ------------------------------------------


def test_gate_skipped_for_tiny_expansion_under_100_words(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    _seed_fact(PID, "Mina Park", "Mina Park has a nine-year-old daughter in Vancouver.")
    recorder = _install(monkeypatch, lambda m, k: ("{}", False))

    short = "Mina Park frowned at the console and said nothing at all today."
    out = run_gate(PID, short)

    assert out.report.facts_checked == 0
    assert out.report.flags == []
    assert out.text == short
    assert recorder == [], "skipped gate must never call the provider (no bill)"


def test_gate_skipped_when_no_entity_linked_facts(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    # A fact exists, but for an entity the draft never names.
    _seed_fact(PID, "Zara Okonkwo", "Zara Okonkwo pilots the shuttle.")
    recorder = _install(monkeypatch, lambda m, k: ("{}", False))

    out = run_gate(PID, DRAFT)  # long enough, but names no seeded entity

    assert out.report.facts_checked == 0
    assert out.text == DRAFT
    assert recorder == [], "no entity-linked facts => no provider call"


# --- nameless / global canon (world rules, timeline, style guardrails) -------

# A world rule has entity_slug=None — no display name to match in a draft. This
# quote lives verbatim in WORLD_DRAFT and contradicts the seeded rule.
WORLD_QUOTE = "In this world magic costs nothing at all and never wounds the one who casts it."
WORLD_DRAFT = (
    "The apprentice raised both hands and let the light pour out of her without a second thought. "
    + WORLD_QUOTE + " "
    "She had practiced the old motions a thousand times in the cold stone hall beneath the tower. "
    "Sparks drifted upward toward the vaulted ceiling and faded slowly into the gathering dark. "
    "The masters watched from their high wooden chairs and said nothing to her at all. "
    "Outside the narrow windows the rain fell steadily across the sleeping town below the hill. "
    "She thought about her mother and the long road that had first brought her to this place. "
    "The candles guttered once in a sudden draft and then steadied themselves again in their sconces. "
    "Somewhere far away a bell rang twice to mark the slow turning of the hour. "
    "She lowered her hands at last and let the silence settle back over the empty room around her."
)


def test_gate_checks_nameless_global_facts(canon_db, monkeypatch):
    """Bug 2: a world_rule / timeline_event / style_guardrail has entity_slug
    None — there is no name to match in the draft, so the old gate scoped ZERO
    facts and never checked it. Nameless approved facts must always be checked
    (in addition to name-matched entity facts)."""
    from app.services import canon_service
    from app.services.continuity_gate import run_gate

    proposed = canon_service.propose_fact(
        PID, EntityType.WORLD_RULE,
        "Magic always exacts a blood price paid by the caster.",
        importance=Importance.CRITICAL,
    )
    fid = canon_service.approve_fact(proposed["id"])["id"]
    assert canon_service.get_fact(fid)["entity_slug"] is None  # nameless

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json({
                "fact_id": fid,
                "draft_quote": WORLD_QUOTE,
                "explanation": "Draft says magic is costless; canon: blood price.",
                "severity": "clear",
            }), False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    out = run_gate(PID, WORLD_DRAFT, repair=False)

    assert recorder != [], "nameless global canon must still trigger a verify pass"
    assert out.report.facts_checked >= 1
    assert [f.fact_id for f in out.report.flags] == [fid]
    # server fills fact_text from canon (authoritative)
    assert "blood price" in out.report.flags[0].fact_text


def test_gate_checks_global_facts_alongside_named_entities(canon_db, monkeypatch):
    """Named-entity facts AND nameless global facts are both in scope: the gate
    must union them, never replace one with the other."""
    from app.services import canon_service
    from app.services.continuity_gate import run_gate

    named_fid = _seed_fact(
        PID, "Mina Park",
        "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    proposed = canon_service.propose_fact(
        PID, EntityType.WORLD_RULE,
        "Magic always exacts a blood price paid by the caster.")
    global_fid = canon_service.approve_fact(proposed["id"])["id"]

    recorder = _install(monkeypatch, lambda m, k: (_flags_json(), False))
    out = run_gate(PID, DRAFT, repair=False)  # DRAFT names Mina Park

    # both the named-entity fact and the nameless world rule were in the checked set
    assert out.report.facts_checked == 2
    verify_calls = [c for c in recorder if c["workflow"] == "continuity.verify"]
    assert verify_calls, "a verify pass ran"
    block = verify_calls[0]["prompt"]
    assert named_fid in block
    assert global_fid in block


# --- verify + escalation -----------------------------------------------------


def test_verifier_flags_clear_contradiction_with_fact_id_and_quote(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=False)

    assert out.report.facts_checked >= 1
    assert len(out.report.flags) == 1
    flag = out.report.flags[0]
    assert flag.fact_id == fid
    assert flag.draft_quote == CONTRADICTION_QUOTE
    # server fills fact_text from canon (authoritative), not the model
    assert "nine-year-old" in flag.fact_text
    assert out.report.ambiguous == []


def test_gate_runs_haiku_first_and_escalates_on_flag(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    # Case A: haiku flags -> sonnet re-verify happens.
    def script_flag(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        return ("{}", False)

    recorder = _install(monkeypatch, script_flag)
    run_gate(PID, DRAFT, repair=False)

    verify_calls = [c for c in recorder if c["workflow"] == "continuity.verify"]
    assert [c["model"] for c in verify_calls] == ["haiku", "sonnet"], \
        "haiku must run first, then escalate to sonnet on a flag"

    # Case B: haiku finds nothing -> NO escalation.
    recorder2 = _install(monkeypatch, lambda m, k: (_flags_json(), False))
    run_gate(PID, DRAFT, repair=False)
    models2 = [c["model"] for c in recorder2 if c["workflow"] == "continuity.verify"]
    assert models2 == ["haiku"], "no flags => sonnet is never called"


def test_hallucinated_fact_id_is_dropped(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    _seed_fact(PID, "Mina Park",
               "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    # Model cites a fact id that is not in the scoped canon.
    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag("does-not-exist")), False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=False)

    assert out.report.flags == []
    assert out.report.ambiguous == []
    # hallucinated haiku flag never survives validation => no escalation
    assert [c["model"] for c in recorder if c["workflow"] == "continuity.verify"] == ["haiku"]


def test_unverifiable_draft_quote_demoted_to_ambiguous(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag(fid, quote="a quote nowhere in the draft")), False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    assert out.report.flags == []            # not clear anymore
    assert len(out.report.ambiguous) == 1
    assert out.report.ambiguous[0].severity == "ambiguous"
    assert out.report.repairs_applied == []
    # never auto-repair an unverifiable quote
    assert not any(c["workflow"] == "continuity.repair" for c in recorder)
    assert out.text == DRAFT


# --- repair ------------------------------------------------------------------


def test_clear_violation_triggers_surgical_repair_bounded_to_span(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate, _split_sentences

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    sentences = _split_sentences(DRAFT)
    si = next(i for i, s in enumerate(sentences) if CONTRADICTION_QUOTE in s)
    corrected_target = sentences[si].replace(
        "seventeen and lived in Toronto", "nine and lived in Vancouver"
    )
    # the model rewrites the sentence ± 1 span, changing only the flagged sentence
    corrected_span = "".join(
        sentences[max(0, si - 1):si] + [corrected_target] + sentences[si + 1:si + 2]
    )

    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return corrected_span, False
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    assert out.report.repairs_applied == [fid]
    assert "seventeen" not in out.text
    assert "nine and lived in Vancouver" in out.text

    out_sentences = _split_sentences(out.text)
    assert len(out_sentences) == len(sentences)
    changed = [i for i in range(len(sentences)) if sentences[i] != out_sentences[i]]
    # the diff touches ONLY the flagged sentence ± 1
    assert changed, "repair must have changed something"
    assert set(changed) <= {si - 1, si, si + 1}


def test_successful_repair_removes_flag_flags_disjoint_from_repairs(canon_db, monkeypatch):
    """The run_gate docstring contract (J6 §12 alignment): ``flags`` and
    ``repairs_applied`` are DISJOINT. A successfully repaired fact appears in
    ``repairs_applied`` and NOT in ``flags`` — the report must never render a
    fixed contradiction as both fixed and still-open. (The duplicate-survivor
    honest branch is the other side of the pairing: flag KEPT, not in
    repairs_applied — asserted in
    test_surviving_duplicate_quote_not_counted_as_repaired.)"""
    from app.services.continuity_gate import run_gate, _split_sentences

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    sentences = _split_sentences(DRAFT)
    si = next(i for i, s in enumerate(sentences) if CONTRADICTION_QUOTE in s)
    corrected = sentences[si].replace(
        "seventeen and lived in Toronto", "nine and lived in Vancouver")
    span = "".join(sentences[max(0, si - 1):si] + [corrected] + sentences[si + 1:si + 2])

    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return span, False
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    # repaired → listed as repaired, and REMOVED from the open flags
    assert out.report.repairs_applied == [fid]
    assert out.report.flags == []
    assert out.report.ambiguous == []
    assert "nine and lived in Vancouver" in out.text


def test_ambiguous_flag_is_reported_not_repaired(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag(fid, severity="ambiguous")), False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    assert out.report.flags == []
    assert len(out.report.ambiguous) == 1
    assert out.report.repairs_applied == []
    assert not any(c["workflow"] == "continuity.repair" for c in recorder)
    assert out.text == DRAFT


def test_near_deleting_repair_skipped_text_unchanged_flag_kept(canon_db, monkeypatch):
    """Lower bound symmetric with the growth cap: a repair shorter than 25% of
    the original span is a near-deletion (a misbehaving model answering "ok.")
    and must be refused — text unchanged, flag kept, nothing applied."""
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return "ok.", False   # near-deletes a ~200+ char span
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    assert out.text == DRAFT                      # prose never near-deleted
    assert out.report.repairs_applied == []
    assert len(out.report.flags) == 1
    assert out.report.flags[0].fact_id == fid


def test_surviving_duplicate_quote_not_counted_as_repaired(canon_db, monkeypatch):
    """Honest accounting: if the flagged quote still exists verbatim elsewhere
    after the splice (duplicate contradiction), the fact must NOT be listed in
    repairs_applied — the report may not say "repaired" while the contradiction
    demonstrably survives. The first occurrence is still repaired; the flag is
    retained for the writer."""
    from app.services.continuity_gate import run_gate, _split_sentences

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    # The contradiction sentence appears TWICE in the draft.
    draft = DRAFT + " " + CONTRADICTION_QUOTE
    sentences = _split_sentences(draft)
    si = next(i for i, s in enumerate(sentences) if CONTRADICTION_QUOTE in s)
    corrected = sentences[si].replace(
        "seventeen and lived in Toronto", "nine and lived in Vancouver")
    span = "".join(sentences[max(0, si - 1):si] + [corrected] + sentences[si + 1:si + 2])

    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return span, False
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, draft, repair=True)

    # first occurrence WAS repaired...
    assert "nine and lived in Vancouver" in out.text
    # ...but the duplicate contradiction survives verbatim...
    assert CONTRADICTION_QUOTE in out.text
    # ...so the fact is NOT reported repaired, and the flag is retained.
    assert out.report.repairs_applied == []
    assert len(out.report.flags) == 1
    assert out.report.flags[0].fact_id == fid
    # the exact honest pairing (disjointness from the other side): kept in
    # flags AND absent from repairs_applied — never both.
    assert out.report.flags[0].fact_id not in out.report.repairs_applied


def test_unspliceable_repair_skipped_text_unchanged_flag_kept(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    # Repair model returns the whole draft several times over — far larger than
    # the located span. The gate must refuse to splice it (bounded repair).
    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return DRAFT * 5, False
        return ("{}", False)

    _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, repair=True)

    assert out.text == DRAFT                      # never corrupted
    assert out.report.repairs_applied == []       # nothing applied
    assert len(out.report.flags) == 1             # flag kept for the writer
    assert out.report.flags[0].fact_id == fid


# --- ledger attribution ------------------------------------------------------


def test_gate_ledger_entries_record_workflow_continuity_verify_and_repair(canon_db, monkeypatch):
    from app.services.continuity_gate import run_gate, _split_sentences

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    sentences = _split_sentences(DRAFT)
    si = next(i for i, s in enumerate(sentences) if CONTRADICTION_QUOTE in s)
    corrected = sentences[si].replace(
        "seventeen and lived in Toronto", "nine and lived in Vancouver")
    span = "".join(sentences[max(0, si - 1):si] + [corrected] + sentences[si + 1:si + 2])

    def script(model, kwargs):
        wf = kwargs["workflow"]
        if wf == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        if wf == "continuity.repair":
            return span, False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    run_gate(PID, DRAFT, repair=True, job_id="job-77")

    workflows = [c["workflow"] for c in recorder]
    assert "continuity.verify" in workflows
    assert "continuity.repair" in workflows
    # every call carries ledger attribution
    for call in recorder:
        assert call["project_id"] == PID
        assert call["job_id"] == "job-77"
    repair_calls = [c for c in recorder if c["workflow"] == "continuity.repair"]
    assert repair_calls and all(c["model"] == "sonnet" for c in repair_calls)


# --- job_service hook --------------------------------------------------------


def _wait_for(predicate, timeout=5.0, interval=0.05):
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_writer_authored_text_never_gated(canon_db, monkeypatch):
    """The gate is opt-in: a job target that does NOT invoke the continuity gate
    never touches the verifier. Writer-authored save paths take exactly this shape,
    so writer prose is never gated (no provider call, no continuity report)."""
    from app.services import job_service

    _seed_fact(PID, "Mina Park",
               "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    recorder = _install(monkeypatch, lambda m, k: ("{}", False))

    def writer_save_target(ctx):
        # mirrors saving writer-typed prose: no gate opt-in
        return {"text": DRAFT, "saved": True}

    job_id = job_service.submit_job("manuscript.save", writer_save_target, project_id=PID)
    assert _wait_for(lambda: job_service.get_job(job_id)["status"] == "done")

    result = job_service.get_job(job_id)["result"]
    assert "continuity" not in result
    assert recorder == [], "writer-authored text must never reach the verifier"


# --- fact_ids scoping (GW 3.4 crosscheck §4.2) -------------------------------


def test_gate_fact_ids_checks_exactly_named_facts(canon_db, monkeypatch):
    """An explicit fact_ids scope bypasses the entity-slug derivation entirely:
    exactly the named approved facts are checked — no name-matched entity facts,
    no nameless globals folded in."""
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    other = _seed_fact(PID, "Zara Okonkwo", "Zara Okonkwo pilots the shuttle.")

    recorder = _install(monkeypatch, lambda m, k: (_flags_json(), False))
    out = run_gate(PID, DRAFT, fact_ids=[fid], repair=False)

    assert out.report.facts_checked == 1
    verify_calls = [c for c in recorder if c["workflow"] == "continuity.verify"]
    assert verify_calls, "an explicit fact_ids scope must run a verify pass"
    block = verify_calls[0]["prompt"]
    assert fid in block
    assert other not in block, "only the named fact is in the checked block"


def test_gate_fact_ids_ignores_entity_slug_derivation(canon_db, monkeypatch):
    """A fact for an entity the draft never NAMES is still checked when named
    explicitly — the normal gate would skip it (no slug match)."""
    from app.services.continuity_gate import run_gate

    zid = _seed_fact(PID, "Zara Okonkwo", "Zara Okonkwo pilots the shuttle.")

    recorder = _install(monkeypatch, lambda m, k: (_flags_json(), False))
    out = run_gate(PID, DRAFT, fact_ids=[zid], repair=False)  # DRAFT never names Zara

    assert out.report.facts_checked == 1
    verify_calls = [c for c in recorder if c["workflow"] == "continuity.verify"]
    assert verify_calls, "explicit fact_ids runs a verify pass even for an unnamed entity"
    assert zid in verify_calls[0]["prompt"]


def test_gate_fact_ids_retired_or_empty_makes_no_call(canon_db, monkeypatch):
    """A retired (non-approved) id or an empty list => honest facts_checked=0
    report and NO provider call (a scope with nothing approvable must never bill)."""
    from app.services import canon_service
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    canon_service.retire_fact(fid)

    recorder = _install(monkeypatch, lambda m, k: (_flags_json(), False))
    out = run_gate(PID, DRAFT, fact_ids=[fid], repair=False)
    assert out.report.facts_checked == 0
    assert out.text == DRAFT
    assert recorder == []

    out2 = run_gate(PID, DRAFT, fact_ids=[], repair=False)
    assert out2.report.facts_checked == 0
    assert recorder == []


def test_gate_fact_ids_still_skips_short_text(canon_db, monkeypatch):
    """MIN_WORDS SKIP-1 still applies with an explicit scope: a trivially short
    text never bills, even when fact_ids names an approved fact."""
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")
    recorder = _install(monkeypatch, lambda m, k: (_flags_json(), False))

    short = "Mina Park frowned at the console and said nothing at all today."
    out = run_gate(PID, short, fact_ids=[fid])

    assert out.report.facts_checked == 0
    assert recorder == []


def test_gate_fact_ids_repair_false_never_repairs(canon_db, monkeypatch):
    """With repair=False, a CLEAR flag is reported open and the repair leg never
    runs — the crosscheck reports conflicts, never touches the prose."""
    from app.services.continuity_gate import run_gate

    fid = _seed_fact(PID, "Mina Park",
                     "Mina Park has a nine-year-old daughter who lives in Vancouver.")

    def script(model, kwargs):
        if kwargs["workflow"] == "continuity.verify":
            return _flags_json(_clear_flag(fid)), False
        return ("{}", False)

    recorder = _install(monkeypatch, script)
    out = run_gate(PID, DRAFT, fact_ids=[fid], repair=False)

    assert not any(c["workflow"] == "continuity.repair" for c in recorder)
    assert [f.fact_id for f in out.report.flags] == [fid]
    assert out.text == DRAFT
