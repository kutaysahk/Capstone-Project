"""The agent: question + data file(s) (+ card, + feedback) -> code, and one execution.

This module does not loop. A correction loop (owned elsewhere) calls
`Agent.generate(..., feedback=..., previous_code=...)` once per attempt and
decides itself when to stop; `Agent.solve` is the single generate+execute
step that such a loop, the CLI and the experiments share.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Union

from trdabench.agent.card import CardInput, RenderedCard, render_card
from trdabench.agent.extract import Extraction, extract_code
from trdabench.agent.prompts import PROMPT_VERSION, system_prompt, user_prompt
from trdabench.config import AppConfig
from trdabench.llm.base import LLMClient, LLMResponse, Message
from trdabench.sandbox.models import ExecutionResult

logger = logging.getLogger("trdabench.agent")

PathLike = Union[str, Path]
DataArg = Union[PathLike, Sequence[PathLike], None]

STATUS_NO_CODE = "no_code"  # the reply contained no runnable code; nothing was executed


class Executor(Protocol):
    """What the agent needs from the sandbox (SandboxExecutor satisfies it)."""

    def run(self, code: str, data: Any, attempt_id: Optional[str] = None) -> ExecutionResult: ...


class AttemptLogger(Protocol):
    """What the agent needs from the trace store (TraceStore satisfies it)."""

    def log_attempt(self, run_id: str, **kwargs: Any) -> str: ...


def as_file_list(data: DataArg) -> List[Path]:
    """Normalize the data argument to a list of paths (order kept)."""
    if data is None:
        return []
    if isinstance(data, (str, Path)):
        return [Path(data)]
    return [Path(item) for item in data]


@dataclass
class Generation:
    """Everything about one model call: what was asked, what came back, what was extracted."""

    question: str
    data_files: List[str]
    messages: List[Message]
    prompt_version: str
    card_mode: str  # effective mode: "none" or "external"
    card: Optional[RenderedCard]
    llm: LLMResponse
    extraction: Extraction
    had_feedback: bool
    had_previous_code: bool
    generated_at: float = field(default_factory=time.time)

    @property
    def code(self) -> str:
        return self.extraction.code

    @property
    def flags(self) -> Dict[str, Any]:
        return self.extraction.flags

    def to_dict(self) -> Dict[str, Any]:
        return {
            "question": self.question,
            "data_files": self.data_files,
            "messages": list(self.messages),
            "prompt_version": self.prompt_version,
            "card_mode": self.card_mode,
            "card": asdict(self.card) if self.card else None,
            "llm": self.llm.to_dict(),
            "extraction": self.extraction.to_dict(),
            "had_feedback": self.had_feedback,
            "had_previous_code": self.had_previous_code,
            "generated_at": self.generated_at,
        }


@dataclass
class Attempt:
    """One generate+execute step."""

    attempt_id: str
    generation: Generation
    execution: Optional[ExecutionResult]  # None when no code was found

    @property
    def status(self) -> str:
        return self.execution.status if self.execution is not None else STATUS_NO_CODE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "status": self.status,
            "generation": self.generation.to_dict(),
            "execution": self.execution.to_dict() if self.execution is not None else None,
        }


class Agent:
    """Turns a question about data files into code with an LLM."""

    def __init__(self, llm: LLMClient, config: AppConfig) -> None:
        self.llm = llm
        self.config = config
        self._system = system_prompt(config.sandbox.timeout_s, config.sandbox.mem_limit)

    @property
    def system_prompt(self) -> str:
        return self._system

    def build_messages(
        self,
        question: str,
        data: DataArg,
        card: CardInput = None,
        feedback: Optional[str] = None,
        previous_code: Optional[str] = None,
    ) -> "tuple[List[Message], Optional[RenderedCard], str]":
        """The exact messages that generate() would send, plus the rendered card and card mode."""
        files = as_file_list(data)
        rendered, mode = self._card(card)
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")
        messages: List[Message] = [
            {"role": "system", "content": self._system},
            {"role": "user", "content": user_prompt(question, files, rendered.text if rendered else None,
                                                    feedback, previous_code)},
        ]
        return messages, rendered, mode

    def generate(
        self,
        question: str,
        data: DataArg,
        card: CardInput = None,
        feedback: Optional[str] = None,
        previous_code: Optional[str] = None,
    ) -> Generation:
        """Ask the model for a program and extract it. Does not execute anything."""
        messages, rendered, mode = self.build_messages(question, data, card, feedback, previous_code)
        logger.info("generating (prompt v%s, card=%s, feedback=%s)", PROMPT_VERSION, mode, feedback is not None)
        response = self.llm.chat(messages)
        extraction = extract_code(response.text)
        if not extraction.found:
            logger.warning("no code found in the model reply")
        elif not extraction.parse_ok:
            logger.warning("extracted code does not parse: %s", extraction.syntax_error)
        if extraction.flags.get("reassigns_data_path"):
            logger.info("model code reassigns DATA_PATH")
        if extraction.flags.get("hardcoded_data_paths"):
            logger.info("model code hard-codes data paths: %s", extraction.flags["hardcoded_data_paths"])
        return Generation(
            question=question.strip(),
            data_files=[str(p) for p in as_file_list(data)],
            messages=messages,
            prompt_version=PROMPT_VERSION,
            card_mode=mode,
            card=rendered,
            llm=response,
            extraction=extraction,
            had_feedback=feedback is not None,
            had_previous_code=previous_code is not None,
        )

    def solve(
        self,
        question: str,
        data: DataArg,
        executor: Executor,
        card: CardInput = None,
        feedback: Optional[str] = None,
        previous_code: Optional[str] = None,
        *,
        attempt_id: Optional[str] = None,
        trace: Optional[AttemptLogger] = None,
        run_id: Optional[str] = None,
        task_id: Optional[str] = None,
        attempt_no: int = 1,
        expected: Optional[str] = None,
    ) -> Attempt:
        """One generate + execute step, logged to the trace store if one is given."""
        if trace is not None and run_id is None:
            raise ValueError("run_id is required when trace is given")
        attempt_id = attempt_id or uuid.uuid4().hex[:12]
        generation = self.generate(question, data, card, feedback, previous_code)
        execution: Optional[ExecutionResult] = None
        if generation.extraction.found:
            execution = executor.run(generation.code, as_file_list(data) or None, attempt_id=attempt_id)
        attempt = Attempt(attempt_id=attempt_id, generation=generation, execution=execution)
        if trace is not None:
            trace.log_attempt(
                run_id,
                attempt_id=attempt_id,
                attempt_no=attempt_no,
                question=generation.question,
                data_files=as_file_list(data),
                generation=generation.to_dict(),
                execution=execution.to_dict() if execution is not None else None,
                task_id=task_id,
                expected=expected,
            )
        return attempt

    def _card(self, card: CardInput) -> "tuple[Optional[RenderedCard], str]":
        cfg = self.config.agent
        if cfg.card == "none":
            if card is not None:
                logger.info("a card was given but agent.card is 'none': it is not used")
            return None, "none"
        rendered = render_card(card, cfg.card_max_chars, cfg.card_max_list_items, cfg.card_max_value_chars)
        if rendered is None:
            logger.warning("agent.card is 'external' but no card was given: running without one")
            return None, "none"
        if rendered.truncated:
            logger.warning("card text was cut to %d characters", cfg.card_max_chars)
        return rendered, "external"
