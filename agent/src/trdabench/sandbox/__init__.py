"""Docker sandbox: runs LLM-generated code and returns an evidence package."""

from trdabench.sandbox.models import ErrorInfo, ExecutionResult, Timings

__all__ = ["ErrorInfo", "ExecutionResult", "SandboxError", "SandboxExecutor", "Timings"]


def __getattr__(name: str):
    # The executor needs the `docker` package; import it only when asked for,
    # so the models stay usable without Docker installed.
    if name in ("SandboxExecutor", "SandboxError"):
        from trdabench.sandbox import executor

        return getattr(executor, name)
    raise AttributeError(name)
