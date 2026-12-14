# CLAUDE.md

Research instrument for investigating self-correction in local LLM data-analysis agents on Turkish tabular datasets. Correctness, reproducibility, and simplicity beat cleverness.

## Sources of Truth
- `docs/ARCHITECTURE.md` (frozen v1.2): stack, ADRs, state machine, sandbox, profiler, validators, schemas, rules P1–P11.
- `docs/ROADMAP.md` (frozen v1.0): ablation configs, metrics, benchmark spec, milestones M0–M13, risks.
- Never silently change a frozen decision or edit those two files in place. If you hit a genuine spec conflict, stop and ask for a superseding ADR (`docs/adr/ADR-016-...`).

## Scope & Execution Discipline
- Implement **only** the single milestone requested in the prompt, then stop when its Definition of Done (DoD) passes.
- Create only the files listed for that milestone in `docs/ROADMAP.md` §9.4.
- Schedule is DoD-gated, not calendar-gated; move forward on passed DoDs and handoffs, not calendar dates.
- Do not build `SHOULD` items (S1–S4) before tag `v1.0-must`.
- Do not build `WON'T` or Out-of-Scope items (`docs/ARCHITECTURE.md` §1.2–§1.3): no VLM chart judge, no cloud API calls, no REST/GraphQL backend, no multi-file joins, no Seaborn/Plotly, no Jupyter REPL, no native Windows support.

## No Over-Engineering
- Write boring, explicit, synchronous Python. Keep every module as small and direct as the spec allows.
- No agent frameworks (no LangChain, LangGraph, AutoGen, CrewAI, smolagents, PandasAI).
- Do not invent unrequested abstractions, base classes, plugin registries, factory layers, extra retry wrappers, or config flags.
- Do not add speculative fallbacks or refactor unrelated code outside the active milestone.
- Prefer the fewest lines of code that cleanly satisfy the contract.

## Locked Stack & Architecture Guardrails
- Python `3.12.*` managed by `uv`. Keep `pandas==2.3.3` (not 3.x), `matplotlib==3.10.*` (not 3.11), `docker==7.2.0`, and `openai>=2.30,<3`. Do not upgrade or add unapproved dependencies.
- Strict top-down layering (`docs/ARCHITECTURE.md` §4.1). `tdharness` never imports `tdagent`; host runtime never imports `tdharness`.
- Read host-specific settings only from `.env` via `tdagent.settings.EnvSettings`. Never hardcode loopback hosts, Ollama ports, or Docker socket paths in code (see P6 exemptions).
- Sandbox containers must use `docker.types.Mount(type="bind", ...)` (never legacy `volumes={...}`) with explicit non-root host `uid:gid`.

## Coding & Portability Rules (P1–P11)
- Linux/bash only: no `.bat`/`.ps1` scripts, no Windows path shims, no `os.name`/`sys.platform` branches outside `tdagent/doctor.py`.
- Use `pathlib.Path` for all paths (P1). Pass explicit `encoding="utf-8"` (and `newline="\n"` on writes) for all text I/O (P2). Read raw dataset bytes only in `"rb"` mode inside `tdharness.profile.encoding` (P3).
- Subprocesses must use argument lists with `shell=False` and stay inside the P7 allowlist (`git` in `fingerprint.py`/`image.py`, `bash scripts/check_env.sh` in `doctor.py`).
- **P11 (mandatory comments):** Every code file under `src/`, `ui/`, `scripts/`, `benchmark/generators/`, `benchmark/references/`, and `tests/` must include concise English comments explaining *what and why* for each line or logical statement. Place them inline (`  # ...`) when the line fits `ruff`'s line length; otherwise directly above. Skip blank lines and bare closing brackets, and never restate obvious syntax (`# increment i`).

## Data & Leakage Integrity
- Never edit, clean, or re-save `.csv`/`.xlsx` files. Never "fix" a checksum failure by regenerating `benchmark/checksums.sha256` unless explicitly instructed before Test-Set Lock (`F1`).
- Keep development and tuning strictly on `dev` and fixture datasets. Never run validators against `test`-split reference solutions or inspect test data to tune prompts or thresholds.

## Verification
- Never bypass failures with `# type: ignore`, `# noqa`, loosened schemas, skipped tests, or weaker assertions.
- Never fabricate lockfile contents, Docker digests, or test outputs — run the commands and report exact results.
- Run the relevant checks before finishing a milestone, plus any milestone-specific tests in its DoD:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src`
  - `shellcheck scripts/*.sh`
  - `uv run pytest tests/unit -q`
  - `bash scripts/check_env.sh --no-llm`

