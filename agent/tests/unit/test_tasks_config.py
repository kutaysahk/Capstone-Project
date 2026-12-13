import json
from pathlib import Path

import pytest

from trdabench.config import ConfigError, DatasetsConfig, load_config
from trdabench.tasks import TaskError, load_tasks

QUESTIONS = (
    "id,dataset,question,correct,trap,error_type,trap_explanation\n"
    "T1,vehicles,2025'te kaç otomobil trafiğe kaydedildi?,\"1,120,427\",\"7,937,237\",Runs but gives a wrong answer,x\n"
    "X1,population + GDP,Soru?,Ankara,Kocaeli,y,z\n"
    "I1,injected: g.csv,Soru 3?,5,6,e,f\n"
)


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "data"
    for rel in ("raw/v.xlsx", "raw/p.xlsx", "raw/g.xlsx", "clean/v.csv", "injected/g.csv"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x")
    return root


def datasets(root: Path) -> DatasetsConfig:
    cfg = DatasetsConfig(root=str(root), sources={
        "vehicles": {"raw": "raw/v.xlsx", "clean": "clean/v.csv"},
        "population + GDP": {"raw": ["raw/p.xlsx", "raw/g.xlsx"]},
    })
    cfg.validate()
    return cfg


def test_questions_csv_mapping(tmp_path, data_root):
    path = tmp_path / "questions.csv"
    path.write_text(QUESTIONS, encoding="utf-8")
    tasks = load_tasks(path, datasets(data_root))
    t1, x1, i1 = tasks
    assert t1.question == "2025'te kaç otomobil trafiğe kaydedildi?" and t1.expected == "1,120,427"
    assert t1.files == [data_root / "raw/v.xlsx"] and t1.meta["trap"] == "7,937,237" and t1.meta["variant"] == "raw"
    assert x1.files == [data_root / "raw/p.xlsx", data_root / "raw/g.xlsx"]
    assert i1.files == [data_root / "injected/g.csv"] and i1.meta["variant"] == "injected"


def test_questions_csv_variant_and_unknown(tmp_path, data_root):
    path = tmp_path / "q.csv"
    path.write_text("id,dataset,question\nT1,vehicles,Soru?\n", encoding="utf-8")
    assert load_tasks(path, datasets(data_root), "clean")[0].files == [data_root / "clean/v.csv"]
    with pytest.raises(TaskError, match="no variant"):
        load_tasks(path, datasets(data_root), "other")
    bad = tmp_path / "bad.csv"
    bad.write_text("id,dataset,question\nZ,unknown,Soru?\n", encoding="utf-8")
    with pytest.raises(TaskError, match="unknown dataset"):
        load_tasks(bad, datasets(data_root))


def test_jsonl_tasks(tmp_path, data_root):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.csv").write_text("x", encoding="utf-8")
    (tmp_path / "card.json").write_text("{}", encoding="utf-8")
    lines = [
        {"id": "a", "question": "Soru?", "file": "d/a.csv", "card": "card.json", "expected": 3, "level": 2},
        {"id": "b", "question": "Soru 2?", "data_file": "d/a.csv"},
        {"id": "c", "question": "Soru 3?", "files": ["d/a.csv"]},
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n\n", encoding="utf-8")
    a, b, c = load_tasks(path, datasets(data_root))
    assert a.files == [tmp_path / "d" / "a.csv"] and a.card == tmp_path / "card.json" and a.expected == "3"
    assert a.meta == {"level": 2} and b.files == c.files == a.files


def test_task_file_errors(tmp_path, data_root):
    dup = tmp_path / "dup.jsonl"
    dup.write_text('{"id": "a", "question": "q"}\n{"id": "a", "question": "q"}\n', encoding="utf-8")
    with pytest.raises(TaskError, match="duplicate"):
        load_tasks(dup, datasets(data_root))
    missing = tmp_path / "m.jsonl"
    missing.write_text('{"id": "a", "question": "q", "file": "nope.csv"}\n', encoding="utf-8")
    with pytest.raises(TaskError, match="not found"):
        load_tasks(missing, datasets(data_root))
    with pytest.raises(TaskError):
        load_tasks(tmp_path / "x.txt", datasets(data_root))


def test_default_config_sections_and_data_mapping():
    cfg = load_config()
    assert cfg.sandbox.image == "trdabench-sandbox:1.1"
    assert cfg.llm.model == "qwen2.5-coder:7b" and cfg.llm.num_ctx == 8192 and cfg.llm.temperature == 0.0
    assert cfg.agent.card == "none" and cfg.trace.db_path.endswith("trace.sqlite")
    assert set(cfg.datasets.sources) >= {"vehicles", "population", "GDP", "CPI", "population + GDP"}
    assert cfg.to_dict()["llm"]["model"] == "qwen2.5-coder:7b"
    repo_data = cfg.datasets.root_path
    if (repo_data / "raw").is_dir():  # only inside the team repo
        for name in cfg.datasets.sources:
            for variant in cfg.datasets.sources[name]:
                assert all(p.is_file() for p in cfg.datasets.resolve(name, variant)), (name, variant)


@pytest.mark.parametrize("yaml_text", [
    "llm:\n  provider: openai\n",
    "llm:\n  temperature: 5\n",
    "agent:\n  card: always\n",
    "datasets:\n  sources:\n    x: {}\n",
    "trace:\n  db_path: ''\n",
    "nonsense: 1\n",
    "llm: [1, 2]\n",
])
def test_invalid_configs(tmp_path, yaml_text):
    path = tmp_path / "c.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
