"""Seed 10 editorial rules targeting documented Opus fiction writing weaknesses.

2 rules per dimension, all deduction type, targeting specific patterns
confirmed across multiple sources (Coyote Tracks, Alexander Wales,
Novelcrafter, Arxiv creative convergence research, Flowith).
"""
from datetime import datetime, timezone
from app.core.database import db

def main():
    db.connect()

    rules = [
        # ── structure_tension (2 new) ──
        {
            "rule": (
                "Deduct 2 points if a scene's central conflict resolves within the same "
                "scene it is introduced, without complication, reversal, or cost. Scenes "
                "must end with the situation changed but not settled -- the reader should "
                "leave with more questions or higher stakes than they entered with."
            ),
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "Conflict introduced and fully resolved in one paragraph with an apology. "
                "No lingering doubt, no new problem created."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        {
            "rule": (
                "Deduct 1.5 points if the passage follows a setup-escalation-resolution "
                "arc that mirrors the shape of every other scene in the chapter. Scenes "
                "within a chapter must vary in structure: some should open in media res, "
                "some should end on an unanswered question, some should climax in the "
                "middle and spend the back half dealing with fallout."
            ),
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                "Three consecutive scenes all follow: character enters space, observes "
                "something troubling, has revealing conversation, feels named emotion, "
                "leaves with renewed determination."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── character_agency (2 new) ──
        {
            "rule": (
                "Deduct 2 points if the protagonist's central problem is resolved by "
                "external intervention (a helper arrives, information is conveniently "
                "discovered, another character explains the solution) rather than through "
                "the protagonist's own decisions and actions. Characters must drive the "
                "plot through choices that cost them something."
            ),
            "dimension": "character_agency",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "Three-chapter quest resolved by a professor walking through the door "
                "with the answer. Protagonist reduced to staring at pages."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        {
            "rule": (
                "Deduct 1.5 points if a character changes their position, reveals a "
                "secret, or makes a major decision without the scene dramatizing the "
                "internal pressure that forced the change. Reversals must be earned "
                "through visible conflict between what the character wants and what the "
                'situation demands -- not announced like "I\'ve been thinking, and '
                'you\'re right."'
            ),
            "dimension": "character_agency",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                'Character reverses weeks-long refusal because of "something in her '
                'expression." Scene skips the actual internal conflict.'
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── voice_originality (2 new) ──
        {
            "rule": (
                "Deduct 1.5 points if two or more characters speak with the same "
                "sentence structure, vocabulary level, and rhetorical patterns. Each "
                "character's dialogue must be distinguishable without dialogue tags -- "
                "a bartender, a professor, and a teenager should not all produce "
                "grammatically identical observations in the same measured cadence."
            ),
            "dimension": "voice_originality",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                'Detective and 19-year-old barista both say "The situation presents '
                'complexities we hadn\'t anticipated" in the same Latinate register.'
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        {
            "rule": (
                "Deduct 1 point if figurative language (metaphor, simile, personification) "
                "appears as atmospheric decoration rather than doing narrative work -- "
                "advancing character, raising tension, or shifting understanding. Every "
                "image must earn its place by changing something in the scene, not merely "
                "ornamenting it."
            ),
            "dimension": "voice_originality",
            "rule_type": "deduction",
            "penalty_points": 1.0,
            "scope": {"level": "universal"},
            "examples": [
                "Three consecutive images (sleeping giant, grasping fingers, painted "
                "canvas) plus personification -- none do narrative work. Delete the "
                "paragraph and nothing changes."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── craft (2 new) ──
        {
            "rule": (
                "Deduct 2 points if the passage summarizes events that should be "
                "dramatized in scene. When a character makes a discovery, has a "
                "confrontation, or undergoes an emotional shift, the reader must "
                "experience it in real time through action, dialogue, and sensory "
                'detail -- not read a compressed report. "She spent three days '
                'investigating and eventually discovered the truth" is a summary; '
                "the investigation IS the scene."
            ),
            "dimension": "craft",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                'Entire investigation compressed: "dozens of witnesses," "several '
                'promising leads," "a pattern emerged." Reader told things happened '
                "but never allowed to witness them."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        {
            "rule": (
                "Deduct 1.5 points if the narrator explicitly names a character's "
                "emotion when the scene's action already conveys it. 'She felt a surge "
                "of anger' after a betrayal, 'relief flooded through her' when danger "
                "passes -- these are the narrator doing the reader's job. If the "
                "emotion isn't clear from the action, the action needs rewriting, "
                "not a label."
            ),
            "dimension": "craft",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                "Slammed door, shattered mug, face-down wedding photo already convey "
                'devastation -- then "A profound sense of loss settled over him." '
                "Delete the last sentence and the passage improves."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── genre_promise (2 new) ──
        {
            "rule": (
                "Deduct 1.5 points if the passage substitutes vague atmospheric language "
                "for the specific emotional payload the genre demands. Horror must create "
                'dread through concrete wrongness, not "an eerie feeling." Mystery must '
                "create puzzle-engagement through specific clues, not "
                '"a nagging sense." Romance must create yearning through specific '
                'chemistry, not "an undeniable connection."'
            ),
            "dimension": "genre_promise",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                '"The basement felt wrong somehow. An oppressive quality to the darkness. '
                'She could feel it in her bones." Every sentence describes a feeling but '
                "nothing concrete is actually wrong."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        {
            "rule": (
                "Deduct 1.5 points if the passage deploys a recognized genre trope "
                "(mentor's death, love triangle, ticking clock, traitor reveal) exactly "
                "as the reader would predict, without complication, irony, or genuine "
                "cost. Tropes are tools -- when used, they must be executed with enough "
                'specificity and surprise that the reader thinks "yes, but not like THAT."'
            ),
            "dimension": "genre_promise",
            "rule_type": "deduction",
            "penalty_points": 1.5,
            "scope": {"level": "universal"},
            "examples": [
                "Wizard with twinkling eyes gives chosen boy a dead father's journal. "
                "Every element at exact median execution -- could be slotted into any "
                "fantasy novel unchanged."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
    ]

    result = db.db.editorial_rules.insert_many(rules)
    print(f"Inserted {len(result.inserted_ids)} rules")

    # Verify final counts
    from collections import Counter
    all_rules = list(db.db.editorial_rules.find())
    dims = Counter(r.get("dimension") for r in all_rules)
    print("\nFinal rule counts by dimension:")
    for dim, count in sorted(dims.items()):
        print(f"  {dim}: {count}")
    print(f"Total: {len(all_rules)}")


if __name__ == "__main__":
    main()
