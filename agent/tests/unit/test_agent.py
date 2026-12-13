from dataclasses import replace
from pathlib import Path

import pytest

from fakes import FakeExecutor, FakeLLM, reply
from trdabench.agent import STATUS_NO_CODE, Agent
from trdabench.config import AgentConfig, AppConfig
from trdabench.trace import TraceStore


def config(card: str = "none") -> AppConfig:
    cfg = AppConfig()
    cfg.agent = replace(AgentConfig(), card=card)
    return cfg


def data(tmp_path: Path) -> Path:
    path = tmp_path / "satış.csv"
    path.write_text("a;b\n1;2\n", encoding="utf-8")
    return path


def test_generate_builds_messages_and_extracts(tmp_path):
    llm = FakeLLM([reply("result = 3")])
    gen = Agent(llm, config()).generate("  Toplam satış nedir?  ", data(tmp_path))
    assert gen.code == "result = 3\n" and gen.extraction.method == "fenced_python"
    system, user = llm.calls[0]
    assert system["role"] == "system" and "DATA_PATH" in system["content"]
    assert "Question:\nToplam satış nedir?\n" in user["content"]
    assert "satış.csv (csv file)" in user["content"]
    assert gen.card_mode == "none" and gen.card is None
    assert gen.to_dict()["llm"]["prompt_tokens"] == 120


def test_card_ignored_when_mode_none(tmp_path):
    llm = FakeLLM([reply("result = 1")])
    gen = Agent(llm, config("none")).generate("Soru?", data(tmp_path), card={"encoding": "x"})
    assert gen.card_mode == "none" and "DATA CONTEXT" not in llm.calls[0][1]["content"]


def test_card_used_when_external(tmp_path):
    llm = FakeLLM([reply("result = 1")])
    gen = Agent(llm, config("external")).generate("Soru?", data(tmp_path), card={"separator": ";"})
    assert gen.card_mode == "external"
    assert '=== DATA CONTEXT ===\nseparator: ";"' in llm.calls[0][1]["content"]


def test_external_without_card_runs_without(tmp_path):
    gen = Agent(FakeLLM([reply("result = 1")]), config("external")).generate("Soru?", data(tmp_path))
    assert gen.card_mode == "none"


def test_feedback_passes_through_for_a_loop(tmp_path):
    llm = FakeLLM([reply("raise KeyError"), reply("result = 2")])
    agent = Agent(llm, config())
    first = agent.generate("Soru?", data(tmp_path))
    second = agent.generate("Soru?", data(tmp_path), feedback="KeyError: 'Tutar'", previous_code=first.code)
    content = llm.calls[1][1]["content"]
    assert "KeyError: 'Tutar'" in content and "raise KeyError" in content
    assert second.had_feedback and second.had_previous_code and second.code == "result = 2\n"


def test_empty_question_rejected(tmp_path):
    with pytest.raises(ValueError):
        Agent(FakeLLM(["x"]), config()).generate("   ", data(tmp_path))


def test_solve_executes_and_logs(tmp_path):
    executor = FakeExecutor()
    store = TraceStore(tmp_path / "t.sqlite")
    run_id = store.start_run({"x": 1}, model="fake")
    path = data(tmp_path)
    attempt = Agent(FakeLLM([reply("result = 41")]), config()).solve(
        "Soru?", path, executor, trace=store, run_id=run_id, task_id="T1", expected="41")
    assert attempt.status == "ok" and attempt.execution.result["value"] == 41
    assert executor.runs[0]["data"] == [path] and executor.runs[0]["attempt_id"] == attempt.attempt_id
    row = store.get_attempt(attempt.attempt_id)
    assert row["task_id"] == "T1" and row["code"] == "result = 41\n" and row["expected"] == "41"
    assert row["data_sha256"][0] and row["sandbox_status"] == "ok"
    store.close()


def test_solve_without_code_does_not_execute(tmp_path):
    executor = FakeExecutor()
    attempt = Agent(FakeLLM(["Bu soruyu cevaplayamam."]), config()).solve("Soru?", data(tmp_path), executor)
    assert attempt.status == STATUS_NO_CODE and attempt.execution is None and executor.runs == []


def test_solve_multiple_files(tmp_path):
    a, b = tmp_path / "a.xlsx", tmp_path / "b.csv"
    a.write_bytes(b"x")
    b.write_text("y", encoding="utf-8")
    executor = FakeExecutor()
    llm = FakeLLM([reply("result = 1")])
    Agent(llm, config()).solve("Soru?", [a, b], executor)
    assert executor.runs[0]["data"] == [a, b]
    assert "1. a.xlsx (xlsx file)" in llm.calls[0][1]["content"]


def test_trace_requires_run_id(tmp_path):
    with pytest.raises(ValueError):
        Agent(FakeLLM([reply("result = 1")]), config()).solve(
            "Soru?", data(tmp_path), FakeExecutor(), trace=TraceStore(tmp_path / "t.sqlite"))
