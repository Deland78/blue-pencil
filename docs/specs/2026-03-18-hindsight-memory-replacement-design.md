# Hindsight Memory Replacement — Design Spec

**Date:** 2026-03-18
**Status:** Approved for implementation
**Replaces:** `backend/app/services/memory_service.py` (ChromaDB-based)

---

## Problem

The current `MemoryService` is ~440 lines of custom RAG plumbing around ChromaDB. It uses single-strategy semantic search and returns raw bullet-list chunks to CrewAI agents. It lacks entity tracking, temporal reasoning, and evolving context — capabilities that matter for a story writing assistant where characters, relationships, and events evolve across many chapters.

**Primary goal:** Richer retrieval capabilities (entity graphs, temporal queries, evolving mental models).
**Secondary goal:** Simplify the memory layer by removing custom RAG code.

---

## Chosen Approach

**Full replacement** of ChromaDB + custom RAG with [Hindsight](https://github.com/vectorize-io/hindsight).

**Infrastructure:** Hindsight runs as a Docker container (see below). The Python backend uses `hindsight-client` to connect to it. `hindsight-embed` is **not used** — it is Linux/macOS-only due to `fcntl`, `lsof`, and `SIGTERM` dependencies that do not exist on Windows.

---

## Infrastructure: Docker Setup

Add a `docker-compose.yml` at the project root:

```yaml
services:
  hindsight:
    image: ghcr.io/vectorize-io/hindsight:latest   # full image, includes Postgres
    ports:
      - "8888:8888"
    environment:
      HINDSIGHT_API_LLM_PROVIDER: openai
      HINDSIGHT_API_LLM_BASE_URL: https://openrouter.ai/api/v1
      HINDSIGHT_API_LLM_API_KEY: ${OPENROUTER_API_KEY}
      HINDSIGHT_API_RETAIN_LLM_MODEL: openrouter/free
      HINDSIGHT_API_REFLECT_LLM_MODEL: openrouter/free
    volumes:
      - hindsight_data:/var/lib/postgresql/data
    restart: unless-stopped

volumes:
  hindsight_data:
```

The full image (~9GB) includes embedded Postgres — no separate Postgres container needed. Data persists in a named Docker volume.

**Pre-spike required:** Confirm the correct PyPI package name before implementation. The repo ships `hindsight-client` and `hindsight-client-api` as separate packages. Spike: `pip install hindsight-client` and verify the correct import:

```python
from hindsight_client import Hindsight   # correct import (NOT HindsightClient)
client = Hindsight(base_url="http://localhost:8888")
```

If PyPI is unavailable, install via `pip install git+https://github.com/vectorize-io/hindsight.git#subdirectory=client`.

During the spike also confirm:
- `response_schema` format accepted by `reflect()` (see Data Flow section — use JSON Schema dict, not Python type objects)
- `retain_batch()` accepts `retain_async=True` parameter
- Module-level client instantiation works cleanly (avoids per-call event loop creation overhead — see Async Safety)

---

## Architecture

### What Changes

| Component | Before | After |
|---|---|---|
| `memory_service.py` | ~440 lines ChromaDB RAG | ~120 lines Hindsight client wrapper |
| Storage | ChromaDB (vector-only) | Hindsight Docker (Postgres + pgvector, entity graph, temporal) |
| Write | `index_item()` — direct vector embed | `retain()` — LLM extraction + multi-index store |
| Read | 3× vector queries → raw bullet lists | `reflect()` — multi-strategy retrieval + LLM synthesis |
| `database.py` | ChromaDB client initialized | ChromaDB client removed; Hindsight health check added |
| `docker-compose.yml` | Does not exist | New file |
| `orchestrator.py` | No changes | No changes |
| `projects.py` router | No changes | No changes |

### What Stays the Same

The **complete** public interface of `MemoryService` is preserved with identical signatures:

- `index_item(project_id: str, item: Dict) -> str`
- `index_items(project_id: str, items: List[Dict]) -> List[str]`
- `query_relevant_facts(project_id, query, n_results, type_filter, importance_filter, chapter_filter) -> List[Dict]`
- `build_context_pack(project_id, query, chapter_number, include_editorial, max_facts, max_timeline, max_editorial) -> Dict[str, str]`
- `build_outline_context(project_id, chapter_number, chapter_title, chapter_focus, approved_concept_summary, last_chapter_summary) -> Dict[str, str]`
- `build_chapter_context(project_id, chapter_number, chapter_outline, last_chapter_summary) -> Dict[str, str]`
- `reindex_project(project_id: str, story_bible: List[Dict]) -> int`
- `delete_project_collection(project_id: str) -> bool`
- `get_collection_stats(project_id: str) -> Dict`

`query_relevant_facts()` is called directly from `projects.py` line 421 (`/memory/query` endpoint) and must be preserved. The new implementation uses `client.search(bank_id, query)` (or the equivalent raw retrieval method — confirm exact name during Phase 0 spike) and returns results in the same shape: `[{"content": str, "metadata": dict, "distance": float|None, "id": str|None}]`.

`get_collection_stats()` must return exactly `{"name": str, "count": int, "project_id": str}` — the `/memory/stats` endpoint in `projects.py` exposes this shape. Implementation: `name = f"hindsight_bank_{project_id}"`. For `count`, call `client.list_memories(bank_id=project_id)` and use `len(response.memories)`. This endpoint is informational only — not used for control flow — so an approximate count is acceptable. On any exception (e.g. Hindsight container down), return safe defaults: `{"name": f"hindsight_bank_{project_id}", "count": 0, "project_id": project_id}` — do not raise or return an `{"error": ...}` dict.

The 3-key return shape `{relevant_facts: str, timeline_constraints: str, editorial_guidance: str}` is preserved because `workflows.yaml` injects these as `$relevant_facts`, `$timeline_constraints`, `$editorial_guidance` template variables in the outline and chapter CrewAI task prompts (lines 237/241/245 and 320/324/328).

The values change from raw bullet-list chunks to **synthesized narrative prose** via `reflect()` with `response_schema`.

### Per-Project Isolation

`bank_id = project_id` — MongoDB ObjectIDs are 24-char hex strings, valid in Hindsight URL path segments. `create_bank()` is idempotent; calling it on an existing bank is safe.

---

## Data Flow

### Write Path — `retain()`

1. Story bible item appended to project
2. `index_item()` calls `client.retain(bank_id, content, tags=[item_type])`
3. The call blocks for the HTTP round-trip (~100–500ms) but LLM extraction runs asynchronously in the container — the Python caller returns as soon as the server acknowledges
4. Stored in container Postgres: vector index + BM25 index + entity graph + temporal index

For batch reindex, use `client.retain_batch(..., retain_async=True)` to avoid blocking for each item's acknowledgement. Confirm `retain_async` parameter availability during the spike.

### Read Path — `reflect()`

1. Outline or chapter generation triggered in `orchestrator.py`
2. `_ensure_indexed()` checks if project bank exists and has items; if empty, triggers `reindex_project()` synchronously (see Lazy Indexing)
3. `client.reflect()` called with valid JSON Schema for `response_schema`:

```python
client.reflect(
    bank_id,
    query,
    response_schema={
        "type": "object",
        "properties": {
            "relevant_facts": {"type": "string"},
            "timeline_constraints": {"type": "string"},
            "editorial_guidance": {"type": "string"},
        },
    }
)
```

4. Hindsight container runs 4 parallel retrieval strategies: semantic · BM25 · entity graph · temporal
5. Results fused with RRF + cross-encoder reranking
6. LLM synthesizes into structured JSON matching `response_schema`
7. Result validated and logged to eval log
8. Dict returned to orchestrator — injected into CrewAI prompts unchanged

### Structured Output Validation

`reflect()` returns `response.structured_output` (a `Dict` or `None`). Because `openrouter/free` models may not reliably honor JSON schemas, the wrapper validates the result:

```python
output = response.structured_output or {}
return {
    "relevant_facts": output.get("relevant_facts") or "",
    "timeline_constraints": output.get("timeline_constraints") or "",
    "editorial_guidance": output.get("editorial_guidance") or "",
}
```

If any key is missing or the dict is None, the affected key returns `""`. The existing orchestrator fallback (`bool(context_pack.get("relevant_facts"))`) then falls back to the flat `story_bible` string — no new error handling needed.

### Async Safety

The generation endpoints in `agents.py` (`generate_outline`, `generate_chapter`) are sync `def` handlers — FastAPI runs them in a thread pool automatically. They call `orchestrator.py` methods which call `build_outline_context()` / `build_chapter_context()` directly. The sync `Hindsight` client is safe in this context. The `/eval` and `/memory/reindex` endpoints are also sync `def` handlers — safe.

**Important:** Do **not** convert these handlers to `async def` without wrapping Hindsight calls in `asyncio.to_thread()`. Calling sync `Hindsight` client methods from an `async def` handler directly will block the event loop.

**Python 3.13 thread note:** The `Hindsight` client uses `asyncio.get_event_loop()` internally. In Python 3.12+ (this project uses 3.13), calling this from a non-main thread with no running loop raises `RuntimeError` — the client's internal `_run_async()` fallback handles this by creating a new event loop. This works correctly but creates a new `aiohttp` `ClientSession` per call. To avoid this overhead, instantiate the `Hindsight` client **once at module level** so the session is created once per process, not per call. Verify module-level instantiation works cleanly during the spike.

### Fallback

`orchestrator.py` already checks `bool(context_pack.get("relevant_facts"))` at lines 394 and 496 and falls back to the flat `story_bible` string. Hindsight errors should be caught and logged; return the empty 3-key dict to trigger this fallback cleanly.

---

## Indexing Strategy

### Lazy Batch Indexing

- `index_item()` / `index_items()`: call `retain()` — blocks for HTTP round-trip only; extraction is async in container
- `build_context_pack()`: calls `_ensure_indexed()` first — if bank has no items, calls `reindex_project()` synchronously, then proceeds (first call may still fall back to story_bible if indexing hasn't completed; second call has full context)

### Pre-Warm Endpoint

`POST /projects/{project_id}/memory/reindex` already exists in `projects.py` and calls `reindex_project()`. The new implementation calls `retain_batch()` synchronously (blocking) so the endpoint returns `{"count": N}` confirmation when done. Call this once per project after switching to pre-warm before first generation.

### Daemon Idle Timeout — Not Applicable

Docker container runs continuously (`restart: unless-stopped`) — no idle timeout issue. Cold start latency only occurs when Docker is not running (i.e., user hasn't started `docker compose up`). The `/health` endpoint should check Hindsight reachability and return a clear error if the container is down.

---

## LLM Configuration

Both stages default to free via OpenRouter's Free Models Router:

```
# docker-compose.yml environment (and .env for local override)
HINDSIGHT_API_LLM_PROVIDER=openai
HINDSIGHT_API_LLM_BASE_URL=https://openrouter.ai/api/v1
HINDSIGHT_API_LLM_API_KEY=${OPENROUTER_API_KEY}
HINDSIGHT_API_RETAIN_LLM_MODEL=openrouter/free
HINDSIGHT_API_REFLECT_LLM_MODEL=openrouter/free
```

`HINDSIGHT_API_REFLECT_LLM_MODEL` is the primary tuning lever — override to upgrade quality (e.g. `google/gemini-2.0-flash-lite`) when eval ratings indicate synthesis is insufficient. The eval log captures the actual model name used per `reflect()` call.

**Note:** `backend/app/core/config.py` globally sets `os.environ["OPENAI_API_KEY"]` and `os.environ["OPENAI_API_BASE"]` at import time. Hindsight container reads its own env vars from `docker-compose.yml` — Docker environment is isolated from the Python process env, so there is no conflict.

---

## Eval Harness

### Logging

Every `reflect()` call appends one record to `backend/eval_logs/reflect_evals.jsonl`:

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "ts": "2026-03-18T14:23:11.123Z",
  "project_id": "abc123",
  "operation": "outline",
  "model": "google/gemini-2.0-flash-exp",
  "query": "Chapter 5: The Confrontation — Aria faces the High Council",
  "output": {
    "relevant_facts": "...",
    "timeline_constraints": "...",
    "editorial_guidance": "..."
  },
  "latency_ms": 1840,
  "lazy_init": false,
  "rating": null,
  "notes": null
}
```

- File path: `backend/eval_logs/reflect_evals.jsonl` (relative to backend working directory)
- Directory created automatically on first write if absent
- Added to `.gitignore` — not committed
- No rotation or size limit for now (dev use only; revisit if file grows unwieldy)
- `id`: UUID generated via `uuid.uuid4()` at write time — primary key for PATCH operations
- `ts`: millisecond-precision ISO format via `datetime.now(timezone.utc).isoformat()` — human-readable, not used as key
- `lazy_init`: `true` when `_ensure_indexed()` triggered a fresh batch reindex before this call — distinguishes first-run fallback scenarios from steady-state quality issues
- `model` field is sourced from `settings.HINDSIGHT_REFLECT_MODEL` (added to `config.py`) — not read from Docker env at runtime. The setting must mirror the value in `docker-compose.yml`

### Review UI — `GET /eval`

New FastAPI router at `backend/app/routers/eval.py`, registered at `/eval` in `main.py`.

- `GET /eval` — serves browser review UI (inline HTML, no template engine needed)
- `GET /eval/entries` — returns JSONL as JSON array; supports `?rated=false` and `?model=x` query params
- `PATCH /eval/entries/{id}` — writes `rating` (1–5 int) and `notes` (str) back to matching record by `id` field (UUID)

---

## Health Check

`database.py` currently checks `db.chroma_client`. Replace with a Hindsight reachability check using a direct HTTP call (avoids instantiating the full client just for a health ping):

```python
import requests

def check_hindsight_health() -> bool:
    try:
        resp = requests.get(f"{settings.HINDSIGHT_BASE_URL}/health", timeout=3)
        return resp.status_code == 200
    except Exception:
        return False
```

`/health` endpoint returns `hindsight: "ok"` or `hindsight: "unavailable"` (non-fatal — app still starts, just memory features degrade).

---

## Migration Plan

### Phase 0 — Pre-Implementation Spike (~30 min, do first)
- Install: `pip install hindsight-client` in a clean venv
- Verify correct import: `from hindsight_client import Hindsight` (package is `hindsight_client`, class is `Hindsight`)
- Start Hindsight Docker container: `docker compose up -d`
- Make one `retain()` call, one `reflect()` call, and one raw search call via the client
- Confirm the raw retrieval method name (likely `client.search()`) for use in `query_relevant_facts()`
- Confirm `response_schema` accepts JSON Schema dict format (not Python type objects)
- Confirm `retain_batch()` accepts `retain_async=True` parameter
- Confirm module-level `Hindsight` client instantiation works (no per-call event loop overhead)
- If PyPI install fails, use: `pip install git+https://github.com/vectorize-io/hindsight.git#subdirectory=client`
- **Do not proceed to Phase 1 until spike passes**

### Phase 1 — Dependencies & Config (~15 min)
- Remove `chromadb` from `requirements.txt`
- Add `hindsight-client` (and `hindsight-client-api` if required) to `requirements.txt`
- Create `docker-compose.yml` at project root
- Add `HINDSIGHT_BASE_URL=http://localhost:8888` to `.env` and `.env.example`
- Add `HINDSIGHT_REFLECT_MODEL=openrouter/free` to `.env` and `.env.example`
- Add `HINDSIGHT_BASE_URL` and `HINDSIGHT_REFLECT_MODEL` to `backend/app/core/config.py` settings

### Phase 2 — Replace memory_service.py (~1.5 hr)
- Delete existing `backend/app/services/memory_service.py`
- Create new `memory_service.py` with `HindsightMemoryService` — same filename, identical public interface
- Import: `from hindsight_client import Hindsight`; instantiate client once at module level
- Implement `_ensure_indexed()` private method
- Implement structured output validation (`.get()` with `""` fallback on each key)
- Wrap all Hindsight calls in try/except; log errors; return empty 3-key dict on failure
- Update `backend/app/core/database.py`: remove ChromaDB init, add Hindsight health check (HTTP GET to `/health`)
- Update `backend/app/main.py` `/health` endpoint: remove `db.chroma_client` / `db._connect_chroma()` references; replace with `check_hindsight_health()` result
- Create `backend/eval_logs/` in `.gitignore`; implement JSONL eval logging in `reflect()` wrapper
- Update `tests/unit/test_memory_service.py` to mock `Hindsight` instead of ChromaDB

### Phase 3 — Add /eval Endpoint (~45 min)
- Create `backend/app/routers/eval.py` with `GET /eval`, `GET /eval/entries`, `PATCH /eval/entries/{id}`
- Register router in `main.py`

### Phase 4 — Validate & Clean Up
- Start Docker: `docker compose up -d`
- Pre-warm at least one project: `POST /projects/{id}/memory/reindex`
- Generate one outline and one chapter; review output at `http://localhost:8000/eval`
- Adjust `HINDSIGHT_API_REFLECT_LLM_MODEL` in `docker-compose.yml` if quality is poor
- Delete ChromaDB data directories once satisfied

### Existing Projects

No explicit data migration. Lazy re-indexing via `_ensure_indexed()` handles existing projects on first generation call. Use the pre-warm endpoint to index before first use.

---

## Files Changed

| Action | File |
|---|---|
| Delete + recreate | `backend/app/services/memory_service.py` |
| Modify | `backend/app/core/database.py` |
| Modify | `backend/app/core/config.py` |
| Modify | `backend/requirements.txt` |
| Modify | `backend/.env` / `.env.example` |
| Modify | `backend/tests/unit/test_memory_service.py` |
| Create | `backend/app/routers/eval.py` |
| Modify | `backend/app/main.py` |
| Create | `docker-compose.yml` |
| Create | `backend/eval_logs/` (gitignored) |

**No changes to:** `orchestrator.py`, `projects.py`, `workflows.yaml`, any frontend files.
