"""Provider-turn error — a shared leaf module.

A provider ``chat`` that returns an error response mid-turn raises
:class:`ProviderTurnError` so the caller can persist + record the failure and
re-raise. It lives in its own dependency-free leaf module so any pipeline can
depend on it without import cycles.
"""
from __future__ import annotations


class ProviderTurnError(RuntimeError):
    """A provider ``chat`` returned an error response mid-turn. Raised so the
    caller's failure handler can persist + record the failure and re-raise."""
