"""The CLI and config must behave the same from any working directory."""

import json
from pathlib import Path

import pytest

from fakes import FakeExecutor, FakeLLM, reply
from trdabench import cli
from trdabench.config import AGENT_DIR, DEFAULT_CONFIG_PATH, DOCKER_DIR, load_config
from trdabench.doctor import check_docker
from trdabench.sandbox.image import ImageBuildError, build_image
from trdabench.session import Session

REPO_ROOT = AGENT_DIR.parent


def test_package_locates_its_own_folders():
    assert DEFAULT_CONFIG_PATH.is_file()
    assert (DOCKER_DIR / "Dockerfile").is_file() and (DOCKER_DIR / "executor_harness.py").is_file()


@pytest.mark.parametrize("where", ["tmp", "repo_root", "agent"])
def test_default_config_paths_ignore_cwd(where, tmp_path, monkeypatch):
    cwd = {"tmp": tmp_path, "repo_root": REPO_ROOT, "agent": AGENT_DIR}[where]
    monkeypatch.chdir(cwd)
    cfg = load_config()
    assert Path(cfg.trace.db_path) == AGENT_DIR / "runs" / "trace.sqlite"
    assert Path(cfg.sandbox.results_dir) == AGENT_DIR / "runs" / "artifacts"
    assert cfg.datasets.root_path == (REPO_ROOT / "data").resolve()


def test_custom_config_relative_paths_resolve_against_its_folder(tmp_path, monkeypatch):
    conf_dir = tmp_path / "conf"
    conf_dir.mkdir()
    absolute = (tmp_path / "elsewhere" / "t.sqlite").resolve()
    path = conf_dir / "c.yaml"
    path.write_text(f"trace:\n  db_path: '{absolute.as_posix()}'\nsandbox:\n  results_dir: out/art\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg = load_config(path)
    assert Path(cfg.trace.db_path) == absolute
    assert Path(cfg.sandbox.results_dir) == (conf_dir / "out" / "art").resolve()


def test_null_results_dir_stays_null(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("sandbox:\n  results_dir: null\n", encoding="utf-8")
    assert load_config(path).sandbox.results_dir is None


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "cfg" / "c.yaml"
    path.parent.mkdir()
    path.write_text("trace:\n  db_path: runs/trace.sqlite\ndatasets:\n  root: ../data\n  sources:\n"
                    "    v:\n      raw: raw/v.csv\n", encoding="utf-8")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "v.csv").write_text("a\n1\n", encoding="utf-8")
    return path


def _factory(replies):
    llm = FakeLLM(replies)
    return lambda cfg: Session(cfg, llm=llm, executor=FakeExecutor())


def test_batch_default_out_goes_to_runs_folder(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    questions = tmp_path / "q.csv"
    questions.write_text("id,dataset,question,correct\nQ1,v,Kaç?,1\n", encoding="utf-8")
    elsewhere = tmp_path / "somewhere_else"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cli.main(["--config", str(cfg), "batch", "--tasks", str(questions)],
                    make_session=_factory([reply("result = 1")])) == 0
    results = tmp_path / "cfg" / "runs" / "results.jsonl"
    assert json.loads(results.read_text(encoding="utf-8").splitlines()[0])["id"] == "Q1"
    assert not (elsewhere / "runs").exists()


def test_export_default_out_goes_to_runs_folder(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    monkeypatch.chdir(tmp_path)
    cli.main(["--config", str(cfg), "run", "--file", "data/raw/v.csv", "--question", "Kaç?"],
             make_session=_factory([reply("result = 1")]))
    assert cli.main(["--config", str(cfg), "export-annotations"]) == 0
    assert (tmp_path / "cfg" / "runs" / "annotation").is_dir()


def test_missing_input_reports_absolute_path(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--config", str(cfg), "run", "--file", "nope.csv", "--question", "q"],
                    make_session=_factory(["x"])) == 2
    assert str((tmp_path / "nope.csv").resolve()) in capsys.readouterr().out


def test_missing_tasks_file_reports_absolute_path(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--config", str(cfg), "batch", "--tasks", "missing.csv"], make_session=_factory([])) == 2
    assert str((tmp_path / "missing.csv").resolve()) in capsys.readouterr().out


class _FakeAPI:
    def __init__(self, chunks):
        self.chunks, self.kwargs = chunks, None

    def build(self, **kwargs):
        self.kwargs = kwargs
        return iter(self.chunks)


class _FakeImages:
    def get(self, tag):
        return type("Img", (), {"id": "sha256:abc123"})()


class _FakeClient:
    def __init__(self, chunks):
        self.api, self.images = _FakeAPI(chunks), _FakeImages()


def test_build_image_streams_and_uses_package_context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = _FakeClient([{"stream": "Step 1/9 : FROM python\n"}, {"status": "Pulling", "progress": "[==>]"},
                          {"stream": "Successfully built abc\n"}])
    lines = []
    image_id = build_image("trdabench-sandbox:test", client=client, output=lines.append)
    assert image_id == "sha256:abc123"
    assert client.api.kwargs["path"] == str(DOCKER_DIR) and client.api.kwargs["tag"] == "trdabench-sandbox:test"
    assert lines == ["Step 1/9 : FROM python", "Pulling [==>]", "Successfully built abc"]


def test_build_image_error_raises():
    client = _FakeClient([{"error": "no matching distribution", "errorDetail": {"message": "pip failed"}}])
    with pytest.raises(ImageBuildError, match="pip failed"):
        build_image("t", client=client, output=lambda _: None)


def test_build_image_missing_context(tmp_path):
    with pytest.raises(ImageBuildError, match="build context not found"):
        build_image("t", context=tmp_path, client=_FakeClient([]), output=lambda _: None)


def test_cli_build_image_uses_config_tag(tmp_path, monkeypatch, capsys):
    calls = {}

    def fake_build(tag, output=print, no_cache=False, **_):
        calls.update(tag=tag, no_cache=no_cache)
        return "sha256:feedbeef"

    monkeypatch.setattr("trdabench.sandbox.image.build_image", fake_build)
    assert cli.main(["build-image", "--no-cache"]) == 0
    assert calls == {"tag": load_config().sandbox.image, "no_cache": True}
    assert cli.main(["build-image", "--tag", "x:1"]) == 0 and calls["tag"] == "x:1"


def test_doctor_missing_image_suggests_build_image():
    class Images:
        def get(self, tag):
            raise LookupError(tag)

    class Client:
        images = Images()

        def ping(self):
            return True

    checks = check_docker(load_config(), client_factory=Client)
    assert not checks[1].ok and checks[1].fix == "Run:  trdabench build-image"
