from datetime import datetime, timezone
from typing import List, Optional

from bson import ObjectId
from pydantic import BaseModel, Field, field_validator

from app.models.story_types import StoryType

class PyObjectId(ObjectId):
    @classmethod
    def __get_validators__(cls):
        yield cls.validate

    @classmethod
    def validate(cls, v):
        if not ObjectId.is_valid(v):
            raise ValueError("Invalid objectid")
        return ObjectId(v)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        json_schema = handler(core_schema)
        json_schema.update(type="string")
        return json_schema

class Character(BaseModel):
    name: str
    role: str = "Protagonist" # Protagonist, Antagonist, Supporting
    archetype: Optional[str] = None
    bio: str
    goals: Optional[str] = None
    traits: List[str] = []

class WorldSetting(BaseModel):
    name: str
    description: str
    rules: List[str] = [] # Magic system, physics, etc.

class StoryBibleItem(BaseModel):
    """
    Story bible item with enhanced metadata for T2-style agentic memory.

    Supports semantic retrieval via ChromaDB with per-project collections.
    Type categories:
    - world_rule: Established rules of the story world
    - character_relationship: Relationships between characters
    - character_goal: Character motivations and objectives
    - location: Places in the story world
    - timeline_event: Chronological events
    - plot_critical: Must-maintain plot points
    - thematic_element: Themes to reinforce
    - editorial_guidance: Editor recommendations for future writing
    """
    type: str  # world_rule, character_relationship, location, timeline_event, editorial_guidance, etc.
    content: str  # Detailed content/description
    source: str = "manual"  # Source: "concept", "outline_N", "chapter_N", "manual"
    added_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_updated: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # T2-style agentic memory metadata
    entity_name: Optional[str] = None  # Character name, location name, etc. for entity-specific retrieval
    chapter_number: Optional[int] = None  # Chapter this item relates to (for timeline ordering)
    importance: str = "normal"  # "critical" | "normal" | "minor" - for retrieval prioritization
    embedding_id: Optional[str] = None  # ChromaDB document ID for vector retrieval

class VersionEntry(BaseModel):
    """Stores previous version for single-undo revert functionality."""
    content: str
    created_at: datetime
    source: str  # "user_edit" | "ai_generation"
    editor_review: Optional[dict] = None


class SceneBeat(BaseModel):
    """A single scene within a chapter outline."""
    scene_number: int
    summary: str
    conflict: Optional[str] = None
    outcome: Optional[str] = None

class OutlineItem(BaseModel):
    content: str = ""  # Default empty string for backwards compatibility
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    approved: bool = False
    approved_at: Optional[datetime] = None
    # New fields for multi-agent workflow
    scenes: Optional[List[SceneBeat]] = None
    feedback: Optional[dict | str | list] = None  # Editorial feedback from BookEditor
    draft_feedback: Optional[dict | str | list] = None  # First-pass review payload
    continuity_update: Optional[dict | str | list] = None  # Bible updates from ContinuityAgent
    # Version history for user editing
    previous_version: Optional[VersionEntry] = None
    last_modified_by: str = "ai"  # "user" | "ai"
    is_dirty: bool = False
    book_number: Optional[int] = None
    contract: Optional[dict] = None

    @field_validator('content', mode='before')
    @classmethod
    def coerce_content_none(cls, v):
        """Coerce None to empty string for backwards compatibility."""
        return v if v is not None else ""

class ChapterItem(BaseModel):
    content: str = ""  # Default empty string for backwards compatibility
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # New fields for multi-agent workflow
    continuity_feedback: Optional[dict | str | list] = None  # Feedback from ContinuityAgent
    editorial_recs: Optional[dict | str | list] = None  # Recommendations from BookEditor
    bible_updates: Optional[List[str]] = None  # Suggested story bible updates
    # Version history for user editing
    previous_version: Optional[VersionEntry] = None
    last_modified_by: str = "ai"  # "user" | "ai"
    is_dirty: bool = False
    book_number: Optional[int] = None

    @field_validator('content', mode='before')
    @classmethod
    def coerce_content_none(cls, v):
        """Coerce None to empty string for backwards compatibility."""
        return v if v is not None else ""

class ConceptItem(BaseModel):
    """Story concept with optional enhanced structure from Phase 1 enhancement."""
    id: Optional[str] = Field(default=None, alias="_id")  # MongoDB ObjectId as string
    content: str = ""  # Default empty string for backwards compatibility with legacy data
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # Enhanced concept fields from generate_enhanced_story_concept()
    concept: Optional[str] = None  # Core story concept text
    core_concept: Optional[dict] = None  # Thematic question, core promise, central conflict
    story_arc: Optional[dict | str] = None  # Three-act structure
    stakes_ladder: Optional[List[dict]] = None  # Personal, societal, relational stakes
    estimated_chapter_count: Optional[int] = None
    chapter_breakdown: Optional[List[dict]] = None
    characters: Optional[List[dict]] = None
    world_building: Optional[dict] = None  # Setting, core rules, society, power structure
    antagonistic_force_map: Optional[str] = None  # Forces beyond just the villain
    plot: Optional[dict] = None  # Setup, conflict, climax, resolution
    ending_type: Optional[str] = None  # Bittersweet vs triumphant, etc.
    editor_review: Optional[dict] = None  # Editorial feedback from BookEditor
    draft_review: Optional[dict] = None  # First-round editorial review
    raw_revised: Optional[str] = None  # Raw LLM revision output for debugging
    iterations_completed: Optional[int] = None  # Number of draft/revise iterations
    original_drafts: Optional[dict] = None  # Carried-forward detail from distillation
    # Story Bible facts (temporary, for processing during approval)
    story_bible_facts: Optional[dict] = None  # Extracted facts to seed project.story_bible
    # Versioning and status tracking
    status: str = "pending_approval"  # pending_approval, pending_revision, approved, rejected
    revision_number: int = 1  # Increments on each rewrite
    approved: bool = False
    approved_at: Optional[datetime] = None
    approved_feedback: Optional[str] = None  # Optional user notes on approval
    rewrite_feedback: Optional[str] = None  # Optional user feedback for rewrite request
    # Version history for user editing
    previous_version: Optional[VersionEntry] = None
    last_modified_by: str = "ai"  # "user" | "ai"
    is_dirty: bool = False

    @field_validator('content', mode='before')
    @classmethod
    def coerce_content_none(cls, v):
        """Coerce None to empty string for backwards compatibility with legacy data."""
        return v if v is not None else ""

    class Config:
        populate_by_name = True
        arbitrary_types_allowed = True

class ProjectBase(BaseModel):
    title: str
    genre: List[str]
    target_audience: str
    description: str
    story_type: StoryType = StoryType.SHORT_STORY
    total_word_count_min: int = 1000
    total_word_count_max: int = 15000

class ProjectCreate(ProjectBase):
    story_type: StoryType  # required, no default

class Project(ProjectBase):
    id: str = Field(alias="_id")
    owner_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    deleted_at: Optional[datetime] = None
    delete_scheduled: Optional[datetime] = None

    # Library-card meta (GW3.6 slice 4), populated only by the list endpoint:
    # the live manuscript word count and the newest of the manuscript/concept
    # edit stamps (the "last changed by the user" the Library sorts + shows).
    word_count: int = 0
    last_edited_at: Optional[datetime] = None

    class Config:
        populate_by_name = True
        arbitrary_types_allowed = True
        json_encoders = {ObjectId: str}
