## Milestone

<!-- e.g. M3 Minimal Vertical Slice. One milestone per PR (ROADMAP §9). -->

## Summary

<!-- What changed and why, in a few lines. -->

## DoD evidence

<!-- Paste each DoD command from ROADMAP §9.4 with its exact output (also copied into docs/handoffs/M<n>.md). -->

## Review checklist

- [ ] Only files listed for this milestone in ROADMAP §9.4 are added or changed
- [ ] No frozen decision changed without a superseding ADR (`docs/adr/ADR-016+`)
- [ ] `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `shellcheck scripts/*.sh` pass
- [ ] `uv run pytest tests/unit -q` passes
- [ ] `bash scripts/check_env.sh --no-llm` prints `ENV OK (no-llm)`
- [ ] No `# type: ignore`, `# noqa`, skipped tests or loosened assertions
- [ ] No datasets edited or re-saved; `benchmark/checksums.sha256` unchanged unless this is a `dataset-change` PR
- [ ] **P11 comments complete** (reviewer ticks this; ARCHITECTURE §7.6 P11)
- [ ] `docs/handoffs/M<n>.md` updated with DoD outputs, known issues and the next owner's first command
