# Canon System (Story Bible 2.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the embedded `story_bible` blob array with a first-class canon system: typed facts in MongoDB (source of truth), a review queue (nothing enters canon silently), whole-canon prompt blocks with a size-gated embedded-Chroma growth path, ask-the-canon with citations, and the automatic verify-and-repair continuity gate on AI generations.

**Architecture:** MongoDB `canon_facts` is canonical and auditable; there is no external retrieval service — the whole approved canon renders into a cached prompt block, with an embedded-Chroma adapter deferred until a corpus outgrows the budget (§2). All writes flow through `canon_service`; the only path from AI output into approved canon is the review queue. Prompts consume canon as a hard-constraint block with fact IDs so verifier output can cite them.

**Tech Stack:** Python 3.13 / FastAPI / Pydantic v2 / pymongo (sync) / mongomock for tests / embedded ChromaDB (deferred growth path only) / providers via `app.services.provider_factory.get_provider` (Phase 0).

**⚠ History note:** ChromaDB was removed 2026-03-18 in favor of Hindsight; this plan originally targeted Hindsight, but the 2026-07-04 retrieval decision (§2) removes Hindsight from the canon path entirely — Hindsight remains only in legacy paths pending phased deletion. The §1 schema docstring already reads "the retrieval layer (canon block / deferred Chroma) sees APPROVED facts only."

---

## 1. Story Bible Schema (concrete Pydantic)

**Create: `backend/app/models/canon.py`** — complete file:

```python
"""Canon fact models (Story Bible 2.0). MongoDB collection: canon_facts.

Design rules:
- Mongo is the source of truth; the retrieval layer (canon block / deferred Chroma) sees APPROVED facts only.
- Facts are immutable once decided: edits create a new fact that `supersedes`
  the old one (old fact -> status=retired, superseded_by set). Full audit trail.
- `text` is one human-readable sentence. Never JSON blobs (the old bible's sin).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


class EntityType(str, Enum):
    CHARACTER = "character"
    LOCATION = "location"
    OBJECT = "object"
    WORLD_RULE = "world_rule"
    TIMELINE_EVENT = "timeline_event"
    RELATIONSHIP = "relationship"
    PLOT_THREAD = "plot_thread"
    STYLE_GUARDRAIL = "style_guardrail"
    OTHER = "other"


class FactStatus(str, Enum):
    PROPOSED = "proposed"    # in the review queue
    APPROVED = "approved"    # canon; rendered into the prompt block
    REJECTED = "rejected"    # writer said no; kept for extraction tuning
    RETIRED = "retired"      # superseded or manually retired; not indexed


class Importance(str, Enum):
    CRITICAL = "critical"
    NORMAL = "normal"
    MINOR = "minor"


class SourceKind(str, Enum):
    CONCEPT = "concept"
    DRAFT = "draft"
    MANUAL = "manual"              # writer typed it in
    CONTINUITY = "continuity"      # produced by a continuity check
    MIGRATION = "migration"        # imported from the legacy story_bible array


class FactSource(BaseModel):
    kind: SourceKind
    ref: str = ""                  # e.g. "manuscript:v4:p14", "concept:684f...", "legacy:story_bible[17]"
    quote: str = ""                # verbatim supporting text, <= 400 chars

    @field_validator("quote")
    @classmethod
    def _clip_quote(cls, v: str) -> str:
        return v[:400]


class CanonFact(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    project_id: str
    entity_type: EntityType
    entity_name: Optional[str] = None   # canonical display name ("Mina Park")
    entity_slug: Optional[str] = None   # normalized ("mina-park"); set by service
    text: str                           # the fact, human-readable prose
    status: FactStatus = FactStatus.PROPOSED
    importance: Importance = Importance.NORMAL
    # Scene-scoping: fact is true FROM this scene/chapter onward (None = from
    # the beginning). Used by "what is true as of scene N" queries.
    effective_from: Optional[int] = None
    source: FactSource
    supersedes: Optional[str] = None    # fact id this replaces
    superseded_by: Optional[str] = None
    dedupe_hint: Optional[str] = None   # set at proposal time: id of the most similar approved fact
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    decided_at: Optional[datetime] = None   # when approved/rejected/retired
    imported_raw: Optional[dict] = None     # migration only: original legacy item

    @field_validator("text")
    @classmethod
    def _text_nonempty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("fact text must be non-empty")
        if v.startswith("{") and v.endswith("}"):
            raise ValueError("fact text must be prose, not a JSON blob")
        return v


class CanonAnswer(BaseModel):
    """Ask-the-canon response: every sentence backed by cited fact ids."""
    answer: str
    cited_fact_ids: List[str]
    in_canon: bool                      # False => "not in canon" honest answer


class ContinuityFlag(BaseModel):
    """One contradiction found by the verifier."""
    fact_id: str
    fact_text: str
    draft_quote: str                    # verbatim from the checked text
    explanation: str
    severity: str = "clear"             # "clear" (auto-repairable) | "ambiguous" (writer decides)


class ContinuityReport(BaseModel):
    facts_checked: int
    flags: List[ContinuityFlag] = []
    repairs_applied: List[str] = []     # fact_ids repaired (diffs stored with the job)
    ambiguous: List[ContinuityFlag] = []
```

**Mongo indexes** (added in `Database._connect_mongo`, same pattern as existing):
`canon_facts`: `[(project_id, status)]`, `[(project_id, entity_slug)]`, `[(project_id, entity_type, status)]`, `[(project_id, created_at)]`.

---

## 2. Retrieval Strategy — whole-canon prompt block + Mongo; embedded Chroma only past a size threshold

**DECISION (2026-07-04, user-approved): the canon system does NOT use Hindsight.** Evidence that forced the change: (a) during Phase-0 live verification the Hindsight container was down (`/health` -> `"hindsight": "unavailable"`) and `memory_service` degrades *silently* to empty context packs — a likely contributor to the continuity failures this system exists to fix; (b) Hindsight's reflect path makes its own LLM calls outside the Phase-0 ledger, on a pinned deprecated model id (`claude-sonnet-4-20250514`) — invisible spend, against the cost-as-eval-substrate requirement; (c) at canon corpus sizes, semantic recall is solving a problem we do not have. Legacy (non-canon) paths keep Hindsight until their phased deletion; the dependency and container are removed in the Phase-6 sweep.

### Primary path (short stories — the first-class form): no retrieval at all

Run the numbers: ~200 approved facts x ~30 tokens ~= **6k tokens**. `render_canon_block()` includes **every approved fact** in the prompt's stable prefix, so prompt caching applies (~$0.03 first write on Opus, ~10% of input price on cached reads). Deterministic inclusion strictly dominates search at this size: nothing relevant can fail to be retrieved, there is no recall quality to tune, no index to drift, no container to babysit, and all spend is ledger-visible.

- **Ordering must be byte-stable** (importance desc -> entity_slug -> created_at -> id) — a shuffled block would invalidate the prompt cache on every call.
- **Scene filtering is a Mongo query** (`effective_from: {$lte: ceiling}` or null), applied when building the block.
- **Budget guard:** `CANON_PROMPT_BUDGET_TOKENS` (config, default 8000, estimated at 4 chars/token). Over budget -> deterministic truncation (drop `minor` first, then `normal`, never `critical`), a rendered `[canon truncated: N minor facts omitted]` marker, a logged warning, and `canon_overflow: true` on the project — the signal to enable the vector adapter below.

### Growth path (novel-scale corpora): embedded ChromaDB adapter — interface now, implementation deferred (YAGNI)

When a project trips the budget guard, semantic recall becomes worth having. The adapter target is **embedded ChromaDB** (`chromadb.PersistentClient`, in-process, local folder, default local ONNX embeddings — no server, no API calls, no per-call cost):

- Collection `canon_{project_id}`; document = fact `text`; id = fact `id` (no content-prefix hack needed — Chroma has real ids).
- **Metadata (real dict, replaces the old tag design):** `{"entity_type": str (9 values), "entity_slug": str (<= ~50, cap 200 warn), "importance": str (3), "effective_from": int | -1}`. Same bounded-cardinality reasoning as before, but `effective_from` becomes a **native `where: {"$lte": ...}` range filter** — the Mongo post-filter workaround the Hindsight design needed disappears. Status is not metadata: only approved facts are ever indexed.
- Sync: approve -> `add`; retire/supersede -> `delete(id)` (Chroma supports true deletion — no tombstone post-filter needed, though the Mongo status check stays as a belt-and-suspenders invariant); `rebuild_index` = `delete_collection` + re-add all approved.
- **Deferred:** the adapter lands behind `canon_service.retrieve_facts()` whose contract is fixed now; the implementation task is gated on the first real project setting `canon_overflow`. Do not build it speculatively — and do not add `chromadb` to `requirements.txt` until that task lands (the YAGNI boundary must survive dependency review).

### Service contract (unchanged from the callers' perspective)

```python
def render_canon_block(project_id, *, scene_ceiling=None, entity_slugs=None) -> str
    # entity_slugs=None -> whole canon (primary path). Non-None -> entity-scoped
    # block for targeted jobs (expansion gates), still Mongo-only.
def facts_for_entities(project_id, entity_slugs, scene_ceiling=None) -> list[CanonFact]  # Mongo query, deterministic
def retrieve_facts(project_id, query, *, scene_ceiling=None, n=12) -> list[CanonFact]
    # under budget: returns all approved (post-filtered) — callers never know
    # there is no search. Over budget: Chroma adapter (deferred).
```

**Model routing:** ask-the-canon answer composition runs **Haiku-class** (per FDD §5 — it only restates retrieved facts); the continuity verifier is Haiku-first with Sonnet escalation (§C6); extraction runs Sonnet-class.

---

## 3. Phased Execution & Dependency Graph

```
                 ┌─────────────────────────────────────────────┐
                 │ C0 schema + canon_service CRUD + queue ops  │
                 └──────┬──────────────┬───────────────┬───────┘
                        │              │               │
              ┌─────────▼───┐   ┌──────▼───────┐  ┌────▼─────────────┐
              │ C1 canon    │   │ C2 extraction│  │ C3 migration     │
              │ block+contract│   │ → queue      │  │ legacy → facts   │
              └──────┬──────┘   └──────┬───────┘  │ (verify uses C1    │
                     │                 │          │  block render)   │
        ┌────────────┼─────────┐       │          └────┬─────────────┘
        │            │         │       │               │
  ┌─────▼─────┐ ┌────▼──────┐  │       │               │
  │ C4 ask-   │ │ C5 context│  │       │               │
  │ the-canon │ │ pack v2 + │◄─┼───────┘               │
  └─────┬─────┘ │ prompt    │  │                       │
        │       │ diffs     │  │                       │
        │       └────┬──────┘  │                       │
        │            │         │                       │
        │      ┌─────▼─────────▼──┐                    │
        │      │ C6 continuity    │                    │
        │      │ verify-&-repair  │                    │
        │      │ gate (jobs)      │                    │
        │      └─────┬────────────┘                    │
        │            │                                 │
      ┌─▼────────────▼─────────────────────────────────▼─┐
      │ C7 canon router + Canon rail UI                  │
      │ (external dep: Phase-1 workspace shell P1-C)     │
      └──────────────────────────────────────────────────┘
```

Parallelizable: C1 ∥ C2 ∥ C3-code (C3's `--verify` run waits for C1's `render_canon_block`). C4 ∥ C5 after C1. C7 UI is the only piece blocked on the Phase-1 frontend shell; the router half of C7 can land any time after C0.

---

## 4. Acceptance Criteria Per Phase (test names, not vibes)

Every phase = TDD (@superpowers:test-driven-development), one commit per green milestone. File per phase listed; a phase is DONE when **all named tests pass** plus the suite stays at (current failures = 25) or fewer.

**C0 — `tests/unit/test_canon_models.py`, `tests/unit/test_canon_service.py`**
- `test_canon_fact_rejects_json_blob_text` (the old bible's failure mode is a validation error now)
- `test_canon_fact_slug_normalization` ("Mina Park" / "mina  park" → same slug)
- `test_propose_fact_lands_in_queue_with_status_proposed`
- `test_approve_moves_proposed_to_approved_and_sets_decided_at`
- `test_reject_keeps_fact_queryable_but_out_of_approved_list`
- `test_edit_then_approve_creates_superseding_fact_and_retires_old` (audit chain: `supersedes`/`superseded_by` both set)
- `test_nothing_enters_approved_except_via_approve` (direct-insert with status=approved via service raises)
- `test_propose_sets_dedupe_hint_when_similar_fact_exists` (mechanism, vector-free: `difflib.SequenceMatcher.ratio() >= 0.6` against approved facts sharing `entity_slug`, falling back to same `entity_type`; deterministic, no embeddings in the canon path)
- `test_list_facts_grouped_by_entity_returns_prose_not_json`

**C1 — `tests/unit/test_canon_block.py`** (Mongo/mongomock only — no fake vector client needed)
- `test_render_canon_block_includes_all_approved_facts_under_budget`
- `test_canon_block_excludes_proposed_rejected_retired`
- `test_canon_block_scene_ceiling_filters_via_mongo` (fact with effective_from=5 excluded when ceiling=3)
- `test_canon_block_ordering_is_byte_stable_across_calls` (identical string twice — prompt-cache invariant)
- `test_canon_block_lines_carry_fact_ids` (`[fact:{id}]` prefix parseable by one regex)
- `test_canon_block_over_budget_truncates_minor_first_never_critical` (+ truncation marker rendered, `canon_overflow` set, warning logged)
- `test_retrieve_facts_under_budget_returns_all_approved` (callers cannot tell there is no search)
- `test_entity_scoped_block_returns_only_named_entities`
- *(deferred with the Chroma adapter — named now, implemented when `canon_overflow` first trips):* `test_chroma_adapter_add_on_approve`, `test_chroma_adapter_delete_on_retire`, `test_chroma_adapter_effective_from_range_filter`, `test_chroma_rebuild_drops_and_readds_approved_only`

**C2 — `tests/unit/test_canon_extraction.py`** (provider mocked; prompt in §5)
- `test_extraction_returns_proposed_facts_with_verbatim_quotes` (each quote must appear in the source text — same anchoring rule as reviews)
- `test_extraction_fact_with_nonmatching_quote_is_flagged_not_dropped`
- `test_extraction_never_auto_approves` (all outputs status=proposed)
- `test_approval_paths_route_to_queue_not_bible_array` — **parametrized over all three legacy write paths**: `approve_concept` (approval_service.py:184), `approve_outline` (:322), `approve_chapter` (:413). Each asserts `project.story_bible` length unchanged and ≥1 proposed fact in the queue. The write-freeze (§6.8) is only real if all three paths are covered.

**C3 — `tests/unit/test_canon_migration.py`** (fixture: 8 real-shape legacy items copied from the Sample Story project, incl. `{"rule": ..., "source": ...}` JSON-blob content and `—` escapes)
- `test_migrate_parses_json_blob_content_to_prose_text`
- `test_migrate_maps_legacy_types_to_entity_types` (full table in §6.2: world_rules, new_characters/characters/character_goals, character_relationships, timeline_events/plot_events, plot_critical, locations, editorial_guidance, concept_detail:*/unknown→other)
- `test_migrate_imports_as_approved_with_source_kind_migration`
- `test_migrate_preserves_original_item_in_imported_raw`
- `test_migrate_is_idempotent` (second run adds zero facts)
- `test_migrate_dry_run_writes_nothing`
- `test_migrate_leaves_legacy_story_bible_array_untouched`
- Live check (manual, scripted in the migration `--verify` flag): Sample Story copy → 182 legacy items in, ≥170 facts out (≤12 unparseable → entity_type=other with raw preserved), 0 JSON blobs in `text`.

**C4 — `tests/unit/test_ask_canon.py`**
- `test_answer_cites_only_approved_fact_ids`
- `test_every_answer_sentence_maps_to_a_cited_fact` (structured output: answer built from cited facts)
- `test_not_in_canon_is_honest_when_no_facts_match` (in_canon=False, no hallucinated citations)
- `test_ask_uses_scene_ceiling` ("what does Mina know as of scene 2" excludes later facts)

**C5 — `tests/unit/test_canon_context_pack.py`, `tests/unit/test_prompts_canon.py`**
- `test_context_pack_v2_contains_entity_linked_facts_with_ids`
- `test_context_pack_deterministic_for_named_entities` (facts_for_entities is Mongo-sorted, not vector-ranked)
- `test_chapter_draft_prompt_renders_canon_block_with_fact_ids`
- `test_chapter_draft_prompt_omits_canon_block_when_no_facts` (no empty scaffolding)
- `test_draft_structured_output_includes_compliance_self_audit`

**C6 — `tests/unit/test_continuity_gate.py`**
- `test_gate_skipped_for_tiny_expansion_under_100_words`
- `test_gate_skipped_when_no_entity_linked_facts`
- `test_verifier_flags_clear_contradiction_with_fact_id_and_quote`
- `test_clear_violation_triggers_surgical_repair_bounded_to_span` (repair diff touches ≤ the flagged sentence ± 1)
- `test_ambiguous_flag_is_reported_not_repaired`
- `test_report_attached_to_job_result` (facts_checked / repairs / ambiguous on the job artifact)
- `test_gate_runs_haiku_first_and_escalates_on_flag` (model routing per FDD §5)
- `test_gate_ledger_entries_record_workflow_continuity_verify_and_repair`
- `test_writer_authored_text_never_gated` (only AI-generation jobs pass through)

**C7 — `tests/unit/test_canon_router.py`** + Playwright once P1-C shell exists
- `test_get_canon_grouped`, `test_queue_endpoints_approve_edit_reject`, `test_ask_endpoint_returns_citations`
- *(deferred with the Chroma adapter — no dead controls: the rebuild endpoint ships only when there is an index to rebuild):* `test_rebuild_endpoint`
- **On-demand continuity check (FDD §2.6 selection-toolbar action; roadmap Phase-3 criterion 4):** `POST /projects/{id}/canon/check` — body `{text, scene_ceiling?}`, reuses the C6 verifier **report-only** (no auto-repair: writer-authored text is never auto-edited, per the FDD asymmetry). Tests: `test_check_endpoint_flags_contradiction_with_fact_source`, `test_check_endpoint_never_mutates_text`. *Rendering* the flags as anchored margin comments defers to the Phase-2 review infrastructure (comments/anchors don't exist yet) — the endpoint returns `ContinuityReport` JSON now; roadmap criterion 4's "comment flags it" is satisfiable only after Phase 2 lands, and this is that criterion's declared dependency.
- UI (deferred to shell): queue badge count, approve/reject flows, citation chip → fact scroll (mirrors prototype behavior).

---

## 5. Prompt Template Diffs (actual diffs, `backend/app/services/prompts.py`)

**5a. `chapter_draft_prompt` — canon becomes a hard-constraint block with IDs** (same change applies to `outline_draft_prompt` at its `=== RELEVANT STORY CONTEXT ===` block):

```diff
 def chapter_draft_prompt(
     chapter_outline: str,
     genre: str,
     target_audience: str,
     length_min: int = 1000,
     length_max: Optional[int] = None,
     context_pack: Optional[Dict[str, str]] = None,
     existing_chapter: Optional[str] = None,
     editor_feedback: Optional[str] = None,
     story_bible: str = "",
     story_type: Optional[StoryType] = None,
+    canon_block: str = "",          # rendered by canon_service.render_canon_block()
 ) -> str:
@@
     ctx = context_pack or {}
     relevant_facts = ctx.get("relevant_facts", "")
     timeline_constraints = ctx.get("timeline_constraints", "")
     editorial_guidance = ctx.get("editorial_guidance", "")
+
+    canon_section = f"""
+=== CANON — HARD CONSTRAINTS (must not be contradicted) ===
+Each fact below is established canon with an ID. Your prose MUST be consistent
+with every fact. If the outline conflicts with canon, follow canon and surface
+the conflict in your compliance audit instead of silently choosing.
+{canon_block}
+
+After the prose, output a JSON compliance audit:
+{{"canon_audit": [{{"fact_id": "...", "status": "consistent|touched|conflict", "note": "..."}}]}}
+Include an entry for every fact you used or came near; omit untouched facts.
+""" if canon_block else ""
 
     return f"""\
 {guidance}Write the full chapter text based on the chapter outline and story context.
 
 Chapter outline: {chapter_outline}
 Genre: {genre}. Audience: {target_audience}.
 Length guidance: between {length_min} and {length_max or ''} words (max may be blank for no cap).
-
+{canon_section}
 === RELEVANT STORY CONTEXT ===
-The following facts are semantically relevant to this chapter:
+Background retrieved for flavor and texture (softer than canon above):
 {relevant_facts}
```

`render_canon_block()` output format (one line per fact, ID-first so audits can cite):
```
[fact:a1b2c3] (world_rule, critical) The kill switch cascade is irreversible and takes ~72 hours; no partial application.
[fact:d4e5f6] (character: Mina Park) Has a nine-year-old daughter in Vancouver; never says her name aloud.
```

**5b. New: `canon_extraction_prompt`** (replaces the freeform `extract_continuity` → bible-append path; C2):

```diff
+def canon_extraction_prompt(source_text: str, source_ref: str,
+                            existing_entities: list[str]) -> str:
+    """Extract PROPOSED canon facts from an approved artifact. Every fact must
+    carry a verbatim quote; quotes are validated against source_text server-side
+    (non-matching quotes flag the fact, mirroring the review anchoring rule)."""
+    entities = ", ".join(existing_entities) or "(none yet)"
+    return f"""\
+Extract durable story facts from the text below. A fact is durable if a later
+scene could contradict it (traits, world rules, timeline events, object states,
+relationships). Skip one-off descriptions and mood.
+
+Known entities (reuse these exact names; do not invent variants): {entities}
+
+Return JSON only:
+{{"facts": [{{
+  "entity_type": "character|location|object|world_rule|timeline_event|relationship|plot_thread|style_guardrail|other",
+  "entity_name": "Mina Park",
+  "text": "One prose sentence stating the fact.",
+  "importance": "critical|normal|minor",
+  "effective_from": null,
+  "quote": "verbatim supporting excerpt from the source, <=400 chars"
+}}]}}
+
+SOURCE ({source_ref}):
+{source_text}"""
```

**5c. New: `continuity_verify_prompt`** (C6 verifier — cheap model, structured output):

```diff
+def continuity_verify_prompt(draft_text: str, canon_block: str) -> str:
+    return f"""\
+You are a continuity checker. Compare the DRAFT against CANON. Report only
+actual contradictions — a fact being absent is not a violation.
+
+CANON:
+{canon_block}
+
+DRAFT:
+{draft_text}
+
+Return JSON only:
+{{"flags": [{{
+  "fact_id": "the [fact:...] id contradicted",
+  "draft_quote": "verbatim from DRAFT, <=200 chars",
+  "explanation": "why this contradicts the fact",
+  "severity": "clear|ambiguous"
+}}]}}
+"clear" = objectively contradicts (a number, a name, an established rule).
+"ambiguous" = might be intentional story development. Never mark ambiguous as clear."""
```

**5d. New: `continuity_repair_prompt`** (C6 surgical repair — bounded edit):

```diff
+def continuity_repair_prompt(flagged_sentence_span: str, fact_text: str,
+                             draft_quote: str) -> str:
+    return f"""\
+Rewrite ONLY the span below so it no longer contradicts the canon fact.
+Change as little as possible: keep voice, rhythm, and every detail that does
+not conflict. Do not add new information.
+
+CANON FACT: {fact_text}
+CONTRADICTION: "{draft_quote}"
+SPAN TO REWRITE:
+{flagged_sentence_span}
+
+Return only the rewritten span, no commentary."""
```

**5e. New: `ask_canon_prompt`** (C4 — answers composed ONLY from retrieved facts):

```diff
+def ask_canon_prompt(question: str, fact_lines: str) -> str:
+    return f"""\
+Answer the question using ONLY the canon facts below. Cite fact ids inline
+like [fact:abc123] after each claim. If the facts cannot answer it, say so —
+do not guess, do not use outside knowledge.
+
+FACTS:
+{fact_lines}
+
+QUESTION: {question}
+
+Return JSON only: {{"answer": "...", "cited_fact_ids": ["..."], "in_canon": true|false}}"""
```

**5f. Removal (C2, with the extraction swap):** delete **the entire `continuity_extraction_prompt` function** (`prompts.py:1016`, all three `content_type` branches — concept/outline/chapter — including the "Update the story bible…" instruction text around lines 1047–1074). It is fully replaced by `canon_extraction_prompt` (§5b), which serves all three source kinds via `source_ref`. Do not delete a fragment: all three branches feed the frozen bible-append path and must go together, along with their call sites in `orchestrator.extract_continuity`.

---

## 6. Migration Strategy for Existing Projects

**Script: `backend/scripts/migrate_story_bible_to_canon.py`** (mirrors `seed_diagnostic_*` conventions; also callable as `canon_service.migrate_project(project_id, dry_run=)`).

1. **Read-only toward legacy data.** The `project.story_bible` array is never modified or deleted by this migration — it remains as rollback insurance until the Phase-6 cleanup sweep removes it (with the old bank).
2. **Per item:** parse `content` — if JSON (`{"rule": ...}`, `{"name": ...}`), pull the prose value out (`rule`/`description`/first string value) and repair `—`-style escapes; else use as-is. Map `type` → `EntityType` via table covering everything `build_story_bible_items` actually emits: `world_rules→WORLD_RULE`, `new_characters/characters/character_goals→CHARACTER`, `character_relationships→RELATIONSHIP`, `timeline_events/plot_events→TIMELINE_EVENT`, `plot_critical→PLOT_THREAD`, `locations→LOCATION`, `editorial_guidance→STYLE_GUARDRAIL`, `concept_detail:* and unknown→OTHER` (raw preserved). Carry `entity_name`, `importance`, `chapter_number→effective_from`. Source: `FactSource(kind=MIGRATION, ref=f"legacy:{item.source}", quote="")`. Original item verbatim into `imported_raw`.
3. **Status: APPROVED directly** — *justified exception* to the queue-only rule: this data was already writer-approved under the old system (facts entered the bible via explicit Approve actions). New facts never get this path (enforced by `test_nothing_enters_approved_except_via_approve` — migration uses a dedicated `_import_approved` internal).
4. **Idempotency:** project doc gets `canon_migrated_at`; reruns no-op. Per-item dedupe on `(project_id, sha1(text))` guards partial-failure reruns.
5. **No index backfill** (primary path has no index). `--verify` instead renders the canon block and asserts it is under budget (or that overflow truncation behaved) and that every fact line parses.
6. **Modes:** `--dry-run` (prints per-type counts + unparseable list, writes nothing), `--project <id>` (one project), `--all-short-stories`, `--verify` (post-checks: fact count vs item count, zero JSON-blob texts, canon block renders + parses under budget).
7. **Rollback:** `--rollback <id>` = delete that project's `canon_facts` + unset `canon_migrated_at` (and drop the Chroma collection if the adapter ever existed). Legacy array untouched throughout, so rollback is total.
8. **Cutover order:** migrate → dual-read period (new canon UI reads `canon_facts`; generation context packs switch to canon in C5; old array becomes write-frozen the moment C2 lands since extraction routes to the queue) → Phase-6 sweep deletes the array, the legacy Hindsight banks + dependency + container, `story_bible_utils.build_story_bible_items`, and the Story Bible tab.

---

## 7. Task-Level Execution (bite-sized, TDD)

Tasks follow the standard cycle — for brevity each is listed as *(test file → implementation file(s) → commit message)*; every task = write failing tests (from §4 list), watch fail, implement minimal, watch pass, commit. @superpowers:test-driven-development governs; full test bodies are specified by name+behavior in §4 and schemas/prompts in §1/§5 are the complete code contracts.

| # | Task | Create | Modify | Commit |
|---|---|---|---|---|
| 1 | Models | `app/models/canon.py`, `tests/unit/test_canon_models.py` | — | `feat(canon): typed CanonFact models — prose-only facts, audit chain` |
| 2 | Service CRUD+queue | `app/services/canon_service.py`, `tests/unit/test_canon_service.py` | `app/core/database.py` (indexes) | `feat(canon): canon_service — queue-gated writes, supersede chain` |
| 3 | Canon block + retrieval contract | `tests/unit/test_canon_block.py` | `app/services/canon_service.py`, `app/core/config.py` (CANON_PROMPT_BUDGET_TOKENS) | `feat(canon): whole-canon prompt block — byte-stable, budget-guarded; retrieve_facts contract` |
| 4 | Extraction→queue | `tests/unit/test_canon_extraction.py` | `app/services/prompts.py` (5b, 5f), `app/services/approval_service.py` | `feat(canon): extraction proposes to review queue; bible array write-frozen` |
| 5 | Migration | `scripts/migrate_story_bible_to_canon.py`, `tests/unit/test_canon_migration.py` | — | `feat(canon): legacy story_bible migration — idempotent, dry-run, rollback` |
| 6 | Ask-the-canon | `tests/unit/test_ask_canon.py` | `app/services/canon_service.py`, `prompts.py` (5e) | `feat(canon): ask-the-canon with per-sentence citations` |
| 7 | Context pack v2 | `tests/unit/test_canon_context_pack.py`, `tests/unit/test_prompts_canon.py` | `prompts.py` (5a), `app/agents/orchestrator.py`, `app/services/memory_service.py` (deprecate legacy pack for canon path) | `feat(canon): deterministic canon block in draft prompts + compliance audit` |
| 8 | Continuity gate | `tests/unit/test_continuity_gate.py` | `app/services/job_service.py` (gate hook), new `app/services/continuity_gate.py`, `prompts.py` (5c, 5d) | `feat(canon): verify-and-repair gate on AI generations with continuity report` |
| 9 | Router | `app/routers/canon.py`, `tests/unit/test_canon_router.py` | `app/main.py` | `feat(canon): canon API — browse/queue/ask/check` |
| 10 | Rail UI | (Phase-1 shell dir) | — | *blocked on P1-C; mirrors prototype Canon rail* |

**Suite gate after every task:** `python -m pytest tests/unit/ -q` — no new failures beyond the pre-existing 25 (tracked in the Phase-0 report; they burn down as their subjects are replaced, per the standing dead-code rule).
```

---

## 8. Review constraints (accumulated during execution — binding on later tasks)

Recorded by the orchestrating session as tasks pass review; each later dispatch inherits these.

**Baseline correction (2026-07-04):** the backend suite baseline is **19** pre-existing legacy failures, not 25 — several burned down between plan approval and execution. The gate is "exactly 19, zero new".

**Task 10 unblock (2026-07-04):** P1-C no longer applies — the Phase-1 workspace shell shipped (`redesign/phase-1`, merged path pending). The Canon rail UI targets `frontend/src/workspace/`, mirrors the prototype Canon rail, and must follow the Phase-2 rail conventions (unmountedRef gates after every await, no dead controls, empty/loading/error states, api.ts timeout pattern).

**From Task-2 reviews (canon_service):**
- **Fact lifecycle is a guarded state machine** (fixed in service post-review): approve only from `proposed`; reject only from `proposed`; retire only from `approved`; the supersede leg retires the old fact with a conditional filter and REFUSES the approval if the target was already superseded (two competing edits can never both go live). Task 9's router must surface these refusals as 409s (same pattern as the Phase-2 review router), never 500s.
- `canon_facts` has a unique index on `id`; service queries project `{"_id": 0}` so ObjectIds never reach the JSON encoder — Task 9 must not re-introduce raw `find()` results.
- **Dedupe-hint UX note for Task 10:** when an entity has a slug but no approved slug-mates, the hint falls back to same-`entity_type` facts, so a new character's first fact can carry a hint pointing at a *different* character's similar fact. The queue UI must display the hinted fact's entity name, not just "similar fact exists".
- Crash window in approve-supersede is ordered retire-first so the interim state is self-healing on retry; do not reorder.
- **Task-4 schema addition (orchestrator decision, 2026-07-04):** `CanonFact.quote_verified: bool = True` — §4 C2 requires non-matching extraction quotes to be *flagged, not dropped*, and the flag must persist for the queue UI (Task 10 badges unverified quotes). Extraction sets `False` when the model's quote isn't found verbatim in the source. This is the only authorized deviation from the §1 frozen schema.
- **Task-4 placement:** the extraction executor (provider call + JSON parse + quote validation + propose loop) may live in `canon_service.py` or a new `backend/app/services/canon_extraction.py` — the plan's Create column lists only the test file; either placement is spec-compliant.
- **Phase-6 sweep additions (from Task-4 freeze audit):** `content_service.update_story_bible` + its `PUT` route in `routers/projects.py:445-452` (manual Story Bible tab editor — kept live through the dual-read period to avoid a dead control; goes when the tab goes). `routers/projects.py:87` `story_bible: []` init is benign.
- **Task-10/frontend debt (from Task-4 freeze audit):** `frontend/src/api.ts:292-293` still types the approve-concept response as `{story_bible_updated, story_bible_items_added}` — backend now returns `facts_proposed`. Fix the type when the Canon rail lands.
- **Deferred improvement (Task-4 quality review, Minor 7):** extraction currently runs inline in the approval request (inherited from legacy; 15–60s synchronous Sonnet block). Moving it to a background job via `job_service` (extract_facts already takes `job_id`) would decouple approval latency entirely — candidate for Task 9 or a fast-follow, not required for Phase 3 done-means.
- **Repo blocker to re-flag at PR time:** tracked code (`prompts.py:16`, `generation_service.py:18`) imports UNTRACKED `app/services/concept_utils.py` (another session's WIP, predates Task 4) — a clean checkout cannot import the app until that session commits it.
- **Task-5 rollback scope (orchestrator decision, Phase-1 lesson):** §6.7's "--rollback = delete that project's canon_facts" is too broad once writers can add facts — rollback deletes ONLY `source.kind == migration` facts by default; if non-migration facts exist it lists them and refuses unless `--force`. `canon_migrated_at` unset either way. (Phase-1 precedent: the manuscript migration rollback originally destroyed writer prose; same guard pattern.)
- **Task-5 live run deferred:** the real Sample Story migration (182 items → ≥170 facts, --verify) runs in the phase-closer evidence task with the same care as Phase 2's origin migration; Task 5 ships the script + unit tests only. Fixture shapes may be copied from the live DB read-only.
- **Task-7 outcome notes:** canon-block rendering FAILS HARD in draft paths (no silent unconstrained generation — §2's Hindsight lesson applied); outline audit is a top-level `canon_audit` key inside the single returned JSON (chapter keeps §5a's after-the-prose audit; Task 8's gate owns stripping/parsing it). Known double-inclusion by design: under budget, entity-linked pack facts duplicate canon_block lines under a "softer" framing — plan-sanctioned but contradictory; candidates: suppress the pack when the full block is present, or reframe as "spotlight" (decide at Task 10/Phase-6, record in FDD if changed).
- **Task-7 re-review residuals (non-blocking):** draft-path canon failures surface as HTTP 500 via `handle_endpoint_errors` (legacy direct-HTTP router, not the job stack) — revisit if draft flows migrate to `job_service`. `entity_slugs_in_text` `\b` anchors can't match names ending/beginning with non-word chars ("Dr. X.") — lookarounds `(?<!\w)…(?!\w)` if it ever matters; facts still reach the hard-constraint block regardless.
- **Task-10 residuals (non-blocking):** browse section has no max-height — a few-hundred-fact canon will dominate the 320px rail column and bury HistoryRail; add a cap/collapse when real migrated data lands (phase-closer will see GD's ~170 facts — judge there). `rejection_reason` is write-only (no UI surface yet). Citation-chip scroll is layout-dependent — jsdom cannot verify it; the phase closer must list it as a MANUAL browser check.
- **Task-9.5 (orchestrator addition, Done-means-5 driven):** roadmap criterion 5 requires "ledger records the rejection" — the AI-call ledger, not just the fact doc. Second authorized CanonFact field: `ledger_entry_id: Optional[str] = None`, set at proposal time from the extraction provider response (Phase-2 pattern). approve/reject append an outcome event to that ledger entry via the Phase-2 `outcome_events` helper; facts without the field (manual/migration) no-op silently. Without this, DM5 fails its literal acceptance test.
- **Phase-4 wiring note (final review):** `job_service.gate_and_attach` has zero production callers — the verify-and-REPAIR path never runs today (only report-only `/check`). Phase 4's expansion/jazz jobs must opt in when they land on `job_service`; do not rediscover this. Align the `report.flags` vs `repairs_applied` docstring ambiguity in continuity_gate when wiring.
- **Phase-6 sweep addition (final review):** `app/services/story_bible_utils.py` is now a zero-importer orphan — delete with the sweep.
- **Task-9 router semantics** (from Task-2 re-review): service refusals return `None` uniformly ("not found" / "already decided" / "lost supersede race") — the router must re-read to distinguish 404 from 409 and must map double-approve to a 409/conflict (double-click resilience), never a 500. Known dead-end to surface, not hide: if fact A is rejected while edit B (supersedes=A) is still queued, B becomes permanently un-approvable — the queue UI/router should say why (superseded target no longer approved) and offer reject-and-repropose.
