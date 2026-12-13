"""Harness: Excel reading hook and several input files (DATA_PATHS)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pandas")

from harness_runner import HARNESS, harness_env  # noqa: E402


def run_with_files(root: Path, code: str, files: dict) -> dict:
    env = harness_env(root)
    for name, content in files.items():
        (root / "data" / name).write_bytes(content)
    (root / "in" / "code.py").write_text(code, encoding="utf-8")
    task = {"attempt_id": "m", "data_file": next(iter(files), None), "data_files": list(files)}
    (root / "in" / "task.json").write_text(json.dumps(task), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(HARNESS), "--once"], env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    return json.loads((root / "xfer" / "evidence.json").read_text(encoding="utf-8"))


def test_data_paths_lists_all_files(tmp_path):
    ev = run_with_files(tmp_path, "import os\nresult = [os.path.basename(p) for p in DATA_PATHS] + [os.path.basename(DATA_PATH)]\n",
                        {"nüfus.csv": b"a\n1\n", "gsyh.csv": b"b\n2\n"})
    assert ev["result"]["value"] == ["nüfus.csv", "gsyh.csv", "nüfus.csv"]
    assert len(ev["data_paths"]) == 2


def test_old_task_format_still_works(tmp_path):
    env = harness_env(tmp_path)
    (tmp_path / "data" / "a.csv").write_bytes(b"x\n1\n")
    (tmp_path / "in" / "code.py").write_text("result = [DATA_PATH.endswith('a.csv'), len(DATA_PATHS)]\n", encoding="utf-8")
    (tmp_path / "in" / "task.json").write_text(json.dumps({"attempt_id": "o", "data_file": "a.csv"}), encoding="utf-8")
    subprocess.run([sys.executable, str(HARNESS), "--once"], env=env, check=True, timeout=120)
    ev = json.loads((tmp_path / "xfer" / "evidence.json").read_text(encoding="utf-8"))
    assert ev["result"]["value"] == [True, 1]


def test_no_files_gives_empty_list(tmp_path):
    ev = run_with_files(tmp_path, "result = [DATA_PATH, DATA_PATHS]\n", {})
    assert ev["result"]["value"] == [None, []]


def _xlsx_bytes() -> bytes:
    pd = pytest.importorskip("pandas")
    pytest.importorskip("openpyxl")
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"İl": ["İstanbul  ", "İzmir"], "Nüfus": [15754053, 4504185]}).to_excel(writer, sheet_name="2025", index=False)
        pd.DataFrame({"İl": ["Ankara"], "Nüfus": [5910320]}).to_excel(writer, sheet_name="2024", index=False)
    return buffer.getvalue()


def test_read_excel_logged_single_and_all_sheets(tmp_path):
    code = (
        "import pandas as pd\n"
        "df = pd.read_excel(DATA_PATH, sheet_name='2025', header=0)\n"
        "sheets = pd.read_excel(DATA_PATH, sheet_name=None)\n"
        "result = int(df['Nüfus'].sum())\n"
    )
    ev = run_with_files(tmp_path, code, {"il.xlsx": _xlsx_bytes()})
    assert ev["status"] == "ok" and ev["result"]["value"] == 15754053 + 4504185
    logs = [c for c in ev["conversions"] if c["function"] == "read_excel"]
    assert len(logs) == 2
    assert logs[0]["shape"] == [2, 2] and logs[0]["columns"] == ["İl", "Nüfus"] and logs[0]["line_no"] == 2
    assert "sheet_name" in logs[0]["kwargs"]
    assert [s["sheet"] for s in logs[1]["sheets"]] == ["2025", "2024"]


def test_read_excel_error_logged_and_raised(tmp_path):
    pytest.importorskip("openpyxl")
    ev = run_with_files(tmp_path, "import pandas as pd\ndf = pd.read_excel(DATA_PATH, sheet_name='yok')\n",
                        {"il.xlsx": _xlsx_bytes()})
    assert ev["status"] == "exception" and ev["error"]["line_no"] == 2
    log = [c for c in ev["conversions"] if c["function"] == "read_excel"][0]
    assert "error" in log
