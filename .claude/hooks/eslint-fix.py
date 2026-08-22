"""PostToolUse hook: auto-fix ESLint issues on edited frontend source files.

Receives the tool-call payload as JSON on stdin. Always exits 0 so a lint
failure never blocks the edit itself.
"""
import json
import subprocess
import sys
from pathlib import Path


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return

    file_path = (payload.get("tool_input") or {}).get("file_path") or ""
    normalized = file_path.replace("\\", "/")
    if "/frontend/src/" not in normalized:
        return
    if not normalized.endswith((".ts", ".tsx")):
        return

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    try:
        subprocess.run(
            f'npx eslint --fix "{file_path}"',
            shell=True,
            cwd=frontend_dir,
            capture_output=True,
            timeout=45,
        )
    except Exception:
        pass


if __name__ == "__main__":
    main()
