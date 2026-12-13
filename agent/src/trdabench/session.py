"""A run session: config + LLM + sandbox + trace store, wired together.

The CLI and experiment scripts use this so that every attempt is logged the
same way. Components can be injected (tests pass fakes); otherwise they are
built from the config when first needed.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from trdabench.agent import Agent, Attempt
from trdabench.agent.agent import Executor
from trdabench.agent.prompts import PROMPT_VERSION
from trdabench.config import AGENT_DIR, AppConfig
from trdabench.llm import LLMClient, create_client
from trdabench.tasks import Task
from trdabench.trace import TraceStore

logger = logging.getLogger("trdabench.session")

STDOUT_PREVIEW_CHARS = 2000


class Session:
    """Owns the components for one run and closes them at the end."""

    def __init__(
        self,
        config: AppConfig,
        *,
        llm: Optional[LLMClient] = None,
        executor: Optional[Executor] = None,
        trace: Optional[TraceStore] = None,
        notes: Optional[str] = None,
    ) -> None:
        self.config = config
        self.llm = llm if llm is not None else create_client(config.llm)
        self._executor = executor
        self._owns_executor = executor is None
        if trace is None and config.trace.enabled:
            trace = TraceStore(config.trace.db_path)
            self._owns_trace = True
        else:
            self._owns_trace = False
        self.trace = trace
        self.agent = Agent(self.llm, config)
        self.notes = notes
        self.run_id: Optional[str] = None
        self._versions_recorded = False

    @property
    def executor(self) -> Executor:
        if self._executor is None:
            from trdabench.sandbox import SandboxExecutor  # needs Docker; imported only when used

            self._executor = SandboxExecutor(self.config.sandbox)
        return self._executor

    def start(self) -> str:
        """Start the run: checks the model is available and records the run."""
        digest = self.llm.model_digest()
        if self.trace is not None:
            self.run_id = self.trace.start_run(
                self.config.to_dict(), model=self.llm.model, model_digest=digest, prompt_version=PROMPT_VERSION,
                image=self.config.sandbox.image, repo_dir=AGENT_DIR, notes=self.notes,
            )
        else:
            self.run_id = "untraced"
        logger.info("run %s started (model %s, digest %s, prompt v%s)", self.run_id, self.llm.model, digest, PROMPT_VERSION)
        return self.run_id

    def run_task(self, task: Task, attempt_no: int = 1) -> Attempt:
        """One generate+execute step for a task, logged to the trace store."""
        if self.run_id is None:
            self.start()
        attempt = self.agent.solve(
            task.question, task.files, self.executor, card=task.card,
            trace=self.trace, run_id=self.run_id, task_id=task.id, attempt_no=attempt_no, expected=task.expected,
        )
        if (self.trace is not None and not self._versions_recorded and attempt.execution is not None
                and attempt.execution.versions):
            self.trace.update_run_versions(self.run_id, attempt.execution.versions)
            self._versions_recorded = True
        return attempt

    def close(self) -> None:
        if self.trace is not None and self.run_id not in (None, "untraced"):
            self.trace.finish_run(self.run_id)
        if self._owns_executor and self._executor is not None:
            close = getattr(self._executor, "close", None)
            if close is not None:
                close()
        if self._owns_trace and self.trace is not None:
            self.trace.close()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


def outcome_record(task: Task, attempt: Attempt) -> Dict[str, Any]:
    """One JSONL line for batch output. `expected` is copied through, not graded."""
    generation = attempt.generation
    execution = attempt.execution
    error = None
    if execution is not None and execution.error is not None:
        error = {
            "type": execution.error.type,
            "message": execution.error.message,
            "line_no": execution.error.line_no,
            "line_src": execution.error.line_src,
        }
    charts: List[str] = [f for f in (execution.files if execution else []) if f.lower().endswith((".png", ".json", ".html", ".svg"))]
    return {
        "id": task.id,
        "question": task.question,
        "files": [p.name for p in task.files],
        "expected": task.expected,
        "meta": task.meta,
        "attempt_id": attempt.attempt_id,
        "status": attempt.status,
        "status_detail": execution.status_detail if execution else "",
        "result": execution.result if execution else {"present": False},
        "error": error,
        "stdout": (execution.stdout[:STDOUT_PREVIEW_CHARS] if execution else ""),
        "charts": charts,
        "extraction_method": generation.extraction.method,
        "parse_ok": generation.extraction.parse_ok,
        "flags": generation.extraction.flags,
        "card_mode": generation.card_mode,
        "tokens": {"prompt": generation.llm.prompt_tokens, "completion": generation.llm.completion_tokens},
        "llm_truncated": generation.llm.truncated,
        "timings": {
            "llm_s": generation.llm.wall_s,
            "exec_s": execution.timings.exec_s if execution else None,
            "sandbox_wall_s": execution.timings.wall_s if execution else None,
        },
    }
