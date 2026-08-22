"""Seed calibration examples from craft book research.

Usage:
    cd backend
    python -m scripts.seed_calibration_examples <username> <password>
"""
from __future__ import annotations

import sys

import requests

BASE_URL = "http://127.0.0.1:8000"

EXAMPLES = [
    {
        "passage": (
            "\"As you know, Dr. Chen, the quantum entanglement drive allows us to travel faster than light by folding "
            "space-time around the ship's hull. This technology, which was invented thirty years ago by the Prometheus "
            "Corporation, revolutionized interstellar travel and made colonies on Kepler-442b possible. Of course, the "
            "side effects include temporal displacement of up to six hours, which is why we all wear chronometric "
            "stabilizers on our wrists.\" Dr. Chen nodded. \"Yes, and as you're also aware, Commander, the drive "
            "consumes helium-3 at a rate of forty kilograms per light-year, which is why our fuel reserves are critical.\""
        ),
        "dimension": "craft",
        "score": 3.0,
        "annotation": (
            "Classic 'As you know, Bob' \u2014 two characters telling each other things they both already know purely for "
            "the reader's benefit. Card identifies this as the most common SF prose failure. The dialogue is wooden, no "
            "character voice distinguishes the speakers, and the information delivery kills any narrative momentum. Real "
            "people don't explain their own technology to each other."
        ),
        "genre": "Science Fiction",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "How to Write Science Fiction and Fantasy - Orson Scott Card",
        },
    },
    {
        "passage": (
            "The signal had been there for eleven years. Not hidden \u2014 sitting in the public archive, catalogued and "
            "timestamped, available to anyone with a student account and a search query. Yuki had found it on a Tuesday "
            "afternoon between grading papers and reheating soup. Three minutes of structured noise from Gliese 667C, "
            "repeating every ninety-two hours with a drift pattern that ruled out pulsars, magnetars, and every natural "
            "source in the database. She'd checked. She'd checked again. She'd written the query four different ways, "
            "convinced she'd misformatted the filter. Then she'd closed her laptop and stared at the wall for a very long "
            "time, because the worst part wasn't the signal. The worst part was that the archive logged every access, and "
            "in eleven years, forty-three people had downloaded that file. Forty-three people had seen exactly what she was "
            "seeing. And not one of them had said a word."
        ),
        "dimension": "structure_tension",
        "score": 8.0,
        "annotation": (
            "Demonstrates the Analog/Asimov principle of pacing a conceptual revelation like a thriller paces action. The "
            "tension escalates not through physical danger but through layered disclosure \u2014 the signal exists, it's real, "
            "it's been checked, it's been there for years, others have seen it. The final beat reframes the discovery as a "
            "conspiracy of silence, turning an idea-story into a paranoia-story. Structure creates the dread."
        ),
        "genre": "Science Fiction",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Writing Science Fiction & Fantasy - Editors of Analog & Asimov's",
        },
    },
    {
        "passage": (
            "The market at Sublevel Nine smelled the way all markets smell \u2014 of meat and overripe fruit and the sweat "
            "of people carrying things \u2014 except here the meat had been printed two hours ago and still hummed faintly "
            "with the resonance of its molecular assembly, and the fruit grew on vines that had been genewritten to thrive "
            "under ultraviolet, so their skins were black and their flesh was the colour of a bruise healing. The vendors "
            "called out in Tagalog and Mandarin and a creole that had grown up in the sublevel like moss in a crack, and "
            "they accepted payment in calories, the only currency that meant anything when you lived inside a machine. A "
            "child ran past trailing a kite made from a decommissioned solar sail, and for a moment the light caught it "
            "and the whole corridor blazed silver, and everyone stopped and looked up, because even here, even now, beauty "
            "was an interruption people welcomed."
        ),
        "dimension": "genre_promise",
        "score": 9.0,
        "annotation": (
            "Fulfills VanderMeer's principle that world-building should emerge through sensory texture rather than "
            "explanatory narration. Every detail \u2014 printed meat that hums, black-skinned UV fruit, payment in calories, a "
            "kite from a solar sail \u2014 simultaneously builds the world AND tells a story about the people living in it. "
            "The genre promise is fully delivered: this is unmistakably science fiction from the first line, yet it reads as "
            "human experience rather than technical specification. The final image elevates the passage from world-building "
            "to theme."
        ),
        "genre": "Science Fiction",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Wonderbook - Jeff VanderMeer",
        },
    },
    {
        "passage": (
            "The river had a name, but Asha had been warned not to speak it after dark. So she knelt on the wet stones "
            "and said nothing, and the river said nothing back, and between the two silences an understanding was reached. "
            "She dipped the clay jar beneath the surface and felt the current press against her wrist like a hand testing "
            "whether she could be trusted. The water that filled the jar was not cold. It was not warm. It was the "
            "temperature of patience. She stoppered it with wax and wool and carried it home against her chest, where it "
            "hummed in a register too low for hearing but not too low for bone."
        ),
        "dimension": "voice_originality",
        "score": 9.0,
        "annotation": (
            "Le Guin's central argument: the prose itself must embody a different relationship to reality. This passage "
            "never declares 'magic' \u2014 the river's sentience is conveyed entirely through how the language behaves. 'The "
            "temperature of patience' and 'too low for hearing but not too low for bone' are not metaphors decorating a "
            "mundane scene; they are the literal texture of a world where rivers negotiate. The voice is precise, not "
            "ornate \u2014 genuine clarity rather than Le Guin's 'fake plainness.' Style is doing all the fantasy work."
        ),
        "genre": "Fantasy",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "From Elfland to Poughkeepsie - Ursula K. Le Guin",
        },
    },
    {
        "passage": (
            "Kael walked through the forest. The trees were old and tall and there was magic in them. He could feel it. "
            "He kept walking. There was a castle in the distance and it looked pretty impressive. It had towers and stuff. "
            "He figured that was where he needed to go, so he headed that way. His sword was heavy on his back. He'd "
            "gotten it from the old wizard, who said it was special. The forest was quiet. Too quiet, maybe. He didn't "
            "really know what to expect but he was pretty sure something bad was going to happen soon. That was just how "
            "these things went."
        ),
        "dimension": "craft",
        "score": 2.5,
        "annotation": (
            "Le Guin's 'fake plainness' \u2014 prose that appears simple but is actually just imprecise and lazy. 'There was "
            "magic in them. He could feel it.' tells us nothing about what kind of magic or how it feels. 'Towers and "
            "stuff' and 'pretty impressive' are the voice of a bored narrator, not a character in a living world. 'That "
            "was just how these things went' breaks the fictional dream entirely by acknowledging genre convention. Every "
            "sentence is vague where it should be specific, flat where it should be vivid. The fantasy trappings (forest, "
            "castle, sword, wizard) are present but the prose fails to make any of them real."
        ),
        "genre": "Fantasy",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "From Elfland to Poughkeepsie - Ursula K. Le Guin",
        },
    },
    {
        "passage": (
            "The cartographer's guild had mapped everything west of the Pale except the Thorn District, and when Senne "
            "asked why, the guildmaster showed her the drawer where they kept the attempts. Fourteen maps, each in a "
            "different hand, each stopping at the same street. Not at a wall or a gate \u2014 the street simply ended on the "
            "paper, the ink trailing off in a way that didn't look like a pen running dry. It looked like the pen had "
            "refused. The most recent map was nine years old. The cartographer who'd drawn it was still alive and working, "
            "but she mapped coastlines now, only coastlines, and she worked in rooms with many windows and she never "
            "closed her eyes when she blinked."
        ),
        "dimension": "genre_promise",
        "score": 8.0,
        "annotation": (
            "VanderMeer's principle that strategic omission creates more power than exhaustive description. The Thorn "
            "District is never described \u2014 we never learn what's there. Instead, the passage shows its effect on people "
            "who tried to document it: ink that trails off, a cartographer who won't close her eyes when she blinks. The "
            "horror is entirely implied. The genre promise is fulfilled not by showing the fantastic element but by showing "
            "the shape of its absence. The reader's imagination fills in something far worse than any explicit description "
            "could provide."
        ),
        "genre": "Fantasy",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Wonderbook - Jeff VanderMeer",
        },
    },
    {
        "passage": (
            "The Binding was simple, as all irreversible things are. Ren held the silver thread between her fingers and "
            "looked at her brother across the circle. He was fourteen and frightened and trying very hard not to be, which "
            "made him look exactly like their father, and that resemblance was the cruelest thing the evening had produced "
            "so far. If she completed the Binding, the blight would pass from him and into the stone, and he would live, "
            "and the stone would be buried in the grove where it would poison the soil for a generation. The grove where "
            "the village drew its water. The grove where her mother had taught her the names of every healing root she "
            "knew. Ren understood, with the clarity that arrives only when you are out of time, that this was not a choice "
            "between her brother and the grove. It was a choice between the person she was if she saved him and the person "
            "she was if she didn't, and she would have to live as one of those people for a very long time. She completed "
            "the Binding. She did not feel noble. She felt like someone who had just learned what she was willing to "
            "destroy, and she knew she would spend years deciding whether that knowledge was a gift or a wound."
        ),
        "dimension": "character_agency",
        "score": 9.0,
        "annotation": (
            "Pullman's principle that fantasy must be a vehicle for genuine moral exploration, and that stories must earn "
            "their emotion honestly. Ren's choice is not between good and evil but between two legitimate costs \u2014 the "
            "passage refuses to simplify the dilemma. Her agency is complete: she decides, she acts, and she owns the "
            "consequences. The final line denies catharsis on purpose. The reader is not told how to feel because the "
            "character herself doesn't know. The fantasy element (the Binding) exists to create a moral pressure that "
            "couldn't exist in realism, which is exactly Pullman's argument for what fantasy is for."
        ),
        "genre": "Fantasy",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Daemon Voices - Philip Pullman",
        },
    },
    {
        "passage": (
            "The waitress refilled his coffee without asking, which meant she'd noticed he wasn't eating. Harlan turned "
            "the mug in his hands and smiled at her, the kind of smile that was really a door closing, and she moved on. "
            "Across the diner, the man in the grey coat was reading a newspaper. He'd been reading it for forty minutes. "
            "He hadn't turned a page. Harlan knew this because he'd been counting, and he'd been counting because the man "
            "in the grey coat had come in ninety seconds after he had, which was either a coincidence or the kind of thing "
            "his former employer called \"a parallel arrival.\" The coffee was terrible. The parking lot had two exits. The "
            "restroom had a window, but it faced the highway and the drop was fifteen feet onto gravel. Harlan added cream "
            "to his coffee because that was what a person who was not calculating escape routes would do. The man in the "
            "grey coat turned a page."
        ),
        "dimension": "structure_tension",
        "score": 9.0,
        "annotation": (
            "Bell's principle that micro-tension must exist on every page \u2014 even in a scene where nothing physically "
            "happens. No one speaks, no one moves aggressively, yet every sentence carries threat through subtext. The POV "
            "character's hyper-awareness (counting page turns, timing arrivals, cataloguing exits) tells us everything about "
            "who he is and what he fears without a line of backstory. The final sentence \u2014 the man turning a page \u2014 is "
            "simultaneously mundane and menacing because the prose has taught us to read it as a signal. Tension lives in "
            "the gap between ordinary action and the character's interpretation of it."
        ),
        "genre": "Thriller",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Conflict & Suspense - James Scott Bell",
        },
    },
    {
        "passage": (
            "Jack Steele was not a man who scared easily. He'd seen things in his twenty years with the Agency that would "
            "make most men lose sleep for the rest of their lives. But tonight was different. Tonight, something felt "
            "wrong. He could feel it in his gut \u2014 that sixth sense that had kept him alive in Beirut and Mogadishu and a "
            "dozen other hellholes he couldn't talk about. He checked his Glock 19, press-checked the chamber, and "
            "scanned the dark warehouse with the practiced eye of a man who had killed before and would kill again if "
            "necessary. The shadows held secrets. They always did. Somewhere in the darkness, a predator was waiting. But "
            "Jack Steele was a predator too."
        ),
        "dimension": "voice_originality",
        "score": 3.0,
        "annotation": (
            "Every element is borrowed from the genre's clich\u00e9 shelf: the tough-guy name, the mysterious Agency "
            "background, the list of exotic danger zones, the brand-name weapon, the 'gut feeling,' the predator metaphor. "
            "The voice is interchangeable with a thousand other thriller openings because it relies on type rather than "
            "specificity. 'Not a man who scared easily' tells us nothing \u2014 it's a claim without evidence. 'The shadows "
            "held secrets. They always did.' is portentous without content. Multiple essays in Patterson's 'Thriller' "
            "anthology warn against exactly this: mistaking genre furniture for actual voice. A distinctive thriller voice "
            "finds an original angle on danger, not a rehearsed one."
        ),
        "genre": "Thriller",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Thriller (anthology) - edited by James Patterson",
        },
    },
    {
        "passage": (
            "The envelope had been on her desk when she arrived Monday morning. No stamp, no postmark, no return address. "
            "Her name in block capitals, the kind of deliberate, anonymous printing that was itself a message: I know who "
            "you are. I know where you work. I chose not to be known. Inside was a single photograph of her daughter's "
            "school, taken from across the street, and on the back someone had written a time. Not a date. Just a time. "
            "3:15. She knew what happened at 3:15. Every parent knew what happened at 3:15. The photograph was three days "
            "old \u2014 she could tell by the position of the construction barrier on Elm Street, which the city had moved on "
            "Friday. Whoever sent it wanted her to know it was recent. Whoever sent it also wanted her to know they'd "
            "waited three days before delivering it, which meant the deadline wasn't urgency. The deadline was patience. "
            "They had been watching, and they wanted her to sit with that."
        ),
        "dimension": "genre_promise",
        "score": 8.5,
        "annotation": (
            "Child's principle that thriller prose withholds information within sentences, not just between chapters. Each "
            "detail in the envelope is revealed in sequence, each one escalating the threat: no return address, then a "
            "photo, then a specific target (the daughter's school), then a time, then evidence of surveillance, then "
            "evidence of deliberate delay. The reader assembles the threat in real time alongside the character. The prose "
            "never states 'she was terrified' \u2014 the genre promise is delivered through the reader's own mounting dread. "
            "The final move \u2014 reframing the three-day delay as intentional psychological warfare \u2014 transforms a threat "
            "into a demonstration of control, which is more frightening than the threat itself."
        ),
        "genre": "Thriller",
        "provenance": {
            "source_type": "craft_book",
            "source_name": "Thriller (anthology) - Lee Child essay",
        },
    },
]


def main():
    if len(sys.argv) < 3:
        print("Usage: python -m scripts.seed_calibration_examples <username> <password>")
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
        print(f"[{i}/{len(EXAMPLES)}] {example['genre']} / {example['dimension']} / score {example['score']}...", end=" ")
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
