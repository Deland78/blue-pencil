"""Model routing settings (Phase 5, FDD §5, §2.10). MongoDB: model_routes.

One global settings doc (a single row keyed ``_id="__default__"``) holding
writer overrides for per-action model routing. Code defaults live in
``model_routing_service.DEFAULT_MODEL_ROUTES`` — a doc, not a per-project
thing, since model policy is a workshop-wide preference (FDD §2.10 "Studio
(global)").
"""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field


class ModelRouteEntry(BaseModel):
    model: str        # "opus" | "sonnet" | "haiku" (the get_provider alias, not a raw id)
    effort: str = "high"


class ModelRoutes(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default="__default__", alias="_id")
    # workflow -> override. Absent workflow ⇒ fall back to the code default.
    overrides: dict = Field(default_factory=dict)   # {"review.comments": {"model": "haiku", "effort": "high"}}
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
