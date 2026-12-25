"""One function per AI task, each running the APP'S OWN code path.

Only the model and effort are swapped. Prompts, parsing, validation and retries
are the product's, so a score reflects what a writer would actually get.
Runs against an in-memory database; it never touches a real one.
"""
from __future__ import annotations

import json
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple, Optional

DATA = Path(__file__).parent / "data"
CASES = json.loads((DATA / "cases.json").read_text(encoding="utf-8"))
WRITERS = {w["id"]: w for w in json.loads((DATA / "writers.json").read_text(encoding="utf-8"))}


class Candidate(NamedTuple):
    model: str
    effort: Optional[str]

    def __str__(self) -> str:
        return f"{self.model}@{self.effort}" if self.effort else self.model


_candidate: ContextVar[Candidate] = ContextVar("eval_candidate")
# The project the running case created: needed to find what it billed even when
# the task raises part-way.
_current_project: ContextVar[Optional[str]] = ContextVar("eval_project", default=None)


class _Ctx:
    """Stand-in for a job context: events go nowhere."""

    def __init__(self, job_id: str):
        self.job_id = job_id

    def emit(self, kind, data=None):
        pass


def install() -> None:
    """Point the app at an in-memory database and at the candidate model."""
    import mongomock

    from app.core.database import db
    from app.services import (
        canon_extraction, canon_service, continuity_gate, review_pipeline,
        table_categorize, table_pipeline, table_proposals)
    from app.services.anthropic_sdk_provider import AnthropicSdkProvider

    db.client = mongomock.MongoClient()
    db.db = db.client["blue_pencil_evals"]

    def candidate_provider(model=None, effort=None, timeout=600):
        cand = _candidate.get()
        return AnthropicSdkProvider(model=cand.model, effort=cand.effort, timeout=timeout)

    for module in (canon_extraction, canon_service, continuity_gate, review_pipeline,
                   table_categorize, table_pipeline, table_proposals):
        module.get_provider = candidate_provider


def _project(title="Eval story", genre=("Literary",), audience="Adult",
             description="") -> str:
    from bson import ObjectId

    from app.core.database import db
    oid = ObjectId()
    db.db.projects.insert_one({"_id": oid, "title": title, "genre": list(genre),
                               "target_audience": audience, "description": description,
                               "story_type": "short_story", "owner_id": "eval"})
    _current_project.set(str(oid))
    return str(oid)


def _writer_project(writer: dict) -> str:
    from app.services import document_service
    pid = _project(writer["title"], writer["genre"], writer["audience"], writer["concept"])
    document_service.save_blocks(pid, blocks_of(writer["text"]))
    return pid


def blocks_of(paragraphs) -> list:
    return [{"id": f"p{i}", "type": "paragraph", "origin": "writer", "text": t}
            for i, t in enumerate(paragraphs, 1)]


def quote_chip(writer: dict) -> dict:
    i = next(i for i, t in enumerate(writer["text"], 1) if writer["quote"] in t)
    return {"doc": "manuscript", "block_id": f"p{i}", "text": writer["quote"]}


def _approved_facts(pid: str, texts) -> list:
    from app.models.canon import EntityType
    from app.services import canon_service
    ids = []
    for text in texts:
        fact = canon_service.propose_fact(pid, EntityType.OTHER, text)
        canon_service.approve_fact(fact["id"])
        ids.append(fact["id"])
    return ids


# Each returns plain JSON, ready for a grader.

def table_categorize(case):
    from app.core.database import db
    from app.services import table_categorize as svc
    pid = _project()
    entry = uuid.uuid4().hex
    db.db.ledger_entries.insert_one({"_id": entry, "workflow": "seed"})
    return svc.categorize_reason(pid, case["reason"], entry) or ""


def continuity_verify(case):
    from app.models.canon import CanonFact
    from app.services import canon_service, continuity_gate
    pid = _project()
    ids = _approved_facts(pid, case["facts"])
    by_id = {i: CanonFact.model_validate(canon_service.get_fact(i)) for i in ids}
    cand = _candidate.get()
    flags = continuity_gate._verify_pass(
        cand.model, cand.effort, case["draft"],
        canon_service.render_facts_block(list(by_id.values())), by_id, pid, None)
    return [{"fact": ids.index(f.fact_id), "severity": f.severity,
                  "quote": f.draft_quote, "why": f.explanation} for f in flags]


def canon_extraction(case):
    from app.models.canon import SourceKind
    from app.services import canon_extraction as svc
    pid = _project()
    rows = svc.extract_facts(pid, case["text"], "eval passage", SourceKind.DRAFT)
    return [{"text": r["text"], "quote_verified": r.get("quote_verified")} for r in rows]


def canon_ask(case):
    from app.services import canon_service
    pid = _project()
    ids = _approved_facts(pid, case["facts"])
    ans = canon_service.ask_canon(pid, case["question"])
    return {"answer": ans.answer, "in_canon": ans.in_canon,
                 "cites": [ids.index(i) for i in ans.cited_fact_ids if i in ids]}


def review_comments(case):
    from app.prompts.review_prompts import build_comments_prompt, render_manuscript
    from app.services import review_pipeline as rp
    pid = _project()
    blocks = blocks_of(case["paras"])
    system, messages = build_comments_prompt(render_manuscript(blocks), [], [])
    raw, _ = rp._run_pass(
        rp.get_provider(), system, messages, workflow="review.comments",
        project_id=pid, job_id=uuid.uuid4().hex, validate=rp._validate_comments)
    issues = rp._build_issues("eval", pid, raw, blocks)
    return [{"severity": i.severity.value if hasattr(i.severity, "value") else i.severity,
                  "summary": i.summary, "quote": i.quote,
                  "anchored": i.anchor is not None} for i in issues]


def _table_turn(writer: dict, text: str, addressed: str, *, request=None, quotes=None):
    from app.services import table_pipeline, table_service
    pid = _writer_project(writer)
    turn = table_service.append_author_turn(
        pid, text, quotes=quotes, addressed=addressed, request=request)
    result = table_pipeline.run_table_turn(
        _Ctx(uuid.uuid4().hex), pid, turn["seq"], addressed)
    return table_service.get_turn(pid, result["turns"][-1])


def table_editor(case):
    w = WRITERS[case["writer"]]
    turn = _table_turn(w, w["ask"], "editor", quotes=[quote_chip(w)])
    return turn["text"]


def table_writer(case):
    w = WRITERS[case["writer"]]
    turn = _table_turn(w, case["ask"], "writer")
    return turn["text"]


def table_proposal(case):
    w = WRITERS[case["writer"]]
    turn = _table_turn(w, w["fix"], "writer", quotes=[quote_chip(w)],
                            request={"mode": "proposal"})
    return turn["payload"]["new_text"]


def review_letter(case):
    from app.services import review_pipeline, review_service
    pid = _writer_project(WRITERS[case["writer"]])
    job = uuid.uuid4().hex
    review = review_service.create_review(pid, version_number=0, depth="letter", job_id=job)
    review_pipeline.run_review(_Ctx(job), pid, review["_id"], "letter")
    return review_service.get_review_doc(review["_id"])["letter_md"]


RUNNERS = {
    "table.categorize": table_categorize, "continuity.verify": continuity_verify,
    "canon.extraction": canon_extraction, "canon.ask": canon_ask,
    "review.comments": review_comments, "table.proposal": table_proposal,
    "table.editor": table_editor, "table.writer": table_writer,
    "review.letter": review_letter,
}


def run_case(task: str, case: dict, cand: Candidate) -> dict:
    """Run one case and return its output with the usage the app's ledger saw."""
    from app.core.database import db
    _candidate.set(cand)
    _current_project.set(None)
    error = output = None
    try:
        output = RUNNERS[task](case)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:300]
    pid = _current_project.get()
    rows = list(db.db.ledger_entries.find({"project_id": pid})) if pid else []
    costs = [r.get("cost_usd") for r in rows]
    return {
        "task": task, "case": case["id"], "candidate": str(cand), "output": output,
        "error": error, "calls": len(rows),
        "cost_usd": None if None in costs else round(sum(costs), 6),
        "secs": round(sum(r.get("duration_ms") or 0 for r in rows) / 1000, 2),
        "tokens_in": sum((r.get("input_tokens") or 0) for r in rows),
        "tokens_out": sum((r.get("output_tokens") or 0) for r in rows),
        # The app shows writers a friendly message; the log keeps the real cause.
        "call_errors": [str(r.get("output"))[:300] for r in rows if r.get("is_error")],
        "stop_reasons": [r.get("stop_reason") for r in rows],
        "served_models": sorted({r.get("model") for r in rows}),
    }
