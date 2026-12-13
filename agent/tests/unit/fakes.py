"""Test doubles for the LLM and the sandbox."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from trdabench.llm.base import LLMResponse, Message
from trdabench.sandbox.models import ErrorInfo, ExecutionResult, Timings


class FakeLLM:
    """Returns scripted replies in order (the last one repeats) and records every call."""

    def __init__(self, replies: List[str], model: str = "fake-model:1b", digest: str = "sha256:fake") -> None:
        self.replies = list(replies)
        self.calls: List[List[Message]] = []
        self._model = model
        self._digest = digest

    @property
    def model(self) -> str:
        return self._model

    def model_digest(self) -> Optional[str]:
        return self._digest

    def chat(self, messages: List[Message]) -> LLMResponse:
        self.calls.append([dict(m) for m in messages])  # type: ignore[misc]
        text = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        return LLMResponse(text=text, model=self._model, model_digest=self._digest,
                           prompt_tokens=120, completion_tokens=40, wall_s=0.5, done_reason="stop")


class FakeExecutor:
    """Pretends to run code: `result = <literal>` gives that value; 'raise' gives an exception."""

    def __init__(self) -> None:
        self.runs: List[Dict[str, Any]] = []
        self.closed = False

    def run(self, code: str, data: Any, attempt_id: Optional[str] = None) -> ExecutionResult:
        self.runs.append({"code": code, "data": data, "attempt_id": attempt_id})
        if "raise" in code:
            return ExecutionResult(
                attempt_id=attempt_id or "x", mode="warm", status="exception",
                error=ErrorInfo(type="KeyError", message="'Tutar'", line_no=2, line_src="df['Tutar']"),
                result={"present": False}, timings=Timings(exec_s=0.01, wall_s=0.2),
                versions={"pandas": "3.0.3"},
            )
        value: Any = None
        for line in code.splitlines():
            if line.startswith("result = "):
                value = eval(line[len("result = "):])  # noqa: S307 - test literals only
        return ExecutionResult(
            attempt_id=attempt_id or "x", mode="warm", status="ok",
            result={"present": True, "type": "number" if isinstance(value, (int, float)) else "string", "value": value},
            timings=Timings(exec_s=0.02, wall_s=0.15), versions={"pandas": "3.0.3"},
        )

    def close(self) -> None:
        self.closed = True


def reply(code: str) -> str:
    return f"Here is the code:\n```python\n{code}\n```\n"
