"""Tests for context assembly service — writer and evaluator context building."""
from unittest.mock import patch, MagicMock

_SVC = "app.services.context_assembly"


class TestAssembleWriterContext:
    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_returns_quality_anchors_and_rules(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "A great passage.", "score": 9.0, "dimension": "craft", "annotation": "Superb."},
        ]
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Plant foreshadowing.", "rule_type": "positive_guidance", "dimension": "structure_tension"},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["science fiction"],
            project_id="proj1",
            chapter_number=3,
            scene_description="A tense confrontation.",
        )

        assert "QUALITY ANCHORS" in ctx
        assert "EDITORIAL GUIDANCE" in ctx
        assert "A great passage." in ctx
        assert "Plant foreshadowing." in ctx
        assert isinstance(ctx, str)

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_excludes_deduction_rules(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Drop 2 points.", "rule_type": "deduction", "dimension": "structure_tension"},
            {"rule": "Aim for clarity.", "rule_type": "positive_guidance", "dimension": "craft"},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        assert "Drop 2 points" not in ctx
        assert "Aim for clarity" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_excludes_lookback_trigger_rules(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Check timeline consistency.", "rule_type": "lookback_trigger", "dimension": "craft"},
            {"rule": "Use vivid imagery.", "rule_type": "positive_guidance", "dimension": "voice_originality"},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        assert "Check timeline consistency" not in ctx
        assert "Use vivid imagery" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_only_includes_7plus_scored_examples(self, mock_mem, mock_cal):
        """Writer context should only get quality anchors scored 7+."""
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "Excellent prose.", "score": 9.0, "dimension": "craft", "annotation": "Great."},
        ]
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        # Verify score_min=7.0 was passed to list_calibration_examples
        mock_cal.list_calibration_examples.assert_called_once_with(
            score_min=7.0, limit=15,
        )

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_includes_continuity_when_entities_exist(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Alice", "role": "protagonist", "project_id": "p1"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        assert "CONTINUITY BRIEF" in ctx
        assert "Alice" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_no_continuity_section_when_no_data(self, mock_mem, mock_cal):
        """When there are no entities or foreshadowing, omit CONTINUITY BRIEF entirely."""
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        assert "CONTINUITY BRIEF" not in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_empty_string_when_no_data(self, mock_mem, mock_cal):
        """Returns empty string when there are no examples, rules, or continuity."""
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            scene_description="test",
        )

        assert ctx == ""

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_falls_back_to_mongodb_when_recall_empty(self, mock_mem, mock_cal):
        """When recall_calibration returns empty, falls back to list_calibration_examples."""
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "Fallback passage.", "score": 8.0, "dimension": "craft", "annotation": "Good."},
        ]
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_writer_context(
            genres=["sci-fi"], project_id="p1", chapter_number=1,
            scene_description="test query",
        )

        mock_cal.list_calibration_examples.assert_called_once()
        assert "Fallback passage." in ctx


class TestRetrospectiveInjection:
    """Tests for retrospective findings injected into writer context."""

    @patch(f"{_SVC}._build_retrospective_brief")
    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_retrospective_injected_when_present(self, mock_mem, mock_cal, mock_retro_brief):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        mock_retro_brief.return_value = (
            "## ARC RETROSPECTIVE (Chapters 1-3)\n\n"
            "### PRIORITY AREAS:\n"
            "- seed_viability [5.0/10]: Seeds neglected."
        )

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=4,
            scene_description="test",
        )

        assert "ARC RETROSPECTIVE" in ctx
        assert "seed_viability" in ctx
        mock_retro_brief.assert_called_once_with("p1")

    @patch(f"{_SVC}._build_retrospective_brief")
    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_retrospective_not_injected_when_absent(self, mock_mem, mock_cal, mock_retro_brief):
        from app.services.context_assembly import assemble_writer_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        mock_retro_brief.return_value = ""

        ctx = assemble_writer_context(
            genres=["fantasy"], project_id="p1", chapter_number=4,
            scene_description="test",
        )

        assert "ARC RETROSPECTIVE" not in ctx


class TestBuildRetrospectiveBrief:
    """Tests for the _build_retrospective_brief helper."""

    @patch(f"{_SVC}.format_retrospective_for_writer")
    @patch(f"{_SVC}.get_latest_retrospective")
    @patch(f"{_SVC}.db")
    def test_returns_formatted_text_when_retrospective_exists(
        self, mock_db, mock_get_latest, mock_format,
    ):
        from app.services.context_assembly import _build_retrospective_brief

        mock_db.db.projects.find_one.return_value = {
            "retrospectives": [{"chapter_range": [1, 3], "scores": []}]
        }
        mock_result = MagicMock()
        mock_get_latest.return_value = mock_result
        mock_format.return_value = "## ARC RETROSPECTIVE\nFindings here."

        result = _build_retrospective_brief("p1")

        assert result == "## ARC RETROSPECTIVE\nFindings here."
        mock_get_latest.assert_called_once()
        mock_format.assert_called_once_with(mock_result)

    @patch(f"{_SVC}.get_latest_retrospective")
    @patch(f"{_SVC}.db")
    def test_returns_empty_when_no_retrospectives(self, mock_db, mock_get_latest):
        from app.services.context_assembly import _build_retrospective_brief

        mock_db.db.projects.find_one.return_value = {"retrospectives": []}
        mock_get_latest.return_value = None

        result = _build_retrospective_brief("p1")
        assert result == ""

    @patch(f"{_SVC}.db")
    def test_returns_empty_when_project_not_found(self, mock_db):
        from app.services.context_assembly import _build_retrospective_brief

        mock_db.db.projects.find_one.return_value = None

        result = _build_retrospective_brief("p1")
        assert result == ""

    @patch(f"{_SVC}.db")
    def test_returns_empty_on_exception(self, mock_db):
        from app.services.context_assembly import _build_retrospective_brief

        mock_db.db.projects.find_one.side_effect = Exception("DB down")

        result = _build_retrospective_brief("p1")
        assert result == ""


class TestAssembleEvaluationContext:
    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_returns_all_sections(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "Low quality.", "score": 3.0, "dimension": "craft", "annotation": "Generic."},
            {"passage": "High quality.", "score": 9.0, "dimension": "craft", "annotation": "Fresh."},
        ]
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Drop 2 points for X.", "rule_type": "deduction",
             "dimension": "structure_tension", "penalty_points": 2.0},
        ]
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "John", "location": "London"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "The letter", "status": "open", "chapter_planted": 2,
             "intended_resolution": "reveal in ch 7"}
        ]

        ctx = assemble_evaluation_context(
            genres=["mystery"],
            project_id="p1",
            chapter_number=5,
            draft_text="John said he saw Rick at the party.",
        )

        assert "CALIBRATION EXAMPLES" in ctx
        assert "EDITORIAL RULES" in ctx
        assert "CONTINUITY BRIEF" in ctx
        assert "Drop 2 points" in ctx
        assert isinstance(ctx, str)

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_includes_low_and_high_scored_examples(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "Bad writing.", "score": 2.0, "dimension": "voice_originality", "annotation": "Cliched."},
            {"passage": "Good writing.", "score": 8.0, "dimension": "voice_originality", "annotation": "Fresh."},
        ]
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["literary fiction"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        assert "Bad writing" in ctx
        assert "Good writing" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_includes_deduction_rules_with_penalty(self, mock_mem, mock_cal):
        """Evaluation context should include deduction rules with penalty prefix."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Avoid info dumps.", "rule_type": "deduction",
             "dimension": "craft", "penalty_points": 3.0},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        assert "DEDUCTION (-3.0 pts)" in ctx
        assert "Avoid info dumps" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_includes_lookback_trigger_rules(self, mock_mem, mock_cal):
        """Evaluation context should include lookback trigger rules with prefix."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Verify timeline consistency.", "rule_type": "lookback_trigger",
             "dimension": "structure_tension"},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        assert "LOOKBACK:" in ctx
        assert "Verify timeline consistency" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_no_continuity_section_when_no_data(self, mock_mem, mock_cal):
        """When there are no entities or foreshadowing, omit CONTINUITY BRIEF entirely."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        assert "CONTINUITY BRIEF" not in ctx
        assert "Lookback instructions" not in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_lookback_instructions_only_with_continuity_data(self, mock_mem, mock_cal):
        """Lookback instructions should only appear when there IS entity/foreshadowing data."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Alice", "role": "detective", "project_id": "p1"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["mystery"], project_id="p1", chapter_number=3,
            draft_text="test",
        )

        assert "CONTINUITY BRIEF" in ctx
        assert "Lookback instructions" in ctx
        assert "UNVERIFIED CLAIM" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_foreshadowing_elements_in_continuity(self, mock_mem, mock_cal):
        """Continuity brief should include foreshadowing with chapter and resolution info."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "The mysterious key", "status": "open",
             "chapter_planted": 2, "intended_resolution": "opens the vault in ch 8"},
        ]

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=5,
            draft_text="test",
        )

        assert "CONTINUITY BRIEF" in ctx
        assert "mysterious key" in ctx
        assert "Ch.2" in ctx
        assert "opens the vault" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_evaluation_uses_full_range_no_score_filter(self, mock_mem, mock_cal):
        """Evaluation context should request full range examples (no score_min filter)."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        # No score_min filter — editor sees full range
        mock_cal.list_calibration_examples.assert_called_once_with(limit=25)

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_entity_fields_exclude_internal_keys(self, mock_mem, mock_cal):
        """Entity display should exclude _id, project_id, entity_name, updated_at from fields."""
        from app.services.context_assembly import assemble_evaluation_context

        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Bob", "role": "villain", "_id": "abc123",
             "project_id": "p1", "updated_at": "2026-01-01", "appearance": "tall"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = []

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="p1", chapter_number=1,
            draft_text="test",
        )

        assert "Bob" in ctx
        # Internal fields should not appear in entity description
        assert "abc123" not in ctx
        assert "appearance" in ctx


def _stub_mem(mock_mem):
    """Set all memory_service methods to safe defaults for context assembly tests."""
    mock_mem.get_entity_registry.return_value = []
    mock_mem.get_foreshadowing_registry.return_value = []


class TestContentTypeFiltering:
    """Test that content_type filters out prose-level rules for structural content."""

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_concept_excludes_craft_rules(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context
        _stub_mem(mock_mem)

        mock_cal.get_applicable_rules.return_value = [
            {"rule": "No thought verbs", "rule_type": "deduction",
             "dimension": "craft", "penalty_points": 2.0},
            {"rule": "Premature conflict resolution", "rule_type": "deduction",
             "dimension": "structure_tension", "penalty_points": 2.0},
        ]
        mock_cal.list_calibration_examples.return_value = []

        ctx = assemble_evaluation_context(
            genres=["thriller"], project_id="", chapter_number=0,
            draft_text="test", content_type="concept",
        )

        assert "Premature conflict resolution" in ctx
        assert "thought verbs" not in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_concept_excludes_voice_rules(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context
        _stub_mem(mock_mem)

        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Homogenized dialogue", "rule_type": "deduction",
             "dimension": "voice_originality", "penalty_points": 1.5},
            {"rule": "Passive protagonist", "rule_type": "deduction",
             "dimension": "character_agency", "penalty_points": 2.0},
        ]
        mock_cal.list_calibration_examples.return_value = []

        ctx = assemble_evaluation_context(
            genres=["thriller"], project_id="", chapter_number=0,
            draft_text="test", content_type="concept",
        )

        assert "Passive protagonist" in ctx
        assert "Homogenized dialogue" not in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_concept_excludes_craft_examples(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context
        _stub_mem(mock_mem)

        mock_cal.list_calibration_examples.return_value = [
            {"passage": "Craft example.", "score": 8.0, "dimension": "craft"},
            {"passage": "Structure example.", "score": 7.0, "dimension": "structure_tension"},
        ]
        mock_cal.get_applicable_rules.return_value = []

        ctx = assemble_evaluation_context(
            genres=["thriller"], project_id="", chapter_number=0,
            draft_text="test", content_type="concept",
        )

        assert "Structure example" in ctx
        assert "Craft example" not in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_prose_includes_all_dimensions(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context
        _stub_mem(mock_mem)

        mock_cal.get_applicable_rules.return_value = [
            {"rule": "No thought verbs", "rule_type": "deduction",
             "dimension": "craft", "penalty_points": 2.0},
            {"rule": "Premature conflict resolution", "rule_type": "deduction",
             "dimension": "structure_tension", "penalty_points": 2.0},
        ]
        mock_cal.list_calibration_examples.return_value = []

        ctx = assemble_evaluation_context(
            genres=["thriller"], project_id="", chapter_number=0,
            draft_text="test",  # default content_type="prose"
        )

        assert "thought verbs" in ctx
        assert "Premature conflict resolution" in ctx

    @patch(f"{_SVC}.calibration_service")
    @patch(f"{_SVC}.memory_service")
    def test_outline_same_filtering_as_concept(self, mock_mem, mock_cal):
        from app.services.context_assembly import assemble_evaluation_context
        _stub_mem(mock_mem)

        mock_cal.get_applicable_rules.return_value = [
            {"rule": "Decorative imagery", "rule_type": "deduction",
             "dimension": "voice_originality", "penalty_points": 1.0},
            {"rule": "Safe trope execution", "rule_type": "deduction",
             "dimension": "genre_promise", "penalty_points": 1.5},
        ]
        mock_cal.list_calibration_examples.return_value = []

        ctx = assemble_evaluation_context(
            genres=["fantasy"], project_id="", chapter_number=0,
            draft_text="test", content_type="outline",
        )

        assert "Safe trope execution" in ctx
        assert "Decorative imagery" not in ctx


class TestBuildContinuityBrief:
    """Test the internal _build_continuity_brief helper."""

    @patch(f"{_SVC}.memory_service")
    def test_empty_when_no_data(self, mock_mem):
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        result = _build_continuity_brief("p1", 1)
        assert result == ""

    @patch(f"{_SVC}.memory_service")
    def test_entities_only(self, mock_mem):
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Castle Blackwood", "type": "location", "project_id": "p1"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = []

        result = _build_continuity_brief("p1", 3)
        assert "CONTINUITY BRIEF" in result
        assert "Castle Blackwood" in result
        assert "Lookback instructions" in result

    @patch(f"{_SVC}.memory_service")
    def test_foreshadowing_only(self, mock_mem):
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "The broken sword", "status": "open",
             "chapter_planted": 1, "intended_resolution": "reforged in ch 10"},
        ]

        result = _build_continuity_brief("p1", 5)
        assert "CONTINUITY BRIEF" in result
        assert "broken sword" in result
        assert "Lookback instructions" in result

    @patch(f"{_SVC}.memory_service")
    def test_entity_registry_exception_handled(self, mock_mem):
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.side_effect = Exception("DB down")
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "The gem", "status": "open",
             "chapter_planted": 1, "intended_resolution": "powers the device"},
        ]

        # Should not raise; should still include foreshadowing data
        result = _build_continuity_brief("p1", 2)
        assert "The gem" in result

    @patch(f"{_SVC}.memory_service")
    def test_foreshadowing_exception_handled(self, mock_mem):
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Eve", "role": "spy", "project_id": "p1"}
        ]
        mock_mem.get_foreshadowing_registry.side_effect = Exception("DB down")

        # Should not raise; should still include entity data
        result = _build_continuity_brief("p1", 2)
        assert "Eve" in result

    @patch(f"{_SVC}.memory_service")
    def test_continuity_brief_from_registries(self, mock_mem):
        """The continuity brief is assembled from MongoDB registries."""
        from app.services.context_assembly import _build_continuity_brief

        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Marcus", "role": "knight", "project_id": "p1"}
        ]
        mock_mem.get_foreshadowing_registry.return_value = []

        result = _build_continuity_brief("p1", 2)

        assert "CONTINUITY BRIEF" in result
        assert "Marcus" in result
        mock_mem.get_entity_registry.assert_called_once_with("p1")


class TestAssembleDimensionContext:
    @patch(f"{_SVC}.memory_service")
    @patch(f"{_SVC}.calibration_service")
    def test_filters_examples_by_dimension(self, mock_cal, mock_mem):
        from app.services.context_assembly import assemble_dimension_context
        mock_cal.list_calibration_examples.return_value = [
            {"dimension": "craft", "score": 8.0, "passage": "Good craft.", "annotation": "precise"}
        ]
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        ctx = assemble_dimension_context(
            dimension="craft", genres=["thriller"], project_id="p1", chapter_number=1, draft_text="test",
        )
        # Examples sourced from MongoDB, filtered to the dimension
        mock_cal.list_calibration_examples.assert_called_once()

    @patch(f"{_SVC}.memory_service")
    @patch(f"{_SVC}.calibration_service")
    def test_filters_rules_by_dimension(self, mock_cal, mock_mem):
        from app.services.context_assembly import assemble_dimension_context
        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"dimension": "craft", "rule": "Show don't tell", "rule_type": "positive_guidance"},
            {"dimension": "structure_tension", "rule": "Scene must turn", "rule_type": "positive_guidance"},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        ctx = assemble_dimension_context(
            dimension="craft", genres=["thriller"], project_id="p1", chapter_number=1, draft_text="test",
        )
        assert "Show don't tell" in ctx
        assert "Scene must turn" not in ctx

    @patch(f"{_SVC}.memory_service")
    @patch(f"{_SVC}.calibration_service")
    def test_returns_empty_string_when_no_data(self, mock_cal, mock_mem):
        from app.services.context_assembly import assemble_dimension_context
        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = []
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        ctx = assemble_dimension_context(
            dimension="craft", genres=["thriller"], project_id="", chapter_number=0, draft_text="test",
        )
        assert ctx == ""

    @patch(f"{_SVC}.memory_service")
    @patch(f"{_SVC}.calibration_service")
    def test_includes_deduction_rules(self, mock_cal, mock_mem):
        from app.services.context_assembly import assemble_dimension_context
        mock_cal.list_calibration_examples.return_value = []
        mock_cal.get_applicable_rules.return_value = [
            {"dimension": "craft", "rule": "Drop 2 pts for telling", "rule_type": "deduction", "penalty_points": 2},
        ]
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        ctx = assemble_dimension_context(
            dimension="craft", genres=["thriller"], project_id="p1", chapter_number=1, draft_text="test",
        )
        assert "DEDUCTION" in ctx
        assert "Drop 2 pts" in ctx
