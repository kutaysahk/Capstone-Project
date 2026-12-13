# TR-DABench agent and sandbox

Turns a Turkish question about a data file (CSV or Excel) into pandas code
with a local LLM, runs that code in a hardened Docker sandbox, and records
everything (prompt, reply, code, evidence, tokens, timings) so that
self-correction behaviour can be studied.

**In this folder (owner: Kutay):** LLM gateway, agent, Docker sandbox
(image, harness, executor), trace store, CLI.
**Not in this folder:** the correction loop, the critic and the data
profiler. They plug in through the interfaces in
[`docs/interfaces.md`](docs/interfaces.md): the loop calls
`Agent.generate(..., feedback=..., previous_code=...)`, the critic reads the
`ExecutionResult` evidence package, and the profiler's Context Card is passed
as `card=` / `--card`.

## Layout

```
configs/default.yaml          every switch for a run: sandbox, llm, agent, trace, datasets
docker/Dockerfile             the sandbox image
docker/requirements.lock      library versions inside the image
docker/executor_harness.py    runs inside the container; writes the evidence
src/trdabench/llm/            LLM gateway (Ollama over HTTP)
src/trdabench/agent/          prompts, Context Card rendering, code extraction, Agent
src/trdabench/sandbox/        executor (host side) + evidence package model
src/trdabench/trace/          SQLite trace store + annotation export/import
src/trdabench/tasks.py        task files (.jsonl, or the data team's questions.csv)
src/trdabench/session.py      wires config + LLM + sandbox + trace for one run
src/trdabench/cli.py          `trdabench run | batch | export-annotations | import-annotations | build-image | doctor`
docs/interfaces.md            public APIs, evidence package, recommended card schema
examples/                     small Turkish trap CSVs + example questions
tests/unit/                   no Docker, no Ollama needed
tests/docker/                 sandbox security tests (Docker Desktop + image)
tests/integration/            end-to-end with Ollama + Docker (TRDABENCH_LIVE=1)
```

## Setup on Windows (PowerShell, starting in `CAPSTONE-SWE`)

Needs: Python 3.10+, Docker Desktop ("Engine running"), Ollama with the model.
The venv lives in `agent\.venv` (git-ignored). Install once:

```powershell
cd agent
py -3.10 -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -e ".[dev]"
cd ..
ollama pull qwen2.5-coder:7b
trdabench build-image
trdabench doctor
```

After that, with the venv active, every `trdabench` command works **from any
folder**: the config, the image build context (`agent\docker`) and the default
output folder (`agent\runs`) are found from the installed package, not from the
current folder. In a new PowerShell window, activate the venv again first
(`agent\.venv\Scripts\Activate.ps1` from `CAPSTONE-SWE`).

`build-image` builds `agent\docker` with the tag from the config
(`--tag` to override, `--no-cache` to rebuild every layer). `doctor` checks
Python, the Docker SDK, Docker, the image tag, Ollama and the model, and prints
the fix for anything that fails.

## Use

Path rules: paths you type (`--file`, `--tasks`, `--out`, `--card`) are relative
to the current folder, as usual; a missing file is reported with the absolute
path that was tried. Paths inside a config file are relative to that config
file's folder. Outputs default to `agent\runs\` (`trace.sqlite`,
`artifacts\`, `results.jsonl`, `annotation\`). The examples below are run from
`CAPSTONE-SWE`.

```powershell
# one question (the question goes to the model unchanged)
trdabench run --file data\injected\tuik_gdp_per_capita_2024_tr.csv `
  --question "2024 yılında İstanbul'un kişi başına GSYH'si kaç ABD dolarıdır?" --show-code

# several files for one question: repeat --file
trdabench run --file a.xlsx --file b.xlsx --question "..."

# with a Context Card from the profiler (.json / .md / .txt)
trdabench run --file data.csv --question "..." --card card.json

# the data team's question set; `dataset` is mapped to files via `datasets:` in the config
trdabench batch --tasks data\output\questions.csv                      # -> agent\runs\results.jsonl
trdabench batch --tasks data\output\questions.csv --variant clean --out agent\runs\results_clean.jsonl

# human evaluation of silent errors
trdabench export-annotations --status ok                                 # -> agent\runs\annotation
#   fill in label / silent_error / notes in agent\runs\annotation\annotations.csv (Excel is fine)
trdabench import-annotations --csv agent\runs\annotation\annotations.csv --annotator Kutay
```

`batch` appends one JSON line per task and skips ids already in `--out`, so an
interrupted batch can be restarted with the same command. It copies the
expected answer through as `expected` but does **not** grade: grading belongs
to the evaluation side.

Every attempt is stored in `agent/runs/trace.sqlite` (runs, attempts, annotations).

## The agent

* System prompt in English: environment facts and the answer contract only.
  It deliberately says nothing about Turkish formats (separators, number
  formats, character sets, dates); how the model copes with those is what is
  being measured. The prompt text is versioned (`PROMPT_VERSION`).
* The question is inserted unchanged (only surrounding whitespace is removed).
* `agent.card: none | external`. With `external`, a card passed in is shown in
  a `=== DATA CONTEXT ===` block; with `none`, cards are ignored. `run --card`
  switches it on for that call.
* Code extraction prefers ```` ```python ```` blocks, then plain fences, then an
  unfenced reply that parses. It records how the code was found and flags
  reassigning `DATA_PATH`, hard-coded data paths and a missing `result`.
* `Agent.solve` is one generate + execute. There is no loop here by design.

## The LLM gateway

Ollama's `/api/chat` with temperature 0, a fixed seed, `num_ctx` 8192 (Ollama's
default window is smaller and silently cuts long prompts) and an output cap.
It records the model's sha256 digest, token counts (None when Ollama does not
report them) and timings, warns when a prompt nears the window, and flags a
prompt that filled the window or an answer that hit the output cap.
Connection errors and 5xx answers are retried with backoff.

## How the sandbox works

Each attempt runs in a **fresh container that is used once and destroyed**.

* **Warm mode (default).** `pool_size` containers are started in the
  background. Each one imports pandas, numpy, matplotlib, plotly and pyarrow,
  then waits. An attempt takes a ready container, hands it the code and the
  input file(s), and the code starts immediately. Afterwards the container is
  removed and a new one is warmed up. Nothing is shared between attempts.
* **Cold mode.** A container is started per attempt with the code already in
  place. Use it to measure the warm-start gain.

Security rules applied to every container:

| Rule | Setting |
|---|---|
| No network | `network_mode=none` |
| Read-only data | input file(s) mounted read-only |
| Memory cap | 512 MB, swap disabled |
| Time limit | 10 s from handover, enforced by the host (cold: 15 s from start) |
| Non-root | uid/gid 1000 |
| Fork-bomb protection | at most 64 processes (pyarrow's thread pools are capped at 1) |
| Read-only root filesystem | writable only: `/tmp` and `/workspace/out` (size-limited tmpfs) |
| No privileges | all Linux capabilities dropped, `no-new-privileges` |
| CPU cap | 1 CPU |
| Output cap | 20 MB copied back per attempt |

The code is never run directly. `executor_harness.py` runs it and:

* forces the headless `Agg` backend; `plt.show()` saves instead of opening a window,
  and requests for GUI backends are recorded and ignored;
* catches every exception, including `SystemExit`, and records the faulty line;
* serializes the `result` variable to `result.json`;
* records chart data from the figure objects (series values, empty charts,
  overlapping labels); plotly figures are saved as JSON (no browser, no kaleido);
* logs `read_csv` / `read_excel` calls (arguments, shape, columns) and
  conversions in `to_numeric`, `to_datetime` and `astype` that turned values
  into nulls, with sample values.

The code sees `DATA_PATH` (the first input file), `DATA_PATHS` (all of them,
in order) and `OUT_DIR`. Any file type works (.csv, .xlsx, ...).

## Pinned versions

Image `trdabench-sandbox:1.1`: `python:3.12.10-slim-bookworm`, pandas 3.0.3,
pyarrow 24.0.0, openpyxl 3.1.5 (the data team's versions, so the answer key
and the sandbox agree, e.g. on lower-casing `İ`), numpy 2.5.3,
matplotlib 3.11.2, plotly 6.3.0.

numpy, matplotlib and plotly were chosen without access to PyPI: if
`trdabench build-image` reports that a version does not exist, use the nearest
existing one. After the first successful build, freeze the full set:

```powershell
docker run --rm trdabench-sandbox:1.1 pip freeze | Out-File -Encoding ascii agent\docker\requirements.lock   # from CAPSTONE-SWE
```

Write the final versions, the image digest (`docker images --digests`) and the
model digest (stored in every run in the trace) into the thesis.

On a Python 3.10 host the unit tests use pandas 2.x (pandas 3 needs Python
3.11+); the harness supports both, and the Docker tests always run the image's
versions.

## Tests

From `CAPSTONE-SWE` (pytest picks up the settings in `agent\pyproject.toml`;
from inside `agent` drop the `agent\` prefix):

```powershell
pytest agent\tests\unit -q                    # no Docker, no Ollama
pytest agent\tests\docker -s -v               # needs Docker Desktop and the 1.1 image
$env:TRDABENCH_LIVE = "1"; pytest agent\tests\integration -s -v   # needs Ollama + Docker
```
