"""Import guard for the Docker SDK for Python (the `docker` package).

The agent folder contains a `docker/` directory (the image build context). When
the Docker SDK is not installed and Python runs with that folder on sys.path,
`import docker` silently resolves to the directory as a namespace package and
fails later with confusing attribute errors. This module imports the SDK once
and fails immediately with an actionable message instead.
"""

from __future__ import annotations

MISSING_SDK = (
    "The Docker SDK for Python (the 'docker' package) is not installed in this Python "
    "environment{found}. Activate the agent venv and run:  pip install -e \".[dev]\"  "
    "(from the agent folder)."
)

try:
    import docker
    from docker.errors import DockerException, ImageNotFound, NotFound
    from docker.types import Mount
except ImportError as exc:  # also raised when `docker` is the namespace folder
    raise ImportError(MISSING_SDK.format(found="")) from exc

if not hasattr(docker, "from_env"):  # pragma: no cover - only with a broken environment
    _where = ", ".join(str(p) for p in getattr(docker, "__path__", [])) or "an unrelated module"
    raise ImportError(MISSING_SDK.format(found=f" ('import docker' found {_where} instead)"))

__all__ = ["DockerException", "ImageNotFound", "Mount", "NotFound", "docker"]
