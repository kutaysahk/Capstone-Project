"""Environment checks with actionable fixes (`trdabench doctor`)."""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from typing import Any, Callable, List, Optional

from trdabench.config import AppConfig
from trdabench.llm import LLMConnectionError, ModelNotFoundError, OllamaClient


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def check_python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    ok = sys.version_info >= (3, 10)
    return Check("Python", ok, version, "" if ok else "Install Python 3.10 or newer and recreate the venv.")


def check_docker(config: AppConfig, client_factory: Optional[Callable[[], Any]] = None) -> List[Check]:
    """Docker reachable, and the sandbox image present with the configured tag."""
    if client_factory is None:
        try:
            from trdabench.sandbox.dockerlib import docker
        except ImportError:
            return [Check("Docker SDK", False, "the 'docker' package is not installed in this environment",
                          'Activate the agent venv, then from the agent folder run:  pip install -e ".[dev]"')]
        client_factory = docker.from_env
    try:
        client = client_factory()
        client.ping()
    except Exception as exc:  # noqa: BLE001 - any failure means "not reachable"
        return [Check("Docker", False, f"not reachable: {exc}",
                      "Start Docker Desktop and wait until it shows 'Engine running'.")]
    checks = [Check("Docker", True, "engine reachable")]
    tag = config.sandbox.image
    try:
        image = client.images.get(tag)
        checks.append(Check("Sandbox image", True, f"{tag} ({str(getattr(image, 'id', ''))[:19]})"))
    except Exception:  # noqa: BLE001 - docker.errors.ImageNotFound and API errors alike
        checks.append(Check("Sandbox image", False, f"{tag} not found",
                            "Run:  trdabench build-image"))
    return checks


def check_ollama(config: AppConfig, client: Optional[OllamaClient] = None) -> List[Check]:
    """Ollama reachable and the configured model pulled."""
    client = client or OllamaClient(replace(config.llm, retries=0, timeout_s=10.0))  # a check, not a job: fail fast
    try:
        client.list_models()
    except LLMConnectionError as exc:
        return [Check("Ollama", False, str(exc).split(" (")[0],
                      "Start the Ollama app (or run `ollama serve`).")]
    except Exception as exc:  # noqa: BLE001
        return [Check("Ollama", False, str(exc), "Check llm.base_url in the config.")]
    checks = [Check("Ollama", True, f"reachable at {config.llm.base_url}")]
    try:
        digest = client.model_digest()
        checks.append(Check("Model", True, f"{config.llm.model} (digest {str(digest)[:12]})"))
    except ModelNotFoundError:
        checks.append(Check("Model", False, f"{config.llm.model} not pulled", f"Run:  ollama pull {config.llm.model}"))
    checks.append(Check("Context window", True, f"num_ctx={config.llm.num_ctx}, num_predict={config.llm.num_predict}"))
    return checks


def run_checks(config: AppConfig, docker_factory: Optional[Callable[[], Any]] = None,
               ollama: Optional[OllamaClient] = None) -> List[Check]:
    return [check_python(), *check_docker(config, docker_factory), *check_ollama(config, ollama)]
