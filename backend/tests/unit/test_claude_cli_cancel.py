"""Canceling a job must stop the claude CLI, not wait for it (and pay for it).

These run a real stand-in process rather than a mock: what matters is that the
process, and anything it started, is actually gone.
"""
import sys
import threading
import time

import pytest

from app.services import cancellation
from app.services.cancellation import JobCanceled
from app.services.claude_cli_provider import ClaudeCliProvider

# Stands in for ``claude -p``. Like the real CLI it can do its work in a child
# process; the child leaves a marker file if nothing killed it first.
_FAKE_CLI = """
import json, subprocess, sys
marker, delay = sys.argv[1], sys.argv[2]
prompt = sys.stdin.read()
child = "import sys, time; time.sleep(float(sys.argv[2])); open(sys.argv[1], 'w').close()"
subprocess.run([sys.executable, "-c", child, marker, delay])
print(json.dumps({"result": "read %d chars" % len(prompt), "is_error": False}))
"""


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    script = tmp_path / "fake_claude.py"
    script.write_text(_FAKE_CLI, encoding="utf-8")
    marker = tmp_path / "child-finished"
    ledger = []

    def build(delay, timeout=60):
        provider = ClaudeCliProvider(timeout=timeout)
        monkeypatch.setattr(provider, "_build_args", lambda **_k: [
            sys.executable, str(script), str(marker), str(delay)])
        monkeypatch.setattr(
            provider, "_record_ledger",
            lambda prompt, system, response, *a: ledger.append(response))
        return provider

    build.marker, build.ledger = marker, ledger
    return build


def _start_job(provider, flag, prompt="hi"):
    """Run one call on its own thread with a cancel flag bound, as a job does."""
    out = {}

    def work():
        cancellation.bind(flag)
        try:
            out["response"] = provider.chat(prompt)
        except BaseException as exc:  # JobCanceled is not an Exception
            out["raised"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread, out


def test_cancel_kills_the_cli_and_its_children(fake_cli):
    flag = threading.Event()
    provider = fake_cli(delay=8)
    thread, out = _start_job(provider, flag)
    time.sleep(2)

    canceled_at = time.monotonic()
    flag.set()
    thread.join(timeout=20)

    assert isinstance(out.get("raised"), JobCanceled)
    assert time.monotonic() - canceled_at < 4
    time.sleep(8)  # long enough for a surviving child to leave its marker
    assert not fake_cli.marker.exists()
    # The call was made and may have cost something: say so, without guessing.
    assert [(r.is_error, r.total_cost_usd) for r in fake_cli.ledger] == [(True, None)]


def test_a_canceled_job_never_starts_the_cli(fake_cli):
    flag = threading.Event()
    flag.set()
    thread, out = _start_job(fake_cli(delay=0), flag)
    thread.join(timeout=20)

    assert isinstance(out.get("raised"), JobCanceled)
    assert not fake_cli.marker.exists()
    assert fake_cli.ledger == []


def test_a_job_that_is_not_canceled_gets_its_reply(fake_cli):
    prompt = "a long manuscript. " * 20_000  # far past any pipe buffer
    thread, out = _start_job(fake_cli(delay=1), threading.Event(), prompt)
    thread.join(timeout=30)

    assert out["response"].content == f"read {len(prompt)} chars"
    assert not out["response"].is_error


def test_the_timeout_still_applies_inside_a_job(fake_cli):
    thread, out = _start_job(fake_cli(delay=8, timeout=2), threading.Event())
    thread.join(timeout=30)

    assert out["response"].is_error
    assert "timed out" in out["response"].content
