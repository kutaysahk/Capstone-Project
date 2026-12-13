"""Ollama backend over its HTTP API (POST /api/chat, stream off)."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from trdabench.config import LLMConfig
from trdabench.llm.base import (
    LLMConnectionError,
    LLMError,
    LLMResponse,
    Message,
    ModelNotFoundError,
    estimate_tokens,
)

logger = logging.getLogger("trdabench.llm")

NS = 1e-9  # Ollama reports durations in nanoseconds


def _seconds(value: Any) -> Optional[float]:
    return float(value) * NS if isinstance(value, (int, float)) else None


def _canonical(name: str) -> str:
    """Ollama treats 'model' and 'model:latest' as the same model."""
    return name if ":" in name else f"{name}:latest"


class OllamaClient:
    """Chat client for a local Ollama server.

    Every call uses the configured temperature, seed, context window and
    output cap. Connection errors and 5xx answers are retried with backoff;
    4xx answers are not (they will not change on retry).
    """

    def __init__(self, config: LLMConfig, session: Optional[requests.Session] = None) -> None:
        self.config = config
        self._session = session or requests.Session()
        self._base = config.base_url.rstrip("/")
        self._digest: Optional[str] = None
        self._digest_checked = False
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self.config.model

    def options(self) -> Dict[str, Any]:
        """The generation options sent with every request."""
        opts: Dict[str, Any] = {
            "temperature": self.config.temperature,
            "num_ctx": self.config.num_ctx,
            "num_predict": self.config.num_predict,
        }
        if self.config.seed is not None:
            opts["seed"] = self.config.seed
        return opts

    # -- model metadata -------------------------------------------------

    def list_models(self) -> List[Dict[str, Any]]:
        """Models available on the server (GET /api/tags)."""
        data = self._request("GET", "/api/tags", None, timeout=min(self.config.timeout_s, 30.0))[0]
        models = data.get("models") or []
        return [m for m in models if isinstance(m, dict)]

    def model_digest(self) -> Optional[str]:
        """sha256 digest of the configured model; raises ModelNotFoundError if not pulled."""
        with self._lock:
            if self._digest_checked:
                return self._digest
        wanted = _canonical(self.config.model)
        for entry in self.list_models():
            names = {_canonical(str(entry.get(k))) for k in ("name", "model") if entry.get(k)}
            if wanted in names:
                with self._lock:
                    self._digest = entry.get("digest")
                    self._digest_checked = True
                return self._digest
        raise ModelNotFoundError(
            f"model {self.config.model!r} is not available in Ollama at {self._base}. "
            f"Download it with:  ollama pull {self.config.model}"
        )

    # -- chat ----------------------------------------------------------

    def chat(self, messages: List[Message]) -> LLMResponse:
        """Send the conversation and return the reply with token counts and timings."""
        digest = self.model_digest()  # also fails early, with a clear message, if the model is missing
        options = self.options()
        estimated = sum(estimate_tokens(m["content"]) for m in messages)
        if estimated > self.config.ctx_warn_ratio * self.config.num_ctx:
            logger.warning(
                "prompt is about %d tokens, more than %.0f%% of num_ctx=%d; Ollama may cut it",
                estimated, self.config.ctx_warn_ratio * 100, self.config.num_ctx,
            )
        payload = {
            "model": self.config.model,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "stream": False,
            "options": options,
            "keep_alive": self.config.keep_alive,
        }
        started = time.perf_counter()
        data, attempts = self._request("POST", "/api/chat", payload, timeout=self.config.timeout_s)
        wall_s = time.perf_counter() - started

        message = data.get("message") or {}
        text = message.get("content")
        if not isinstance(text, str):
            raise LLMError(f"Ollama returned no message content: {str(data)[:300]}")
        prompt_tokens = data.get("prompt_eval_count")
        prompt_tokens = int(prompt_tokens) if isinstance(prompt_tokens, (int, float)) else None
        completion_tokens = data.get("eval_count")
        completion_tokens = int(completion_tokens) if isinstance(completion_tokens, (int, float)) else None
        done_reason = data.get("done_reason")

        # Ollama keeps the last num_ctx tokens of an over-long prompt without an
        # error; a prompt count at the window size is the visible trace of that.
        prompt_truncated = prompt_tokens is not None and prompt_tokens >= self.config.num_ctx - 1
        output_truncated = done_reason == "length"
        if prompt_truncated:
            logger.warning("prompt filled the whole context window (%d tokens): it was probably cut", prompt_tokens)
        if output_truncated:
            logger.warning("generation stopped at num_predict=%d: the code may be incomplete", self.config.num_predict)

        return LLMResponse(
            text=text,
            model=str(data.get("model") or self.config.model),
            model_digest=digest,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_s=_seconds(data.get("total_duration")),
            load_s=_seconds(data.get("load_duration")),
            wall_s=wall_s,
            done_reason=done_reason,
            prompt_truncated=prompt_truncated,
            output_truncated=output_truncated,
            estimated_prompt_tokens=estimated,
            options=options,
            attempts=attempts,
        )

    # -- HTTP ----------------------------------------------------------

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]], timeout: float) -> "tuple[Dict[str, Any], int]":
        url = self._base + path
        last_error: Optional[Exception] = None
        for attempt in range(1, self.config.retries + 2):
            try:
                response = self._session.request(method, url, json=payload, timeout=timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
                logger.warning("Ollama request %s failed (attempt %d): %s", path, attempt, exc)
            else:
                if response.status_code < 400:
                    try:
                        return response.json(), attempt
                    except ValueError as exc:
                        raise LLMError(f"Ollama returned invalid JSON from {path}: {response.text[:300]}") from exc
                detail = self._error_text(response)
                if response.status_code == 404 and "not found" in detail.lower():
                    raise ModelNotFoundError(
                        f"Ollama: {detail}. Download the model with:  ollama pull {self.config.model}"
                    )
                if response.status_code < 500:
                    raise LLMError(f"Ollama rejected the request ({response.status_code}): {detail}")
                last_error = LLMError(f"Ollama server error ({response.status_code}): {detail}")
                logger.warning("Ollama %s returned %d (attempt %d): %s", path, response.status_code, attempt, detail)
            if attempt <= self.config.retries:
                time.sleep(self.config.retry_backoff_s * (2 ** (attempt - 1)))
        if isinstance(last_error, LLMError):
            raise last_error
        raise LLMConnectionError(
            f"cannot reach Ollama at {self._base} ({last_error}). Start the Ollama app "
            f"(or run `ollama serve`) and check that {self._base} answers 'Ollama is running'."
        ) from last_error

    @staticmethod
    def _error_text(response: requests.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict) and body.get("error"):
                return str(body["error"])
        except ValueError:
            pass
        return response.text[:300]
