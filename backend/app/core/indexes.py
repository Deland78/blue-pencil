"""Every MongoDB index the app relies on, as data.

Index creation is idempotent and best-effort: one failure is logged and never
stops the others or the connection. Entries marked ``integrity`` enforce a
uniqueness rule the services depend on, so their failure is logged as an error.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, NamedTuple, Tuple

logger = logging.getLogger(__name__)

ASC, DESC = 1, -1


class Index(NamedTuple):
    collection: str
    keys: List[Tuple[str, int]]
    options: Dict[str, Any] = {}
    integrity: bool = False


# At most one active exclusive job per (project, type). The partial unique index
# is the only atomic guard against a double-submitted job: check-then-insert
# leaves a window between the two steps.
ACTIVE_JOB_INDEX = Index(
    "jobs", [("project_id", ASC), ("type", ASC)],
    {"unique": True, "partialFilterExpression": {"active": True},
     "name": "one_active_job_per_project_type"},
    integrity=True)

INDEXES: List[Index] = [
    Index("projects", [("owner_id", ASC)]),
    Index("users", [("email", ASC)], {"unique": True}),
    Index("users", [("username", ASC)], {"unique": True}),
    # Calibration
    Index("calibration_examples", [("dimension", ASC), ("score", ASC), ("genre", ASC)]),
    Index("calibration_examples", [("provenance.project_id", ASC)]),
    Index("calibration_examples", [("provenance.source_type", ASC)]),
    Index("editorial_rules", [("scope.level", ASC), ("dimension", ASC), ("active", ASC)]),
    Index("editorial_rules", [("scope.genre", ASC)]),
    Index("editorial_rules", [("scope.project_id", ASC), ("scope.chapter_number", ASC)]),
    # Documents. Unique version numbers back document_service._next_number.
    Index("documents", [("project_id", ASC), ("kind", ASC)], {"unique": True}, True),
    Index("doc_versions", [("document_id", ASC), ("number", ASC)], {"unique": True}, True),
    Index("doc_versions", [("project_id", ASC), ("created_at", ASC)]),
    # Reviews
    Index("reviews", [("project_id", ASC), ("created_at", ASC)]),
    Index("review_issues", [("review_id", ASC), ("state", ASC)]),
    Index("review_issues", [("project_id", ASC), ("state", ASC)]),
    # Canon facts are keyed by the model's "id" field, not Mongo's _id
    Index("canon_facts", [("id", ASC)], {"unique": True}, True),
    Index("canon_facts", [("project_id", ASC), ("status", ASC)]),
    Index("canon_facts", [("project_id", ASC), ("entity_slug", ASC)]),
    Index("canon_facts", [("project_id", ASC), ("entity_type", ASC), ("status", ASC)]),
    Index("canon_facts", [("project_id", ASC), ("created_at", ASC)]),
    # Lookback
    Index("lookback_misses", [("reflected", ASC), ("created_at", ASC)]),
    Index("lookback_misses", [("project_id", ASC)]),
    Index("lookback_misses", [("category", ASC)]),
    # Voice anchors
    Index("voice_anchors", [("id", ASC)], {"unique": True}, True),
    Index("voice_anchors", [("project_id", ASC), ("status", ASC)]),
    Index("voice_anchors", [("project_id", ASC), ("order", ASC)]),
    # Ledger. The cost/token indexes cover the ledger's sortable columns: sorting
    # full prompt/output rows without one hits Mongo's 32MB in-memory limit.
    Index("ledger_entries", [("ts", DESC)]),
    Index("ledger_entries", [("workflow", ASC), ("ts", DESC)]),
    Index("ledger_entries", [("project_id", ASC), ("ts", DESC)]),
    Index("ledger_entries", [("cost_usd", DESC), ("ts", DESC)]),
    Index("ledger_entries", [("input_tokens", DESC), ("ts", DESC)]),
    Index("ledger_entries", [("output_tokens", DESC), ("ts", DESC)]),
    Index("ledger_entries", [("job_id", ASC)]),
    # Desk transcript: a colliding seq must fail so the service can re-allocate.
    Index("table_turns", [("project_id", ASC), ("seq", ASC)], {"unique": True}, True),
    # One persisted pitch set per riff segment, so a retry never re-bills it.
    Index("table_riff_envelopes",
          [("project_id", ASC), ("root_seq", ASC), ("segment", ASC)],
          {"unique": True}, True),
    # Jobs and their event log (read on every streamed chunk)
    ACTIVE_JOB_INDEX,
    Index("jobs", [("project_id", ASC), ("created_at", DESC)]),
    Index("jobs", [("project_id", ASC), ("type", ASC), ("status", ASC)]),
    Index("jobs", [("status", ASC)]),
    Index("job_events", [("job_id", ASC), ("seq", ASC)]),
]


def ensure_index(database, index: Index) -> None:
    try:
        database[index.collection].create_index(index.keys, **index.options)
    except Exception as exc:
        level = logging.ERROR if index.integrity else logging.WARNING
        logger.log(level, "Index creation failed on %s %s (non-fatal): %s",
                   index.collection, index.keys, exc)


def ensure_indexes(database) -> None:
    for index in INDEXES:
        ensure_index(database, index)
