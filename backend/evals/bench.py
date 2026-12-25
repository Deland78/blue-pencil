"""Five concurrent installs with a year of history: how responsive is the app?

Free to run (fake meter). Compare two checkouts with ``--app-dir``:

    python -m evals.bench --mongo mongodb://127.0.0.1:27017 --app-dir ../../before/backend
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from pymongo import MongoClient

from evals.installs import BACKEND, Install, running_installs
from evals.meter import Budget, serve

WORDS = ("the tide pulled at the wharf while she counted boats and lied about "
         "the number because nobody else had bothered to look").split()


def _blocks(words: int) -> list:
    rng = random.Random(7)
    return [{"id": f"b{i:05d}", "type": "paragraph", "origin": "writer",
             "text": " ".join(rng.choices(WORDS, k=75)) + "."}
            for i in range(words // 75)]


def seed_history(mongo_uri: str, db_name: str, project_id: str,
                 jobs: int, events_per_job: int) -> None:
    database = MongoClient(mongo_uri)[db_name]
    now = datetime.now(timezone.utc)
    job_rows, event_rows, ledger_rows = [], [], []
    for j in range(jobs):
        jid = uuid.uuid4().hex
        ts = now - timedelta(hours=j + 1)
        job_rows.append({"_id": jid, "type": "table.turn", "project_id": project_id,
                         "params": {}, "status": "done", "created_at": ts,
                         "started_at": ts, "finished_at": ts, "result": None,
                         "error": None, "active": False})
        event_rows += [{"_id": uuid.uuid4().hex, "job_id": jid, "seq": s, "ts": ts,
                        "kind": "delta", "data": {"text": "x" * 80}}
                       for s in range(events_per_job)]
        ledger_rows.append({"_id": uuid.uuid4().hex, "ts": ts, "workflow": "table.editor",
                            "provider": "sdk", "model": "claude-opus-4-8",
                            "prompt": "p" * 8000, "system_prompt": "s" * 8000,
                            "output": "o" * 2000, "is_error": False,
                            "input_tokens": 4000, "output_tokens": 500,
                            "cost_usd": 0.03, "duration_ms": 9000,
                            "project_id": project_id, "job_id": jid,
                            "outcome": "accepted", "outcome_events": []})
    database.jobs.insert_many(job_rows)
    database.job_events.insert_many(event_rows)
    database.ledger_entries.insert_many(ledger_rows)


def _timed(samples: dict, name: str, call):
    t0 = time.perf_counter()
    resp = call()
    samples.setdefault(name, []).append((time.perf_counter() - t0) * 1000)
    resp.raise_for_status()
    return resp


def writer_session(inst: Install, mongo_uri: str, opts) -> dict:
    samples: dict = {}
    http = httpx.Client(base_url=inst.url, timeout=120, trust_env=False)
    pid = http.post("/projects/", json={
        "title": f"Bench {inst.index}", "description": "bench", "genre": ["Literary"],
        "target_audience": "Adult",
        "story_type": "short_story"}).raise_for_status().json()["id"]
    seed_history(mongo_uri, inst.db_name, pid, opts.jobs, opts.events)
    blocks = _blocks(15000)
    base = f"/projects/{pid}"
    http.put(f"{base}/manuscript", json={"blocks": blocks}).raise_for_status()
    opts.barrier.wait()
    for n in range(opts.rounds):
        _timed(samples, "open manuscript", lambda: http.get(f"{base}/manuscript"))
        blocks[n]["text"] += " Then rain."
        _timed(samples, "autosave", lambda: http.put(f"{base}/manuscript",
                                                     json={"blocks": blocks}))
        _timed(samples, "list projects", lambda: http.get("/projects/"))
        _timed(samples, "job tray", lambda: http.get("/jobs", params={"project_id": pid}))
        _timed(samples, "ledger page", lambda: http.get("/studio/ledger"))
        t0 = time.perf_counter()
        job = _timed(samples, "send message", lambda: http.post(
            f"{base}/table/turns", json={"text": "Is this opening working?",
                                         "addressed": "editor"})).json()["job_id"]
        first = None
        with http.stream("GET", f"/jobs/{job}/events") as stream:
            for line in stream.iter_lines():
                if first is None and line == "event: delta":
                    first = (time.perf_counter() - t0) * 1000
        samples.setdefault("first words appear", []).append(first)
        samples.setdefault("full reply", []).append((time.perf_counter() - t0) * 1000)
    return samples


def main() -> None:
    import threading

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mongo", default="mongodb://127.0.0.1:27017")
    ap.add_argument("--app-dir", type=Path, default=BACKEND)
    ap.add_argument("--writers", type=int, default=5)
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--jobs", type=int, default=2000)
    ap.add_argument("--events", type=int, default=40)
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--json", type=Path)
    opts = ap.parse_args()
    opts.barrier = threading.Barrier(opts.writers, timeout=180)

    run_id = "bench" + uuid.uuid4().hex[:6]
    meter = serve("fake", opts.port, Budget(1e9), delay=0.6)
    client = MongoClient(opts.mongo)
    merged: dict = {}
    names: list = []
    try:
        with running_installs(opts.writers, mongo_uri=opts.mongo, run_id=run_id,
                              meter_url=f"http://127.0.0.1:{opts.port}",
                              api_key="fake-key-local-meter-only",
                              log_dir=Path(tempfile.mkdtemp()),
                              app_dir=opts.app_dir.resolve()) as installs:
            names = [i.db_name for i in installs]
            with ThreadPoolExecutor(opts.writers) as pool:
                for result in pool.map(lambda i: writer_session(i, opts.mongo, opts), installs):
                    for key, vals in result.items():
                        merged.setdefault(key, []).extend(vals)
    finally:
        meter.shutdown()
        for name in names:
            client.drop_database(name)
    rows = {k: {"p50_ms": round(statistics.median(v), 1),
                "max_ms": round(max(v), 1), "n": len(v)} for k, v in merged.items()}
    print(f"{'action':<22}{'p50 ms':>10}{'max ms':>10}{'n':>5}")
    for name, r in rows.items():
        print(f"{name:<22}{r['p50_ms']:>10}{r['max_ms']:>10}{r['n']:>5}")
    if opts.json:
        opts.json.write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
