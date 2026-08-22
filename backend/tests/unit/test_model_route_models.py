"""Unit tests for backend/app/models/model_route.py (Phase 5, task V0).

A single global settings doc (``_id="__default__"``) holds writer overrides
for per-action model routing; code defaults live in
``model_routing_service.DEFAULT_MODEL_ROUTES`` (a later task).
"""
from datetime import datetime

from app.models.model_route import ModelRouteEntry, ModelRoutes


def test_model_routes_roundtrip_overrides():
    routes = ModelRoutes(
        overrides={
            "review.comments": ModelRouteEntry(model="haiku", effort="high").model_dump(),
        }
    )
    dumped = routes.model_dump(by_alias=True)

    assert dumped["_id"] == "__default__"
    assert "id" not in dumped

    restored = ModelRoutes(**dumped)
    assert restored.id == "__default__"
    assert restored.overrides == {
        "review.comments": {"model": "haiku", "effort": "high"}
    }


def test_model_routes_default_id_and_empty_overrides():
    routes = ModelRoutes()

    assert routes.id == "__default__"
    assert routes.overrides == {}
    assert isinstance(routes.updated_at, datetime)
    assert routes.updated_at.tzinfo is not None


def test_model_routes_mutable_default_not_shared():
    a = ModelRoutes()
    b = ModelRoutes()

    a.overrides["review.letter"] = {"model": "sonnet", "effort": "high"}
    assert b.overrides == {}


def test_model_route_entry_defaults_effort_high():
    entry = ModelRouteEntry(model="opus")

    assert entry.model == "opus"
    assert entry.effort == "high"
