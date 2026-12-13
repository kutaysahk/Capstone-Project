# ROADMAP.md

**Project:** Veri Analizi Ajanları İle Doğal Dilden Kod Üretimi, Yürütme Ve Görselleştirmede Kendini Düzeltme Davranışının İncelenmesi
**Companion to:** `docs/ARCHITECTURE.md` v1.2. All § references without a file name point to ARCHITECTURE.md.
**Document status:** FROZEN v1.0, 2026-12-13
**Calendar:** 2026-12-14 (Mon, W1) → **2027-05-11 (Tue), thesis submission**
**Execution model:** strictly sequential. Exactly one milestone is active at a time, with one owner. A milestone starts only after the previous milestone's Definition of Done (DoD) and handoff are merged (§9.2).

---

## 8. Built-In Research & Evaluation Harness

### 8.1 Ablation Configurations (the only way behavior changes; ADR-007)

All configs share every field in §7.2.1 except those shown. `A0`–`A2` are **MUST**. `A2P`/`A2V` are **SHOULD (S2)** and run only after the MUST gate (M13).

| Config file | `config_name` | `max_retries` | `inject_profile` | `feedback_style` | `silent_gate` | `stall_detection` | Isolates |
|---|---|---|---|---|---|---|---|
| `configs/ablations/A0_baseline.yaml` | `A0_BASELINE` | 0 | false | RAW_TRACEBACK (unused) | false | true (inert) | Zero-retry baseline |
| `configs/ablations/A1_traceback.yaml` | `A1_TRACEBACK` | 3 | false | RAW_TRACEBACK | false | true | RQ1: closed-loop self-correction on hard errors only |
| `configs/ablations/A2_full.yaml` | `A2_FULL` | 3 | true | STRUCTURED | true | true | RQ2: Turkish profiler + silent validators + structured feedback |
| `configs/ablations/A2P_profile_only.yaml` | `A2P_PROFILE_ONLY` | 3 | true | STRUCTURED | false | true | S2: profiler contribution alone |
| `configs/ablations/A2V_validators_only.yaml` | `A2V_VALIDATORS_ONLY` | 3 | false | STRUCTURED | true | true | S2: validator contribution alone |

Exact content of `A2_full.yaml` (the other files differ only in the fields in the table above):
```yaml
config_name: A2_FULL
config_version: 1
model_id: tdagent-qwen35-4b:v1
base_model_tag: qwen3.5:4b-q4_K_M
base_model_digest: ${model.lock:base}
served_model_digest: ${model.lock:served}
num_ctx_expected: 8192
temperature: 0.0
top_p: 1.0
seed: 42
max_output_tokens: 1536
reasoning_effort: none
llm_request_timeout_s: 180
llm_transport_retries: 3
max_retries: 3
inject_profile: true
feedback_style: STRUCTURED
silent_gate: true
shadow_validators: true
stall_detection: true
exec_timeout_s: 30
profile_timeout_s: 60
run_budget_s: 480
sandbox_mem_mb: 1024
sandbox_cpus: 1.0
sandbox_pids: 64
prompt_template_version: 1.0.0
stall_similarity_threshold: 0.90
```

### 8.2 Official Run Protocol (validity rules; enforced by `tdagent experiment --official` and `tdagent experiment health`)

| # | Rule | Enforcement |
|---|---|---|
| V1 | Only on the official host, from git tag `v1.0-freeze` with a clean tree | Reportability guard (§1.4.3) + `tdagent freeze verify` |
| V2 | Experiment order is fixed: `A0 → A1 → A2` (then `A2P → A2V` in S2). Inside an experiment, queries run in ascending `query_id` order. | Hardcoded in `eval/experiment.py` |
| V3 | One warm-up probe (doctor probe) before each experiment, excluded from telemetry | `experiment.py` |
| V4 | Laptop on AC power, OS power profile "Performance", `prime-select on-demand`, only `ollama` in `nvidia-smi --query-compute-apps`, no other user applications open | `doctor --official` checks the last two; the first two are part of the operator checklist in `docs/handoffs/M10.md` |
| V5 | Model 100% GPU-resident at experiment start and re-checked every 10 runs (`/api/ps`: `size_vram == size`) | `experiment.py`; on failure the experiment is ABORTED (R4) |
| V6 | A run is valid only if: terminal status ≠ `INFRA_ERROR`; no attempt has `thinking_leak=true`; and the run's **in-flight median graphics clock** `gpu_clock_inflight_median_mhz ≥ 0.8 ×` the doctor-probe baseline (the in-flight median measured during the probe). **In-flight sampling:** `telemetry/gpu.py` samples the NVML graphics clock every 100 ms **only while an LLM HTTP request is in flight**. Sampling starts when the request is sent and stops when the response arrives. Samples from the first 500 ms of each call (P-state ramp-up) are discarded. No samples are taken between calls, during Docker execution or during validation, so idle downclocking can never trip the rule. `gpu_clock_inflight_p10_mhz` is stored as informational only. | `tdagent experiment health`; `INFRA_ERROR` runs are re-executed by `--resume`. If >2% of runs fail the thinking/clock rules, the experiment is ABORTED and re-run from scratch. |
| V7 | `context_overflow` rate ≤ 1% of attempts per experiment | `experiment health` (above threshold → defect ticket and re-run after a fix; pre-freeze only) |
| V8 | Grading happens only after all 3 MUST experiments are COMPLETE. The agent pipeline never reads `benchmark/expected/`. | `grade` refuses incomplete experiments; `test_layering.py` forbids `orchestrator` → `eval` imports |

### 8.3 Metrics (implemented in `src/tdagent/eval/metrics.py`; stdlib only, golden-tested)

**Notation (per config `c`):**
- `Q` = set of test queries with a valid run (|Q| = 100 after resume).
- For query `q`: run `r_q`; attempts `j = 0..J_q`; `ok(q,j)` = attempt `j` executed with exit 0 (status OK); `cor(q,j)` = grader verdict `correct` for attempt `j` (0 if not executed); `acc(q,j)` = attempt `j` was accepted (`outcome = ACCEPTED`, which only happens on the final attempt of a `SUCCESS` run); `shadowE(q,j)` = attempt `j` has ≥ 1 ERROR-severity silent issue (gated or not).
- `solved(q)` = `terminal_status = SUCCESS` ∧ `cor(q, final)`.
- Attempt-level pools pool over all attempts of all runs in the experiment.

| Metric | Formula | Notes |
|---|---|---|
| **Pass@1** | `(1/|Q|) · Σ_q [acc(q,0) ∧ cor(q,0)]` | First attempt accepted **and** correct. In A0 this equals OSR. |
| **Success@k** | `(1/|Q|) · Σ_q [solved(q) ∧ final_attempt_index(q) ≤ k]`, k ∈ {0,1,2,3} | Cumulative solve curve; plotted per config |
| **Recovery Rate@k** | `|{q ∈ F0 : solved(q) ∧ final_attempt_index(q) ≤ k}| / |F0|`, where `F0 = {q : ¬(acc(q,0) ∧ cor(q,0))}`, k ∈ {1,2,3} | Share of first-attempt failures fixed within k repairs. Reported as `n/a` for A0. |
| **Overall Success Rate (OSR)** | `(1/|Q|) · Σ_q solved(q)` | Primary outcome for RQ1/RQ2 |
| **Accepted-but-Wrong Rate (AWR)** | `|{q : SUCCESS ∧ ¬cor(q,final)}| / |{q : SUCCESS}|` | **Key RQ2 metric:** silent failures the agent shipped |
| **Silent Error Incidence (SEI)** | `|{(q,j) : ok ∧ shadowE}| / |{(q,j) : ok}|` | How often executed outputs carry detectable silent errors |
| **Silent Error Detection Rate (SEDR, validator recall)** | `|{(q,j) : ok ∧ ¬cor ∧ shadowE}| / |{(q,j) : ok ∧ ¬cor}|` | Over executed-but-wrong attempts. Pooled across A0/A1/A2 (validators are identical, shadow mode) and per config. |
| **Targeted Detection Rate (TDR)** | On FAULT-dataset queries: `|{(q,j) : ok ∧ ¬cor ∧ targets_fault(q) ∈ issues(q,j)}| / |{(q,j) : ok ∧ ¬cor}|` | Whether the *intended* check fired |
| **False Positive Rate (FPR)** | `|{(q,j) : ok ∧ cor ∧ shadowE}| / |{(q,j) : ok ∧ cor}|` | Reported overall and on CONTROL datasets separately (`FPR_control`) |
| **Validator Precision** | `|{ok ∧ ¬cor ∧ shadowE}| / |{ok ∧ shadowE}|` | Derived |
| **Mean Iterations to Success (MIS)** | `mean_{q : solved(q)} (final_attempt_index(q) + 1)` | — |
| **Stall Rate** | `|{q : STALLED_LOOP}| / |Q|`, plus a breakdown by rule R1/R2/R3 | A1/A2 only |
| **Terminal status distribution** | counts per `TerminalStatus` | Includes `INFRA_ERROR` count before resume, for transparency |
| **Tokens per query** | `(1/|Q|) · Σ_q Σ_j (prompt_tokens + output_tokens)`; also per solved query | Local model, so tokens are the cost proxy |
| **GPU-seconds per query** | `(1/|Q|) · Σ_q Σ_j llm_latency_ms / 1000` | Energy/time proxy |
| **Latency split** | medians over attempts of `llm_latency_ms`, `sandbox_latency_ms`, `validation_latency_ms`; median of run `wall_ms` | Official host only |
| **Health metrics** | thinking-leak rate, context-overflow rate, VRAM peak, GPU temp max | Validity evidence for the thesis |

**Breakdowns:** every metric is also computed per dataset category (`REAL`, `FAULT`, `CONTROL`) and per difficulty (`easy`, `medium`, `viz`).

**Statistical comparison (paired by query, A0 vs A1 and A1 vs A2; plus A2 vs A2P/A2V in S2):**
- **Exact McNemar test** on `solved(q)`: `b` = solved only by the first config, `c` = solved only by the second; two-sided p = `min(1, 2 · Σ_{i ≤ min(b,c)} C(b+c, i) · 0.5^(b+c))` (stdlib `math.comb`).
- **95% bootstrap CI** for the OSR difference: 10,000 paired resamples of the 100 queries, `random.Random(42)`, percentile method.
- Significance level α = 0.05 with Holm correction across the 2 MUST comparisons.

**Golden test:** `tests/unit/test_metrics.py` builds a 6-run synthetic SQLite fixture (`tests/fixtures/metrics/golden_runs.sql`) whose metrics are hand-computed in `tests/fixtures/metrics/golden.json`. All values must match exactly (floats to 1e-12).

### 8.4 Ground-Truth Benchmark Specification

**8.4.1 Dataset allocation (12 datasets, frozen IDs)**

| ID | Split | Category | Format | Composition rule |
|---|---|---|---|---|
| ds01 | dev | REAL | **XLSX** | Raw Turkish public export (exercises the XLSX path during tuning) |
| ds02 | dev | FAULT | CSV | Synthetic. Fault variants **different** from ds09/ds10 (same fault codes, different columns/values/seed) |
| ds03–ds07 | test | REAL | CSV | Raw Turkish public exports, uncleaned |
| ds08 | test | REAL | **XLSX** | Raw Turkish public export |
| ds09 | test | FAULT | CSV | `cp1254`, `;`, TR numerics with thousands, DMY dates with day ≤ 12 majority, `İ/ı` categoricals, `Genel Toplam` footer, `-` null tokens, leading-zero postal codes |
| ds10 | test | FAULT | CSV | `iso-8859-9`, `\|` delimiter, 2 preamble rows, Turkish month names, `₺1.234,56` currency, `%12,5` percentages, whitespace/case category variants |
| ds11 | test | CONTROL | CSV | Clean UTF-8, `,`, plain numbers; postal codes (with leading zeros, string), synthetic 11-digit IDs, `Yıl` columns, ISO dates |
| ds12 | test | CONTROL | CSV | Clean UTF-8, `,`; synthetic customer IDs, district codes, years, integer counts, `EN_NUMERIC` decimals |

- **Source policy for REAL:** preferred sources are the İBB Açık Veri Portalı and TÜİK raw exports, as downloaded (no re-save). Each needs `SOURCE.md` with URL, license, download date and original filename.
- **Acceptance (checked by `tdagent benchmark trap-report`):** every REAL dataset must show ≥ 2 Turkish traps from {non-UTF-8 encoding, `;` or `\t` delimiter, `TR_NUMERIC`, `DATE_DMY`/`DATE_TR_MONTH`, Turkish I-letters in a categorical, footer `TOTAL_ROW`, preamble rows, leading-zero codes}.
- FAULT and CONTROL datasets are generated by `benchmark/generators/fault_injection.py` and `fp_controls.py` with fixed seeds, byte-reproducible (§7.5.2).

**8.4.2 Query mix (per dataset, 10 queries):** 3 `easy` (load, Turkish text filter, basic aggregation), 4 `medium` (dates, decimal/thousand math, grouping, missing values), 3 `viz` (multi-step metric + Matplotlib chart with Turkish labels). Single file only. Total: dev 20, test 100.

**8.4.3 `QuerySpec` file format (`benchmark/queries/<dataset_id>.yaml`)**
```yaml
schema_version: 1
dataset_id: ds09
queries:
  - query_id: ds09_q05                 # ^(ds|fx)\d{2}_q(0[1-9]|10)$ ; benchmark splits accept only ds*
    difficulty: medium                 # easy | medium | viz
    expects_chart: false               # true iff difficulty == viz
    text_tr: "2025 yılında İstanbul ilindeki aylık toplam satış tutarlarını hesapla."
    answer_format:
      kind: series                     # scalar | series   (dataframe is not allowed in the benchmark)
      index: "ay (1-12, tamsayı)"      # rendered into S2 ANSWER_FORMAT
      values: "toplam satış tutarı (TL, float)"
    targets_fault: SILENT_DATA_SCALE_MISMATCH   # FAULT datasets only; one SILENT_* code
    comparison:
      numeric: {rel_tol: 1.0e-6, abs_tol: 0.01}
      index_normalize: [strip, nfc, to_str]     # fixed vocabulary
      ordered: false                   # true only when the query asks for an order (e.g. "en yüksek 5")
    chart: null                        # required object for viz queries, see below
    author: <github-handle>
    reviewed_by: <github-handle>       # must differ from author
```
Viz queries add:
```yaml
    chart:
      expected_category_count: 12          # number of bars/points on the categorical axis
      require_title: true
      forbid_missing_glyphs: true
```

**8.4.4 Reference solutions and expected answers**
- `benchmark/references/<query_id>.py`: a human-written script following the same contract as the agent (`df`, `result`, one figure for viz).
- `uv run tdagent benchmark build-expected --split {dev,test}` executes every reference **in the sandbox** with the frozen image and writes `benchmark/expected/<query_id>.json`. The file holds `result_payload` and, for viz queries, figure introspection (artist counts, tick labels, title). Expected files are committed.
- **Leakage rule:** for the **test** split, `build-expected` does **not** run or print validators. Only for the **dev** split are reference outputs validated (they must have 0 ERROR issues). Validator behavior on test data stays unseen until the official sweep.

**8.4.5 Grader rules (`src/tdagent/eval/grader.py`, `GRADER_VERSION = "1.0.0"`; deterministic, no LLM)**

| Answer kind | Agent `result` accepted shapes | Correct iff |
|---|---|---|
| `scalar` | scalar; or a 1-element Series/DataFrame (coerced) | Numeric: `|a − e| ≤ max(abs_tol, rel_tol·|e|)`. String: equal after `strip` + Unicode NFC (Turkish case-**sensitive**). Bool: exact. |
| `series` | Series; or a 2-column DataFrame (col 0 = key, col 1 = value); or a 1-column DataFrame (index = key) | Same key set after `index_normalize`; every value within tolerance; same order if `ordered: true`. Integer-like float keys (`3.0`) are normalized to `"3"`. |
| any | anything else | `correct = 0`, `failure_reason = SHAPE_MISMATCH` |

- Viz queries: `correct = answer_correct ∧ chart_correct`, where `chart_correct` = exactly 1 figure, ≥ 1 data artist, category count == `expected_category_count`, title present, and no missing glyphs (taken from the attempt's `summary.json` introspection).
- Every attempt whose execution status is `OK` (exit 0, so it has a `result`) is graded and stored in `grades` (§7.3). All other attempts get no grade row, and metrics treat them as `cor = 0`.

**8.4.6 Benchmark validator (`tdagent benchmark validate`)**: schema validity; every dataset and query ID in `splits.yaml` uses the `ds` prefix (`fx` fixtures are rejected from dev/test splits); 120 unique IDs; 3/4/3 mix per dataset; `text_tr` ≤ 400 chars; no time-relative wording (regex `(?i)(bugün|şu an|şimdi|son \d+ (gün|ay|yıl)|geçen (hafta|ay|yıl)|bu (hafta|ay|yıl))`); `targets_fault` present iff FAULT dataset; `reviewed_by ≠ author`; every query has a reference and an expected file; hashes match `splits.yaml`.

**8.4.7 Locks**
- **F1, Test-Set Lock (end of M7):** `splits.yaml` records SHA-256 of `checksums.sha256`, all `queries/*.yaml`, `references/*.py` and `expected/*.json`. Git tag `testset-lock-v1`, plus archive `benchmark-v1.tar.zst` attached to a draft GitHub release. After F1, any byte change to a test-split file fails `benchmark validate`.
- **F2, Benchmark Freeze (end of M9):** tag `v1.0-freeze`. `configs/freeze.lock` records the tag commit SHA, sandbox `spec_hash`, model digests, `splits.yaml` hash, and prompt/validator/profiler/grader versions. `tdagent freeze verify` checks all of them. After F2, only `ui/`, `docs/` and `reports/` may change without invalidating runs (§9.5).

---

## 9. Phased Implementation Roadmap (single linear critical path)

> **Scheduling rule: DoD-gated, not calendar-gated.** Every week range and milestone date in this section, including §9.3, the SHOULD-window dates and the W20–W21 window, is a **latest target ceiling, not a wait gate**. A milestone starts **the moment** the previous milestone has (1) its DoD met, (2) its PR merged with CI green, and (3) its `Received-by` handoff line committed (§9.2). Finishing ahead of a ceiling is expected and allowed; nobody waits for a calendar date. Ceilings matter only for the slip policy (§9.6). **The only fixed calendar date is the submission deadline, 2027-05-11.**

### 9.1 Roles (fixed owners; sequential execution, so one active owner at a time)

| Role | Holder | Owns milestones | Machine |
|---|---|---|---|
| **R1: Platform, Sandbox & Official Runs** | Teammate on native Ubuntu | M0, M2, M6, M10, M13 | Official host |
| **R2: Orchestrator, LLM & Experiment Runner** | WSL 2 teammate #1 | M1, M3, M8, M9, M12 | Dev host (official-host sessions for M1 evidence and M9 runs) |
| **R3: Turkish Profiler, Validators & Evaluation** | WSL 2 teammate #2 | M4, M5, M7, M11 | Dev host |

**Non-owner duties while a milestone is active (no parallel feature code):** (1) review the active PR (exactly 1 non-owner approval required to merge); (2) prepare non-code material only: thesis chapters, and Turkish query drafts in `docs/drafts/` (text only, from W8 onward), which M7 imports. Writing code, tests or fixtures for a future milestone before it becomes active is forbidden.

### 9.2 Handoff Protocol (applies after every milestone)
A milestone is **closed** only when all four hold:
1. Its PR(s) are squash-merged into `main` and CI is green on the merge commit.
2. `docs/handoffs/M<n>.md` is merged and contains: the DoD commands with their pasted outputs, known issues, and the next owner's first command.
3. The next owner runs `make check-env && make test` on their machine. Both pass, and the owner appends a `Received-by: <handle> <date> <commit-sha>` line to the handoff file.
4. If the milestone ends an integration checkpoint (IC), the IC evidence is in the same handoff file.

### 9.3 Calendar Overview (latest target ceilings; see the scheduling rule at the top of §9)

| Week | Dates | Milestone | Owner | Gate at end |
|---|---|---|---|---|
| W1 | Dec 14 – Dec 20 | **M0** Foundation & Cross-OS gate | R1 | — |
| W2 | Dec 21 – Dec 27 | **M1** LLM endpoint lock & doctor | R2 | **IC-0** (Phase 0 exit) |
| W3–W4 | Dec 28 – Jan 10 | **M2** Sandbox image & harness | R1 | — |
| W5 | Jan 11 – Jan 17 | **M3** Minimal vertical slice (`tdagent run`, 1 fixture query, A2) | R2 | **IC-1** |
| W6–W7 | Jan 18 – Jan 31 | **M4** Turkish profiler | R3 | — |
| W8–W9 | Feb 1 – Feb 14 | **M5** Validators, full introspection, feedback | R3 | **IC-2** |
| W10 | Feb 15 – Feb 21 | **M6** Benchmark datasets | R1 | — |
| W11–W12 | Feb 22 – Mar 7 | **M7** Queries, references, expected answers, grader | R3 | **F1 Test-Set Lock** |
| W13 | Mar 8 – Mar 14 | **M8** Experiment runner, metrics, report | R2 | **IC-3** |
| W14–W15 | Mar 15 – Mar 28 | **M9** Dev-split tuning (≤ 5 rounds) | R2 | **F2 Benchmark Freeze** = **IC-4** |
| W16 | Mar 29 – Apr 4 | **M10** Official test sweep A0/A1/A2 | R1 | — |
| W17 | Apr 5 – Apr 11 | **M11** Grading, metrics, reproducibility | R3 | **IC-5** |
| W18 | Apr 12 – Apr 18 | **M12** Demo UI → **M13** MUST gate | R2 → R1 | **MUST GATE** (`v1.0-must`) |
| W19 | Apr 19 – Apr 25 (ceiling) | SHOULD window (S2 → S1 → S4 → S3); opens the moment tag `v1.0-must` is pushed | R1/R2/R3 in that order | — |
| W20–W21 | Apr 26 – May 9 (ceiling; starts as soon as the SHOULD window ends) | Thesis results chapter, demo rehearsal, archive release | all | Release `thesis-v1` no later than May 9 |
| — | **May 11** | **Submission** | — | — |

The vertical slice lands in **W5**, before the profiler and validators exist. Every later milestone extends a pipeline that already runs end to end. The W19 SHOULD window doubles as the **schedule buffer**: any MUST slip consumes it first (§9.6).

### 9.4 Milestones

---

#### M0: Foundation & Cross-OS Environment Gate (W1, R1)
- **Goal:** A repo that enforces the Cross-OS contract (§1.4) and the dependency locks before any feature code exists.
- **Exact file deliverables:** `.gitattributes`, `.gitignore`, `.env.example`, `.python-version`, `pyproject.toml`, `uv.lock`, `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `.github/pull_request_template.md` (includes the "P11 comments complete" checkbox, §7.6), `scripts/check_env.sh`, `docs/DEV_SETUP.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `src/tdagent/__init__.py`, `src/tdagent/settings.py`, `src/tdagent/schemas/__init__.py`, `src/tdagent/schemas/enums.py` (complete `ErrorTaxonomy`, `TerminalStatus`, `ColumnKind`, `Severity`, `FeedbackStyle`), `sandbox/requirements-sandbox.txt` (hash-pinned via `uv export --group harness`), `sandbox/Dockerfile` (FROM line with the base-image digest recorded now; full body in M2), `benchmark/checksums.sha256` (0 bytes), `tests/unit/test_portability.py`, `tests/unit/test_settings.py`, `tests/unit/test_layering.py`, `tests/unit/test_gitattributes.py` (asserts `git check-attr` results: `*.csv` → `binary`; `*.py`/`*.sh` → `eol: lf`).
- **`docs/DEV_SETUP.md` content:** exactly the 9 sections in §1.4.5, in that order.
- **`scripts/check_env.sh` behavior:** the 11 checks in §1.4.5 with their exact IDs, fix messages, exit codes, `--no-llm` flag and SKIP rules (check 5 until `sandbox/image.lock` exists; check 7 while the manifest is empty and no datasets exist).
- **Blocking dependencies:** none.
- **DoD (binary):**
  1. CI on `main` is green and its log contains `ENV OK (no-llm)` from `bash scripts/check_env.sh --no-llm`.
  2. `uv run pytest tests/unit -q` exits 0.
  3. `uv run ruff check . && uv run ruff format --check . && uv run mypy src && shellcheck scripts/check_env.sh` exits 0.
  4. On the official host: `bash scripts/check_env.sh --no-llm` prints `ENV OK (no-llm)`.
  5. Negative test recorded in the handoff: on a WSL host, running the script from a clone under `/mnt/c/...` exits `1` with `FAIL [CWD_LINUX_FS]`.
- **Handoff → R2.**

---

#### M1: LLM Endpoint Lock & Doctor Probe (W2, R2)
- **Goal:** Every machine reaches its own local Ollama through `.env`. The model digests are locked. Thinking suppression and GPU residency are proven on the official host.
- **Exact file deliverables:** `configs/ollama/Modelfile.tdagent-qwen35-4b`, `configs/ollama/ollama-override.conf`, `configs/ollama/model.lock` (Ollama version, base and served digests, recorded right after `ollama pull` / `ollama create` on the official host), `configs/ollama/probe.yaml`, `src/tdagent/llm/client.py`, `src/tdagent/llm/replay.py`, `src/tdagent/telemetry/gpu.py`, `src/tdagent/doctor.py` (sections `env`, `llm`), `src/tdagent/cli.py` (`doctor` command), `src/tdagent/schemas/records.py` (`EnvironmentFingerprint` only), `tests/unit/test_doctor.py`, `tests/unit/test_llm_client.py` (httpx `MockTransport`: transport retries, a 4xx → API_ERROR mapping, thinking-leak detection), `docs/env-attestations/<handle>.txt` ×3.
- **Blocking dependencies:** M0.
- **DoD (binary):**
  1. `uv run pytest tests/unit/test_doctor.py tests/unit/test_llm_client.py -q` exits 0 in CI.
  2. On the official host: `uv run tdagent doctor --section llm` exits 0 and prints the line `thinking_suppressed=OK gpu_resident=100% vram_peak_mb=<N>` with N ≤ 5400.
  3. On the official host: `bash scripts/check_env.sh` prints `ENV OK`.
  4. On each WSL host: `bash scripts/check_env.sh` prints `ENV OK`, or `ENV OK (no-llm)` if the laptop has no NVIDIA GPU.
  5. `ls docs/env-attestations/*.txt | wc -l` prints `3`.
- **IC-0 (Phase 0 exit, all 3 teammates):** DoD items 3–5 together. No feature branch may be merged before IC-0 passes (§1.4.6).
- **Handoff → R1.**

---

#### M2: Sandbox Image & Harness `run` Entrypoint (W3–W4, R1)
- **Goal:** A hardened, spec-hashed sandbox that executes a script under the full isolation contract and returns a parsed `ExecutionResult`.
- **Exact file deliverables:** `sandbox/Dockerfile` (full §5.1), `sandbox/matplotlibrc`, `sandbox/image.lock`, `src/tdharness/__init__.py`, `__main__.py`, `run_script.py`, `audit.py`, `patches.py`, `introspect_df.py` (shape, dtypes and result payload; full content in M5), `introspect_fig.py` (save + artist counts; full content in M5), `selfcheck.py`, `wire.py`; `src/tdagent/sandbox/limits.py`, `runner.py`, `image.py`; `src/tdagent/schemas/execution.py`; `src/tdagent/errors/classify.py` (§5.7 exit-code mapping + exception→code table); `tests/sandbox/test_isolation.py`; `tests/harness/test_audit.py`; `tests/unit/test_image_lock.py`; `tests/fixtures/scripts/{ok_minimal.py, raise_keyerror.py, missing_result.py, oom.py, sleep_forever.py, write_outside.py, catch_audit.py, net_connect.py}`; Makefile targets `image`, `image-lock`.
- **Blocking dependencies:** M0 (locks), M1 (fingerprint schema).
- **DoD (binary):**
  1. `make image && make image-lock && uv run pytest tests/unit/test_image_lock.py -q` exits 0.
  2. `uv run pytest tests/sandbox tests/harness/test_audit.py -q` exits 0 **on the official host, on ≥ 1 WSL host, and in CI**. It must include these named tests: `test_network_blocked`, `test_rootfs_readonly`, `test_data_mount_readonly`, `test_pids_limit`, `test_oom_killed`, `test_timeout_kill_within_33s`, `test_output_not_root_owned`, `test_missing_bind_source_fails`, `test_host_env_not_visible`, `test_turkish_glyphs_selfcheck`, `test_exit_codes_0_1_2_3`, `test_audit_blocked_rename_exit3`, `test_audit_caught_still_exit3`, `test_summary_atomic_write_after_disarm`, `test_audit_output_write_allowed`.
  3. `bash scripts/check_env.sh` check 5 prints `PASS` (not `SKIP`) on all 3 machines (pasted in the handoff).
- **Handoff → R2.**

---

#### M3: Minimal Vertical Slice (W5, R2). **Priority milestone**
- **Goal:** `tdagent run` executes 1 fixture query end to end under **A2**: prompt → LLM → extract → policy → sandbox → classify → validate (2 checks) → decide → repair → telemetry. A hand-written fixture profile stands in for the profiler.
- **Fixture:** `tests/fixtures/datasets/fx01_sales_cp1254.csv` (cp1254, `;`, `1.234,56`, `DD.MM.YYYY`, `Genel Toplam` footer, `İ/ı` cities); query `fx01_q01` = "İstanbul ilindeki toplam satış tutarı nedir?" (`answer_format: scalar`); `tests/fixtures/profiles/fx01.profile.json` (hand-written, deleted in M4).
- **Exact file deliverables:** `src/tdagent/config.py`; `src/tdagent/schemas/{run_config,profile,validation,records}.py` (full `IterationRecord`, `RunRecord`); `src/tdagent/prompts/builder.py`; `prompts/templates/{system,task,profile,feedback_structured,feedback_raw}.j2`; `src/tdagent/codeparse/{extract,policy,normalize}.py`; `src/tdagent/errors/signature.py`; `src/tdagent/validators/{registry,data_checks,feedback}.py` with **only** `SILENT_DATA_SCALE_MISMATCH` and `SILENT_RESULT_EMPTY`; `src/tdagent/orchestrator/{states,decide,stall,run}.py`; `src/tdagent/telemetry/{schema.sql,db,artifacts,fingerprint}.py`; `cli.py` (`run` command); `configs/ablations/{A0_baseline,A1_traceback,A2_full}.yaml`; `tests/unit/{test_extract,test_policy,test_normalize,test_decide,test_stall,test_config,test_prompt_budgets}.py`; `tests/integration/test_run_query_replay.py`; `tests/fixtures/llm_replays/{fx01_scale_fix.jsonl, fx01_duplicate_code.jsonl, fx01_format_then_ok.jsonl}`; `tests/fixtures/datasets/fx01_sales_cp1254.csv` + `tests/fixtures/queries/fx01.yaml` (fixture `QuerySpec`, IDs `fx01`/`fx01_q01`); **updated `benchmark/checksums.sha256`** (via `make checksums`, now covering `fx01_sales_cp1254.csv`); Makefile targets `slice`, `slice-replay`.
- **Blocking dependencies:** M2.
- **DoD (binary):**
  1. `uv run pytest tests/integration/test_run_query_replay.py -q` exits 0 with these named tests:
     - `test_slice_scale_repair`: A2, attempt 0 → `SILENT_DATA_SCALE_MISMATCH`, attempt 1 → `SUCCESS`. Asserts 2 `iterations` rows, `feedback.json` exists for attempt 0, and `diff_vs_prev` of attempt 1 is non-empty.
     - `test_slice_stall_r1`: identical code twice → `STALLED_LOOP` with `STALLED_DUPLICATE_CODE`; sandbox invoked exactly once.
     - `test_slice_a0_shadow`: A0, same attempt 0 → `SUCCESS` at attempt 0 (gate off, so the silent error ships). The `SILENT_DATA_SCALE_MISMATCH` shadow issue is recorded with `blocking=0`, and `shadow_error_count=1`.
     - `test_slice_format_error_consumes_attempt`: attempt 0 has no code block → `FORMAT_NO_CODE_BLOCK`, attempt 1 succeeds.
  2. `uv run pytest tests/unit -q` exits 0 (including all §4.5 transition rows T1–T24 as parametrized cases in `test_decide.py`), and `bash scripts/check_env.sh --no-llm` check 7 prints `PASS` (manifest now non-empty and verified).
  3. On the official host: `make slice` (= `uv run tdagent run --config configs/ablations/A2_full.yaml --query fx01_q01 --fixture`) exits 0, and `sqlite3 runs/telemetry.sqlite "SELECT terminal_status FROM runs ORDER BY started_at DESC LIMIT 1;"` prints a value in `TerminalStatus` other than `INFRA_ERROR`/`API_ERROR`.
- **IC-1 (all 3 teammates):** `make slice-replay` exits 0 on all 3 machines (outputs pasted in `docs/handoffs/M3.md`).
- **Handoff → R3.**

---

#### M4: Turkish Dataset Profiler (W6–W7, R3)
- **Goal:** A deterministic in-sandbox profiler (§6.1) with prompt rendering, replacing the fixture profile in the slice.
- **Exact file deliverables:** `src/tdharness/profile/{__init__,envelope,encoding,delimiter,layout,nulls,turkish,columns,reference,read_hint}.py`; `src/tdagent/profiling/service.py`; final `prompts/templates/profile.j2`; `cli.py` (`profile` command); `tests/harness/{test_profile_encoding,test_profile_delimiter,test_profile_layout,test_profile_columns,test_profile_reference,test_profile_properties}.py`; `tests/fixtures/datasets/` (≥ 12 trap fixtures: all 4 encodings, all 4 delimiters, 1 XLSX, preamble, footer total, DMY ambiguous/unambiguous, MDY, ISO, Turkish month names, postal codes, IDs, years, BOOLEAN_TR, null tokens incl. `#YOK`); `tests/fixtures/datasets/expected_profiles.yaml`; updated `benchmark/checksums.sha256`; removal of `tests/fixtures/profiles/fx01.profile.json`.
- **Blocking dependencies:** M3.
- **DoD (binary):**
  1. `uv run pytest tests/harness -q` exits 0. This includes `test_expected_profiles_exact` (100% match on encoding, delimiter, header/preamble/footer and every column kind for every fixture), `test_every_column_kind_covered` (all 14 `ColumnKind`s appear in the fixtures), and `test_profile_properties` (hypothesis, ≥ 500 examples: TR-formatted random floats → `TR_NUMERIC`, with the reference parse within 1e-9 relative).
  2. `uv run tdagent profile --fixture fx01` run twice produces byte-identical `profile.json` apart from `created_at` (`test_profile_deterministic`).
  3. `test_profile_render_budget`: the S3 render is ≤ 3,600 chars for every fixture.
  4. `uv run pytest tests/integration/test_run_query_replay.py -q` still exits 0 using the real profiler.
  5. `bash scripts/check_env.sh --no-llm` check 7 prints `PASS`.
- **Handoff → R3 (self-handoff; the protocol still applies, with R1 as reviewer).**

---

#### M5: Validators, Full Introspection & Feedback (W8–W9, R3)
- **Goal:** All §6.3/§6.4 checks, shadow mode, gating policy, full `df`/figure introspection, R2/R3 stall rules, and both feedback renderers.
- **Exact file deliverables:** `src/tdharness/introspect_df.py` (full §6.2), `src/tdharness/introspect_fig.py` (texts, glyph coverage, bboxes); `src/tdagent/validators/{registry,data_checks,chart_checks,pixels,feedback}.py` (all codes); `benchmark/generators/fp_controls.py` (also used to generate the FP fixtures); `tests/unit/{test_data_checks,test_chart_checks,test_feedback,test_fp_controls,test_silent_coverage}.py`; `tests/fixtures/scripts/good/*.py` and `tests/fixtures/scripts/bad/<CODE>.py` (one per SILENT code); `tests/fixtures/feedback/*.golden.txt`; `tests/integration/test_ablation_matrix_replay.py` + replays.
- **Blocking dependencies:** M4.
- **DoD (binary):**
  1. `uv run pytest tests/unit/test_silent_coverage.py -q`: every `ErrorTaxonomy` member starting with `SILENT_` has ≥ 1 triggering and ≥ 1 non-triggering case.
  2. `uv run pytest tests/unit/test_fp_controls.py -q`: all `good/` scripts on the FP-control fixtures yield **0** ERROR issues.
  3. `uv run pytest tests/unit/test_feedback.py -q`: STRUCTURED and RAW renders are byte-equal to the golden files; the worst-case render is ≤ 2,400 chars.
  4. `uv run pytest tests/unit/test_stall.py -q` includes R2 (similarity ≥ 0.90 + same error hash) and R3 (A→B→A) cases.
- **IC-2 (all 3 teammates):** `uv run pytest tests/integration/test_ablation_matrix_replay.py -q` exits 0 on all 3 machines. Expected matrix (exact):

| Scenario (replay) | A0 | A1 | A2 |
|---|---|---|---|
| `scale_silent_then_fixed` | SUCCESS at attempt 0 (gate off; shadow ERROR recorded; AWR case) | SUCCESS at attempt 0 (gate off; silent error shipped; AWR case) | SUCCESS at attempt 1 (gated, repaired) |
| `keyerror_then_fixed` | MAX_RETRIES_EXHAUSTED | SUCCESS at attempt 1 | SUCCESS at attempt 1 |
| `oscillation_A_B_A` | MAX_RETRIES_EXHAUSTED | STALLED_LOOP (R3) | STALLED_LOOP (R3) |

- **Handoff → R1.**

---

#### M6: Benchmark Datasets (W10, R1)
- **Goal:** 12 datasets in place, generated or acquired, licensed, checksummed and profiled.
- **Exact file deliverables:** `benchmark/datasets/ds01..ds12/{data.csv|data.xlsx, dataset.yaml, SOURCE.md}` (SOURCE.md for REAL only); `benchmark/generators/fault_injection.py`; `benchmark/splits.yaml` (dataset section); `src/tdagent/schemas/benchmark.py` (`DatasetSpec`); `src/tdagent/eval/benchmark.py` (dataset loading + integrity); `cli.py` (`benchmark validate --stage datasets`, `benchmark trap-report`); updated `benchmark/checksums.sha256`; Makefile `checksums`, `regen-check`.
- **Blocking dependencies:** M5 (profiler + generators stable).
- **DoD (binary):**
  1. `uv run tdagent benchmark validate --stage datasets` exits 0. It checks: 12 datasets; split/category/format allocation exactly as in §8.4.1; envelope limits; `SOURCE.md` has URL + license + download date for all 6+1 REAL datasets; checksums verify; the profiler runs on all 12 with no `INFRA_ERROR`.
  2. `uv run tdagent benchmark trap-report` exits 0, and every REAL dataset shows ≥ 2 traps (§8.4.1).
  3. `make regen-check` (re-run both generators into a temp dir, compare SHA-256) exits 0.
- **Handoff → R3.**

---

#### M7: Queries, Reference Solutions, Expected Answers & Grader (W11–W12, R3)
- **Goal:** 120 reviewed queries with sandbox-verified references, a deterministic grader, and the Test-Set Lock.
- **Exact file deliverables:** `benchmark/queries/ds01..ds12.yaml`; `benchmark/references/<query_id>.py` ×120; `benchmark/expected/<query_id>.json` ×120; `benchmark/splits.yaml` (final, with hashes); `src/tdagent/schemas/benchmark.py` (`QuerySpec`, `GroundTruth`); `src/tdagent/eval/grader.py`; `cli.py` (`benchmark validate --stage queries`, `benchmark build-expected`, `benchmark verify-references`); `tests/unit/{test_grader,test_grader_mutations,test_query_validator}.py`.
- **Blocking dependencies:** M6. Non-code query drafts from `docs/drafts/` (W8+) are imported here.
- **DoD (binary):**
  1. `uv run tdagent benchmark validate --stage queries` exits 0 (all §8.4.6 rules).
  2. `uv run tdagent benchmark build-expected --split dev && uv run tdagent benchmark build-expected --split test` exits 0: 120/120 references exit 0; 20/20 **dev** references have 0 ERROR shadow issues; test validators are not run (leakage rule).
  3. `uv run tdagent benchmark verify-references` prints `120/120 correct`.
  4. `uv run pytest tests/unit/test_grader_mutations.py -q`: for every query, the mutated outputs (values ×1000, an empty Series, keys case-swapped with `İ→I`, values shifted by 1%) are graded **incorrect** (`0/120` correct per mutation type).
- **F1, Test-Set Lock:** tag `testset-lock-v1` is pushed and `benchmark-v1.tar.zst` is attached to the draft release `benchmark-v1`; `uv run tdagent benchmark validate` exits 0 at the tag.
- **Handoff → R2.**

---

#### M8: Experiment Runner, Metrics & Report (W13, R2)
- **Goal:** Resumable batch experiments, the complete doctor, metrics per §8.3, and scratch/official reports.
- **Exact file deliverables:** `src/tdagent/eval/{experiment,metrics,report}.py`; `src/tdagent/schemas/summary.py`; `src/tdagent/doctor.py` (all sections + reportability guard); `cli.py` (`experiment` incl. `--resume`, `experiment health`, `grade`, `report --scratch|--official`, `freeze verify`); `tests/unit/{test_metrics,test_experiment_resume,test_report_guard}.py`; `tests/fixtures/metrics/{golden_runs.sql,golden.json}`; `configs/ablations/{A2P_profile_only,A2V_validators_only}.yaml`; Makefile `exp-dev`, `exp-test`, `grade`, `report`.
- **Blocking dependencies:** M7.
- **DoD (binary):**
  1. `uv run pytest tests/unit/test_metrics.py -q`: every §8.3 metric equals the golden value.
  2. `uv run pytest tests/unit/test_experiment_resume.py -q`: a replay experiment over the 20 dev queries is killed after 7 runs and resumed. The result is exactly 20 `runs` rows, no duplicate `(run_id, attempt_index)`, and the artifacts of completed runs are untouched (mtime check).
  3. `uv run pytest tests/unit/test_report_guard.py -q`: `report --official` and `report --from-archive` refuse when any included experiment has `host_role='dev'`, `is_wsl=1` or `docker_variant='desktop'`, **and** both succeed on a WSL/Docker Desktop host when all records are official (the host itself is not checked for reporting).
- **IC-3 (official host, R2 operating with R1):** `uv run tdagent experiment --config configs/ablations/A2_full.yaml --split dev` (live) ends with experiment status `COMPLETE`, 20 runs, 0 `INFRA_ERROR`. Then `uv run tdagent grade --split dev --scratch && uv run tdagent report --scratch` exits 0 and writes `reports/_scratch/metrics.json`.
- **Handoff → R2 (self-handoff, R3 reviews).**

---

#### M9: Dev-Split Tuning → Benchmark Freeze (W14–W15, R2; runs on the official host)
- **Goal:** Tune only on the dev split, within fixed limits, then freeze the instrument.
- **Allowed changes:** the S1/S3 templates and hint texts; validator thresholds within ±50% of the §6.3/§6.4 values; WARNING↔ERROR severity of individual checks (fallback R5). Anything else needs a superseding ADR. Using the test split for anything is forbidden.
- **Procedure:** at most **5 rounds**. Each round = change → `make exp-dev` (A0, A1, A2 on 20 dev queries, live, official host) → `grade --scratch` → append a row to `docs/tuning_log.md` (round, changes, OSR, AWR, FPR, SEDR, Stall Rate per config, commit SHA). Round 2 is the model-fallback decision point (R6).
- **Exact file deliverables:** `docs/tuning_log.md`; template/threshold changes; `tests/fixtures/llm_replays/dev_freeze/` (responses recorded from the final round; `ReplayLLM` record mode); `tests/integration/test_dev_freeze_replay.py`; `configs/freeze.lock`.
- **Blocking dependencies:** M8.
- **DoD (binary):**
  1. `docs/tuning_log.md` has between 1 and 5 round rows, and the last row's 3 experiments are `COMPLETE` with 0 `INFRA_ERROR`.
  2. `uv run pytest tests/integration/test_dev_freeze_replay.py -q`: replaying the recorded dev responses reproduces the live round's terminal statuses for all 60 runs (deterministic non-LLM pipeline).
  3. **F2:** tag `v1.0-freeze` is pushed, and at the tag `uv run tdagent freeze verify && uv run tdagent doctor --official` exits 0 on the official host.
- **IC-4 = F2.** All 3 teammates run `uv run tdagent freeze verify` at the tag on their machines. Dev hosts are expected to fail **only** the official-host items, and the handoff records that they did.
- **Handoff → R1.**

---

#### M10: Official Test Sweep (W16, R1)
- **Goal:** 300 valid runs (A0, A1, A2 × 100 test queries) under §8.2.
- **Commands:** `make exp-test`, which runs `uv run tdagent experiment --official --config configs/ablations/<A0|A1|A2>.yaml --split test` for each config in order, then `uv run tdagent experiment --official --resume ...` until there are no `INFRA_ERROR`s, then `uv run tdagent experiment health --split test`.
- **Exact file deliverables:** `runs/telemetry.sqlite` + `runs/artifacts/` (not committed); `docs/handoffs/M10.md` with the operator checklist (V4) signed per experiment; `runs-test-v1.tar.zst` + its SHA-256 uploaded to the draft release `thesis-v1`.
- **Blocking dependencies:** M9 (F2).
- **DoD (binary):**
  1. This SQL returns exactly 3 rows, each `100|0`:
     `SELECT e.config_name, COUNT(r.run_id), SUM(r.terminal_status='INFRA_ERROR') FROM experiments e JOIN runs r USING(experiment_id) WHERE e.split='test' AND e.host_role='official' AND e.status='COMPLETE' AND e.config_name IN ('A0_BASELINE','A1_TRACEBACK','A2_FULL') GROUP BY 1;`
  2. `uv run tdagent experiment health --split test` exits 0 (V5–V7).
  3. All 3 experiments share one value each of git SHA, `sandbox_spec_hash`, `served_model_digest` and `checksums_sha256` (asserted by `health`).
- **Handoff → R3.**

---

#### M11: Grading, Metrics & Reproducibility (W17, R3)
- **Goal:** Graded attempts, final official metrics, a human-audited grader, and an independently reproduced report.
- **Exact file deliverables:** `reports/final/{metrics.json, tables/*.csv, figures/*.png}`; `docs/grade_audit.md`.
- **Blocking dependencies:** M10.
- **DoD (binary):**
  1. `uv run tdagent grade --split test --official` exits 0, and this SQL prints `1`:
     `SELECT (SELECT COUNT(*) FROM grades g JOIN runs r USING(run_id) JOIN experiments e USING(experiment_id) WHERE e.split='test' AND e.host_role='official' AND e.status='COMPLETE' AND g.grader_version='1.0.0') = (SELECT COUNT(*) FROM executions x JOIN runs r USING(run_id) JOIN experiments e USING(experiment_id) WHERE e.split='test' AND e.host_role='official' AND e.status='COMPLETE' AND x.status='OK');`
  2. `uv run tdagent report --official` exits 0. `reports/final/metrics.json` contains every §8.3 metric for A0, A1 and A2, and the two McNemar tests with bootstrap CIs.
  3. `docs/grade_audit.md`: 30 attempts sampled with `random.Random(42)` are independently re-judged by R1 and R2 against the query text and the expected file. Disagreements with the grader = **0**. If any disagreement exists, fix the grader, bump `GRADER_VERSION`, regrade everything and re-audit.
- **IC-5 (reproducibility, R2 on a WSL host):** download `runs-test-v1.tar.zst`, verify its SHA-256, then run `uv run tdagent report --from-archive runs-test-v1.tar.zst --out /tmp/repro`. `sha256sum` of `/tmp/repro/metrics.json` equals that of `reports/final/metrics.json`. Metric computation is host-independent; only *collection* is restricted to the official host.
- **Handoff → R2.**

---

#### M12: Demo UI (W18 first half, R2)
- **Goal:** A Streamlit live demo over `run_query()` with no forked logic.
- **Exact file deliverables:** `ui/app.py`, `ui/components.py` (profile card, attempt timeline, code diff, issue list, chart panel, final result); `tests/ui/test_app_smoke.py`; `docs/DEMO_SCRIPT.md` (5 fixed queries: 2 dev, 3 test; at least one shows a silent-error repair under A2 and the same query shipping a wrong answer under A1); Makefile `demo`.
- **Blocking dependencies:** M11. UI code is outside the freeze scope (§8.4.7).
- **DoD (binary):**
  1. `uv run pytest tests/ui/test_app_smoke.py -q` (Streamlit `AppTest`, ReplayLLM) exits 0: select dataset → enter query → run A2 → the page shows the terminal status and ≥ 1 attempt card.
  2. On the official host, `make demo` runs all 5 `DEMO_SCRIPT.md` queries live. Their `run_id`s are pasted into the script, and every run has terminal status ≠ `INFRA_ERROR`/`API_ERROR`.
  3. Measured cold start (app launch → first result rendered, model preloaded by `doctor`) is ≤ 120 s and recorded in the handoff.
- **Handoff → R1.**

---

#### M13: MUST Gate (W18 end, R1)
- **Goal:** Formal proof that every MUST item is done before any SHOULD work.
- **Exact file deliverables:** `docs/MUST_GATE.md`: a table of MUST-1…MUST-14, each with `PASS` + an evidence link (handoff section, CI run, SQL output), signed by all 3 teammates.
- **DoD (binary):** `docs/MUST_GATE.md` has 14 rows all marked `PASS`, plus 3 distinct `Signed-off-by:` lines, merged; tag `v1.0-must` pushed; CI green at the tag.

---

#### SHOULD Window (opens immediately when tag `v1.0-must` is pushed; ceiling Apr 25)
The window opens the moment `v1.0-must` exists, whatever the date, and no SHOULD work starts before that tag. Items run in this order. Each item is independent and is dropped whole if it isn't finished by the **Apr 25 ceiling**. If the MUST gate closes early, the SHOULD window starts early and ends when all four items are done or at the ceiling, whichever comes first.

| Item | Owner | DoD (binary) |
|---|---|---|
| **S2** decomposition ablations | R1 (runs), R3 (grade/report) | 2 official experiments `A2P_PROFILE_ONLY`, `A2V_VALIDATORS_ONLY` on the test split pass the M10 SQL/health checks (100 runs each, 0 INFRA); `report --official` adds McNemar A2 vs A2P and A2 vs A2V to `metrics.json`. Runs from tag `v1.0-freeze` (both configs were frozen there). |
| **S1** determinism audit | R1 | 10 test queries chosen by `random.Random(42)` re-run ×2 under A2 as experiments with `split='test'` and `purpose='determinism'` (§7.3 `experiments.purpose`). `reports/final/determinism.json` records the share with identical final `code_hash` and identical `solved`. Excluded from the main metrics. |
| **S4** demo replay mode | R2 | `tests/ui/test_app_smoke.py::test_replay_mode` passes: any stored `run_id` re-renders attempt by attempt with 0 LLM calls (mock asserts no HTTP). |
| **S3** HTML report | R3 | `uv run tdagent report --official --html` writes `reports/final/index.html`, which renders all tables and figures. |

#### Thesis Finalization (W20–W21)
- Only allowed code change: a **P0 bug** that affects reported numbers. Fixing it requires a superseding ADR, a re-run of every affected official experiment **in full** from a new tag `v1.0.1-freeze`, regrading, and a new archive.
- **May 9 DoD:** GitHub release `thesis-v1` is published with `runs-test-v1.tar.zst`, `benchmark-v1.tar.zst`, `reports/final/`, and the SHA-256 of each.

### 9.5 Freeze Scope Table

| Path | Editable after F1 (Test-Set Lock)? | Editable after F2 (Benchmark Freeze)? |
|---|---|---|
| `benchmark/**` (test split files) | No | No |
| `benchmark/**` (dev split files) | Yes (tuning) | No |
| `src/tdagent/**`, `src/tdharness/**`, `sandbox/**`, `configs/**`, prompt templates | Yes | No (P0 rule only) |
| `ui/**`, `tests/ui/**` | Yes | Yes |
| `docs/**`, `reports/**` | Yes | Yes |

### 9.6 Slip Policy (pre-decided cut order)
**Trigger:** a milestone's DoD is not met within **3 working days** after its §9.3 ceiling. (Ceilings never delay an early start; they only measure lateness.) Cuts are applied in this order until the plan fits; each cut is recorded in the next handoff file:
1. S3 → 2. S4 → 3. S1 → 4. S2 → 5. M9 tuning rounds 5 → 2 → 6. M12 reduced to a single page (dataset picker, query box, attempt list, final chart) with DoD item 3 dropped.

**Never cut:** M0–M8, M10, M11, M13, the A0/A1/A2 sweep, grading, and the IC-5 reproducibility check.

---

## 10. Technical Risks & Pre-Decided Fallbacks

| # | Risk | Detection Signal | Pre-Decided Fallback |
|---|---|---|---|
| R1 | **Cross-OS: dataset byte corruption.** `core.autocrlf=true` on a Windows-configured Git, or a teammate opening and re-saving a CSV/XLSX in Excel, silently changes encoding, delimiter, BOM or line endings. | `check_env.sh` check 7 `FAIL [DATASET_CHECKSUMS]`; the pre-commit `verify-checksums` hook blocks the commit; CI completeness/checksum job fails; `git diff --stat` shows a binary change under `benchmark/`; `tdagent.eval.benchmark` raises `BenchmarkIntegrityError`. | Restore with `git checkout -- <path>` (`.gitattributes` `binary` guarantees byte-exact checkout). If a corrupted file was already merged: `git revert` that commit. After F1: restore from `benchmark-v1.tar.zst`. Set `git config --global core.autocrlf false`. Corruption is never "fixed" by regenerating the manifest. `make checksums` is allowed only in a `dataset-change` PR with 2 approvals, before F1. |
| R2 | **Cross-OS: Ollama `connection refused` across the WSL 2 network boundary.** Ollama was installed on Windows instead of in WSL, the WSL systemd service isn't running, or `.env` points at the wrong address. | `check_env.sh` check 9 `FAIL [OLLAMA_REACHABLE]`; `curl "$OLLAMA_BASE_URL/api/version"` → `Connection refused`; `tdagent doctor` reports `INFRA_LLM_UNAVAILABLE`; runs end with `API_ERROR`. | (1) Inside WSL: `sudo systemctl enable --now ollama`; verify `systemctl is-system-running` is `running`/`degraded` and `curl` succeeds. (2) If Linux Ollama inside WSL cannot start or cannot use the GPU: use **Ollama for Windows bound to `127.0.0.1:11434`**, set `[wsl2] networkingMode=mirrored` in `%UserProfile%\.wslconfig`, run `wsl --shutdown`, and keep `OLLAMA_BASE_URL=http://127.0.0.1:11434` unchanged. (Mirrored mode lets WSL reach Windows loopback. **No** `0.0.0.0` binding and **no** firewall opening, so the API is never LAN-exposed.) (3) Dev host without an NVIDIA GPU: work with `--no-llm` + `ReplayLLM`; all live-LLM work happens in official-host sessions. All three are dev-only and never reportable. |
| R3 | **Cross-OS: invalid timing/VRAM metrics from WSL 2/Windows WDDM.** Latency, VRAM and sandbox timings measured through WSL's virtualized GPU (WDDM) or Docker Desktop's VM end up in thesis tables. | Reportability guard (§1.4.3) refuses `--official` when `is_wsl=1` or `docker_variant=desktop`; `report --official` refuses any `host_role='dev'` experiment (`test_report_guard.py`); audit SQL `SELECT COUNT(*) FROM experiments WHERE split='test' AND (host_role!='official' OR is_wsl=1 OR docker_variant!='engine')` must return `0` in M11. | No override flag exists. Re-run the affected experiment on the official host. If the official laptop fails permanently: designate a replacement **native** Ubuntu 24.04 machine as the new official host via a superseding ADR, re-run **all** official experiments there from the same freeze tag, and report latency/VRAM only from the new host. Correctness metrics are host-independent (IC-5). `runs/` is archived to the draft release after each official experiment, so data loss costs at most one experiment. |
| R4 | **Laptop GPU offload or thermal throttling** distorts latency on the official host: partial CPU offload when VRAM is tight, or clock drops under sustained load. | `/api/ps` `size_vram < size` at an experiment start or a 10-run re-check (V5); `vram_peak_mb > 5400`; `gpu_clock_inflight_median_mhz < 0.8 ×` the in-flight baseline in > 2% of runs (V6; in-flight samples only, so idle downclocking between calls is never counted); `gpu_temp_max_c ≥ 87`. | ABORT the experiment (status `ABORTED`, kept for transparency). Then reboot, `prime-select on-demand`, close all GPU clients, set the power profile to Performance, raise the laptop on a cooling stand, run `tdagent doctor --official`, and re-run the experiment **from scratch** under a new `experiment_id`. If VRAM > 5.4 GB recurs → R6 fallback (smaller context or model) **before** F2 only. |
| R5 | **Validator false positives cause repair thrashing** (A2 keeps "fixing" correct outputs until `STALLED_LOOP`/`MAX_RETRIES_EXHAUSTED`), especially Turkish numeric heuristics firing on IDs, postal codes or years. | M5: any ERROR on the FP-control fixtures; M9 dev rounds: FPR > 5%, or > 10% of A2 runs ending `STALLED_REPEATED_ERROR` on a `SILENT_*` code; a check whose ERRORs coincide with `cor=1` more often than `cor=0`. | Per-check demotion: set the offending check's severity to WARNING in the validator config (allowed in M9 tuning, logged in `docs/tuning_log.md`). It stays in shadow mode, so its FPR is still reported. Never delete a check. Structural checks (single column, header, mojibake, row loss, total row) are exempt from demotion; for them, fix the profiler classification rule instead (pre-F2 only). |
| R6 | **Model capability floor or unsuppressible thinking:** `qwen3.5:4b` is too weak for meaningful self-correction signal, or `reasoning_effort="none"` is ignored by the installed Ollama. | `doctor` thinking-suppression assertion fails (M1); `thinking_leak` rate > 2% (V6); after M9 round 2 the dev A2 OSR is < 20% or the dev A0 Pass@1 is < 10%. | Decision point: **immediately after M9 tuning round 2 is logged in `docs/tuning_log.md`**, whenever that happens (event-gated, not date-gated), and before round 3 starts. Recorded as superseding ADR-016. Fallback chain: (1) `qwen2.5-coder:7b-instruct-q4_K_M` with `num_ctx 6144` (new Modelfile tag `tdagent-qwen25c-7b:v1`, prompt section budgets S3/S4 ×0.75), accepted only if the doctor VRAM probe is ≤ 5.4 GB and 100% GPU-resident; (2) otherwise `qwen2.5-coder:3b-instruct-q4_K_M` with `num_ctx 8192`. Both are non-thinking models, which removes the suppression risk. After F2 the model never changes. |
| R7 | **Infrastructure failures mid-sweep:** Docker daemon restart, socket permission loss after an OS update, disk full from artifacts, orphaned containers. | > 2 `INFRA_ERROR`s in one experiment; `doctor` fails `DOCKER_DAEMON`/disk check; `docker ps -a --filter label=tdagent.managed=true` lists containers that outlive their run. | `tdagent experiment --resume` re-executes only `INFRA_ERROR` runs (they are excluded from metrics by definition). Reap orphans with `tdagent doctor --reap`. Keep ≥ 5 GB free (doctor-enforced) and archive and prune `runs/artifacts` of ABORTED experiments. If the root cause is a harness bug: a fix is allowed after F2 **only** if its diff touches error handling in `sandbox/runner.py`/`errors/classify.py` and the dev-freeze replay test still passes. Otherwise P0 rule: full re-run from a new freeze tag. |
| R8 | **Schedule slip in a strictly sequential plan:** one blocked owner stalls the whole team, especially around fall finals (W5–W6) and the benchmark authoring crunch (M6–M7). | Any milestone DoD not met within 3 working days of its scheduled end (§9.6); a missing `Received-by` line in a handoff file 2 working days after the milestone closes. | Apply the §9.6 cut list in order. M3 is deliberately a single small week. Query texts are drafted as non-code work from W8 (`docs/drafts/`), so M7 is mostly import, reference-writing and verification. The W19 SHOULD window is the first buffer consumed. The thesis finalization window (W20–W21) is never used for features. |
