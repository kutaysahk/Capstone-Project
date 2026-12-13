"""Loading tasks for batch runs.

Two input formats:
- JSONL, one task per line: {"id", "question", "file" | "files", "card"?, "expected"?}
  ("data_file" is accepted as an alias of "file"). Relative paths are
  resolved against the JSONL file's folder.
- The data team's questions.csv (id, dataset, question, correct, trap,
  error_type, trap_explanation): `dataset` is mapped to input files through
  the `datasets` config section; `correct` is carried through as `expected`.
  It is never shown to the model.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from trdabench.config import ConfigError, DatasetsConfig

QUESTIONS_CSV_COLUMNS = {"id", "dataset", "question"}
CSV_META_COLUMNS = ("dataset", "trap", "error_type", "trap_explanation")


class TaskError(ValueError):
    """A task file is malformed."""


@dataclass
class Task:
    """One question to answer."""

    id: str
    question: str
    files: List[Path]
    card: Optional[Union[str, Path, Dict[str, Any]]] = None
    expected: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)  # carried to the output, never to the model


def load_tasks(path: Union[str, Path], datasets: DatasetsConfig, variant: Optional[str] = None) -> List[Task]:
    """Load tasks from a .jsonl or a questions .csv file."""
    source = Path(path)
    if not source.is_file():
        raise TaskError(f"task file not found: {source} (looked for {source.resolve()})")
    suffix = source.suffix.lower()
    if suffix in (".jsonl", ".json"):
        tasks = _load_jsonl(source)
    elif suffix == ".csv":
        tasks = _load_questions_csv(source, datasets, variant)
    else:
        raise TaskError(f"task file must be .jsonl or .csv, got {source.name}")
    ids = [t.id for t in tasks]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise TaskError(f"duplicate task ids in {source.name}: {duplicates}")
    for task in tasks:
        missing = [str(p) for p in task.files if not p.is_file()]
        if missing:
            raise TaskError(f"task {task.id}: input file(s) not found: {missing}")
    return tasks


def _load_jsonl(source: Path) -> List[Task]:
    base = source.parent
    tasks = []
    for line_no, line in enumerate(source.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TaskError(f"{source.name}, line {line_no}: invalid JSON: {exc}") from exc
        if not isinstance(record, dict):
            raise TaskError(f"{source.name}, line {line_no}: each line must be a JSON object")
        task_id = str(record.get("id") or "").strip()
        question = str(record.get("question") or "").strip()
        if not task_id or not question:
            raise TaskError(f"{source.name}, line {line_no}: 'id' and 'question' are required")
        raw_files = record.get("files")
        if raw_files is None:
            single = record.get("file", record.get("data_file"))
            raw_files = [single] if single else []
        if not isinstance(raw_files, list):
            raise TaskError(f"{source.name}, line {line_no}: 'files' must be a list")
        files = [_resolve(base, str(f)) for f in raw_files]
        card = record.get("card")
        if isinstance(card, str) and card.strip().lower().endswith((".json", ".md", ".txt")):
            card = _resolve(base, card)
        expected = record.get("expected")
        meta = {k: v for k, v in record.items() if k not in {"id", "question", "files", "file", "data_file", "card", "expected"}}
        tasks.append(Task(id=task_id, question=question, files=files, card=card,
                          expected=None if expected is None else str(expected), meta=meta))
    return tasks


def _load_questions_csv(source: Path, datasets: DatasetsConfig, variant: Optional[str]) -> List[Task]:
    with open(source, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = QUESTIONS_CSV_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise TaskError(f"{source.name} is missing columns: {sorted(missing)}")
        tasks = []
        for line_no, row in enumerate(reader, start=2):
            task_id = (row.get("id") or "").strip()
            question = (row.get("question") or "").strip()
            dataset = (row.get("dataset") or "").strip()
            if not task_id or not question or not dataset:
                raise TaskError(f"{source.name}, line {line_no}: id, dataset and question are required")
            try:
                files = datasets.resolve(dataset, variant)
            except ConfigError as exc:
                raise TaskError(f"{source.name}, line {line_no} (task {task_id}): {exc}") from exc
            correct = row.get("correct")
            meta = {k: row[k] for k in CSV_META_COLUMNS if row.get(k)}
            meta["variant"] = "injected" if dataset.startswith(datasets.injected_prefix) else (variant or datasets.variant)
            tasks.append(Task(id=task_id, question=question, files=files,
                              expected=correct if correct else None, meta=meta))
    return tasks


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (base / path)
