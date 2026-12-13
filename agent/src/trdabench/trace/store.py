"""SQLite trace store.

One database file holds:
- runs: one row per CLI invocation / experiment run, with the full config,
  model digest, prompt version, image tag and library versions;
- attempts: one row per generate+execute, with the prompt, the raw model
  reply, the extracted code, token counts, timings and the full evidence;
- annotations: labels from human evaluation (e.g. "silent error"),
  imported from the CSV that `export_annotations` writes.

The store takes plain dicts (from `.to_dict()`), so it does not depend on the
agent or sandbox classes. It is safe to use from several threads.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import shutil
import sqlite3
import subprocess
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Union

logger = logging.getLogger("trdabench.trace")

SCHEMA_VERSION = 1

_SCHEMA_V1 = """
CREATE TABLE runs (
    run_id         TEXT PRIMARY KEY,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    config_json    TEXT NOT NULL,
    model          TEXT,
    model_digest   TEXT,
    prompt_version TEXT,
    image          TEXT,
    versions_json  TEXT,
    git_json       TEXT,
    notes          TEXT
);
CREATE TABLE attempts (
    attempt_id        TEXT PRIMARY KEY,
    run_id            TEXT NOT NULL REFERENCES runs(run_id),
    task_id           TEXT,
    attempt_no        INTEGER NOT NULL,
    question          TEXT NOT NULL,
    data_files_json   TEXT NOT NULL,
    data_sha256_json  TEXT NOT NULL,
    card_mode         TEXT NOT NULL,
    card_source       TEXT,
    card_text         TEXT,
    messages_json     TEXT NOT NULL,
    llm_text          TEXT,
    code              TEXT,
    extraction_method TEXT,
    parse_ok          INTEGER,
    extraction_json   TEXT,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    llm_s             REAL,
    llm_json          TEXT,
    sandbox_status    TEXT,
    status_detail     TEXT,
    error_type        TEXT,
    error_message     TEXT,
    error_line        INTEGER,
    evidence_json     TEXT,
    result_json       TEXT,
    timings_json      TEXT,
    expected          TEXT,
    created_at        TEXT NOT NULL
);
CREATE INDEX attempts_run ON attempts(run_id);
CREATE INDEX attempts_task ON attempts(task_id, attempt_no);
CREATE TABLE annotations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id   TEXT NOT NULL REFERENCES attempts(attempt_id),
    annotator    TEXT NOT NULL,
    label        TEXT,
    silent_error INTEGER,
    notes        TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX annotations_attempt ON annotations(attempt_id);
"""

# version -> SQL that upgrades the schema from version-1 to version.
MIGRATIONS: Dict[int, str] = {1: _SCHEMA_V1}

EXPORT_COLUMNS = [
    "attempt_id", "run_id", "task_id", "attempt_no", "question", "data_files", "expected",
    "sandbox_status", "error_type", "error_message", "error_line", "result", "folder",
    "label", "silent_error", "notes",
]
_TRUE = {"1", "true", "yes", "y", "evet", "e", "x"}
_FALSE = {"0", "false", "no", "n", "hayır", "hayir", "h"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _dump(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def _load(text: Optional[str]) -> Any:
    return None if text is None else json.loads(text)


def file_sha256(path: Union[str, Path]) -> str:
    """sha256 of a file's bytes (identifies exactly which data version was used)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_info(folder: Union[str, Path]) -> Optional[Dict[str, Any]]:
    """Commit and dirty flag of the repo containing `folder`, or None if unavailable."""
    def git(*args: str) -> Optional[str]:
        try:
            out = subprocess.run(["git", *args], cwd=str(folder), capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    if commit is None:
        return None
    status = git("status", "--porcelain")
    return {"commit": commit, "dirty": bool(status) if status is not None else None}


def parse_bool(text: Optional[str]) -> Optional[bool]:
    """Read a yes/no cell (English or Turkish); empty means unknown."""
    if text is None or not text.strip():
        return None
    value = text.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"cannot read {text!r} as yes/no")


class TraceStore:
    """Thread-safe access to the trace database."""

    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._migrate()

    # -- lifecycle ------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "TraceStore":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    @property
    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT version FROM schema_version").fetchone()
        return int(row["version"]) if row else 0

    def _migrate(self) -> None:
        self._conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = self._conn.execute("SELECT version FROM schema_version").fetchone()
        current = int(row["version"]) if row else 0
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"{self.path} has schema version {current}, newer than this code ({SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            logger.info("upgrading trace schema to version %d", version)
            self._conn.executescript("BEGIN;\n" + MIGRATIONS[version] + "\nCOMMIT;")
            self._conn.execute("DELETE FROM schema_version")
            self._conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))

    def _transaction(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(self._conn)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
            return result

    # -- runs -----------------------------------------------------------

    def start_run(
        self,
        config: Dict[str, Any],
        *,
        model: Optional[str] = None,
        model_digest: Optional[str] = None,
        prompt_version: Optional[str] = None,
        image: Optional[str] = None,
        versions: Optional[Dict[str, Any]] = None,
        repo_dir: Union[str, Path, None] = None,
        notes: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> str:
        """Record a new run and return its id."""
        run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        git = git_info(repo_dir) if repo_dir is not None else None
        self._transaction(lambda c: c.execute(
            "INSERT INTO runs (run_id, started_at, config_json, model, model_digest, prompt_version, image,"
            " versions_json, git_json, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, _now(), _dump(config), model, model_digest, prompt_version, image, _dump(versions), _dump(git), notes),
        ))
        return run_id

    def finish_run(self, run_id: str) -> None:
        self._transaction(lambda c: c.execute("UPDATE runs SET finished_at = ? WHERE run_id = ?", (_now(), run_id)))

    def update_run_versions(self, run_id: str, versions: Dict[str, Any]) -> None:
        """Store library versions once they are known (the sandbox reports them on the first attempt)."""
        self._transaction(lambda c: c.execute(
            "UPDATE runs SET versions_json = ? WHERE run_id = ? AND versions_json IS NULL", (_dump(versions), run_id)))

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        for key in ("config_json", "versions_json", "git_json"):
            data[key[:-5]] = _load(data.pop(key))
        return data

    # -- attempts -------------------------------------------------------

    def log_attempt(
        self,
        run_id: str,
        *,
        attempt_id: str,
        attempt_no: int,
        question: str,
        data_files: Sequence[Union[str, Path]],
        generation: Dict[str, Any],
        execution: Optional[Dict[str, Any]],
        task_id: Optional[str] = None,
        expected: Optional[str] = None,
    ) -> str:
        """Record one attempt. `generation` / `execution` are the objects' to_dict() output."""
        paths = [Path(p) for p in data_files]
        hashes = [file_sha256(p) if p.is_file() else None for p in paths]
        llm = generation.get("llm") or {}
        extraction = generation.get("extraction") or {}
        card = generation.get("card") or {}
        error = (execution or {}).get("error") or {}
        row = {
            "attempt_id": attempt_id,
            "run_id": run_id,
            "task_id": task_id,
            "attempt_no": attempt_no,
            "question": question,
            "data_files_json": _dump([str(p) for p in paths]),
            "data_sha256_json": _dump(hashes),
            "card_mode": generation.get("card_mode", "none"),
            "card_source": card.get("source"),
            "card_text": card.get("text"),
            "messages_json": _dump(generation.get("messages", [])),
            "llm_text": llm.get("text"),
            "code": extraction.get("code"),
            "extraction_method": extraction.get("method"),
            "parse_ok": None if not extraction else int(bool(extraction.get("parse_ok"))),
            "extraction_json": _dump({k: v for k, v in extraction.items() if k != "code"}),
            "prompt_tokens": llm.get("prompt_tokens"),
            "completion_tokens": llm.get("completion_tokens"),
            "llm_s": llm.get("wall_s"),
            "llm_json": _dump({k: v for k, v in llm.items() if k != "text"}),
            "sandbox_status": (execution or {}).get("status", "not_run"),
            "status_detail": (execution or {}).get("status_detail"),
            "error_type": error.get("type"),
            "error_message": error.get("message"),
            "error_line": error.get("line_no"),
            "evidence_json": _dump(execution),
            "result_json": _dump((execution or {}).get("result")),
            "timings_json": _dump((execution or {}).get("timings")),
            "expected": expected,
            "created_at": _now(),
        }
        columns = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self._transaction(lambda c: c.execute(f"INSERT INTO attempts ({columns}) VALUES ({marks})", tuple(row.values())))
        return attempt_id

    def get_attempt(self, attempt_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()
        return self._attempt_dict(row) if row is not None else None

    def attempts(self, run_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """All attempts (of one run, if given), oldest first."""
        query = "SELECT * FROM attempts"
        params: tuple = ()
        if run_id is not None:
            query += " WHERE run_id = ?"
            params = (run_id,)
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY created_at, attempt_no", params).fetchall()
        return [self._attempt_dict(r) for r in rows]

    @staticmethod
    def _attempt_dict(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        for key in [k for k in data if k.endswith("_json")]:
            data[key[:-5]] = _load(data.pop(key))
        data["parse_ok"] = None if data["parse_ok"] is None else bool(data["parse_ok"])
        return data

    # -- annotations ----------------------------------------------------

    def add_annotation(self, attempt_id: str, annotator: str, label: Optional[str] = None,
                       silent_error: Optional[bool] = None, notes: Optional[str] = None) -> int:
        def insert(c: sqlite3.Connection) -> int:
            cursor = c.execute(
                "INSERT INTO annotations (attempt_id, annotator, label, silent_error, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (attempt_id, annotator, label, None if silent_error is None else int(silent_error), notes, _now()),
            )
            return int(cursor.lastrowid)
        return self._transaction(insert)

    def annotations(self, attempt_id: Optional[str] = None) -> List[Dict[str, Any]]:
        query, params = "SELECT * FROM annotations", ()
        if attempt_id is not None:
            query, params = query + " WHERE attempt_id = ?", (attempt_id,)
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY id", params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["silent_error"] = None if d["silent_error"] is None else bool(d["silent_error"])
            out.append(d)
        return out

    def export_annotations(self, out_dir: Union[str, Path], run_id: Optional[str] = None,
                           statuses: Optional[Iterable[str]] = None) -> Path:
        """Write annotations.csv plus one folder per attempt for human evaluation.

        Each folder holds code.py, result.json, evidence.json, the model reply
        and copies of the files the attempt produced (charts). The CSV opens in
        Excel (UTF-8 with BOM); fill in label / silent_error / notes and import
        it back with import_annotations().
        """
        out = Path(out_dir)
        folders = out / "attempts"
        folders.mkdir(parents=True, exist_ok=True)
        wanted = set(statuses) if statuses else None
        rows = []
        for attempt in self.attempts(run_id):
            if wanted is not None and attempt["sandbox_status"] not in wanted:
                continue
            folder = folders / attempt["attempt_id"]
            folder.mkdir(exist_ok=True)
            (folder / "code.py").write_text(attempt["code"] or "", encoding="utf-8")
            (folder / "llm_reply.md").write_text(attempt["llm_text"] or "", encoding="utf-8")
            (folder / "result.json").write_text(json.dumps(attempt["result"], ensure_ascii=False, indent=2), encoding="utf-8")
            (folder / "evidence.json").write_text(json.dumps(attempt["evidence"], ensure_ascii=False, indent=2), encoding="utf-8")
            for produced in (attempt["evidence"] or {}).get("files", []) or []:
                source = Path(produced)
                if source.is_file():
                    shutil.copy2(source, folder / source.name)
            rows.append({
                "attempt_id": attempt["attempt_id"],
                "run_id": attempt["run_id"],
                "task_id": attempt["task_id"] or "",
                "attempt_no": attempt["attempt_no"],
                "question": attempt["question"],
                "data_files": "; ".join(Path(p).name for p in attempt["data_files"] or []),
                "expected": attempt["expected"] or "",
                "sandbox_status": attempt["sandbox_status"],
                "error_type": attempt["error_type"] or "",
                "error_message": (attempt["error_message"] or "")[:300],
                "error_line": attempt["error_line"] if attempt["error_line"] is not None else "",
                "result": _result_preview(attempt["result"]),
                "folder": f"attempts/{attempt['attempt_id']}",
                "label": "",
                "silent_error": "",
                "notes": "",
            })
        csv_path = out / "annotations.csv"
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=EXPORT_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        logger.info("exported %d attempts to %s", len(rows), csv_path)
        return csv_path

    def import_annotations(self, csv_path: Union[str, Path], annotator: str) -> int:
        """Read a filled-in annotations.csv; rows with any of label/silent_error/notes are stored."""
        imported = 0
        with open(csv_path, encoding="utf-8-sig", newline="") as handle:
            header = handle.readline()
            handle.seek(0)
            # Excel in a Turkish locale saves CSV with ';'. Only the delimiter
            # is detected; quoting stays standard so quotes inside cells work.
            delimiter = max((",", ";", "\t"), key=header.count)
            reader = csv.DictReader(handle, delimiter=delimiter)
            missing = {"attempt_id", "label", "silent_error", "notes"} - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{csv_path} is missing columns: {sorted(missing)}")
            for line_no, row in enumerate(reader, start=2):
                label = (row.get("label") or "").strip() or None
                notes = (row.get("notes") or "").strip() or None
                try:
                    silent = parse_bool(row.get("silent_error"))
                except ValueError as exc:
                    raise ValueError(f"{csv_path}, line {line_no}: {exc}") from exc
                if label is None and notes is None and silent is None:
                    continue
                attempt_id = (row.get("attempt_id") or "").strip()
                if self.get_attempt(attempt_id) is None:
                    raise ValueError(f"{csv_path}, line {line_no}: unknown attempt_id {attempt_id!r}")
                self.add_annotation(attempt_id, annotator, label=label, silent_error=silent, notes=notes)
                imported += 1
        return imported


def _result_preview(result: Any, limit: int = 300) -> str:
    if not isinstance(result, dict) or not result.get("present"):
        return "(no result)"
    text = json.dumps(result.get("value", result), ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"
