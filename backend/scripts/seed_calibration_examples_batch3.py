"""Seed calibration examples batch 3: additional craft examples.

Usage:
    cd backend
    python -m scripts.seed_calibration_examples_batch3 <username> <password>
"""
from __future__ import annotations

import sys

import requests

BASE_URL = "http://127.0.0.1:8000"

EXAMPLES = [
    {
        "passage": (
            "I am not a generous person. I want to say that at the start so we can stop waiting for it to become "
            "relevant. When my sister called to tell me our mother was dying, I asked how long, and she said weeks, "
            "and I calculated the cost of changing my flight from Rome, and then I asked how our mother was feeling, "
            "in that order, and I am telling you the order because the order is the point. I flew home. I sat beside "
            "the bed. I held her hand because that is what you do, and I am not saying I didn't mean it, I am saying "
            "I noticed myself meaning it, which is not the same thing. My sister cried in the hallway. I brought her "
            "tea. The tea was a genuine act of love. The hand-holding I am less sure about, and I have thought about "
            "it every day for four years, which is either evidence of guilt or evidence of a woman who would rather "
            "examine her own cruelty than do the simpler thing and just be sad."
        ),
        "dimension": "voice_originality",
        "score": 9.0,
        "genre": "Literary Fiction",
        "annotation": (
            "Stein's principle that great prose is 'deliberately oblique' \u2014 the narrator circles the truth rather "
            "than stating it, yet every sentence lands with precision. The voice is utterly distinctive: self-aware, "
            "self-incriminating, refusing the comfort of either confession or justification. 'I noticed myself meaning "
            "it, which is not the same thing' is a line that could only come from this specific consciousness. The "
            "unreliable narrator earns trust through honesty about dishonesty. No other character in fiction sounds "
            "like this \u2014 the voice IS the story, and it could not be paraphrased without being destroyed."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Stein on Writing - Sol Stein",
        },
    },
    {
        "passage": (
            "The rain started while they were standing outside the restaurant arguing about who would pay for the "
            "cab. He took off his jacket and held it over her head, which she allowed for exactly four seconds before "
            "stepping out from under it. \"I have my own jacket,\" she said, even though she didn't. He put his jacket "
            "back on. It was warm from her. Neither of them mentioned this. They walked to the subway instead of "
            "taking the cab, because the argument about the cab had made the cab impossible, and they walked with the "
            "specific distance between them that is not close enough to touch accidentally but not far enough to be "
            "mistaken for strangers. At the platform she said, \"This is me,\" meaning the uptown train, and he said, "
            "\"Right,\" meaning something else entirely, and she watched him not say it, and the train came, and she "
            "got on. She stood at the door as it closed and he raised one hand \u2014 not a wave, just a hand, open, "
            "like a person showing they were unarmed \u2014 and she pressed two fingers to the glass, which left a mark "
            "that would still be there tomorrow when someone else leaned against that door and didn't notice it at all."
        ),
        "dimension": "character_agency",
        "score": 9.0,
        "genre": "Romance",
        "annotation": (
            "Maass's technique of locating desire in the third level beneath the surface action. First level: two "
            "people saying goodbye. Second level: both want to stay but neither will say so. Third level: the grief "
            "of knowing that the gestures they're making (jacket, distance, hand on glass) are the most honest "
            "communication they're capable of, and it isn't enough. Every choice is an act of character \u2014 she steps "
            "out from under the jacket because accepting tenderness would mean admitting what's happening. He doesn't "
            "wave because a wave would be casual and this isn't casual. The fingerprint on the glass \u2014 which someone "
            "else won't notice tomorrow \u2014 is where the passage finds its real devastation: the evidence of intimacy "
            "is always invisible to everyone except the people who made it."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "The Emotional Craft of Fiction - Donald Maass",
        },
    },
    {
        "passage": (
            "\"How's the new apartment?\"\n\n"
            "\"It has a window.\"\n\n"
            "\"That's good.\"\n\n"
            "\"In the bedroom. Just the one.\"\n\n"
            "\"Natural light is important.\"\n\n"
            "\"Mom.\"\n\n"
            "\"What?\"\n\n"
            "\"You can say it.\"\n\n"
            "\"I'm saying I think natural light is important.\"\n\n"
            "\"You think I should move home.\"\n\n"
            "\"I think you should have a window in every room. I think everyone deserves that.\"\n\n"
            "\"I'm not moving home.\"\n\n"
            "\"I didn't ask you to. I asked about the apartment. Which has a window. One window. In the bedroom.\"\n\n"
            "\"It also has a door. Which locks. From the inside. Which is a feature my last apartment didn't have, "
            "so maybe we could talk about that instead.\"\n\n"
            "She was quiet for a long time. \"I didn't know that,\" she said. \"About the door.\"\n\n"
            "\"I know you didn't.\"\n\n"
            "\"You could have told me.\"\n\n"
            "\"You could have asked.\""
        ),
        "dimension": "craft",
        "score": 9.0,
        "annotation": (
            "Stein's principle that written dialogue should be 'deliberately oblique' \u2014 characters talk around the "
            "subject because the real conversation is too dangerous to have directly. Not a single line states what's "
            "actually being discussed: a daughter who left a dangerous living situation, a mother who feels guilty for "
            "not knowing. The window becomes a proxy for safety, autonomy, and maternal failure. 'I think everyone "
            "deserves that' is a mother who can't say 'I failed to protect you.' 'Which locks. From the inside.' "
            "detonates quietly \u2014 the reader understands everything without exposition. The final exchange ('You "
            "could have told me' / 'You could have asked') lands the emotional blow that the entire conversation has "
            "been building toward. No dialogue tags, no adverbs, no interior narration \u2014 the subtext carries everything."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Stein on Writing - Sol Stein",
        },
    },
]


def main():
    if len(sys.argv) < 3:
        print("Usage: python -m scripts.seed_calibration_examples_batch3 <username> <password>")
        sys.exit(1)

    username, password = sys.argv[1], sys.argv[2]

    print("Authenticating...")
    resp = requests.post(
        f"{BASE_URL}/auth/token",
        data={"username": username, "password": password},
    )
    if resp.status_code != 200:
        print(f"Auth failed ({resp.status_code}): {resp.text}")
        sys.exit(1)

    token = resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    created = 0
    failed = 0
    for i, example in enumerate(EXAMPLES, 1):
        dim = example["dimension"]
        score = example["score"]
        genre = example.get("genre", "Universal")
        print(f"[{i}/{len(EXAMPLES)}] {genre} / {dim} / score {score}...", end=" ")
        resp = requests.post(
            f"{BASE_URL}/calibration/examples",
            headers=headers,
            json=example,
        )
        if resp.status_code == 201:
            print("OK")
            created += 1
        else:
            print(f"FAILED ({resp.status_code}): {resp.text[:120]}")
            failed += 1

    print(f"\nDone: {created} created, {failed} failed out of {len(EXAMPLES)} total.")


if __name__ == "__main__":
    main()
