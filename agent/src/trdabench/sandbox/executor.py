"""Host side of the sandbox: one fresh container per attempt.

Warm mode keeps `pool_size` containers started in the background. Each one
has already imported pandas/numpy/matplotlib and waits for a task. An attempt
takes one ready container, hands it the code, and destroys it afterwards; a
replacement is warmed up in the background. No container ever runs two
attempts, so nothing leaks between attempts.

Cold mode starts a container per attempt with the code already in place.

Mounts per container (host paths are a private temp dir per container):

    <work>/in     -> /workspace/in       read-only   code.py + task.json
    <work>/data   -> /workspace/data     read-only   the input file(s), copied in at handover
    <work>/xfer   -> /workspace/.harness read-write  evidence + copied outputs
    tmpfs         -> /workspace/out      size-limited output dir for the code
    tmpfs         -> /tmp                size-limited scratch

Warm containers are started before the input is known, so the data dir is a
per-container folder that the host fills at handover. The container only
ever sees it read-only.

Every container is labelled with its executor's session id, the owner's
process id and host name. Leftover cleanup only removes containers whose
owner process is gone, so several executors (in one process or many) can
run side by side.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import queue
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Union

from trdabench.sandbox.dockerlib import DockerException, ImageNotFound, Mount, NotFound, docker

from trdabench.config import SandboxConfig
from trdabench.sandbox.models import ExecutionResult, Timings, assemble_result

logger = logging.getLogger("trdabench.sandbox")

LABEL_KEY = "trdabench"
LABEL_VALUE = "sandbox"
LABEL_SESSION = "trdabench.session"
LABEL_PID = "trdabench.pid"
LABEL_HOST = "trdabench.host"
HOST_NAME = platform.node() or "unknown"
WARM_TAKE_ATTEMPTS = 2  # a vanished or failed warm container is replaced once
HARNESS_PATH = "/opt/harness/executor_harness.py"
CONTAINER_IN = "/workspace/in"
CONTAINER_DATA = "/workspace/data"
CONTAINER_OUT = "/workspace/out"
CONTAINER_XFER = "/workspace/.harness"
FILE_POLL_S = 0.01
STATUS_POLL_S = 0.25
LOG_TAIL_BYTES = 20_000


class SandboxError(RuntimeError):
    """The sandbox could not run an attempt (Docker or setup problem)."""


DataInput = Union[str, Path, Sequence[Union[str, Path]], None]


def normalize_data_files(data: DataInput) -> List[Path]:
    """Turn the `data` argument of run() into a checked list of files.

    File names must be unique: all files land in one folder in the container.
    """
    if data is None:
        return []
    items = [data] if isinstance(data, (str, Path)) else list(data)
    files = [Path(item) for item in items]
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(f"input file not found: {path}")
    names = [path.name for path in files]
    if len(set(names)) != len(names):
        raise ValueError(f"input file names must be unique, got {names}")
    return files


class _Closed(Exception):
    """Internal: the executor was closed while a warm container was starting."""


@dataclass
class _Slot:
    """One container and its private host folders."""

    container: Any
    workdir: Path
    in_dir: Path
    data_dir: Path
    xfer_dir: Path
    created_at: float
    container_start_s: Optional[float] = None


def pid_alive(pid: int) -> bool:
    """True if a process with this id is running on this host."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        process_query_limited_information = 0x1000
        still_active = 259
        error_access_denied = 5
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return ctypes.get_last_error() == error_access_denied  # exists, but not ours to open
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True  # cannot tell: assume alive, never remove a live owner's container
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _is_leftover(labels: Dict[str, str]) -> bool:
    """A container is a leftover when its owner process on this host is gone."""
    pid_text = labels.get(LABEL_PID)
    if pid_text is None or LABEL_SESSION not in labels:
        return True  # created by an older version without owner labels
    if labels.get(LABEL_HOST) != HOST_NAME:
        return False  # owned by another machine sharing this Docker engine: not ours to judge
    try:
        pid = int(pid_text)
    except ValueError:
        return True
    return not pid_alive(pid)


def remove_leftover_containers(client: Any) -> int:
    """Remove sandbox containers whose owning process no longer exists.

    Containers of live executors, in this process or any other, are never
    touched.
    """
    removed = 0
    for container in client.containers.list(all=True, filters={"label": f"{LABEL_KEY}={LABEL_VALUE}"}):
        labels = dict(getattr(container, "labels", None) or {})
        if not _is_leftover(labels):
            continue
        try:
            container.remove(force=True)
            removed += 1
        except NotFound:
            pass
        except DockerException as exc:
            logger.warning("could not remove leftover container %s: %s", getattr(container, "id", "?"), exc)
    if removed:
        logger.info("removed %d leftover sandbox container(s)", removed)
    return removed


class SandboxExecutor:
    """Runs code in hardened, single-use Docker containers.

    Usage::

        with SandboxExecutor(config.sandbox) as sandbox:
            result = sandbox.run(code, "data/satis.csv")  # or a list of files

    `run` is thread-safe.
    """

    def __init__(self, config: SandboxConfig, client: Any = None) -> None:
        config.validate()
        self.config = config
        try:
            self._client = client or docker.from_env()
            self._client.ping()
        except DockerException as exc:
            raise SandboxError(f"cannot reach Docker; is Docker Desktop running? ({exc})") from exc
        try:
            self._client.images.get(config.image)
        except ImageNotFound as exc:
            raise SandboxError(
                f"image {config.image!r} not found; build it with: trdabench build-image"
            ) from exc
        if config.remove_leftovers:
            remove_leftover_containers(self._client)

        self.session_id = uuid.uuid4().hex[:12]
        self._labels = {
            LABEL_KEY: LABEL_VALUE,
            LABEL_SESSION: self.session_id,
            LABEL_PID: str(os.getpid()),
            LABEL_HOST: HOST_NAME,
        }
        self._lock = threading.Lock()
        self._closed = False
        self._live: Set[str] = set()
        self._pool: "queue.Queue[Union[_Slot, BaseException]]" = queue.Queue()
        self._spawner: Optional[ThreadPoolExecutor] = None
        if config.mode == "warm":
            self._spawner = ThreadPoolExecutor(max_workers=config.pool_size, thread_name_prefix="sandbox-warm")
            for _ in range(config.pool_size):
                self._spawn_warm_async()

    # ------------------------------------------------------------------ API

    def run(self, code: str, data: DataInput, attempt_id: Optional[str] = None) -> ExecutionResult:
        """Execute `code` once against the input file(s) and return its evidence.

        `data` is one path, a list of paths (multi-file questions) or None.
        Any extension works (.csv, .xlsx, ...): files are copied byte for byte.
        The code sees the first file as DATA_PATH and all of them as DATA_PATHS.
        """
        if self._closed:
            raise SandboxError("executor is closed")
        attempt_id = attempt_id or uuid.uuid4().hex[:12]
        files = normalize_data_files(data)
        if self.config.mode == "warm":
            return self._run_warm(code, files, attempt_id)
        return self._run_cold(code, files, attempt_id)

    def close(self) -> None:
        """Stop the pool and remove every container this executor started."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._spawner is not None:
            # Queued spawns are cancelled; running ones see _closed, stop
            # waiting and remove their own container before returning.
            self._spawner.shutdown(wait=True, cancel_futures=True)
        while True:
            try:
                item = self._pool.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, _Slot):
                self._destroy(item)
        with self._lock:
            leftover = list(self._live)
        for container_id in leftover:
            try:
                self._client.containers.get(container_id).remove(force=True)
            except NotFound:
                pass
        logger.debug("sandbox executor closed")

    def __enter__(self) -> "SandboxExecutor":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # ------------------------------------------------------------ warm mode

    def _spawn_warm_async(self) -> None:
        with self._lock:
            if self._closed or self._spawner is None:
                return
            self._spawner.submit(self._spawn_warm_into_pool)

    def _spawn_warm_into_pool(self) -> None:
        if self._closed:
            return
        try:
            slot = self._start_container(daemon=True)
            if slot is None:  # executor closed while the container was being created
                return
            self._wait_ready(slot)
        except _Closed:
            return
        except BaseException as exc:  # noqa: BLE001 - surfaced to the next run()
            if self._closed:
                return
            logger.error("warm container failed to start: %s", exc)
            self._pool.put(exc)
            return
        with self._lock:
            closed = self._closed
            if not closed:
                self._pool.put(slot)
        if closed:
            self._destroy(slot)

    def _wait_ready(self, slot: _Slot) -> None:
        deadline = time.monotonic() + self.config.ready_timeout_s
        marker = slot.xfer_dir / ".ready"
        next_status = time.monotonic()
        while time.monotonic() < deadline:
            if self._closed:
                self._destroy(slot)
                raise _Closed()
            if marker.exists():
                slot.container_start_s = time.monotonic() - slot.created_at
                return
            if time.monotonic() >= next_status:
                try:
                    slot.container.reload()
                except NotFound:
                    self._destroy(slot)
                    raise SandboxError("warm container was removed before it became ready") from None
                if slot.container.status in ("exited", "dead"):
                    logs = self._logs(slot.container)
                    self._destroy(slot)
                    raise SandboxError(f"warm container exited before ready:\n{logs}")
                next_status = time.monotonic() + STATUS_POLL_S
            time.sleep(FILE_POLL_S)
        self._destroy(slot)
        raise SandboxError(f"warm container not ready within {self.config.ready_timeout_s}s")

    def _take_warm_slot(self) -> "tuple[_Slot, float]":
        """Take a ready, still-existing warm container from the pool.

        A container that failed to start or vanished (removed from outside)
        is dropped and the next one is taken, up to WARM_TAKE_ATTEMPTS.
        """
        waited_from = time.monotonic()
        last_error: Optional[BaseException] = None
        for attempt in range(1, WARM_TAKE_ATTEMPTS + 1):
            try:
                item = self._pool.get(timeout=self.config.ready_timeout_s * 2)
            except queue.Empty as exc:
                raise SandboxError("no warm container became available") from exc
            self._spawn_warm_async()  # replace the container we just took
            if isinstance(item, BaseException):
                last_error = item
                logger.warning("warm container failed to start (try %d/%d): %s", attempt, WARM_TAKE_ATTEMPTS, item)
                continue
            try:
                item.container.reload()
                usable = item.container.status == "running"
            except NotFound:
                usable = False
            if usable:
                return item, time.monotonic() - waited_from
            logger.warning("warm container %s vanished or stopped before use (try %d/%d); replacing it",
                           getattr(item.container, "id", "?")[:12], attempt, WARM_TAKE_ATTEMPTS)
            last_error = SandboxError("warm container vanished before use")
            self._destroy(item)
        raise SandboxError(f"warm container failed to start: {last_error}") from last_error

    def _run_warm(self, code: str, files: List[Path], attempt_id: str) -> ExecutionResult:
        slot, queue_wait_s = self._take_warm_slot()
        try:
            self._write_task(slot, code, files, attempt_id)
            return self._finish(slot, attempt_id, "warm", time.monotonic(), self.config.timeout_s,
                                Timings(queue_wait_s=queue_wait_s, container_start_s=slot.container_start_s))
        finally:
            self._destroy(slot)

    # ------------------------------------------------------------ cold mode

    def _run_cold(self, code: str, files: List[Path], attempt_id: str) -> ExecutionResult:
        slot = self._prepare_slot()
        try:
            self._write_task(slot, code, files, attempt_id)
            started = time.monotonic()
            self._create_container(slot, daemon=False)
            return self._finish(slot, attempt_id, "cold", started, self.config.cold_backstop_s, Timings())
        finally:
            self._destroy(slot)

    # ------------------------------------------------------- shared helpers

    def _prepare_slot(self) -> _Slot:
        workdir = Path(tempfile.mkdtemp(prefix="trdabench_"))
        in_dir, data_dir, xfer_dir = workdir / "in", workdir / "data", workdir / "xfer"
        for d in (in_dir, data_dir, xfer_dir):
            d.mkdir()
        os.chmod(xfer_dir, 0o777)  # writable by the container user on Linux hosts
        return _Slot(container=None, workdir=workdir, in_dir=in_dir, data_dir=data_dir,
                     xfer_dir=xfer_dir, created_at=time.monotonic())

    def _start_container(self, daemon: bool) -> Optional[_Slot]:
        """Create a warm container; None if the executor closed meanwhile."""
        if self._closed:
            return None
        slot = self._prepare_slot()
        try:
            self._create_container(slot, daemon=daemon)
        except BaseException:
            self._destroy(slot)
            raise
        if self._closed:  # close() ran while Docker was creating it
            self._destroy(slot)
            return None
        return slot

    def _create_container(self, slot: _Slot, daemon: bool) -> None:
        cfg = self.config
        mounts = [
            Mount(target=CONTAINER_IN, source=str(slot.in_dir), type="bind", read_only=True),
            Mount(target=CONTAINER_DATA, source=str(slot.data_dir), type="bind", read_only=True),
            Mount(target=CONTAINER_XFER, source=str(slot.xfer_dir), type="bind", read_only=False),
        ]
        slot.created_at = time.monotonic()
        container = self._client.containers.run(
            cfg.image,
            command=["python", HARNESS_PATH, "--daemon" if daemon else "--once"],
            detach=True,
            mounts=mounts,
            network_mode="none",
            mem_limit=cfg.mem_limit,
            memswap_limit=cfg.mem_limit,
            pids_limit=cfg.pids_limit,
            nano_cpus=int(cfg.cpus * 1e9),
            user="1000:1000",
            read_only=True,
            tmpfs={
                "/tmp": f"size={cfg.tmp_size},mode=1777",
                CONTAINER_OUT: f"size={cfg.out_size},mode=1777",
            },
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            environment={
                "HARNESS_MAX_OUTPUT_BYTES": str(cfg.max_output_bytes),
                "HARNESS_MAX_IDLE_S": str(cfg.max_idle_s),
            },
            labels=dict(self._labels),
            auto_remove=False,
        )
        slot.container = container
        with self._lock:
            self._live.add(container.id)

    def _write_task(self, slot: _Slot, code: str, files: List[Path], attempt_id: str) -> None:
        names = []
        for path in files:
            shutil.copyfile(path, slot.data_dir / path.name)
            names.append(path.name)
        (slot.in_dir / "code.py").write_text(code, encoding="utf-8")
        task = {"attempt_id": attempt_id, "data_file": names[0] if names else None, "data_files": names}
        tmp = slot.in_dir / "task.json.tmp"
        tmp.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, slot.in_dir / "task.json")  # task.json appearing = go signal

    def _finish(self, slot: _Slot, attempt_id: str, mode: str, started: float,
                limit_s: float, timings: Timings) -> ExecutionResult:
        container = slot.container
        evidence_path = slot.xfer_dir / "evidence.json"
        deadline = started + limit_s
        timed_out = False
        next_status = time.monotonic()
        while True:
            now = time.monotonic()
            if evidence_path.exists():
                self._wait_exit(container, 5.0)
                break
            if now >= next_status:
                if not self._reload(container) or container.status in ("exited", "dead"):
                    break
                next_status = now + STATUS_POLL_S
            if now >= deadline:
                timed_out = True
                try:
                    container.kill()
                except (NotFound, DockerException):
                    pass
                self._wait_exit(container, 10.0)
                break
            time.sleep(FILE_POLL_S)
        timings.wall_s = time.monotonic() - started

        state = container.attrs.get("State", {}) if self._reload(container) else {}
        oom_killed = bool(state.get("OOMKilled", False))
        exit_code = state.get("ExitCode")
        logs = self._logs(container)

        evidence, detail = None, ""
        if not timed_out and evidence_path.exists():
            evidence, detail = self._read_evidence(evidence_path)
        files = self._collect_files(slot, attempt_id)
        result = assemble_result(
            attempt_id=attempt_id, mode=mode, timed_out=timed_out, oom_killed=oom_killed,
            exit_code=exit_code, evidence=evidence, logs=logs, files=files, timings=timings,
            extra_detail=detail,
        )
        logger.info("attempt %s (%s): %s in %.2fs", attempt_id, mode, result.status, timings.wall_s)
        return result

    @staticmethod
    def _reload(container: Any) -> bool:
        """Refresh container state; False if the container no longer exists."""
        try:
            container.reload()
            return True
        except NotFound:
            logger.warning("container %s disappeared", getattr(container, "id", "?")[:12])
            return False

    def _wait_exit(self, container: Any, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self._reload(container) or container.status in ("exited", "dead"):
                return
            time.sleep(0.05)
        try:
            container.kill()
        except (NotFound, DockerException):
            pass

    def _read_evidence(self, path: Path) -> "tuple[Optional[Dict[str, Any]], str]":
        size = path.stat().st_size
        if size > self.config.max_output_bytes:
            return None, f"evidence.json is {size} bytes, above max_output_bytes"
        try:
            return json.loads(path.read_text(encoding="utf-8")), ""
        except (ValueError, OSError) as exc:
            return None, f"evidence.json unreadable: {exc}"

    def _collect_files(self, slot: _Slot, attempt_id: str) -> List[str]:
        """Copy the code's output files to results_dir/<attempt_id>/."""
        source = slot.xfer_dir / "files"
        if self.config.results_dir is None or not source.is_dir():
            return []
        dest = Path(self.config.results_dir) / attempt_id
        budget = self.config.max_output_bytes
        copied: List[str] = []
        for path in sorted(p for p in source.rglob("*") if p.is_file()):
            size = path.stat().st_size
            if size > budget:
                logger.warning("attempt %s: skipped %s (output budget exhausted)", attempt_id, path.name)
                continue
            target = dest / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            budget -= size
            copied.append(str(target.resolve()))
        return copied

    def _logs(self, container: Any) -> str:
        try:
            raw = container.logs(stdout=True, stderr=True)
        except (NotFound, DockerException):
            return ""
        return raw[-LOG_TAIL_BYTES:].decode("utf-8", errors="replace")

    def _destroy(self, slot: _Slot) -> None:
        if slot.container is not None:
            try:
                slot.container.remove(force=True)
            except (NotFound, DockerException):
                pass
            with self._lock:
                self._live.discard(slot.container.id)
        shutil.rmtree(slot.workdir, ignore_errors=True)
