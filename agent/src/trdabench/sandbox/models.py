"""The evidence package: what one sandboxed attempt produced.

`ExecutionResult` is the hand-off object for everyone downstream of the
sandbox: the ground-truth comparison, the critic and the correction loop.
It is plain data and serializes to JSON with `to_json()`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Possible values of ExecutionResult.status.
STATUS_OK = "ok"  # code ran to the end
STATUS_EXCEPTION = "exception"  # code raised (traceback in .error)
STATUS_SYSTEM_EXIT = "system_exit"  # code called sys.exit()
STATUS_TIMEOUT = "timeout"  # host killed the container at the time limit
STATUS_OOM = "oom"  # kernel killed the container at the memory limit
STATUS_HARNESS_CRASH = "harness_crash"  # the harness itself failed
STATUS_NO_EVIDENCE = "no_evidence"  # container ended without evidence (e.g. os._exit)

STATUSES = frozenset({
    STATUS_OK, STATUS_EXCEPTION, STATUS_SYSTEM_EXIT, STATUS_TIMEOUT,
    STATUS_OOM, STATUS_HARNESS_CRASH, STATUS_NO_EVIDENCE,
})

HARNESS_FATAL_EXIT_CODE = 70
HARNESS_FATAL_MARKER = "HARNESS_FATAL"


@dataclass
class ErrorInfo:
    """Where and why the code failed."""

    type: str
    message: str
    line_no: Optional[int] = None  # line in the LLM code (1-based)
    line_src: Optional[str] = None  # that line's source text
    traceback: str = ""  # traceback starting at the LLM code's frame
    in_pandas: bool = False  # the innermost frame was inside pandas


@dataclass
class Timings:
    """Durations in seconds. None when not measured in this mode."""

    queue_wait_s: Optional[float] = None  # waiting for a warm container
    container_start_s: Optional[float] = None  # container start until ready
    import_s: Optional[float] = None  # library imports inside the container
    exec_s: Optional[float] = None  # the LLM code itself
    wall_s: Optional[float] = None  # host: handover until finished


@dataclass
class ExecutionResult:
    """Evidence package for one attempt."""

    attempt_id: str
    mode: str  # "warm" or "cold"
    status: str
    status_detail: str = ""
    exit_code: Optional[int] = None  # container exit code
    code_exit_status: Any = None  # argument of sys.exit(), if called
    oom_killed: bool = False
    timed_out: bool = False
    error: Optional[ErrorInfo] = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    container_logs: str = ""
    result: Dict[str, Any] = field(default_factory=lambda: {"present": False})
    charts: List[Dict[str, Any]] = field(default_factory=list)
    plotly: List[Dict[str, Any]] = field(default_factory=list)
    conversions: List[Dict[str, Any]] = field(default_factory=list)
    backend_requests: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)  # host paths of copied outputs
    timings: Timings = field(default_factory=Timings)
    versions: Dict[str, Any] = field(default_factory=dict)
    harness_errors: List[str] = field(default_factory=list)

    @property
    def ran_without_error(self) -> bool:
        """True when the code finished normally (says nothing about correctness)."""
        return self.status == STATUS_OK

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, default=str)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionResult":
        data = dict(data)
        error = data.pop("error", None)
        timings = data.pop("timings", None) or {}
        return cls(
            error=ErrorInfo(**error) if error else None,
            timings=Timings(**timings),
            **data,
        )


def determine_status(
    *,
    timed_out: bool,
    oom_killed: bool,
    exit_code: Optional[int],
    evidence: Optional[Dict[str, Any]],
    logs: str,
) -> Tuple[str, str]:
    """Decide the attempt status from what the host observed.

    Order matters: a host kill or an OOM kill outranks any evidence, because
    evidence written before the kill does not describe the final state.
    Exit code 137 means SIGKILL; when the host did not kill the container
    and the kernel reports no OOM, the cause is unknown and said so.
    """
    if timed_out:
        return STATUS_TIMEOUT, "killed by the host at the time limit"
    if oom_killed:
        return STATUS_OOM, "killed by the kernel at the memory limit"
    if evidence is not None:
        status = evidence.get("status")
        if status in (STATUS_OK, STATUS_EXCEPTION, STATUS_SYSTEM_EXIT):
            return status, ""
        return STATUS_HARNESS_CRASH, f"evidence has unknown status {status!r}"
    if exit_code == HARNESS_FATAL_EXIT_CODE and HARNESS_FATAL_MARKER in logs:
        return STATUS_HARNESS_CRASH, "the harness failed; see container_logs"
    if exit_code == 137:
        return STATUS_NO_EVIDENCE, "killed_unknown: SIGKILL without OOM or host timeout"
    return STATUS_NO_EVIDENCE, f"container exited with code {exit_code} without writing evidence"


def assemble_result(
    *,
    attempt_id: str,
    mode: str,
    timed_out: bool,
    oom_killed: bool,
    exit_code: Optional[int],
    evidence: Optional[Dict[str, Any]],
    logs: str,
    files: List[str],
    timings: Timings,
    extra_detail: str = "",
) -> ExecutionResult:
    """Build an ExecutionResult from host observations and harness evidence."""
    status, detail = determine_status(
        timed_out=timed_out, oom_killed=oom_killed, exit_code=exit_code, evidence=evidence, logs=logs
    )
    detail = "; ".join(d for d in (detail, extra_detail) if d)
    ev = evidence or {}
    inner = ev.get("timings") or {}
    timings.import_s = inner.get("import_s", timings.import_s)
    timings.exec_s = inner.get("exec_s", timings.exec_s)
    error = ev.get("error")
    return ExecutionResult(
        attempt_id=attempt_id,
        mode=mode,
        status=status,
        status_detail=detail,
        exit_code=exit_code,
        code_exit_status=ev.get("exit_code"),
        oom_killed=oom_killed,
        timed_out=timed_out,
        error=ErrorInfo(**error) if error else None,
        stdout=ev.get("stdout", ""),
        stderr=ev.get("stderr", ""),
        stdout_truncated=bool(ev.get("stdout_truncated", False)),
        stderr_truncated=bool(ev.get("stderr_truncated", False)),
        container_logs=logs,
        result=ev.get("result") or {"present": False},
        charts=ev.get("charts", []),
        plotly=ev.get("plotly", []),
        conversions=ev.get("conversions", []),
        backend_requests=ev.get("backend_requests", []),
        files=files,
        timings=timings,
        versions=ev.get("versions", {}),
        harness_errors=ev.get("harness_errors", []),
    )
