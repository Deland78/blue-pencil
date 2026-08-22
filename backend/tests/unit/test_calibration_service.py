# backend/tests/unit/test_calibration_service.py
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from bson import ObjectId

from app.models.calibration import (
    EvalDimension, RuleType, ScopeLevel, SourceType,
    CalibrationExampleCreate, EditorialRuleCreate,
    Provenance, RuleScope,
)

_SVC = "app.services.calibration_service"


class TestCreateCalibrationExample:
    @patch(f"{_SVC}.db")
    def test_creates_example_in_mongo(self, mock_db):
        from app.services.calibration_service import create_calibration_example

        inserted_id = ObjectId()
        mock_db.db.calibration_examples.insert_one.return_value = MagicMock(
            inserted_id=inserted_id
        )
        now_doc = {
            "_id": inserted_id,
            "passage": "The engine ticked in the heat.",
            "dimension": "voice_originality",
            "score": 8.0,
            "annotation": "Fresh simile.",
            "provenance": {"source_type": "craft_book", "source_name": "Stein"},
            "genre": None,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "embedding_id": None,
        }
        mock_db.db.calibration_examples.find_one.return_value = now_doc

        data = CalibrationExampleCreate(
            passage="The engine ticked in the heat like a clock winding down nicely.",
            dimension=EvalDimension.VOICE_ORIGINALITY,
            score=8.0,
            annotation="Fresh simile.",
            provenance=Provenance(source_type=SourceType.CRAFT_BOOK, source_name="Stein"),
        )
        result = create_calibration_example(data)

        mock_db.db.calibration_examples.insert_one.assert_called_once()
        assert result["_id"] == str(inserted_id)


class TestListCalibrationExamples:
    @patch(f"{_SVC}.db")
    def test_filters_by_dimension(self, mock_db):
        from app.services.calibration_service import list_calibration_examples

        mock_db.db.calibration_examples.find.return_value.sort.return_value.skip.return_value.limit.return_value = []
        list_calibration_examples(dimension=EvalDimension.CRAFT)

        call_args = mock_db.db.calibration_examples.find.call_args[0][0]
        assert call_args["dimension"] == "craft"

    @patch(f"{_SVC}.db")
    def test_filters_by_score_range(self, mock_db):
        from app.services.calibration_service import list_calibration_examples

        mock_db.db.calibration_examples.find.return_value.sort.return_value.skip.return_value.limit.return_value = []
        list_calibration_examples(score_min=7.0, score_max=10.0)

        call_args = mock_db.db.calibration_examples.find.call_args[0][0]
        assert call_args["score"]["$gte"] == 7.0
        assert call_args["score"]["$lte"] == 10.0


class TestCreateEditorialRule:
    @patch(f"{_SVC}.db")
    def test_creates_rule_in_mongo(self, mock_db):
        from app.services.calibration_service import create_editorial_rule

        inserted_id = ObjectId()
        mock_db.db.editorial_rules.insert_one.return_value = MagicMock(
            inserted_id=inserted_id
        )
        mock_db.db.editorial_rules.find_one.return_value = {
            "_id": inserted_id,
            "rule": "Drop 2 points for unearned revelations.",
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "embedding_id": None,
        }

        data = EditorialRuleCreate(
            rule="Drop 2 points for unearned revelations.",
            dimension=EvalDimension.STRUCTURE_TENSION,
            rule_type=RuleType.DEDUCTION,
            penalty_points=2.0,
            scope=RuleScope(level=ScopeLevel.UNIVERSAL),
        )
        result = create_editorial_rule(data)

        mock_db.db.editorial_rules.insert_one.assert_called_once()
        assert result["_id"] == str(inserted_id)

    @patch(f"{_SVC}.db")
    def test_persists_hard_constraint(self, mock_db):
        from app.services.calibration_service import create_editorial_rule

        inserted_id = ObjectId()
        mock_db.db.editorial_rules.insert_one.return_value = MagicMock(
            inserted_id=inserted_id
        )
        mock_db.db.editorial_rules.find_one.return_value = {
            "_id": inserted_id,
            "rule": "Never use em-dashes.",
            "dimension": "craft",
            "rule_type": "positive_guidance",
            "penalty_points": None,
            "scope": {"level": "universal"},
            "examples": [],
            "active": True,
            "hard_constraint": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "embedding_id": None,
        }

        data = EditorialRuleCreate(
            rule="Never use em-dashes.",
            dimension=EvalDimension.CRAFT,
            rule_type=RuleType.POSITIVE_GUIDANCE,
            scope=RuleScope(level=ScopeLevel.UNIVERSAL),
            hard_constraint=True,
        )
        result = create_editorial_rule(data)

        # The flag is persisted on the inserted doc...
        inserted = mock_db.db.editorial_rules.insert_one.call_args[0][0]
        assert inserted["hard_constraint"] is True
        # ...and it round-trips onto the response.
        assert result["hard_constraint"] is True

    @patch(f"{_SVC}.db")
    def test_hard_constraint_defaults_false(self, mock_db):
        from app.services.calibration_service import create_editorial_rule

        inserted_id = ObjectId()
        mock_db.db.editorial_rules.insert_one.return_value = MagicMock(
            inserted_id=inserted_id
        )
        mock_db.db.editorial_rules.find_one.return_value = {
            "_id": inserted_id, "rule": "x", "dimension": "craft",
            "rule_type": "positive_guidance", "penalty_points": None,
            "scope": {"level": "universal"}, "examples": [], "active": True,
            "hard_constraint": False,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc), "embedding_id": None,
        }
        data = EditorialRuleCreate(
            rule="A plain positive rule.",
            dimension=EvalDimension.CRAFT,
            rule_type=RuleType.POSITIVE_GUIDANCE,
            scope=RuleScope(level=ScopeLevel.UNIVERSAL),
        )
        create_editorial_rule(data)
        inserted = mock_db.db.editorial_rules.insert_one.call_args[0][0]
        assert inserted["hard_constraint"] is False


class TestUpdateEditorialRule:
    @patch(f"{_SVC}.db")
    def test_update_flows_hard_constraint(self, mock_db):
        from app.services.calibration_service import update_editorial_rule
        from app.models.calibration import EditorialRuleUpdate

        oid = ObjectId()
        mock_db.db.editorial_rules.find_one.return_value = {
            "_id": oid, "rule": "x", "dimension": "craft",
            "rule_type": "positive_guidance", "penalty_points": None,
            "scope": {"level": "universal"}, "examples": [], "active": True,
            "hard_constraint": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc), "embedding_id": None,
        }
        data = EditorialRuleUpdate(hard_constraint=True)
        result = update_editorial_rule(str(oid), data)

        set_arg = mock_db.db.editorial_rules.update_one.call_args[0][1]["$set"]
        assert set_arg["hard_constraint"] is True
        assert result["hard_constraint"] is True


class TestListEditorialRules:
    @patch(f"{_SVC}.db")
    def test_filters_by_scope_and_genre(self, mock_db):
        from app.services.calibration_service import list_editorial_rules

        mock_db.db.editorial_rules.find.return_value.sort.return_value.skip.return_value.limit.return_value = []
        list_editorial_rules(
            scope_level=ScopeLevel.GENRE,
            genre="science fiction",
        )

        call_args = mock_db.db.editorial_rules.find.call_args[0][0]
        assert call_args["scope.level"] == "genre"
        genre_filter = call_args["scope.genre"]
        import re
        assert genre_filter["$regex"] == f"^{re.escape('science fiction')}$"
        assert genre_filter["$options"] == "i"


class TestGetApplicableRules:
    @patch(f"{_SVC}.db")
    def test_builds_scope_union_query(self, mock_db):
        from app.services.calibration_service import get_applicable_rules

        mock_db.db.editorial_rules.find.return_value.sort.return_value = []
        get_applicable_rules(
            genres=["fantasy", "literary"],
            project_id="proj123",
            chapter_number=3,
        )

        call_args = mock_db.db.editorial_rules.find.call_args[0][0]
        assert call_args["active"] is True
        or_clauses = call_args["$or"]
        # Should include universal, genre, project, and chapter scopes
        assert {"scope.level": "universal"} in or_clauses
        assert {"scope.level": "genre", "scope.genre": {"$in": ["fantasy", "literary"]}} in or_clauses
        assert {"scope.level": "project", "scope.project_id": "proj123"} in or_clauses
        assert {
            "scope.level": "chapter",
            "scope.project_id": "proj123",
            "scope.chapter_number": 3,
        } in or_clauses

    @patch(f"{_SVC}.db")
    def test_no_project_omits_project_and_chapter_scopes(self, mock_db):
        from app.services.calibration_service import get_applicable_rules

        mock_db.db.editorial_rules.find.return_value.sort.return_value = []
        get_applicable_rules(genres=["romance"])

        call_args = mock_db.db.editorial_rules.find.call_args[0][0]
        or_clauses = call_args["$or"]
        assert len(or_clauses) == 2  # universal + genre only


class TestGetCalibrationExample:
    @patch(f"{_SVC}.db")
    def test_returns_serialized_doc(self, mock_db):
        from app.services.calibration_service import get_calibration_example

        oid = ObjectId()
        mock_db.db.calibration_examples.find_one.return_value = {
            "_id": oid,
            "passage": "Some passage with ten words to satisfy the minimum easily.",
            "dimension": "craft",
            "score": 7.0,
            "annotation": "Good.",
            "provenance": {"source_type": "user_scored", "source_name": "Test"},
            "genre": None,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "embedding_id": None,
        }
        result = get_calibration_example(str(oid))
        assert result is not None
        assert result["_id"] == str(oid)

    @patch(f"{_SVC}.db")
    def test_returns_none_for_missing(self, mock_db):
        from app.services.calibration_service import get_calibration_example

        mock_db.db.calibration_examples.find_one.return_value = None
        result = get_calibration_example(str(ObjectId()))
        assert result is None


class TestDeleteCalibrationExample:
    @patch(f"{_SVC}.db")
    def test_returns_true_on_success(self, mock_db):
        from app.services.calibration_service import delete_calibration_example

        mock_db.db.calibration_examples.delete_one.return_value = MagicMock(deleted_count=1)
        assert delete_calibration_example(str(ObjectId())) is True

    @patch(f"{_SVC}.db")
    def test_returns_false_when_not_found(self, mock_db):
        from app.services.calibration_service import delete_calibration_example

        mock_db.db.calibration_examples.delete_one.return_value = MagicMock(deleted_count=0)
        assert delete_calibration_example(str(ObjectId())) is False


class TestUpdateCalibrationExample:
    @patch(f"{_SVC}.db")
    def test_updates_and_returns_doc(self, mock_db):
        from app.services.calibration_service import update_calibration_example
        from app.models.calibration import CalibrationExampleUpdate

        oid = ObjectId()
        mock_db.db.calibration_examples.find_one.return_value = {
            "_id": oid,
            "passage": "Updated passage.",
            "dimension": "craft",
            "score": 9.0,
            "annotation": "Excellent.",
            "provenance": {"source_type": "user_scored", "source_name": "Test"},
            "genre": None,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "embedding_id": None,
        }
        data = CalibrationExampleUpdate(score=9.0)
        result = update_calibration_example(str(oid), data)
        assert result is not None
        mock_db.db.calibration_examples.update_one.assert_called_once()


class TestDeleteEditorialRule:
    @patch(f"{_SVC}.db")
    def test_returns_true_on_success(self, mock_db):
        from app.services.calibration_service import delete_editorial_rule

        mock_db.db.editorial_rules.delete_one.return_value = MagicMock(deleted_count=1)
        assert delete_editorial_rule(str(ObjectId())) is True

    @patch(f"{_SVC}.db")
    def test_returns_false_when_not_found(self, mock_db):
        from app.services.calibration_service import delete_editorial_rule

        mock_db.db.editorial_rules.delete_one.return_value = MagicMock(deleted_count=0)
        assert delete_editorial_rule(str(ObjectId())) is False


# ---------------------------------------------------------------------------
# GW3.2 provider-hardening review fix: substrate sort determinism.
#
# The two loaders feeding the CACHED persona substrate (persona_context.
# load_calibration -> get_applicable_rules + list_calibration_examples) must
# return a byte-stable order. Their primary sort keys tie constantly (every
# universal rule ties on scope.level="universal"; batch-seeded examples share
# one updated_at), and a Mongo sort without a tiebreaker leaves tie order
# unspecified -> the rendered substrate wobbles across turns -> the prompt-cache
# prefix never matches -> silent 100% cache miss. The fix is an ``_id``
# secondary sort key: it only affects TIE ordering, never which docs return.
# These tests insert tied docs in a NON-_id insertion order, so a missing
# tiebreaker (mongomock preserves insertion order on ties) fails them.
# ---------------------------------------------------------------------------
import mongomock
import pytest

from app.core.database import db as _real_db


@pytest.fixture()
def calib_db():
    """Local mongomock swap (house pattern: named, opt-in, never autouse)."""
    original_client, original_db = _real_db.client, _real_db.db
    _real_db.client = mongomock.MongoClient()
    _real_db.db = _real_db.client.get_database("calib_sort_test_db")
    yield _real_db.db
    _real_db.client, _real_db.db = original_client, original_db


class TestSubstrateSortDeterminism:
    def test_applicable_rules_tied_scope_level_orders_by_id(self, calib_db):
        from app.services.calibration_service import get_applicable_rules

        ids = sorted(ObjectId() for _ in range(3))
        for oid in (ids[2], ids[0], ids[1]):  # insertion order != _id order
            calib_db.editorial_rules.insert_one({
                "_id": oid, "active": True, "rule": f"rule {oid}",
                "scope": {"level": "universal"},
            })
        out = get_applicable_rules(genres=[])
        assert [d["_id"] for d in out] == [str(i) for i in ids]

    def test_examples_tied_updated_at_orders_by_id(self, calib_db):
        from app.services.calibration_service import list_calibration_examples

        ts = datetime(2026, 7, 18, tzinfo=timezone.utc)
        ids = sorted(ObjectId() for _ in range(3))
        for oid in (ids[1], ids[2], ids[0]):  # insertion order != _id order
            calib_db.calibration_examples.insert_one({
                "_id": oid, "passage": f"passage {oid}", "dimension": "craft",
                "score": 7.0, "annotation": "", "updated_at": ts,
            })
        out = list_calibration_examples()
        assert [d["_id"] for d in out] == [str(i) for i in ids]
