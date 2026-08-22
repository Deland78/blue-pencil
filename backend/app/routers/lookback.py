"""REST endpoints for the lookback learning loop — miss tracking."""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.core.database import db
from app.models.lookback_miss import LookbackMissCreate, MissCategory
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.error_handling import handle_endpoint_errors
from app.services.lookback_service import (
    get_misses,
    record_miss,
)

logger = logging.getLogger(__name__)


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


@router.post("/misses", status_code=201)
@handle_endpoint_errors("record_lookback_miss")
def create_miss(
    data: LookbackMissCreate,
    current_user: User = Depends(get_current_user),
):
    return record_miss(data)


@router.get("/misses")
@handle_endpoint_errors("list_lookback_misses")
def list_misses(
    project_id: Optional[str] = None,
    reflected: Optional[bool] = None,
    category: Optional[MissCategory] = None,
    limit: int = Query(default=100, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
):
    return get_misses(
        project_id=project_id,
        reflected=reflected,
        category=category,
        limit=limit,
        offset=offset,
    )
