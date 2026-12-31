import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import db
from app.core.logging_config import setup_logging
from app.core.logging_config import request_id_var
from app.core.logging_config import user_id_var
from app.core.tracing import add_event, finish_trace, start_trace
from app.routers import auth, calibration, canon, documents, jobs, lookback, projects, reviews, story, studio, table, voice
from app.services import job_service, provider_factory, review_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    setup_logging(log_level="INFO", use_json=True)

    db.connect()
    # Reap orphaned job rows left non-terminal by a previous run: their daemon
    # worker threads never survive a restart, so any queued/running row at boot
    # is a ghost. Best-effort — a reaper failure must NEVER block startup.
    try:
        reaped = job_service.reap_orphaned_jobs()
        if reaped:
            logger.info("Reaped %d orphaned job row(s) at boot", reaped)
        # Reviews ride the same daemon-thread model, so a restart orphans any
        # "running" review row too — heal them in the SAME best-effort block so a
        # reaper failure still never blocks boot.
        reaped_reviews = review_service.reap_orphaned_reviews()
        if reaped_reviews:
            logger.info("Reaped %d orphaned review row(s) at boot", reaped_reviews)
    except Exception:
        logger.warning("Orphaned reaper failed at boot (non-fatal)", exc_info=True)
    threading.Thread(target=provider_factory.warm_up, daemon=True).start()
    yield
    # Shutdown
    db.close()

app = FastAPI(
    title="Fiction Writer Multi-Agent App",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    import time
    from uuid import uuid4

    request_id = request.headers.get("X-Request-Id") or uuid4().hex
    request_id_var.set(request_id)

    trace_id = start_trace(
        trace_id=request_id,
        method=request.method,
        path=request.url.path,
        query_params=dict(request.query_params),
        client=str(request.client) if request.client else None,
        headers={"user-agent": request.headers.get("user-agent", "")},
    )

    start_time = time.time()
    status_code = None
    error = None
    try:
        add_event("http.request", {"request_id": request_id})
        response = await call_next(request)
        duration_ms = int((time.time() - start_time) * 1000)
        status_code = response.status_code
        add_event("http.response", {"status_code": response.status_code, "duration_ms": duration_ms})
        response.headers["X-Request-Id"] = request_id

        return response
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        error = str(e)
        status_code = 500
        add_event("http.exception", {"duration_ms": duration_ms, "error": error})
        raise
    finally:
        if trace_id:
            finish_trace(status_code=status_code, error=error)
        request_id_var.set(None)
        user_id_var.set(None)

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(projects.router, prefix="/projects", tags=["projects"])
app.include_router(calibration.router, prefix="/calibration", tags=["calibration"])
app.include_router(lookback.router, prefix="/lookback", tags=["lookback"])
app.include_router(jobs.router, prefix="/jobs", tags=["jobs"])
app.include_router(
    documents.router,
    prefix="/projects/{project_id}/manuscript",
    tags=["documents"],
)
app.include_router(
    documents.versions_router,
    prefix="/projects/{project_id}/docs/{kind}",
    tags=["doc-versions"],
)
app.include_router(
    documents.sync_router,
    prefix="/documents",
    tags=["documents-sync"],
)
app.include_router(
    reviews.router,
    prefix="/projects/{project_id}/reviews",
    tags=["reviews"],
)
app.include_router(reviews.rules_router, prefix="/rules", tags=["rules"])
app.include_router(
    canon.router,
    prefix="/projects/{project_id}/canon",
    tags=["canon"],
)
app.include_router(
    story.router,
    prefix="/projects/{project_id}/story",
    tags=["story"],
)
app.include_router(
    voice.router,
    prefix="/projects/{project_id}/voice",
    tags=["voice"],
)
app.include_router(
    table.router,
    prefix="/projects/{project_id}/table",
    tags=["table"],
)
app.include_router(studio.router, prefix="/studio", tags=["studio"])

@app.get("/health")
def health_check():
    # Attempt reconnect if disconnected
    if not db.client:
        db._connect_mongo()
    mongo_status = "connected" if db.client else "disconnected"
    return {
        "status": "ok",
        "app_name": settings.PROJECT_NAME,
        "database": {
            "mongo": mongo_status,
        }
    }

@app.get("/ping_debug")
def ping_debug():
    return {"message": "pong"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True, reload_dirs=["app"])
