# Claude CLI Provider Migration — Design Spec

**Date:** 2026-03-20
**Status:** Draft
**Scope:** Replace CrewAI + OpenRouter with Claude Code CLI as the LLM provider for all Ghost-Writer workflows

## Problem Statement

Ghost-Writer currently uses CrewAI with OpenRouter (free/cheap models) for AI story generation. This introduces:
- A complex dependency chain (CrewAI framework, YAML configs, LangChain remnants, OpenRouter routing)
- Low-quality output from free models (xiaomi/mimo-v2-pro, grok-4.1-fast)
- No web research capability — the writer generates entirely from training data
- No session persistence between workflow steps — context must be re-sent each call

The user has a Claude Max subscription ($0 marginal cost per token), and a validated spike proves Claude Opus 4.6 via the CLI produces dramatically better creative output.

## Design Overview

Replace all CrewAI orchestration with direct Claude Code CLI calls using:
- **`claude -p --session-id`** for stateful multi-step workflows (context persists across steps)
- **`--tools`** for selective tool access (WebSearch for writer, none for editor)
- **`--model opus --effort high`** for all calls
- **Hindsight** repurposed as a structured memory system (foreshadowing registry, rolling summary, entity registry)
- **Agent Teams** for an optional "deep exploration" mode (writer-editor creative dialogue)

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                    Ghost-Writer Backend                       │
│                                                              │
│  ClaudeCliProvider (backend/app/services/claude_cli_provider) │
│  ├── chat(prompt, system_prompt, session_id, tools, ...)     │
│  ├── Stateful sessions via --session-id                      │
│  ├── Selective tool access via --tools / --allowedTools       │
│  ├── JSON output parsing + extract_json() fallback           │
│  └── All calls: --model opus --effort high                   │
│                                                              │
│  Hindsight Memory (backend/app/services/memory_service)      │
│  ├── Foreshadowing Registry                                  │
│  ├── Rolling Summary (recent full, older compressed)         │
│  ├── Entity Registry (characters, world rules, relationships)│
│  ├── Character Detail Store (see §Character Memory)          │
│  └── Editorial Continuity Notes                              │
│                                                              │
│  Workflow Engine (backend/app/agents/orchestrator)            │
│  ├── Standard Mode: Writer→Editor→Revise→Final (4 calls)    │
│  └── Jazz Mode: Writer↔Editor Agent Teams dialogue           │
│                                                              │
│  Context Manager (new)                                       │
│  ├── Assembles context from Hindsight registries             │
│  ├── Includes recent chapters (full) + older (compressed)    │
│  ├── Manages context budget (~100-150K tokens per call)      │
│  └── Handles /compact at context thresholds                  │
└──────────────────────────────────────────────────────────────┘
```

## Key Design Decisions

### 1. Two Personas, Not Three

The continuity agent is eliminated. Its responsibilities are absorbed:
- **Editor** handles consistency checks within structured reviews (continuity_flags field)
- **Editor** handles post-approval fact extraction (5th step in workflow)
- **Hindsight** handles long-range memory protection (foreshadowing, entity states)

| Persona | System Prompt | Temperature | Tools |
|---------|--------------|-------------|-------|
| Senior Fiction Writer | Creative craft principles, genre awareness, JSON output instructions | Default (no CLI control) | WebSearch, WebFetch |
| Book Editor | Genre-specific persona (Campbell for sci-fi, etc.), analytical focus, JSON review schema | Default (no CLI control) | None (`--allowedTools ""`) |

**Temperature note:** Claude Code CLI does not support `--temperature` (explicitly rejected by Anthropic as NOT_PLANNED). We accept default temperature for all calls. For the editor's analytical tasks, structured JSON output schemas and explicit "extract only stated facts" instructions provide sufficient determinism.

### 2. Stateful Sessions via `--session-id`

Each workflow uses a single session ID. All steps share conversation history:

```
Session: "project-{id}-concept-{timestamp}"
  Turn 1: [Writer] Draft concept        → writer sees: prompt + story bible
  Turn 2: [Editor] Review draft          → editor sees: turn 1 draft naturally
  Turn 3: [Writer] Revise with feedback  → writer sees: turns 1-2 naturally
  Turn 4: [Editor] Final review          → editor sees: turns 1-3 naturally
  Turn 5: [Editor] Continuity extraction → editor extracts facts → Hindsight
```

No manual output chaining needed — the session history provides full context automatically.

### 3. Web Search for the Writer

The writer agent gets `WebSearch` and `WebFetch` tools, enabling autonomous research during concept creation and chapter drafting. This addresses the long-tail knowledge problem where LLMs suppress rare/interesting details in favor of generic completions.

**Research basis:** LLM-generated stories are 3-10x less likely to pass creativity tests vs human stories (CHI 2024). The deficit is concentrated in originality. Web search surfaces specific, obscure details that training data "averages out."

**Tool configuration per step:**

| Step | Tools | Max Turns | Rationale |
|------|-------|-----------|-----------|
| Writer Draft | WebSearch, WebFetch | 15-20 | Research + draft. Historical facts, cultural details, etc. |
| Editor Review | None (`--tools ""`) | 1 | Pure analytical review |
| Writer Revise | WebSearch, WebFetch | 5 | Minor fact-checks during revision |
| Editor Final | None | 1 | Final assessment |
| Continuity Extract | None | 1 | Structured fact extraction |

### 4. Hindsight as Structured Memory System

Hindsight's role changes from "provide context because the context window is small" to "provide reliable long-range memory that the context window cannot guarantee."

#### Foreshadowing Registry

Compact structured entries injected into every generation call:

```json
{
  "foreshadowing": [
    {
      "element": "Tom pocketed Jane's note with her mobile number",
      "chapter_planted": 2,
      "intended_resolution": "Tom contacts Jane in the climax, bypassing Lola",
      "status": "open",
      "protection": "Do NOT have Tom discard the note, reveal it to others, or lose it before chapter 28"
    }
  ]
}
```

**Size:** ~100-500 tokens. **Reliability:** Near-100% (injected fresh each call, not dependent on context window recall).

#### Rolling Summary

| Recency | Detail Level | Example |
|---------|-------------|---------|
| Current + previous chapter | Full text in context window | Complete prose |
| Last 3-5 chapters | Detailed scene summaries | 200-300 words each |
| Older chapters | Compressed arc beats | 50-100 words each |
| Earliest chapters | One-line summaries | "Ch.1: Tom arrives in the city, meets Jane at the hotel bar" |

#### Entity Registry

Tracks character state changes that the context window might blur:

```json
{
  "characters": {
    "Tom": {
      "current_goal": "Find Lola before she leaves the country",
      "emotional_state": "Conflicted — angry at Jane but attracted to her",
      "key_knowledge": ["Knows Jane lied about knowing Lola", "Has Jane's phone number"],
      "physical_state": "Bruised knuckles from ch.3 bar fight",
      "relationship_changes": [
        {"with": "Jane", "chapter": 2, "change": "Distrust after implied accusation"},
        {"with": "Lola", "chapter": 1, "change": "Protective instinct established"}
      ]
    }
  }
}
```

#### Character Detail Store

Beyond the entity registry, Hindsight stores rich character detail for future character agent experiments:

- **Voice patterns**: characteristic words, speech rhythms, verbal tics
- **Physical/emotional reactions**: "Tom's jaw set in anger" — how each character physically manifests emotion
- **Thoughts**: internal shifts in goals, opinions, relationships
- **Actions**: significant decisions and their motivations ("Tom took the note... thinking they would never be back")

This granularity serves the current editor's continuity checks and prepares the data model for the future character sub-agent experiment.

### 5. Context Management Strategy

**Target context budget per call:** ~100-150K tokens of story content, leaving room for system prompt + Hindsight registries + CLI overhead.

**Context assembly order (leveraging U-shaped attention):**

1. **Beginning (high attention):** System prompt + Hindsight registries (foreshadowing, entities, editorial notes)
2. **Early-middle:** Story bible summary + rolling summary of older chapters
3. **Late-middle:** Recent chapter summaries (3-5 chapters back)
4. **End (high attention):** Current chapter context + the specific task prompt

**Context tracking:** Every `ClaudeCliResponse` includes `input_tokens` and `output_tokens` from the CLI's JSON output. The orchestrator tracks cumulative session tokens:

```python
session_tokens = response.input_tokens + response.output_tokens  # per-call
# input_tokens grows each call as session history accumulates
```

**Context rotation happens at natural pause points — on user "accept":**

When the user accepts a work item (chapter, scene, outline), the orchestrator:
1. Logs the session's current context usage: `{tokens_used}K / 1000K ({percent}% used)`
2. If `input_tokens > 250K`: notifies the user in the response payload with a `context_warning` field:
   ```json
   {
     "status": "approved",
     "context_usage": {"tokens_k": 312, "percent": 31, "warning": true},
     "context_message": "Session context at 312K tokens (31%). Starting fresh session for next chapter to maintain quality."
   }
   ```
3. Extracts key facts from the session into Hindsight (continuity extraction)
4. The **next** workflow starts a new `--session-id` with fresh context assembled from Hindsight registries

This keeps context rotation aligned with the creative workflow rather than cutting mid-generation. The user sees context health as part of the normal accept flow.

**When context stays below 250K:** No warning, no rotation — the session continues naturally into the next workflow if desired.

**Does NOT use `/compact` or `/clear`** — these are interactive-mode commands. The orchestrator simply starts a new `--session-id` with registries providing continuity.

In practice, each chapter workflow (4-5 calls) will use well under 250K tokens. Context rotation becomes relevant after several consecutive chapters in the same session or during Jazz Mode extended dialogues.

### 6. Jazz Mode — Agent Teams Deep Exploration

An optional "deep exploration" mode using Claude Code's Agent Teams feature for key scenes where the writer and editor benefit from open-ended creative dialogue.

**Activation:** A "Deep Explore" button in the UI (per-scene opt-in). Not the default workflow.

**Implementation:** Uses `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` environment variable.

**Architecture:**

```
Lead Agent (Ghost-Writer orchestrator)
  │
  ├── Teammate: "Writer"
  │   System prompt: creative writing persona + story context
  │   Tools: WebSearch, WebFetch
  │   Role: Proposes ideas, drafts scenes, explores possibilities
  │
  └── Teammate: "Editor"
      System prompt: editorial persona + quality criteria
      Tools: None
      Role: Challenges, refines, catches issues, pushes for depth
```

**Tool note:** Jazz Mode teammates use the same tool restrictions as the standard workflow (Writer: WebSearch/WebFetch, Editor: none). All story context (bible, previous chapters, registries) is injected into the lead agent's initial prompt, which teammates inherit via shared context — no `Read` tool needed.

**Conversation flow:**
1. Lead provides both teammates with full story context + the scene to develop
2. Writer proposes an approach ("Here's my take on this scene...")
3. Editor responds ("The opening works, but consider the foreshadowing from ch.2...")
4. They iterate for N rounds (configurable, default 3)
5. Writer produces final draft incorporating the dialogue
6. Lead extracts the result and feeds it back into the standard workflow for final review

**Prompt for Lead:**
```
You are orchestrating a creative dialogue between a fiction writer and a book editor.
They are developing [scene description]. Give them the story context below, then
let them discuss approaches for 3 rounds before the writer drafts the scene.
```

**Fallback:** If Agent Teams is unavailable or the experimental flag is not set, Jazz Mode falls back to the headless CLI loop pattern (shared transcript file, alternating `-p` calls).

## Error Handling and Session Management

### Session ID Generation

Session IDs are UUIDs generated by the orchestrator at workflow start:

```python
import uuid
session_id = str(uuid.uuid4())  # e.g. "a1b2c3d4-e5f6-..."
```

Session IDs are **not stored in MongoDB** — they are ephemeral to the workflow execution. The CLI stores session history locally at `~/.claude/projects/<cwd>/<session-id>.jsonl`. If a session needs to be resumed after a crash, the orchestrator generates a new session and re-injects context from Hindsight.

### Mid-Workflow Failure Handling

Each CLI call is wrapped with retry logic:

```python
MAX_RETRIES = 2
RETRY_BACKOFF = [5, 15]  # seconds

for attempt in range(MAX_RETRIES + 1):
    response = provider.chat(prompt=..., session_id=session_id, ...)
    if not response.is_error:
        break
    if attempt < MAX_RETRIES:
        time.sleep(RETRY_BACKOFF[attempt])
```

**On retry:** The same `session_id` is reused so the session context is preserved. The prompt is re-sent — the CLI handles deduplication via session history.

**On exhaustion (all retries fail):**
- If step 1 (draft) fails: raise HTTP 500
- If step 2+ fails: return partial results with `iterations_completed: N` and `partial: True` flag. The frontend already handles partial results via the `iterations_completed` field.

### Continuity Extraction Timing

Continuity extraction (step 5) runs **on approval, not at generation time.** This preserves the existing behavior where `projects.py` triggers continuity extraction only after the user approves content. The extraction uses a **new session** (not the generation session, which may be stale by approval time), with the approved content and final review injected as context.

```python
def extract_continuity(self, content: str, content_type: str,
                        editor_review: Any = None) -> dict:
    """Single CLI call to extract continuity facts from approved content.
    Replaces run_concept_continuity, run_outline_continuity, run_chapter_continuity."""
    provider = ClaudeCliProvider(model="opus", effort="high")
    response = provider.chat(
        prompt=CONTINUITY_EXTRACTION_PROMPT.format(...),
        system_prompt=EDITOR_SYSTEM_PROMPT,
    )
    facts = ClaudeCliProvider.extract_json(response.content)
    self._ingest_continuity_facts(project_id, facts)  # → Hindsight APIs
    return facts
```

### Continuity Extraction JSON Schema

The editor returns this schema in the extraction step:

```json
{
  "foreshadowing": [
    {"element": "...", "intended_resolution": "...", "protection": "..."}
  ],
  "entity_updates": [
    {"entity": "Tom", "field": "emotional_state", "value": "...", "chapter": 5}
  ],
  "character_moments": [
    {"character": "Tom", "type": "reaction", "description": "Tom's jaw set...", "chapter": 5}
  ],
  "world_rules": ["New rule discovered..."],
  "timeline_events": [{"event": "...", "chapter": 5, "chronological_position": "..."}],
  "editorial_notes": ["Watch for pacing in next chapter..."]
}
```

The orchestrator maps this to Hindsight API calls:

```python
def _ingest_continuity_facts(self, project_id: str, facts: dict):
    for item in facts.get("foreshadowing", []):
        memory_service.add_foreshadowing(project_id, **item)
    for update in facts.get("entity_updates", []):
        memory_service.update_entity(project_id, update["entity"], update)
    for moment in facts.get("character_moments", []):
        memory_service.record_character_moment(project_id, **moment)
    # ... etc
```

## User Content Review (Co-Writing Flow)

The existing `review_user_content` method (user submits their own writing for editorial review) migrates to a single stateless CLI call:

```python
def review_user_content(self, content: str, content_type: str,
                         target_audience: str = "General",
                         story_bible: Any = None) -> dict:
    """Single-call editorial review of user-written content."""
    provider = ClaudeCliProvider(model="opus", effort="high")

    # Select review prompt template based on content_type
    prompt = REVIEW_PROMPTS[content_type].format(
        content=content, target_audience=target_audience,
        story_bible=_as_text(story_bible),
    )

    response = provider.chat(
        prompt=prompt,
        system_prompt=self._editor_system_prompt(),
        # No session_id — stateless single-shot review
        # No tools — pure analytical review
    )
    return ClaudeCliProvider.extract_json(response.content)
```

No session continuity needed — it is a fire-and-forget review request.

## Jazz Mode — Frontend Integration

### Request Model Change

```python
class GenerateRequest(BaseModel):
    # ... existing fields ...
    jazz_mode: Optional[bool] = False  # Enable deep exploration dialogue
    jazz_rounds: Optional[int] = 3     # Number of writer-editor dialogue rounds
```

### Endpoint Behavior

Jazz Mode is available on chapter writing and outline generation endpoints:
- `POST /{project_id}/generate-chapter` with `jazz_mode: true`
- `POST /{project_id}/generate-outline` with `jazz_mode: true`

Not available for concept pitches (too simple) or concept generation (structured JSON output doesn't benefit from dialogue).

### Response Shape

When `jazz_mode: true`, the response includes a transcript:

```json
{
  "content": "...",
  "editor_review": {...},
  "jazz_transcript": [
    {"round": 1, "writer": "Here's my approach...", "editor": "Consider the..."},
    {"round": 2, "writer": "Good point, what if...", "editor": "Now that's..."},
    {"round": 3, "writer": "I'll draft it as...", "editor": "Strong. One concern..."}
  ],
  "iterations_completed": 2,
  "approved": false
}
```

The frontend renders `jazz_transcript` as a collapsible dialogue view above the generated content.

## Workflows — Detailed Call Sequences

### Concept Pitches (1 call)

```
Session: project-{id}-pitches-{ts}
Call 1: [Writer] Generate 3 pitches
  Tools: WebSearch, WebFetch (research genre trends, comparable titles)
  Output: JSON {pitches: [...], recommendation: {...}}
```

### Concept Generation (5 calls)

```
Session: project-{id}-concept-{ts}
Call 1: [Writer] Draft full StoryConcept JSON
  Tools: WebSearch, WebFetch (research world-building details)
  Input: project description + selected pitch + story context
Call 2: [Editor] Review draft concept
  Tools: None
  Input: (in session — sees call 1 output)
Call 3: [Writer] Revise concept using editor feedback
  Tools: WebSearch (fact-check revisions)
  Input: (in session — sees calls 1-2)
Call 4: [Editor] Final review
  Tools: None
Call 5: [Editor] Extract continuity facts → Hindsight
  Tools: None
  Output: Foreshadowing items, entity registry entries, world rules
```

### Chapter Outline (5 calls)

```
Session: project-{id}-outline-ch{N}-{ts}
Context: Hindsight registries + recent chapter summaries + story bible
Call 1: [Writer] Draft outline (4-8 scenes)
  Tools: WebSearch (research setting details)
Call 2: [Editor] Review outline
Call 3: [Writer] Revise outline
Call 4: [Editor] Final review
Call 5: [Editor] Extract continuity updates → Hindsight
```

### Chapter Writing (5 calls)

```
Session: project-{id}-chapter-ch{N}-{ts}
Context: Hindsight registries + chapter outline + recent chapters + story bible
Call 1: [Writer] Draft full chapter prose
  Tools: WebSearch, WebFetch (research details for the scene)
  Max turns: 15-20 (allow research + drafting)
Call 2: [Editor] Review chapter
Call 3: [Writer] Revise chapter
Call 4: [Editor] Final review
Call 5: [Editor] Extract continuity updates → Hindsight
  - New character reactions, thoughts, actions
  - Foreshadowing status updates (any resolved?)
  - Relationship changes
  - Physical/emotional state changes
```

### Jazz Mode (variable calls)

```
Session: project-{id}-jazz-ch{N}-scene{M}-{ts}
Agent Teams enabled
Rounds: 3 (configurable)
  Round 1: Writer proposes → Editor responds
  Round 2: Writer adjusts → Editor refines
  Round 3: Writer commits → Editor signs off
Final: Writer drafts scene incorporating full dialogue
Then: Standard review flow (Editor review + final review)
```

## Changes to Existing Code

### Migration State

The orchestrator is **already partially migrated**: `generate_concept_pitches` uses `ClaudeCliProvider` via `_generate_pitches_via_cli()`. The remaining methods still use CrewAI's `_run_sequential()`:

| Method | Current State | Migration |
|--------|--------------|-----------|
| `generate_concept_pitches` | Already migrated to CLI | Keep as-is |
| `generate_enhanced_story_concept` | Uses `_run_sequential("concept", ...)` | Migrate to CLI |
| `generate_chapter_outline` | Uses `_run_sequential("outline", ...)` | Migrate to CLI |
| `write_chapter` | Uses `_run_sequential("chapter", ...)` | Migrate to CLI |
| `run_concept_continuity` | Uses `_run_sequential("concept_continuity", ...)` | Replace with `extract_continuity()` |
| `run_outline_continuity` | Uses `_run_sequential("outline_continuity", ...)` | Replace with `extract_continuity()` |
| `run_chapter_continuity` | Uses `_run_sequential("chapter_continuity", ...)` | Replace with `extract_continuity()` |
| `review_user_content` | Uses CrewAI `Crew` directly (imports inside method body) | Replace with single CLI call |

### Files Modified

| File | Change |
|------|--------|
| `backend/app/services/claude_cli_provider.py` | Rewrite `_build_args()` to support `session_id`, `tools`, `allowed_tools`, `max_turns`, `max_budget_usd`. Settle on `--allowedTools` as the canonical flag (matches CLI docs). |
| `backend/app/agents/orchestrator.py` | Replace remaining `_run_sequential()` calls. Remove CrewAI imports (including in-method import in `review_user_content`). Remove `_build_tasks()`, `_run_sequential()`, `_extract_output()`, `InMemoryTaskOutputStorageHandler`. Add `_run_jazz_mode()`, `extract_continuity()`, `_ingest_continuity_facts()`. |
| `backend/app/services/memory_service.py` | Add foreshadowing registry, entity registry, rolling summary, character detail store APIs. **Rename** existing `build_context_pack()` to `build_legacy_context_pack()` to avoid signature collision. New `build_context_pack()` uses registry-based assembly. Existing `build_outline_context()` and `build_chapter_context()` wrappers call the new method. |
| `backend/app/services/concept_validator.py` | Replace `llm=self.story_writer.llm` with a new `ClaudeCliProvider` instance for LLM repair. Change `ConceptValidator.__init__` to accept `provider: ClaudeCliProvider` instead of `llm`. If repair proves unnecessary with Opus (test this), remove LLM repair entirely. |
| `backend/app/routers/agents.py` | Add `jazz_mode: bool`, `jazz_rounds: int` to `GenerateRequest`. Wire through to orchestrator. |
| `backend/app/agents/editor_personas.py` | Audit for CrewAI imports — currently clean (only uses stdlib `dataclass` and `typing`). Retain as-is. |
| `frontend/src/components/ContentActionBar.tsx` | Add "Deep Explore" toggle button for chapter/outline generation |

### Files Removed

| File | Reason |
|------|--------|
| `backend/app/agents/story_writer.py` | CrewAI agent wrapper — replaced by system prompt strings |
| `backend/app/agents/book_editor.py` | CrewAI agent wrapper — replaced by system prompt strings. Note: `review_concept_task`, `review_outline_task`, `review_draft_task` methods become prompt templates. |
| `backend/app/agents/continuity_agent.py` | Eliminated — editor + Hindsight handle continuity |
| `backend/app/agents/base_agent.py` | CrewAI base class — no longer needed |
| `backend/app/services/llm_service.py` | OpenRouter LLM service — replaced by CLI provider |
| `backend/app/services/crew_config.py` | CrewAI YAML config loader — no longer needed |

### Files Retained (content extracted)

| File | Extracted Into |
|------|---------------|
| `backend/app/config/crewai/workflows.yaml` | Prompt templates moved into a new `backend/app/services/prompts.py` module (writer prompts, editor prompts, extraction prompts). YAML file deleted after extraction. |
| `backend/app/agents/editor_personas.py` | Retained — no CrewAI imports. Genre-specific editor personas referenced in editor system prompts. |
| `backend/app/services/concept_validator.py` | Retained — `ConceptValidator.__init__` updated to accept `ClaudeCliProvider` instead of CrewAI LLM. |
| `backend/app/models/editorial.py` | Retained — review models unchanged |

### Dependencies Removed

```
crewai
crewai-tools
langchain-core (if only used by CrewAI — audit first)
```

### Dependencies Added

None — `claude` CLI is already installed globally via npm. `subprocess` is stdlib.

### Platform Note

The provider uses `shell=True` for Windows `.cmd` shim compatibility. The `--allowedTools ""` empty-string behavior on Windows with `shell=True` should be validated in a spike before implementation. If it fails, use `--disallowedTools` with an explicit list instead.

## ClaudeCliProvider API (Updated)

```python
class ClaudeCliProvider:
    def __init__(
        self,
        model: str = "opus",
        effort: str = "high",
        command: str = "claude",
        timeout: int = 300,
    ): ...

    def chat(
        self,
        prompt: str,
        system_prompt: str | None = None,
        session_id: str | None = None,
        allowed_tools: list[str] | None = None,  # e.g. ["WebSearch", "WebFetch"]
        max_turns: int | None = None,
        max_budget_usd: float | None = None,
    ) -> ClaudeCliResponse: ...

    def _build_args(self, ...) -> list[str]:
        # Builds: claude -p --output-format json --dangerously-skip-permissions
        #         --no-chrome --model opus --effort high
        #         [--session-id UUID]
        #         [--allowedTools "WebSearch,WebFetch"]  # canonical flag name
        #         [--max-turns N]
        #         [--system-prompt "..."]
        #         -
        ...

    @staticmethod
    def extract_json(text: str) -> dict: ...
```

## Hindsight Memory API (New Methods)

```python
class MemoryService:
    # Existing methods retained (retain, recall, reflect)

    # --- New registry methods ---

    def get_foreshadowing_registry(self, project_id: str) -> list[dict]:
        """Return all open foreshadowing items for injection into prompts."""

    def add_foreshadowing(self, project_id: str, element: str,
                          chapter_planted: int, intended_resolution: str,
                          protection_notes: str) -> None:
        """Register a new foreshadowing element."""

    def resolve_foreshadowing(self, project_id: str, element_id: str,
                               chapter_resolved: int) -> None:
        """Mark a foreshadowing element as resolved."""

    def get_rolling_summary(self, project_id: str, current_chapter: int) -> str:
        """Return tiered chapter summaries (full recent, compressed older)."""

    def update_rolling_summary(self, project_id: str, chapter_number: int,
                                full_summary: str) -> None:
        """Add/update a chapter summary. Auto-compresses older entries."""

    def get_entity_registry(self, project_id: str) -> dict:
        """Return current state of all tracked entities."""

    def update_entity(self, project_id: str, entity_name: str,
                      updates: dict) -> None:
        """Update entity state (goals, emotions, knowledge, relationships)."""

    def record_character_moment(self, project_id: str, character: str,
                                 chapter: int, moment_type: str,
                                 description: str) -> None:
        """Record a character's reaction, thought, action, or dialogue moment.
        moment_type: 'reaction' | 'thought' | 'action' | 'dialogue'"""

    def build_context_pack(self, project_id: str, chapter_number: int,
                            scene_context: str = "") -> dict:
        """Assemble full context for a generation call:
        - foreshadowing registry
        - rolling summary (tiered)
        - entity registry
        - editorial continuity notes
        Returns dict ready for injection into prompt."""
```

## Future Features (Not In Scope)

### Writer Learning/Adaptation
Ghost-Writer should learn the human author's creative patterns over time — not just voice/tone but deeper tendencies like including philosophical questions through events and characters without stating the question explicitly. Requires a user profile model in Hindsight that accumulates across projects.

### Character Sub-Agents
Characters as independent agents with full background + Hindsight history, capable of:
- Pushing back on plot decisions ("I don't think my character would react that way because...")
- Having in-character conversations with other character agents
- Prepping for scenes like actors prepping for a play
Requires the character detail store in Hindsight to be sufficiently rich (voice patterns, emotional reactions, thought patterns, action history).

## Risk Assessment

| Risk | Likelihood | Mitigation |
|------|-----------|------------|
| `--session-id` bugs (had issues in 2025) | Medium | Fallback to stateless `-p` with manual context chaining |
| Agent Teams experimental flag removed | Low | Fallback to headless CLI loop for Jazz Mode |
| Rate limits on Max plan during long generation | Medium | Spread generation across sessions, add retry with backoff |
| No temperature control | Accepted | Structured output schemas + explicit instructions provide sufficient determinism |
| Claude CLI version changes break JSON format | Low | Pin to known-good CLI version, add response format validation |
| Web search returns irrelevant/wrong info | Medium | Editor review catches factual issues; search is augmentation, not replacement |

## Success Criteria

1. All existing unit tests pass (mock LLM paths unchanged)
2. Concept pitches workflow produces valid JSON with 3 pitches (validated by spike)
3. Full concept generation produces valid StoryConcept matching Pydantic schema
4. Chapter writing produces coherent prose with web-researched details
5. Foreshadowing planted in chapter 2 is protected through chapter 28 generation
6. Jazz Mode produces a visible writer-editor dialogue transcript
7. Cost per novel: $0 marginal (Max subscription)
8. CrewAI, OpenRouter dependencies fully removed
