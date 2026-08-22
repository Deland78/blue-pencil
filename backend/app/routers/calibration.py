"""REST endpoints for calibration examples and editorial rules CRUD."""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.database import db
from app.models.calibration import (
    CalibrationExampleCreate,
    CalibrationExampleUpdate,
    EditorialRuleCreate,
    EditorialRuleUpdate,
    EvalDimension,
    ScopeLevel,
    SourceType,
)
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.calibration_service import (
    create_calibration_example,
    delete_calibration_example,
    get_calibration_example,
    list_calibration_examples,
    update_calibration_example,
    create_editorial_rule,
    delete_editorial_rule,
    get_editorial_rule,
    list_editorial_rules,
    update_editorial_rule,
)
from app.services.error_handling import handle_endpoint_errors

logger = logging.getLogger(__name__)


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


# --- Calibration Examples ---


@router.post("/examples", status_code=201)
@handle_endpoint_errors("create_calibration_example")
def create_example(
    data: CalibrationExampleCreate,
    current_user: User = Depends(get_current_user),
):
    return create_calibration_example(data)


@router.get("/examples")
@handle_endpoint_errors("list_calibration_examples")
def list_examples(
    dimension: Optional[EvalDimension] = None,
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    source_type: Optional[SourceType] = None,
    genre: Optional[str] = None,
    project_id: Optional[str] = None,
    limit: int = Query(default=100, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
):
    return list_calibration_examples(
        dimension=dimension,
        score_min=score_min,
        score_max=score_max,
        source_type=source_type,
        genre=genre,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )


@router.get("/examples/{example_id}")
@handle_endpoint_errors("get_calibration_example")
def get_example(
    example_id: str,
    current_user: User = Depends(get_current_user),
):
    doc = get_calibration_example(example_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Example not found")
    return doc


@router.patch("/examples/{example_id}")
@handle_endpoint_errors("update_calibration_example")
def update_example(
    example_id: str,
    data: CalibrationExampleUpdate,
    current_user: User = Depends(get_current_user),
):
    doc = update_calibration_example(example_id, data)
    if not doc:
        raise HTTPException(status_code=404, detail="Example not found")
    return doc


@router.delete("/examples/{example_id}", status_code=204)
@handle_endpoint_errors("delete_calibration_example")
def delete_example(
    example_id: str,
    current_user: User = Depends(get_current_user),
):
    if not delete_calibration_example(example_id):
        raise HTTPException(status_code=404, detail="Example not found")


# --- Editorial Rules ---


@router.post("/rules", status_code=201)
@handle_endpoint_errors("create_editorial_rule")
def create_rule(
    data: EditorialRuleCreate,
    current_user: User = Depends(get_current_user),
):
    return create_editorial_rule(data)


@router.get("/rules")
@handle_endpoint_errors("list_editorial_rules")
def list_rules(
    scope_level: Optional[ScopeLevel] = None,
    dimension: Optional[EvalDimension] = None,
    genre: Optional[str] = None,
    project_id: Optional[str] = None,
    chapter_number: Optional[int] = None,
    active_only: bool = True,
    limit: int = Query(default=200, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
):
    return list_editorial_rules(
        scope_level=scope_level,
        dimension=dimension,
        genre=genre,
        project_id=project_id,
        chapter_number=chapter_number,
        active_only=active_only,
        limit=limit,
        offset=offset,
    )


@router.get("/rules/{rule_id}")
@handle_endpoint_errors("get_editorial_rule")
def get_rule(
    rule_id: str,
    current_user: User = Depends(get_current_user),
):
    doc = get_editorial_rule(rule_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Rule not found")
    return doc


@router.patch("/rules/{rule_id}")
@handle_endpoint_errors("update_editorial_rule")
def update_rule(
    rule_id: str,
    data: EditorialRuleUpdate,
    current_user: User = Depends(get_current_user),
):
    doc = update_editorial_rule(rule_id, data)
    if not doc:
        raise HTTPException(status_code=404, detail="Rule not found")
    return doc


@router.delete("/rules/{rule_id}", status_code=204)
@handle_endpoint_errors("delete_editorial_rule")
def delete_rule(
    rule_id: str,
    current_user: User = Depends(get_current_user),
):
    if not delete_editorial_rule(rule_id):
        raise HTTPException(status_code=404, detail="Rule not found")
