"""Status logic, evidence package and config loading."""

from __future__ import annotations

import json

import pytest

from trdabench.config import ConfigError, load_config
from trdabench.sandbox.models import ExecutionResult, Timings, assemble_result, determine_status


@pytest.mark.parametrize("kwargs, expected", [
    (dict(timed_out=True, oom_killed=False, exit_code=137, evidence=None, logs=""), "timeout"),
    (dict(timed_out=False, oom_killed=True, exit_code=137, evidence=None, logs=""), "oom"),
    (dict(timed_out=False, oom_killed=False, exit_code=0, evidence={"status": "ok"}, logs=""), "ok"),
    (dict(timed_out=False, oom_killed=False, exit_code=0, evidence={"status": "exception"}, logs=""), "exception"),
    (dict(timed_out=False, oom_killed=False, exit_code=0, evidence={"status": "system_exit"}, logs=""), "system_exit"),
    (dict(timed_out=False, oom_killed=False, exit_code=70, evidence=None, logs="HARNESS_FATAL\n..."), "harness_crash"),
    (dict(timed_out=False, oom_killed=False, exit_code=0, evidence=None, logs=""), "no_evidence"),
    (dict(timed_out=True, oom_killed=False, exit_code=137, evidence={"status": "ok"}, logs=""), "timeout"),
])
def test_determine_status(kwargs, expected):
    assert determine_status(**kwargs)[0] == expected


def test_sigkill_without_cause_is_flagged():
    status, detail = determine_status(timed_out=False, oom_killed=False, exit_code=137, evidence=None, logs="")
    assert status == "no_evidence" and "killed_unknown" in detail


def test_assemble_and_roundtrip():
    evidence = {
        "status": "exception", "exit_code": None,
        "error": {"type": "KeyError", "message": "'Tutar'", "line_no": 3, "line_src": "df['Tutar']",
                  "traceback": "tb", "in_pandas": True},
        "stdout": "", "stderr": "", "result": {"present": False},
        "timings": {"import_s": 1.2, "exec_s": 0.1}, "versions": {"pandas": "3.0.5"},
    }
    res = assemble_result(attempt_id="a1", mode="warm", timed_out=False, oom_killed=False, exit_code=0,
                          evidence=evidence, logs="", files=[], timings=Timings(queue_wait_s=0.0, wall_s=0.3))
    assert res.status == "exception" and res.error.line_no == 3
    assert res.timings.exec_s == 0.1 and res.timings.wall_s == 0.3
    again = ExecutionResult.from_dict(json.loads(res.to_json()))
    assert again == res


def test_default_config_loads():
    cfg = load_config()
    assert cfg.sandbox.mode == "warm"
    assert cfg.sandbox.mem_limit == "512m"
    assert cfg.sandbox.timeout_s == 10


def test_bad_config_rejected(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("sandbox:\n  mode: lukewarm\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)
    typo = tmp_path / "typo.yaml"
    typo.write_text("sandbox:\n  mem_limt: 1g\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(typo)
