from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

class Settings(BaseSettings):
    PROJECT_NAME: str = "Blue Pencil"
    MONGO_URI: Optional[str] = None
    DB_NAME: str = "ghost_writer_db"

    # AI provider selection (Phase 0): "sdk" = Anthropic Python SDK (default),
    # "cli" = legacy Claude Code CLI subprocess (rollback path).
    AI_PROVIDER: str = "sdk"
    ANTHROPIC_API_KEY: Optional[str] = None
    SDK_MODEL_OPUS: str = "claude-opus-4-8"
    SDK_MODEL_SONNET: str = "claude-sonnet-5"
    SDK_MODEL_HAIKU: str = "claude-haiku-4-5"
    SDK_MODEL_FABLE: str = "claude-fable-5"
    SDK_MAX_TOKENS: int = 32000
    JOB_EVENT_POLL_SECS: float = 0.5

    # Voice anchors (Phase 5, voice-studio plan §2.2): the Voice rail's
    # "propose anchors from your recent drafts" button (and its server-side 422
    # twin) only enables once the manuscript reaches this word count. On-demand,
    # never auto-fire — a proposal bills, so it needs a consent surface.
    VOICE_PROPOSE_THRESHOLD: int = 2000
    # Studio rules counters (§5.1): a rule dismissed this many times (LIFETIME —
    # no wall-clock window) surfaces the "retire?" hint (roadmap DM2 "3+ times").
    RULE_RETIRE_HINT_DISMISSALS: int = 3

    # Canon prompt block (Phase 3): the whole approved canon renders into a
    # deterministic prompt block. Char budget = 4 x this token budget; over
    # budget triggers deterministic truncation (drop minor, then normal).
    CANON_PROMPT_BUDGET_TOKENS: int = 8000

    # Table doc-aware persona context (GW3.5): in manuscript mode the personas get
    # a LIGHT concept excerpt (the premise) — the first N words, ellipsis-capped —
    # instead of the full concept doc (which is injected only in concept mode).
    CONCEPT_LIGHT_WORD_BUDGET: int = 100

    # Local profile mode (Phase 0): single implicit local user, no JWT login.
    # Set to False to restore the JWT auth flow.
    LOCAL_MODE: bool = True
    LOCAL_USERNAME: str = "local"  # set to an existing username to adopt its projects

    # Local trace capture (for evals/debugging)
    TRACING_ENABLED: bool = False
    TRACE_DIR: str = str(BASE_DIR / "traces")
    TRACE_MAX_FIELD_CHARS: int = 20000

    class Config:
        env_file = str(BASE_DIR / ".env")
        extra = "ignore"

settings = Settings()
