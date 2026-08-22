"""Spike: Validate --session-id + --resume maintains context across claude -p
calls, and --allowedTools "" works on Windows with shell=True.

Run:  cd backend && python -m tests.spike_session_id
"""
import json
import subprocess
import sys
import uuid

SESSION_ID = str(uuid.uuid4())


def call_claude(prompt: str, extra_args: list[str] | None = None) -> dict:
    """Run claude -p with given prompt and extra CLI args."""
    args = [
        "claude", "-p",
        "--output-format", "json",
        "--dangerously-skip-permissions",
        "--no-chrome",
        "--model", "haiku",
        "--effort", "low",
    ]
    if extra_args:
        args += extra_args
    args.append("-")  # read from stdin

    result = subprocess.run(
        args,
        input=prompt,
        capture_output=True,
        text=True,
        timeout=60,
        shell=True,  # needed on Windows for npm .cmd shims
    )

    if result.returncode != 0:
        print(f"  STDERR: {result.stderr.strip()[:300]}")
        return {"is_error": True, "result": result.stderr.strip()}

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"  RAW STDOUT: {result.stdout[:300]}")
        return {"is_error": True, "result": "JSON parse failure"}


def test_session_persistence() -> bool:
    """Call 1 uses --session-id to create a named session.
    Call 2 uses --resume to rejoin that session and recall context."""
    print("=" * 60)
    print("TEST 1: Session persistence via --session-id + --resume")
    print(f"  session_id = {SESSION_ID}")
    print("=" * 60)

    # -- Call 1: create a session with a known ID ---
    print("\nCall 1: Tell Claude a secret word (--session-id)...")
    r1 = call_claude(
        "Remember this secret word: FLAMINGO. Just confirm you got it.",
        extra_args=["--session-id", SESSION_ID],
    )
    content1 = r1.get("result", "")
    print(f"  is_error: {r1.get('is_error', False)}")
    print(f"  Result:   {content1[:150]}")
    print(f"  session:  {r1.get('session_id', 'N/A')}")

    if r1.get("is_error"):
        print("\n  SESSION PERSISTENCE: FAIL (call 1 errored)")
        return False

    # -- Call 2: resume that session ---
    print("\nCall 2: Ask Claude to recall it (--resume <session-id>)...")
    r2 = call_claude(
        "What was the secret word I told you?",
        extra_args=["--resume", SESSION_ID],
    )
    content2 = r2.get("result", "")
    print(f"  is_error: {r2.get('is_error', False)}")
    print(f"  Result:   {content2[:150]}")
    print(f"  session:  {r2.get('session_id', 'N/A')}")

    if r2.get("is_error"):
        print("\n  SESSION PERSISTENCE: FAIL (call 2 errored)")
        return False

    if "FLAMINGO" in content2.upper():
        print("\n  SESSION PERSISTENCE: PASS")
        return True
    else:
        print("\n  SESSION PERSISTENCE: FAIL (word not recalled)")
        return False


def test_allowed_tools_empty() -> bool:
    """Verify --allowedTools "" doesn't error on Windows with shell=True."""
    print("\n" + "=" * 60)
    print('TEST 2: --allowedTools "" on Windows')
    print("=" * 60)

    print("\nCall 3: Verify --allowedTools works...")
    r3 = call_claude(
        "Say hello in one sentence.",
        extra_args=["--allowedTools", ""],
    )
    content3 = r3.get("result", "")
    is_error = r3.get("is_error", False)
    print(f"  is_error: {is_error}")
    print(f"  Result:   {content3[:150]}")

    if not is_error:
        print("\n  --allowedTools '': PASS")
        return True
    else:
        print("\n  --allowedTools '': FAIL")
        print("  Fallback: use --disallowedTools instead")
        return False


def main():
    print("SPIKE: Validate --session-id + --resume and --allowedTools\n")

    pass1 = test_session_persistence()
    pass2 = test_allowed_tools_empty()

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"  Session persistence (--session-id + --resume): {'PASS' if pass1 else 'FAIL'}")
    print(f"  --allowedTools '':                             {'PASS' if pass2 else 'FAIL'}")

    if not pass1:
        print("\n  DECISION GATE: Session persistence FAILED.")
        print("  --session-id + --resume does NOT maintain context across -p calls.")
        print("  Alternative needed (e.g. prompt replay with prior context).")
        sys.exit(1)

    if not pass2:
        print("\n  NOTE: --allowedTools '' failed; use --disallowedTools fallback.")

    print("\n  All critical checks passed.")
    sys.exit(0)


if __name__ == "__main__":
    main()
