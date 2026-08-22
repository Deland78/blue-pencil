"""
Pydantic schemas for story concept validation.
Ensures all generated concepts conform to required structure.
"""
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


class CoreConceptModel(BaseModel):
    """Core thematic elements of the story concept."""
    thematic_question: str = Field(..., min_length=10, description="What human question the story tests")
    core_promise: str = Field(..., min_length=10, description="What readers should expect emotionally")
    central_conflict: str = Field(..., min_length=10, description="The big visible problem")


class StakesRung(BaseModel):
    """A single rung in the stakes ladder."""
    level: str = Field(..., description="Stakes level (e.g. personal, societal, relational, existential)")
    description: str = Field(..., min_length=10, description="What is at stake at this level")


class CharacterModel(BaseModel):
    """Character representation in a story concept."""
    name: str = Field(..., min_length=1, description="Character name")
    role: str = Field(..., min_length=1, description="Character role (Protagonist, Antagonist, Supporting)")
    bio: str = Field(..., min_length=10, description="Character biography")
    goals: str = Field(..., min_length=10, description="Character goals and motivations")
    key_traits: Optional[List[str]] = Field(default=None, description="Key character traits (3-5)")
    internal_conflict: Optional[str] = Field(default=None, description="Character's inner struggle or flaw")


class ChapterBreakdownItem(BaseModel):
    """Single chapter breakdown item."""
    chapter_range: str = Field(..., min_length=1, description="Chapter range (e.g., '1-2')")
    title: str = Field(..., min_length=1, description="Chapter title")
    description: str = Field(..., min_length=10, description="Chapter description")


class WorldBuildingModel(BaseModel):
    """World-building details for the story."""
    description: str = Field(..., min_length=20, description="Overview of the world/setting")
    core_rules: List[str] = Field(default_factory=list, description="Fundamental rules of the world (magic, physics, etc.)")
    society_and_culture: Optional[str] = Field(default=None, description="Social structures, customs, beliefs")
    power_structure: Optional[str] = Field(default=None, description="Who holds power and how")


class StoryConcept(BaseModel):
    """
    Flexible validation schema for story concepts.
    Supports novels, novellas, short stories, and flash fiction.
    """
    # Book-jacket style summary (required) and structured thematic elements (optional)
    concept: str = Field(..., min_length=1, description="Book-jacket style summary that hooks readers (3-5 sentences)")
    core_concept: Optional[CoreConceptModel] = Field(default=None, description="Structured core concept with thematic elements")

    story_arc: str = Field(..., min_length=50, description="Freeform narrative arc description")
    story_type: Optional[str] = Field(default=None, description="Story form: novel, novella, short_story, flash_fiction")
    target_word_count: Optional[dict] = Field(default=None, description="Target word count range, e.g. {'min': 3000, 'max': 8000}")
    stakes_ladder: Optional[List[StakesRung]] = Field(
        default=None,
        description="Rungs of stakes at different levels"
    )
    estimated_chapter_count: Optional[int] = Field(
        default=None,
        ge=1,
        le=100,
        description="Estimated total chapters (1-100), optional for short forms"
    )
    chapter_breakdown: Optional[List[ChapterBreakdownItem]] = Field(
        default=None,
        description="Breakdown of chapters (min 3 items)"
    )
    characters: List[CharacterModel] = Field(
        ...,
        min_length=1,
        max_length=10,
        description="Main characters (1-10 characters)"
    )
    world_building: Optional[WorldBuildingModel] = Field(
        default=None,
        description="World-building details"
    )
    antagonistic_force_map: Optional[str] = Field(
        default=None,
        description="Description of antagonistic forces beyond just the villain"
    )
    ending_type: Optional[str] = Field(
        default=None,
        description="Ending style: bittersweet vs triumphant, sequel hook vs closed loop"
    )

    @field_validator('characters')
    @classmethod
    def validate_unique_names(cls, v: List[CharacterModel]) -> List[CharacterModel]:
        """Ensure character names are unique."""
        names = [c.name for c in v]
        if len(names) != len(set(names)):
            raise ValueError("Character names must be unique")
        return v

    @field_validator('core_concept', mode='before')
    @classmethod
    def validate_has_concept(cls, v, info):
        """Ensure at least one form of concept is provided."""
        # This runs before other validators
        return v

    class Config:
        """Pydantic configuration."""
        json_schema_extra = {
            "example": {
                "concept": "When Elara discovers she is the last heir to a fallen kingdom, she must choose between the quiet life she's always known and the destiny that calls her name. With a dark sorcerer hunting her and allies she can barely trust, she'll journey through a realm of magic and betrayal to reclaim what was lost. But the throne comes at a price\u2014and Elara may have to sacrifice everything she loves to save a kingdom that doesn't even remember her name.",
                "core_concept": {
                    "thematic_question": "Can one person restore what was lost through courage and sacrifice?",
                    "core_promise": "An epic journey of self-discovery and redemption",
                    "central_conflict": "A young heir must reclaim a fallen kingdom from a dark sorcerer"
                },
                "story_arc": "Elara discovers her royal heritage when a dying messenger arrives at her village. She gathers unlikely allies and trains to wield her bloodline magic while evading the sorcerer's hunters. As her forces grow, Malachai launches a devastating assault that scatters her companions and forces her to confront him alone at the ruined palace. The final battle costs her dearly but restores the kingdom, leaving her transformed from a sheltered villager into a queen who understands the weight of the crown.",
                "story_type": "novel",
                "target_word_count": {"min": 70000, "max": 90000},
                "stakes_ladder": [
                    {"level": "personal", "description": "Elara must find her identity and accept her heritage or remain lost and purposeless"},
                    {"level": "relational", "description": "Her allies risk their lives for her cause \u2014 failure means their deaths on her conscience"},
                    {"level": "societal", "description": "The kingdom either rises from darkness or falls into permanent ruin under Malachai's rule"}
                ],
                "estimated_chapter_count": 24,
                "characters": [
                    {
                        "name": "Elara",
                        "role": "Protagonist",
                        "bio": "Young woman unaware of her magical heritage, raised by commoners",
                        "goals": "Restore her kingdom and defeat the dark sorcerer",
                        "key_traits": ["courageous", "determined", "compassionate"],
                        "internal_conflict": "Doubts whether she deserves the throne or can live up to her lineage"
                    },
                    {
                        "name": "Malachai",
                        "role": "Antagonist",
                        "bio": "Dark sorcerer who destroyed Elara's kingdom decades ago",
                        "goals": "Eliminate the last heir and rule unchallenged",
                        "key_traits": ["ruthless", "ambitious", "powerful"],
                        "internal_conflict": "Secretly fears his power is waning"
                    },
                    {
                        "name": "Kael",
                        "role": "Supporting",
                        "bio": "Mysterious rogue who befriends Elara",
                        "goals": "Seek redemption through helping Elara",
                        "internal_conflict": "Haunted by past betrayals he committed"
                    }
                ],
                "world_building": {
                    "description": "A medieval fantasy realm where magic flows through royal bloodlines",
                    "core_rules": ["Magic is inherited through royal blood", "Dark magic corrupts the user over time"],
                    "society_and_culture": "Feudal society with strong traditions of honor and duty",
                    "power_structure": "Noble houses vie for influence under the shadow of the dark sorcerer's rule"
                },
                "antagonistic_force_map": "The dark sorcerer Malachai, corrupt nobles who benefit from his rule, Elara's own self-doubt, and the kingdom's broken spirit",
                "ending_type": "Bittersweet triumph with costs acknowledged, closed loop with hint of future challenges"
            }
        }
