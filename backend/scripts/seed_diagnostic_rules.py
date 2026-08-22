"""Seed 4 editorial rules from flash-fiction diagnostic analysis.

Addresses gaps identified by comparing FF1-FF9 diagnostic states against
existing dimension coverage:
  - FF3: Beginning/ending frame (structure_tension)
  - FF6: Setting & sensory detail (craft)
  - FF7: Thematic development (voice_originality)
  - FF9: Logical consistency (craft)

All deduction type, -2.0 penalty, universal scope.
"""
from datetime import datetime, timezone
from app.core.database import db


def main():
    db.connect()

    rules = [
        # ── FF3: Beginning/Ending Frame → structure_tension ──
        {
            "rule": (
                "Deduct 2 points if the passage's opening establishes an implicit "
                "promise (image, question, mood, or situation) that the closing "
                "neither fulfills nor meaningfully subverts. First and last beats "
                "must create a frame -- echo, transformation, or deliberate "
                "contrast -- so the reader feels a completed arc, not an arbitrary "
                "start and stop."
            ),
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "Opening establishes a character staring at a locked door they're "
                "afraid to open. Closing is an unrelated conversation about travel "
                "plans. The door is never revisited, referenced, or echoed -- the "
                "reader's expectation is simply abandoned."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── FF6: Setting & Sensory Detail → craft ──
        {
            "rule": (
                "Deduct 2 points if the passage engages only the visual sense or "
                "sets action in a generic, unspecified location. Setting must orient "
                "the reader in a specific place through at least two senses (sound, "
                "smell, texture, taste, temperature) and reveal character or theme "
                "through environmental detail -- not serve as an inert backdrop the "
                "scene could function without."
            ),
            "dimension": "craft",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "\"The coffee shop was busy. People sat drinking coffee.\" Only "
                "visual, entirely generic -- nothing anchors the reader in a "
                "particular place, nothing about the setting reveals character or "
                "mood, and deleting the description changes nothing about the scene."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── FF7: Thematic Development → voice_originality ──
        {
            "rule": (
                "Deduct 2 points if the passage states its theme through narrator "
                "commentary or character epiphany ('She realized that...', 'He "
                "understood now that...', 'It was then that she knew...') rather "
                "than embodying the theme through character action, object, and "
                "situation. Theme must emerge from the story; it must not be "
                "imposed on it."
            ),
            "dimension": "voice_originality",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "\"Carl realized that trust was essential for relationships.\" "
                "The narrator announces the theme as a conclusion. Compare: "
                "\"Carl handed her the combination to the safe where he kept "
                "his mother's letters, then turned away so he wouldn't see her "
                "expression.\" Same theme, embodied in action."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
        # ── FF9: Logical Consistency → craft ──
        {
            "rule": (
                "Deduct 2 points if the passage contains a logical consistency "
                "breach: physical impossibilities (timeline doesn't allow events "
                "as described), epistemic violations (characters acting on "
                "information they could not possess at that point in the story), "
                "or internal rules established earlier and then broken without "
                "acknowledgment. If the reader has to rationalize why something "
                "works, it doesn't work."
            ),
            "dimension": "craft",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [
                "\"She finished her shift at midnight, drove 30 miles home, "
                "cooked dinner, and was in bed by 12:15.\" The timeline is "
                "physically impossible. A character references a conversation "
                "that happened in a scene they weren't present for."
            ],
            "active": True,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
    ]

    result = db.db.editorial_rules.insert_many(rules)
    print(f"Inserted {len(result.inserted_ids)} diagnostic rules")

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
