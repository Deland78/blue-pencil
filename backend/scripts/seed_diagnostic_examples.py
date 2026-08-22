"""Seed 6 calibration examples from flash-fiction diagnostic analysis.

Weak/strong pairs for FF2 (character compression), FF4 (subtext),
and FF7 (thematic development). Posted via API to dual-write to Hindsight.

Usage:
    cd backend
    python -m scripts.seed_diagnostic_examples <username> <password>
"""
from __future__ import annotations

import sys

import requests

BASE_URL = "http://127.0.0.1:8000"

EXAMPLES = [
    # ── FF2: Character Compression — weak ──
    {
        "passage": (
            "James had PTSD from the war. He had seen terrible things during his "
            "two tours of duty. He moved to a small town to escape the memories "
            "that haunted him. He was a quiet man who kept to himself. The other "
            "people in town didn't know much about his past, and he preferred it "
            "that way."
        ),
        "dimension": "character_agency",
        "score": 3.0,
        "annotation": (
            "Every detail is stated explicitly: PTSD, war, two tours, motive for "
            "moving, personality, social behavior. The character is described "
            "rather than revealed. Nothing here is specific enough to distinguish "
            "James from any other traumatized veteran in fiction. The reader "
            "receives a file summary instead of meeting a person. No object, "
            "mannerism, or action does the work of showing who he is."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF2 Character Compression",
        },
    },
    # ── FF2: Character Compression — strong ──
    {
        "passage": (
            "James flinched at the turkey platter's clatter, hand reaching for "
            "the phantom sidearm. His niece stared. He smiled at her — the quick, "
            "careful smile of a man who had practiced looking fine — and excused "
            "himself to the porch, where he stood with his back to the siding and "
            "watched the road until his breathing found a rhythm the night air "
            "would accept. He'd chosen this town for its population sign: 827 "
            "souls — small enough to hear rumours of strangers before meeting them."
        ),
        "dimension": "character_agency",
        "score": 8.5,
        "annotation": (
            "Character introduced entirely through revealing action: the flinch, "
            "the phantom reach, the practiced smile, the tactical choice of "
            "position (back to wall, watching the road). History is inferred, "
            "never stated — the reader diagnoses PTSD from behaviour without "
            "being told. The town choice (population sign) reveals his psychology "
            "through a specific, idiosyncratic detail that could only belong to "
            "this character. Every sentence does double duty: characterisation "
            "plus world-building."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF2 Character Compression",
        },
    },
    # ── FF4: Subtext Missing — weak ──
    {
        "passage": (
            "John never recovered from his divorce. He felt bitter about Maria "
            "leaving him for someone else. He still loved her, even after three "
            "years. Every time he saw a couple together, it reminded him of what "
            "he'd lost. He wondered if she ever thought about him. He doubted it. "
            "She had moved on, and he hadn't, and that was the hardest part."
        ),
        "dimension": "craft",
        "score": 3.0,
        "annotation": (
            "Zero subtext — every emotion named, every reaction explained. "
            "'Never recovered,' 'felt bitter,' 'still loved her,' 'reminded "
            "him,' 'wondered,' 'doubted,' 'hardest part' — the narrator does "
            "all the reader's interpretive work. There is no gap for the reader "
            "to fill, no iceberg beneath the surface. The passage reads as a "
            "psychological report rather than fiction. Nothing is implied; "
            "everything is announced."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF4 Subtext Missing",
        },
    },
    # ── FF4: Subtext Missing — strong ──
    {
        "passage": (
            "John twisted his wedding ring finger — a reflex unchanged by three "
            "years and the absence of metal. The man at the next table laughed, "
            "and John recognised the laugh before the face. He left cash on the "
            "counter, two dollars more than the bill, because the waitress had "
            "smiled at him without wanting anything and he hadn't known what to "
            "do with that."
        ),
        "dimension": "craft",
        "score": 8.5,
        "annotation": (
            "The divorce, the duration, the lingering attachment — all implied "
            "through a single gesture (twisting a bare finger). The laugh "
            "recognition suggests Maria has a new partner, but neither the name "
            "nor the relationship is stated. The overtip reveals emotional "
            "vulnerability: he is so unaccustomed to uncomplicated kindness that "
            "he doesn't know how to receive it. Every line creates a gap the "
            "reader fills with meaning. The iceberg effect is fully achieved — "
            "the visible tip implies enormous mass beneath."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF4 Subtext Missing",
        },
    },
    # ── FF7: Thematic Development — weak ──
    {
        "passage": (
            "After everything that had happened, Carl finally understood "
            "something important. Trust was the foundation of every relationship. "
            "Without it, nothing could be built. He had learned this the hard way, "
            "through years of keeping people at arm's length and wondering why he "
            "was always alone. Now he knew. He would have to open himself up if he "
            "wanted things to change."
        ),
        "dimension": "voice_originality",
        "score": 3.0,
        "annotation": (
            "Theme stated as thesis statement: 'Trust was the foundation of "
            "every relationship.' The narrator announces the lesson, explains "
            "the backstory, and prescribes the solution, leaving the reader "
            "nothing to discover. 'He finally understood' and 'Now he knew' are "
            "the hallmarks of didactic fiction — the character's epiphany is "
            "delivered as exposition rather than dramatised through action. The "
            "passage could be a self-help paragraph; nothing about it requires "
            "fiction as a vehicle."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF7 Thematic Development",
        },
    },
    # ── FF7: Thematic Development — strong ──
    {
        "passage": (
            "Carl handed her the combination to the safe where he kept his "
            "mother's letters, then turned away so he wouldn't see her expression. "
            "The safe had cost him more than the letters were worth to anyone else, "
            "which was the point — the lock was never about theft. He heard her "
            "dial the numbers, heard the click, heard the small intake of breath "
            "that meant she understood what the letters were, and he stood at the "
            "window with his hands in his pockets and his shoulders set against "
            "the possibility that she might say something kind."
        ),
        "dimension": "voice_originality",
        "score": 9.0,
        "annotation": (
            "Trust as theme is never named — it is enacted. Handing over the "
            "combination is an act of vulnerability; turning away is the cost. "
            "The detail that the safe was more expensive than the letters reveals "
            "that protection, not value, was the point — which reframes trust as "
            "the deliberate dismantling of one's own defences. The final image "
            "(shoulders set against kindness) shows a man who finds receiving "
            "trust harder than extending it. Theme emerges from character action "
            "and object, not narrator commentary. The reader arrives at the "
            "meaning through inference, which makes it stick."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Flash Fiction Diagnostics — FF7 Thematic Development",
        },
    },
]


def main():
    if len(sys.argv) < 3:
        print("Usage: python -m scripts.seed_diagnostic_examples <username> <password>")
        sys.exit(1)

    username, password = sys.argv[1], sys.argv[2]

    # Get token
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

    # Post examples
    created = 0
    failed = 0
    for i, example in enumerate(EXAMPLES, 1):
        print(
            f"[{i}/{len(EXAMPLES)}] {example['dimension']} / "
            f"score {example['score']}...",
            end=" ",
        )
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
