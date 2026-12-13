from dataclasses import replace
from typing import Any, Dict, List, Optional

import pytest
import requests

from trdabench.config import LLMConfig
from trdabench.llm import LLMConnectionError, LLMError, ModelNotFoundError, OllamaClient

TAGS = {"models": [{"name": "qwen2.5-coder:7b", "model": "qwen2.5-coder:7b", "digest": "abc123"}]}


class FakeResponse:
    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else str(body)

    def json(self) -> Any:
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeSession:
    """Scripted answers per path; an Exception instance in the script is raised."""

    def __init__(self, script: Dict[str, List[Any]]) -> None:
        self.script = {k: list(v) for k, v in script.items()}
        self.requests: List[Dict[str, Any]] = []

    def request(self, method: str, url: str, json: Optional[Dict[str, Any]] = None, timeout: float = 0) -> FakeResponse:
        path = url.split("11434", 1)[1]
        self.requests.append({"method": method, "path": path, "json": json, "timeout": timeout})
        queue = self.script[path]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item


def chat_body(**overrides: Any) -> Dict[str, Any]:
    body = {
        "model": "qwen2.5-coder:7b",
        "message": {"role": "assistant", "content": "```python\nresult = 1\n```"},
        "done_reason": "stop",
        "prompt_eval_count": 300,
        "eval_count": 25,
        "total_duration": 2_000_000_000,
        "load_duration": 500_000_000,
    }
    body.update(overrides)
    return body


def client(script: Dict[str, List[Any]], **cfg: Any) -> "tuple[OllamaClient, FakeSession]":
    session = FakeSession(script)
    config = replace(LLMConfig(), retry_backoff_s=0.0, **cfg)
    return OllamaClient(config, session=session), session  # type: ignore[arg-type]


MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "Soru: İzmir?"}]


def test_chat_sends_options_and_parses_counts():
    c, s = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(200, chat_body())]})
    r = c.chat(MSGS)
    sent = [q for q in s.requests if q["path"] == "/api/chat"][0]["json"]
    assert sent["stream"] is False and sent["keep_alive"] == "30m"
    assert sent["options"] == {"temperature": 0.0, "num_ctx": 8192, "num_predict": 2048, "seed": 42}
    assert sent["messages"][1]["content"] == "Soru: İzmir?"
    assert r.text.startswith("```python") and r.prompt_tokens == 300 and r.completion_tokens == 25
    assert r.total_s == pytest.approx(2.0) and r.load_s == pytest.approx(0.5)
    assert r.model_digest == "abc123" and not r.truncated and r.attempts == 1


def test_seed_none_is_not_sent():
    c, s = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(200, chat_body())]}, seed=None)
    c.chat(MSGS)
    assert "seed" not in [q for q in s.requests if q["path"] == "/api/chat"][0]["json"]["options"]


def test_missing_prompt_count_is_none_not_zero():
    body = chat_body()
    del body["prompt_eval_count"]
    c, _ = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(200, body)]})
    assert c.chat(MSGS).prompt_tokens is None


def test_truncation_flags():
    c, _ = client({"/api/tags": [FakeResponse(200, TAGS)],
                   "/api/chat": [FakeResponse(200, chat_body(done_reason="length", prompt_eval_count=8192))]})
    r = c.chat(MSGS)
    assert r.output_truncated and r.prompt_truncated and r.truncated


def test_long_prompt_warns(caplog):
    c, _ = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(200, chat_body())]}, num_ctx=100)
    with caplog.at_level("WARNING"):
        c.chat([{"role": "user", "content": "x" * 400}])
    assert any("num_ctx" in rec.getMessage() for rec in caplog.records)


def test_digest_cached_and_latest_alias():
    tags = {"models": [{"name": "llama3:latest", "digest": "d1"}]}
    c, s = client({"/api/tags": [FakeResponse(200, tags)], "/api/chat": [FakeResponse(200, chat_body())]}, model="llama3")
    c.chat(MSGS)
    c.chat(MSGS)
    assert sum(1 for q in s.requests if q["path"] == "/api/tags") == 1
    assert c.model_digest() == "d1"


def test_model_not_pulled_says_how_to_fix():
    c, _ = client({"/api/tags": [FakeResponse(200, {"models": []})]})
    with pytest.raises(ModelNotFoundError, match="ollama pull qwen2.5-coder:7b"):
        c.chat(MSGS)


def test_retries_connection_errors_then_succeeds():
    c, s = client({"/api/tags": [FakeResponse(200, TAGS)],
                   "/api/chat": [requests.ConnectionError("refused"), FakeResponse(503, {"error": "busy"}),
                                 FakeResponse(200, chat_body())]})
    r = c.chat(MSGS)
    assert r.attempts == 3


def test_server_down_gives_clear_error():
    c, _ = client({"/api/tags": [requests.ConnectionError("refused")]}, retries=1)
    with pytest.raises(LLMConnectionError, match="Start the Ollama app"):
        c.chat(MSGS)


def test_4xx_is_not_retried():
    c, s = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(400, {"error": "bad request"})]})
    with pytest.raises(LLMError, match="bad request"):
        c.chat(MSGS)
    assert sum(1 for q in s.requests if q["path"] == "/api/chat") == 1


def test_persistent_5xx_raises_server_error():
    c, _ = client({"/api/tags": [FakeResponse(200, TAGS)], "/api/chat": [FakeResponse(500, {"error": "boom"})]}, retries=1)
    with pytest.raises(LLMError, match="server error"):
        c.chat(MSGS)


def test_404_model_not_found_from_chat():
    c, _ = client({"/api/tags": [FakeResponse(200, TAGS)],
                   "/api/chat": [FakeResponse(404, {"error": "model 'x' not found"})]})
    with pytest.raises(ModelNotFoundError):
        c.chat(MSGS)
