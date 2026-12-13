# Interfaces

How the correction loop, the critic, the profiler and the evaluation code
connect to the agent and the sandbox. Everything here is importable from the
`trdabench` package (`pip install -e .` in the agent folder).

## 1. Agent

```python
from trdabench.config import load_config
from trdabench.llm import create_client
from trdabench.agent import Agent

config = load_config()                       # agent/configs/default.yaml, from any working directory
agent = Agent(create_client(config.llm), config)
```

### `Agent.generate(question, data, card=None, feedback=None, previous_code=None) -> Generation`

Asks the model for a program and extracts it. **Does not run anything.**

| Argument | Meaning |
|---|---|
| `question` | The user's question, passed to the model unchanged (surrounding whitespace removed). |
| `data` | One path, a list of paths, or `None`. The model is told the file name(s) and type(s). |
| `card` | Context Card (see section 4). Used only when `agent.card` is `external`. |
| `feedback` | Text from the caller about the previous attempt. Inserted verbatim. |
| `previous_code` | The previous attempt's code. Inserted verbatim. |

`Generation` fields: `question`, `data_files`, `messages` (exactly what was
sent), `prompt_version`, `card_mode` (effective: `none` / `external`),
`card` (`RenderedCard` or None), `llm` (`LLMResponse`), `extraction`
(`Extraction`), `had_feedback`, `had_previous_code`; properties `code`, `flags`;
`to_dict()`.

`Extraction`: `code`, `method` (`fenced_python` / `fenced_generic` /
`unfenced` / `none`), `parse_ok`, `syntax_error` (`{msg, line, offset}`),
`blocks_found`, `unclosed_fence`, `flags`:
`reassigns_data_path`, `uses_data_path`, `hardcoded_data_paths`, `assigns_result`.

`LLMResponse`: `text`, `model`, `model_digest`, `prompt_tokens`,
`completion_tokens` (None = not reported, never a fake 0), `total_s`,
`load_s`, `wall_s`, `done_reason`, `prompt_truncated`, `output_truncated`,
`truncated`, `estimated_prompt_tokens`, `options`, `attempts`.

### `Agent.solve(question, data, executor, card=None, feedback=None, previous_code=None, *, attempt_id=None, trace=None, run_id=None, task_id=None, attempt_no=1, expected=None) -> Attempt`

One generate + execute. If the reply has no code, nothing is executed and
`Attempt.status == "no_code"`. With `trace=` (a `TraceStore`) and `run_id=`,
the attempt is logged.

`Attempt`: `attempt_id`, `generation`, `execution` (`ExecutionResult` or
None), property `status`, `to_dict()`.

### For the correction loop

The loop is not part of this package. A minimal loop on top of it:

```python
from trdabench.sandbox import SandboxExecutor
from trdabench.trace import TraceStore

with SandboxExecutor(config.sandbox) as sandbox, TraceStore(config.trace.db_path) as trace:
    run_id = trace.start_run(config.to_dict(), model=agent.llm.model)
    attempt = agent.solve(question, files, sandbox, trace=trace, run_id=run_id, task_id="T1", attempt_no=1)
    for t in range(2, t_max + 1):
        if attempt.status == "ok" and critic_passes(attempt.execution):      # critic: not ours
            break
        feedback = build_feedback(attempt.execution)                         # feedback builder: not ours
        attempt = agent.solve(question, files, sandbox, feedback=feedback,
                              previous_code=attempt.generation.code,
                              trace=trace, run_id=run_id, task_id="T1", attempt_no=t)
```

`attempt_no` and `task_id` let the trace reconstruct every episode.

## 2. Sandbox: `SandboxExecutor.run(code, data, attempt_id=None) -> ExecutionResult`

`data`: one path, a list of paths, or None; any file type; file names must
be unique. Inside the container the code gets `DATA_PATH` (first file),
`DATA_PATHS` (all, in order) and `OUT_DIR`.

### The evidence package: `ExecutionResult` (`trdabench.sandbox.models`)

| Field | Meaning |
|---|---|
| `attempt_id`, `mode` | id; `warm` or `cold` |
| `status` | `ok`, `exception`, `system_exit`, `timeout`, `oom`, `harness_crash`, `no_evidence` |
| `status_detail` | extra cause, e.g. `killed_unknown` (exit 137 that was neither our timeout nor an OOM) |
| `exit_code`, `code_exit_status`, `oom_killed`, `timed_out` | what the host observed |
| `error` | `ErrorInfo`: `type`, `message`, `line_no`, `line_src`, `traceback`, `in_pandas` |
| `stdout`, `stderr` (+ `_truncated`), `container_logs` | output of the code |
| `result` | `{"present": bool, "type", "python_type", "value", ...}`; DataFrames as records + columns (capped) |
| `charts` | matplotlib evidence per figure/axes: kind, has_data, x/y data, tick labels, overlaps, saved file |
| `plotly` | plotly figures: trace data, saved JSON file |
| `conversions` | `read_csv` / `read_excel` calls and lossy `to_numeric` / `to_datetime` / `astype` calls with samples |
| `backend_requests` | GUI backends the code asked for (ignored) |
| `files` | host paths of output files copied back |
| `timings` | `queue_wait_s`, `container_start_s`, `import_s`, `exec_s`, `wall_s` |
| `versions` | python, pandas, numpy, matplotlib, plotly, pyarrow, openpyxl inside the container |
| `harness_errors` | problems inside the harness itself (never caused by the code) |

`to_dict()`, `to_json()`, `ExecutionResult.from_dict()`. `ran_without_error`
is True only for `ok` and says nothing about correctness.

## 3. Trace store (`trdabench.trace.TraceStore`)

SQLite (`agent/runs/trace.sqlite` by default; relative paths in a config resolve against the
config file's folder), safe across threads. Tables `runs`,
`attempts`, `annotations`, `schema_version`.

`start_run(config_dict, model=, model_digest=, prompt_version=, image=, versions=, repo_dir=, notes=) -> run_id`,
`finish_run`, `log_attempt(run_id, attempt_id=, attempt_no=, question=, data_files=, generation=, execution=, task_id=, expected=)`,
`get_attempt`, `attempts(run_id=None)`, `add_annotation`, `annotations`,
`export_annotations(out_dir, run_id=None, statuses=None)`,
`import_annotations(csv_path, annotator)`.

Each attempt row stores the data files' sha256, so results can be tied to an
exact version of the benchmark files.

## 4. Context Card

Passed as `card=` (or `--card` on the CLI) and used when `agent.card: external`.
Accepted forms: a dict, a JSON string, plain text, or a path to a `.json`,
`.md` or `.txt` file. Nothing is required; unknown fields are shown as they are.
Rendering keeps dict order, sorts sets, quotes strings (so trailing spaces are
visible), cuts long lists/values and caps the whole card (`agent.card_*` settings).

Recommended schema (what the agent renders best):

```json
{
  "file": "tuik_gdp_per_capita_2024_tr.csv",
  "encoding": "cp1254",
  "separator": ";",
  "decimal": ",",
  "thousands": ".",
  "sheet": null,
  "header_rows": 1,
  "n_rows": 81,
  "columns": [
    {"name": "İl", "dtype": "object", "samples": ["İstanbul", "Ankara", "İzmir"], "null_count": 0},
    {"name": "Kişi Başı GSYH (TL)", "dtype": "object", "samples": ["802.669,24", "651.120,11"], "null_count": 0}
  ],
  "locale_flags": ["decimal_comma", "turkish_characters"],
  "notes": "free text"
}
```

What goes into the card is the profiler's decision, and it changes the
experiment: hints about how to fix a trap belong in a separate,
clearly labelled configuration, not in the default card.

## 5. Task files and batch output

Tasks: JSONL lines `{"id", "question", "file" | "files", "card"?, "expected"?, ...}`
(extra keys are kept as `meta`), or the data team's `questions.csv`, whose
`dataset` column is mapped to files by the `datasets:` config section
(`injected: <file>` maps to `data/injected/<file>`).

Batch output: one JSON line per task with `id`, `question`, `files`,
`expected` (copied, not graded), `meta`, `attempt_id`, `status`,
`status_detail`, `result`, `error`, `stdout` (first 2000 characters),
`charts`, `extraction_method`, `parse_ok`, `flags`, `card_mode`, `tokens`,
`llm_truncated`, `timings`, `run_id`.
