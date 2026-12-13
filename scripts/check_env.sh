#!/usr/bin/env bash
# Phase 0 environment gate (ARCHITECTURE §1.4.5): 11 fail-fast checks, exit code = failed check number.
# Usage: bash scripts/check_env.sh [--no-llm]
set -euo pipefail

# Default: run the Ollama checks 9-10.
NO_LLM=0
# Accept only the documented flag so typos never silently skip checks.
if [[ $# -gt 1 || ($# -eq 1 && "$1" != "--no-llm") ]]; then
  # Usage errors use 64 (EX_USAGE) so they never collide with check numbers 1-11.
  echo "usage: bash scripts/check_env.sh [--no-llm]" >&2
  exit 64
fi
# Record the offline mode requested by the caller.
if [[ $# -eq 1 ]]; then NO_LLM=1; fi

# All checks are repo-relative, so run from the repo root (the parent of scripts/).
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Print the failure line, the one fix line, and exit with the check number.
fail() {
  echo "FAIL [$2]: $3"  # $2 = check ID, $3 = problem description
  echo "FIX: $4"  # $4 = one exact command or DEV_SETUP.md section
  exit "$1"  # $1 = check number = exit code
}
# Report a passed check.
pass() { echo "PASS [$1]"; }
# Report a check that is skipped by an explicit rule (counts as passing).
skip() { echo "SKIP [$1]: $2"; }

# Kernel release string; contains "microsoft"/"WSL" only under WSL 2 (§1.4.3 item 2).
OSRELEASE="$(cat /proc/sys/kernel/osrelease)"
# Case-insensitive WSL detection, used by checks 4 and 11.
IS_WSL=0
if grep -qiE 'microsoft|wsl' <<<"$OSRELEASE"; then IS_WSL=1; fi

# Check 1: the clone must live on the Linux filesystem, never under /mnt/<drive>.
if [[ "$(pwd -P)" == /mnt/* ]]; then
  fail 1 CWD_LINUX_FS "repo is under $(pwd -P)" \
    "Repo is on the Windows filesystem. Clone into ~/projects (DEV_SETUP §5)."
fi
pass CWD_LINUX_FS

# Check 2: never run as root (artifacts must stay owned by the normal user).
if [[ "$(id -u)" -eq 0 ]]; then
  fail 2 NOT_ROOT "running as root (uid 0)" \
    "Do not run as root; use your normal WSL/Ubuntu user."
fi
pass NOT_ROOT

# Check 3: line endings must not be rewritten; read autocrlf (unset is fine, hence || true).
AUTOCRLF="$(git config core.autocrlf || true)"
# Git accepts several spellings of boolean true; normalize to lowercase before comparing.
if [[ "${AUTOCRLF,,}" =~ ^(true|yes|on|1)$ || ! -f .gitattributes ]]; then
  fail 3 GIT_EOL "core.autocrlf='${AUTOCRLF}' or .gitattributes missing" \
    "git config --global core.autocrlf false && git add --renormalize ."
fi
pass GIT_EOL

# Check 4: the Docker daemon (Engine or Desktop) must answer through the docker CLI.
if ! docker info >/dev/null 2>&1; then
  # Official hosts run Docker Engine via systemd; WSL dev hosts rely on Docker Desktop.
  if [[ "$IS_WSL" -eq 1 ]]; then
    fail 4 DOCKER_DAEMON "docker info failed" \
      "Start Docker Desktop and enable WSL integration for Ubuntu-24.04 (DEV_SETUP §2)."
  fi
  # Native Ubuntu: the Engine service is not running.
  fail 4 DOCKER_DAEMON "docker info failed" "sudo systemctl start docker"
fi
pass DOCKER_DAEMON

# Check 5: sandbox image identity + non-root selfcheck; skipped until M2 commits image.lock.
if [[ ! -f sandbox/image.lock ]]; then
  skip DOCKER_NONROOT "sandbox/image.lock does not exist yet (created in M2)"
else
  # Expected spec hash: the single line of sandbox/image.lock.
  LOCK_HASH="$(tr -d '[:space:]' <sandbox/image.lock)"
  # Spec-hash label of the local image; empty if the image is missing.
  IMAGE_HASH="$(docker image inspect --format '{{ index .Config.Labels "tdagent.spec_hash" }}' \
    tdagent-sandbox:1.0.0 2>/dev/null || true)"
  # A missing image or a stale build both show up as a label mismatch.
  if [[ "$IMAGE_HASH" != "$LOCK_HASH" ]]; then
    fail 5 DOCKER_NONROOT "image tdagent-sandbox:1.0.0 missing or spec_hash != sandbox/image.lock" \
      "make image"
  fi
  # The image must run as the invoking non-root user with no network.
  if ! docker run --rm --network none --user "$(id -u):$(id -g)" tdagent-sandbox:1.0.0 selfcheck \
    >/dev/null 2>&1; then
    fail 5 DOCKER_NONROOT "sandbox selfcheck failed as $(id -u):$(id -g)" "make image"
  fi
  pass DOCKER_NONROOT
fi

# Check 6: venv interpreter patch must equal .python-version, and uv.lock must match pyproject.
PIN="$(tr -d '[:space:]' <.python-version)"
# The venv interpreter must exist before its version can be compared.
if [[ ! -x .venv/bin/python ]]; then
  fail 6 PYTHON_PIN ".venv/bin/python missing" "uv sync --all-groups --locked"
fi
# Exact X.Y.Z of the venv interpreter.
VENV_PY="$(.venv/bin/python -c 'import platform; print(platform.python_version())')"
# Any patch drift between host and pin fails.
if [[ "$VENV_PY" != "$PIN" ]]; then
  fail 6 PYTHON_PIN ".venv Python ${VENV_PY} != .python-version ${PIN}" \
    "uv sync --all-groups --locked"
fi
# Lockfile drift (pyproject changed without re-locking) fails.
if ! uv lock --check >/dev/null 2>&1; then
  fail 6 PYTHON_PIN "uv lock --check failed (uv.lock out of date)" "uv sync --all-groups --locked"
fi
pass PYTHON_PIN

# Check 7: dataset bytes must match the manifest; an empty manifest passes only with no datasets.
MANIFEST=benchmark/checksums.sha256
# Fix line shared by every check-7 failure.
FIX7="git checkout -- benchmark/ && git add --renormalize . ; never open datasets in Excel (§7.5)."
# The manifest file itself is a committed M0 deliverable.
if [[ ! -f "$MANIFEST" ]]; then
  fail 7 DATASET_CHECKSUMS "$MANIFEST missing" "$FIX7"
fi
# Only search dataset directories that exist, so missing dirs never break `find`.
DATA_DIRS=()
for d in benchmark/datasets tests/fixtures/datasets; do
  if [[ -d "$d" ]]; then DATA_DIRS+=("$d"); fi
done
# Count .csv/.xlsx files; zero when neither directory exists yet.
N_DATA=0
if [[ ${#DATA_DIRS[@]} -gt 0 ]]; then
  N_DATA="$(find "${DATA_DIRS[@]}" -type f \( -name '*.csv' -o -name '*.xlsx' \) | wc -l)"
fi
# An empty manifest is a pass only while no dataset exists at all.
if [[ ! -s "$MANIFEST" ]]; then
  if [[ "$N_DATA" -eq 0 ]]; then
    skip DATASET_CHECKSUMS "manifest empty and no .csv/.xlsx datasets present"
  else
    fail 7 DATASET_CHECKSUMS "manifest is empty but ${N_DATA} dataset file(s) exist" "$FIX7"
  fi
else
  # Non-empty manifest: every listed file must match byte for byte.
  if ! sha256sum --check --strict --quiet "$MANIFEST"; then
    fail 7 DATASET_CHECKSUMS "sha256sum --check failed for $MANIFEST" "$FIX7"
  fi
  pass DATASET_CHECKSUMS
fi

# Check 8: .env must exist with an endpoint and a valid role (single config channel, §1.4.4).
if [[ ! -f .env ]]; then
  fail 8 ENV_FILE ".env missing" "cp .env.example .env and edit (DEV_SETUP §6)."
fi

# Read KEY's last value from .env without sourcing it (sourcing would execute arbitrary code).
env_value() {
  # Take the last KEY= line, drop CR and surrounding quotes.
  sed -n "s/^$1=//p" .env | tail -n 1 | tr -d '\r' | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}
# Endpoint root used by checks 9-10.
OLLAMA_BASE_URL="$(env_value OLLAMA_BASE_URL)"
# Host role used by check 11.
HOST_ROLE="$(env_value TDAGENT_HOST_ROLE)"
# Endpoint must be set and non-empty.
if [[ -z "$OLLAMA_BASE_URL" ]]; then
  fail 8 ENV_FILE "OLLAMA_BASE_URL unset or empty in .env" \
    "cp .env.example .env and edit (DEV_SETUP §6)."
fi
# Role must be exactly one of the two allowed values.
if [[ "$HOST_ROLE" != "official" && "$HOST_ROLE" != "dev" ]]; then
  fail 8 ENV_FILE "TDAGENT_HOST_ROLE='${HOST_ROLE}' is not official|dev" \
    "cp .env.example .env and edit (DEV_SETUP §6)."
fi
pass ENV_FILE

# Check 9: the local Ollama server answers (skipped offline).
if [[ "$NO_LLM" -eq 1 ]]; then
  skip OLLAMA_REACHABLE "--no-llm"
elif ! curl -fsS --max-time 5 "$OLLAMA_BASE_URL/api/version" >/dev/null 2>&1; then
  fail 9 OLLAMA_REACHABLE "GET $OLLAMA_BASE_URL/api/version failed" \
    "ollama serve is not reachable at $OLLAMA_BASE_URL. Inside WSL run: sudo systemctl start ollama (DEV_SETUP §4)."
else
  pass OLLAMA_REACHABLE
fi

# Check 10: the served model tag exists on the server (skipped offline).
if [[ "$NO_LLM" -eq 1 ]]; then
  skip OLLAMA_MODEL "--no-llm"
elif ! curl -fsS "$OLLAMA_BASE_URL/api/tags" 2>/dev/null | grep -qF '"tdagent-qwen35-4b:v1"'; then
  fail 10 OLLAMA_MODEL "tdagent-qwen35-4b:v1 not listed by $OLLAMA_BASE_URL/api/tags" \
    "ollama create tdagent-qwen35-4b:v1 -f configs/ollama/Modelfile.tdagent-qwen35-4b"
else
  pass OLLAMA_MODEL
fi

# Check 11: an official host must be native Ubuntu with Docker Engine (§1.4.3 items 2-3).
if [[ "$HOST_ROLE" == "official" ]]; then
  # Docker Desktop reports itself in the daemon's OperatingSystem field.
  DOCKER_OS="$(docker info --format '{{.OperatingSystem}}')"
  # Either WSL or Docker Desktop disqualifies the machine from the official role.
  if [[ "$IS_WSL" -eq 1 || "$DOCKER_OS" == *"Docker Desktop"* ]]; then
    fail 11 ROLE_CONSISTENCY "official role on WSL or Docker Desktop (${DOCKER_OS})" \
      "This machine cannot be the official host; set TDAGENT_HOST_ROLE=dev."
  fi
fi
pass ROLE_CONSISTENCY

# All checks passed: print the exact gate line the DoDs grep for.
if [[ "$NO_LLM" -eq 1 ]]; then
  echo "ENV OK (no-llm)"
else
  echo "ENV OK"
fi
