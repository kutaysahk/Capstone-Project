"""Configuration loaded from YAML (configs/default.yaml).

Every switch the experiments vary lives here, so a configuration file fully
describes a run. Unknown keys are rejected to catch typos early.

Path rules: every relative path in a config file (`datasets.root`,
`trace.db_path`, `sandbox.results_dir`) is resolved against the folder that
contains that config file, never against the current working directory, so the
CLI behaves the same from any folder. Absolute paths are kept as they are.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import yaml

AGENT_DIR = Path(__file__).resolve().parents[2]
"""The agent project folder (CAPSTONE-SWE/agent) in an editable install."""
DEFAULT_CONFIG_PATH = AGENT_DIR / "configs" / "default.yaml"
DOCKER_DIR = AGENT_DIR / "docker"
"""Build context of the sandbox image (Dockerfile, harness, requirements.lock)."""
RUNS_DIR = AGENT_DIR / "runs"
"""Default home of everything a run writes (trace database, artifacts, results)."""

CARD_MODES = ("none", "external")


class ConfigError(ValueError):
    """Raised when a configuration file is invalid."""


@dataclass
class SandboxConfig:
    """Docker sandbox settings (see configs/default.yaml for meanings)."""

    image: str = "trdabench-sandbox:1.1"
    mode: str = "warm"
    pool_size: int = 2
    mem_limit: str = "512m"
    pids_limit: int = 64
    cpus: float = 1.0
    timeout_s: float = 10.0
    cold_backstop_s: float = 15.0
    ready_timeout_s: float = 60.0
    max_output_bytes: int = 20 * 1024 * 1024
    tmp_size: str = "64m"
    out_size: str = "64m"
    max_idle_s: int = 1800
    results_dir: Optional[str] = str(RUNS_DIR / "artifacts")
    remove_leftovers: bool = True

    def validate(self) -> None:
        if self.mode not in ("warm", "cold"):
            raise ConfigError(f"sandbox.mode must be 'warm' or 'cold', got {self.mode!r}")
        positives = {
            "pool_size": self.pool_size, "pids_limit": self.pids_limit, "cpus": self.cpus,
            "timeout_s": self.timeout_s, "cold_backstop_s": self.cold_backstop_s,
            "ready_timeout_s": self.ready_timeout_s, "max_output_bytes": self.max_output_bytes,
            "max_idle_s": self.max_idle_s,
        }
        for name, value in positives.items():
            if value <= 0:
                raise ConfigError(f"sandbox.{name} must be positive, got {value!r}")


@dataclass
class LLMConfig:
    """LLM gateway settings."""

    provider: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5-coder:7b"
    temperature: float = 0.0
    seed: Optional[int] = 42
    num_ctx: int = 8192
    num_predict: int = 2048
    timeout_s: float = 300.0
    keep_alive: str = "30m"
    retries: int = 2
    retry_backoff_s: float = 2.0
    ctx_warn_ratio: float = 0.9

    def validate(self) -> None:
        if self.provider != "ollama":
            raise ConfigError(f"llm.provider must be 'ollama', got {self.provider!r}")
        if not self.base_url.startswith(("http://", "https://")):
            raise ConfigError(f"llm.base_url must start with http:// or https://, got {self.base_url!r}")
        if not self.model:
            raise ConfigError("llm.model must not be empty")
        if not 0.0 <= self.temperature <= 2.0:
            raise ConfigError(f"llm.temperature must be in [0, 2], got {self.temperature!r}")
        for name in ("num_ctx", "num_predict", "timeout_s"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"llm.{name} must be positive, got {getattr(self, name)!r}")
        if self.retries < 0 or self.retry_backoff_s < 0:
            raise ConfigError("llm.retries and llm.retry_backoff_s must not be negative")
        if not 0.0 < self.ctx_warn_ratio <= 1.0:
            raise ConfigError(f"llm.ctx_warn_ratio must be in (0, 1], got {self.ctx_warn_ratio!r}")


@dataclass
class AgentConfig:
    """Prompt-building settings. The prompt text itself is versioned in code (PROMPT_VERSION)."""

    card: str = "none"
    card_max_chars: int = 6000
    card_max_list_items: int = 10
    card_max_value_chars: int = 200

    def validate(self) -> None:
        if self.card not in CARD_MODES:
            raise ConfigError(f"agent.card must be one of {CARD_MODES}, got {self.card!r}")
        for name in ("card_max_chars", "card_max_list_items", "card_max_value_chars"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"agent.{name} must be positive, got {getattr(self, name)!r}")


@dataclass
class TraceConfig:
    """Trace store settings."""

    db_path: str = str(RUNS_DIR / "trace.sqlite")
    enabled: bool = True

    def validate(self) -> None:
        if not self.db_path:
            raise ConfigError("trace.db_path must not be empty")


@dataclass
class DatasetsConfig:
    """Mapping from the data team's `dataset` names to input files.

    `sources[name][variant]` is one relative path or a list of them (multi-file
    questions). Datasets named `<injected_prefix><file name>` need no entry:
    they map to `<injected_dir>/<file name>`.
    """

    root: str = "../../data"
    variant: str = "raw"
    injected_prefix: str = "injected:"
    injected_dir: str = "injected"
    sources: Dict[str, Dict[str, Union[str, List[str]]]] = field(default_factory=dict)
    base_dir: Path = field(default=DEFAULT_CONFIG_PATH.parent, repr=False, compare=False)

    def validate(self) -> None:
        if not self.variant:
            raise ConfigError("datasets.variant must not be empty")
        for name, variants in self.sources.items():
            if not isinstance(variants, dict) or not variants:
                raise ConfigError(f"datasets.sources.{name} must map variant names to file paths")
            for variant, paths in variants.items():
                items = [paths] if isinstance(paths, str) else paths
                if not isinstance(items, list) or not items or not all(isinstance(p, str) and p for p in items):
                    raise ConfigError(f"datasets.sources.{name}.{variant} must be a path or a list of paths")

    @property
    def root_path(self) -> Path:
        root = Path(self.root)
        return root if root.is_absolute() else (self.base_dir / root).resolve()

    def resolve(self, dataset: str, variant: Optional[str] = None) -> List[Path]:
        """Return the input file(s) for a dataset name; raise ConfigError if unknown."""
        name = dataset.strip()
        if name.startswith(self.injected_prefix):
            file_name = name[len(self.injected_prefix):].strip()
            if not file_name:
                raise ConfigError(f"dataset {dataset!r} names no file")
            return [self.root_path / self.injected_dir / file_name]
        if name not in self.sources:
            raise ConfigError(f"unknown dataset {dataset!r}; add it to datasets.sources "
                              f"(known: {sorted(self.sources)})")
        chosen = variant or self.variant
        variants = self.sources[name]
        if chosen not in variants:
            raise ConfigError(f"dataset {dataset!r} has no variant {chosen!r} (has: {sorted(variants)})")
        paths = variants[chosen]
        items = [paths] if isinstance(paths, str) else list(paths)
        return [self.root_path / item for item in items]


@dataclass
class AppConfig:
    """Top-level configuration."""

    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    trace: TraceConfig = field(default_factory=TraceConfig)
    datasets: DatasetsConfig = field(default_factory=DatasetsConfig)
    source_path: Optional[Path] = field(default=None, compare=False)

    def to_dict(self) -> Dict[str, Any]:
        """Plain-data view for logging in the trace store."""
        data = {name: asdict(getattr(self, name)) for name in SECTIONS}
        data["datasets"].pop("base_dir", None)
        data["source_path"] = str(self.source_path) if self.source_path else None
        return data


SECTIONS = {
    "sandbox": SandboxConfig,
    "llm": LLMConfig,
    "agent": AgentConfig,
    "trace": TraceConfig,
    "datasets": DatasetsConfig,
}


def _build(cls: type, data: Dict[str, Any], section: str) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"section '{section}' must be a mapping")
    known = {f.name for f in fields(cls) if f.name != "base_dir"}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"unknown keys in '{section}': {sorted(unknown)}")
    try:
        return cls(**data)
    except TypeError as exc:
        raise ConfigError(f"invalid '{section}' section: {exc}") from exc


def _resolve_against(base: Path, value: str) -> str:
    """Resolve a relative path against `base`; keep absolute paths unchanged."""
    path = Path(value)
    return str(path if path.is_absolute() else (base / path).resolve())


def load_config(path: Union[str, Path, None] = None) -> AppConfig:
    """Load and validate a YAML config. With no path, load the default one."""
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{config_path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{config_path} must contain a mapping at the top level")
    unknown = set(raw) - set(SECTIONS)
    if unknown:
        raise ConfigError(f"unknown top-level sections: {sorted(unknown)}")
    built = {name: _build(cls, raw.get(name) or {}, name) for name, cls in SECTIONS.items()}
    config_dir = config_path.resolve().parent
    built["datasets"].base_dir = config_dir
    for section in built.values():
        section.validate()
    built["trace"].db_path = _resolve_against(config_dir, built["trace"].db_path)
    if built["sandbox"].results_dir is not None:
        built["sandbox"].results_dir = _resolve_against(config_dir, built["sandbox"].results_dir)
    return AppConfig(source_path=config_path.resolve(), **built)
