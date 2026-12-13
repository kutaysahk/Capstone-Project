# Developer entrypoints (ARCHITECTURE §7.1). M0 targets only; later milestones add theirs.
# Recipes run in bash with strict mode so any failing pipeline stage fails the target.
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c

# Dataset directories that exist right now (benchmark/datasets arrives in M6, fixtures in M3).
DATASET_DIRS := $(wildcard benchmark/datasets tests/fixtures/datasets)

.PHONY: check-env setup lint typecheck test checksums

# Phase 0 gate (§1.4.5); `make check-env ARGS=--no-llm` runs it offline.
check-env:
	bash scripts/check_env.sh $(ARGS)

# Install the exact locked environment (all dependency groups).
setup:
	uv sync --all-groups --locked

# Lint and format checks for Python, plus shellcheck for shell scripts (P8).
lint:
	uv run ruff check .
	uv run ruff format --check .
	shellcheck scripts/*.sh

# Strict static typing of the source tree.
typecheck:
	uv run mypy src

# Unit tests (the handoff gate together with check-env, ROADMAP §9.2).
test:
	uv run pytest tests/unit -q

# Regenerate the dataset manifest (§7.5.2). Only in a reviewed `dataset-change` PR, before F1.
# `xargs -r` prevents hashing empty stdin when no dataset files exist.
checksums:
	@test -n "$(DATASET_DIRS)" || { echo "checksums: no dataset directories exist yet" >&2; exit 1; }
	find $(DATASET_DIRS) -type f \( -name '*.csv' -o -name '*.xlsx' \) -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum > benchmark/checksums.sha256
