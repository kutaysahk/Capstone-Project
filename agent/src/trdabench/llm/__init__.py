"""LLM gateway: one interface for every model backend."""

from trdabench.config import LLMConfig

from trdabench.llm.base import (
    LLMClient,
    LLMConnectionError,
    LLMError,
    LLMResponse,
    Message,
    ModelNotFoundError,
    estimate_tokens,
)
from trdabench.llm.ollama import OllamaClient

__all__ = [
    "LLMClient", "LLMConnectionError", "LLMError", "LLMResponse", "Message",
    "ModelNotFoundError", "OllamaClient", "estimate_tokens", "create_client",
]


def create_client(config: LLMConfig) -> LLMClient:
    """Build the client named by `config.provider`."""
    if config.provider == "ollama":
        return OllamaClient(config)
    raise ValueError(f"unknown LLM provider: {config.provider!r}")
