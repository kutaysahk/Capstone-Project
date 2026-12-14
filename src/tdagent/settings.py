"""EnvSettings: the only reader of host-specific values, loaded from `.env` (§7.2.9)."""

import ipaddress  # loopback detection for the official-host endpoint rule
from pathlib import Path  # P1: every filesystem path is a Path
from typing import Literal, Self  # role literal and validator return type

from pydantic import AnyHttpUrl, Field, field_validator, model_validator  # typed fields + checks
from pydantic_settings import BaseSettings, SettingsConfigDict  # .env-backed settings model


def repo_root() -> Path:
    """Return the repository root; the single P1 helper every module uses to anchor paths."""
    # This file lives at <root>/src/tdagent/settings.py, so the root is three levels up.
    return Path(__file__).resolve().parents[2]


class EnvSettings(BaseSettings):
    """Host-specific settings; values come only from `<repo>/.env` or the process environment."""

    # .env at the repo root, UTF-8 (P2); unknown keys are an error so typos never pass silently.
    model_config = SettingsConfigDict(
        env_file=repo_root() / ".env",
        env_file_encoding="utf-8",
        extra="forbid",
    )

    # Ollama server root without /v1 (OLLAMA_BASE_URL); required, no default (§1.4.4).
    ollama_base_url: AnyHttpUrl
    # Machine role, cross-checked against WSL / Docker Desktop detection (§1.4.3).
    host_role: Literal["official", "dev"] = Field(validation_alias="TDAGENT_HOST_ROLE")
    # Telemetry/artifact directory, resolved relative to the repo root.
    runs_dir: Path = Field(default=Path("runs"), validation_alias="TDAGENT_RUNS_DIR")

    @field_validator("ollama_base_url", mode="before")
    @classmethod
    def _server_root_only(cls, value: object) -> object:
        """Reject a trailing slash or any path such as `/v1`: the client appends `/v1` itself."""
        # Only raw strings can carry the textual problems checked below.
        if isinstance(value, str):
            # Strip the scheme so the remaining text is `host[:port][/path]`.
            rest = value.split("://", 1)[-1]
            # Any "/" after the authority means a path or trailing slash was supplied.
            if "/" in rest:
                raise ValueError("OLLAMA_BASE_URL must be the server root: no path, no trailing /")
        # Pass the value on to AnyHttpUrl parsing.
        return value

    @field_validator("runs_dir", mode="after")
    @classmethod
    def _resolve_runs_dir(cls, value: Path) -> Path:
        """Anchor a relative runs dir at the repo root and forbid the Windows filesystem."""
        # Relative paths are repo-relative; absolute paths are kept as given.
        resolved = (repo_root() / value).resolve()
        # /mnt/<drive> is the Windows filesystem under WSL, which §1.4.2 forbids.
        if resolved.is_relative_to(Path("/mnt")):
            raise ValueError("TDAGENT_RUNS_DIR must not be under /mnt/")
        # Store the absolute path so every consumer sees the same location.
        return resolved

    @model_validator(mode="after")
    def _official_needs_loopback(self) -> Self:
        """On the official host the endpoint must be a loopback IP (§7.2.9, §1.4.3)."""
        # Dev hosts are not restricted here; only reportable collection is.
        if self.host_role == "official":
            # Host part of the URL; may be an IP or a DNS name.
            host = self.ollama_base_url.host or ""
            # A DNS name is not an IP literal, so it can never prove loopback.
            try:
                is_loopback = ipaddress.ip_address(host.strip("[]")).is_loopback
            except ValueError:
                is_loopback = False
            # Refuse so official runs never talk to a remote or LAN-exposed model server.
            if not is_loopback:
                raise ValueError("official host requires a loopback IP in OLLAMA_BASE_URL")
        # Validation passed; return the model unchanged.
        return self
