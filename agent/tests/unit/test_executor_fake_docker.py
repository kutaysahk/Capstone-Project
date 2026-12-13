"""Drive the real SandboxExecutor with a fake Docker client.

The fake "container" runs the real harness as a local subprocess, with the
bind mounts mapped to environment variables. This checks the executor's
control flow (warm pool, handover, timeout kill, status, file copy-back)
without Docker. Security limits are covered by tests/docker.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import types
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("pandas")
pytest.importorskip("matplotlib")

try:
    import docker

    _HAVE_DOCKER = hasattr(docker, "from_env")  # the repo's docker/ folder is not the package
except ImportError:
    _HAVE_DOCKER = False

if not _HAVE_DOCKER:  # make the executor importable without the docker package
    errors = types.ModuleType("docker.errors")

    class DockerException(Exception):
        pass

    class ImageNotFound(DockerException):
        pass

    class NotFound(DockerException):
        pass

    errors.DockerException, errors.ImageNotFound, errors.NotFound = DockerException, ImageNotFound, NotFound
    dtypes = types.ModuleType("docker.types")

    class Mount(dict):
        def __init__(self, target, source, type="volume", read_only=False):
            super().__init__(Target=target, Source=source, Type=type, ReadOnly=read_only)

    dtypes.Mount = Mount
    stub = types.ModuleType("docker")
    stub.errors, stub.types = errors, dtypes
    stub.from_env = lambda: None
    sys.modules.update({"docker": stub, "docker.errors": errors, "docker.types": dtypes})

from docker.errors import NotFound  # noqa: E402  (real or stub)

from trdabench.config import SandboxConfig  # noqa: E402
from trdabench.sandbox.executor import (  # noqa: E402
    LABEL_HOST, LABEL_KEY, LABEL_PID, LABEL_SESSION, LABEL_VALUE, HOST_NAME, SandboxExecutor,
)

HARNESS = Path(__file__).resolve().parents[2] / "docker" / "executor_harness.py"
ENV_FOR_TARGET = {
    "/workspace/in": "HARNESS_IN",
    "/workspace/data": "HARNESS_DATA",
    "/workspace/.harness": "HARNESS_XFER",
}


class FakeContainer:
    def __init__(self, command, mounts, environment, labels=None, registry=None):
        self.id = uuid.uuid4().hex
        self.labels = dict(labels or {})
        self._registry = registry if registry is not None else {}
        self._registry[self.id] = self
        self._out = tempfile.mkdtemp(prefix="fake_out_")
        env = dict(__import__("os").environ)
        env.update(environment)
        env.update({ENV_FOR_TARGET[m["Target"]]: m["Source"] for m in mounts})
        env.update({"HARNESS_OUT": self._out, "MPLCONFIGDIR": tempfile.mkdtemp(), "MPLBACKEND": "Agg"})
        self._proc = subprocess.Popen([sys.executable, str(HARNESS), command[-1]], env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._killed = False
        self.status = "running"
        self.attrs = {}

    def reload(self):
        if self.id not in self._registry:
            raise NotFound(f"No such container: {self.id}")
        code = self._proc.poll()
        if code is not None:
            self.status = "exited"
            self.attrs = {"State": {"ExitCode": 137 if self._killed else code, "OOMKilled": False}}

    def kill(self):
        self._killed = True
        self._proc.kill()
        self._proc.wait()

    def logs(self, stdout=True, stderr=True):
        if self._proc.poll() is None:
            return b""
        return self._proc.stderr.read() or b""

    def remove(self, force=False):
        if self.id not in self._registry:
            raise NotFound(f"No such container: {self.id}")
        if self._proc.poll() is None:
            self.kill()
        del self._registry[self.id]


class _IdleProc:
    """Stands in for the process of a container that is not running a harness."""

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self):
        return 0


class FakeImages:
    def get(self, name):
        return object()


class FakeClient:
    """A Docker client whose containers run the real harness as subprocesses.

    Several executors may share one client: they then share its container
    registry, like executors talking to the same Docker Desktop.
    """

    def __init__(self, run_delay_s=0.0):
        self.containers = self
        self.images = FakeImages()
        self.registry = {}
        self.started = 0
        self.run_delay_s = run_delay_s

    def ping(self):
        return True

    def get(self, container_id):
        try:
            return self.registry[container_id]
        except KeyError:
            raise NotFound(f"No such container: {container_id}") from None

    def list(self, all=False, filters=None):
        wanted = (filters or {}).get("label")
        key, _, value = (wanted or "").partition("=")
        return [c for c in list(self.registry.values())
                if not wanted or c.labels.get(key) == value]

    def run(self, image, command, mounts, environment, **kwargs):
        assert kwargs["network_mode"] == "none" and kwargs["read_only"] is True
        assert kwargs["user"] == "1000:1000" and kwargs["pids_limit"] == 64
        assert kwargs["mem_limit"] == kwargs["memswap_limit"] == "512m"
        assert kwargs["cap_drop"] == ["ALL"]
        labels = kwargs["labels"]
        assert labels[LABEL_KEY] == LABEL_VALUE and labels[LABEL_SESSION] and labels[LABEL_PID] == str(os.getpid())
        if self.run_delay_s:
            time.sleep(self.run_delay_s)
        self.started += 1
        return FakeContainer(command, mounts, environment, labels=labels, registry=self.registry)

    def add_idle_container(self, labels):
        """Register a stopped container with the given labels (a leftover)."""
        container = FakeContainer.__new__(FakeContainer)
        container.id = uuid.uuid4().hex
        container.labels = dict(labels)
        container._registry = self.registry
        container._proc = _IdleProc()
        container._killed = False
        container.status = "exited"
        container.attrs = {"State": {"ExitCode": 0, "OOMKilled": False}}
        self.registry[container.id] = container
        return container


def make(mode, tmp_path, client=None, **overrides):
    settings = dict(mode=mode, pool_size=1, timeout_s=8, cold_backstop_s=20,
                    results_dir=str(tmp_path / "artifacts"))
    settings.update(overrides)
    cfg = replace(SandboxConfig(), **settings)
    client = client or FakeClient()
    return SandboxExecutor(cfg, client=client), client


def wait_for_pool(ex, size=1, timeout_s=60):
    deadline = time.monotonic() + timeout_s
    while ex._pool.qsize() < size:
        assert time.monotonic() < deadline, "warm pool never filled"
        time.sleep(0.05)


def dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_warm_pool_runs_each_container_once(tmp_path):
    csv = tmp_path / "s.csv"
    csv.write_text("a,b\n1,2\n", encoding="utf-8")
    ex, client = make("warm", tmp_path)
    try:
        first = ex.run(
            "import pandas as pd\nimport matplotlib.pyplot as plt\n"
            "df = pd.read_csv(DATA_PATH)\nresult = int(df['a'].sum())\n"
            "plt.plot([1, 2]); plt.savefig(OUT_DIR + '/c.png')\n",
            csv,
        )
        second = ex.run("result = 'iki'\n", None)
    finally:
        ex.close()
    assert first.status == "ok", first.to_json(indent=2)
    assert first.result["value"] == 1
    assert first.timings.queue_wait_s is not None and first.timings.container_start_s is not None
    assert any(Path(f).name == "c.png" and Path(f).is_file() for f in first.files)
    assert second.result["value"] == "iki"
    assert client.started >= 3  # 1 initial + a replacement after each run


def test_timeout_kills_container(tmp_path):
    ex, _ = make("warm", tmp_path, timeout_s=2)
    try:
        res = ex.run("while True:\n    pass\n", None)
    finally:
        ex.close()
    assert res.status == "timeout" and res.timed_out
    assert res.timings.wall_s < 6


def test_cold_mode_and_exception(tmp_path):
    ex, _ = make("cold", tmp_path)
    try:
        res = ex.run("x = 1\nraise ValueError('bozuk')\n", None)
    finally:
        ex.close()
    assert res.status == "exception" and res.mode == "cold"
    assert res.error.type == "ValueError" and res.error.line_no == 2


def test_os_exit_is_no_evidence(tmp_path):
    ex, _ = make("cold", tmp_path)
    try:
        res = ex.run("import os\nos._exit(0)\n", None)
    finally:
        ex.close()
    assert res.status == "no_evidence"


def test_two_executors_coexist_with_leftover_cleanup(tmp_path):
    client = FakeClient()
    base = {LABEL_KEY: LABEL_VALUE}
    stale_old = client.add_idle_container(base)  # older version: no owner labels
    stale_dead = client.add_idle_container({**base, LABEL_SESSION: "x", LABEL_PID: str(dead_pid()), LABEL_HOST: HOST_NAME})
    alive_other = client.add_idle_container({**base, LABEL_SESSION: "y", LABEL_PID: str(os.getpid()), LABEL_HOST: HOST_NAME})
    other_host = client.add_idle_container({**base, LABEL_SESSION: "z", LABEL_PID: "1", LABEL_HOST: "elsewhere"})

    warm, _ = make("warm", tmp_path, client=client, remove_leftovers=True)
    cold = None
    try:
        wait_for_pool(warm)
        cold, _ = make("cold", tmp_path, client=client, remove_leftovers=True)  # must not touch warm's pool
        assert warm.session_id != cold.session_id
        first = warm.run("result = 1\n", None)
        second = cold.run("result = 2\n", None)
    finally:
        warm.close()
        if cold is not None:
            cold.close()
    assert first.status == "ok", first.to_json(indent=2)
    assert second.status == "ok", second.to_json(indent=2)
    assert stale_old.id not in client.registry and stale_dead.id not in client.registry
    assert alive_other.id in client.registry and other_host.id in client.registry
    sandbox = [c for c in client.registry.values() if c.labels.get(LABEL_SESSION) not in ("y", "z")]
    assert sandbox == [], "closed executors must leave no containers behind"


def test_close_during_refill_leaves_nothing(tmp_path):
    client = FakeClient(run_delay_s=0.5)  # close() lands while containers are being created
    ex, _ = make("warm", tmp_path, client=client, pool_size=2)
    started = time.monotonic()
    ex.close()
    assert time.monotonic() - started < 30
    assert client.registry == {}, "a container created during close() was left behind"
    with pytest.raises(Exception):
        ex.run("result = 1\n", None)


def test_vanished_warm_container_is_replaced(tmp_path):
    ex, client = make("warm", tmp_path)
    try:
        wait_for_pool(ex)
        victim = next(iter(client.registry.values()))
        victim.remove(force=True)  # removed from outside, e.g. by another tool
        res = ex.run("result = 'tamam'\n", None)
    finally:
        ex.close()
    assert res.status == "ok", res.to_json(indent=2)
    assert res.result["value"] == "tamam"
    assert client.started >= 2


def test_multiple_files_of_any_type(tmp_path):
    a = tmp_path / "nüfus.xlsx"
    a.write_bytes(b"not really excel")
    b = tmp_path / "gsyh.csv"
    b.write_text("x\n1\n", encoding="utf-8")
    ex, _ = make("cold", tmp_path)
    try:
        res = ex.run("import os\nresult = [os.path.basename(p) for p in DATA_PATHS]\n", [a, b])
    finally:
        ex.close()
    assert res.status == "ok" and res.result["value"] == ["nüfus.xlsx", "gsyh.csv"]


def test_input_file_checks(tmp_path):
    from trdabench.sandbox.executor import normalize_data_files

    a = tmp_path / "a.csv"
    a.write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    same_name = tmp_path / "sub" / "a.csv"
    same_name.write_text("y", encoding="utf-8")
    assert normalize_data_files(None) == [] and normalize_data_files(str(a)) == [a]
    with pytest.raises(FileNotFoundError):
        normalize_data_files(tmp_path / "missing.csv")
    with pytest.raises(ValueError, match="unique"):
        normalize_data_files([a, same_name])
