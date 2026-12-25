"""Start N isolated Blue Pencil installs on this machine.

Blue Pencil is single-user and local-first, so N simulated writers means N
separate backends, each with its own process and its own database. They share
only the machine, the MongoDB server and the meter.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List

import httpx

BACKEND = Path(__file__).resolve().parent.parent
DB_PREFIX = "bp_sim_"  # the only databases this package ever creates


@dataclass
class Install:
    index: int
    url: str
    db_name: str
    process: subprocess.Popen


@contextmanager
def running_installs(count: int, *, mongo_uri: str, meter_url: str, api_key: str,
                     run_id: str, log_dir: Path, base_port: int = 8101,
                     app_dir: Path = BACKEND) -> Iterator[List[Install]]:
    log_dir.mkdir(parents=True, exist_ok=True)
    installs: List[Install] = []
    logs = []
    try:
        for i in range(count):
            db_name = f"{DB_PREFIX}{run_id}_{i}"
            port = base_port + i
            env = {**os.environ,
                   "MONGO_URI": mongo_uri, "DB_NAME": db_name,
                   "AI_PROVIDER": "sdk", "ANTHROPIC_API_KEY": api_key,
                   "ANTHROPIC_BASE_URL": meter_url,
                   "NO_PROXY": "127.0.0.1,localhost",
                   "TRACING_ENABLED": "false"}
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
            log = (log_dir / f"install-{i}.log").open("w", encoding="utf-8")
            logs.append(log)
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app",
                 "--port", str(port), "--log-level", "warning"],
                cwd=app_dir, env=env, stdout=log, stderr=subprocess.STDOUT)
            installs.append(Install(i, f"http://127.0.0.1:{port}", db_name, proc))
        for inst in installs:
            _wait_healthy(inst)
        yield installs
    finally:
        for inst in installs:
            inst.process.terminate()
        for inst in installs:
            try:
                inst.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                inst.process.kill()
        for log in logs:
            log.close()


def _wait_healthy(inst: Install, timeout: float = 40) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if inst.process.poll() is not None:
            raise RuntimeError(f"install {inst.index} exited at startup")
        try:
            body = httpx.get(f"{inst.url}/health", timeout=2, trust_env=False).json()
            if body["database"]["mongo"] == "connected":
                return
        except (httpx.HTTPError, KeyError, ValueError):
            pass
        time.sleep(0.25)
    raise RuntimeError(f"install {inst.index} never became healthy")
