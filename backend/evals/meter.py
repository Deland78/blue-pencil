"""Local metering proxy for the Anthropic Messages API.

Every simulated install, eval call and judge call goes through this one process,
so ONE number bounds the whole run:

* ``--mode live`` forwards to api.anthropic.com and refuses any call that could
  push total spend past ``--budget`` (worst case is reserved up front and
  settled from the usage the API reports).
* ``--mode fake`` never leaves the machine. It streams canned, schema-shaped
  replies so the plumbing can be tested for free. Fake output says nothing about
  model quality, and every report built from it is labelled FAKE.

Run: ``python -m evals.meter --mode fake --port 8899``
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

import httpx

from evals.pricing import cost_usd, rates_for

UPSTREAM = "https://api.anthropic.com"
_FORWARD_HEADERS = ("x-api-key", "authorization", "anthropic-version",
                    "anthropic-beta", "content-type")


class Budget:
    """Reserve-then-settle spend accounting. ``spent + reserved`` never exceeds
    ``limit``, so concurrent calls cannot jointly overshoot."""

    def __init__(self, limit: float, state_path: Optional[Path] = None):
        self.limit = limit
        self.reserved = 0.0
        self.calls = 0
        self.refused = 0
        self._path = state_path
        self._lock = threading.Lock()
        self.spent = 0.0
        if state_path and state_path.exists():
            # A re-run continues the same tally: the cap covers every run that
            # shares this file, not one process.
            # Money that was still reserved when a run died counts as spent.
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.spent = float(saved["spent_usd"]) + float(saved["reserved_usd"])

    def reserve(self, amount: float) -> bool:
        with self._lock:
            if self.spent + self.reserved + amount > self.limit:
                self.refused += 1
                return False
            self.reserved += amount
            self._save()
            return True

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self.reserved -= reserved
            self.spent += actual
            self.calls += 1
            self._save()

    def _save(self) -> None:
        if self._path:
            # Swap a finished file in, so a crash can't leave a half-written tally.
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(
                {"spent_usd": self.spent, "reserved_usd": max(0.0, self.reserved)}))
            os.replace(tmp, self._path)

    def snapshot(self) -> dict:
        with self._lock:
            return {"limit_usd": self.limit, "spent_usd": round(self.spent, 6),
                    "reserved_usd": round(self.reserved, 6),
                    "calls": self.calls, "refused": self.refused}


def worst_case_cost(body: dict) -> Optional[float]:
    """Upper bound: every input char billed at 1 token per 2 chars at the
    cache-write rate, plus the full ``max_tokens`` of output. ``None`` when the
    model has no known price (such a call is refused, never guessed)."""
    rates = rates_for(body.get("model", ""))
    if rates is None:
        return None
    chars = len(json.dumps([body.get("system"), body.get("messages")],
                           ensure_ascii=False))
    tokens_in = chars // 2 + 500
    return (tokens_in * rates.cache_write
            + int(body.get("max_tokens") or 0) * rates.output) / 1e6


# --- fake replies ------------------------------------------------------------

def _from_schema(schema: dict, prompt: str):
    """Smallest value that satisfies a response schema."""
    if "anyOf" in schema:
        append = "new_blocks" in prompt or "continue" in prompt.lower()
        return _from_schema(schema["anyOf"][1 if append else 0], prompt)
    if "enum" in schema:
        return schema["enum"][-1]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = kind[0]
    if kind == "object":
        out = {k: _from_schema(v, prompt)
               for k, v in schema.get("properties", {}).items()}
        if "severity" in out:
            out["severity"] = "should"
        return out
    if kind == "array":
        return [_from_schema(schema["items"], prompt)]
    if kind == "integer":
        return 5
    if kind == "boolean":
        return False
    return "FAKE reply text."


def fake_text(body: dict) -> str:
    prompt = json.dumps(body.get("messages"), ensure_ascii=False)
    # Two tasks ask for JSON in the prompt instead of through a schema.
    if "cited_fact_ids" in prompt:
        return json.dumps({"answer": "FAKE", "cited_fact_ids": [], "in_canon": False})
    if "dismissed an AI turn" in prompt:
        return json.dumps({"category": "voice"})
    fmt = (body.get("output_config") or {}).get("format")
    if fmt:
        return json.dumps(_from_schema(fmt["schema"], prompt))
    return " ".join(["FAKE reply: the opening image is clear and the stakes "
                     "arrive a little late."] * 8)


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    budget: Budget
    mode: str
    delay: float
    log_path: Optional[Path]
    client: httpx.Client
    _log_lock = threading.Lock()

    def log_message(self, *args):  # quiet
        pass

    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/meter":
            return self._json(200, {"mode": self.mode, **self.budget.snapshot()})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
            return self._json(404, {"error": "meter only serves /v1/messages"})
        body = json.loads(raw)
        worst = worst_case_cost(body)
        if worst is None:
            return self._json(400, {"type": "error", "error": {
                "type": "invalid_request_error",
                "message": f"meter: no price known for {body.get('model')!r}"}})
        if not self.budget.reserve(worst):
            # 400, not 429: the SDK retries 429s, and a spent budget stays spent.
            return self._json(400, {"type": "error", "error": {
                "type": "invalid_request_error",
                "message": "meter: run budget reached"}})
        usage: dict = {}
        started = time.time()
        stop = None
        # If we lose the upstream before it reports usage, charge the worst case:
        # the cap must hold even when we cannot see the bill.
        actual = worst
        try:
            if self.mode == "fake":
                usage, stop = self._serve_fake(body)
            else:
                usage, stop = self._forward(raw, body)
            if usage:
                actual = cost_usd(body["model"], **usage)
            elif stop == "rejected":
                actual = 0.0
        except ConnectionError:
            stop = "client_closed"
        finally:
            self.budget.settle(worst, actual)
            self._log(body, usage, actual, stop, time.time() - started)

    def _log(self, body, usage, cost, stop, secs):
        if not self.log_path:
            return
        row = {"model": body.get("model"), "usage": usage, "cost_usd": cost,
               "stop_reason": stop, "secs": round(secs, 3),
               "max_tokens": body.get("max_tokens")}
        with self._log_lock, self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def _start_stream(self):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("connection", "close")
        self.end_headers()
        self.close_connection = True

    def _serve_fake(self, body):
        text = fake_text(body)
        tokens_in = len(json.dumps(body.get("messages"))) // 4
        usage = {"input_tokens": tokens_in, "output_tokens": len(text) // 4}
        self._start_stream()
        self.wfile.write(_sse("message_start", {
            "type": "message_start", "message": {
                "id": "msg_fake", "type": "message", "role": "assistant",
                "model": body["model"], "content": [], "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": tokens_in, "output_tokens": 1}}}))
        self.wfile.write(_sse("content_block_start", {
            "type": "content_block_start", "index": 0,
            "content_block": {"type": "text", "text": ""}}))
        pieces = [text[i:i + 24] for i in range(0, len(text), 24)]
        for piece in pieces:
            time.sleep(self.delay / max(1, len(pieces)))
            self.wfile.write(_sse("content_block_delta", {
                "type": "content_block_delta", "index": 0,
                "delta": {"type": "text_delta", "text": piece}}))
            self.wfile.flush()
        self.wfile.write(_sse("content_block_stop",
                              {"type": "content_block_stop", "index": 0}))
        self.wfile.write(_sse("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": usage["output_tokens"]}}))
        self.wfile.write(_sse("message_stop", {"type": "message_stop"}))
        self.wfile.flush()
        return usage, "end_turn"

    def _forward(self, raw, body):
        if not body.get("stream"):
            self._json(400, {"type": "error", "error": {
                "type": "invalid_request_error",
                "message": "meter: only streaming requests are forwarded"}})
            return {}, "rejected"
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() in _FORWARD_HEADERS}
        usage: dict = {}
        stop = None
        with self.client.stream("POST", UPSTREAM + self.path, content=raw,
                                headers=headers) as resp:
            if resp.status_code != 200:
                payload = resp.read()
                self.send_response(resp.status_code)
                for name in ("content-type", "retry-after", "request-id"):
                    if name in resp.headers:
                        self.send_header(name, resp.headers[name])
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return {}, "rejected"
            self._start_stream()
            for line in resp.iter_lines():
                self.wfile.write(line.encode() + b"\n")
                if not line:
                    self.wfile.flush()
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                seen = (event.get("message") or event).get("usage") or {}
                for src, dst in (("input_tokens", "input_tokens"),
                                 ("output_tokens", "output_tokens"),
                                 ("cache_read_input_tokens", "cache_read"),
                                 ("cache_creation_input_tokens", "cache_write")):
                    if seen.get(src) is not None:
                        usage[dst] = seen[src]
                stop = (event.get("delta") or {}).get("stop_reason") or stop
        # Usage is only final once the model stopped; an earlier cut-off would
        # under-count output, so fall back to the worst case.
        return (usage if stop else {}), stop


def serve(mode: str, port: int, budget: Budget, *, delay: float = 1.0,
          log_path: Optional[Path] = None) -> ThreadingHTTPServer:
    """Start the meter on a daemon thread and return the server."""
    handler = type("BoundHandler", (Handler,), {
        "mode": mode, "budget": budget, "delay": delay, "log_path": log_path,
        "client": httpx.Client(timeout=httpx.Timeout(600, connect=20)),
    })
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("fake", "live"), default="fake")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--budget", type=float, default=25.0)
    ap.add_argument("--delay", type=float, default=1.0,
                    help="seconds each fake reply takes to stream")
    args = ap.parse_args()
    serve(args.mode, args.port, Budget(args.budget), delay=args.delay)
    print(f"meter[{args.mode}] on 127.0.0.1:{args.port} pid={os.getpid()}")
    threading.Event().wait()


if __name__ == "__main__":
    main()
