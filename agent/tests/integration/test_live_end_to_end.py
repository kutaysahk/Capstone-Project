"""End-to-end on the real stack: Ollama + Docker + the data team's files.

Skipped unless TRDABENCH_LIVE=1. Needs Docker Desktop running, the image
built (trdabench build-image) and the model pulled.
It checks that the pipeline works, not that the model answers correctly.
"""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("TRDABENCH_LIVE") != "1", reason="set TRDABENCH_LIVE=1 to run"),
]


def test_one_task_end_to_end(tmp_path):
    from trdabench.config import load_config
    from trdabench.session import Session, outcome_record
    from trdabench.tasks import Task

    config = load_config()
    config.trace = replace(config.trace, db_path=str(tmp_path / "trace.sqlite"))
    config.sandbox = replace(config.sandbox, results_dir=str(tmp_path / "artifacts"), pool_size=1)
    files = config.datasets.resolve("injected: tuik_gdp_per_capita_2024_tr.csv")
    if not files[0].is_file():
        pytest.skip("data/injected files not found (run inside the team repo)")
    task = Task(id="live-1", question="2024 yılında İstanbul'un kişi başına GSYH'si kaç ABD dolarıdır?", files=files)
    with Session(config) as session:
        attempt = session.run_task(task)
        record = outcome_record(task, attempt)
        stored = session.trace.get_attempt(attempt.attempt_id)
    assert attempt.generation.llm.completion_tokens
    assert record["status"] in {"ok", "exception", "no_code", "timeout", "system_exit"}
    assert stored is not None and stored["question"] == task.question
    if attempt.execution is not None:
        assert attempt.execution.versions.get("pandas") == "3.0.3"
        assert attempt.execution.versions.get("pyarrow") == "24.0.0"
