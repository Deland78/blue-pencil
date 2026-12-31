"""Cooperative cancellation for background jobs.

A leaf module: ``job_service`` owns the flag, the AI provider checks it, and
neither imports the other. The flag lives in a context variable bound to the
job's worker thread, so code running outside a job never sees one.
"""
from __future__ import annotations

import threading
from contextvars import ContextVar
from typing import Optional


class JobCanceled(BaseException):
    """The writer canceled the running job.

    Derives from ``BaseException`` on purpose: the pipelines treat enrichment
    failures as non-fatal with ``except Exception``, and a cancel must stop the
    job rather than be logged there and skipped over.
    """


_current: ContextVar[Optional[threading.Event]] = ContextVar(
    "job_cancel_flag", default=None)


def bind(flag: threading.Event) -> None:
    """Make ``flag`` the cancel flag for the current worker thread."""
    _current.set(flag)


def in_job() -> bool:
    """Whether this thread is running a job that can be canceled."""
    return _current.get() is not None


def raise_if_canceled() -> None:
    flag = _current.get()
    if flag is not None and flag.is_set():
        raise JobCanceled()
