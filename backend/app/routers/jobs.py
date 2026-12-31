"""Jobs router (Phase 0): job status, SSE event streams, and a dev streaming
test endpoint that proves token deltas flow incrementally over SSE
(roadmap Phase 0 done-criterion 5)."""

from __future__ import annotations

import json
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.core.config import settings
from app.core.database import db
from app.services import job_service

router = APIRouter()

# A quiet stream still writes this often. Without it a closed tab goes unnoticed
# (and holds a worker thread) until the model says something.
_KEEPALIVE_SECS = 15.0


def _require_db():
    db.ensure_connected()


def _sse(seq: Optional[int], kind: str, data: dict) -> str:
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get("/dev/stream-test")
def dev_stream_test():
    """Stream token deltas over SSE.

    Uses the real SDK provider when an Anthropic credential is configured;
    otherwise falls back to a synthetic word stream so the transport itself
    is verifiable without spending money.
    """
    from app.services.provider_factory import _sdk_credentials_available

    def synthetic():
        text = ("The diagnostic returned clean. Ren closed the terminal, "
                "counted to thirty, and ran it again.").split(" ")
        for word in text:
            yield _sse(None, "delta", {"text": word + " "})
            time.sleep(0.05)
        yield _sse(None, "done", {"note": "stream-complete (synthetic — no API key configured)"})

    def real():
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        import queue as _queue
        q: _queue.Queue = _queue.Queue()
        import threading

        def run():
            provider = AnthropicSdkProvider(model="haiku", effort="low", timeout=60)
            resp = provider.chat(
                "Write one vivid sentence about a lighthouse in a storm.",
                workflow="dev.stream_test",
                on_delta=lambda chunk: q.put(("delta", chunk)),
            )
            q.put(("error", resp.content) if resp.is_error else ("done", None))

        threading.Thread(target=run, daemon=True).start()
        streamed_any = False
        while True:
            kind, chunk = q.get(timeout=90)
            if kind == "done":
                yield _sse(None, "done", {"note": "stream-complete (live SDK)"})
                return
            if kind == "error":
                # Key present but the call failed (no credits, network, ...):
                # fall back to the synthetic stream so the transport is still
                # verifiable, and say why.
                if not streamed_any:
                    yield _sse(None, "notice", {"note": f"live SDK call failed, using synthetic stream: {chunk[:200]}"})
                    yield from synthetic()
                else:
                    yield _sse(None, "done", {"note": f"stream-complete (live SDK errored mid-stream: {chunk[:200]})"})
                return
            streamed_any = True
            yield _sse(None, "delta", {"text": chunk})

    generator = real() if _sdk_credentials_available() else synthetic()
    return StreamingResponse(generator, media_type="text/event-stream")


@router.get("/{job_id}")
def get_job(job_id: str, _=Depends(_require_db)):
    job = job_service.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job["id"] = job.pop("_id")
    return job


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, _=Depends(_require_db)):
    """Ask a running job to stop. A job already finished is returned unchanged."""
    job = job_service.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job["id"] = job.pop("_id")
    return job


@router.get("")
def list_jobs(
    project_id: Optional[str] = None,
    job_type: Optional[str] = Query(None, alias="type"),
    status: Optional[str] = None,
    limit: int = 50,
    _=Depends(_require_db),
):
    jobs = job_service.list_jobs(
        project_id=project_id, job_type=job_type, status=status, limit=limit,
    )
    for j in jobs:
        j["id"] = j.pop("_id")
    return jobs


@router.get("/{job_id}/events")
def job_events(job_id: str, last_event_id: int = -1, _=Depends(_require_db)):
    """SSE stream: replays persisted events (after ``last_event_id``), then
    tails live events until the job reaches a terminal state."""
    if job_service.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")

    # Wakes on each new event; the poll interval only bounds a missed wake-up.
    poll = settings.JOB_EVENT_POLL_SECS

    def generate():
        cursor = last_event_id
        last_write = time.monotonic()
        while True:
            seen = job_service.event_count()
            events = job_service.get_events(job_id, after_seq=cursor)
            for event in events:
                cursor = event["seq"]
                last_write = time.monotonic()
                yield _sse(event["seq"], event["kind"], {**event["data"], "kind": event["kind"]})
            job = job_service.get_job(job_id)
            if job is None or job["status"] in job_service.TERMINAL_STATES:
                # flush any events written between the fetch and this check
                for event in job_service.get_events(job_id, after_seq=cursor):
                    cursor = event["seq"]
                    yield _sse(event["seq"], event["kind"], {**event["data"], "kind": event["kind"]})
                return
            if time.monotonic() - last_write >= _KEEPALIVE_SECS:
                last_write = time.monotonic()
                yield ": keepalive\n\n"  # an SSE comment; EventSource ignores it
            job_service.wait_for_event(seen, poll)

    return StreamingResponse(generate(), media_type="text/event-stream")
