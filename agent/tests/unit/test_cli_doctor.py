import csv
import json
from pathlib import Path

import pytest

from fakes import FakeExecutor, FakeLLM, reply
from trdabench import cli
from trdabench.config import AppConfig, load_config
from trdabench.doctor import check_docker, check_ollama, run_checks
from trdabench.llm import LLMConnectionError, ModelNotFoundError
from trdabench.session import Session


def write_config(tmp_path: Path) -> Path:
    path = tmp_path / "cfg.yaml"
    db = (tmp_path / "trace.sqlite").as_posix()
    path.write_text(f"trace:\n  db_path: '{db}'\ndatasets:\n  root: data\n  sources:\n    v:\n      raw: raw/v.csv\n",
                    encoding="utf-8")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "v.csv").write_text("a\n1\n", encoding="utf-8")
    return path


class Factory:
    def __init__(self, replies):
        self.llm = FakeLLM(replies)
        self.executors = []

    def __call__(self, cfg: AppConfig) -> Session:
        executor = FakeExecutor()
        self.executors.append(executor)
        return Session(cfg, llm=self.llm, executor=executor)


def test_run_prints_summary(tmp_path, capsys):
    cfg = write_config(tmp_path)
    factory = Factory([reply("result = 12")])
    code = cli.main(["--config", str(cfg), "run", "--file", str(tmp_path / "data/raw/v.csv"),
                     "--question", "Toplam kaç?", "--show-code"], make_session=factory)
    out = capsys.readouterr().out
    assert code == 0 and "status:      ok" in out and "12" in out and "result = 12" in out
    assert "Toplam kaç?" in factory.llm.calls[0][1]["content"]


def test_run_with_card_enables_external(tmp_path, capsys):
    cfg = write_config(tmp_path)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"separator": ";"}), encoding="utf-8")
    factory = Factory([reply("result = 1")])
    cli.main(["--config", str(cfg), "run", "--file", str(tmp_path / "data/raw/v.csv"), "--question", "Soru?",
              "--card", str(card)], make_session=factory)
    assert "DATA CONTEXT" in factory.llm.calls[0][1]["content"]


def test_run_missing_file(tmp_path, capsys):
    assert cli.main(["--config", str(write_config(tmp_path)), "run", "--file", "nope.csv", "--question", "q"],
                    make_session=Factory(["x"])) == 2


def test_batch_questions_csv_resumes(tmp_path, capsys):
    cfg = write_config(tmp_path)
    questions = tmp_path / "questions.csv"
    questions.write_text("id,dataset,question,correct\nQ1,v,Bir?,1\nQ2,v,İki?,2\nQ3,v,Üç?,3\n", encoding="utf-8")
    out = tmp_path / "res.jsonl"
    factory = Factory([reply("result = 1"), reply("raise KeyError"), reply("result = 3")])
    assert cli.main(["--config", str(cfg), "batch", "--tasks", str(questions), "--out", str(out), "--limit", "2"],
                    make_session=factory) == 0
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert [l["id"] for l in lines] == ["Q1", "Q2"]
    assert lines[0]["expected"] == "1" and lines[0]["status"] == "ok" and lines[0]["result"]["value"] == 1
    assert lines[1]["status"] == "exception" and lines[1]["error"]["type"] == "KeyError"
    assert lines[0]["question"] == "Bir?" and lines[0]["tokens"]["prompt"] == 120 and lines[0]["run_id"]
    assert factory.executors[0].closed is False  # injected executor: the caller owns it
    cli.main(["--config", str(cfg), "batch", "--tasks", str(questions), "--out", str(out)], make_session=factory)
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert [l["id"] for l in lines] == ["Q1", "Q2", "Q3"]
    config = load_config(cfg)
    from trdabench.trace import TraceStore
    with TraceStore(config.trace.db_path) as store:
        attempts = store.attempts()
        assert len(attempts) == 3 and {a["task_id"] for a in attempts} == {"Q1", "Q2", "Q3"}


def test_batch_only_and_bad_line(tmp_path):
    cfg = write_config(tmp_path)
    tasks = tmp_path / "t.jsonl"
    tasks.write_text('{"id": "a", "question": "q", "file": "data/raw/v.csv"}\n'
                     '{"id": "b", "question": "q2", "file": "data/raw/v.csv"}\n', encoding="utf-8")
    out = tmp_path / "r.jsonl"
    out.write_text("not json\n", encoding="utf-8")
    cli.main(["--config", str(cfg), "batch", "--tasks", str(tasks), "--out", str(out), "--only", "b"],
             make_session=Factory([reply("result = 1")]))
    ids = [json.loads(l)["id"] for l in out.read_text(encoding="utf-8").splitlines()[1:]]
    assert ids == ["b"]


def test_batch_bad_task_file_is_usage_error(tmp_path, capsys):
    cfg = write_config(tmp_path)
    bad = tmp_path / "q.csv"
    bad.write_text("id,dataset,question\nZ,unknown,q\n", encoding="utf-8")
    assert cli.main(["--config", str(cfg), "batch", "--tasks", str(bad)], make_session=Factory(["x"])) == 2
    assert "unknown dataset" in capsys.readouterr().out


def test_batch_stops_when_llm_is_down(tmp_path, capsys):
    cfg = write_config(tmp_path)
    tasks = tmp_path / "t.jsonl"
    tasks.write_text('{"id": "a", "question": "q", "file": "data/raw/v.csv"}\n', encoding="utf-8")

    class DownLLM(FakeLLM):
        def model_digest(self):
            raise LLMConnectionError("cannot reach Ollama")

    def factory(c):
        return Session(c, llm=DownLLM(["x"]), executor=FakeExecutor())

    assert cli.main(["--config", str(cfg), "batch", "--tasks", str(tasks), "--out", str(tmp_path / "o.jsonl")],
                    make_session=factory) == 1
    assert "cannot reach Ollama" in capsys.readouterr().out


def test_export_import_commands(tmp_path, capsys):
    cfg = write_config(tmp_path)
    cli.main(["--config", str(cfg), "run", "--file", str(tmp_path / "data/raw/v.csv"), "--question", "Soru?"],
             make_session=Factory([reply("result = 1")]))
    assert cli.main(["--config", str(cfg), "export-annotations", "--out", str(tmp_path / "ann")]) == 0
    csv_path = tmp_path / "ann" / "annotations.csv"
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows[0].update(label="wrong", silent_error="yes", notes="note")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    assert cli.main(["--config", str(cfg), "import-annotations", "--csv", str(csv_path), "--annotator", "k"]) == 0
    assert "imported 1" in capsys.readouterr().out


def test_bad_config_is_usage_error(tmp_path, capsys):
    bad = tmp_path / "c.yaml"
    bad.write_text("llm:\n  model: ''\n", encoding="utf-8")
    assert cli.main(["--config", str(bad), "doctor"]) == 2


class FakeDocker:
    def __init__(self, image_ok=True, ping_ok=True):
        self.image_ok, self.ping_ok = image_ok, ping_ok
        self.images = self

    def ping(self):
        if not self.ping_ok:
            raise RuntimeError("pipe not found")

    def get(self, tag):
        if not self.image_ok:
            raise RuntimeError("no such image")
        return type("Img", (), {"id": "sha256:0123456789abcdef0123"})()


class FakeOllama:
    def __init__(self, up=True, pulled=True):
        self.up, self.pulled = up, pulled

    def list_models(self):
        if not self.up:
            raise LLMConnectionError("cannot reach Ollama at http://x (refused)")
        return []

    def model_digest(self):
        if not self.pulled:
            raise ModelNotFoundError("missing")
        return "abcdef0123456789"


def test_doctor_all_ok():
    checks = run_checks(AppConfig(), docker_factory=lambda: FakeDocker(), ollama=FakeOllama())
    assert all(c.ok for c in checks)
    assert {c.name for c in checks} >= {"Python", "Docker", "Sandbox image", "Ollama", "Model", "Context window"}


def test_doctor_reports_fixes():
    cfg = AppConfig()
    docker_checks = check_docker(cfg, lambda: FakeDocker(image_ok=False))
    assert not docker_checks[1].ok and "trdabench build-image" in docker_checks[1].fix
    assert "Docker Desktop" in check_docker(cfg, lambda: FakeDocker(ping_ok=False))[0].fix
    assert "ollama pull qwen2.5-coder:7b" in check_ollama(cfg, FakeOllama(pulled=False))[1].fix
    down = check_ollama(cfg, FakeOllama(up=False))
    assert len(down) == 1 and not down[0].ok and "ollama serve" in down[0].fix


def test_doctor_command_exit_code(tmp_path, monkeypatch, capsys):
    from trdabench import doctor
    monkeypatch.setattr(doctor, "run_checks", lambda config: [doctor.Check("X", False, "bad", "do y")])
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] X" in out and "fix: do y" in out
