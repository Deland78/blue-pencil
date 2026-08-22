"""Voice anchor prompt builders (Phase 5, docs/fdd.md §2.8).

Two cheap model surfaces feed the Voice rail:

- :func:`build_digest_prompt` — a one-line *style* digest of a writer-pasted
  passage. The passage itself is what injects into prompts; the digest is a
  human-facing summary only, so a wrong or missing digest is cosmetic.
- :func:`build_propose_prompt` — 1-3 candidate voice exemplars lifted VERBATIM
  from the writer's recent draft prose, each with its own one-line digest. These
  land in the review queue as ``proposed`` and nothing injects until approved.

Both return a single user-prompt string; the paired system prompt is the module
constant the service passes alongside it (canon_extraction idiom).
"""
from __future__ import annotations

DIGEST_SYSTEM = (
    "You are a prose stylist. Given one passage a writer chose as an exemplar of "
    "their own voice, name its style in a single compact line — diction, rhythm, "
    "and stance — so the writer recognizes it at a glance. No preamble, no "
    "scoring, no rewriting the passage."
)


def build_digest_prompt(text: str) -> str:
    """One-line style digest of a writer's voice exemplar. Returns STRICT JSON."""
    return f"""\
Summarize the STYLE of the passage below in a single line (roughly 3-10 words):
its diction, rhythm, and stance. Do not summarize the content — describe how it
is written, not what it says.

--- PASSAGE ---
{text}
--- END PASSAGE ---

Return STRICT JSON and nothing else: {{"digest": "<one-line style digest>"}}"""


PROPOSE_SYSTEM = (
    "You are a prose stylist helping a writer build a set of voice exemplars. "
    "From the writer's own recent draft you select the passages that most purely "
    "sound like them — the sentences a reader would recognize as this writer and "
    "no one else. You quote them VERBATIM (you never paraphrase the writer's "
    "prose) and you name each one's style in a line."
)


def build_propose_prompt(source_text: str) -> str:
    """Propose 1-3 voice exemplars lifted verbatim from recent draft prose.

    Each candidate's ``text`` must be an exact substring of the source so the
    writer can trust the exemplar is genuinely theirs (the service treats it as
    the ``source_quote`` provenance). Returns STRICT JSON.
    """
    return f"""\
Below is the writer's recent draft prose. Choose 1-3 short passages (each a few
sentences at most) that most distinctively sound like THIS writer — the strongest
exemplars of their voice. Quote each one VERBATIM from the draft — character for
character, no paraphrase, no ellipsis. For each, add a single-line style digest.

--- DRAFT ---
{source_text}
--- END DRAFT ---

Return STRICT JSON and nothing else:
{{"anchors": [
  {{"text": "<a verbatim passage from the draft>",
    "digest": "<one-line style digest of that passage>"}}
]}}
Choose fewer, higher-confidence exemplars over more. If the draft has no
distinctive voice yet, return {{"anchors": []}}."""
