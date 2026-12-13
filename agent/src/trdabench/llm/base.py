"""Backend-neutral types for the LLM gateway."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Protocol, TypedDict


class Message(TypedDict):
    """One chat message."""

    role: str  # "system" | "user" | "assistant"
    content: str


class LLMError(RuntimeError):
    """The model call failed."""


class LLMConnectionError(LLMError):
    """The model server could not be reached."""


class ModelNotFoundError(LLMError):
    """The requested model is not available on the server."""


@dataclass
class LLMResponse:
    """What one chat call returned, with the numbers the experiments need.

    Token counts are None when the server did not report them (Ollama omits
    prompt_eval_count when the whole prompt came from its cache); None means
    "unknown", never zero.
    """

    text: str
    model: str
    model_digest: Optional[str] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_s: Optional[float] = None  # server-reported total duration
    load_s: Optional[float] = None  # time spent loading the model
    wall_s: Optional[float] = None  # client-side request time, including retries
    done_reason: Optional[str] = None
    prompt_truncated: bool = False  # the prompt likely did not fit num_ctx
    output_truncated: bool = False  # generation stopped at num_predict
    estimated_prompt_tokens: int = 0
    options: Dict[str, Any] = field(default_factory=dict)  # options sent to the server
    attempts: int = 1  # HTTP attempts made (1 = no retry)

    @property
    def truncated(self) -> bool:
        """True if the prompt or the answer was cut."""
        return self.prompt_truncated or self.output_truncated

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["truncated"] = self.truncated
        return data


class LLMClient(Protocol):
    """Interface every backend implements."""

    @property
    def model(self) -> str:
        """Model name as configured."""

    def chat(self, messages: List[Message]) -> LLMResponse:
        """Send a conversation and return the reply."""

    def model_digest(self) -> Optional[str]:
        """Exact model build identifier (e.g. Ollama's sha256 digest), if known."""


def estimate_tokens(text: str) -> int:
    """Rough token count for budget warnings (about 3 characters per token).

    Deliberately pessimistic: Turkish text and code tokenize into more pieces
    than English prose, and the estimate only drives a warning.
    """
    return (len(text) + 2) // 3
