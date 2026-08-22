"""Tests for ChapterContract Pydantic models."""
from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.models.chapter_contract import (
    ChapterContract,
    EmotionalBeat,
    ForeshadowingSeed,
    NarrativeFunction,
    PlotThread,
)


# ---------------------------------------------------------------------------
# Fixtures — reusable valid data
# ---------------------------------------------------------------------------

def _valid_emotional_beat(**overrides) -> dict:
    base = {"description": "Elena realizes she cannot trust her mentor", "character": "Elena", "intensity": "high"}
    base.update(overrides)
    return base


def _valid_plot_thread(**overrides) -> dict:
    base = {"thread_name": "The Missing Artifact", "advancement": "Elena discovers a clue in the library", "status": "advance"}
    base.update(overrides)
    return base


def _valid_foreshadowing_seed(**overrides) -> dict:
    base = {"element": "The cracked mirror in the hallway", "payoff_hint": "Mirrors shatter during the climax battle", "subtlety": "embedded"}
    base.update(overrides)
    return base


def _valid_narrative_function(**overrides) -> dict:
    base = {"role": "rising_action", "arc_position": "Act 2A — complications deepen", "chapter_promise": "Elena's alliance with Ren is tested by mutual secrets"}
    base.update(overrides)
    return base


def _valid_contract(**overrides) -> dict:
    base = {
        "chapter_number": 5,
        "emotional_beats": [_valid_emotional_beat()],
        "plot_threads": [_valid_plot_thread()],
        "foreshadowing_seeds": [_valid_foreshadowing_seed()],
        "narrative_function": _valid_narrative_function(),
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# EmotionalBeat
# ---------------------------------------------------------------------------

class TestEmotionalBeat:
    def test_valid_construction(self):
        beat = EmotionalBeat(**_valid_emotional_beat())
        assert beat.description == "Elena realizes she cannot trust her mentor"
        assert beat.character == "Elena"
        assert beat.intensity == "high"

    def test_optional_character_defaults_none(self):
        beat = EmotionalBeat(description="A moment of dread", intensity="low")
        assert beat.character is None

    def test_all_intensity_values(self):
        for intensity in ("low", "medium", "high"):
            beat = EmotionalBeat(description="test", intensity=intensity)
            assert beat.intensity == intensity

    def test_invalid_intensity_rejected(self):
        with pytest.raises(ValidationError, match="intensity"):
            EmotionalBeat(description="test", intensity="extreme")

    def test_round_trip_serialization(self):
        beat = EmotionalBeat(**_valid_emotional_beat())
        data = json.loads(beat.model_dump_json())
        reconstructed = EmotionalBeat(**data)
        assert reconstructed == beat


# ---------------------------------------------------------------------------
# PlotThread
# ---------------------------------------------------------------------------

class TestPlotThread:
    def test_valid_construction(self):
        pt = PlotThread(**_valid_plot_thread())
        assert pt.thread_name == "The Missing Artifact"
        assert pt.status == "advance"

    def test_all_status_values(self):
        for status in ("advance", "complicate", "resolve", "introduce"):
            pt = PlotThread(thread_name="t", advancement="a", status=status)
            assert pt.status == status

    def test_invalid_status_rejected(self):
        with pytest.raises(ValidationError, match="status"):
            PlotThread(thread_name="t", advancement="a", status="abandon")

    def test_round_trip_serialization(self):
        pt = PlotThread(**_valid_plot_thread())
        data = json.loads(pt.model_dump_json())
        reconstructed = PlotThread(**data)
        assert reconstructed == pt


# ---------------------------------------------------------------------------
# ForeshadowingSeed
# ---------------------------------------------------------------------------

class TestForeshadowingSeed:
    def test_valid_construction(self):
        fs = ForeshadowingSeed(**_valid_foreshadowing_seed())
        assert fs.element == "The cracked mirror in the hallway"
        assert fs.subtlety == "embedded"

    def test_all_subtlety_values(self):
        for subtlety in ("overt", "embedded", "thematic"):
            fs = ForeshadowingSeed(element="e", payoff_hint="p", subtlety=subtlety)
            assert fs.subtlety == subtlety

    def test_invalid_subtlety_rejected(self):
        with pytest.raises(ValidationError, match="subtlety"):
            ForeshadowingSeed(element="e", payoff_hint="p", subtlety="hidden")

    def test_round_trip_serialization(self):
        fs = ForeshadowingSeed(**_valid_foreshadowing_seed())
        data = json.loads(fs.model_dump_json())
        reconstructed = ForeshadowingSeed(**data)
        assert reconstructed == fs


# ---------------------------------------------------------------------------
# NarrativeFunction
# ---------------------------------------------------------------------------

class TestNarrativeFunction:
    def test_valid_construction(self):
        nf = NarrativeFunction(**_valid_narrative_function())
        assert nf.role == "rising_action"
        assert "Act 2A" in nf.arc_position

    def test_all_role_values(self):
        roles = ("setup", "rising_action", "midpoint", "escalation", "crisis", "climax", "falling_action", "resolution")
        for role in roles:
            nf = NarrativeFunction(role=role, arc_position="pos", chapter_promise="promise")
            assert nf.role == role

    def test_invalid_role_rejected(self):
        with pytest.raises(ValidationError, match="role"):
            NarrativeFunction(role="filler", arc_position="pos", chapter_promise="promise")

    def test_round_trip_serialization(self):
        nf = NarrativeFunction(**_valid_narrative_function())
        data = json.loads(nf.model_dump_json())
        reconstructed = NarrativeFunction(**data)
        assert reconstructed == nf


# ---------------------------------------------------------------------------
# ChapterContract
# ---------------------------------------------------------------------------

class TestChapterContract:
    def test_valid_construction(self):
        contract = ChapterContract(**_valid_contract())
        assert contract.chapter_number == 5
        assert len(contract.emotional_beats) == 1
        assert len(contract.plot_threads) == 1
        assert len(contract.foreshadowing_seeds) == 1
        assert contract.narrative_function.role == "rising_action"

    def test_multiple_items(self):
        data = _valid_contract(
            emotional_beats=[
                _valid_emotional_beat(description="beat 1", intensity="low"),
                _valid_emotional_beat(description="beat 2", intensity="high"),
            ],
            plot_threads=[
                _valid_plot_thread(thread_name="Thread A"),
                _valid_plot_thread(thread_name="Thread B", status="complicate"),
            ],
            foreshadowing_seeds=[
                _valid_foreshadowing_seed(element="seed 1"),
                _valid_foreshadowing_seed(element="seed 2", subtlety="thematic"),
            ],
        )
        contract = ChapterContract(**data)
        assert len(contract.emotional_beats) == 2
        assert len(contract.plot_threads) == 2
        assert len(contract.foreshadowing_seeds) == 2

    def test_empty_lists_valid(self):
        data = _valid_contract(emotional_beats=[], plot_threads=[], foreshadowing_seeds=[])
        contract = ChapterContract(**data)
        assert contract.emotional_beats == []

    def test_missing_required_field_rejected(self):
        data = _valid_contract()
        del data["narrative_function"]
        with pytest.raises(ValidationError, match="narrative_function"):
            ChapterContract(**data)

    def test_round_trip_serialization(self):
        contract = ChapterContract(**_valid_contract())
        dumped = contract.model_dump()
        reconstructed = ChapterContract(**dumped)
        assert reconstructed == contract

    def test_json_round_trip(self):
        contract = ChapterContract(**_valid_contract())
        json_str = contract.model_dump_json()
        data = json.loads(json_str)
        reconstructed = ChapterContract(**data)
        assert reconstructed == contract

    def test_model_dump_returns_dict(self):
        contract = ChapterContract(**_valid_contract())
        dumped = contract.model_dump()
        assert isinstance(dumped, dict)
        assert isinstance(dumped["emotional_beats"], list)
        assert isinstance(dumped["narrative_function"], dict)
