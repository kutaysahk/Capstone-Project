"""EnvSettings validation (ARCHITECTURE §7.2.9), including loopback rules (P6-exempt file)."""

from pathlib import Path  # P1: temp .env files are Paths

import pytest  # fixtures and raises()
from pydantic import ValidationError  # the error EnvSettings raises on bad input

from tdagent.settings import EnvSettings, repo_root  # unit under test

# Env vars EnvSettings reads; cleared so the developer's shell can never leak into a test.
_ENV_KEYS = ("OLLAMA_BASE_URL", "TDAGENT_HOST_ROLE", "TDAGENT_RUNS_DIR")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove settings variables from the process environment for every test."""
    # raising=False because most shells do not define them at all.
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _load(tmp_path: Path, text: str) -> EnvSettings:
    """Write `text` as a temporary .env and load EnvSettings from it."""
    # Isolated .env file so the real repo .env is never read by tests.
    env_file = tmp_path / ".env"
    # P2: explicit UTF-8 and LF.
    env_file.write_text(text, encoding="utf-8", newline="\n")
    # _env_file overrides the class-level path for this instance only.
    return EnvSettings(_env_file=env_file)


def test_repo_root_contains_pyproject() -> None:
    """repo_root() points at the directory holding pyproject.toml."""
    # The project file only exists at the true root.
    assert (repo_root() / "pyproject.toml").is_file()


def test_example_env_loads_as_dev() -> None:
    """The committed .env.example is itself a valid dev configuration."""
    # Load the template exactly as teammates copy it.
    s = EnvSettings(_env_file=repo_root() / ".env.example")
    # Role and endpoint come straight from the template.
    assert s.host_role == "dev"
    # Host part of the parsed URL is the loopback IP.
    assert s.ollama_base_url.host == "127.0.0.1"
    # Relative runs dir is anchored at the repo root.
    assert s.runs_dir == repo_root() / "runs"


def test_official_with_loopback_ok(tmp_path: Path) -> None:
    """An official host with a loopback endpoint is accepted."""
    # Minimal official configuration.
    s = _load(tmp_path, "OLLAMA_BASE_URL=http://127.0.0.1:11434\nTDAGENT_HOST_ROLE=official\n")
    # Role is stored as given.
    assert s.host_role == "official"


def test_official_with_lan_ip_rejected(tmp_path: Path) -> None:
    """An official host must never use a LAN or remote endpoint."""
    # 192.168.x.x is a private but non-loopback address.
    with pytest.raises(ValidationError, match="loopback"):
        _load(tmp_path, "OLLAMA_BASE_URL=http://192.168.1.5:11434\nTDAGENT_HOST_ROLE=official\n")


def test_official_with_hostname_rejected(tmp_path: Path) -> None:
    """A DNS name cannot prove loopback, so the official role rejects it."""
    # `localhost` is a name, not an IP literal.
    with pytest.raises(ValidationError, match="loopback"):
        _load(tmp_path, "OLLAMA_BASE_URL=http://localhost:11434\nTDAGENT_HOST_ROLE=official\n")


def test_dev_with_lan_ip_allowed(tmp_path: Path) -> None:
    """Dev hosts may use the ROADMAP R2 fallback endpoints (never reportable)."""
    # Non-loopback endpoint is fine for a dev role.
    s = _load(tmp_path, "OLLAMA_BASE_URL=http://192.168.1.5:11434\nTDAGENT_HOST_ROLE=dev\n")
    # Loaded without error.
    assert s.host_role == "dev"


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:11434/", "http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/api"],
)
def test_url_with_path_rejected(tmp_path: Path, url: str) -> None:
    """The endpoint is the server root: no trailing slash and no /v1 (the client appends it)."""
    # Each URL carries a path component.
    with pytest.raises(ValidationError, match="server root"):
        _load(tmp_path, f"OLLAMA_BASE_URL={url}\nTDAGENT_HOST_ROLE=dev\n")


def test_missing_url_rejected(tmp_path: Path) -> None:
    """OLLAMA_BASE_URL is required and has no default."""
    # Only the role is present.
    with pytest.raises(ValidationError, match="ollama_base_url"):
        _load(tmp_path, "TDAGENT_HOST_ROLE=dev\n")


def test_missing_role_rejected(tmp_path: Path) -> None:
    """TDAGENT_HOST_ROLE is required."""
    # Only the endpoint is present.
    with pytest.raises(ValidationError, match="TDAGENT_HOST_ROLE"):
        _load(tmp_path, "OLLAMA_BASE_URL=http://127.0.0.1:11434\n")


def test_invalid_role_rejected(tmp_path: Path) -> None:
    """Only `official` and `dev` are valid roles."""
    # `prod` is not in the Literal.
    with pytest.raises(ValidationError):
        _load(tmp_path, "OLLAMA_BASE_URL=http://127.0.0.1:11434\nTDAGENT_HOST_ROLE=prod\n")


def test_unknown_key_rejected(tmp_path: Path) -> None:
    """extra="forbid": a misspelled key in .env is an error, not silently ignored."""
    # OLLAMA_URL is a typo of OLLAMA_BASE_URL.
    text = "OLLAMA_BASE_URL=http://127.0.0.1:11434\nTDAGENT_HOST_ROLE=dev\nOLLAMA_URL=x\n"
    # The extra key triggers the forbid rule.
    with pytest.raises(ValidationError, match="ollama_url"):
        _load(tmp_path, text)


def test_runs_dir_under_mnt_rejected(tmp_path: Path) -> None:
    """The runs dir must not live on the Windows filesystem (/mnt/<drive>)."""
    # Absolute /mnt path as a WSL user might type it.
    text = (
        "OLLAMA_BASE_URL=http://127.0.0.1:11434\nTDAGENT_HOST_ROLE=dev\nTDAGENT_RUNS_DIR=/mnt/c/r\n"
    )
    # The validator refuses it.
    with pytest.raises(ValidationError, match="/mnt/"):
        _load(tmp_path, text)


def test_missing_env_file_rejected(tmp_path: Path) -> None:
    """Without .env (and no process env) the required fields are missing."""
    # Point at a file that does not exist.
    with pytest.raises(ValidationError):
        EnvSettings(_env_file=tmp_path / "absent.env")
