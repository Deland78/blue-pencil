"""Seed calibration examples batch 2: universal craft principles.

Usage:
    cd backend
    python -m scripts.seed_calibration_examples_batch2 <username> <password>
"""
from __future__ import annotations

import sys

import requests

BASE_URL = "http://127.0.0.1:8000"

EXAMPLES = [
    {
        "passage": (
            "Elena knew something was wrong the moment she walked in. She thought Marcus looked angry, but she wasn't "
            "sure if it was directed at her. She remembered the argument they'd had that morning and realized he was "
            "probably still upset about it. She wanted to say something to make it better, but she understood that "
            "sometimes silence was the best approach. She believed that if she gave him enough time, he would come "
            "around. She imagined how the evening might unfold and decided to make dinner as a peace offering."
        ),
        "dimension": "craft",
        "score": 2.5,
        "annotation": (
            "Violates Palahniuk's central rule: every sentence uses a 'thought verb' (knew, thought, remembered, "
            "realized, wanted, understood, believed, imagined, decided). The reader is told what Elena thinks and "
            "feels but never shown evidence. We never see Marcus's face, hear the silence in the room, or watch "
            "Elena's hands hesitate at the stove. The prose is a summary of an inner life rather than a dramatization "
            "of it. Palahniuk's prescription: eliminate every thought verb and replace it with sensory detail and "
            "physical action that lets the reader arrive at the emotion independently."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Nuts and Bolts: Thought Verbs - Chuck Palahniuk (LitReactor)",
        },
    },
    {
        "passage": (
            "The apartment smelled like cold coffee and the window Marcus always opened when he smoked indoors, even "
            "though he'd quit in January. His jacket was on the floor instead of the hook. Elena closed the door "
            "behind her and the sound was enormous in the quiet. Marcus was at the kitchen table with his back to her, "
            "turning his phone over and over on the surface \u2014 face up, face down, face up \u2014 the way he did when he "
            "was composing a text he wouldn't send. She hung her keys on the hook next to where his jacket should "
            "have been. She opened the refrigerator. She took out an onion and a knife and started chopping, because "
            "chopping was something her hands could do while the rest of her waited to find out what kind of evening "
            "this was going to be. Behind her, the phone stopped turning over."
        ),
        "dimension": "craft",
        "score": 8.5,
        "annotation": (
            "The same scene as the thought-verb example, rewritten following Palahniuk's method. Zero thought verbs. "
            "Every emotion is rendered through physical detail: the jacket on the floor (he didn't bother), the phone "
            "turning (composing unsent messages), the chopping (hands needing occupation while the mind can't settle). "
            "'The sound was enormous in the quiet' conveys tension without naming it. The final sentence \u2014 'the phone "
            "stopped turning over' \u2014 creates suspense through the absence of action. The reader feels Elena's anxiety, "
            "Marcus's anger, and the fragility of the evening without being told any of it."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Nuts and Bolts: Thought Verbs - Chuck Palahniuk (LitReactor)",
        },
    },
    {
        "passage": (
            "The nurse handed Grace the discharge papers and a plastic bag containing her mother's rings, her watch, "
            "and a cardigan that smelled like the lavender sachets she kept in every drawer. Grace signed the papers "
            "on a clipboard that someone had decorated with a sticker of a cartoon sun wearing sunglasses. She peeled "
            "the sticker off with her thumbnail while the nurse was looking away, rolled it into a ball, and dropped "
            "it in the trash on her way out. In the parking garage she sat in the driver's seat for eleven minutes "
            "because she'd looked at her phone when she got in and then looked at it again when she felt ready to "
            "drive. She put the plastic bag on the passenger seat and buckled the seatbelt around it, which was "
            "something she would never tell anyone she had done."
        ),
        "dimension": "character_agency",
        "score": 8.5,
        "annotation": (
            "Maass's 'delete the emotion' exercise executed precisely. The words grief, loss, sadness, love never "
            "appear. Instead: peeling off a cheerful sticker (rage at inappropriate brightness), eleven minutes "
            "measured by phone-checks (paralysis), buckling a seatbelt around a bag of belongings (tenderness she "
            "can't direct at the person anymore). The final clause \u2014 'which was something she would never tell anyone "
            "she had done' \u2014 is the third-level emotion Maass describes: beneath grief (first level) and tenderness "
            "(second level) lies private shame about the smallness of the gesture, which is the most human and "
            "specific feeling in the passage. Character agency expressed through involuntary inheritance."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "The Emotional Craft of Fiction - Donald Maass",
        },
    },
    {
        "passage": (
            "The boy ran. He ran past the gas station and the lot where they were building the new church and the "
            "field that still had last year's corn in it, dry and grey and leaning. He ran until running became just "
            "the sound of his breathing and the sound of his shoes and the sound of the blood in his own ears, and "
            "then he ran past that too, into the place where there was no sound at all, where his legs moved because "
            "they had been told to move and hadn't yet received the order to stop. He ran until the road turned to "
            "gravel and the gravel turned to dirt and the dirt turned to grass and the grass turned to nothing, and "
            "when he finally stopped he was standing at the edge of a river he didn't know the name of, breathing "
            "in a way that was closer to weeping than he would have admitted if anyone had been there to ask."
        ),
        "dimension": "voice_originality",
        "score": 8.5,
        "annotation": (
            "Le Guin's principle that the sound of prose should embody its meaning. The sentence structure mirrors "
            "the running \u2014 the repeated 'and' conjunctions create a breathless forward momentum that refuses to let "
            "the reader pause, exactly as the boy refuses to let himself stop. The landscape accumulates in rhythm "
            "(gas station, lot, field, corn) then dissolves (road to gravel to dirt to grass to nothing) \u2014 the prose "
            "literally runs out of world. The final clause breaks the rhythm with a subordinate construction that "
            "forces the reader to slow down, arriving at stillness with the boy. The emotional revelation ('closer "
            "to weeping') earns its power by arriving after the reader has been physically pulled through the "
            "running. Form and content are inseparable."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Steering the Craft - Ursula K. Le Guin",
        },
    },
    {
        "passage": (
            "After the funeral, everyone gathered at the house. Martin's brother took charge of the food, arranging "
            "casseroles on the counter in order of temperature, labelling each one with a strip of masking tape and "
            "a Sharpie. His sister sat on the porch swing and called everyone she could think of, even people who'd "
            "already heard, because the calling was the point, not the telling. His ex-wife washed dishes that were "
            "already clean. His daughter, who was nine, went from room to room checking that all the windows were "
            "locked, then checked them again. Martin sat in his father's chair \u2014 the one no one ever sat in \u2014 and "
            "read the junk mail. Every piece of it. An offer for gutter guards. A credit card with zero percent "
            "interest for twelve months. A catalogue for seeds. He read them the way his father would have, slowly, "
            "holding each one at arm's length because he'd never once thought to buy reading glasses and wasn't "
            "going to start now."
        ),
        "dimension": "character_agency",
        "score": 8.0,
        "annotation": (
            "Prose's method, drawn from Chekhov: reveal psychology through the specific actions people choose when "
            "they don't know what to do. No one's grief is named. Instead, each person's response IS their character "
            "\u2014 the brother controls (labelling casseroles), the sister connects (calling people who already know), "
            "the ex-wife performs (cleaning clean dishes), the daughter guards (checking locks twice). Martin's "
            "choice \u2014 reading junk mail in his father's chair, holding it at arm's length \u2014 is simultaneously the "
            "most mundane and the most devastating detail, because it's the unconscious adoption of a dead man's "
            "habits. The final clause reveals Martin isn't just grieving; he's becoming his father without deciding "
            "to. Character agency expressed through involuntary inheritance."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Reading Like a Writer - Francine Prose (Chekhov method)",
        },
    },
    {
        "passage": (
            "The translator's mother called every Sunday at four. When she stopped calling, the translator did not "
            "call her. This was not negligence. It was the language they had spoken for thirty years \u2014 the grammar "
            "of restraint her mother had taught her by example, where love was expressed through the weight of what "
            "you chose not to say. Her mother had never said \"I'm proud of you\" in any of the four languages she "
            "spoke fluently. She had said, \"You look thin, are you eating?\" which in her mother's dialect meant "
            "the same thing. So when the calls stopped, the translator understood that calling to ask why would be "
            "a violation of syntax. She booked a flight instead. She did not pack lightly. She packed the way you "
            "pack when you are not sure you are coming back, which is to say she packed almost nothing, because the "
            "things that mattered were already there."
        ),
        "dimension": "voice_originality",
        "score": 9.0,
        "annotation": (
            "Salesses argues that craft conventions are culturally constructed \u2014 'show don't tell' and 'conflict "
            "drives story' assume a Western, individualist narrative mode. This passage operates through restraint "
            "and indirection rather than confrontation. The tension is entirely in what isn't done (not calling, not "
            "saying 'I'm proud'). The extended metaphor of translation and grammar reframes a mother-daughter "
            "relationship as a linguistic system with its own rules. 'Are you eating?' meaning 'I'm proud' is the "
            "kind of cultural specificity Salesses advocates \u2014 craft that emerges from a particular world rather "
            "than a universal template. The packing contradiction at the end ('packed almost nothing' because what "
            "mattered was already there) delivers emotional weight through logical paradox rather than through "
            "named feeling."
        ),
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Craft in the Real World - Matthew Salesses",
        },
    },
]


def main():
    if len(sys.argv) < 3:
        print("Usage: python -m scripts.seed_calibration_examples_batch2 <username> <password>")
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
        print(f"[{i}/{len(EXAMPLES)}] {example['dimension']} / score {example['score']}...", end=" ")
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
