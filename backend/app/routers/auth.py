from fastapi import APIRouter, Depends

from app.core.database import db
from app.models.user import User
from app.core.config import settings
from app.core.logging_config import user_id_var


def _require_db():
    db.ensure_connected()

router = APIRouter(dependencies=[Depends(_require_db)])


def _get_or_create_local_user() -> dict:
    """Find-or-create the implicit single local user (Phase 0 local mode)."""
    user = db.db.users.find_one({"username": settings.LOCAL_USERNAME})
    if user is None:
        result = db.db.users.insert_one({
            "username": settings.LOCAL_USERNAME,
            "email": "local@ghostwriter.app",
            "hashed_password": "",  # no password login for the local profile
            "is_active": True,
        })
        user = db.db.users.find_one({"_id": result.inserted_id})
    return user


def get_current_user() -> User:
    """The implicit single local user — LOCAL_MODE is the only mode now (GW3 P6 B5)."""
    user = _get_or_create_local_user()
    user_id_var.set(str(user["_id"]))
    return User(id=str(user["_id"]), **user)
