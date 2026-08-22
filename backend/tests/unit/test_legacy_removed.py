"""Phase-6 legacy-removal guard (GW3 P6 B6, DM5/DM6).

Pins that the retired GW2 backend surface stays GONE: the legacy generation
stack + JWT modules no longer import, and their routes 404. A direct, honest
regression signal — if any of these ever come back (a stray re-add or a revert),
this suite goes red rather than silently re-mounting a retired surface.
"""
import importlib

import pytest

# Modules deleted in Phase-6 B3 (generation stack) + B4 (rubrics) + B5 (JWT).
DELETED_MODULES = [
    "app.routers.agents",
    "app.services.generation_service",
    "app.agents.orchestrator",
    "app.agents.mock_data",
    "app.services.concept_validator",
    "app.services.concept_diff",
    "app.services.approval_service",
    "app.services.content_service",
    "app.config.rubrics",
    "app.core.auth",
    "app.core.security",
    # Retired in the OSS-prep dead-code slice (2026-08-04): expand-a-beat.
    "app.services.story_expand",
]


@pytest.mark.parametrize("mod", DELETED_MODULES)
def test_deleted_module_no_longer_importable(mod):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(mod)


# Routes removed in B3 (agents + legacy projects endpoints) + B5 (JWT). Each is a
# path with no surviving handler, so an unmatched-route 404 is the honest signal.
# (Paths chosen to NOT collide with a surviving keeper route.)
REMOVED_ROUTES = [
    ("post", "/auth/token"),
    ("post", "/auth/register"),
    ("post", "/auth/refresh"),
    ("post", "/agents/generate-concept"),
    ("get", "/projects/anyid/memory/stats"),
]


@pytest.mark.parametrize("method,path", REMOVED_ROUTES)
def test_removed_route_404(test_client, method, path):
    # Only POST carries a body; TestClient.get() rejects a `json=` kwarg.
    kwargs = {"json": {}} if method == "post" else {}
    resp = getattr(test_client, method)(path, **kwargs)
    assert resp.status_code == 404, f"{method} {path} -> {resp.status_code}"


# Routes retired in the OSS-prep dead-code slice (expand-a-beat). These are
# project-scoped, so an HTTP probe 404s via the project dependency whether or not
# the route exists — assert against the app's route table directly instead.
RETIRED_ROUTE_TEMPLATES = [
    "/projects/{project_id}/story/beats/{beat_id}/expand",
    "/projects/{project_id}/story/expansions/{job_id}/revert",
]


@pytest.mark.parametrize("template", RETIRED_ROUTE_TEMPLATES)
def test_retired_route_not_registered(template):
    from app.main import app

    registered = {getattr(r, "path", None) for r in app.routes}
    assert template not in registered, f"route still registered: {template}"
