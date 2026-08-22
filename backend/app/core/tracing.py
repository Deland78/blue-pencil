import json
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from uuid import uuid4

from app.core.config import settings
from app.core.logging_config import get_logger, request_id_var
from app.core.logging_config import user_id_var

logger = get_logger(__name__)

trace_id_var: ContextVar[Optional[str]] = ContextVar("trace_id", default=None)
_trace_buffer_var: ContextVar[Optional[list[dict]]] = ContextVar("trace_buffer", default=None)
_trace_meta_var: ContextVar[Optional[dict]] = ContextVar("trace_meta", default=None)


@dataclass(frozen=True)
class TraceOptions:
    max_field_chars: int
    redact_keys: tuple[str, ...] = (
        "authorization",
        "cookie",
        "set-cookie",
        "password",
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _enabled() -> bool:
    return bool(getattr(settings, "TRACING_ENABLED", False))


def _options() -> TraceOptions:
    max_field_chars = int(getattr(settings, "TRACE_MAX_FIELD_CHARS", 20000))
    if max_field_chars < 0:
        max_field_chars = 0
    return TraceOptions(max_field_chars=max_field_chars)


def _truncate(value: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 12)] + "...(truncated)"


def _sanitize(value: Any, *, options: TraceOptions) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, str):
        return _truncate(value, options.max_field_chars)

    if isinstance(value, dict):
        sanitized: Dict[str, Any] = {}
        for key, nested in value.items():
            key_str = str(key)
            if key_str.lower() in options.redact_keys:
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = _sanitize(nested, options=options)
        return sanitized

    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item, options=options) for item in value]

    return _truncate(str(value), options.max_field_chars)


def start_trace(
    *,
    trace_id: Optional[str] = None,
    method: str,
    path: str,
    query_params: Optional[Dict[str, str]] = None,
    client: Optional[str] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    if not _enabled():
        return None

    trace_id = trace_id or uuid4().hex
    trace_id_var.set(trace_id)
    request_id_var.set(trace_id)
    _trace_buffer_var.set([])
    _trace_meta_var.set(
        {
            "trace_id": trace_id,
            "started_at": _utc_now_iso(),
            "request": {
                "method": method,
                "path": path,
                "query": query_params or {},
                "client": client,
                "headers": headers or {},
            },
        }
    )
    return trace_id


def add_event(name: str, payload: Optional[Dict[str, Any]] = None) -> None:
    if not _enabled():
        return

    buffer = _trace_buffer_var.get()
    if buffer is None:
        return

    options = _options()
    buffer.append(
        {
            "ts": _utc_now_iso(),
            "name": name,
            "payload": _sanitize(payload or {}, options=options),
        }
    )


def finish_trace(*, status_code: Optional[int] = None, error: Optional[str] = None) -> None:
    if not _enabled():
        return

    meta = _trace_meta_var.get()
    buffer = _trace_buffer_var.get()
    trace_id = trace_id_var.get()
    if not meta or buffer is None or not trace_id:
        return

    meta["ended_at"] = _utc_now_iso()
    meta["status_code"] = status_code
    user_id = user_id_var.get()
    if user_id:
        meta["user_id"] = user_id
    if error:
        meta["error"] = error
    meta["events"] = buffer

    trace_dir = Path(getattr(settings, "TRACE_DIR", "traces"))
    try:
        trace_dir.mkdir(parents=True, exist_ok=True)
        trace_path = trace_dir / f"{trace_id}.json"
        trace_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("Failed writing trace file", extra={"extra_data": {"error": str(e)}})
    finally:
        _trace_meta_var.set(None)
        _trace_buffer_var.set(None)
        trace_id_var.set(None)
        request_id_var.set(None)


def iter_trace_files(trace_dir: Optional[str] = None) -> Iterable[Path]:
    base = Path(trace_dir or getattr(settings, "TRACE_DIR", "traces"))
    if not base.exists():
        return []
    return sorted(base.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
