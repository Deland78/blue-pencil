"""Shared streaming-delta emitter for job pipelines (GW3 Phase 2, Task 4).

Extracted from ``review_pipeline`` so every streaming surface (reviews and the
Table Read ``table.turn`` pipeline) coalesces provider token deltas the same way
before they hit the event log.

Each :meth:`BatchedDeltaEmitter.__call__` emit is a Mongo write; letting raw
token deltas through 1:1 would hammer the event log, so deltas are buffered to
~:data:`DELTA_BATCH_CHARS` chars before an ``emit("delta", ...)``.

The optional ``decoder`` is DUCK-TYPED (``Optional[Any]``): anything exposing a
``feed(chunk: str) -> str`` method (e.g. the review pipeline's letter-JSON
stream decoder). Typing it loosely keeps this module free of any decoder import,
so it stays a leaf dependency both pipelines can share.
"""
from __future__ import annotations

from typing import Any, List, Optional

DELTA_BATCH_CHARS = 80  # deltas coalesce to ~this size before an emit


class BatchedDeltaEmitter:
    """Coalesce streamed text into ~80-char chunks before emitting.

    Each emit is a Mongo write; letting raw token deltas through 1:1 would
    hammer the event log. When constructed with a ``decoder`` (anything with a
    ``feed(chunk) -> str`` method) the raw chunks are decoded first, so only
    clean prose is emitted. Call :meth:`flush` once the stream ends.

    Same-thread assumption: the SDK provider iterates ``text_stream``
    synchronously on the job's worker thread, so this class needs no locking —
    ``__call__`` and ``flush`` never race.
    """

    def __init__(self, ctx, threshold: int = DELTA_BATCH_CHARS,
                 decoder: Optional[Any] = None):
        self.ctx = ctx
        self.threshold = threshold
        self.decoder = decoder
        self._buf: List[str] = []
        self._size = 0

    def __call__(self, chunk: str) -> None:
        if self.decoder is not None:
            chunk = self.decoder.feed(chunk)
        if not chunk:
            return
        self._buf.append(chunk)
        self._size += len(chunk)
        if self._size >= self.threshold:
            self.flush()

    def flush(self) -> None:
        if self._buf:
            self.ctx.emit("delta", {"text": "".join(self._buf)})
            self._buf = []
            self._size = 0
