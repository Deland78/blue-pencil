"""Seed the Resonance dimension (UAT round-2 #12) so it appears on the letter
scorecard immediately: one positive-guidance rule plus a spread of calibration
examples (high anchors + one low anchor).

The example passages are ORIGINAL prose written for calibration, each in the
REGISTER of a resonant literary turn named in its annotation (the Argos
recognition in the Odyssey; O'Connor's final-gesture grace; Tolkien's star above
the shadow). No source text is reproduced.

Idempotent: re-running is a no-op if a `resonance` rule already exists.

Usage:
    cd backend
    python -m scripts.seed_resonance_dimension
"""
from datetime import datetime, timezone

from app.core.database import db

DIM = "resonance"


def _now():
    return datetime.now(timezone.utc)


RULE = {
    "rule": (
        "Reward passages that mean more than the events they narrate -- where "
        "concrete, specific detail opens onto a larger truth and the ending "
        "delivers an EARNED revelation (a recognition, reversal, or moment of "
        "grace) that feels both surprising and inevitable. Penalize endings that "
        "merely resolve tidily, and any theme announced outright ('she realized "
        "that...') instead of embodied in action, image, and situation. The test "
        "is aftertaste: does the passage keep working on the reader after its last "
        "line, or evaporate the moment it ends?"
    ),
    "dimension": DIM,
    "rule_type": "positive_guidance",
    "scope": {"level": "universal"},
    "examples": [],
    "active": True,
}


EXAMPLES = [
    {
        "passage": (
            "Twenty years the dog had waited by the gate, and the men who fed him "
            "had long since stopped saying his name. When the stranger came up the "
            "road, ragged and stooped, the old hound lifted his head from the dust. "
            "He could not rise -- his legs had gone -- but the tail moved, once, "
            "twice, in the dirt, and his clouded eyes fixed on the one face he had "
            "never forgotten. The stranger turned away so the others would not see "
            "him weep. And the dog, having seen what he had waited to see, laid his "
            "head down and did not lift it again."
        ),
        "score": 9.0,
        "annotation": (
            "In the register of the recognition of the dog Argos, Odyssey Bk 17: "
            "twenty years of exile and return carried entirely in one animal's "
            "death. Nothing is stated; the whole weight of the homecoming lands in "
            "a tail moving twice in the dust. The events (a dog, a stranger) mean "
            "far more than themselves."
        ),
    },
    {
        "passage": (
            "She had spent her whole life certain of who deserved her kindness and "
            "who did not, and she had always kept the account balanced. So no one "
            "was more surprised than she was when, with the barrel leveled at her "
            "chest and her breath gone short, she reached out and laid her hand "
            "against the boy's cheek, the way she might have touched her own son, "
            "and told him he was one of her own. The gesture cost her everything "
            "and bought her nothing she could name. It was the first wholly honest "
            "thing she had done in years."
        ),
        "score": 9.0,
        "annotation": (
            "In the register of O'Connor's final-gesture grace: an unbidden moment "
            "of recognition offered at the edge of violence, to the unworthy, "
            "changing the meaning of the whole life behind it. The revelation is "
            "embodied in a gesture, never explained."
        ),
    },
    {
        "passage": (
            "For days there had been nothing over the wastes but smoke and the red "
            "underlight of the mountain, and he had carried the weight of it as "
            "though it were the only sky there would ever be. Then the wind tore a "
            "rent in the reek, and high above the ruin a single star burned, cold "
            "and clear and utterly beyond the reach of the dark below. It did not "
            "warm him. It changed nothing he could touch. But the sight of it went "
            "through him like a blade, and he understood, for the first time in "
            "that country, that the shadow was a small thing and a passing one, and "
            "that there was a light it would never come near."
        ),
        "score": 8.0,
        "annotation": (
            "In the register of Tolkien's star glimpsed above the shadow: a small, "
            "distant light that changes nothing physical yet reframes the entire "
            "struggle. Meaning arrives through a concrete image, not a statement."
        ),
    },
    {
        "passage": (
            "After the argument, Dana drove to the lake and sat on the hood of her "
            "car until the sun went down. She thought about everything that had "
            "happened, and she realized that family was the most important thing of "
            "all, and that she should call her sister. So she did, and they made "
            "up, and she felt much better. As she drove home she understood that "
            "forgiveness had been the answer she was looking for the whole time."
        ),
        "score": 3.0,
        "annotation": (
            "Low anchor: the events resolve neatly and the theme is announced "
            "outright ('she realized that family was the most important thing') "
            "rather than embodied. Nothing is left unsaid, nothing lingers -- the "
            "passage evaporates at its last line."
        ),
    },
]


def main():
    db.connect()

    if db.db.editorial_rules.count_documents({"dimension": DIM}) > 0:
        print(f"'{DIM}' rule already present -- nothing to seed (idempotent).")
        return

    rule = {**RULE, "created_at": _now(), "updated_at": _now()}
    db.db.editorial_rules.insert_one(rule)

    examples = [
        {
            **ex,
            "dimension": DIM,
            "provenance": {
                "source_type": "ai_proposed",
                "source_name": "Resonance calibration anchor (GW 3.8 R2)",
            },
            "created_at": _now(),
            "updated_at": _now(),
        }
        for ex in EXAMPLES
    ]
    result = db.db.calibration_examples.insert_many(examples)

    print(f"Seeded 1 '{DIM}' rule + {len(result.inserted_ids)} calibration examples.")
    rules_n = db.db.editorial_rules.count_documents({"dimension": DIM})
    ex_n = db.db.calibration_examples.count_documents({"dimension": DIM})
    print(f"'{DIM}' now has {rules_n} rule(s) and {ex_n} example(s).")


if __name__ == "__main__":
    main()
