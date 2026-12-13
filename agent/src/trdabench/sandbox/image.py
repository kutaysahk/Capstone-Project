"""Build the sandbox image from the agent's docker/ folder (`trdabench build-image`).

The build context is located from the package itself (config.DOCKER_DIR), so the
command works from any working directory.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional

from trdabench.config import DOCKER_DIR

logger = logging.getLogger("trdabench.sandbox.image")


class ImageBuildError(RuntimeError):
    """The sandbox image could not be built."""


def build_image(
    tag: str,
    context: Path = DOCKER_DIR,
    client: Optional[Any] = None,
    output: Callable[[str], None] = print,
    no_cache: bool = False,
) -> str:
    """Build `context` (Dockerfile + harness) as `tag`, streaming the build log to `output`.

    Returns the image id. Raises ImageBuildError when the context is missing or
    the build fails.
    """
    dockerfile = context / "Dockerfile"
    if not dockerfile.is_file():
        raise ImageBuildError(
            f"build context not found: {dockerfile} does not exist. Install the agent in editable "
            f"mode (pip install -e \".[dev]\" from the agent folder) so the docker/ folder is found."
        )
    if client is None:
        from trdabench.sandbox.dockerlib import docker

        client = docker.from_env()
    logger.info("building %s from %s", tag, context)
    stream = client.api.build(path=str(context), tag=tag, rm=True, forcerm=True, decode=True, nocache=no_cache)
    for chunk in stream:
        if not isinstance(chunk, dict):
            continue
        if "error" in chunk:
            detail = chunk.get("errorDetail", {}).get("message") or chunk["error"]
            raise ImageBuildError(f"docker build failed: {str(detail).strip()}")
        text = chunk.get("stream")
        if text is None and "status" in chunk:
            text = chunk["status"] + (f" {chunk['progress']}" if chunk.get("progress") else "")
        if text:
            for line in str(text).rstrip("\n").splitlines():
                if line.strip():
                    output(line)
    image = client.images.get(tag)
    return str(getattr(image, "id", ""))
