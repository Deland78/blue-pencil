"""Tests for canon_service (Phase 3, Task 2 — canon-system plan §4 C0).

Queue-gated writes to the ``canon_facts`` collection: the ONLY path from AI
output into approved canon is propose -> approve. Facts are immutable once
DECIDED: editing an approved fact creates a new fact that supersedes it (and
approving the edit retires the old fact, both sides of the audit chain set),
while a still-proposed fact is corrected in place.

Unit-only: the global ``db`` is pointed at an in-memory mongomock database, so
these run without live MongoDB and make no API calls.
"""

import mongomock
import pytest

from app.core.database import db
from app.models.canon import EntityType, FactStatus, SourceKind


@pytest.fixture()
def canon_db():
    """Point the global db at a fresh mongomock database (see test_claiming.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("canon_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


PID = "proj-1"


# --- slug normalization ------------------------------------------------------


def test_canon_fact_slug_normalization(canon_db):
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "She is a detective.",
                        entity_name="Mina Park")
    b = cs.propose_fact(PID, EntityType.CHARACTER, "She drinks black coffee.",
                        entity_name="mina  park")

    assert a["entity_slug"] == "mina-park"
    assert b["entity_slug"] == "mina-park"
    # None name -> None slug
    c = cs.propose_fact(PID, EntityType.WORLD_RULE, "Magic requires a blood price.")
    assert c["entity_slug"] is None


# --- propose lands in queue --------------------------------------------------


def test_propose_fact_lands_in_queue_with_status_proposed(canon_db):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She is left-handed.",
                           entity_name="Mina Park")

    assert fact["status"] == FactStatus.PROPOSED.value
    assert fact["decided_at"] is None
    stored = cs.get_fact(fact["id"])
    assert stored is not None
    assert stored["status"] == FactStatus.PROPOSED.value


# --- approve -----------------------------------------------------------------


def test_approve_moves_proposed_to_approved_and_sets_decided_at(canon_db):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                           entity_name="Mina Park")
    approved = cs.approve_fact(fact["id"])

    assert approved["status"] == FactStatus.APPROVED.value
    assert approved["decided_at"] is not None
    assert approved["id"] in {f["id"] for f in cs.list_approved(PID)}


# --- reject ------------------------------------------------------------------


def test_reject_keeps_fact_queryable_but_out_of_approved_list(canon_db):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She hates cats.",
                           entity_name="Mina Park")
    rejected = cs.reject_fact(fact["id"])

    assert rejected["status"] == FactStatus.REJECTED.value
    assert rejected["decided_at"] is not None
    # still retrievable (kept for extraction tuning)
    assert cs.get_fact(fact["id"]) is not None
    # but never in the approved canon list
    assert fact["id"] not in {f["id"] for f in cs.list_approved(PID)}


# --- edit then approve: supersede chain --------------------------------------


def test_edit_then_approve_creates_superseding_fact_and_retires_old(canon_db):
    from app.services import canon_service as cs

    old = cs.propose_fact(PID, EntityType.CHARACTER, "Her hair is black.",
                          entity_name="Mina Park")
    old = cs.approve_fact(old["id"])

    new = cs.edit_fact(old["id"], "Her hair is silver.")
    # the edit is itself a queued proposal
    assert new["status"] == FactStatus.PROPOSED.value
    assert new["supersedes"] == old["id"]
    assert new["id"] != old["id"]
    # entity metadata carried forward
    assert new["entity_slug"] == old["entity_slug"]
    assert new["entity_type"] == old["entity_type"]

    approved_new = cs.approve_fact(new["id"])
    refreshed_old = cs.get_fact(old["id"])

    # new side of the chain
    assert approved_new["status"] == FactStatus.APPROVED.value
    assert approved_new["supersedes"] == old["id"]
    # old side of the chain — retired, points forward
    assert refreshed_old["status"] == FactStatus.RETIRED.value
    assert refreshed_old["superseded_by"] == new["id"]
    assert refreshed_old["decided_at"] is not None

    # only the new fact is in approved canon now
    approved_ids = {f["id"] for f in cs.list_approved(PID)}
    assert new["id"] in approved_ids
    assert old["id"] not in approved_ids


# --- edit of a still-PROPOSED fact: in place, no supersede chain --------------


def test_edit_proposed_updates_in_place(canon_db):
    """Editing a fact that is still in the queue corrects it IN PLACE: same
    fact id, queue size unchanged, no supersede chain (a queued proposal is
    not decided — immutability starts at decision time). Slug and dedupe hint
    are recomputed from the new values; the extraction ledger link survives."""
    from app.services import canon_service as cs

    # an approved fact the EDITED text will resemble (dedupe recompute proof)
    approved = cs.propose_fact(PID, EntityType.CHARACTER,
                               "Mina Park drives a red vintage motorcycle.",
                               entity_name="Mina Park")
    approved = cs.approve_fact(approved["id"])

    fact = cs.propose_fact(PID, EntityType.CHARACTER,
                           "Her apartment overlooks the harbor lighthouse.",
                           entity_name="Mina Park", ledger_entry_id="led-edit-1")
    assert fact["dedupe_hint"] is None

    edited = cs.edit_fact(fact["id"],
                          "Mina Park drives a red vintage motorbike.",
                          entity_name="Mina  PARK")

    # same fact, corrected — not a second queue card
    assert edited["id"] == fact["id"]
    assert edited["status"] == FactStatus.PROPOSED.value
    assert edited["supersedes"] is None
    assert edited["text"] == "Mina Park drives a red vintage motorbike."
    # slug recomputed from the new name
    assert edited["entity_name"] == "Mina  PARK"
    assert edited["entity_slug"] == "mina-park"
    # dedupe hint recomputed against the new text
    assert edited["dedupe_hint"] == approved["id"]
    # extraction ledger link preserved (fact identity persists)
    assert edited["ledger_entry_id"] == "led-edit-1"
    # queue still holds exactly one card for this fact
    queue_ids = [f["id"] for f in cs.list_proposed(PID)]
    assert queue_ids == [fact["id"]]


def test_edit_proposed_then_approve_yields_one_approved_fact(canon_db):
    """The end-to-end queue correction that was broken: edit a queued fact,
    then approve the SAME card — exactly one approved fact results."""
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.WORLD_RULE,
                           "The switch is reversible.")
    edited = cs.edit_fact(fact["id"], "The switch is irreversible.")
    assert edited["id"] == fact["id"]

    approved = cs.approve_fact(fact["id"])
    assert approved is not None
    assert approved["status"] == FactStatus.APPROVED.value
    assert approved["text"] == "The switch is irreversible."

    assert [f["id"] for f in cs.list_approved(PID)] == [fact["id"]]
    assert cs.list_proposed(PID) == []


def test_edit_approved_still_supersedes(canon_db):
    """Regression: an APPROVED target still takes the supersede route (new
    proposed fact; the old fact is untouched until the edit is approved)."""
    from app.services import canon_service as cs

    old = cs.propose_fact(PID, EntityType.OBJECT, "The key is brass.")
    old = cs.approve_fact(old["id"])

    new = cs.edit_fact(old["id"], "The key is iron.")
    assert new["id"] != old["id"]
    assert new["supersedes"] == old["id"]
    assert new["status"] == FactStatus.PROPOSED.value
    assert cs.get_fact(old["id"])["status"] == FactStatus.APPROVED.value


def test_reject_refuses_replacement_of_retired_fact(canon_db):
    """Crash-retry interim state (A retired pointing at B, B still proposed):
    rejecting B would orphan A out of canon silently. The reject must be
    refused with a clear reason instead (approving B heals the state)."""
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "Her eyes are brown.",
                        entity_name="Mina Park")
    a = cs.approve_fact(a["id"])
    b = cs.edit_fact(a["id"], "Her eyes are grey.")
    # simulate the crash window: retire leg landed, approve leg did not
    canon_db.canon_facts.update_one(
        {"id": a["id"]},
        {"$set": {"status": FactStatus.RETIRED.value, "superseded_by": b["id"]}},
    )

    with pytest.raises(ValueError, match="retired"):
        cs.reject_fact(b["id"])

    # nothing mutated: B still proposed, A's chain intact
    assert cs.get_fact(b["id"])["status"] == FactStatus.PROPOSED.value
    assert cs.get_fact(a["id"])["superseded_by"] == b["id"]

    # and approving B (the advertised escape) heals the interim state
    healed = cs.approve_fact(b["id"])
    assert healed["status"] == FactStatus.APPROVED.value


# --- queue-only invariant ----------------------------------------------------


def test_nothing_enters_approved_except_via_approve(canon_db):
    from app.services import canon_service as cs

    # the public create path must refuse an approved-status insert
    with pytest.raises(ValueError):
        cs.propose_fact(PID, EntityType.CHARACTER, "She is secretly royalty.",
                        entity_name="Mina Park", status=FactStatus.APPROVED)

    # nothing landed
    assert cs.list_approved(PID) == []

    # the internal import path is the ONLY approved-insert, and it is private
    assert not hasattr(cs, "import_approved")
    imported = cs._import_approved(PID, EntityType.CHARACTER, "Migrated fact.",
                                   entity_name="Mina Park")
    assert imported["status"] == FactStatus.APPROVED.value
    assert imported["decided_at"] is not None
    assert imported["source"]["kind"] == SourceKind.MIGRATION.value


# --- create_manual_fact: writer-typed facts enter born-APPROVED (GW 3.4 D1) --
#
# A fact the writer typed IS the writer's decision, so it bypasses the AI queue
# the same way migration does — but as a distinct, public, MANUAL-sourced path.
# The propose->approve gate still exists only to gate AI OUTPUT.


def test_create_manual_fact_is_born_approved(canon_db):
    from app.services import canon_service as cs

    fact = cs.create_manual_fact(
        PID, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    assert fact["status"] == "approved"
    assert fact["decided_at"] is not None
    assert fact["source"]["kind"] == "manual"
    assert fact["quote_verified"] is True
    assert fact["ledger_entry_id"] is None
    assert fact["entity_slug"] == "mina"
    # lands in the approved canon immediately, no queue card
    assert fact["id"] in {f["id"] for f in cs.list_approved(PID)}
    assert cs.list_proposed(PID) == []


def test_create_manual_fact_computes_dedupe_hint(canon_db):
    from app.services import canon_service as cs

    a = cs.create_manual_fact(PID, EntityType.CHARACTER,
                              "Mina has green eyes.", entity_name="Mina")
    b = cs.create_manual_fact(PID, EntityType.CHARACTER,
                              "Mina has bright green eyes.", entity_name="Mina")
    # hint set, non-blocking — b is still approved
    assert b["dedupe_hint"] == a["id"]
    assert b["status"] == "approved"


def test_create_manual_fact_refuses_empty_and_blob_text(canon_db):
    from app.services import canon_service as cs

    with pytest.raises(ValueError):
        cs.create_manual_fact(PID, EntityType.OTHER, "   ")
    with pytest.raises(ValueError):
        cs.create_manual_fact(PID, EntityType.OTHER, '{"k": "v"}')


def test_propose_fact_still_refuses_approved_status(canon_db):   # invariant regression
    from app.services import canon_service as cs

    with pytest.raises(ValueError):
        cs.propose_fact(PID, EntityType.OTHER, "x",
                        status=FactStatus.APPROVED)


# --- edit_approved_fact: one-step supersede + auto-approve (GW 3.4 D2) --------


def test_edit_approved_fact_one_step_supersede(canon_db):
    from app.services import canon_service as cs

    a = cs.create_manual_fact(PID, EntityType.CHARACTER,
                              "Mina has green eyes.", entity_name="Mina")
    f = cs.edit_approved_fact(a["id"], "Mina has gray eyes.")
    assert f["status"] == "approved"
    assert f["supersedes"] == a["id"]
    assert f["source"]["kind"] == "manual"          # an edited fact is now writer-authored
    assert f["source"]["ref"] == f"edit-of:{a['id']}"
    assert f["ledger_entry_id"] is None             # not born of an AI call
    old = cs.get_fact(a["id"])
    assert old["status"] == "retired" and old["superseded_by"] == f["id"]
    # exactly one live version
    assert {x["id"] for x in cs.list_approved(PID)} == {f["id"]}


def test_edit_approved_fact_refusal_leaves_ordinary_proposal(canon_db, monkeypatch):
    from app.services import canon_service as cs

    a = cs.create_manual_fact(PID, EntityType.OBJECT, "The key is brass.")
    monkeypatch.setattr(cs, "approve_fact", lambda fid: None)  # lost supersede race
    f = cs.edit_approved_fact(a["id"], "The key is iron.")
    assert f["status"] == "proposed"            # status IS the refusal marker
    fresh = cs.get_fact(f["id"])
    assert fresh["status"] == "proposed"        # NEVER auto-rejected (reject-guard rationale)
    assert fresh["supersedes"] == a["id"]
    # the original is untouched — still approved, no orphan
    assert cs.get_fact(a["id"])["status"] == "approved"


def test_edit_approved_fact_refuses_non_approved_targets(canon_db):
    from app.services import canon_service as cs

    p = cs.propose_fact(PID, EntityType.OBJECT, "The key is brass.")
    with pytest.raises(ValueError):             # proposed → queue's job, and must
        cs.edit_approved_fact(p["id"], "iron")  # never silently approve it
    # nothing mutated: still proposed
    assert cs.get_fact(p["id"])["status"] == "proposed"
    with pytest.raises(ValueError):
        cs.edit_approved_fact("nope", "x")      # missing


def test_edit_approved_fact_heals_stranded_approved_successor(canon_db):
    """F-first crash window, WRITER-RETRY path: approve_fact(F) commits F
    APPROVED then dies before retiring A. The writer's natural retry is another
    edit of A — which must NOT mint and approve a second successor (two
    permanently-live near-identical facts, nothing ever heals them). Instead the
    re-entry detects the stranded approved successor, completes the interrupted
    retire (A -> RETIRED, superseded_by=F), and refuses the edit honestly so
    the writer lands on the healed replacement."""
    from app.services import canon_service as cs

    a = cs.create_manual_fact(PID, EntityType.CHARACTER, "Her eyes are brown.",
                              entity_name="Mina Park")
    b = cs.edit_fact(a["id"], "Her eyes are grey.")   # proposed, supersedes a
    # Simulate the crash: F (b) approve committed, A (a) retire never ran.
    canon_db.canon_facts.update_one(
        {"id": b["id"]},
        {"$set": {"status": FactStatus.APPROVED.value, "decided_at": cs._now()}},
    )
    assert {f["id"] for f in cs.list_approved(PID)} == {a["id"], b["id"]}

    with pytest.raises(ValueError):
        cs.edit_approved_fact(a["id"], "Her eyes are hazel.")

    a_final = cs.get_fact(a["id"])
    assert a_final["status"] == FactStatus.RETIRED.value
    assert a_final["superseded_by"] == b["id"]          # chain link restored
    # exactly one live fact for the slot — no second successor was created
    assert {f["id"] for f in cs.list_approved(PID)} == {b["id"]}


def test_fact_text_error_is_typed(canon_db):
    """Input-validation failures raise FactTextError (a ValueError subclass) so
    routers can map them to 422 without message-sniffing, on every writer."""
    from app.services import canon_service as cs

    assert issubclass(cs.FactTextError, ValueError)     # old catches still work
    a = cs.create_manual_fact(PID, EntityType.OBJECT, "The key is brass.")
    with pytest.raises(cs.FactTextError):
        cs.edit_approved_fact(a["id"], '{"k": "v"}')
    with pytest.raises(cs.FactTextError):
        cs.create_manual_fact(PID, EntityType.OBJECT, "   ")
    with pytest.raises(cs.FactTextError):
        cs.edit_fact(a["id"], "   ")                    # supersede route validates too


def test_dedupe_hint_excludes_superseded_fact(canon_db):
    from app.services import canon_service as cs

    a = cs.create_manual_fact(PID, EntityType.CHARACTER,
                              "Mina has green eyes.", entity_name="Mina")
    f = cs.edit_approved_fact(a["id"], "Mina has bright green eyes.")
    # its own predecessor is excluded, so the trivially-similar old text never
    # false-positives the successor's dedupe hint
    assert f["dedupe_hint"] is None


def test_dedupe_hint_still_flags_a_genuine_other_duplicate_on_edit(canon_db):
    from app.services import canon_service as cs

    # a pre-existing approved fact the EDIT text will closely resemble
    other = cs.create_manual_fact(PID, EntityType.CHARACTER,
                                  "Mina has bright green eyes.", entity_name="Mina")
    a = cs.create_manual_fact(PID, EntityType.CHARACTER,
                              "Mina wears a red coat.", entity_name="Mina")
    f = cs.edit_approved_fact(a["id"], "Mina has bright green eyes indeed.")
    # exclude_id removes ONLY a's own predecessor, never the whole slug bucket:
    # the genuine other duplicate still hints
    assert f["dedupe_hint"] == other["id"]


# --- status preconditions (no blind transitions) -----------------------------


def test_second_competing_edit_cannot_both_go_live(canon_db):
    """Two proposed edits both superseding fact A: approving the second after
    the first must be REFUSED — never two live versions of the same fact, and
    the A->B audit link must survive intact."""
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "Her eyes are brown.",
                        entity_name="Mina Park")
    a = cs.approve_fact(a["id"])

    b = cs.edit_fact(a["id"], "Her eyes are green.")
    c = cs.edit_fact(a["id"], "Her eyes are grey.")

    approved_b = cs.approve_fact(b["id"])
    assert approved_b["status"] == FactStatus.APPROVED.value

    # the competing edit must be refused
    assert cs.approve_fact(c["id"]) is None

    refreshed_a = cs.get_fact(a["id"])
    refreshed_c = cs.get_fact(c["id"])
    # audit chain A -> B preserved, not overwritten by C
    assert refreshed_a["status"] == FactStatus.RETIRED.value
    assert refreshed_a["superseded_by"] == b["id"]
    # C never went live
    assert refreshed_c["status"] != FactStatus.APPROVED.value

    # exactly one live version of the fact
    approved_ids = {f["id"] for f in cs.list_approved(PID)}
    assert b["id"] in approved_ids
    assert c["id"] not in approved_ids
    assert a["id"] not in approved_ids


def test_concurrent_reject_never_orphans_superseded_fact(canon_db, monkeypatch):
    """Bug 3: approve_fact must transition the NEW fact (F) into approved FIRST,
    then retire the superseded one (A). With the old retire-first order, a
    reject of F whose blocker check passed while A was still approved could land
    its PROPOSED->REJECTED transition after A was already retired: A ends up
    RETIRED pointing at a REJECTED fact — orphaned out of canon, unrecoverable.

    We reproduce the exact interleaving deterministically: right after A is
    retired inside approve_fact, a concurrent reject (blocker already passed)
    transitions F->REJECTED. Under the correct (F-first) order this transition
    no-ops because F is already approved, so A is never orphaned."""
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "Her eyes are brown.",
                        entity_name="Mina Park")
    a = cs.approve_fact(a["id"])
    b = cs.edit_fact(a["id"], "Her eyes are grey.")   # proposed, supersedes a

    real_transition = cs._transition
    state = {"fired": False}

    def racing_transition(fact_id, from_status, fields):
        result = real_transition(fact_id, from_status, fields)
        # The moment A is retired (approve's retire leg), a concurrent reject
        # whose blocker check already passed transitions F -> rejected.
        if (not state["fired"] and fact_id == a["id"]
                and from_status == cs.FactStatus.APPROVED):
            state["fired"] = True
            real_transition(b["id"], cs.FactStatus.PROPOSED, {
                "status": cs.FactStatus.REJECTED.value,
                "decided_at": cs._now(),
            })
        return result

    monkeypatch.setattr(cs, "_transition", racing_transition)
    cs.approve_fact(b["id"])
    monkeypatch.setattr(cs, "_transition", real_transition)

    a_final = cs.get_fact(a["id"])
    b_final = cs.get_fact(b["id"])

    # THE INVARIANT: A must never be left retired-pointing-at-a-rejected fact.
    orphaned = (a_final["status"] == FactStatus.RETIRED.value
                and b_final["status"] == FactStatus.REJECTED.value)
    assert not orphaned, "A orphaned: retired while its successor is rejected"

    # F-first order: approve wins the race, chain A -> B intact, one live fact.
    assert b_final["status"] == FactStatus.APPROVED.value
    assert a_final["status"] == FactStatus.RETIRED.value
    assert a_final["superseded_by"] == b["id"]
    approved_ids = {f["id"] for f in cs.list_approved(PID)}
    assert approved_ids == {b["id"]}


def test_approve_retry_heals_the_f_first_crash_window(canon_db):
    """F-first crash window: approve_fact(F) commits F PROPOSED->APPROVED, then
    the process dies BEFORE retiring the superseded fact A. Both F and A are now
    APPROVED — two contradictory live facts for one slot, A's retire never
    landed. The next approve_fact(F) retry must HEAL FORWARD: complete the
    interrupted retire (A -> RETIRED, superseded_by=F) and return the
    already-approved F, leaving exactly one live fact. (Before the fix the retry
    short-circuited on 'F is no longer proposed' and returned None, so nothing
    healed and A stayed live.)"""
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "Her eyes are brown.",
                        entity_name="Mina Park")
    a = cs.approve_fact(a["id"])
    b = cs.edit_fact(a["id"], "Her eyes are grey.")   # proposed, supersedes a

    # Simulate the crash: F (b) approve committed, A (a) retire never ran.
    # a.superseded_by stays UNSET — the retire leg is what would have set it.
    canon_db.canon_facts.update_one(
        {"id": b["id"]},
        {"$set": {"status": FactStatus.APPROVED.value, "decided_at": cs._now()}},
    )
    # the corrupt interim: two live facts for the same slot
    assert {f["id"] for f in cs.list_approved(PID)} == {a["id"], b["id"]}
    assert cs.get_fact(a["id"]).get("superseded_by") is None

    # Retry completes the retire (heal forward) and reports success.
    healed = cs.approve_fact(b["id"])
    assert healed is not None
    assert healed["status"] == FactStatus.APPROVED.value

    a_final = cs.get_fact(a["id"])
    assert a_final["status"] == FactStatus.RETIRED.value
    assert a_final["superseded_by"] == b["id"]          # chain link restored
    # exactly one live fact for the slot now
    assert {f["id"] for f in cs.list_approved(PID)} == {b["id"]}

    # Idempotent: a second retry against the now-completed state is a plain
    # success (A already retired -> the retire no-ops), still one live fact.
    again = cs.approve_fact(b["id"])
    assert again is not None and again["status"] == FactStatus.APPROVED.value
    assert cs.get_fact(a["id"])["status"] == FactStatus.RETIRED.value
    assert {f["id"] for f in cs.list_approved(PID)} == {b["id"]}


def test_approve_rejected_fact_is_refused(canon_db):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She smokes cigars.",
                           entity_name="Mina Park")
    cs.reject_fact(fact["id"])

    assert cs.approve_fact(fact["id"]) is None
    # no resurrection
    assert cs.get_fact(fact["id"])["status"] == FactStatus.REJECTED.value
    assert cs.list_approved(PID) == []


@pytest.mark.parametrize("op,wrong_start", [
    ("reject", "approved"),   # reject only from proposed
    ("retire", "proposed"),   # retire only from approved
])
def test_reject_and_retire_require_correct_source_status(canon_db, op, wrong_start):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She plays chess.",
                           entity_name="Mina Park")
    if wrong_start == "approved":
        fact = cs.approve_fact(fact["id"])

    fn = cs.reject_fact if op == "reject" else cs.retire_fact
    assert fn(fact["id"]) is None
    # status unchanged
    assert cs.get_fact(fact["id"])["status"] == wrong_start


def test_edit_refuses_rejected_and_retired_targets(canon_db):
    from app.services import canon_service as cs

    rejected = cs.propose_fact(PID, EntityType.CHARACTER, "She sings badly.",
                               entity_name="Mina Park")
    cs.reject_fact(rejected["id"])
    with pytest.raises(ValueError):
        cs.edit_fact(rejected["id"], "She sings beautifully.")

    old = cs.propose_fact(PID, EntityType.CHARACTER, "She owns a boat.",
                          entity_name="Mina Park")
    old = cs.approve_fact(old["id"])
    new = cs.edit_fact(old["id"], "She sold her boat.")
    cs.approve_fact(new["id"])  # old is now retired
    with pytest.raises(ValueError):
        cs.edit_fact(old["id"], "She never had a boat.")


def test_decisions_on_missing_id_return_none(canon_db):
    from app.services import canon_service as cs

    assert cs.approve_fact("no-such-id") is None
    assert cs.reject_fact("no-such-id") is None
    assert cs.retire_fact("no-such-id") is None


# --- decision -> ledger outcome (Task 9.5) -----------------------------------
#
# A fact born from extraction carries the ledger_entry_id of the AI call that
# proposed it. Approving/rejecting appends an outcome event to that ledger entry
# (roadmap Phase-3 criterion 5: "ledger records the rejection"). Facts without a
# ledger_entry_id (manual / migration) record nothing, and a ledger failure must
# never fail the decision.


def _seed_ledger_entry(canon_db, entry_id: str) -> None:
    canon_db.ledger_entries.insert_one(
        {"_id": entry_id, "outcome_events": [], "outcome": None}
    )


def test_propose_persists_ledger_entry_id(canon_db):
    from app.services import canon_service as cs

    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She is left-handed.",
                           entity_name="Mina Park", ledger_entry_id="led-1")
    assert fact["ledger_entry_id"] == "led-1"
    assert cs.get_fact(fact["id"])["ledger_entry_id"] == "led-1"


def test_reject_records_outcome_event_on_ledger_entry(canon_db):
    from app.services import canon_service as cs

    _seed_ledger_entry(canon_db, "led-rej")
    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She hates cats.",
                           entity_name="Mina Park", ledger_entry_id="led-rej")
    rejected = cs.reject_fact(fact["id"], reason="off-canon")
    assert rejected["status"] == FactStatus.REJECTED.value

    entry = canon_db.ledger_entries.find_one({"_id": "led-rej"})
    assert len(entry["outcome_events"]) == 1
    event = entry["outcome_events"][0]
    assert event["fact_id"] == fact["id"]
    assert event["action"] == "rejected"
    assert event["reason"] == "off-canon"
    # aggregate rollup recomputed (a rejection rolls up to "dismissed")
    assert entry["outcome"] == "dismissed"


def test_reject_without_reason_omits_reason_field(canon_db):
    from app.services import canon_service as cs

    _seed_ledger_entry(canon_db, "led-rej2")
    fact = cs.propose_fact(PID, EntityType.WORLD_RULE, "Magic burns the caster.",
                           ledger_entry_id="led-rej2")
    cs.reject_fact(fact["id"])

    entry = canon_db.ledger_entries.find_one({"_id": "led-rej2"})
    assert len(entry["outcome_events"]) == 1
    assert "reason" not in entry["outcome_events"][0]


def test_ask_canon_auto_resolves_ledger_accepted(canon_db, monkeypatch):
    """DM2: a delivered ask-canon answer resolves its ledger row to ``accepted``
    INLINE (ask-canon is not a persisted table turn, so this is its only outcome
    path — never dismissable, Binding 3/5)."""
    from app.services import canon_service as cs

    _seed_ledger_entry(canon_db, "ask-1")

    class _Fact:
        id = "f-1"

        def model_dump(self):
            return {"id": "f-1", "entity_type": "character",
                    "text": "Mina is a detective.", "entity_name": "Mina"}

    monkeypatch.setattr(cs, "retrieve_facts", lambda *a, **k: [_Fact()])

    class _Resp:
        is_error = False
        content = '{"answer": "not sure", "cited_fact_ids": [], "in_canon": false}'
        ledger_entry_id = "ask-1"

    monkeypatch.setattr(cs, "get_provider",
                        lambda **k: type("P", (), {"chat": lambda self, **kw: _Resp()})())

    cs.ask_canon(PID, "Who is Mina?")
    assert canon_db.ledger_entries.find_one({"_id": "ask-1"})["outcome"] == "accepted"


def test_ask_canon_no_facts_short_circuit_makes_no_call(canon_db, monkeypatch):
    """The zero-approved-facts short-circuit never bills — so there is no ledger
    row to resolve, and the provider is never reached."""
    from app.services import canon_service as cs

    monkeypatch.setattr(cs, "retrieve_facts", lambda *a, **k: [])

    def _boom(**k):
        raise AssertionError("provider must not be called on the no-facts path")

    monkeypatch.setattr(cs, "get_provider", _boom)
    ans = cs.ask_canon(PID, "q")
    assert ans.in_canon is False


def test_approve_records_outcome_event_on_ledger_entry(canon_db):
    from app.services import canon_service as cs

    _seed_ledger_entry(canon_db, "led-app")
    fact = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                           entity_name="Mina Park", ledger_entry_id="led-app")
    approved = cs.approve_fact(fact["id"])
    assert approved["status"] == FactStatus.APPROVED.value

    entry = canon_db.ledger_entries.find_one({"_id": "led-app"})
    assert len(entry["outcome_events"]) == 1
    event = entry["outcome_events"][0]
    assert event["fact_id"] == fact["id"]
    assert event["action"] == "accepted"
    assert "reason" not in event
    assert entry["outcome"] == "accepted"


def test_approve_crash_heal_records_the_accepted_outcome(canon_db):
    """The F-first crash interim (F APPROVED, superseded A NOT yet retired) is
    healed on the next approve_fact(F). The original run died before
    _record_decision, so the heal must record the 'accepted' outcome exactly once
    (Phase-3 criterion 5) — the pure-idempotent branch (A already retired) stays
    silent so it never double-records."""
    from app.services import canon_service as cs

    _seed_ledger_entry(canon_db, "led-heal")
    a = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                        entity_name="Mina Park")
    cs.approve_fact(a["id"])
    f = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the harbor.",
                        entity_name="Mina Park", supersedes=a["id"],
                        ledger_entry_id="led-heal")
    # Simulate the crash: F reached APPROVED but A was never retired.
    canon_db.canon_facts.update_one({"id": f["id"]},
                                    {"$set": {"status": FactStatus.APPROVED.value}})

    healed = cs.approve_fact(f["id"])
    assert healed is not None
    # A is now retired pointing at F (interim completed) ...
    assert cs.get_fact(a["id"])["status"] == FactStatus.RETIRED.value
    # ... and the accepted outcome is recorded exactly once on F's ledger entry.
    entry = canon_db.ledger_entries.find_one({"_id": "led-heal"})
    assert len(entry["outcome_events"]) == 1
    assert entry["outcome_events"][0]["action"] == "accepted"
    assert entry["outcome_events"][0]["fact_id"] == f["id"]


def test_decision_without_ledger_entry_id_records_nothing(canon_db, monkeypatch):
    from app.services import canon_service as cs

    calls = []
    monkeypatch.setattr(cs.ledger, "set_outcome",
                        lambda *a, **k: calls.append((a, k)))

    approved = cs.approve_fact(cs.propose_fact(
        PID, EntityType.CHARACTER, "She plays chess.")["id"])
    rejected = cs.reject_fact(cs.propose_fact(
        PID, EntityType.CHARACTER, "She hums.")["id"])

    assert approved["status"] == FactStatus.APPROVED.value
    assert rejected["status"] == FactStatus.REJECTED.value
    assert calls == []  # no ledger_entry_id -> never touched the ledger


def test_ledger_failure_never_fails_the_decision(canon_db, monkeypatch):
    from app.services import canon_service as cs

    def boom(*a, **k):
        raise RuntimeError("ledger down")

    monkeypatch.setattr(cs.ledger, "set_outcome", boom)

    a = cs.propose_fact(PID, EntityType.CHARACTER, "She is stoic.",
                        ledger_entry_id="led-x")
    approved = cs.approve_fact(a["id"])
    assert approved is not None
    assert approved["status"] == FactStatus.APPROVED.value

    b = cs.propose_fact(PID, EntityType.CHARACTER, "She is loud.",
                        ledger_entry_id="led-y")
    rejected = cs.reject_fact(b["id"], reason="nope")
    assert rejected is not None
    assert rejected["status"] == FactStatus.REJECTED.value


# --- retire records its decision (GW 3.4 D3) ---------------------------------


def test_retire_fact_records_retired_decision(canon_db, monkeypatch):
    """An extraction-born fact (carries a ledger_entry_id) records a 'retired'
    outcome event when manually retired — keeps the ledger honest about
    facts used then withdrawn (D3)."""
    from app.services import canon_service as cs

    proposed = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                               entity_name="Mina Park", ledger_entry_id="entry-1")
    fact = cs.approve_fact(proposed["id"])

    events = []
    monkeypatch.setattr(cs.ledger, "set_outcome",
                        lambda eid, ev: events.append((eid, ev)))
    retired = cs.retire_fact(fact["id"])
    assert retired["status"] == FactStatus.RETIRED.value
    assert events == [("entry-1", {"fact_id": fact["id"], "action": "retired"})]


def test_retire_fact_manual_fact_is_silent_noop_on_ledger(canon_db, monkeypatch):
    """No ledger_entry_id (manual) → the retire records nothing; and refusals
    (missing / proposed / double-retire) never touch the ledger either."""
    from app.services import canon_service as cs

    calls = []
    monkeypatch.setattr(cs.ledger, "set_outcome",
                        lambda *a, **k: calls.append((a, k)))

    manual = cs.create_manual_fact(PID, EntityType.OBJECT, "The key is brass.")
    retired = cs.retire_fact(manual["id"])
    assert retired["status"] == FactStatus.RETIRED.value   # ledger_entry_id=None

    # refusals record nothing
    assert cs.retire_fact("no-such-id") is None            # missing
    proposed = cs.propose_fact(PID, EntityType.OBJECT, "The door is oak.")
    assert cs.retire_fact(proposed["id"]) is None          # not approved
    assert cs.retire_fact(manual["id"]) is None            # already retired

    assert calls == []   # the ledger was never touched on any of these paths


# --- dedupe hint -------------------------------------------------------------


def test_dedupe_hint_entity_type_fallback(canon_db):
    """A slug-less fact still gets a hint from approved facts of the same
    entity_type; other entity_types are never compared."""
    from app.services import canon_service as cs

    rule = cs.propose_fact(PID, EntityType.WORLD_RULE,
                           "Magic always demands a blood price from the caster.")
    rule = cs.approve_fact(rule["id"])

    # slug-less proposal, same entity_type, clearly similar text
    similar = cs.propose_fact(PID, EntityType.WORLD_RULE,
                              "Magic always demands a blood price from its caster.")
    assert similar["dedupe_hint"] == rule["id"]

    # same text but different entity_type -> no candidates, no hint
    other = cs.propose_fact(PID, EntityType.LOCATION,
                            "Magic always demands a blood price from the caster.")
    assert other["dedupe_hint"] is None


def test_propose_sets_dedupe_hint_when_similar_fact_exists(canon_db):
    from app.services import canon_service as cs

    first = cs.propose_fact(PID, EntityType.CHARACTER,
                            "Mina Park drives a red vintage motorcycle.",
                            entity_name="Mina Park")
    first = cs.approve_fact(first["id"])

    # clearly similar text, same entity -> dedupe_hint points at the approved fact
    similar = cs.propose_fact(PID, EntityType.CHARACTER,
                              "Mina Park drives a red vintage motorbike.",
                              entity_name="Mina Park")
    assert similar["dedupe_hint"] == first["id"]

    # unrelated text -> no hint
    unrelated = cs.propose_fact(PID, EntityType.CHARACTER,
                                "Her apartment overlooks the harbor lighthouse.",
                                entity_name="Mina Park")
    assert unrelated["dedupe_hint"] is None


def test_dedupe_hint_none_when_no_approved_facts(canon_db):
    from app.services import canon_service as cs

    # nothing approved yet -> nothing to dedupe against
    fact = cs.propose_fact(PID, EntityType.LOCATION, "A tall lighthouse.",
                           entity_name="Harbor Light")
    assert fact["dedupe_hint"] is None


# --- grouped browse: prose only ---------------------------------------------


def test_list_facts_grouped_by_entity_returns_prose_not_json(canon_db):
    from app.services import canon_service as cs

    a = cs.propose_fact(PID, EntityType.CHARACTER, "She is a detective.",
                        entity_name="Mina Park")
    cs.approve_fact(a["id"])
    b = cs.propose_fact(PID, EntityType.CHARACTER, "She drinks black coffee.",
                        entity_name="Mina Park")
    cs.approve_fact(b["id"])
    c = cs.propose_fact(PID, EntityType.LOCATION, "A foggy harbor town.",
                        entity_name="Port Haven")
    cs.approve_fact(c["id"])

    groups = cs.list_facts_grouped_by_entity(PID)

    # grouped by entity
    by_slug = {g["entity_slug"]: g for g in groups}
    assert "mina-park" in by_slug
    assert "port-haven" in by_slug
    assert len(by_slug["mina-park"]["facts"]) == 2

    # every rendered fact is prose text, not a JSON blob
    for group in groups:
        for fact in group["facts"]:
            assert isinstance(fact["text"], str)
            text = fact["text"].strip()
            assert not (text.startswith("{") and text.endswith("}"))
            assert text  # non-empty prose


# --- render_facts_block (GW 3.4 crosscheck §4.2) -----------------------------


def test_render_facts_block_joins_render_lines(canon_db):
    """render_facts_block([f1, f2]) is exactly the two `[fact:id]` lines
    _render_line emits, in order, newline-joined — the same wire format as the
    canon block / ask-canon, so audits and citations share one shape."""
    from app.models.canon import CanonFact
    from app.services import canon_service as cs

    a = cs.approve_fact(cs.propose_fact(
        PID, EntityType.CHARACTER, "Mina drinks black coffee.",
        entity_name="Mina Park")["id"])
    b = cs.approve_fact(cs.propose_fact(
        PID, EntityType.WORLD_RULE, "Magic exacts a blood price.")["id"])
    f1, f2 = CanonFact.model_validate(a), CanonFact.model_validate(b)

    block = cs.render_facts_block([f1, f2])

    assert block == f"{cs._render_line(f1.model_dump())}\n{cs._render_line(f2.model_dump())}"
    assert f"[fact:{f1.id}]" in block
    assert f"[fact:{f2.id}]" in block
    assert "Mina drinks black coffee." in block
    assert "blood price" in block


def test_render_facts_block_empty_is_empty_string(canon_db):
    from app.services import canon_service as cs

    assert cs.render_facts_block([]) == ""
