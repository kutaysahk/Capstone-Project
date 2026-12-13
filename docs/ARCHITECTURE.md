# ARCHITECTURE.md

**Project:** Veri Analizi Ajanları İle Doğal Dilden Kod Üretimi, Yürütme Ve Görselleştirmede Kendini Düzeltme Davranışının İncelenmesi
**Codename / package:** `tr-data-agent` (repo), `tdagent` (host package), `tdharness` (in-sandbox package)
**Document status:** FROZEN v1.2, 2026-12-13
**Change control:** You may not edit any decision in this file in place. To change one, add a superseding ADR at `docs/adr/ADR-0NN-<slug>.md` (numbering continues from ADR-015). It must name the ADR it supersedes, the reason, and the measured reversal cost. Any change after Milestone "Benchmark Freeze" (see ROADMAP.md) invalidates all experiment runs made before it.

**Changelog**
| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-12-13 | Initial frozen blueprint (Sections 0–7, ADR-001…014) |
| 1.1 | 2026-12-13 | Team amendment before any implementation: **Cross-OS Team Environment Contract** added (§1.4, ADR-015, §5.3/§5.4 edits, §5.8 split, §5.9, §7.2.1 `llm_base_url` removed, §7.2.9 `EnvSettings`, §7.5 repo & dataset protection, §7.6 portability rules). Binding inputs for ROADMAP Phase 0 are defined in §1.4.5–§1.4.6. |
| 1.2 | 2026-12-13 | Pre-implementation fixes, edited in place: (1) the audit hook is scoped to `run_path()` through a closure flag, with a latched `audit_triggered` (§5.5.2–§5.5.3); (2) cross-host image identity by `LABEL tdagent.spec_hash`, with the raw image ID kept only as a fingerprint (§5.1, §4.2, §5.3); sandbox `TZ=UTC`, and the apt layer removed for build determinism; (3) `selfcheck` runs after the pip uninstall (§5.1); (4) check 7 `SKIP` rule for an empty manifest (§1.4.5); (5) base-model digest recorded at M1, plus the thinking-suppression probe assertion (ADR-009, §2, §7.2.1); (6) `docker==7.2.0`, P6 test exemptions, `openai<3` rationale (§2, §7.6). Roadmap alignment: MoSCoW IDs renamed `MUST-n` (milestones are `M<n>`); `ANSWER_FORMAT` line in S2; per-attempt `grades`; `runs.gpu_temp_max_c` and in-flight GPU clock columns; `benchmark/references/` and `benchmark/expected/`. Final patch set (blueprint locked): in-flight GPU clock columns; `(ds\|fx)` IDs; the reportability guard split into a collection (host) check and a reporting (record) check; SEI pooled over all exec-OK attempts; `summary.json` written on the audit path before exit 3; P7 call sites; `experiments.purpose`; P11 commenting standard. |

**Design priority:** This is a reproducible research instrument first and a product second. When the two conflict, reproducibility, observability and determinism win over UX, speed and generality.

---

## 0. Research Framing (anchors every decision below)

| ID | Research question | Instrumented by |
|---|---|---|
| RQ1 | How much does closed-loop traceback-only self-correction improve task success over a zero-retry baseline for a 4B local model on Turkish tabular data? | A0 vs A1 |
| RQ2 | How much more do a Turkish-aware dataset profiler plus deterministic silent-error validators add, especially for errors that never raise an exception? | A1 vs A2 |
| RQ3 | What failure modes survive self-correction (stalls, oscillation, validator false positives), and how many attempts do repairs take? | Iteration-level telemetry across A0–A2 |

**Core measurement principle:** The validators run in **shadow mode in every configuration**, so silent errors are detected and recorded even when they are not fed back. Ablation flags decide only whether validator results *gate* acceptance and *reach the LLM*. Correctness is graded separately against ground truth and is never visible to the agent.

---

## 1. Scope Lock & Non-Goals

### 1.1 Operating Envelope (hard limits enforced by code)

| Dimension | Limit | Enforced where |
|---|---|---|
| Input | Exactly 1 file per query: `.csv` (10 datasets) or `.xlsx` (2 datasets, first sheet only) | `benchmark/datasets/*/dataset.yaml` schema |
| File size | ≤ 20 MB | Profiler pre-check (`PROFILE_REJECTED` → INFRA_ERROR) |
| Shape | ≤ 200,000 rows, ≤ 60 columns | Profiler pre-check |
| Encodings | `utf-8`, `utf-8-sig`, `cp1254`, `iso-8859-9` | Profiler encoding cascade |
| CSV delimiters | `;` `,` `\t` `\|` | Profiler delimiter inference |
| Query language | Turkish natural language | Benchmark spec |
| Agent output | Python script defining `df` and `result`, plus at most 1 Matplotlib figure for visualization queries | Harness contract (§5.5) |
| LLM | One local model, `tdagent-qwen35-4b:v1` (built from `qwen3.5:4b-q4_K_M`), through Ollama's OpenAI-compatible `/v1` | `RunConfig` validator |
| Official execution host | Ubuntu 24.04 LTS, native Docker Engine, NVIDIA RTX 3060 Laptop 6 GB (the only host whose runs are reportable) | `tdagent doctor --official` (§1.4.3) |
| Dev hosts | Windows 11 through WSL 2 `Ubuntu-24.04` + Docker Desktop WSL 2 backend; results never reportable | `scripts/check_env.sh` (§1.4.5); `experiments.host_role='dev'` |

### 1.2 MoSCoW

**MUST** (thesis cannot be submitted without these)

| # | Capability |
|---|---|
| MUST-1 | Single-query agent loop: profile → prompt → LLM → extract → static policy → sandbox execute → classify → validate → decide |
| MUST-2 | Explicit bounded state machine with terminal statuses: `SUCCESS`, `MAX_RETRIES_EXHAUSTED`, `STALLED_LOOP`, `TIMEOUT`, `OOM_KILLED`, `SECURITY_VIOLATION`, `API_ERROR`, `INFRA_ERROR` |
| MUST-3 | Ephemeral, network-less, read-only-rootfs Docker sandbox for every attempt, with memory, CPU, PID and wall-clock limits |
| MUST-4 | Turkish dataset profiler (encoding, delimiter, header, footer, null tokens, column-kind inference, reference parse) running inside the sandbox image |
| MUST-5 | Deterministic silent-data validators (§6.3) and silent-chart validators (§6.4), running in shadow mode in every configuration |
| MUST-6 | Stalled-loop detection (duplicate code, repeated error, A→B→A oscillation) |
| MUST-7 | Three ablation configs (A0, A1, A2) selected only through `RunConfig` YAML |
| MUST-8 | SQLite telemetry plus a filesystem artifact store with full provenance fingerprint (git SHA, image digest, model digest, config hash, dataset SHA-256) |
| MUST-9 | Batch experiment CLI that runs the 100-query held-out test split per config, sequentially and resumably |
| MUST-10 | Ground-truth grader and automated metric computation (Pass@1, Recovery@k, Silent Error Detection Rate, FPR, etc.) |
| MUST-11 | Benchmark: 12 datasets × 10 queries, with dev/test split frozen and hashed |
| MUST-12 | Streamlit live-demo UI over the same `run_query()` function (no forked logic) |
| MUST-13 | CI: lint, type check, unit tests, LLM-replay integration tests, sandbox isolation tests |
| MUST-14 | Cross-OS Team Environment Contract (§1.4): `.gitattributes`, dataset SHA-256 manifest, `.env`-only endpoint config, `docs/DEV_SETUP.md`, and `scripts/check_env.sh` passing on all 3 machines before any feature code is written |

**SHOULD** (built only after every MUST passes its Definition of Done)

| # | Capability |
|---|---|
| S1 | Determinism audit: re-run a fixed 10-query test subset ×2 more under A2 and report the answer-level agreement rate |
| S2 | Decomposition ablations on the test split: A2-P (profile injection only, silent gate off) and A2-V (silent gate on, no profile injection), to separate the profiler's effect from the validators' effect |
| S3 | Static HTML experiment report (tables and Matplotlib figures for the thesis), generated by `tdagent report` |
| S4 | Demo "replay" mode: re-render any stored run attempt by attempt from SQLite without calling the LLM, so a live demo can't fail because of GPU state |

**WON'T** (explicitly rejected for this thesis)

| # | Rejected capability | Reason |
|---|---|---|
| W1 | Vision-model chart judge | 6 GB VRAM cannot co-host a VLM; nondeterministic judge harms reproducibility (ADR-005) |
| W2 | Cloud LLM runs (Claude/Gemini API) in reported results | $0 budget; single-model ablation design (Q1/Q3) |
| W3 | Multi-provider prompt parity layer | Single model; OpenAI-compatible client is the only abstraction |
| W4 | Agent frameworks (LangChain, LangGraph, AutoGen, CrewAI, smolagents, PandasAI) | ADR-001 |
| W5 | Multi-file queries / joins / SQL databases | Benchmark scope |
| W6 | Persistent Jupyter kernel / stateful REPL | ADR-003 |
| W7 | Arbitrary user dataset upload in the demo | Untrusted-input surface outside research scope; demo uses the 12 registered datasets |
| W8 | Multi-seed full sweeps | GPU time; replaced by S1 |
| W9 | Fine-tuning, LoRA, RAG, vector stores, few-shot retrieval | Outside RQs; would confound ablations |
| W10 | Interactive charts (Plotly, Bokeh), Seaborn | Matplotlib-only contract; Seaborn is not installed |
| W11 | Natural-language answer narration (LLM-written Turkish summary of results) | Ungradeable deterministically; output is `result` + chart |

### 1.3 Hard Out-of-Scope List

These will **not** be built, discussed in sprint planning, or added as "small extras":
1. User accounts, authentication, multi-user sessions, HTTPS.
2. A REST/GraphQL backend API (the UI calls Python in-process; ADR-013).
3. Kubernetes, cloud deployment, remote GPU, Docker-in-Docker, and official benchmark execution on any host other than the native Ubuntu official host (WSL 2 runs are dev-only).
3a. Native Windows execution of any kind: no PowerShell/CMD support, no `.bat`/`.ps1` scripts, no Windows path shims, no `os.name == "nt"` branches. The only supported Windows workflow is WSL 2 (§1.4).
4. GPU access inside the sandbox.
5. Any network access from the sandbox, including a package mirror.
6. Automatic pip installs requested by generated code.
7. Token streaming to the UI (the UI updates per attempt, not per token).
8. Prompt auto-optimization (DSPy-style) or automated prompt search on the test split.
9. Non-Turkish datasets and English user queries.
10. Excel files with multiple relevant sheets, pivot tables or merged-header layouts beyond the first sheet.
11. Real personal data (real T.C. Kimlik numbers, phone numbers). Control datasets use synthetic identifiers only.

### 1.4 Cross-OS Team Environment Contract (binding; ADR-015)

**1.4.1 Machine split**

| Role | Count | OS / shell | Docker | Ollama | Allowed outputs |
|---|---|---|---|---|---|
| **Official host** | 1 teammate | Native Ubuntu 24.04 LTS, bash | Docker Engine CE (apt), `unix:///var/run/docker.sock` | Native Linux Ollama systemd service, `127.0.0.1:11434` | Dev work **and** every reportable artifact: official experiments, latency/VRAM metrics, thesis tables, live demo |
| **Dev host** | 2 teammates | Windows 11 → **WSL 2 distro `Ubuntu-24.04`**, bash inside WSL, editor = VS Code + "Remote - WSL" extension | **Docker Desktop for Windows, WSL 2 backend, WSL integration enabled for `Ubuntu-24.04`**. No Docker Engine is installed inside the distro. | **Linux Ollama installed inside the WSL 2 distro** (official Linux install script), `127.0.0.1:11434` from inside WSL. GPU through the Windows NVIDIA driver's WSL CUDA passthrough when the laptop has an NVIDIA GPU; otherwise CPU. | Code, unit/harness/sandbox/replay tests, dev-split exploratory runs (`host_role=dev`, never reportable) |

**1.4.2 Unsupported (will not be fixed, debugged or documented):** PowerShell, CMD, Git Bash, MSYS2, Cygwin; running `tdagent` with a Windows Python interpreter; cloning the repo under `/mnt/c/...` (or any `/mnt/<drive>`); a second Docker Engine inside WSL 2; Linux NVIDIA driver packages inside WSL 2; Ollama for Windows as the dev endpoint (allowed only as the pre-decided fallback in ROADMAP §10); editing benchmark datasets with Excel, LibreOffice or any Windows editor.

**1.4.3 Reportability guard (enforced in code, not by convention).** The guard has two parts.
- **Collection guard (host check):** applies only to `tdagent experiment --official`. It runs only on the native-Ubuntu / RTX 3060 official host.
- **Reporting guard (record check):** applies to `tdagent report --official` and `tdagent report --from-archive`. Both run on **any** host, including WSL 2 dev hosts (needed for M11 IC-5). They refuse to proceed unless **every** included experiment record has `host_role='official'`, `is_wsl=0` and `docker_variant='engine'`. Computing metrics is host-independent; only collecting the data is host-restricted.

`tdagent experiment --official` refuses to run unless **all** of the following hold. The detected values are stored in `EnvironmentFingerprint` and `experiments.host_role`:
1. `TDAGENT_HOST_ROLE=official` in `.env`.
2. `/proc/sys/kernel/osrelease` does **not** contain `microsoft` or `WSL` (case-insensitive), i.e. not WSL.
3. `docker info --format '{{.OperatingSystem}}'` does **not** contain `Docker Desktop`, i.e. native Docker Engine.
4. The NVML GPU name contains `RTX 3060 Laptop` and the model is 100% GPU-resident (ADR-009).
5. Git tree clean and `benchmark/checksums.sha256` verifies.

On dev hosts the same commands run, but every experiment is stamped `host_role='dev'`. `tdagent report --official` and `tdagent report --from-archive` are the only code paths that produce official reports. They apply the record check above and refuse (they do not silently filter) if any selected experiment fails it. `tdagent report --scratch` writes only to `reports/_scratch/` and stamps every table and figure `NON-REPORTABLE`.

**1.4.4 Single environment-config channel.** Host-specific values live **only** in a git-ignored `.env` at the repo root, loaded by `tdagent.settings.EnvSettings` (§7.2.9). A committed `.env.example` is the template. No source file, config YAML, template or test may contain `localhost`, `127.0.0.1`, `11434` or a Docker socket path. The exception is `.env.example` and docs, and `tests/unit/test_portability.py` enforces it.

**1.4.5 Binding inputs for ROADMAP Phase 0** (ROADMAP must schedule these as the first milestone and gate all feature work on them):
- **`docs/DEV_SETUP.md`**: required content, in this order:
  1. Windows 11 prerequisites: virtualization enabled in BIOS/UEFI; `wsl --install -d Ubuntu-24.04`; `wsl --update`; `wsl --set-default-version 2`; verify with `wsl -l -v` that `Ubuntu-24.04` shows `VERSION 2`.
  2. Docker Desktop: install, select the WSL 2 based engine, enable Settings → Resources → WSL Integration → `Ubuntu-24.04`. **Never** `apt install docker-ce` or `docker.io` inside WSL. Verify inside WSL: `docker info --format '{{.OperatingSystem}}'` contains `Docker Desktop`.
  3. GPU (only if the laptop has an NVIDIA GPU): install **only** the current Windows NVIDIA driver. **Never** install `nvidia-driver-*`, `cuda-drivers` or any Linux display driver inside WSL. Verify inside WSL: `nvidia-smi` lists the GPU.
  4. Ollama inside WSL: install with the official Linux installer inside the distro; `ollama pull qwen3.5:4b-q4_K_M`; `ollama create tdagent-qwen35-4b:v1 -f configs/ollama/Modelfile.tdagent-qwen35-4b`. `.env` gets `OLLAMA_BASE_URL=http://127.0.0.1:11434`.
  5. Repo: `mkdir -p ~/projects && cd ~/projects && git clone <repo>` (Linux filesystem only, **never** `/mnt/c/`); `git config --global core.autocrlf false`; `git config --global core.eol lf`; open with `code .` from WSL (VS Code Remote - WSL).
  6. Python: install uv inside WSL; `uv sync --all-groups`; `cp .env.example .env`; set `TDAGENT_HOST_ROLE=dev`.
  7. Optional `%UserProfile%\.wslconfig` (Windows side): `[wsl2]` with `memory=12GB`, `processors=6`, `swap=4GB`. These are fixed recommended values for 16 GB laptops; teammates with 32 GB use `memory=20GB`. Apply with `wsl --shutdown`.
  8. Gate: `bash scripts/check_env.sh` must print `ENV OK` (or `bash scripts/check_env.sh --no-llm` → `ENV OK (no-llm)` for offline unit-test work).
  9. Official-host section: native Ubuntu steps (Docker Engine apt repo, docker group, NVIDIA driver, `prime-select on-demand`, Ollama systemd override from `configs/ollama/ollama-override.conf`, `.env` with `TDAGENT_HOST_ROLE=official`).
- **`scripts/check_env.sh`**: bash, `set -euo pipefail`, no dependencies beyond coreutils, git, docker CLI, curl and `uv`. It runs from the repo root and fails fast on the **first** failed check with `FAIL [<CHECK_ID>]: <problem>` followed by `FIX: <one exact command or DEV_SETUP.md section>`, exit code = check number. On success it prints `ENV OK` (or `ENV OK (no-llm)`) and exits 0. Checks, in this order:

| # | Check ID | Fails when | Fix message |
|---|---|---|---|
| 1 | `CWD_LINUX_FS` | `$(pwd -P)` starts with `/mnt/` | `Repo is on the Windows filesystem. Clone into ~/projects (DEV_SETUP §5).` |
| 2 | `NOT_ROOT` | `id -u` is 0 | `Do not run as root; use your normal WSL/Ubuntu user.` |
| 3 | `GIT_EOL` | `git config core.autocrlf` is `true`, or `.gitattributes` missing | `git config --global core.autocrlf false && git add --renormalize .` |
| 4 | `DOCKER_DAEMON` | `docker info` fails | Official: `sudo systemctl start docker`; dev: `Start Docker Desktop and enable WSL integration for Ubuntu-24.04 (DEV_SETUP §2).` |
| 5 | `DOCKER_NONROOT` | `docker image inspect --format '{{ index .Config.Labels "tdagent.spec_hash" }}' tdagent-sandbox:1.0.0` differs from the content of `sandbox/image.lock`, or the image is missing, or `docker run --rm --network none --user "$(id -u):$(id -g)" tdagent-sandbox:1.0.0 selfcheck` fails. This check is skipped (printed as `SKIP`) only while `sandbox/image.lock` does not yet exist in the repo. | `make image` |
| 6 | `PYTHON_PIN` | `.venv/bin/python` missing, or its `X.Y.Z` version differs from `.python-version`, or `uv lock --check` fails (lockfile drift) | `uv sync --all-groups --locked` |
| 7 | `DATASET_CHECKSUMS` | `sha256sum --check --strict --quiet benchmark/checksums.sha256` fails. The check prints `SKIP` (pass) **only** when `benchmark/checksums.sha256` is 0 bytes **and** `find benchmark/datasets tests/fixtures/datasets -type f \( -name '*.csv' -o -name '*.xlsx' \)` returns zero files. An empty manifest with any dataset present is `FAIL`. | `git checkout -- benchmark/ && git add --renormalize . ; never open datasets in Excel (§7.5).` |
| 8 | `ENV_FILE` | `.env` missing, `OLLAMA_BASE_URL` unset or empty, or `TDAGENT_HOST_ROLE` not in {official, dev} | `cp .env.example .env and edit (DEV_SETUP §6).` |
| 9 | `OLLAMA_REACHABLE` | skipped with `--no-llm`; else `curl -fsS --max-time 5 "$OLLAMA_BASE_URL/api/version"` fails | `ollama serve is not reachable at $OLLAMA_BASE_URL. Inside WSL run: sudo systemctl start ollama (DEV_SETUP §4).` |
| 10 | `OLLAMA_MODEL` | skipped with `--no-llm`; else `curl -fsS "$OLLAMA_BASE_URL/api/tags"` lacks `tdagent-qwen35-4b:v1` | `ollama create tdagent-qwen35-4b:v1 -f configs/ollama/Modelfile.tdagent-qwen35-4b` |
| 11 | `ROLE_CONSISTENCY` | `TDAGENT_HOST_ROLE=official` but WSL or Docker Desktop is detected (§1.4.3 items 2–3) | `This machine cannot be the official host; set TDAGENT_HOST_ROLE=dev.` |

  `check_env.sh` is the fast, dependency-free gate for every teammate. `tdagent doctor` (§4.2) is the deeper Python preflight run before experiments. Both are required, and `doctor` calls `check_env.sh` first.
- **ROADMAP §10 must contain rows** for: dataset byte corruption (autocrlf, Excel re-save), Ollama `connection refused` across the WSL 2 network boundary, and invalid timing/VRAM metrics from WSL 2/WDDM runs.

**1.4.6 Phase 0 exit criterion:** All 3 machines pass `bash scripts/check_env.sh` (dev hosts may use `--no-llm` only if they have no NVIDIA GPU). Each teammate commits `docs/env-attestations/<github-handle>.txt` containing the script's output, `uname -r`, and `docker info --format '{{.OperatingSystem}} {{.ServerVersion}}'`. No feature branch is merged before 3 attestations exist on `main`.

---

## 2. Complete Locked Technology Stack

**Exactness rule:** The constraint column is the allowed range. **`uv.lock` (host) and `sandbox/requirements-sandbox.txt` (hash-pinned, image) are the exact sources of truth.** Both are generated once at Milestone M0 and may change only through a superseding ADR before Benchmark Freeze. The in-sandbox data libraries are byte-identical between host (`harness` dependency group) and image.

| Layer | Tool / Library | Pinned Version Constraint | Purpose | Selection Reason |
|---|---|---|---|---|
| OS (official host) | Ubuntu Desktop | 24.04 LTS | Sole benchmark, latency, VRAM and demo host | Q5; native Docker Engine; first-class NVIDIA driver support |
| OS (dev hosts) | Windows 11 + WSL 2 distro `Ubuntu-24.04` | WSL kept current via `wsl --update`; distro 24.04 LTS | Development only | Same userland, bash, paths and glibc as the official host (ADR-015) |
| Dev editor | VS Code + "Remote - WSL" extension | current | Edit/run inside the WSL filesystem | Tooling runs in Linux; no Windows interpreter is ever involved |
| Dev container engine | Docker Desktop for Windows, WSL 2 backend + WSL integration | current; version recorded in the fingerprint as `docker_variant=desktop` | Sandbox execution on dev hosts | Officially supported Docker path on Windows; same image and flags as the official host |
| GPU driver (official) | NVIDIA proprietary driver (`nvidia-driver-*` from Ubuntu `restricted`) | Version recorded in fingerprint; frozen at M1 | CUDA runtime for Ollama | Only supported path for an RTX 3060 Laptop |
| GPU driver (dev) | Windows NVIDIA driver only (WSL CUDA passthrough); no Linux driver packages inside WSL | current | Optional GPU for dev-host Ollama | NVIDIA's supported WSL model; a Linux driver inside WSL breaks passthrough |
| Env config | `.env` (git-ignored) + committed `.env.example`, loaded by pydantic-settings | `pydantic-settings>=2.6,<3` | `OLLAMA_BASE_URL`, `TDAGENT_HOST_ROLE`, `TDAGENT_RUNS_DIR` | One channel for host-specific values (§1.4.4); typed and validated |
| GPU mode | `prime-select on-demand` | — | Desktop renders on the iGPU, which frees dGPU VRAM for the model | 6 GB VRAM budget (Q2) |
| Python runtime | CPython (uv-managed on host; official image in sandbox) | `==3.12.*` (exact patch in `.python-version`, must equal image patch) | All host and sandbox code | Wheels exist for every pinned library (pandas 2.3.3, numpy 2.3, matplotlib 3.10); Ubuntu 24.04's system Python is also 3.12 |
| Package & env manager | uv | `required-version` pinned in `pyproject.toml [tool.uv]` at M0 | Lockfile, venv, Python install, `uv export` for the sandbox requirements | Fast, single binary, deterministic lockfile; replaces pip+venv+pip-tools |
| LLM runtime | Ollama, Linux build, systemd service, not containerized. Official host: native Ubuntu. Dev hosts: inside the WSL 2 distro. | Exact version recorded at M1 (current stable line 0.40.x); upgrades frozen after M1; dev hosts install the same version | Serves the model; the client reads the endpoint from `OLLAMA_BASE_URL` (`.env`) and appends `/v1` | Q1; simple GPU access; OpenAI-compatible `/v1`; the same binary on every machine |
| Base model | `qwen3.5:4b-q4_K_M` | Full manifest digest **recorded at M1 immediately after `ollama pull`** (from `/api/tags` → `digest`) into `configs/ollama/model.lock`; the library page currently lists digest prefix `2a654d98e6fb` (3.4 GB), for reference only | Code generation and repair | ADR-009 |
| Served model ID | `tdagent-qwen35-4b:v1` (built by `ollama create` from `configs/ollama/Modelfile.tdagent-qwen35-4b`) | Modelfile committed; `PARAMETER num_ctx 8192` | The only model ID the client ever sends | Ollama's `/v1` endpoint ignores per-request `num_ctx`, so the context size must be baked into the model (ADR-009) |
| Model roles | Single role: generator/repairer. No router, classifier or judge model. | — | — | Q3; 6 GB VRAM; all judging is deterministic Python |
| LLM client SDK | `openai` (Python) | `>=2.30,<3`. **Intentionally held on the 2.x line** even though a 3.x major exists: we use only `chat.completions.create` against Ollama's compatibility layer, which tracks the long-stable Chat Completions surface. A major SDK bump adds breaking-change risk with zero research benefit. Upgrading needs a superseding ADR before Benchmark Freeze. | `OpenAI(base_url=f"{settings.ollama_base_url}/v1", api_key="ollama").chat.completions.create(...)` | Keeps the system API-based and swappable to any OpenAI-compatible server (Q3) |
| Inference params | `temperature=0.0`, `top_p=1.0`, `seed=42`, `max_tokens=1536`, `reasoning_effort="none"`, `stream=False` | Frozen in `RunConfig` | Deterministic, non-thinking generation | Determinism (Q2); thinking tokens would consume the 8K context and multiply latency |
| Orchestration | Hand-written explicit finite-state machine (`tdagent.orchestrator`) in plain Python, synchronous | — | Agent control loop | ADR-001 |
| Container engine | Docker Engine CE (apt repo `download.docker.com`) | `>=28.0` (exact version in fingerprint) | Sandbox isolation | Q5; mature resource controls |
| Docker SDK | `docker` (docker-py) | `==7.2.0` | Create/start/wait/kill/remove sandbox containers | Official SDK. 7.2.0's `from_env()` honors the active Docker CLI context when `DOCKER_HOST` is unset, so the SDK and the `docker` CLI used by `check_env.sh` resolve the **same** daemon on native Engine and on Docker Desktop/WSL 2. `doctor` records the resolved endpoint and context name in the fingerprint. |
| Sandbox base image | `python:3.12-slim-trixie` | Pinned by `@sha256:` digest recorded at M0 in `sandbox/Dockerfile` | Minimal Debian 13 runtime | Small, official, digest-pinnable, glibc wheels work |
| Sandbox image identity | `LABEL tdagent.spec_hash` (§5.1.1) + `sandbox/image.lock` | deterministic SHA-256 of the build inputs | Cross-host "same image" check (official host, WSL 2 hosts, CI) | Local image IDs differ between machines even for identical inputs; the spec hash doesn't |
| Sandbox locale | `C.UTF-8` only (`LANG=C.UTF-8`, `LC_ALL=C.UTF-8`); `locales` package **not** installed | — | UTF-8 I/O without locale-dependent parsing | Turkish formats must be handled explicitly in code (what we measure), not implicitly by OS locale; the `locale` module is outside the import allowlist (§5.5) |
| Sandbox fonts | Matplotlib's bundled **DejaVu Sans** (`mpl-data/fonts/ttf/DejaVuSans.ttf`); no system font packages | Build-time assertion that the cmap contains `İ ı Ş ş Ğ ğ Ö ö Ü ü Ç ç` | Turkish glyph rendering | Already shipped with Matplotlib, full Latin Extended-A coverage, no fontconfig dependency |
| Data processing | pandas | `==2.3.3` | DataFrame ops (sandbox + profiler) | ADR-010 |
| Numerics | numpy | `==2.3.*` | pandas/matplotlib dependency | Compatible with pandas 2.3.3 wheels on cp312 |
| Excel reading | openpyxl + defusedxml | `openpyxl==3.1.5`, `defusedxml==0.7.1` | `.xlsx` reading (pandas engine) | The only pandas xlsx engine; defusedxml hardens XML parsing |
| Encoding detection | **No library.** Deterministic strict-decode cascade in `tdharness.profile.encoding` | — | Pick one of 4 allowed encodings | ADR-011 |
| Visualization | matplotlib (Agg backend) | `==3.10.*` | Charts in the sandbox; glyph/bbox introspection | ADR-010 |
| Image checks (host) | Pillow | `>=11.0,<13` | Pixel-variance, size and aspect checks on `chart.png` | Standard; decompression-bomb guard |
| Schema modeling | pydantic | `>=2.11,<3` | All host contracts (§7.2), strict parsing of sandbox JSON | Strict validation, JSON Schema export for the thesis appendix |
| Config files | PyYAML | `>=6.0.2,<7` | `RunConfig`, dataset and query specs | Human-editable, diffable |
| Prompt templates | Jinja2 (`StrictUndefined`) | `>=3.1.6,<4` | Render prompts from versioned templates | Missing variables fail loudly; templates are hashable artifacts |
| Telemetry DB | SQLite (Python stdlib `sqlite3`, WAL mode) | SQLite ≥ 3.45 (Ubuntu 24.04 system) | Experiments, runs, iterations, issues, grades | ADR-006 |
| Artifact store | Local filesystem under `runs/artifacts/` | — | Prompts, responses, scripts, diffs, stdout/stderr, summaries, PNGs | ADR-006 |
| GPU telemetry | `nvidia-ml-py` | `>=12.560,<14` | VRAM-used sampling around LLM calls | Official NVML bindings; no subprocess parsing |
| Batch CLI | Typer | `>=0.15,<1` | `tdagent doctor|profile|run|experiment|grade|report` | Typed, self-documenting CLI on top of Click |
| Demo UI | Streamlit | `>=1.50,<2` | Live demo calling `run_query()` in-process with a progress callback | ADR-013 |
| Backend API | **None** | — | — | ADR-013 |
| Testing | pytest, pytest-timeout, hypothesis | `pytest>=8.3,<9`, `pytest-timeout>=2.3`, `hypothesis>=6.120` | Unit, property (Turkish number/date parsing), integration, sandbox isolation tests | Standard; hypothesis fuzzes the numeric heuristics |
| Static typing | mypy (`--strict` on `src/`) | `>=1.15,<2` | Contract safety | Catches schema drift between modules |
| Lint/format | ruff (lint + format), rule sets incl. `PTH` (pathlib) and `PLW1514` (unspecified encoding) | `>=0.12,<1` | Single tool for both; enforces §7.6 | Fast, replaces black/isort/flake8 |
| Hooks | pre-commit | `>=4.0` | ruff + mypy + forbid large files before commit | Keeps `main` clean |
| VCS workflow | Git + GitHub, trunk-based: short-lived `feat/<milestone>-<slug>` branches, squash-merge PRs into protected `main`, 1 reviewing teammate required | — | — | Sequential team (Q4): one active branch at a time, so integration stays trivial |
| CI | GitHub Actions, `ubuntu-24.04` runner | — | `scripts/check_env.sh --no-llm` (with a CI `.env` written from `.env.example`), ruff, mypy, pytest unit + replay-integration, sandbox image build + isolation tests | Free; Docker is available on hosted runners; no GPU needed thanks to LLM replay; CI is a third Linux environment that catches drift |
| Line endings / binary safety | `.gitattributes` at repo root | §7.5.1 (exact content) | LF for all text; raw datasets and images byte-exact | Prevents `autocrlf` corruption of cp1254/iso-8859-9/UTF-8-SIG files and fault-injection bytes |
| Dataset integrity | `benchmark/checksums.sha256` (GNU `sha256sum` format) | regenerated only by `make checksums` in a dedicated, reviewed PR | Detect any byte change to datasets and fixtures | Verified by `check_env.sh`, `doctor`, the benchmark loader and CI (§7.5.2) |

---

## 3. Architecture Decision Records

### ADR-001: Custom explicit state machine instead of an agent framework
- **Decision:** Implement the loop as a hand-written finite-state machine: an `Enum` of states, a pure `decide()` function, and one `run_query()` driver loop. No LangChain, LangGraph, AutoGen, CrewAI, smolagents or PandasAI.
- **Rationale:** The thesis *is* the loop. Every transition, retry and stop condition must be explicit, unit-testable and logged per attempt. A 4B model through a single endpoint needs none of what frameworks offer (tool routing, memory stores, multi-agent chat). The whole controller is about 400 lines that a reviewer can read.
- **Rejected alternatives:** LangGraph (graph runtime and checkpointing hide control flow, add version churn, and their state persistence duplicates ours); AutoGen (its multi-agent conversation model encourages unbounded chat history, which conflicts with ADR-008); PandasAI (it owns the prompt and execution, so the variables under study could not be ablated).
- **Reversal cost:** Medium-high (about 2 weeks). Every component sits behind plain function interfaces, so a framework could wrap them, but telemetry hooks and stall logic would need re-validation and all runs would need re-running.

### ADR-002: Ephemeral container per attempt, not a warm pool
- **Decision:** Every execution (and every profiling job) is `docker create → start → wait(timeout) → collect → remove(force=True)`, with a fresh container from the same pinned image.
- **Rationale:** Isolation between attempts is part of the experiment: attempt *k* must not see files, memory or monkey-patches from attempt *k-1*. Measured cold-start overhead for a slim Python image is about 0.5–1.5 s. That is negligible next to 10–40 s of LLM latency per attempt, and it is recorded separately (`sandbox_latency_ms`).
- **Rejected alternatives:** A warm pool with reset (needs proof that the reset is complete, which is a source of cross-attempt contamination and an untestable claim in the thesis); gVisor/Firecracker (no measurable research benefit here; extra host setup on a laptop).
- **Reversal cost:** Low (about 3 days). `SandboxRunner.execute()` is the only call site; a pool would change only the runner internals.

### ADR-003: Fresh full-script execution per retry, not a persistent kernel
- **Decision:** Each attempt sends the **complete** script, which runs from scratch: load file → clean → compute → plot.
- **Rationale:** A repair must be a self-contained, reproducible artifact. With a stateful kernel, success at attempt *k* can depend on state left by attempt *k-1*, so the final script cannot be re-run on its own and the code diff stops meaning anything. Our datasets are ≤ 20 MB, so re-loading costs under a second.
- **Rejected alternatives:** A Jupyter kernel or REPL with incremental cells (hidden state, nondeterministic replay, harder to sandbox); patch-only repairs (a 4B model produces malformed diffs; diffs are computed by us instead).
- **Reversal cost:** High (about 3 weeks). It changes the prompt contract, the stall algorithm (code hash), the diff metric and the harness.

### ADR-004: LLM output contract is one fenced ```python block
- **Decision:** The model must answer with exactly one ` ```python ... ``` ` block. Extraction takes the **last** ` ```python ` block. If there is none, it takes the last generic ` ``` ` block. If there is still none, the attempt fails with `FORMAT_NO_CODE_BLOCK`, which consumes an attempt. Text outside the block is stored but ignored.
- **Rationale:** Small quantized models are most reliable at emitting fenced code, which is also their dominant training format. Putting code inside JSON strings (tool calls or `response_format`) forces escaping of newlines, quotes and Turkish characters, and that adds failure modes unrelated to the research question. A regex extraction is trivially testable.
- **Rejected alternatives:** Tool/function calling (adds escaping errors, and Ollama's tool-call support varies by model template); structured JSON output with a `code` field (grammar-constrained decoding lowers code quality on small models and escaping errors are silent); multi-block outputs (ambiguous execution order).
- **Reversal cost:** Low (about 2 days). One extractor module plus one template section.

### ADR-005: Deterministic validators only, no vision-model chart judge
- **Decision:** All silent-error detection is deterministic Python: DataFrame/result summaries produced in the sandbox, plus Matplotlib artist introspection and Pillow pixel statistics on the host. No VLM.
- **Rationale:** The 6 GB VRAM is fully committed to the generator (Q2). Loading a VLM would evict the generator, adding about 10 s of swap per attempt and breaking latency metrics. A VLM judge is also nondeterministic and would itself need validation (who judges the judge?). Deterministic checks give exact, reportable false-positive rates.
- **Rejected alternatives:** Using Qwen3.5's own vision input to self-judge (same VRAM slot, but it adds one or more extra long-context calls per attempt and couples generator and judge, so self-agreement bias would contaminate RQ2); a cloud VLM (budget $0, W2).
- **Reversal cost:** Medium (about 1 week). Add a `ChartJudge` validator behind the same `ValidationIssue` interface, with a new ablation flag. The existing runs stay valid as the "no judge" arm.

### ADR-006: SQLite plus a filesystem artifact store
- **Decision:** One SQLite file `runs/telemetry.sqlite` (WAL, `foreign_keys=ON`) holds the structured records. Large or raw blobs live on disk under `runs/artifacts/<experiment_id>/<query_id>/attempt_<k>/`. Rows store artifact paths relative to `runs/artifacts/`.
- **Rationale:** There is one writer: execution is sequential because there is one GPU. A single portable file is easy to archive with the thesis, can be queried with SQL for metrics, and is diffable through exports. Raw artifacts stay human-browsable for qualitative error analysis.
- **Rejected alternatives:** PostgreSQL (a server to operate, with no concurrency need); JSONL only (no relational queries, no FK integrity, and metric code becomes ad-hoc parsing); MLflow (an experiment UI we don't need, and its schema fits training runs, not agent iterations).
- **Reversal cost:** Low (about 3 days). All writes go through `tdagent.telemetry.db`, and the DDL is standard SQL.

### ADR-007: One pipeline with config-driven ablation flags
- **Decision:** A single code path. Behavior differences between A0, A1 and A2 come only from `RunConfig` fields (`max_retries`, `inject_profile`, `feedback_style`, `silent_gate`, `stall_detection`). The `RunConfig` validator rejects flag combinations that aren't listed in §7.2.
- **Rationale:** Separate pipelines drift apart, and the ablation would then measure implementation differences instead of the variable under study. One path also means one test suite.
- **Rejected alternatives:** Separate `baseline.py`/`full.py` pipelines (drift; triple maintenance); a plugin/strategy registry (over-engineered for 5 booleans).
- **Reversal cost:** Low. New ablations are new YAML files plus, at most, one new flag.

### ADR-008: Stateless, compressed retry context (no multi-turn history)
- **Decision:** Every LLM call is exactly 2 messages: `system` (fixed rules) and one `user` message holding the task, the optional profile, and on repair only the **latest** code, the **latest** feedback, and a one-line history of earlier error codes. Each section has a hard character budget (§4.4). Earlier code versions and full tracebacks are never re-sent.
- **Rationale:** `num_ctx` is 8192 on a 6 GB GPU. Full history would overflow by attempt 3 and push the important text into the weakest part of a small model's attention. A fixed-size prompt makes token cost per attempt nearly constant and comparable across configs. The one-line history still lets the model avoid repeating a failed approach.
- **Rejected alternatives:** Full multi-turn history (context overflow and quadratic token growth); LLM-summarized history (an extra nondeterministic call per attempt); a sliding window of the last 2 attempts (still overflows when code is long and adds little over the code-history line).
- **Reversal cost:** Low (about 2 days). Only `prompts/builder.py` and templates change, but all runs must be redone.

### ADR-009: Primary model `qwen3.5:4b-q4_K_M`, thinking disabled, context baked into the model
- **Decision:** Base tag `qwen3.5:4b-q4_K_M` (3.4 GB on disk). Its full digest is recorded at M1 immediately after `ollama pull` into `configs/ollama/model.lock`, together with the derived model's digest after `ollama create`, and is never typed by hand. A derived model `tdagent-qwen35-4b:v1` is created from a committed Modelfile with `PARAMETER num_ctx 8192`. Requests send `reasoning_effort="none"`. Ollama server env: `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_FLASH_ATTENTION=1`. `tdagent doctor` must confirm that the model is 100% resident in GPU memory (`/api/ps`: `size_vram == size`) and that peak VRAM use is ≤ 5.4 GB during a probe request. **Thinking-suppression assertion:** the doctor probe sends the frozen probe prompt (`Return exactly one python code block that assigns x = 1.`) with the official inference params. It then asserts: (a) `choices[0].message.content` is non-empty; (b) `content` contains neither `<think>` nor `</think>`; (c) the message's `reasoning` and `reasoning_content` fields (read with `getattr(..., None)` and from `model_extra`) are absent or empty strings; (d) `usage.completion_tokens ≤ 64`. Any failure → `doctor` exits non-zero with `FIX: thinking not suppressed; check Ollama version / reasoning_effort support`. The same (b)/(c) check runs on **every** production response. A violation sets `IterationRecord.thinking_leak=true` and strips the `<think>…</think>` span before extraction, so the defect is measured rather than hidden.
- **Rationale:** It is the newest small Qwen generation, trained with broad multilingual coverage (Turkish matters for reading queries and producing labels), and it leaves the most VRAM headroom of the allowed candidates. `qwen2.5-coder:7b` (4.7 GB weights) plus KV cache plus compute buffers lands at about 5.5–5.8 GB, too close to 6 GB on a laptop and at risk of silent CPU offload that would distort latency metrics. Thinking mode would spend the 8K context on reasoning tokens and multiply attempt latency. It also adds a second nondeterministic text channel. Ollama's OpenAI-compatible endpoint ignores per-request `num_ctx`, so baking it into a derived model is the only reliable pin.
- **Rejected alternatives:** `qwen2.5-coder:7b` (VRAM headroom, older); `qwen3.5:9b` (does not fit 6 GB); thinking enabled (context and latency); the native Ollama `/api/chat` (would abandon the OpenAI-compatible, API-swappable contract chosen in Q1).
- **Reversal cost:** Medium (about 1 week): prompt re-tuning on the dev split and a full re-run. The pre-decided fallback model is defined in ROADMAP §10.

### ADR-010: Pin pandas 2.3.3 and Matplotlib 3.10, not pandas 3.0 and Matplotlib 3.11
- **Decision:** Sandbox and profiler use `pandas==2.3.3` and `matplotlib==3.10.*`.
- **Rationale:** pandas 3.0 changed defaults that generated code relies on: a default `str` dtype, Copy-on-Write that breaks chained assignment, and removed deprecated APIs and offset aliases. A small model's training data is overwhelmingly pandas ≤ 2.x idioms. On pandas 3 a large share of failures would be API-drift errors that have nothing to do with Turkish data, which would confound RQ1/RQ2. Matplotlib 3.11 rewrote the text and font pipeline. 3.10 has stable, well-known `Glyph … missing from font` warning behavior, which our glyph check relies on, and Turkish needs no complex shaping.
- **Rejected alternatives:** pandas 3.0.x (confound described above); unpinned "latest" (irreproducible); matplotlib 3.11 (new text stack, less mature).
- **Reversal cost:** Medium (about 4 days): rebuild the image, re-validate the checks, re-run everything. It can be done safely only before Benchmark Freeze.

### ADR-011: Profiler runs inside the sandbox image and uses a deterministic encoding cascade
- **Decision:** `tdharness.profile` runs in the same pinned image as the generated code (entrypoint `profile`), under the same isolation flags, once per dataset. Results are cached by `(dataset_sha256, profiler_version)`. Encoding is chosen by strict decoding in a fixed order (§6.1) without `charset-normalizer` or `chardet`.
- **Rationale:** (1) Parsing behavior is identical between profile and execution because the pandas build is the same. (2) Untrusted file bytes are never parsed by the host process. (3) Only 4 encodings are allowed, and statistical detectors regularly confuse cp1254 with cp1252/latin-1 on short Turkish files, which would produce exactly the silent errors we study. A strict-decode cascade plus Turkish character-frequency scoring is exact and testable.
- **Rejected alternatives:** A host-side profiler (version skew with the sandbox; host parses untrusted bytes); `charset-normalizer` (probabilistic, misclassifies Turkish 8-bit files).
- **Reversal cost:** Low (about 2 days).

### ADR-012: The harness owns figure saving; the script must define `df` and `result`
- **Decision:** Generated scripts must (a) assign `df` = the full dataset after loading and type-cleaning, before query-specific filtering, with original column names; (b) assign `result` = the final answer as a scalar, `Series` or `DataFrame`; (c) for chart queries, create exactly one Matplotlib figure and **not** call `savefig`, `show` or `close`. The harness patches those three to no-ops, then saves the figure itself with `bbox_inches="tight"`, `dpi=100`, `pad_inches=0.1`.
- **Rationale:** Silent-error validation needs a well-defined object to inspect. `df` lets us compare against the profiler's reference parse row by row; `result` lets us grade. Harness-owned saving removes path and backend errors that are irrelevant to the research, and enforces the tight-bbox layout so text clipping becomes rare and measurable.
- **Rejected alternatives:** Free-form scripts that print answers (ungradeable, and stdout parsing is brittle); the model saving charts to a given path (path errors pollute the error taxonomy).
- **Reversal cost:** Medium (about 1 week): templates, harness and grader.

### ADR-013: Streamlit demo in-process, no backend API
- **Decision:** `ui/app.py` (Streamlit, bound to `127.0.0.1:8501`) imports `tdagent.orchestrator.run_query()` directly and passes an `on_attempt` callback that pushes each `IterationRecord` to the page. Demo runs are written to the same SQLite file with `experiments.is_demo = 1`.
- **Rationale:** One user, one machine, one GPU. A REST API would add serialization, a second process and an async layer with zero research value. Because the demo shares the batch code path, what is demoed is exactly what was measured.
- **Rejected alternatives:** FastAPI + React (two codebases and API contracts to maintain); FastAPI + HTMX (smaller, but still a second process plus SSE plumbing); Gradio (weaker multi-section layout for diffs and timelines).
- **Reversal cost:** Low (about 4 days): wrap `run_query()` in FastAPI later if ever needed.

### ADR-014: Validators always run in shadow mode; gating is a flag
- **Decision:** Every successful execution in every config runs all data and chart validators and stores every `ValidationIssue`. `silent_gate=true` (A2 only) makes `ERROR`-severity issues block acceptance and enter the feedback. `WARNING`s never block in any config.
- **Rationale:** This is what makes RQ2 measurable. Under A0/A1 we can count how many "SUCCESS" outcomes carried detectable silent errors (the opportunity). Under A2 we measure how many were repaired (the realized benefit). Comparing validator verdicts to ground-truth grades gives the false-positive rate in every config.
- **Rejected alternatives:** Validators only in A2 (no baseline silent-error incidence, so RQ2 becomes unanswerable); warnings also blocking (thrashing risk; see the false-positive controls).
- **Reversal cost:** None to keep; removing it would break RQ2.

### ADR-015: Linux-only toolchain; Windows teammates work only through WSL 2; only native Ubuntu produces reportable results
- **Decision:** All code, scripts and tooling target Linux bash only. The 2 Windows 11 teammates develop exclusively inside a WSL 2 `Ubuntu-24.04` distro with Docker Desktop's WSL 2 backend and Linux Ollama installed inside the distro. Official experiments, metrics and the demo run only on the native Ubuntu host. This is enforced in code (§1.4.3). Host-specific values flow only through `.env`.
- **Rationale:** One supported environment class (Linux userland + Docker API) removes path, line-ending, encoding and shell divergence at the source, instead of patching it with shims. Running Ollama inside WSL (not Windows) makes `127.0.0.1:11434` reachable without crossing the Windows↔WSL network boundary or opening firewall ports, and uses the same Linux binary as the official host. Timing and VRAM metrics differ under WSL 2/WDDM (virtualized GPU scheduling, a different Docker VM), so a code-level reportability guard, not trust, keeps them out of the thesis.
- **Rejected alternatives:** Native Windows support (path separators, cp1254 console defaults, CRLF and a second Docker path double the test matrix); a dev container (`.devcontainer`) for everyone (Docker-in-Docker for the sandbox adds a nested-isolation layer that diverges from the official host); Ollama for Windows exposed on `0.0.0.0:11434` (firewall rules, WSL NAT IP changes and LAN exposure of an unauthenticated API; kept only as a fallback in ROADMAP §10); allowing dev-host results in the thesis (non-comparable latency/VRAM).
- **Reversal cost:** High for native Windows support (about 3 weeks plus a CI matrix). Low for switching dev hosts to a dev container later (about 3 days), because everything is already Linux-only.

---

## 4. System Architecture & Bounded State Machine

### 4.1 Component Map

Dependency direction is strictly top-down in the layer list below. A module may import only from its own layer or lower layers. `import-linter`-style rules are enforced in CI by a pytest that parses imports (`tests/unit/test_layering.py`).

```
Layer 5 (entry)      : tdagent.cli, ui.app
Layer 4 (experiment) : tdagent.eval
Layer 3 (control)    : tdagent.orchestrator
Layer 2 (services)   : tdagent.llm, tdagent.prompts, tdagent.codeparse, tdagent.sandbox,
                       tdagent.profiling, tdagent.errors, tdagent.validators, tdagent.telemetry
Layer 1 (contracts)  : tdagent.schemas, tdagent.config
Layer 0 (sandbox)    : tdharness   (NEVER imports tdagent; stdlib + pandas + numpy + matplotlib + openpyxl only)
```
Host code never imports `tdharness` at runtime. It talks to it only through the JSON wire format (§7.2.4–7.2.5); host-side tests may import it.

| Module | Single responsibility | Inputs | Outputs | May import |
|---|---|---|---|---|
| `tdagent.schemas` | Pydantic contracts and enums | — | Models (§7.2) | pydantic, stdlib |
| `tdagent.config` | Load/validate/hash `RunConfig` YAML | YAML path | `RunConfig`, `config_hash` | schemas |
| `tdagent.llm` | One OpenAI-compatible call with transport retries; usage and latency capture | `LLMRequest` | `LLMResponse` | schemas, openai |
| `tdagent.prompts` | Render the 2-message prompt within section budgets | `PromptInputs` | `RenderedPrompt` (+ template hash) | schemas, jinja2 |
| `tdagent.codeparse` | Extract code block; AST policy check; normalize, hash, diff | Raw response text | `ExtractedCode`, `PolicyResult`, `code_hash`, `unified_diff` | schemas, stdlib `ast`/`difflib`/`hashlib` |
| `tdagent.sandbox` | Run one container job under the frozen isolation contract | `SandboxJob` | `ExecutionResult` | schemas, docker |
| `tdagent.profiling` | Get a `DatasetProfile` (cache or sandbox job); render the compact prompt block | Dataset path + sha | `DatasetProfile` | schemas, sandbox, telemetry |
| `tdagent.errors` | Map `ExecutionResult` to an `ErrorTaxonomy` code plus normalized `error_hash` | `ExecutionResult` | `(ErrorTaxonomy, error_hash)` | schemas |
| `tdagent.validators` | Silent data/chart checks; render the feedback payload | `ExecutionResult`, `DatasetProfile`, `ExtractedCode`, query meta | `list[ValidationIssue]`, feedback text | schemas, Pillow |
| `tdagent.telemetry` | SQLite writes, artifact files, environment fingerprint, VRAM sampling | Records | Rows/files | schemas, sqlite3, nvidia-ml-py |
| `tdagent.orchestrator` | State machine, `decide()`, stall detection, `run_query()` | `RunConfig`, `QuerySpec`, callback | `RunRecord` | all layer 1–2 modules |
| `tdagent.eval` | Load benchmark, run experiments, grade, compute metrics, report | Benchmark dir, configs | `ExperimentSummary`, grades | orchestrator, telemetry, schemas |
| `tdagent.cli` | Typer commands | argv | exit code | eval, orchestrator, profiling, telemetry |
| `ui.app` | Streamlit live demo and replay | user input | page | orchestrator, telemetry |
| `tdharness` | In-container execution, audit hook, introspection, profiler | `/work`, `/data` | `/output/summary.json`, `/output/chart.png`, `/output/profile.json` | stdlib, pandas, numpy, matplotlib, openpyxl |

### 4.2 End-to-End Execution Lifecycle (one query)

1. **Preflight (once per experiment):** `tdagent doctor` first runs `scripts/check_env.sh` (§1.4.5), then evaluates the reportability guard (§1.4.3) and records `host_role`, `is_wsl` and `docker_variant`. It then checks the Docker socket; that the sandbox image's `tdagent.spec_hash` label equals `sandbox/image.lock` **and** equals the spec hash recomputed from the working tree (§5.1.1), recording the raw local image ID in the fingerprint only; that Ollama serves `tdagent-qwen35-4b:v1` with the digests in `configs/ollama/model.lock`; the 100%-GPU residency, VRAM probe and thinking-suppression assertion (ADR-009); a clean git tree (official experiments refuse a dirty tree), and free disk ≥ 5 GB. It writes `EnvironmentFingerprint` into `experiments`.
2. **Run init:** Create the `runs` row (`status=RUNNING`) and start the run wall-clock timer (`run_budget_s`).
3. **Profile:** Look up `dataset_profiles` by `(dataset_sha256, profiler_version)`. On a miss, run the `profile` sandbox job (§5) and store it. Profiling is **always** done, even when `inject_profile=false`, because the validators need the reference parse.
4. **Build prompt:** Render `system` and `user` (§4.4). On repair attempts, include the latest code, the latest feedback and the error-history line.
5. **Call LLM:** `chat.completions.create(...)`. Transport failures retry up to 3 times with 2/4/8 s backoff and **do not consume an attempt**. Record tokens, latency, `finish_reason` and peak VRAM.
6. **Extract code (ADR-004).** No block → hard error `FORMAT_NO_CODE_BLOCK`.
7. **Static check:** `ast.parse` (failure → `SYNTAX_ERROR`), then the import/call policy (§5.5.4; failure → `POLICY_DISALLOWED_IMPORT` or `POLICY_DISALLOWED_CALL`).
8. **Stall pre-check (R1):** If the normalized `code_hash` equals any earlier attempt's hash in this run, end with `STALLED_LOOP`. No sandbox execution happens.
9. **Execute:** Write `script.py` to the attempt's `/work` dir and run the `run` sandbox job. Collect `ExecutionResult`.
10. **Classify:** Map the exit code and state to a hard-error taxonomy code, or none (§5.7).
11. **Validate (shadow, ADR-014):** If execution succeeded, run all data checks (§6.3) and, for chart queries, all chart checks (§6.4).
12. **Decide:** Apply the precedence rules (§4.6) to get `SUCCESS`, a terminal failure status, or `REPAIR`.
13. **Persist:** Write the `IterationRecord` and its `ValidationIssue`s, flush artifacts, and invoke the UI callback.
14. **Loop or finish:** On `REPAIR`, render feedback (§6.6) and go to step 4. On a terminal status, finalize the `runs` row (terminal status, attempts used, final code hash, totals).
15. **Grade (post-hoc, separate command):** `tdagent grade` compares the final `result` and chart introspection to ground truth (ROADMAP §8). The agent never sees grades.

### 4.3 States

| State | Kind | Description |
|---|---|---|
| `INIT` | transient | Run created |
| `PROFILE` | transient | Profile cache lookup or profile job |
| `BUILD_PROMPT` | transient | Render prompt; check run budget |
| `CALL_LLM` | transient | Inference with transport retries |
| `EXTRACT` | transient | Fenced code extraction |
| `STATIC_CHECK` | transient | AST parse + policy |
| `STALL_PRECHECK` | transient | Duplicate normalized code hash (R1) |
| `EXECUTE` | transient | Sandbox `run` job |
| `CLASSIFY` | transient | Exit state → hard error code |
| `VALIDATE` | transient | Shadow silent checks |
| `DECIDE` | transient | Precedence rules |
| `SUCCESS` | terminal | Accepted by all **enabled** gates |
| `MAX_RETRIES_EXHAUSTED` | terminal | Attempt budget used without acceptance |
| `STALLED_LOOP` | terminal | R1/R2/R3 fired |
| `TIMEOUT` | terminal | Second sandbox timeout in the run, or run wall-clock budget exceeded |
| `OOM_KILLED` | terminal | Second OOM kill in the run |
| `SECURITY_VIOLATION` | terminal | Runtime audit-hook block, or second static policy violation |
| `API_ERROR` | terminal | LLM endpoint failed after 3 transport retries |
| `INFRA_ERROR` | terminal | Docker daemon/image failure, harness internal error, or profile failure. **Excluded from all metrics; the run is re-executed** (`tdagent experiment --resume` re-runs these) |

`INFRA_ERROR` is an addition to the requested set. It is needed so that harness faults are never counted as model failures.

### 4.4 Prompt Assembly Contract (ADR-008)

Messages are always `[{"role":"system","content":S1}, {"role":"user","content":S2+S3+S4+S5+S6}]`. Budgets are in characters, sized for a conservative 2.5 chars/token for mixed Turkish/code text.

| Section | Content | Present when | Max chars | Overflow rule |
|---|---|---|---|---|
| S1 system | Role, output contract (ADR-004/012), import allowlist, `df`/`result` rules, Turkish label rule for charts, "no savefig/show/close", "do not rescale or rename columns in `df`; put derived columns under new names" | always | 2,800 | Static; CI test asserts the length |
| S2 task | `DATASET_PATH: /data/<id>.<ext>`, `FILE_FORMAT`, `CHART_REQUIRED: yes/no`, `ANSWER_FORMAT: <scalar \| Series indexed by <key>, values <measure>>` (from `QuerySpec.answer_format`; identical in all configs), `QUERY (tr): <text>` | always | 600 | Query text truncated at 400 (benchmark validator forbids longer queries) |
| S3 profile | Compact profile block (§6.1.8) | `inject_profile` | 3,600 | Drop sample values, then non-referenced columns' detail lines, in that order |
| S4 previous code | Latest attempt's full code | repair attempts | 4,800 | Keep the first 4,800 chars plus a `# [TRUNCATED]` marker |
| S5 feedback | §6.6 payload for the latest attempt | repair attempts | 2,400 | Template-internal caps (§6.6) |
| S6 history | `HISTORY: a1=<code>, a2=<code>, …` | repair attempts ≥ 2 | 200 | Codes only |

Ceiling: 14,400 chars ≈ 5,760 tokens prompt + 1,536 output = 7,296 < 8,192. Every response's `usage.prompt_tokens` is logged. If `prompt_tokens + max_tokens > 8192`, the attempt is flagged `context_overflow=true` in `IterationRecord` (a monitored defect, not a terminal state).

### 4.5 Formal State Transition Table

Notation: `a` = attempts used so far (an attempt = one LLM response received); `A = 1 + max_retries`; `t` = run elapsed seconds; `H` = hard error code of the current attempt; `B` = blocking set = `{H}` ∪ (ERROR-severity silent issues if `silent_gate`).

| # | Current state | Trigger / condition | Next state | Budget effect |
|---|---|---|---|---|
| T1 | `INIT` | run created | `PROFILE` | — |
| T2 | `PROFILE` | cache hit, or profile job exit 0 with valid JSON | `BUILD_PROMPT` | — |
| T3 | `PROFILE` | profile job fails / invalid JSON / envelope exceeded | `INFRA_ERROR` | — |
| T4 | `BUILD_PROMPT` | `t ≥ run_budget_s` | `TIMEOUT` | — |
| T5 | `BUILD_PROMPT` | otherwise | `CALL_LLM` | — |
| T6 | `CALL_LLM` | HTTP 200 with a choice | `EXTRACT` | `a += 1` |
| T7 | `CALL_LLM` | connection error / 5xx / request timeout (180 s), transport retries used < 3 | `CALL_LLM` (after 2/4/8 s backoff) | none |
| T8 | `CALL_LLM` | transport retries exhausted, or 4xx | `API_ERROR` | — |
| T9 | `EXTRACT` | code block found | `STATIC_CHECK` | — |
| T10 | `EXTRACT` | no block | `DECIDE` with `H=FORMAT_NO_CODE_BLOCK` | — |
| T11 | `STATIC_CHECK` | `ast.parse` fails | `DECIDE` with `H=SYNTAX_ERROR` | — |
| T12 | `STATIC_CHECK` | policy violation | `DECIDE` with `H=POLICY_DISALLOWED_IMPORT` or `POLICY_DISALLOWED_CALL` | — |
| T13 | `STATIC_CHECK` | pass | `STALL_PRECHECK` | — |
| T14 | `STALL_PRECHECK` | `stall_detection` and `code_hash ∈ previous hashes` | `STALLED_LOOP` (reason `STALLED_DUPLICATE_CODE`) | — |
| T15 | `STALL_PRECHECK` | otherwise | `EXECUTE` | — |
| T16 | `EXECUTE` | container finished or killed | `CLASSIFY` | — |
| T17 | `EXECUTE` | Docker API error / image missing / harness exit 4 | `INFRA_ERROR` | — |
| T18 | `CLASSIFY` | exit 0 | `VALIDATE` | — |
| T19 | `CLASSIFY` | exit 3 (audit hook block) | `SECURITY_VIOLATION` | — |
| T20 | `CLASSIFY` | exit 1 / exit 2 / timeout / OOM / output limit | `DECIDE` with `H` from §5.7 | — |
| T21 | `VALIDATE` | checks complete | `DECIDE` with `H=None` and issues | — |
| T22 | `DECIDE` | §4.6 rule 1 | `SUCCESS` | — |
| T23 | `DECIDE` | §4.6 rules 2–7 | the respective terminal state | — |
| T24 | `DECIDE` | §4.6 rule 8 | `BUILD_PROMPT` (repair) | — |

### 4.6 `decide()` Precedence (pure function, evaluated top to bottom; first match wins)

| Rule | Condition | Result |
|---|---|---|
| 1 | `B` is empty | `SUCCESS` |
| 2 | `H == RESOURCE_TIMEOUT` and an earlier attempt in this run had `RESOURCE_TIMEOUT` | `TIMEOUT` |
| 3 | `H == RESOURCE_OOM` and an earlier attempt had `RESOURCE_OOM` | `OOM_KILLED` |
| 4 | `H ∈ {POLICY_DISALLOWED_IMPORT, POLICY_DISALLOWED_CALL}` and an earlier attempt had a `POLICY_*` code | `SECURITY_VIOLATION` |
| 5 | `a ≥ A` | `MAX_RETRIES_EXHAUSTED` |
| 6 | `stall_detection` and (R2 or R3, §4.7) | `STALLED_LOOP` |
| 7 | `t ≥ run_budget_s` | `TIMEOUT` |
| 8 | otherwise | `REPAIR` → `BUILD_PROMPT` |

Budget rules:
- `A0`: `max_retries=0`, so `A=1`. Any blocking failure ends as `MAX_RETRIES_EXHAUSTED`.
- `A1`/`A2`: `max_retries=3`, so `A=4` (1 initial + 3 repairs).
- Format, syntax and policy errors **consume** an attempt. Transport retries don't.
- A first timeout, OOM or policy violation is repairable once. A second one of the same class ends the run.
- Rule 5 comes before rule 6 deliberately: a stall is counted only when it **saved** at least one attempt, so the Stall Rate metric measures early termination, not coincidence.
- `run_budget_s = 480`. Expected worst case: 4 × (≈40 s LLM + ≈5 s sandbox) ≈ 180 s, so the budget catches only pathological hangs.

### 4.7 Stalled-Loop Detection Algorithm

**Normalization**
- `normalize_code(src)`: `ast.unparse(ast.parse(src))`. This strips comments, whitespace and formatting differences. If parsing fails: remove `#` comments and blank lines, `rstrip` each line, collapse runs of spaces. `code_hash = sha256(normalized)[:16]`.
- `normalize_msg(m)`: replace hex addresses `0x[0-9a-f]+` → `0xADDR`; absolute paths `/[^\s'"]+` → `PATH`; `line \d+` → `line N`; standalone numbers `\b\d+(\.\d+)?\b` → `NUM`; truncate to 300 chars. Quoted string literals are **kept**: `KeyError: 'Tutar'` and `KeyError: 'tutar '` are different fix attempts.
- **Hard error signature:** `error_hash = sha256(H | exc_type | normalize_msg(exc_message) | stripped source text of the last user frame)[:16]`.
- **Silent error signature:** `error_hash = sha256("SILENT" | sorted(f"{code}:{column or artifact or '-'}" for blocking issues))[:16]`.

**Rules** (evaluated only when `stall_detection=true`; `n` = current attempt index, 0-based)

| Rule | Name | Fires when | Evaluated at |
|---|---|---|---|
| R1 | Duplicate code | `code_hash[n] ∈ {code_hash[0..n-1]}` | `STALL_PRECHECK`, before execution, so no sandbox time is wasted |
| R2 | Cosmetic repeat | `n ≥ 1` and `error_hash[n] == error_hash[n-1]` and `SequenceMatcher(None, norm[n-1].splitlines(), norm[n].splitlines()).ratio() ≥ 0.90` | `DECIDE` |
| R3 | Oscillation (A→B→A) | `n ≥ 2` and `error_hash[n] == error_hash[n-2]` and `error_hash[n] != error_hash[n-1]` | `DECIDE` |

The fired rule is stored in `runs.stall_rule` (`R1`/`R2`/`R3`) and as the `IterationRecord.error_code` of the stopping attempt (`STALLED_DUPLICATE_CODE`, `STALLED_REPEATED_ERROR`, `STALLED_OSCILLATION`).

---

## 5. Docker Sandbox Security & Runtime Contract

### 5.1 Sandbox `Dockerfile` Blueprint (`sandbox/Dockerfile`)

```dockerfile
# syntax=docker/dockerfile:1.7
FROM python:3.12-slim-trixie@sha256:<DIGEST_RECORDED_AT_M0>

# --- cross-host identity label (value computed by `make image`, §5.1.1) ---
ARG TDAGENT_SPEC_HASH
LABEL tdagent.spec_hash=${TDAGENT_SPEC_HASH} \
      tdagent.image_version="1.0.0"

# --- deterministic, secret-free environment ---
ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0 \
    PYTHONNOUSERSITE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MPLBACKEND=Agg \
    MATPLOTLIBRC=/etc/tdharness/matplotlibrc \
    MPLCONFIGDIR=/tmp/mpl \
    HOME=/tmp \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_MAX_THREADS=1 \
    TZ=UTC

# --- NO apt layer: apt package versions drift with build date and would break reproducibility.
#     TZ=UTC needs no system zoneinfo; pandas/zoneinfo use the pip `tzdata` wheel (hash-pinned). ---

# --- pinned, hash-verified Python deps (generated by `uv export --group harness`) ---
COPY sandbox/requirements-sandbox.txt /tmp/req.txt
RUN pip install --require-hashes --no-deps -r /tmp/req.txt && rm /tmp/req.txt

# --- harness package + matplotlib defaults ---
COPY src/tdharness /opt/tdharness/tdharness
COPY sandbox/matplotlibrc /etc/tdharness/matplotlibrc
RUN python -m compileall -q /opt/tdharness \
 && echo "/opt/tdharness" > "$(python -c 'import site;print(site.getsitepackages()[0])')/tdharness.pth"

# --- remove package tooling from the runtime surface ---
RUN pip uninstall -y pip setuptools wheel || true

# --- build-time assertions, run AFTER the uninstall (image build fails if any is false) ---
RUN python -m tdharness selfcheck
#   selfcheck asserts: pandas==2.3.3, matplotlib 3.10.x, numpy 2.3.x, openpyxl 3.1.5;
#   DejaVu Sans cmap contains all of "İıŞşĞğÖöÜüÇç"; Agg backend active;
#   importlib.util.find_spec(m) is None for m in ("pip", "setuptools", "wheel").
#   (ensurepip is stdlib and is intentionally NOT asserted; it is unusable anyway:
#    no network, read-only rootfs, and outside the static import allowlist.)

# --- non-root default user (runner additionally overrides with the host uid:gid, §5.3) ---
RUN groupadd --gid 10001 sandbox && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin sandbox \
 && mkdir -p /data /work /output && chown 10001:10001 /output
USER 10001:10001
WORKDIR /tmp

ENTRYPOINT ["python", "-s", "-B", "-m", "tdharness"]
CMD ["selfcheck"]
```

`sandbox/matplotlibrc` (frozen):
```
backend            : Agg
font.family        : sans-serif
font.sans-serif    : DejaVu Sans
axes.unicode_minus : False
figure.figsize     : 6.4, 4.8
figure.dpi         : 100
savefig.dpi        : 100
savefig.bbox       : tight
savefig.pad_inches : 0.1
axes.formatter.use_locale : False
```

Image tag: `tdagent-sandbox:1.0.0`.

#### 5.1.1 Cross-host image identity (spec hash)
Local image IDs are **not** comparable across the official host, the WSL 2 hosts and CI: layer metadata and build timestamps differ even for identical inputs. Identity is therefore defined by the build inputs:
- **Spec hash algorithm** (single implementation: `tdagent.sandbox.image.compute_spec_hash()`, exposed as `uv run python -m tdagent.sandbox.image spec-hash`):
  1. Input list = `sandbox/Dockerfile`, `sandbox/requirements-sandbox.txt`, `sandbox/matplotlibrc`, plus every file returned by `git ls-files src/tdharness` (tracked files only; `__pycache__` excluded by construction).
  2. Sort by repo-relative POSIX path with `LC_ALL=C` byte ordering.
  3. For each file, emit the line `<path>\0<sha256(file bytes)>\n` (bytes as checked out; `.gitattributes` guarantees LF on every host).
  4. `spec_hash = sha256(concatenation of all lines)` as 64 hex chars.
- **Build:** `make image` runs `docker build --build-arg TDAGENT_SPEC_HASH=$(uv run python -m tdagent.sandbox.image spec-hash) -t tdagent-sandbox:1.0.0 -f sandbox/Dockerfile .`
- **Lock:** `sandbox/image.lock` contains exactly one line, the spec hash. It is updated by `make image-lock` and committed.
- **Verification:**

| Where | Assertion | Failure |
|---|---|---|
| CI unit test `test_image_lock_fresh` | `compute_spec_hash() == image.lock` (catches a harness/Dockerfile change committed without re-locking) | PR blocked |
| `check_env.sh` check 5 | image label `tdagent.spec_hash` == `image.lock` | `FAIL [DOCKER_NONROOT]` → `make image` |
| `tdagent doctor` | label == `image.lock` == recomputed hash | doctor fails |
| `SandboxRunner` before each job | label == `image.lock` (cached per process) | `INFRA_SANDBOX_FAILURE` |

- **Fingerprint:** the raw local image ID (`sha256:…`) and the spec hash are both recorded in `EnvironmentFingerprint`. Only the spec hash is compared across hosts.
- **Residual non-determinism, accepted and bounded:** the base image is digest-pinned, every pip artifact is hash-pinned, and there is no apt layer. So two images with equal spec hashes contain identical Python, library and harness bytes; they may differ only in layer timestamps.

### 5.2 Sandbox Python Packages (exact set; nothing else installed)

`pandas==2.3.3`, `numpy==2.3.*` (exact in lock), `python-dateutil`, `pytz`, `tzdata` (pandas deps, exact in lock), `matplotlib==3.10.*` (exact in lock) with its deps (`contourpy`, `cycler`, `fonttools`, `kiwisolver`, `packaging`, `pillow`, `pyparsing`), `openpyxl==3.1.5`, `et-xmlfile`, `defusedxml==0.7.1`. **Not installed:** seaborn, scipy, sklearn, pyarrow, requests, any HTTP or DB client.

### 5.3 Container Launch Controls (frozen; set in `tdagent/sandbox/limits.py`)

| Control | Value | docker-py `containers.create(...)` kwarg | Equivalent `docker run` flag | Rationale |
|---|---|---|---|---|
| Image | `tdagent-sandbox:1.0.0` (label `tdagent.spec_hash` verified against `sandbox/image.lock`, §5.1.1) | `image=` | — | Reproducibility across hosts |
| User | **Always explicit:** the invoking host user's `os.getuid():os.getgid()` (must be ≠ 0; the runner aborts if it is 0). The image's default `USER 10001` is never relied on by the runner. | `user=f"{os.getuid()}:{os.getgid()}"` | `-u "$(id -u):$(id -g)"` | Non-root on both native Docker Engine and Docker Desktop/WSL 2. Every file written to the bind-mounted `/output` is owned by the teammate's own Linux user, never `root`, so artifacts can be deleted, archived and committed without `sudo` (§5.9) |
| Network | none | `network_mode="none"` | `--network none` | No exfiltration, no package installs |
| Root FS | read-only | `read_only=True` | `--read-only` | Immutable runtime |
| `/tmp` | tmpfs | `tmpfs={"/tmp": "rw,nosuid,nodev,noexec,size=64m,mode=1777"}` | `--tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777` | Matplotlib cache and HOME; can't execute dropped binaries |
| Memory | 1 GiB, no swap | `mem_limit="1g"`, `memswap_limit="1g"`, `mem_swappiness=0` | `--memory 1g --memory-swap 1g --memory-swappiness 0` | Deterministic OOM; datasets ≤ 20 MB |
| OOM | kernel OOM kill allowed | `oom_kill_disable=False` | (default) | Detectable via `State.OOMKilled` |
| CPU | 1.0 CPU | `nano_cpus=1_000_000_000` | `--cpus 1.0` | Protects host responsiveness during GPU inference |
| PIDs | 64 | `pids_limit=64` | `--pids-limit 64` | Fork-bomb containment (BLAS threads pinned to 1) |
| Capabilities | drop all | `cap_drop=["ALL"]` | `--cap-drop ALL` | No privileged syscalls |
| Privilege escalation | blocked | `security_opt=["no-new-privileges:true"]` | `--security-opt no-new-privileges:true` | setuid binaries can't raise privileges |
| Seccomp | Docker **default** profile (never `unconfined`) | (omit; default applies) | (default) | Blocks ~44 dangerous syscalls; a custom profile adds maintenance with no thesis value |
| AppArmor | `docker-default` | (default) | (default) | Ubuntu default MAC |
| IPC | none | `ipc_mode="none"` | `--ipc none` | No shared memory with the host or other containers |
| Privileged | false | `privileged=False` | (default) | — |
| Devices | none; **no GPU** | (no `device_requests`) | (no `--gpus`) | Sandbox is CPU-only |
| ulimits | `nofile=256:256`, `fsize=67108864` (64 MiB max file), `core=0:0` | `ulimits=[Ulimit(...)]` | `--ulimit nofile=256:256 --ulimit fsize=67108864 --ulimit core=0` | Bounded file output; no core dumps |
| Init | tini | `init=True` | `--init` | Zombie reaping; clean signal handling |
| Hostname | `sandbox` | `hostname="sandbox"` | `--hostname sandbox` | No host identity leak |
| Environment | **explicit allowlist only**: `{"TDH_RUN_ID": <id>, "TDH_EXPECTS_CHART": "0"/"1"}`; image ENV supplies the rest | `environment={...}` | `--env ...` | Host env (API keys, tokens) never reaches the container |
| Logging | json-file, max 1 MB | `log_config=LogConfig(type="json-file", config={"max-size":"1m","max-file":"1"})` | `--log-opt max-size=1m --log-opt max-file=1` | Bounded log capture |
| Wall clock | exec job 30 s; profile job 60 s | host-side `container.wait(timeout=...)` then `container.kill()` | — | Authoritative timeout lives outside the container |
| Labels | `tdagent.managed=true`, `tdagent.run_id=<id>`, `tdagent.attempt=<k>` | `labels={...}` | `--label ...` | `doctor` and startup reap orphaned containers |
| Removal | always `remove(force=True)` in `finally`; no `auto_remove` (state must be read first) | — | — | No leaks |

**Rejected hardening (recorded so it isn't relitigated):** Docker daemon `userns-remap` would change bind-mount ownership semantics and require root chown on every attempt dir. Non-root user + `cap_drop ALL` + `no-new-privileges` + read-only rootfs + `network none` already covers the threat model (non-adversarial but untrusted generated code). Rootless Docker: NVIDIA/Ollama are unaffected, but rootless Docker on Ubuntu 24.04 needs AppArmor userns adjustments and slirp networking for no benefit, since the sandbox has no network anyway.

### 5.4 Volume Mount Contract

| Container path | Source on host | Mode | Contents | Job types |
|---|---|---|---|---|
| `/data/<dataset_id>.<ext>` | `benchmark/datasets/<dataset_id>/data.<ext>` (single-file bind) | `ro` | The one dataset file, ASCII filename | run, profile |
| `/work` | `runs/artifacts/<exp>/<query>/attempt_<k>/work/` | `ro` | `script.py` (UTF-8, LF) | run |
| `/output` | `runs/artifacts/<exp>/<query>/attempt_<k>/output/` (pre-created, empty) | `rw` | `summary.json`, `chart.png` (run); `profile.json` (profile) | run, profile |
| `/tmp` | tmpfs 64 MiB | `rw,noexec` | Matplotlib cache, scratch | run, profile |

Only these four mounts exist: no Docker socket, no home directory, no `/dev` beyond the defaults.

**Mount mechanics (binding):** Bind mounts are declared only with `docker.types.Mount(type="bind", source=str(path.resolve()), target=..., read_only=...)`, never with the legacy `volumes={...}` dict. With the legacy form, a missing source is silently created by the daemon as a **root-owned** directory. With `Mount`, a missing source makes the API call fail, which is classified `INFRA_SANDBOX_FAILURE`. The runner creates `work/` and `output/` itself with `Path.mkdir(mode=0o755, parents=True, exist_ok=False)` as the invoking user before `containers.create`. All `source` paths must resolve under the repo's `runs/` directory or `benchmark/datasets/`, and must not start with `/mnt/` (asserted).

### 5.5 In-Container Harness Contract (`tdharness`)

**5.5.1 Entrypoints**

| Command | Arguments | Writes |
|---|---|---|
| `python -s -B -m tdharness run --script /work/script.py --data /data/<f> --out /output` | `TDH_EXPECTS_CHART` env | `/output/summary.json`, `/output/chart.png` (if a figure exists) |
| `python -s -B -m tdharness profile --data /data/<f> --out /output` | — | `/output/profile.json` |
| `python -s -B -m tdharness selfcheck` | — | stdout; exit 0/1 (build-time only) |

**5.5.2 `run` sequence**
1. `matplotlib.use("Agg", force=True)`; capture all warnings (`warnings.catch_warnings(record=True)`, `simplefilter("always")`).
2. Install the audit hook (§5.5.3) in its **dormant** state. The hook stays registered for the process lifetime because `sys.addaudithook` is irreversible, but it enforces nothing until it is armed.
3. Keep private references to the original `Figure.savefig` (for the harness's own save in step 7). Then patch `matplotlib.pyplot.show`, `pyplot.savefig`, `Figure.savefig` and `pyplot.close` to no-ops that increment `contract_calls[name]`.
4. **Arm → run → disarm:**
   ```
   _arm()
   try:
       g = runpy.run_path("/work/script.py", run_name="__main__")
   except BaseException as e:          # incl. SystemExit/KeyboardInterrupt from user code
       record exception (type, message, user frames whose filename == "/work/script.py")
   finally:
       _disarm()
   if _audit_triggered(): exit 3       # latched; set even if the script caught the PermissionError
   ```
   Steps 5–8 (introspection, figure save, the atomic `summary.json` write with `os.replace`) run **after** `_disarm()`, so the harness's own file operations are never blocked. **On the audit path** (`_audit_triggered()` is true), the harness skips steps 5–7 but still writes `summary.json` after `_disarm()`. That file contains `exit_reason="SECURITY_AUDIT"`, the `exception` block (if any) and `audit_blocks` (the latched event list), and it is written **before** returning exit code `3`. The host can therefore always report which events were blocked.
5. If there was no exception: require `df` and `result` in the returned globals. If either is missing → exit 2 (`CONTRACT_MISSING_DF` / `CONTRACT_MISSING_RESULT`).
6. Introspect `df` and `result` (§6.2). If `result` is not JSON-serializable after conversion → exit 2 (`CONTRACT_RESULT_UNSERIALIZABLE`).
7. If figures are open: call `fig.canvas.draw()`, run text/glyph/bbox introspection (§6.4), and save the **last created** figure to `/output/chart.png` with the frozen rcParams.
8. Write `summary.json` (wire schema v1, §7.2.5) atomically (`.tmp` then rename).

**Exit codes:** `0` script OK and contract met · `1` script raised an exception · `2` contract violation · `3` audit-hook security block · `4` harness internal error. `137` means a SIGKILL by the host (timeout) or the OOM killer, disambiguated by the runner (§5.7).

**5.5.3 Runtime audit hook (`sys.addaudithook`), scoped by a closure flag**

Structure (`tdharness/audit.py`): `install()` creates a closure holding a private mutable state `_s = {"armed": False, "triggered": False, "events": []}`, registers the hook function, and returns three closures: `_arm()` (sets `armed=True`), `_disarm()` (sets `armed=False`) and `_audit_triggered()` (returns `triggered`). Properties:
- **Dormant by default:** when `armed` is false the hook returns immediately. Harness I/O (step 7–8 file writes, `os.replace`, Matplotlib cache writes outside script execution) is never blocked.
- **Latched trigger:** when armed and an event matches a blocked rule, the hook sets `triggered=True`, appends `"<event>:<arg-summary ≤120 chars>"` to `events`, then raises `PermissionError("TDH_AUDIT_BLOCK:<event>")`. `triggered` is **never reset** during the process lifetime. A script that catches the `PermissionError` still makes the harness exit 3, and `events` go to `summary.json.audit_blocks`.
- **Not reachable from user code by name:** the state lives only in the closure, and no module-level global or attribute references it. The static policy (§5.5.4) already bans `gc`, `sys`, `inspect` and `ctypes` imports and all dunder attribute access (`__closure__`, `__globals__`, …) that could reach it.
- **Arming window:** `_arm()` is called immediately before `runpy.run_path` and `_disarm()` in its `finally`. Nothing else runs while armed.

While armed, the hook blocks by raising `PermissionError("TDH_AUDIT_BLOCK:<event>")` after latching. The harness then exits 3 for:
- `subprocess.Popen`, `os.system`, `os.exec*`, `os.posix_spawn`, `os.spawn*`, `os.fork`, `os.forkpty`, `pty.spawn`
- `socket.connect`, `socket.bind`, `socket.getaddrinfo`
- `ctypes.dlopen`, `ctypes.dlsym`
- `open` with any write/append/create mode for a path outside `/output` and `/tmp`
- `os.remove`, `os.rename`, `os.rmdir`, `shutil.rmtree` targeting paths outside `/tmp`

The latched `triggered` flag is checked right after `_disarm()`. Even if the script caught the `PermissionError`, the exit code is still 3.

Required tests (`tests/harness/test_audit.py`):
- (a) a blocked `os.rename` inside the script → exit 3;
- (b) a blocked call wrapped in `try/except PermissionError: pass` → still exit 3;
- (c) a clean script → `summary.json` is written via `os.replace` and the exit code is 0;
- (d) `open("/output/x.txt","w")` inside the script is allowed while armed, and `open("/work/x","w")` is blocked.

**5.5.4 Static policy (host-side, `tdagent.codeparse.policy`, before any execution)**
- **Import allowlist (top-level module names):** `pandas`, `numpy`, `matplotlib`, `datetime`, `re`, `math`, `statistics`, `collections`, `itertools`, `functools`, `unicodedata`, `warnings`, `json`, `decimal`, `calendar`, `string`, `textwrap`, `typing`. Any other import → `POLICY_DISALLOWED_IMPORT` (the message lists the allowlist).
- **Forbidden calls/names:** `eval`, `exec`, `compile`, `__import__`, `globals`, `vars`, `breakpoint`, `input`, `getattr`/`setattr`/`delattr` with a string-literal dunder argument, any attribute access to `__class__`, `__bases__`, `__subclasses__`, `__globals__`, `__builtins__`, `__code__`, `__dict__`, `__closure__`, `__func__`, `__self__`, `__mro__`, `__loader__`, `__spec__` → `POLICY_DISALLOWED_CALL`.
- `open(...)` is allowed. Writes are stopped at runtime by the audit hook.

The S1 system prompt lists the same allowlist in every config, so a policy violation never depends on ablation.

### 5.6 Capture & Truncation Limits

| Item | Captured where | Stored limit | Sent to LLM | Truncation rule |
|---|---|---|---|---|
| stdout | `container.logs(stdout=True, stderr=False)` | 64 KiB | never (A1 and A2) | head 16 KiB + `\n…[TRUNCATED n bytes]…\n` + tail 48 KiB |
| stderr | `container.logs(stdout=False, stderr=True)` | 64 KiB | A1: last 40 lines, ≤ 2,000 chars; A2: parsed user frames only (§6.6) | same as stdout |
| Exit code / OOMKilled / timed_out | `container.wait()` + `container.reload().attrs["State"]` | full | as an error code | — |
| `summary.json` | `/output` | ≤ 2 MiB (larger → `RESOURCE_OUTPUT_LIMIT`) | never raw; only through validator messages | harness self-caps (§6.2) |
| `chart.png` | `/output` | ≤ 5 MiB, ≤ 4000×4000 px (Pillow `MAX_IMAGE_PIXELS=16_000_000`) | never (no vision) | larger → `RESOURCE_OUTPUT_LIMIT` |
| Other files in `/output` | — | ignored and deleted after the attempt | — | — |
| `/output` total | host `du` after the container exits | 16 MiB | — | exceeded → `RESOURCE_OUTPUT_LIMIT` |

### 5.7 Container Outcome Classification (`tdagent.errors.classify`)

| Observation (checked in this order) | Hard error `H` |
|---|---|
| Host timer fired and the runner killed the container | `RESOURCE_TIMEOUT` |
| `State.OOMKilled == true` | `RESOURCE_OOM` |
| Exit 137 with neither flag above | `RESOURCE_OOM` (cgroup kill), with `oom_inferred=true` noted |
| Output limits in §5.6 exceeded | `RESOURCE_OUTPUT_LIMIT` |
| Exit 3 | → terminal `SECURITY_VIOLATION` (code `SECURITY_RUNTIME_AUDIT`) |
| Exit 2 | `CONTRACT_*` code from summary.json |
| Exit 1 | `RUNTIME_*` mapped from the exception type (§7.2.6 mapping table) |
| Exit 4, missing summary.json on exit 0/1/2, invalid JSON, Docker API exception | → terminal `INFRA_ERROR` |
| Exit 0 | `None` → `VALIDATE` |

### 5.8 Host Prerequisites (verified by `scripts/check_env.sh` + `tdagent doctor`)

**Official host (native Ubuntu 24.04)**
- The host user is in the `docker` group. This is documented in the README as root-equivalent, and the machine is single-user.
- `/etc/docker/daemon.json`: `{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"},"live-restore":true}`.
- Ollama systemd override `/etc/systemd/system/ollama.service.d/override.conf` sets the env vars from ADR-009.
- `prime-select on-demand`, with no other CUDA processes during official runs (`nvidia-smi --query-compute-apps` must list only `ollama`).
- Free disk ≥ 5 GB in `runs/`.

**Dev hosts (Windows 11 → WSL 2 `Ubuntu-24.04`)**
- Docker Desktop with the WSL 2 engine and WSL integration for `Ubuntu-24.04`; `docker` CLI inside WSL talks to it through the integration socket. No `docker-ce`/`docker.io` packages inside WSL.
- Linux Ollama inside the distro (same version as the official host), with the same systemd override (WSL 2 on Windows 11 runs systemd by default for new distros; DEV_SETUP verifies `systemctl is-system-running`).
- Repo under `~/projects/` on the distro's ext4 filesystem.
- Docker Desktop's own log rotation applies; per-container `log_config` (§5.3) bounds sandbox logs identically on both host types.

### 5.9 Sandbox Portability Rules (identical behavior on native Docker Engine and Docker Desktop/WSL 2)
1. **UID/GID:** Every container (run, profile, selfcheck from `check_env.sh`) is started with explicit `--user "$(id -u):$(id -g)"` (§5.3). The image has no writable path that depends on a specific UID: `HOME=/tmp` and `MPLCONFIGDIR=/tmp/mpl` live on the tmpfs, and `/output` is a bind owned by the invoking user. After every job the runner asserts that no file under `output/` is owned by UID 0. A violation raises `INFRA_SANDBOX_FAILURE`, so the run fails loudly instead of leaving root-owned artifacts behind.
2. **Bind sources** come from `pathlib.Path(...).resolve()` of repo-relative paths and must be on the Linux filesystem (§5.4 assertion). No Windows path (`C:\…`, `/mnt/c/…`, `\\wsl$\…`) can reach the Docker API.
3. **Script bytes:** `script.py` is written with `Path.write_text(code, encoding="utf-8", newline="\n")`. The harness reads it in the same encoding, so CRLF can never enter generated code.
4. **Datasets are mounted byte-for-byte:** read-only single-file binds of git-tracked files whose checksum was verified at preflight. No copy, conversion or line-ending normalization ever happens between git and `/data`.
5. **Time zone and locale** come from the image ENV (`TZ=UTC`, `C.UTF-8`), never from the host. Benchmark queries never depend on "now" (enforced by the query spec validator in ROADMAP §8). Host `TZ`/`LANG` differences between WSL and Ubuntu cannot affect the sandbox, because the environment allowlist (§5.3) passes no host env.
6. **Resource limits are identical flags** on both engines. Dev hosts must keep `.wslconfig` memory ≥ 8 GB so the 1 GiB sandbox cap, not the WSL VM, is the binding limit. Latency measured on dev hosts is never reportable (§1.4.3).

---

## 6. Turkish Data Profiler & Silent Error Detection Pipeline

### 6.1 Pre-Execution Dataset Profiler (`tdharness.profile`, `PROFILER_VERSION = "1.0.0"`)

**6.1.1 Envelope check:** Reject the file (→ `INFRA_ERROR`) if it exceeds §1.1 limits.

**6.1.2 Encoding cascade (CSV; XLSX is skipped because it is always UTF-8 internally)**
1. If the bytes start with `EF BB BF` → `utf-8-sig`.
2. Strict `bytes.decode("utf-8")` succeeds → `utf-8`.
3. If any byte is in `0x80–0x9F` and a strict `cp1254` decode succeeds → `cp1254` (those bytes are printable only in cp1254).
4. If a strict `iso-8859-9` decode succeeds → compute the Turkish score: the fraction of non-ASCII letters that are in `ıİşŞğĞçÇöÖüÜ`. If it is ≥ 0.6 → `cp1254`. (The two encodings are identical for these letters, and pandas handles cp1254 more robustly in error messages, so cp1254 is the canonical name.) Otherwise → `iso-8859-9`.
5. Otherwise → `INFRA_ERROR` (outside the envelope).

Recorded: `encoding`, `has_bom`, `encoding_evidence` (e.g. `"utf8_strict_ok"`, `"bytes_0x80_0x9F_present"`, `"tr_score=0.93"`).

**6.1.3 Delimiter inference (CSV):** Take the first 50 non-empty decoded lines. For each candidate in `[";", "\t", "|", ","]`, count occurrences outside double-quoted segments per line. A candidate is *consistent* if its count is ≥ 1 and identical in ≥ 90% of the lines. Choose the consistent candidate with the highest per-line count. Ties break in the listed order (`;` first, because Turkish decimals use `,`). If none is consistent → `","` with `delimiter_confidence="low"`.

**6.1.4 Header and footer detection**
- Header row = the first row among the first 10 in which ≥ 50% of cells are non-empty and non-numeric strings. Rows above it are `preamble_rows` (common in Turkish public exports: title, date, source lines).
- Footer rows = the trailing ≤ 5 rows whose first non-empty cell matches `(?i)^(genel\s+)?toplam|^kaynak|^not\s*:|^açıklama|^\*`, using Turkish casefold (§6.1.6). They are recorded with their kind (`TOTAL_ROW`, `NOTE_ROW`).
- `n_rows_effective = n_rows_raw − preamble − footer − fully_empty_rows`.

**6.1.5 Null tokens:** Cells exactly matching (after strip) `{"", "-", "--", "—", ".", "..", "NA", "N/A", "n/a", "null", "NULL", "None", "nan", "NaN", "#YOK", "#N/A", "#DEĞER!", "#BÖL/0!", "bilinmiyor", "Bilinmiyor", "belirtilmemiş", "Belirtilmemiş"}`. The tokens found per column are recorded. (`Yok`, `Var`, `Evet` and `Hayır` are **not** null tokens; they indicate `BOOLEAN_TR`.)

**6.1.6 Turkish text utilities (shared with prompts and checks):**
`tr_lower(s) = s.replace("I","ı").replace("İ","i").lower()`, `tr_upper(s) = s.replace("i","İ").replace("ı","I").upper()`.
`has_turkish_i = any(c in s for c in "Iıİi")` combined with the presence of any `ıİ` in the column's values.

**6.1.7 Column-kind classification** (first matching rule wins; evaluated on non-null, stripped values; currency tokens `₺`, `TL`, `TRY`, `%` and NBSP/space thousands groups are removed before the numeric regexes are applied)

| Order | Kind | Rule |
|---|---|---|
| 1 | `EMPTY` | 0 non-null values |
| 2 | `BOOLEAN_TR` | ≤ 3 distinct values, all ⊂ `{Evet, Hayır, Var, Yok, E, H, Doğru, Yanlış}` (Turkish casefold) |
| 3 | `POSTAL_CODE` | All values match `^\d{5}$`, ints in `01000–81999`, and (name matches `(?i)posta` or `leading_zero_ratio > 0`) |
| 4 | `IDENTIFIER` | All values match `^\d+$` and (`leading_zero_ratio > 0` or name matches `(?i)(^\|[_\s])(id\|kod\|kodu\|no\|numara\|numarası\|plaka\|tc\|vkn\|tel\|telefon)($\|[_\s])` or (constant length ≥ 5 and `n_unique/n ≥ 0.9`)) |
| 5 | `YEAR` | All values match `^\d{4}$` within `1900–2100` (name `yıl\|yil\|sene\|year` raises confidence to 1.0, otherwise 0.8) |
| 6 | `DATE_DMY` | ≥ 95% match `^\d{1,2}[./-]\d{1,2}[./-]\d{4}( \d{1,2}:\d{2}(:\d{2})?)?$`, and either (any first part > 12) or (no second part > 12 → `date_ambiguous=true`, DMY assumed as the Turkish default) |
| 7 | `DATE_MDY` | Same regex and any second part > 12 and no first part > 12 |
| 8 | `DATE_ISO` | ≥ 95% match `^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$` |
| 9 | `DATE_TR_MONTH` | ≥ 95% contain a Turkish month token `(ocak\|şubat\|mart\|nisan\|mayıs\|haziran\|temmuz\|ağustos\|eylül\|ekim\|kasım\|aralık\|oca\|şub\|mar\|nis\|may\|haz\|tem\|ağu\|eyl\|eki\|kas\|ara)` after `tr_lower` |
| 10 | `TR_NUMERIC` | ≥ 95% numeric-parseable and the TR evidence rule (below) holds |
| 11 | `EN_NUMERIC` | ≥ 95% numeric-parseable and the EN evidence rule holds |
| 12 | `PLAIN_INTEGER` | All match `^[+-]?\d+$` (counts, quantities) |
| 13 | `CATEGORICAL_TEXT` | `n_unique ≤ max(50, 0.05·n)` |
| 14 | `FREE_TEXT` | otherwise |

**Numeric evidence**, per value:
- Unambiguous TR: matches `^[+-]?\d{1,3}(\.\d{3})+,\d+$`, `^[+-]?\d{1,3}(\.\d{3}){2,}$`, or `^[+-]?\d+,\d{1,2}$|^[+-]?\d+,\d{4,}$`.
- Unambiguous EN: matches `^[+-]?\d{1,3}(,\d{3})+\.\d+$`, `^[+-]?\d{1,3}(,\d{3}){2,}$`, or `^[+-]?\d+\.\d{1,2}$|^[+-]?\d+\.\d{4,}$`.
- Ambiguous: `^[+-]?\d{1,3}[.,]\d{3}$` (e.g. `1.234`, `1,234`).

Decision: TR if unambiguous-TR count > unambiguous-EN count. EN if the reverse. If both are 0 and ambiguous values exist → `TR_NUMERIC` with `numeric_ambiguous=true`, `kind_confidence=0.6`. Otherwise confidence = majority share.

**Reference parse** (the ground for the silent checks; computed with the decided convention):
- Numeric kinds: parsed `float` per row. Stats: `count`, `min`, `max`, `median`, `sum`, and `first_50` (row-aligned list, `null` for nulls).
- Date kinds: parsed per row with an explicit `format=` (`%d.%m.%Y` etc.; for Turkish month names, a token→month map). Stats: `min_iso`, `max_iso`, `nat_count`, `first_50_iso`.
- `IDENTIFIER`/`POSTAL_CODE`: kept as strings. `first_50` raw strings.

**`read_hint`** (a ready-to-use loader line the model may copy), e.g.:
`pd.read_csv("/data/ds03.csv", sep=";", encoding="cp1254", decimal=",", thousands=".", skiprows=2, skipfooter=1, engine="python", dtype={"Posta Kodu": str}, na_values=["-", "#YOK"], keep_default_na=True)`
For XLSX: `pd.read_excel("/data/ds11.xlsx", sheet_name=0, header=1, dtype={"İl Kodu": str})`, plus per-column conversion lines for text-stored TR numbers.

**Naive-read trap probe:** The profiler also runs `pd.read_csv(path)` with all defaults inside `try`. It records `naive_ncols` and `naive_error` (e.g. `UnicodeDecodeError`). These go to telemetry only, never into prompts, and serve as a descriptive statistic of each dataset's trap density in the thesis.

**6.1.8 Prompt rendering of the profile (S3, ≤ 3,600 chars, English keys, raw Turkish samples)**
```
### DATASET PROFILE (auto-detected; trust these settings)
file: /data/ds03.csv | format: CSV | encoding: cp1254 | delimiter: ";" | header_row: 2 (skip 2 preamble rows)
footer: 1 row (TOTAL_ROW: "Genel Toplam") -> exclude it from df
rows: 1,284 effective | columns: 7
LOAD WITH: pd.read_csv("/data/ds03.csv", sep=";", encoding="cp1254", decimal=",", thousands=".", skiprows=2, skipfooter=1, engine="python", dtype={"Posta Kodu": str}, na_values=["-"])
COLUMNS:
- "İl" | CATEGORICAL_TEXT | 81 unique | samples: "İstanbul","Iğdır","Şanlıurfa" | Turkish I/İ present -> use tr_lower()
- "Tarih" | DATE_DMY (format %d.%m.%Y) | ambiguous day/month: no
- "Tutar (TL)" | TR_NUMERIC "1.234,56" | nulls as "-": 12
- "Posta Kodu" | POSTAL_CODE | keep as string (leading zeros)
- "Yıl" | YEAR | integer, do not treat as a measure
RULES: Turkish lowercase = s.replace("I","ı").replace("İ","i").lower(); never use .str.lower() for matching Turkish text.
```

### 6.2 Post-Execution Capture (written by the harness into `summary.json`)

| Block | Content | Caps |
|---|---|---|
| `df_summary` | `n_rows`, `n_cols`, column names (in order), per column: `dtype` string, `null_count`, `n_unique` (capped at 10,000 scan), and for numeric `min/max/median/sum` (float, `inf` flagged), `inf_count`; for datetime `min_iso/max_iso/nat_count`; for object/string: top 20 values with counts and `has_replacement_char`; `first_50` row-aligned values for **every column whose name matches a profile column** | Strings ≤ 80 chars; total block ≤ 600 KB |
| `df_row_order_preserved` | `true` if `df.index` equals `RangeIndex(n)` | — |
| `result_payload` | `kind` (`scalar`/`series`/`dataframe`/`none`), `dtype(s)`, `shape`, `value` (scalar) or `records` (≤ 1,000 rows, floats full precision, NaN→`null`, `inf`→`"inf"`), `nan_count`, `inf_count`, `is_empty` | ≤ 400 KB |
| `figures` | per figure: `n_axes`, per axis: `title`, `xlabel`, `ylabel`, `n_lines`, `n_patches`, `n_collections`, `n_images`, `xtick_labels[]`, `ytick_labels[]`, `legend_texts[]`, `text_bboxes[]` (display coords), `figure_bbox`; plus `all_texts[]` with `font_path` and `missing_glyphs[]` | ≤ 200 KB |
| `warnings` | `category`, `message[:300]`, `filename`, `lineno` (≤ 50 entries) | — |
| `contract_calls` | counts of patched `show`/`savefig`/`close` calls | — |
| `exception` | `type`, `message[:1000]`, `user_frames[]: {lineno, source_line}` (≤ 10) | — |

### 6.3 Silent **Data** Checks (`tdagent.validators.data_checks`)

Column matching between `df` and the profile uses exact names after `strip()`. `referenced(col)` is true if the column name appears as a string literal anywhere in the generated code's AST.

| Code | Severity | Exact trigger | Fixed hint (A2 feedback) |
|---|---|---|---|
| `SILENT_DATA_SINGLE_COLUMN` | ERROR | `df.n_cols == 1` and `profile.n_cols > 1` | `File was read with the wrong delimiter. Use sep="{delimiter}".` |
| `SILENT_DATA_HEADER_MISMATCH` | ERROR | < 50% of profile column names present in `df` columns (and not the case above) | `Header not parsed correctly. Header is on row {header_row}; use skiprows={preamble_rows}.` |
| `SILENT_DATA_MOJIBAKE` | ERROR | Any column name, or ≥ 2 distinct top values in any text column, contains U+FFFD or a marker from {`Ä±`,`Ä°`,`ÅŸ`,`Åž`,`ÄŸ`,`Äž`,`Ã¼`,`Ãœ`,`Ã¶`,`Ã–`,`Ã§`,`Ã‡`,`ý`,`þ`,`ð`,`Ý`,`Þ`,`Ð`} | `Text is garbled (wrong encoding). Use encoding="{encoding}".` |
| `SILENT_DATA_ROW_LOSS` | ERROR | `df.n_rows < 0.98 × profile.n_rows_effective` | `df has {obs} rows but the file has {exp} data rows. Do not drop rows while loading; keep df complete and filter only into result.` |
| `SILENT_DATA_TOTAL_ROW_INCLUDED` | ERROR | Profile has a `TOTAL_ROW` footer and a `df` text column contains that footer label (e.g. `Genel Toplam`) | `The file ends with a total row "{label}". Exclude it (skipfooter={n}) or aggregates are doubled.` |
| `SILENT_DATA_NUMERIC_AS_TEXT` | ERROR if `referenced(col)`, else WARNING | Profile kind ∈ {TR_NUMERIC, EN_NUMERIC} with `kind_confidence ≥ 0.9`, and `df[col]` dtype is `object`/`string` | `Column "{col}" holds numbers in {fmt} format but is text. Use decimal="{d}", thousands="{t}".` |
| `SILENT_DATA_SCALE_MISMATCH` | ERROR | Numeric `df[col]` vs reference: let `r = median_obs / median_ref` (ref ≠ 0). Fires if `abs(log10(abs(r))) ≥ 0.9` and `abs(log10(abs(r)) − round(log10(abs(r)))) ≤ 0.05`, **or** (row order preserved and ≥ 50% of `first_50` non-null pairs have ratio ≈ 10^k, k ≠ 0, within 1%) | `Column "{col}" is off by a factor of {10^k}: observed median {obs}, expected ≈ {exp}. Turkish format "1.234,56" needs decimal=",", thousands=".".` |
| `SILENT_DATA_NAN_SPIKE` | ERROR if `referenced(col)`, else WARNING | `null_rate_obs − null_rate_ref > 0.10` for a profiled column | `Column "{col}" became {pct}% empty after loading (file: {ref_pct}%). Values were coerced to NaN; parse the {fmt} format explicitly.` |
| `SILENT_DATA_INF_VALUES` | ERROR | `result_payload.inf_count > 0` | `result contains infinite values (division by zero). Guard denominators.` |
| `SILENT_DATE_NAT_SPIKE` | ERROR | Date-kind column with `nat_rate_obs − nat_rate_ref > 0.05` | `Column "{col}" lost {n} dates. Parse with format="{fmt}" (Turkish day-first).` |
| `SILENT_DATE_DAY_MONTH_SWAP` | ERROR | Date-kind column, row order preserved, and ≥ 1 of the `first_50` pairs has `obs.month == ref.day and obs.day == ref.month and ref.day ≠ ref.month`, **or** `obs.max > ref.max` by > 31 days | `Dates in "{col}" were read month-first. Use format="%d.%m.%Y" or dayfirst=True.` |
| `SILENT_DATE_LEFT_AS_TEXT` | ERROR if `referenced(col)`, else WARNING | Date-kind column with `df` dtype `object` | `Column "{col}" is text, not datetime. Convert with pd.to_datetime(df["{col}"], format="{fmt}").` |
| `SILENT_ID_LEADING_ZERO_LOST` | ERROR if `referenced(col)`, else WARNING | Profile kind ∈ {IDENTIFIER, POSTAL_CODE} with `leading_zero_ratio > 0` and `df[col]` dtype numeric | `"{col}" is a code with leading zeros (e.g. "{sample}"). Read it as string: dtype={{"{col}": str}}.` |
| `SILENT_TEXT_CASEFOLD_RISK` | WARNING; **escalates to ERROR** when `SILENT_RESULT_EMPTY` also fires | The code calls `.lower()`, `.upper()`, `.casefold()`, `.str.lower()`, `.str.upper()`, `.str.casefold()` or `str.contains(..., case=False)`, and a referenced text column has `has_turkish_i=true` | `Python lower()/upper() is wrong for Turkish I/İ/ı/i. Use s.replace("I","ı").replace("İ","i").lower().` |
| `SILENT_RESULT_EMPTY` | ERROR | `result_payload.kind == "none"`, or `is_empty`, or a scalar that is NaN | `result is empty. A filter matched nothing; check Turkish characters, casing and whitespace in the filter values. Existing values: {top5}.` |
| `SILENT_RESULT_ZERO` | WARNING | Scalar result equal to 0 | `result is 0; verify the filter matched rows.` |
| `SILENT_DATA_CATEGORY_VARIANTS` | WARNING | A referenced text column has ≥ 2 top values equal under `strip()` + `tr_lower()` | `"{col}" has variants differing only by spaces/case ({a} / {b}). Normalize before grouping.` |

**False-positive guards:**
- No check fires on `YEAR`, `IDENTIFIER` or `POSTAL_CODE` columns except `SILENT_ID_LEADING_ZERO_LOST`.
- No numeric scale check runs on columns with `numeric_ambiguous=true` unless `kind_confidence ≥ 0.9`.
- Unreferenced columns produce only WARNINGs (except the structural checks: single column, header, mojibake, row loss, total row).

### 6.4 Silent **Chart** Checks (`tdagent.validators.chart_checks`; only when `expects_chart=true`)

| Code | Severity | Exact trigger | Fixed hint |
|---|---|---|---|
| `SILENT_CHART_MISSING` | ERROR | No open figure at the end of the script, or `chart.png` missing or 0 bytes | `No chart was produced. Create one Matplotlib figure; do not call savefig/show/close.` |
| `SILENT_CHART_NO_DATA` | ERROR | Every axis has `n_lines + n_patches + n_collections + n_images == 0` | `The chart has no plotted data.` |
| `SILENT_CHART_BLANK` | ERROR | Pillow grayscale `stddev < 3.0`, **or** the share of pixels differing by > 16 from the modal pixel is < 0.5% | `The chart image is blank or nearly uniform.` |
| `SILENT_CHART_BAD_GEOMETRY` | ERROR | Width or height outside `[400, 4000]` px, or aspect `w/h` outside `[0.4, 3.0]` | `Chart size {w}x{h} is invalid; use the default figsize.` |
| `SILENT_CHART_MISSING_GLYPH` | ERROR | Any `all_texts[].missing_glyphs` non-empty, **or** a captured warning matches `Glyph \d+ .*missing from` | `Characters {chars} cannot be rendered. Do not change the font family; keep DejaVu Sans.` |
| `SILENT_CHART_NO_TITLE` | ERROR | No axis has a non-empty title and there is no `suptitle` | `Add a Turkish title (ax.set_title).` |
| `SILENT_CHART_NO_AXIS_LABELS` | WARNING | A non-pie axis with an empty xlabel and ylabel | `Add Turkish axis labels.` |
| `SILENT_CHART_TICK_OVERLAP` | WARNING | For any axis, > 10% of adjacent visible tick-label pairs have an intersection area > 10% of the smaller bbox | `Tick labels overlap; rotate them (rotation=45, ha="right") or reduce the categories.` |
| `SILENT_CHART_TOO_MANY_CATEGORIES` | WARNING | > 40 tick labels on a categorical axis | `Too many categories ({n}); show the top 20.` |
| `SILENT_CHART_ENGLISH_LABELS` | WARNING | A title or axis-label token (`tr_lower`) ∈ {count, total, sum, average, mean, month, year, date, sales, value, amount, number, distribution, by, of, per} | `Chart labels must be Turkish.` |

Layout is enforced by the harness (`bbox_inches="tight"`), so text clipping is prevented by construction instead of detected.

### 6.5 Gating Policy
- **Blocking** (fed back and preventing `SUCCESS`): hard errors in every config with retries; ERROR-severity silent issues **only if `silent_gate=true`**.
- **WARNING**s never block. They are appended (max 3) to feedback only when an attempt already failed for a blocking reason and `feedback_style=STRUCTURED`.
- Order of blocking issues in feedback: structural (single column, header, mojibake, row loss, total row) → type/scale → dates → result → chart. Max 4 blocking issues are rendered; the rest are counted (`+{n} more`).

### 6.6 Exact Feedback Payload Formats

**STRUCTURED** (A2), template `prompts/templates/feedback_structured.j2`; ≤ 2,400 chars:
```
### EXECUTION FEEDBACK (attempt {k} of {K} failed)
OUTCOME: {HARD_ERROR|SILENT_ERROR}
PRIMARY: {ErrorTaxonomy code}
{% if hard %}EXCEPTION: {exc_type}: {exc_message ≤ 300 chars}
AT: script.py line {lineno}: `{source_line ≤ 160 chars}`
USER FRAMES (innermost last):
{≤ 6 lines "line {n}: {source}"}
HINT: {fixed hint for the code from §7.2.6, or "-"}
{% else %}BLOCKING ISSUES ({n}):
- [{code}] column={col|-} artifact={chart.png|-}
  observed: {observed ≤ 160}
  expected: {expected ≤ 160}
  fix: {hint ≤ 240}
{% endif %}{% if warnings %}WARNINGS (non-blocking, max 3):
- [{code}] {hint ≤ 160}
{% endif %}INSTRUCTION: Rewrite the COMPLETE script. It must assign `df` (full cleaned dataset) and `result`. Return exactly one ```python block and nothing else.
```

**RAW_TRACEBACK** (A1), template `feedback_raw.j2`; ≤ 2,400 chars:
```
### EXECUTION FEEDBACK (attempt {k} of {K} failed)
{last 40 lines of stderr, ≤ 2,000 chars; for FORMAT/SYNTAX/POLICY/CONTRACT/RESOURCE codes: the one-line message from §7.2.6}
INSTRUCTION: Rewrite the COMPLETE script. It must assign `df` (full cleaned dataset) and `result`. Return exactly one ```python block and nothing else.
```

A1 never receives silent issues, hints or profile content. The only difference between A1 and A2 feedback is the information channel under study.

**Stored JSON form** (`attempt_<k>/feedback.json`, also the source the templates render from):
```json
{
  "schema_version": 1,
  "attempt_index": 1,
  "max_attempts": 4,
  "outcome": "SILENT_ERROR",
  "primary_code": "SILENT_DATA_SCALE_MISMATCH",
  "hard_error": null,
  "blocking_issues": [
    {"code": "SILENT_DATA_SCALE_MISMATCH", "severity": "ERROR", "column": "Tutar (TL)",
     "artifact": null, "observed": "median=1.23456", "expected": "median≈1234.56",
     "message_for_llm": "Column \"Tutar (TL)\" is off by a factor of 0.001 ..."}
  ],
  "warnings": [],
  "history": ["RUNTIME_KEY_ERROR"],
  "rendered_style": "STRUCTURED",
  "rendered_chars": 812
}
```

### 6.7 Vision Audit
Excluded (ADR-005, W1). No trigger, no rubric, no code path.

---

## 7. Repository Structure & Core Data Contracts

### 7.1 Repository Tree

```
tr-data-agent/
├── README.md                               # Ubuntu 24.04 setup, doctor, quickstart, docker-group warning
├── pyproject.toml                          # Host project, dependency groups (main, harness, dev), ruff/mypy/pytest config, uv required-version
├── uv.lock                                 # Exact resolved host dependencies (source of truth)
├── .python-version                         # Exact CPython 3.12.x patch (= sandbox image patch)
├── Makefile                                # check-env | setup | lint | typecheck | test | image | image-lock | checksums | doctor | slice | exp-dev | exp-test | grade | report | demo
├── .gitattributes                          # §7.5.1: LF for text, binary for datasets/images (byte-exact)
├── .env.example                            # Committed template: OLLAMA_BASE_URL, TDAGENT_HOST_ROLE, TDAGENT_RUNS_DIR
├── .pre-commit-config.yaml                 # ruff, ruff-format, mypy, check-added-large-files(5MB), mixed-line-ending(--fix=no), verify-checksums
├── .gitignore                              # .env, runs/, .venv/, __pycache__/, *.sqlite, reports/_build/
├── .github/
│   ├── workflows/ci.yml                    # check_env --no-llm, lint, mypy, unit + replay tests, sandbox image build + isolation tests
│   └── pull_request_template.md            # Review checklist incl. "P11 comments complete" and DoD evidence
├── scripts/
│   └── check_env.sh                        # Phase 0 gate (§1.4.5): fail-fast environment preflight, `--no-llm` flag
├── docs/
│   ├── ARCHITECTURE.md                     # This file (frozen v1.1)
│   ├── ROADMAP.md                          # Sections 8–10
│   ├── DEV_SETUP.md                        # Onboarding for the official host and WSL 2 dev hosts (§1.4.5 content)
│   ├── env-attestations/                   # <github-handle>.txt: check_env output per teammate (§1.4.6)
│   ├── handoffs/                           # M<n>.md handoff notes (ROADMAP §9.2)
│   ├── tuning_log.md                       # Dev-split tuning rounds (ROADMAP M9)
│   ├── grade_audit.md                      # Manual grading audit (ROADMAP M11)
│   ├── DEMO_SCRIPT.md                      # Frozen live-demo script (ROADMAP M12)
│   ├── MUST_GATE.md                        # MUST-1..14 evidence + sign-offs (ROADMAP M13)
│   ├── drafts/                             # Non-code drafts (query texts, thesis chapters); never imported by code
│   └── adr/                                # Superseding ADRs only (ADR-016+)
├── configs/
│   ├── freeze.lock                         # Written at Benchmark Freeze: tag SHA, spec_hash, model digests, benchmark hashes (ROADMAP M9)
│   ├── ablations/
│   │   ├── A0_baseline.yaml                # max_retries=0, no profile, RAW feedback, gate off
│   │   ├── A1_traceback.yaml               # max_retries=3, no profile, RAW feedback, gate off
│   │   ├── A2_full.yaml                    # max_retries=3, profile on, STRUCTURED feedback, gate on
│   │   ├── A2P_profile_only.yaml           # SHOULD S2: profile on, STRUCTURED, gate off
│   │   └── A2V_validators_only.yaml        # SHOULD S2: profile off, STRUCTURED, gate on
│   ├── ollama/
│   │   ├── Modelfile.tdagent-qwen35-4b     # FROM qwen3.5:4b-q4_K_M + PARAMETER num_ctx 8192
│   │   ├── model.lock                      # Recorded at M1: base + served model digests, Ollama version
│   │   ├── probe.yaml                      # Frozen doctor probe prompt + expected assertions (ADR-009)
│   │   └── ollama-override.conf            # systemd env for Ollama (ADR-009)
│   └── docker/daemon.json                  # Reference daemon config (§5.8)
├── sandbox/
│   ├── Dockerfile                          # §5.1
│   ├── matplotlibrc                        # Frozen rcParams
│   ├── requirements-sandbox.txt            # Hash-pinned, generated by `uv export --group harness --no-dev`
│   └── image.lock                          # Expected tdagent.spec_hash label (§5.1.1), one line
├── src/
│   ├── tdharness/                          # IN-SANDBOX ONLY: stdlib + pandas/numpy/matplotlib/openpyxl
│   │   ├── __init__.py                     # Version constants (HARNESS_VERSION, WIRE_SCHEMA_VERSION=1)
│   │   ├── __main__.py                     # Dispatch: run | profile | selfcheck
│   │   ├── run_script.py                   # §5.5.2 run sequence and exit codes
│   │   ├── audit.py                        # §5.5.3 audit hook: install() → (_arm, _disarm, _audit_triggered) closures
│   │   ├── patches.py                      # No-op show/savefig/close + call counters
│   │   ├── introspect_df.py                # df_summary and result_payload builders with caps
│   │   ├── introspect_fig.py               # Figure save, artist counts, text bboxes, glyph coverage
│   │   ├── selfcheck.py                    # Build-time version/font/backend assertions
│   │   ├── wire.py                         # TypedDicts for summary.json/profile.json (no pydantic in sandbox)
│   │   └── profile/
│   │       ├── __init__.py                 # profile(path) -> dict orchestration, PROFILER_VERSION
│   │       ├── envelope.py                 # Size/shape limits
│   │       ├── encoding.py                 # §6.1.2 cascade
│   │       ├── delimiter.py                # §6.1.3
│   │       ├── layout.py                   # Header/preamble/footer/empty-row detection (§6.1.4)
│   │       ├── nulls.py                    # Null-token detection (§6.1.5)
│   │       ├── turkish.py                  # tr_lower/tr_upper, month map, mojibake markers, regex constants
│   │       ├── columns.py                  # Column-kind rules (§6.1.7)
│   │       ├── reference.py                # Reference parse stats + first_50
│   │       └── read_hint.py                # Loader line generation
│   └── tdagent/
│       ├── __init__.py                     # Package version
│       ├── config.py                       # YAML → RunConfig, canonical JSON hash
│       ├── settings.py                     # EnvSettings from .env (§7.2.9); the ONLY reader of host-specific values
│       ├── doctor.py                       # Preflight checks (§4.2 step 1, §5.8)
│       ├── cli.py                          # Typer app: doctor, profile, run, benchmark {validate,build-expected,verify-references}, experiment, grade, report
│       ├── schemas/
│       │   ├── __init__.py                 # Re-exports
│       │   ├── enums.py                    # TerminalStatus, ErrorTaxonomy, Severity, ColumnKind, FeedbackStyle, …
│       │   ├── run_config.py               # RunConfig (§7.2.1)
│       │   ├── profile.py                  # DatasetProfile, ColumnProfile, ReferenceStats (§7.2.2)
│       │   ├── execution.py                # ExecutionResult and wire mirrors (§7.2.4–7.2.5)
│       │   ├── validation.py               # ValidationIssue, FeedbackPayload
│       │   ├── records.py                  # IterationRecord, RunRecord, EnvironmentFingerprint
│       │   ├── benchmark.py                # DatasetSpec, QuerySpec, GroundTruth (ROADMAP §8)
│       │   └── summary.py                  # ExperimentSummary
│       ├── llm/
│       │   ├── client.py                   # OpenAI-compatible call, transport retries, usage/latency capture
│       │   └── replay.py                   # Replay client from recorded JSONL (tests/CI, demo replay)
│       ├── prompts/
│       │   ├── builder.py                  # Section assembly + budgets (§4.4), template hash
│       │   └── templates/
│       │       ├── system.j2               # S1
│       │       ├── task.j2                 # S2
│       │       ├── profile.j2              # S3 (§6.1.8)
│       │       ├── feedback_structured.j2  # §6.6 STRUCTURED
│       │       └── feedback_raw.j2         # §6.6 RAW_TRACEBACK
│       ├── codeparse/
│       │   ├── extract.py                  # ADR-004 extraction
│       │   ├── policy.py                   # §5.5.4 AST allowlist/denylist
│       │   └── normalize.py                # normalize_code, code_hash, unified diff, similarity
│       ├── sandbox/
│       │   ├── limits.py                   # §5.3 constants (single source)
│       │   ├── runner.py                   # create/start/wait/kill/collect/remove; SandboxJob → ExecutionResult
│       │   └── image.py                    # image.lock verification, orphan reaping
│       ├── profiling/
│       │   └── service.py                  # Cache lookup, profile job, JSON → DatasetProfile, S3 rendering inputs
│       ├── errors/
│       │   ├── classify.py                 # §5.7 + exception→code mapping (§7.2.6)
│       │   └── signature.py                # normalize_msg, error_hash (§4.7)
│       ├── validators/
│       │   ├── registry.py                 # Ordered check list, severity policy (§6.5)
│       │   ├── data_checks.py              # §6.3
│       │   ├── chart_checks.py             # §6.4 (introspection-based)
│       │   ├── pixels.py                   # Pillow pixel/geometry stats
│       │   └── feedback.py                 # FeedbackPayload construction + ordering/caps
│       ├── orchestrator/
│       │   ├── states.py                   # State enum + transition table constant (§4.5)
│       │   ├── decide.py                   # Pure decide() (§4.6)
│       │   ├── stall.py                    # R1–R3 (§4.7)
│       │   └── run.py                      # run_query(config, query, on_attempt) driver
│       ├── telemetry/
│       │   ├── schema.sql                  # DDL (§7.3)
│       │   ├── db.py                       # Connection (WAL, FK on), inserts, resume queries
│       │   ├── artifacts.py                # Attempt directory layout + atomic writes
│       │   ├── fingerprint.py              # EnvironmentFingerprint capture
│       │   └── gpu.py                      # NVML sampling (VRAM, temp, graphics clock) active only while an LLM request is in flight
│       └── eval/
│           ├── benchmark.py                # Load/validate datasets + queries + splits, SHA-256 freeze check
│           ├── experiment.py               # Sequential, resumable batch over a split for one config
│           ├── grader.py                   # Ground-truth assertions (ROADMAP §8)
│           ├── metrics.py                  # Metric formulas (ROADMAP §8)
│           └── report.py                   # Tables/figures → reports/
├── ui/
│   ├── app.py                              # Streamlit: dataset/query/config pickers, live attempt timeline, replay mode
│   └── components.py                       # Render helpers: diff view, issue list, profile card, chart panel
├── benchmark/
│   ├── checksums.sha256                    # §7.5.2: sha256sum manifest of every dataset + test fixture dataset (repo-root-relative paths)
│   ├── splits.yaml                         # dev: 2 datasets/20 queries; test: 10 datasets/100 queries; records sha256 of checksums.sha256
│   ├── datasets/
│   │   └── <dataset_id>/                   # ds01..ds12
│   │       ├── data.csv | data.xlsx        # Raw file exactly as obtained/generated (never cleaned)
│   │       ├── dataset.yaml                # DatasetSpec: id, category, source URL, license, sha256, notes
│   │       └── SOURCE.md                   # Provenance and download date (real-world sets)
│   ├── queries/
│   │   └── <dataset_id>.yaml               # 10 QuerySpecs with ground truth (ROADMAP §8.4)
│   ├── references/
│   │   └── <query_id>.py                   # Human-written reference solution, executed in the sandbox to build expected answers
│   ├── expected/
│   │   └── <query_id>.json                 # Generated expected answers + chart expectations (committed, hashed in splits.yaml)
│   └── generators/
│       ├── fault_injection.py              # Seeded generator for the 2 synthetic silent-error datasets
│       └── fp_controls.py                  # Seeded generator for the 2 false-positive control datasets
├── tests/
│   ├── unit/                               # Pure-function tests: extract, policy, normalize, decide, stall, config, feedback, checks
│   │   ├── test_layering.py                # Enforces §4.1 import direction
│   │   ├── test_portability.py             # Enforces §1.4.4 and §7.6 (no hardcoded endpoints, encoding=, pathlib, no os.name branches)
│   │   ├── test_settings.py                # EnvSettings validation incl. loopback rules (P6-exempt)
│   │   ├── test_doctor.py                  # Reportability guard, thinking-suppression assertion (P6-exempt)
│   │   └── test_image_lock.py              # compute_spec_hash() == sandbox/image.lock
│   ├── harness/                            # tdharness tests on the host with identical pins (profiler, introspection)
│   ├── sandbox/
│   │   └── test_isolation.py               # Network blocked, rootfs RO, /data RO, pids, memory OOM, timeout kill, audit hook
│   ├── integration/
│   │   ├── test_run_query_replay.py        # End-to-end state machine with ReplayLLM + real sandbox (vertical slice)
│   │   └── test_ablation_matrix_replay.py  # A0/A1/A2 × fixture scenarios → expected terminal statuses
│   ├── ui/
│   │   └── test_app_smoke.py               # Streamlit AppTest headless smoke test with ReplayLLM
│   └── fixtures/
│       ├── datasets/                       # Tiny Turkish trap files (cp1254, ;, 1.234,56, DD.MM.YYYY, footer total)
│       ├── llm_replays/                    # Recorded model responses (JSONL) per scenario
│       └── scripts/                        # Known-good/known-bad scripts for checks
├── runs/                                   # GITIGNORED: telemetry.sqlite + artifacts/ (archived to thesis release)
└── reports/                                # Generated tables/figures; final versions committed under reports/final/
```

### 7.2 Core Data Contracts (pydantic v2; `model_config = ConfigDict(strict=True, frozen=True, extra="forbid")` unless noted)

#### 7.2.1 `RunConfig`

| Field | Type | Constraint | A0 | A1 | A2 |
|---|---|---|---|---|---|
| `config_name` | `str` | `^[A-Z][A-Z0-9_]{1,31}$` | `A0_BASELINE` | `A1_TRACEBACK` | `A2_FULL` |
| `config_version` | `int` | ≥ 1 | 1 | 1 | 1 |
| `model_id` | `Literal["tdagent-qwen35-4b:v1"]` | — | ✓ | ✓ | ✓ |
| `base_model_tag` | `Literal["qwen3.5:4b-q4_K_M"]` | — | ✓ | ✓ | ✓ |
| `base_model_digest` | `str` | 64 hex. **Value recorded at M1 immediately after `ollama pull`** (from `/api/tags`) into `configs/ollama/model.lock`; the YAML references it as `${model.lock:base}` and the loader resolves it. `doctor` asserts equality with the live server. | ✓ | ✓ | ✓ |
| `served_model_digest` | `str` | 64 hex; digest of `tdagent-qwen35-4b:v1` recorded after `ollama create`, same mechanism | ✓ | ✓ | ✓ |
| `num_ctx_expected` | `int` | `== 8192` (verified by doctor, not sent) | ✓ | ✓ | ✓ |
| `temperature` | `float` | `== 0.0` for official runs | 0.0 | 0.0 | 0.0 |
| `top_p` | `float` | `== 1.0` | 1.0 | 1.0 | 1.0 |
| `seed` | `int` | ≥ 0 | 42 | 42 | 42 |
| `max_output_tokens` | `int` | 256–2048 | 1536 | 1536 | 1536 |
| `reasoning_effort` | `Literal["none"]` | — | ✓ | ✓ | ✓ |
| `llm_request_timeout_s` | `int` | 30–600 | 180 | 180 | 180 |
| `llm_transport_retries` | `int` | 0–5 | 3 | 3 | 3 |
| `max_retries` | `int` | 0–5 | **0** | **3** | **3** |
| `inject_profile` | `bool` | — | false | false | **true** |
| `feedback_style` | `Literal["RAW_TRACEBACK","STRUCTURED"]` | — | RAW_TRACEBACK (unused) | RAW_TRACEBACK | **STRUCTURED** |
| `silent_gate` | `bool` | — | false | false | **true** |
| `shadow_validators` | `Literal[True]` | always true (ADR-014) | true | true | true |
| `stall_detection` | `bool` | — | true (inert) | true | true |
| `exec_timeout_s` | `int` | 5–120 | 30 | 30 | 30 |
| `profile_timeout_s` | `int` | 10–300 | 60 | 60 | 60 |
| `run_budget_s` | `int` | 60–1800 | 480 | 480 | 480 |
| `sandbox_mem_mb` | `int` | 256–4096 | 1024 | 1024 | 1024 |
| `sandbox_cpus` | `float` | 0.5–4.0 | 1.0 | 1.0 | 1.0 |
| `sandbox_pids` | `int` | 16–512 | 64 | 64 | 64 |
| `prompt_template_version` | `str` | semver | `1.0.0` | `1.0.0` | `1.0.0` |
| `stall_similarity_threshold` | `float` | 0.5–1.0 | 0.90 | 0.90 | 0.90 |

`RunConfig` holds **no** endpoint, host or path values (v1.1 removed `llm_base_url`). The experiment definition is host-independent. The endpoint comes from `EnvSettings` (§7.2.9) and is recorded in `EnvironmentFingerprint`.

Model validator: the allowed `(max_retries>0, inject_profile, feedback_style, silent_gate)` tuples are exactly `{(F, F, RAW, F) [A0], (T, F, RAW, F) [A1], (T, T, STRUCTURED, T) [A2], (T, T, STRUCTURED, F) [A2P], (T, F, STRUCTURED, T) [A2V]}`. Anything else raises. `config_hash = sha256(canonical_json(model_dump(mode="json")))`.

#### 7.2.2 `DatasetProfile`

| Field | Type | Constraint |
|---|---|---|
| `profile_schema_version` | `int` | `== 1` |
| `profiler_version` | `str` | semver |
| `dataset_id` | `str` | `^(ds\|fx)\d{2}$`. `ds` = benchmark datasets; `fx` = test fixtures under `tests/fixtures/datasets/`. `tdagent benchmark validate` accepts only `ds` IDs in `splits.yaml` (dev/test). |
| `sha256` | `str` | 64 hex |
| `file_format` | `Literal["CSV","XLSX"]` | — |
| `size_bytes` | `int` | ≤ 20,971,520 |
| `encoding` | `Literal["utf-8","utf-8-sig","cp1254","iso-8859-9"] \| None` | None for XLSX |
| `encoding_evidence` | `list[str]` | ≤ 5 |
| `has_bom` | `bool` | — |
| `delimiter` | `Literal[";", ",", "\t", "\|"] \| None` | None for XLSX |
| `delimiter_confidence` | `Literal["high","low"] \| None` | — |
| `sheet_name` | `str \| None` | XLSX only |
| `header_row_index` | `int` | 0–9 |
| `preamble_rows` | `int` | 0–9 |
| `footer_rows` | `list[FooterRow]` | ≤ 5; `FooterRow{label: str, kind: Literal["TOTAL_ROW","NOTE_ROW"]}` |
| `n_rows_raw` | `int` | ≤ 200,000 |
| `n_rows_effective` | `int` | ≤ `n_rows_raw` |
| `n_cols` | `int` | 1–60 |
| `columns` | `list[ColumnProfile]` | `len == n_cols` |
| `read_hint` | `str` | ≤ 400 chars |
| `naive_ncols` | `int \| None` | telemetry only |
| `naive_error` | `str \| None` | ≤ 200 chars; telemetry only |
| `created_at` | `datetime` (UTC) | — |

`ColumnProfile`

| Field | Type | Constraint |
|---|---|---|
| `name` | `str` | stripped header text |
| `position` | `int` | 0-based |
| `kind` | `ColumnKind` | enum of the 14 kinds in §6.1.7 |
| `kind_confidence` | `float` | 0–1 |
| `numeric_format` | `Literal["TR","EN"] \| None` | numeric kinds |
| `numeric_ambiguous` | `bool` | — |
| `date_format` | `str \| None` | strptime format, e.g. `%d.%m.%Y` |
| `date_ambiguous` | `bool` | — |
| `null_count` | `int` | ≥ 0 |
| `null_tokens_found` | `list[str]` | ≤ 10 |
| `n_unique` | `int` | ≥ 0 |
| `leading_zero_ratio` | `float` | 0–1 |
| `has_turkish_i` | `bool` | — |
| `samples` | `list[str]` | ≤ 5, each ≤ 40 chars |
| `reference` | `ReferenceStats \| None` | numeric/date/identifier kinds |

`ReferenceStats`: `count: int`, `min: float|None`, `max: float|None`, `median: float|None`, `sum: float|None`, `min_iso: str|None`, `max_iso: str|None`, `nat_count: int|None`, `first_50: list[float|str|None]` (len ≤ 50).

#### 7.2.3 `IterationRecord`

| Field | Type | Constraint |
|---|---|---|
| `run_id` | `str` | FK `runs.run_id` |
| `attempt_index` | `int` | 0 ≤ k < `1+max_retries` |
| `started_at` / `ended_at` | `datetime` (UTC) | — |
| `prompt_tokens` | `int` | from `usage.prompt_tokens` |
| `output_tokens` | `int` | from `usage.completion_tokens` |
| `context_overflow` | `bool` | `prompt_tokens + max_output_tokens > 8192` |
| `finish_reason` | `Literal["stop","length","other"]` | — |
| `thinking_leak` | `bool` | true if the response had `<think>` tags or a non-empty `reasoning`/`reasoning_content` field despite `reasoning_effort="none"` (ADR-009) |
| `transport_retries_used` | `int` | 0–3 |
| `llm_latency_ms` | `int` | wall time incl. transport retries |
| `sandbox_latency_ms` | `int \| None` | None if not executed |
| `validation_latency_ms` | `int \| None` | — |
| `vram_peak_mb` | `int \| None` | NVML sample max |
| `prompt_path` / `response_path` | `str` | relative artifact paths |
| `generated_code` | `str \| None` | ≤ 20,000 chars; None if `FORMAT_NO_CODE_BLOCK` |
| `code_hash` | `str \| None` | 16 hex (§4.7) |
| `diff_vs_prev` | `str \| None` | unified diff of normalized code vs attempt k-1; None for k=0 |
| `diff_lines_changed` | `int \| None` | added + removed lines |
| `similarity_vs_prev` | `float \| None` | SequenceMatcher ratio |
| `hard_error_code` | `ErrorTaxonomy \| None` | non-SILENT codes only |
| `error_code` | `ErrorTaxonomy \| None` | primary code driving this attempt's outcome (hard, first blocking silent, or STALLED_*) |
| `error_hash` | `str \| None` | 16 hex |
| `blocking_issue_count` | `int` | ≥ 0 |
| `shadow_error_count` | `int` | ERROR-severity silent issues found, whether gated or not |
| `warning_count` | `int` | ≥ 0 |
| `outcome` | `Literal["ACCEPTED","FAILED_HARD","FAILED_SILENT","STOPPED"]` | — |
| `feedback_path` | `str \| None` | feedback.json for the next attempt |

#### 7.2.4 `ExecutionResult` (host-side, built by `sandbox.runner` + `errors.classify`)

| Field | Type | Constraint |
|---|---|---|
| `job_type` | `Literal["run","profile"]` | — |
| `exit_code` | `int \| None` | None if killed before exit |
| `status` | `Literal["OK","SCRIPT_EXCEPTION","CONTRACT_VIOLATION","SECURITY_AUDIT","TIMEOUT","OOM","OUTPUT_LIMIT","HARNESS_ERROR"]` | — |
| `timed_out` | `bool` | — |
| `oom_killed` | `bool` | — |
| `oom_inferred` | `bool` | — |
| `wall_ms` | `int` | create→removed |
| `stdout_tail` / `stderr_tail` | `str` | ≤ 64 KiB each (§5.6) |
| `stdout_truncated` / `stderr_truncated` | `bool` | — |
| `summary` | `HarnessSummary \| None` | parsed `summary.json` (§7.2.5) |
| `chart_path` | `str \| None` | relative path |
| `chart_bytes` | `int \| None` | ≤ 5 MiB |
| `hard_error_code` | `ErrorTaxonomy \| None` | from §5.7 |
| `container_id` | `str` | 12 hex |

#### 7.2.5 `HarnessSummary` (wire format `summary.json`, schema v1; parsed strictly with size caps)
`wire_schema_version: Literal[1]`, `harness_version: str`, `exit_reason: str`, `exception: ExceptionInfo|None {type, message, user_frames: list[{lineno:int, source_line:str}]}`, `df_summary: DfSummary|None`, `df_row_order_preserved: bool|None`, `result_payload: ResultPayload|None`, `figures: list[FigureInfo]` (≤ 5), `warnings: list[WarningInfo]` (≤ 50), `contract_calls: dict[str,int]`, `audit_blocks: list[str]`. Field-level content as in §6.2.

#### 7.2.6 `ErrorTaxonomy` (strict flat `StrEnum`; the category is derived from the prefix and never stored separately)

| Category (prefix) | Members |
|---|---|
| Format `FORMAT_` | `FORMAT_NO_CODE_BLOCK` |
| Syntax `SYNTAX_` | `SYNTAX_ERROR` |
| Policy (security, static) `POLICY_` | `POLICY_DISALLOWED_IMPORT`, `POLICY_DISALLOWED_CALL` |
| Runtime `RUNTIME_` | `RUNTIME_FILE_NOT_FOUND`, `RUNTIME_UNICODE_DECODE`, `RUNTIME_PARSER_ERROR` (pandas `ParserError`, `EmptyDataError`), `RUNTIME_KEY_ERROR`, `RUNTIME_VALUE_ERROR`, `RUNTIME_TYPE_ERROR`, `RUNTIME_ATTRIBUTE_ERROR`, `RUNTIME_NAME_ERROR`, `RUNTIME_INDEX_ERROR`, `RUNTIME_DATE_PARSE` (`dateutil.ParserError`, `OutOfBoundsDatetime`, `ValueError` whose message contains `time data`/`doesn't match format`), `RUNTIME_ZERO_DIVISION`, `RUNTIME_IMPORT_ERROR`, `RUNTIME_PERMISSION` (audit-unrelated `PermissionError`), `RUNTIME_OTHER` |
| Contract `CONTRACT_` | `CONTRACT_MISSING_DF`, `CONTRACT_MISSING_RESULT`, `CONTRACT_RESULT_UNSERIALIZABLE` |
| Resource `RESOURCE_` | `RESOURCE_TIMEOUT`, `RESOURCE_OOM`, `RESOURCE_OUTPUT_LIMIT` |
| Silent data `SILENT_DATA_`/`SILENT_DATE_`/`SILENT_ID_`/`SILENT_TEXT_`/`SILENT_RESULT_` | `SILENT_DATA_SINGLE_COLUMN`, `SILENT_DATA_HEADER_MISMATCH`, `SILENT_DATA_MOJIBAKE`, `SILENT_DATA_ROW_LOSS`, `SILENT_DATA_TOTAL_ROW_INCLUDED`, `SILENT_DATA_NUMERIC_AS_TEXT`, `SILENT_DATA_SCALE_MISMATCH`, `SILENT_DATA_NAN_SPIKE`, `SILENT_DATA_INF_VALUES`, `SILENT_DATA_CATEGORY_VARIANTS`, `SILENT_DATE_NAT_SPIKE`, `SILENT_DATE_DAY_MONTH_SWAP`, `SILENT_DATE_LEFT_AS_TEXT`, `SILENT_ID_LEADING_ZERO_LOST`, `SILENT_TEXT_CASEFOLD_RISK`, `SILENT_RESULT_EMPTY`, `SILENT_RESULT_ZERO` |
| Silent chart `SILENT_CHART_` | `SILENT_CHART_MISSING`, `SILENT_CHART_NO_DATA`, `SILENT_CHART_BLANK`, `SILENT_CHART_BAD_GEOMETRY`, `SILENT_CHART_MISSING_GLYPH`, `SILENT_CHART_NO_TITLE`, `SILENT_CHART_NO_AXIS_LABELS`, `SILENT_CHART_TICK_OVERLAP`, `SILENT_CHART_TOO_MANY_CATEGORIES`, `SILENT_CHART_ENGLISH_LABELS` |
| Security (runtime) `SECURITY_` | `SECURITY_RUNTIME_AUDIT` |
| Stalled `STALLED_` | `STALLED_DUPLICATE_CODE`, `STALLED_REPEATED_ERROR`, `STALLED_OSCILLATION` |
| Infrastructure `INFRA_` | `INFRA_LLM_UNAVAILABLE`, `INFRA_LLM_HTTP_4XX`, `INFRA_SANDBOX_FAILURE`, `INFRA_PROFILE_FAILURE`, `INFRA_RUN_BUDGET_EXCEEDED` |

Each member has exactly one fixed one-line `llm_message` and one `hint` (used per §6.6) in `schemas/enums.py`. Example: `RUNTIME_UNICODE_DECODE` → message "The file is not UTF-8." / hint "Use encoding=\"{encoding}\" from the profile.". In A1 the hint is suppressed.

`TerminalStatus` (`StrEnum`): `SUCCESS`, `MAX_RETRIES_EXHAUSTED`, `STALLED_LOOP`, `TIMEOUT`, `OOM_KILLED`, `SECURITY_VIOLATION`, `API_ERROR`, `INFRA_ERROR`.

#### 7.2.7 `ValidationIssue`

| Field | Type | Constraint |
|---|---|---|
| `code` | `ErrorTaxonomy` | must start with `SILENT_` |
| `severity` | `Literal["WARNING","ERROR"]` | after escalation rules (§6.3) |
| `blocking` | `bool` | `severity == "ERROR" and config.silent_gate` |
| `column` | `str \| None` | profile column name |
| `artifact` | `Literal["chart.png"] \| None` | — |
| `observed` | `str` | ≤ 160 chars |
| `expected` | `str` | ≤ 160 chars |
| `message_for_llm` | `str` | ≤ 240 chars, rendered from the fixed hint |
| `check_version` | `str` | semver of the validators package |

#### 7.2.8 `ExperimentSummary`

| Field | Type | Notes |
|---|---|---|
| `experiment_id` | `str` | `E-YYYYMMDD-HHMMSS-<config_hash[:8]>` |
| `config_name` / `config_hash` | `str` | — |
| `split` | `Literal["dev","test"]` | — |
| `benchmark_sha256` | `str` | hash of `splits.yaml` manifest |
| `fingerprint` | `EnvironmentFingerprint` | git SHA, dirty flag (must be false), **`sandbox_spec_hash`** (compared across hosts) + `sandbox_local_image_id` (informational), Ollama version, base + served model digests, Docker context name + resolved endpoint, NVIDIA driver, Docker version, Python patch, profiler/harness/validator/prompt versions, **`host_role`** (`official`/`dev`), **`is_wsl`** (bool), **`docker_variant`** (`engine`/`desktop`), **`ollama_base_url`**, **`checksums_sha256`** (hash of `benchmark/checksums.sha256`) |
| `n_queries` / `n_valid_runs` / `n_infra_errors` | `int` | infra errors excluded from denominators |
| `status_counts` | `dict[TerminalStatus, int]` | — |
| `pass_at_1` | `float` | formula in ROADMAP §8 |
| `recovery_rate_at_k` | `dict[int, float]` | k ∈ {1,2,3} |
| `overall_success_rate` | `float` | graded-correct share |
| `silent_error_incidence` | `float` | share of **all** exec-OK attempts (every attempt index, not only final) with ≥ 1 shadow ERROR (= ROADMAP §8.3 SEI) |
| `silent_error_detection_rate` | `float` | — |
| `false_positive_rate` | `float` | — |
| `mean_iterations_to_success` | `float \| None` | — |
| `stall_rate` | `float` | — |
| `tokens_prompt_total` / `tokens_output_total` / `tokens_per_query_mean` | `int`/`int`/`float` | — |
| `gpu_seconds_total` | `float` | Σ LLM latency |
| `latency_median_ms` | `{llm:int, sandbox:int, validation:int, run_total:int}` | — |
| `per_category` | `dict[str, MetricBlock]` | by dataset category and query difficulty |
| `started_at` / `finished_at` | `datetime` | — |

#### 7.2.9 `EnvSettings` (`tdagent/settings.py`; `pydantic_settings.BaseSettings`, `env_file=".env"` resolved relative to the repo root, `env_file_encoding="utf-8"`, `extra="forbid"`)

| Field | Env var | Type | Constraint |
|---|---|---|---|
| `ollama_base_url` | `OLLAMA_BASE_URL` | `AnyHttpUrl` | **Required, no default.** Server root without `/v1` and without a trailing slash. The client appends `/v1`; `doctor` uses `/api/version`, `/api/tags` and `/api/ps` on it. Official host: the reportability guard (§1.4.3) also requires the host part to be a loopback address. |
| `host_role` | `TDAGENT_HOST_ROLE` | `Literal["official","dev"]` | Required. Cross-checked against WSL/Docker Desktop detection (§1.4.3). |
| `runs_dir` | `TDAGENT_RUNS_DIR` | `Path` | Default `runs`; resolved relative to the repo root; must not start with `/mnt/`. |

Missing `.env` or a missing required field → `tdagent` exits 2 with `FIX: cp .env.example .env (DEV_SETUP §6)`.

`.env.example` (committed, exact):
```
# Copy to .env (git-ignored). Never commit .env.
# Ollama server root (no /v1). Official host and WSL dev hosts both run Ollama locally.
OLLAMA_BASE_URL=http://127.0.0.1:11434
# official = native Ubuntu benchmark host; dev = Windows 11 WSL 2 teammates
TDAGENT_HOST_ROLE=dev
TDAGENT_RUNS_DIR=runs
```

### 7.3 Database Layout (`src/tdagent/telemetry/schema.sql`; SQLite, `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`)

| Table | Primary key | Foreign keys | Columns (type) |
|---|---|---|---|
| `experiments` | `experiment_id TEXT` | — | `config_name TEXT`, `config_hash TEXT`, `config_json TEXT`, `split TEXT CHECK(split IN ('dev','test','demo'))`, `purpose TEXT NOT NULL DEFAULT 'main' CHECK(purpose IN ('main','tuning','determinism','demo'))` (main metrics include only `purpose='main'`; S1 uses `split='test', purpose='determinism'`; M9 rounds use `purpose='tuning'`), `is_demo INTEGER CHECK(is_demo IN (0,1))`, `host_role TEXT CHECK(host_role IN ('official','dev'))`, `is_wsl INTEGER CHECK(is_wsl IN (0,1))`, `docker_variant TEXT CHECK(docker_variant IN ('engine','desktop'))`, `benchmark_sha256 TEXT`, `fingerprint_json TEXT`, `started_at TEXT`, `finished_at TEXT NULL`, `status TEXT CHECK(status IN ('RUNNING','COMPLETE','ABORTED'))` |
| `datasets` | `dataset_id TEXT` | — | `category TEXT CHECK(category IN ('REAL','FAULT','CONTROL'))`, `split TEXT`, `file_format TEXT`, `sha256 TEXT UNIQUE`, `rel_path TEXT`, `spec_json TEXT` |
| `dataset_profiles` | `(sha256 TEXT, profiler_version TEXT)` | `sha256 → datasets.sha256` | `profile_json TEXT`, `created_at TEXT`, `artifact_dir TEXT` |
| `queries` | `query_id TEXT` (`ds03_q07`) | `dataset_id → datasets` | `split TEXT`, `difficulty TEXT CHECK(IN ('easy','medium','viz'))`, `expects_chart INTEGER`, `text_tr TEXT`, `spec_json TEXT`, `spec_sha256 TEXT` |
| `runs` | `run_id TEXT` (`<experiment_id>:<query_id>`) | `experiment_id → experiments`, `query_id → queries` | `terminal_status TEXT`, `stall_rule TEXT NULL`, `attempts_used INTEGER`, `final_attempt_index INTEGER NULL`, `final_code_hash TEXT NULL`, `first_attempt_accepted INTEGER`, `tokens_prompt INTEGER`, `tokens_output INTEGER`, `llm_ms INTEGER`, `sandbox_ms INTEGER`, `validation_ms INTEGER`, `wall_ms INTEGER`, `vram_peak_mb INTEGER NULL`, `gpu_temp_max_c INTEGER NULL`, `gpu_clock_inflight_median_mhz INTEGER NULL`, `gpu_clock_inflight_p10_mhz INTEGER NULL` (both from NVML samples taken only while an LLM request is in flight, first 500 ms of each call discarded; ROADMAP §8.2 V6), `started_at TEXT`, `ended_at TEXT NULL`; `UNIQUE(experiment_id, query_id)` |
| `iterations` | `(run_id TEXT, attempt_index INTEGER)` | `run_id → runs ON DELETE CASCADE` | all `IterationRecord` scalar fields; `generated_code TEXT`, `diff_vs_prev TEXT` |
| `validation_issues` | `issue_id INTEGER PRIMARY KEY AUTOINCREMENT` | `(run_id, attempt_index) → iterations` | `code TEXT`, `severity TEXT`, `blocking INTEGER`, `column_name TEXT NULL`, `artifact TEXT NULL`, `observed TEXT`, `expected TEXT`, `message_for_llm TEXT`, `check_version TEXT` |
| `executions` | `(run_id TEXT, attempt_index INTEGER)` | `→ iterations` | `exit_code INTEGER NULL`, `status TEXT`, `timed_out INTEGER`, `oom_killed INTEGER`, `oom_inferred INTEGER`, `wall_ms INTEGER`, `stdout_truncated INTEGER`, `stderr_truncated INTEGER`, `chart_bytes INTEGER NULL`, `container_id TEXT` |
| `grades` | `(run_id TEXT, attempt_index INTEGER, grader_version TEXT)`. **Every attempt with execution status `OK` is graded**, not only the final one, because Pass@1 and the validator detection/FP metrics need per-attempt truth. | `(run_id, attempt_index) → iterations` | `correct INTEGER CHECK(IN (0,1))`, `answer_correct INTEGER`, `chart_correct INTEGER NULL`, `failure_reason TEXT NULL` (e.g. `SHAPE_MISMATCH`, `VALUE_MISMATCH`, `CHART_CATEGORY_COUNT`), `details_json TEXT`, `graded_at TEXT` |

Indexes: `runs(experiment_id, terminal_status)`, `iterations(error_code)`, `validation_issues(code, severity)`, `queries(dataset_id, split)`.

### 7.4 Artifact Store Layout (filesystem; paths relative to `runs/artifacts/`)

```
<experiment_id>/
├── config.yaml                       # Exact RunConfig as loaded
├── fingerprint.json                  # EnvironmentFingerprint
└── <query_id>/
    └── attempt_<k>/
        ├── prompt.json               # Exact messages sent (system + user) + params
        ├── response.json             # Raw API response incl. usage + finish_reason
        ├── work/script.py            # Extracted code (mounted ro at /work)
        ├── script.normalized.py      # normalize_code output (hash input)
        ├── diff.patch                # Unified diff vs attempt k-1 (normalized)
        ├── output/summary.json       # Harness summary (mounted rw at /output)
        ├── output/chart.png          # Saved figure (chart queries)
        ├── stdout.txt / stderr.txt   # Truncated per §5.6
        ├── validation.json           # All ValidationIssues (shadow + gated)
        └── feedback.json             # Payload for attempt k+1 (§6.6), if any
profiles/<dataset_sha256>/<profiler_version>/profile.json
```

All writes are atomic (`.tmp` then `os.replace`). Artifacts are append-only: `tdagent experiment --resume` never overwrites a completed `attempt_<k>`. At thesis submission, `runs/` is archived as a versioned release asset (`tar.zst`) together with the SHA-256 of `telemetry.sqlite`.

### 7.5 Repo & Dataset Protection

**7.5.1 `.gitattributes` (repo root, committed in the first commit, exact content)**
```
# Default: normalize text to LF in the repo and in every working tree (overrides any core.autocrlf)
*               text=auto eol=lf

# Source, config, scripts, docs: always LF
*.py            text eol=lf
*.pyi           text eol=lf
*.sh            text eol=lf
*.j2            text eol=lf
*.md            text eol=lf
*.yaml          text eol=lf
*.yml           text eol=lf
*.toml          text eol=lf
*.json          text eol=lf
*.sql           text eol=lf
*.txt           text eol=lf
*.cfg           text eol=lf
*.lock          text eol=lf
*.sha256        text eol=lf
.env.example    text eol=lf
.gitattributes  text eol=lf
.gitignore      text eol=lf
Dockerfile      text eol=lf
Makefile        text eol=lf
matplotlibrc    text eol=lf
Modelfile.*     text eol=lf

# Raw data and binary artifacts: byte-exact, never normalized, never diffed or merged
*.csv           binary
*.tsv           binary
*.xlsx          binary
*.xls           binary
*.png           binary
*.jpg           binary
*.pdf           binary
*.ttf           binary
*.sqlite        binary
*.zst           binary
```
Why `*.csv` is `binary`: raw Turkish exports legitimately contain CRLF line endings, `cp1254`/`iso-8859-9` bytes and UTF-8 BOMs, and the fault-injection datasets contain deliberately crafted bytes. Any normalization would silently change the experiment's inputs. `binary` (= `-text -diff -merge`) guarantees Git stores and checks out the exact bytes on every OS and with any `autocrlf` setting.

**7.5.2 Dataset checksum manifest (`benchmark/checksums.sha256`)**
- **Format:** GNU `sha256sum` output, one line per file, paths relative to the repo root, sorted with `LC_ALL=C`. Example line: `3f2a…e91c  benchmark/datasets/ds03/data.csv`.
- **Coverage:** every `benchmark/datasets/*/data.{csv,xlsx}` and every file in `tests/fixtures/datasets/`.
- **Generation:** only through `make checksums`:
  `find benchmark/datasets tests/fixtures/datasets -type f \( -name '*.csv' -o -name '*.xlsx' \) -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > benchmark/checksums.sha256`
- **Verification points (all must pass; any failure is fatal):**

| Where | How | Failure behavior |
|---|---|---|
| `scripts/check_env.sh` check 7 | `sha256sum --check --strict --quiet benchmark/checksums.sha256` | `FAIL [DATASET_CHECKSUMS]` + fix message |
| pre-commit (local hook `verify-checksums`) | same command | Commit blocked |
| CI | same command, plus a completeness check: the set of covered files equals the set found by the `find` above | PR blocked |
| `tdagent.eval.benchmark` loader | recomputes SHA-256 in Python and compares it to both the manifest and `dataset.yaml: sha256`; the set of listed files must equal the files on disk | `BenchmarkIntegrityError`; experiment refuses to start |
| `tdagent doctor` / `EnvironmentFingerprint` | stores `sha256(checksums.sha256)` | Official reports show the manifest hash |
| `benchmark/splits.yaml` | records `checksums_sha256` | Freeze check fails if the manifest changed |

- **Change rule:** Datasets are never opened in Excel, LibreOffice, Notepad or any GUI editor, since re-saving changes encoding, delimiter and line endings. Inspection uses `tdagent profile <dataset_id>`, `xxd`, `head -c`, or pandas in a REPL. A real change (re-downloaded source, regenerated synthetic set) requires: updating `SOURCE.md`, `make checksums`, and a PR labeled `dataset-change` with 2 approvals. After Benchmark Freeze, dataset changes are forbidden.
- **Synthetic generators** (`benchmark/generators/*.py`) produce bytes deterministically: a fixed seed, text built in memory, then `Path.write_bytes(text.encode(<target_encoding>))` with explicit line terminators. Re-running a generator must reproduce the manifest hash exactly (CI test).

**7.5.3 Environment-specific files:** `.env` is git-ignored. `.env.example` is committed (§7.2.9). `docs/env-attestations/*.txt` are committed (§1.4.6). `runs/` is git-ignored.

### 7.6 Portability Rules for Host Code

These apply to `src/`, `ui/`, `tests/`, `benchmark/generators/` and `scripts/`. LLM-generated scripts are exempt: they are the object under study and are governed only by §5.5.

| # | Rule | Enforcement |
|---|---|---|
| P1 | All filesystem paths are `pathlib.Path`. No `os.path.*`, no string concatenation or f-string building of paths. The repo root comes from one helper, `tdagent.settings.repo_root()`. | ruff `PTH` rules; `test_portability.py` bans the `os.path` attribute |
| P2 | Every **text-mode** `open()`, `Path.open()`, `Path.read_text()` and `Path.write_text()` passes `encoding="utf-8"`. Writes also pass `newline="\n"` where the API accepts it. | ruff `PLW1514`; `test_portability.py` AST check (also covers `read_text`/`write_text`) |
| P3 | Dataset bytes are read **only** in binary mode, `Path.open("rb")` or `Path.read_bytes()`, inside `tdharness.profile.encoding`. Decoding happens only there, with `errors="strict"`. Every pandas reader call in the profiler and harness passes an explicit `encoding=` (CSV) or `engine="openpyxl"` (XLSX). | `tests/harness` unit tests + AST check restricted to `tdharness/profile/` |
| P4 | JSON is written with `json.dumps(..., ensure_ascii=False)` and UTF-8 encoding. SQLite text is UTF-8. Timestamps are UTC ISO-8601 with a `Z` suffix and never local time. | Unit tests on `telemetry` |
| P5 | No platform branching: `os.name`, `sys.platform`, `platform.system()` and `platform.release()` are banned except in `tdagent/doctor.py` (WSL/Docker variant detection for §1.4.3). | `test_portability.py` |
| P6 | No hardcoded endpoints or sockets: string literals containing `localhost`, `127.0.0.1`, `0.0.0.0`, `:11434` or `docker.sock` are banned. The Docker client is created with `docker.from_env()`, which in docker 7.2.0 honors `DOCKER_HOST` or else the active CLI context, matching the `docker` CLI on both engines. **Exempt files (exact list, no globbing):** `.env.example`, `docs/**`, `tests/unit/test_portability.py` (holds the banned patterns), `tests/unit/test_settings.py` (loopback-validation cases for `EnvSettings`), `tests/unit/test_doctor.py` (reportability-guard cases). | `test_portability.py` |
| P7 | Subprocesses use argument lists with `shell=False`. The allowed call sites and executables are, exhaustively: `git` from `tdagent/telemetry/fingerprint.py` (`rev-parse`, `status --porcelain`) and from `tdagent/sandbox/image.py` (`ls-files src/tdharness` for the spec hash, §5.1.1); and `bash scripts/check_env.sh` from `tdagent/doctor.py`. | `test_portability.py` scans for `subprocess` calls and asserts module + executable pairs |
| P8 | Shell scripts start with `#!/usr/bin/env bash` and `set -euo pipefail`, use LF line endings (`.gitattributes`), have their executable bit committed (`git update-index --chmod=+x`), and pass `shellcheck`. | CI: `shellcheck scripts/*.sh` (preinstalled on `ubuntu-24.04` runners) |
| P9 | The CLI and UI entrypoints call `sys.stdout.reconfigure(encoding="utf-8")` and `sys.stderr.reconfigure(encoding="utf-8")` at startup, so Turkish output is correct whatever the terminal locale. | Unit test on `cli` startup |
| P10 | Sandbox containers always run with explicit `-u "$(id -u):$(id -g)"` and `Mount(type="bind")` sources that already exist (§5.3, §5.4, §5.9). | `tests/sandbox/test_isolation.py::test_output_not_root_owned` and `::test_missing_bind_source_fails` |
| P11 | **Line-level commenting standard.** Every code file under `src/`, `ui/`, `scripts/`, `benchmark/generators/`, `benchmark/references/` and `tests/` carries concise English comments explaining what each line or logical statement does. The comment goes **inline** (`  # …`) when the line plus comment fits ruff's line length; otherwise it goes on its own line **directly above** the statement, so lines never wrap awkwardly. A multi-line statement (call with many arguments, comprehension, chained expression) gets one comment above it describing the whole statement. Blank lines and lines containing only closing brackets get no comment. Comments say *what and why*, never restate syntax (`# increment i` is rejected). Shell scripts use `#` comments under the same rule. **Exempt:** LLM-generated scripts (`runs/**/work/script.py`), generated files (`uv.lock`, `requirements-sandbox.txt`, `checksums.sha256`, `expected/*.json`), and Jinja templates (which carry a header comment block instead). | **Mandatory PR-review rule** (not a regex check): the reviewer must tick "P11 comments complete" in the PR template (`.github/pull_request_template.md`), and a PR without the tick is not merged |

---

**End of Part 1 (ARCHITECTURE.md v1.1, Sections 0–7).** Part 2 (ROADMAP.md, Sections 8–10: evaluation harness and metric formulas, ground-truth spec, the linear critical-path roadmap with handoffs and binary DoDs, risks and fallbacks) will be generated after confirmation. It must implement the Phase 0 binding inputs in §1.4.5–§1.4.6: `docs/DEV_SETUP.md`, the `scripts/check_env.sh` gate with attestations, and the three cross-OS risk rows.
