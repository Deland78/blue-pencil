"""Ten simulated writers use the app over HTTP, five at a time.

The openings, passages and requests are fixed in ``data/writers.json``. A model
plays each writer only for the reactions: what to say next, accept or decline,
and an exit survey. It sees what the app returned and how long it took, NOT the
screen, so the survey says nothing about layout or visual design. It is a way to
find problems early; it is not evidence of what real writers think.
"""
from __future__ import annotations

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from pymongo import MongoClient

from evals.installs import running_installs
from evals.tasks import WRITERS, blocks_of, quote_chip

PERSONA_MODEL = "claude-sonnet-5-6"
CONCURRENT = 5


def _obj(**props) -> dict:
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


_STR, _INT, _BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
REACT = _obj(thought=_STR, next_message=_STR)
DECIDE = _obj(why=_STR, accept=_BOOL)
SURVEY = _obj(
    easy_to_understand=_INT, useful=_INT, sounds_like_me=_INT, right_for_my_level=_INT,
    speed=_INT, helps_me_publish=_INT, would_use_again=_BOOL,
    best_moment=_STR, worst_moment=_STR, confusing=_STR, missing=_STR)
SCORES = [k for k, v in SURVEY["properties"].items() if v is _INT]


class Session:
    """One writer at one install."""

    def __init__(self, writer: dict, url: str, client, live: bool):
        self.w, self.client, self.live = writer, client, live
        self.http = httpx.Client(base_url=url, timeout=60, trust_env=False)
        self.log: list = []      # what the writer saw, in order
        self.steps: list = []    # timing and outcome per action
        self.pid = ""

    # -- the writer --------------------------------------------------------
    def persona(self, question: str, schema: dict) -> dict:
        w = self.w
        system = (
            f"You are role-playing a writer testing an AI editing app. Age {w['age']}. {w['who']} "
            f"Goal: {w['goal']} Stay in character: vocabulary, patience and interests of that "
            "person. You are not being polite to the makers. Say what actually bothered you, "
            "point to the exact moment, and give middling or low scores when they are deserved. "
            "Judge only what is in the session below; you have not seen the screen design.")
        body = ("Your story:\n" + "\n\n".join(w["text"]) + "\n\nThe session so far:\n"
                + "\n\n".join(self.log) + "\n\n" + question)
        with self.client.messages.stream(
            model=PERSONA_MODEL, max_tokens=6000, system=system,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": body}],
        ) as stream:
            message = stream.get_final_message()
        return json.loads("".join(b.text for b in message.content if b.type == "text"))

    # -- the app -----------------------------------------------------------
    def call(self, method: str, path: str, **kw):
        resp = self.http.request(method, path.replace("{p}", f"/projects/{self.pid}"), **kw)
        resp.raise_for_status()
        return resp.json()

    def job(self, name: str, path: str, body: dict | None = None, *, cancel=False) -> dict:
        t0 = time.time()
        return self.watch(name, self.call("POST", path, json=body or {})["job_id"], t0,
                          cancel=cancel)

    def watch(self, name: str, job_id: str, t0: float, *, cancel=False) -> dict:
        """Follow a job to its end and record how it went."""
        first = None
        with self.http.stream("GET", f"/jobs/{job_id}/events",
                              timeout=httpx.Timeout(60, read=900)) as events:
            for line in events.iter_lines():
                if line == "event: delta" and first is None:
                    first = time.time() - t0
                    if cancel:
                        self.http.post(f"/jobs/{job_id}/cancel").raise_for_status()
        row = self.call("GET", f"/jobs/{job_id}")
        self.steps.append({"step": name, "status": row["status"], "error": row.get("error"),
                           "first_words_secs": first and round(first, 2),
                           "secs": round(time.time() - t0, 2)})
        return row

    def turn(self, name: str, text: str, addressed: str, **extra) -> list:
        """Send a message; return the AI turns it produced."""
        seq = max([t["seq"] for t in self.call("GET", "{p}/table/turns")], default=0)
        self.log.append(f"[You wrote to the {addressed}]: {text}")
        self.job(name, "{p}/table/turns", {"text": text, "addressed": addressed, **extra})
        new = [t for t in self.call("GET", "{p}/table/turns", params={"after_seq": seq})
               if t["speaker"] != "author"]
        waited = self.steps[-1]["secs"]
        for t in new:
            shown = t["text"] or json.dumps(
                {k: v for k, v in (t.get("payload") or {}).items()
                 if k in ("label", "matched_text", "new_text", "new_blocks", "text", "letter_md")},
                ensure_ascii=False)
            self.log.append(f"[{t['speaker']} ({t['kind']}), after {waited:.0f}s]: {shown}")
        return new

    def decide(self, turn: dict) -> None:
        kind = "pitch" if turn["kind"] == "riff_pitch" else "proposal"
        verdict = self.persona("Would you accept that suggested change into your story?", DECIDE)
        accept = verdict["accept"] if self.live else self.w["age"] % 2 == 1
        verb = ("take" if kind == "pitch" else "accept") if accept else "decline"
        t0 = time.time()
        done = self.call("POST", f"{{p}}/table/turns/{turn['seq']}/{kind}/{verb}")
        self.log.append(f"[You chose to {verb} it because]: {verdict['why']}")
        if done.get("job_id"):
            self.watch("draft from a pitch", done["job_id"], t0)
        if done.get("post_accept_job_id"):
            self.watch("after accepting (background)", done["post_accept_job_id"], t0)

    # -- the visit ---------------------------------------------------------
    def run(self) -> dict:
        w = self.w
        try:
            self._visit()
            error = None
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}".split("\n")[0][:300]
        survey = None
        try:
            survey = self.persona(
                "The session is over. Fill in the exit survey. Scores are 1 (bad) to 5 (great).",
                SURVEY)
        except Exception as exc:
            error = error or f"survey: {type(exc).__name__}: {exc}"[:400]
        return {"writer": w["id"], "age": w["age"], "error": error, "steps": self.steps,
                "survey": survey, "transcript": self.log}

    def _visit(self) -> None:
        w = self.w
        self.pid = self.call("POST", "/projects/", json={
            "title": w["title"], "description": w["concept"], "genre": w["genre"],
            "target_audience": w["audience"], "story_type": w["type"]})["id"]
        read_at = self.call("GET", "{p}/story/concept")["updated_at"]
        self.call("PUT", "{p}/story/concept/blocks", json={
            "blocks": blocks_of([w["concept"]]), "expected_updated_at": read_at})
        self.call("PUT", "{p}/manuscript", json={"blocks": blocks_of(w["text"])})
        self.log.append("[You pasted in your story and its concept.]")

        self.turn("ask the editor", w["ask"], "editor", quotes=[quote_chip(w)])
        reply = self.persona("What do you say next to the editor and co-writer? One short message, "
                             "in your own voice.", REACT)
        self.turn("ask both", reply["next_message"], "both")
        for t in self.turn("show me the fix", w["fix"], "writer", quotes=[quote_chip(w)],
                           request={"mode": "proposal"}):
            if t["kind"] == "proposal":
                self.decide(t)
        getattr(self, "_" + w["extra"])()
        self.job("ask for a read", "{p}/table/letter")
        letters = [t for t in self.call("GET", "{p}/table/turns") if t["kind"] == "letter"]
        if letters:
            review = self.call("GET", f"{{p}}/reviews/{letters[-1]['payload']['review_id']}")
            notes = "\n".join(f"- {i['severity']}: {i['summary']}" for i in review.get("issues", []))
            self.log.append(f"[Editor's letter, after {self.steps[-1]['secs']:.0f}s]: "
                            f"{review.get('letter_md')}\nMargin notes:\n{notes}")

    def _concept_letter(self):
        self.job("read of the concept", "{p}/table/letter", {"basis": "concept"})

    def _riff(self):
        pitches = [t for t in self.turn("riff", "Kick this around for me.", "both",
                                        quotes=[quote_chip(self.w)], request={"mode": "riff"})
                   if t["kind"] == "riff_pitch"]
        if pitches:
            self.decide(pitches[0])

    def _append(self):
        for t in self.turn("continue from here", "Continue from here.", "writer",
                           request={"mode": "append"}):
            if t["kind"] == "append_proposal":
                self.decide(t)

    def _cancel(self):
        self.log.append("[You asked a question, then pressed Cancel.]")
        self.job("cancel a reply", "{p}/table/turns",
                 {"text": "Actually, tell me about the coat.", "addressed": "both"}, cancel=True)
        self.log.append(f"[The app stopped {self.steps[-1]['secs']:.0f}s after you sent it.]")

    def _dismiss(self):
        seq = [t["seq"] for t in self.call("GET", "{p}/table/turns") if t["speaker"] == "writer"
               and t["kind"] == "text"][-1]
        self.call("POST", f"{{p}}/table/turns/{seq}/dismiss", json={"reason": "doesn't sound like me"})
        self.log.append("[You dismissed the writer's reply: doesn't sound like me.]")

    def _extract(self) -> list:
        self.job("pull facts", "{p}/canon/extract",
                 {"text": "\n\n".join(self.w["text"]), "source": "manuscript"})
        facts = self.call("GET", "{p}/canon/queue")["items"]
        self.log.append("[Facts it found for your story bible]:\n"
                        + "\n".join("- " + f["text"] for f in facts))
        for f in facts[:3]:
            self.call("POST", f"{{p}}/canon/queue/{f['id']}/approve")
        return facts

    def _ask_canon(self):
        if self._extract():
            t0 = time.time()
            ans = self.call("POST", "{p}/canon/ask",
                            json={"question": "What do we know about the main character?"})
            self.steps.append({"step": "ask the canon", "status": "done", "error": None,
                               "first_words_secs": None, "secs": round(time.time() - t0, 2)})
            self.log.append(f"[Story bible answer]: {ans['answer']}")

    def _crosscheck(self):
        facts = self._extract()
        if facts:
            self.job("crosscheck a fact", f"{{p}}/canon/facts/{facts[0]['id']}/crosscheck")
            last = self.call("GET", "{p}/table/turns")[-1]
            self.log.append(f"[Crosscheck result]: {json.dumps(last.get('payload'), default=str)[:1500]}")


def run(out_dir: Path, *, client, mongo_uri: str, meter_url: str, api_key: str,
        run_id: str, live: bool, pilot: bool = False) -> None:
    writers = list(WRITERS.values())
    if pilot:  # the writer whose visit makes the most AI calls
        writers = [w for w in writers if w["extra"] == "riff"][:1]
    sessions, ledger = [], []
    mongo = MongoClient(mongo_uri)
    for wave in range(0, len(writers), CONCURRENT):
        group = writers[wave:wave + CONCURRENT]
        names: list = []
        try:
            with running_installs(len(group), mongo_uri=mongo_uri, meter_url=meter_url,
                                  api_key=api_key, run_id=f"{run_id}{wave}",
                                  log_dir=out_dir / "server-logs") as installs:
                names = [i.db_name for i in installs]
                with ThreadPoolExecutor(len(group)) as pool:
                    sessions += pool.map(
                        lambda pair: Session(pair[0], pair[1].url, client, live).run(),
                        zip(group, installs))
            for writer, name in zip(group, names):
                for row in mongo[name].ledger_entries.find():
                    ledger.append({**row, "_id": str(row["_id"]), "writer": writer["id"]})
        finally:
            for name in names:
                mongo.drop_database(name)
        # Saved after every group: these replies may have cost money.
        (out_dir / "sessions.json").write_text(
            json.dumps(sessions, indent=1, ensure_ascii=False), encoding="utf-8")
        (out_dir / "ledger.jsonl").write_text("".join(
            json.dumps(row, default=str, ensure_ascii=False) + "\n" for row in ledger),
            encoding="utf-8")


def _pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else 0


def report(out_dir: Path) -> str:
    sessions = json.loads((out_dir / "sessions.json").read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in (out_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    out = ["## Simulated writers", "",
           "Played by a model that saw the app's replies and waiting times, not the screen. "
           "Use this to spot problems, not as evidence of real demand.", "",
           "| Writer | Age | " + " | ".join(s.replace("_", " ") for s in SCORES)
           + " | Again? | Session error |", "|---" * (len(SCORES) + 4) + "|"]
    for s in sessions:
        sv = s["survey"] or {}
        out.append(f"| {s['writer']} | {s['age']} | "
                   + " | ".join(str(sv.get(k, "–")) for k in SCORES)
                   + f" | {'yes' if sv.get('would_use_again') else 'no'} | {s['error'] or 'none'} |")
    out += ["", "### In their words", ""]
    for s in sessions:
        sv = s["survey"] or {}
        out.append(f"- **{s['writer']}, {s['age']}.** Best: {sv.get('best_moment')} Worst: "
                   f"{sv.get('worst_moment')} Confusing: {sv.get('confusing')} Missing: {sv.get('missing')}")
    out += ["", "### Actions", "", "| Action | Runs | Not finished | First words, median s "
            "| Total, median s | Slowest s |", "|---|---|---|---|---|---|"]
    steps: dict = {}
    for s in sessions:
        for st in s["steps"]:
            steps.setdefault(st["step"], []).append(st)
    for name, st in steps.items():
        firsts = [x["first_words_secs"] for x in st if x["first_words_secs"] is not None]
        bad = sum(x["status"] != ("canceled" if name == "cancel a reply" else "done") for x in st)
        out.append(f"| {name} | {len(st)} | {bad} | "
                   f"{f'{statistics.median(firsts):.2f}' if firsts else '–'} | "
                   f"{statistics.median(x['secs'] for x in st):.2f} | {max(x['secs'] for x in st)} |")
    out += ["", "## AI call log", "", "| Task | Model | Calls | Errors | Canceled | Cut off | Cost | p50 s "
            "| p95 s | Input read from cache | Kept / rejected |", "|---" * 11 + "|"]
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["workflow"], r["model"]), []).append(r)
    for (wf, model), g in sorted(groups.items(), key=lambda kv: -sum(r.get("cost_usd") or 0 for r in kv[1])):
        secs = [(r.get("duration_ms") or 0) / 1000 for r in g]
        read = sum(r.get("cache_read_tokens") or 0 for r in g)
        total = read + sum((r.get("input_tokens") or 0) + (r.get("cache_write_tokens") or 0) for r in g)
        costs = [r.get("cost_usd") for r in g]
        outcomes = [r.get("outcome") for r in g]
        canceled = sum(r.get("output") == "Canceled by the writer." for r in g)
        out.append(f"| {wf} | {model} | {len(g)} | "
                   f"{sum(bool(r.get('is_error')) for r in g) - canceled} | {canceled} | "
                   f"{sum(r.get('stop_reason') == 'max_tokens' for r in g)} | "
                   f"{'unknown' if None in costs else f'${sum(costs):.3f}'} | {_pct(secs, .5):.1f} | "
                   f"{_pct(secs, .95):.1f} | {read / total if total else 0:.0%} | "
                   f"{outcomes.count('accepted')} / {outcomes.count('dismissed')} |")
    out.append("")
    return "\n".join(out)
