"""Tests for ask-the-canon with citations (Phase 3, Task 6 — canon-system §4 C4).

Ask-the-canon answers a natural-language question using ONLY approved canon
facts, and every answer is validated SERVER-SIDE: the model is never trusted to
cite honestly. Hallucinated fact ids are stripped, inline ``[fact:...]`` markers
that reference stripped ids are removed, and an ``in_canon=true`` claim with no
surviving valid citation is downgraded to an honest "not in canon".

The provider is MOCKED throughout — zero billed calls. The zero-approved-facts
path must short-circuit WITHOUT any provider call (never bill a question the
canon can't possibly answer).
"""

import json
from unittest.mock import patch

import mongomock
import pytest

from app.core.database import db
from app.models.canon import EntityType, Importance


PID = "proj-ask-1"


# --- fakes -------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, content: str, is_error: bool = False):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = None


class _FakeProvider:
    """Scripted provider — records calls, returns a fixed JSON string."""

    def __init__(self, content: str, is_error: bool = False):
        self._content = content
        self._is_error = is_error
        self.calls: list = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResponse(self._content, self._is_error)


@pytest.fixture()
def canon_db():
    """Point the global db at a fresh mongomock database."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("canon_ask_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _answer_json(answer, cited_fact_ids, in_canon) -> str:
    return json.dumps({
        "answer": answer,
        "cited_fact_ids": cited_fact_ids,
        "in_canon": in_canon,
    })


def _patch_provider(content: str, is_error: bool = False):
    """Install a scripted provider into canon_service. Returns (fake, patcher)."""
    fake = _FakeProvider(content, is_error)
    patcher = patch("app.services.canon_service.get_provider", return_value=fake)
    patcher.start()
    return fake, patcher


def _approve(project_id, entity_type, text, **kw) -> str:
    """Propose and approve a fact; return its id."""
    from app.services import canon_service

    proposed = canon_service.propose_fact(project_id, entity_type, text, **kw)
    approved = canon_service.approve_fact(proposed["id"])
    assert approved is not None
    return approved["id"]


# --- citation validation -----------------------------------------------------


def test_answer_cites_only_approved_fact_ids(canon_db):
    from app.services import canon_service

    real_id = _approve(
        PID, EntityType.CHARACTER, "Mina Park has a daughter in Vancouver.",
        entity_name="Mina Park",
    )
    # Model cites one real id plus one it invented, and drops both markers inline.
    answer = (f"Mina Park has a daughter in Vancouver [fact:{real_id}]. "
              "She also owns a boat [fact:hallucinated999].")
    fake, patcher = _patch_provider(
        _answer_json(answer, [real_id, "hallucinated999"], True))
    try:
        result = canon_service.ask_canon(PID, "Does Mina have a daughter?")
    finally:
        patcher.stop()

    assert result.cited_fact_ids == [real_id]          # hallucinated id stripped
    assert "hallucinated999" not in result.answer      # and its inline marker gone
    assert real_id in result.answer                    # the real citation survives
    assert result.in_canon is True


def test_prefixed_cited_ids_are_normalized_before_validation(canon_db):
    """Live-run regression (Phase-3 evidence, GD canon): the §5e prompt's
    example ``[fact:abc123]`` leads the model to emit ``"fact:<id>"`` (or even
    ``"[fact:<id>]"``) strings in ``cited_fact_ids``. Validation must normalize
    each cited id — strip a ``fact:`` prefix and surrounding brackets — before
    the membership check, or every VALID citation is stripped and a correct
    answer gets falsely downgraded to "not in canon"."""
    from app.services import canon_service

    id1 = _approve(PID, EntityType.WORLD_RULE,
                   "The kill switch cascade takes ~72 hours.",
                   importance=Importance.CRITICAL)
    id2 = _approve(PID, EntityType.WORLD_RULE,
                   "The kill switch cascade is irreversible.")
    id3 = _approve(PID, EntityType.CHARACTER,
                   "Mina Park triggered the cascade.", entity_name="Mina Park")
    answer = (f"The cascade takes ~72 hours [fact:{id1}] and is irreversible "
              f"[fact:{id2}]. Mina triggered it [fact:{id3}].")
    fake, patcher = _patch_provider(_answer_json(
        answer,
        [f"fact:{id1}", f"[fact:{id2}]", id3, "fact:hallucinated"],
        True,
    ))
    try:
        result = canon_service.ask_canon(PID, "How long does the cascade take?")
    finally:
        patcher.stop()

    # all three real citations survive, normalized to BARE ids
    assert result.cited_fact_ids == [id1, id2, id3]
    assert result.in_canon is True                 # NOT downgraded
    # inline markers (bare ids) untouched; hallucinated id nowhere
    for rid in (id1, id2, id3):
        assert f"[fact:{rid}]" in result.answer
    assert "hallucinated" not in result.answer


def test_cited_id_normalization_dedupes_prefixed_and_bare(canon_db):
    """`fact:<id>` and `<id>` in the same response are ONE citation after
    normalization — no duplicate chips."""
    from app.services import canon_service

    rid = _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider(_answer_json(
        f"A durable fact [fact:{rid}].", [f"fact:{rid}", rid], True))
    try:
        result = canon_service.ask_canon(PID, "State the fact.")
    finally:
        patcher.stop()

    assert result.cited_fact_ids == [rid]
    assert result.in_canon is True


def test_every_answer_sentence_maps_to_a_cited_fact(canon_db):
    from app.services import canon_service

    id1 = _approve(
        PID, EntityType.CHARACTER, "Mina Park has a daughter in Vancouver.",
        entity_name="Mina Park",
    )
    id2 = _approve(
        PID, EntityType.WORLD_RULE, "The kill switch cascade is irreversible.",
        importance=Importance.CRITICAL,
    )
    answer = (f"Mina Park has a daughter in Vancouver [fact:{id1}]. "
              f"The kill switch cascade is irreversible [fact:{id2}].")
    fake, patcher = _patch_provider(_answer_json(answer, [id1, id2], True))
    try:
        result = canon_service.ask_canon(PID, "Summarize what is known.")
    finally:
        patcher.stop()

    import re
    marker_ids = set(re.findall(r"\[fact:([^\]]+)\]", result.answer))
    # every inline marker resolves to a cited fact, and every cited fact is a
    # real approved id — structured output stays internally consistent.
    assert marker_ids == set(result.cited_fact_ids)
    assert marker_ids == {id1, id2}
    assert result.in_canon is True


def test_inline_only_citation_prevents_downgrade(canon_db):
    """Bug 4: a model may cite correctly via inline ``[fact:<id>]`` markers but
    return ``cited_fact_ids=[]`` in the JSON. The old code built ``cited`` only
    from that array, so the valid inline citation was ignored and the accurate
    answer was wrongly downgraded to "not in canon". Valid inline markers must
    also count as citations."""
    from app.services import canon_service

    rid = _approve(PID, EntityType.CHARACTER, "Mina Park lives in Vancouver.",
                   entity_name="Mina Park")
    # correct inline citation, but the JSON array is empty
    answer = f"Mina Park lives in Vancouver [fact:{rid}]."
    fake, patcher = _patch_provider(_answer_json(answer, [], True))
    try:
        result = canon_service.ask_canon(PID, "Where does Mina live?")
    finally:
        patcher.stop()

    assert result.in_canon is True                 # NOT downgraded
    assert result.cited_fact_ids == [rid]          # harvested from the marker
    assert f"[fact:{rid}]" in result.answer        # inline citation preserved


def test_inline_only_citation_prefixed_form_prevents_downgrade(canon_db):
    """The harvested inline id is normalized too (a stray ``fact:`` prefix
    inside the bracket still resolves to the bare id)."""
    from app.services import canon_service

    rid = _approve(PID, EntityType.WORLD_RULE,
                   "The kill switch cascade is irreversible.",
                   importance=Importance.CRITICAL)
    answer = f"The cascade is irreversible [fact:{rid}]."
    fake, patcher = _patch_provider(_answer_json(answer, [], True))
    try:
        result = canon_service.ask_canon(PID, "Is the cascade reversible?")
    finally:
        patcher.stop()

    assert result.in_canon is True
    assert result.cited_fact_ids == [rid]


def test_inline_hallucinated_marker_still_downgrades(canon_db):
    """Guard the harvest: an inline marker for a NON-approved id is stripped
    first, so it cannot rescue an uncitable in_canon claim from the downgrade."""
    from app.services import canon_service

    _approve(PID, EntityType.CHARACTER, "Mina Park lives in Vancouver.",
             entity_name="Mina Park")
    answer = "Mina has three cats [fact:not-a-real-id]."
    fake, patcher = _patch_provider(_answer_json(answer, [], True))
    try:
        result = canon_service.ask_canon(PID, "How many cats does Mina have?")
    finally:
        patcher.stop()

    assert result.in_canon is False                # downgraded — no valid citation
    assert result.cited_fact_ids == []
    assert "not-a-real-id" not in result.answer    # bogus marker stripped


def test_not_in_canon_zero_facts_short_circuits_without_provider_call(canon_db):
    """Variant (a): no approved facts at all → short-circuit, provider NEVER
    called (a question the canon can't answer must never bill)."""
    from app.services import canon_service

    fake, patcher = _patch_provider(_answer_json("should never run", ["x"], True))
    try:
        result = canon_service.ask_canon(PID, "What color is the ship?")
    finally:
        patcher.stop()

    assert fake.calls == []                # provider was NOT called — zero billed
    assert result.in_canon is False
    assert result.cited_fact_ids == []
    assert isinstance(result.answer, str) and result.answer


def test_not_in_canon_honest_false_passes_through_unchanged(canon_db):
    """Variant (b): facts exist but the model honestly returns in_canon=false
    with no citations — passes through unchanged (no downgrade fabrication)."""
    from app.services import canon_service

    _approve(PID, EntityType.CHARACTER, "Mina Park has a daughter in Vancouver.",
             entity_name="Mina Park")
    honest = "The canon does not say what color the ship is."
    fake, patcher = _patch_provider(_answer_json(honest, [], False))
    try:
        result = canon_service.ask_canon(PID, "What color is the ship?")
    finally:
        patcher.stop()

    assert fake.calls, "provider should be called when facts exist"
    assert result.in_canon is False
    assert result.cited_fact_ids == []
    assert result.answer == honest         # unchanged — model was honest


def test_in_canon_true_downgraded_when_no_valid_citations(canon_db):
    """The model claims canon support (in_canon=true) but every cited id is
    hallucinated → downgrade to in_canon=False with an honest answer."""
    from app.services import canon_service

    _approve(PID, EntityType.CHARACTER, "Mina Park has a daughter in Vancouver.",
             entity_name="Mina Park")
    misleading = "Mina definitely has three children [fact:made-up-1]."
    fake, patcher = _patch_provider(
        _answer_json(misleading, ["made-up-1", "made-up-2"], True))
    try:
        result = canon_service.ask_canon(PID, "How many children does Mina have?")
    finally:
        patcher.stop()

    assert result.in_canon is False        # downgraded
    assert result.cited_fact_ids == []     # nothing valid survived
    assert "three children" not in result.answer   # misleading claim replaced
    assert "made-up-1" not in result.answer        # and its marker stripped


def test_ask_uses_scene_ceiling(canon_db):
    """"What does Mina know as of scene 2": a fact effective_from=5 must not be
    in the prompt sent to the provider (Mongo scene filter, asserted on the
    captured prompt)."""
    from app.services import canon_service

    early_id = _approve(
        PID, EntityType.CHARACTER, "Mina joined the crew at launch.",
        entity_name="Mina Park", effective_from=1,
    )
    late_id = _approve(
        PID, EntityType.TIMELINE_EVENT, "Mina learns the ship is sabotaged.",
        entity_name="Mina Park", effective_from=5,
    )
    fake, patcher = _patch_provider(
        _answer_json(f"Mina joined at launch [fact:{early_id}].", [early_id], True))
    try:
        canon_service.ask_canon(
            PID, "What does Mina know as of scene 2?", scene_ceiling=2)
    finally:
        patcher.stop()

    assert fake.calls
    prompt = fake.calls[0]["prompt"]
    assert early_id in prompt              # effective_from=1 <= ceiling 2 → present
    assert late_id not in prompt           # effective_from=5 > ceiling 2 → excluded
    assert "sabotaged" not in prompt


def test_ask_uses_haiku_class_model(canon_db):
    """Answer composition only restates retrieved facts → Haiku-class routing."""
    from app.services import canon_service

    rid = _approve(PID, EntityType.OTHER, "A durable fact.")
    with patch("app.services.canon_service.get_provider") as gp:
        gp.return_value = _FakeProvider(
            _answer_json(f"A durable fact [fact:{rid}].", [rid], True))
        canon_service.ask_canon(PID, "State the fact.")

    assert gp.call_args is not None
    assert gp.call_args.kwargs.get("model") == "haiku"


def test_ask_workflow_and_project_id_for_ledger(canon_db):
    from app.services import canon_service

    rid = _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider(
        _answer_json(f"A durable fact [fact:{rid}].", [rid], True))
    try:
        canon_service.ask_canon(PID, "State the fact.")
    finally:
        patcher.stop()

    call = fake.calls[0]
    assert call["workflow"] == "canon.ask"
    assert call["project_id"] == PID


def test_ask_malformed_response_raises(canon_db):
    """Unparseable model output raises (same policy as extraction), never a
    silently-empty answer."""
    from app.services import canon_service

    _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider("I cannot answer that, sorry!")
    try:
        with pytest.raises(ValueError):
            canon_service.ask_canon(PID, "State the fact.")
    finally:
        patcher.stop()


def test_ask_malformed_response_does_not_resolve_ledger(canon_db):
    """Bug (Group C): a non-error but MALFORMED response used to be resolved to
    "accepted" BEFORE ``extract_json``/validation ran, so a delivery that never
    actually happened (extraction/validation raises) still permanently marked
    the ledger row "accepted" — corrupting the DM2 value substrate. The resolve
    must fire ONLY on the successful-delivery return path."""
    from app.services import canon_service

    _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider("this is not json")
    fake._content = "this is not json"

    # give the fake response a distinguishable ledger_entry_id
    original_chat = fake.chat

    def chat_with_entry_id(**kwargs):
        resp = original_chat(**kwargs)
        resp.ledger_entry_id = "e1"
        return resp

    fake.chat = chat_with_entry_id

    with patch("app.services.canon_service.ledger.resolve_informational") as mock_resolve:
        try:
            with pytest.raises(ValueError):
                canon_service.ask_canon(PID, "State the fact.")
        finally:
            patcher.stop()

        mock_resolve.assert_not_called()


def test_ask_success_resolves_ledger_to_accepted(canon_db):
    """Happy path: a successful, fully-validated delivery resolves the ledger
    row to "accepted" exactly once, keyed by the response's ledger_entry_id."""
    from app.services import canon_service

    rid = _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider(_answer_json(f"A durable fact [fact:{rid}].", [rid], True))

    original_chat = fake.chat

    def chat_with_entry_id(**kwargs):
        resp = original_chat(**kwargs)
        resp.ledger_entry_id = "e1"
        return resp

    fake.chat = chat_with_entry_id

    with patch("app.services.canon_service.ledger.resolve_informational") as mock_resolve:
        try:
            canon_service.ask_canon(PID, "State the fact.")
        finally:
            patcher.stop()

        mock_resolve.assert_called_once_with("e1", "accepted")


def test_ask_provider_error_raises(canon_db):
    from app.services import canon_service

    _approve(PID, EntityType.OTHER, "A durable fact.")
    fake, patcher = _patch_provider("boom", is_error=True)
    try:
        with pytest.raises(RuntimeError):
            canon_service.ask_canon(PID, "State the fact.")
    finally:
        patcher.stop()
