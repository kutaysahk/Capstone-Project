"""Run the executor harness as a plain subprocess (no Docker) for tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "docker" / "executor_harness.py"


def harness_env(root: Path) -> Dict[str, str]:
    dirs = {name: root / name for name in ("in", "data", "out", "xfer", "mpl")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "HARNESS_IN": str(dirs["in"]),
        "HARNESS_DATA": str(dirs["data"]),
        "HARNESS_OUT": str(dirs["out"]),
        "HARNESS_XFER": str(dirs["xfer"]),
        "MPLCONFIGDIR": str(dirs["mpl"]),
        "MPLBACKEND": "Agg",
    })
    return env


def write_task(root: Path, code: str, csv_name: Optional[str] = None, csv_bytes: Optional[bytes] = None) -> None:
    if csv_name is not None and csv_bytes is not None:
        (root / "data" / csv_name).write_bytes(csv_bytes)
    (root / "in" / "code.py").write_text(code, encoding="utf-8")
    task = {"attempt_id": "test", "data_file": csv_name}
    (root / "in" / "task.json").write_text(json.dumps(task), encoding="utf-8")


def run_once(root: Path, code: str, csv_name: Optional[str] = None, csv_bytes: Optional[bytes] = None,
             timeout: float = 120) -> Dict[str, Any]:
    """Run one attempt in --once mode and return the evidence dict."""
    env = harness_env(root)
    write_task(root, code, csv_name, csv_bytes)
    proc = subprocess.run([sys.executable, str(HARNESS), "--once"], env=env,
                          capture_output=True, text=True, timeout=timeout)
    assert proc.returncode == 0, f"harness exit {proc.returncode}\n{proc.stderr}"
    return json.loads((root / "xfer" / "evidence.json").read_text(encoding="utf-8"))


def run_daemon(root: Path, code: str, timeout: float = 120) -> Dict[str, Any]:
    """Start --daemon, wait for .ready, hand over the task, return evidence."""
    env = harness_env(root)
    proc = subprocess.Popen([sys.executable, str(HARNESS), "--daemon"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + timeout
    while not (root / "xfer" / ".ready").exists():
        assert proc.poll() is None, proc.stderr.read() if proc.stderr else "daemon died"
        assert time.monotonic() < deadline, "daemon never became ready"
        time.sleep(0.02)
    (root / "in" / "code.py").write_text(code, encoding="utf-8")
    (root / "in" / "task.json").write_text(json.dumps({"attempt_id": "d", "data_file": None}), encoding="utf-8")
    proc.wait(timeout=timeout)
    assert proc.returncode == 0
    return json.loads((root / "xfer" / "evidence.json").read_text(encoding="utf-8"))
