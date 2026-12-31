"""Plain-words progress for multi-step jobs, shown in the Job Tray."""
from __future__ import annotations

from app.services import ledger


def emit_progress(ctx, step: int, total: int, doing: str) -> None:
    """Announce that step ``step`` of ``total`` is starting.

    The label carries what the job has spent once at least one call has finished;
    an unknown cost is left out rather than shown as $0.
    """
    parts = [doing, f"step {step} of {total}"]
    spent = ledger.job_cost(ctx.job_id)
    if spent:
        parts.append(f"${spent:.2f} so far" if spent >= 0.01 else "under $0.01 so far")
    ctx.emit("progress", {"label": " · ".join(parts), "step": step, "total": total})
