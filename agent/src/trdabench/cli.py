"""Command line: `trdabench <command>` or `python -m trdabench <command>`.

Commands: run, batch, export-annotations, import-annotations, build-image, doctor.
Works from any folder: paths inside the config resolve against the config file's
folder, and default outputs go to the runs folder next to the trace database.
Paths given on the command line (--file, --tasks, --out, ...) are relative to the
current folder, as usual.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from trdabench.config import AppConfig, ConfigError, load_config
from trdabench.llm import LLMError
from trdabench.session import Session, outcome_record
from trdabench.tasks import Task, TaskError, load_tasks
from trdabench.trace import TraceStore

logger = logging.getLogger("trdabench.cli")

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2

SessionFactory = Callable[[AppConfig], Session]


def _out(text: str = "") -> None:
    """CLI output; survives consoles that cannot print Turkish characters."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "ascii"
        print(text.encode(encoding, errors="replace").decode(encoding))


def _format_result(result: Dict[str, Any], limit: int = 800) -> str:
    if not result or not result.get("present"):
        return "(no `result` variable)"
    value = result.get("value")
    text = json.dumps(value, ensure_ascii=False, default=str, indent=None)
    if result.get("special"):
        text = result["special"]
    text = text if len(text) <= limit else text[:limit] + " …"
    return f"{text}   [{result.get('type', result.get('python_type', '?'))}]"


def _print_attempt(record: Dict[str, Any]) -> None:
    _out(f"status:      {record['status']}" + (f" ({record['status_detail']})" if record.get("status_detail") else ""))
    _out(f"result:      {_format_result(record['result'])}")
    if record.get("error"):
        err = record["error"]
        where = f" at line {err['line_no']}: {err['line_src']}" if err.get("line_no") else ""
        _out(f"error:       {err['type']}: {err['message']}{where}")
    for chart in record.get("charts") or []:
        _out(f"chart:       {chart}")
    _out(f"code:        extracted via {record['extraction_method']}" + ("" if record["parse_ok"] else " (does not parse)"))
    tokens = record["tokens"]
    _out(f"tokens:      prompt={tokens['prompt']} completion={tokens['completion']}"
         + ("  [TRUNCATED]" if record.get("llm_truncated") else ""))
    t = record["timings"]
    fmt = lambda v: "-" if v is None else f"{v:.2f}s"  # noqa: E731
    _out(f"timings:     llm={fmt(t['llm_s'])} exec={fmt(t['exec_s'])} sandbox={fmt(t['sandbox_wall_s'])}")
    _out(f"attempt id:  {record['attempt_id']}")


def _runs_dir(config: AppConfig) -> Path:
    """Default output folder: the folder that holds the trace database (agent/runs by default)."""
    return Path(config.trace.db_path).parent


def _missing_text(path: Path) -> str:
    return f"{path} (looked for {path.resolve()})"


def cmd_run(args: argparse.Namespace, config: AppConfig, make_session: SessionFactory) -> int:
    files = [Path(f) for f in args.file]
    missing = [_missing_text(f) for f in files if not f.is_file()]
    if missing:
        _out("input file(s) not found: " + "; ".join(missing))
        return EXIT_USAGE
    card: Any = args.card
    if card is not None and config.agent.card == "none":
        config.agent.card = "external"  # passing --card means: use it
    task = Task(id=args.id or "cli", question=args.question, files=files, card=card)
    with make_session(config) as session:
        attempt = session.run_task(task)
        record = outcome_record(task, attempt)
        if args.show_code:
            _out("----- code -----")
            _out(attempt.generation.code.rstrip() or "(none)")
            _out("----------------")
        _print_attempt(record)
        if session.run_id:
            _out(f"run id:      {session.run_id}")
    return EXIT_OK


def _done_ids(out_path: Path) -> Set[str]:
    done: Set[str] = set()
    if not out_path.is_file():
        return done
    for line_no, line in enumerate(out_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            done.add(str(json.loads(line)["id"]))
        except (json.JSONDecodeError, KeyError, TypeError):
            logger.warning("%s line %d is not a valid result line; that task will run again", out_path, line_no)
    return done


def cmd_batch(args: argparse.Namespace, config: AppConfig, make_session: SessionFactory) -> int:
    if args.card_mode:
        config.agent.card = args.card_mode
    tasks = load_tasks(args.tasks, config.datasets, args.variant)
    if args.only:
        wanted = set(args.only)
        tasks = [t for t in tasks if t.id in wanted]
    out_path = Path(args.out) if args.out else _runs_dir(config) / "results.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done = _done_ids(out_path)
    pending = [t for t in tasks if t.id not in done]
    if args.limit is not None:
        pending = pending[: args.limit]
    already = sum(1 for t in tasks if t.id in done)
    _out(f"{len(tasks)} tasks, {already} already done, running {len(pending)}")
    if not pending:
        return EXIT_OK
    failures = 0
    with make_session(config) as session, open(out_path, "a", encoding="utf-8") as out:
        session.start()
        session.executor  # start the sandbox now: a Docker problem stops the batch before any task
        for index, task in enumerate(pending, start=1):
            try:
                attempt = session.run_task(task)
            except LLMError:
                raise  # the model server is down or the model is missing: stop the whole batch
            except Exception as exc:  # noqa: BLE001 - one broken task must not stop the batch
                failures += 1
                logger.exception("task %s failed before producing an attempt", task.id)
                _out(f"[{index}/{len(pending)}] {task.id}: ERROR {type(exc).__name__}: {exc}")
                continue
            record = outcome_record(task, attempt)
            record["run_id"] = session.run_id
            out.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            out.flush()
            _out(f"[{index}/{len(pending)}] {task.id}: {record['status']}  result={_format_result(record['result'], 80)}")
    _out(f"results: {out_path}")
    return EXIT_FAILED if failures else EXIT_OK


def cmd_export(args: argparse.Namespace, config: AppConfig) -> int:
    out_dir = Path(args.out) if args.out else _runs_dir(config) / "annotation"
    with TraceStore(args.db or config.trace.db_path) as store:
        path = store.export_annotations(out_dir, run_id=args.run, statuses=args.status or None)
    _out(f"wrote {path}")
    _out("Fill in label / silent_error / notes, save as CSV, then run import-annotations.")
    return EXIT_OK


def cmd_import(args: argparse.Namespace, config: AppConfig) -> int:
    with TraceStore(args.db or config.trace.db_path) as store:
        count = store.import_annotations(args.csv, annotator=args.annotator)
    _out(f"imported {count} annotations from {args.csv}")
    return EXIT_OK


def cmd_build_image(args: argparse.Namespace, config: AppConfig) -> int:
    from trdabench.sandbox.image import build_image

    tag = args.tag or config.sandbox.image
    _out(f"building {tag} ...")
    image_id = build_image(tag, output=_out, no_cache=args.no_cache)
    _out(f"built {tag} ({image_id[:19]})")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace, config: AppConfig) -> int:
    from trdabench.doctor import run_checks

    checks = run_checks(config)
    for check in checks:
        _out(f"[{'OK ' if check.ok else 'FAIL'}] {check.name:<15} {check.detail}")
        if not check.ok and check.fix:
            _out(f"       fix: {check.fix}")
    return EXIT_OK if all(c.ok for c in checks) else EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trdabench", description="TR-DABench agent and sandbox.")
    parser.add_argument("--config", help="YAML config (default: the agent's configs/default.yaml)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="answer one question (one generate + execute)")
    run.add_argument("--file", required=True, action="append", help="input file; repeat for several files")
    run.add_argument("--question", required=True, help="the question, passed to the model unchanged")
    run.add_argument("--card", help="Context Card file (.json/.md/.txt); enables agent.card=external")
    run.add_argument("--id", help="task id to record in the trace")
    run.add_argument("--show-code", action="store_true", help="print the generated code")

    batch = sub.add_parser("batch", help="answer every task in a .jsonl or questions .csv file")
    batch.add_argument("--tasks", required=True, help="tasks .jsonl or the data team's questions.csv")
    batch.add_argument("--out", help="results file, appended and resumable (default: <runs>/results.jsonl)")
    batch.add_argument("--limit", type=int, help="run at most N pending tasks")
    batch.add_argument("--only", nargs="+", help="run only these task ids")
    batch.add_argument("--variant", help="dataset variant for questions.csv (default: datasets.variant)")
    batch.add_argument("--card-mode", choices=["none", "external"], help="override agent.card")

    export = sub.add_parser("export-annotations", help="export attempts for human evaluation")
    export.add_argument("--out", help="output folder (default: <runs>/annotation)")
    export.add_argument("--run", help="only this run id")
    export.add_argument("--status", nargs="+", help="only these sandbox statuses (e.g. ok)")
    export.add_argument("--db", help="trace database (default: trace.db_path)")

    imp = sub.add_parser("import-annotations", help="import a filled-in annotations.csv")
    imp.add_argument("--csv", required=True, help="the filled-in CSV")
    imp.add_argument("--annotator", required=True, help="who labelled it")
    imp.add_argument("--db", help="trace database (default: trace.db_path)")

    build = sub.add_parser("build-image", help="build the sandbox image from the agent's docker/ folder")
    build.add_argument("--tag", help="image tag (default: sandbox.image from the config)")
    build.add_argument("--no-cache", action="store_true", help="rebuild every layer")

    sub.add_parser("doctor", help="check Docker, the sandbox image, Ollama and the model")
    return parser


def main(argv: Optional[Sequence[str]] = None, make_session: Optional[SessionFactory] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        _out(f"config error: {exc}")
        return EXIT_USAGE
    factory: SessionFactory = make_session or (lambda cfg: Session(cfg))
    try:
        if args.command == "run":
            return cmd_run(args, config, factory)
        if args.command == "batch":
            return cmd_batch(args, config, factory)
        if args.command == "export-annotations":
            return cmd_export(args, config)
        if args.command == "import-annotations":
            return cmd_import(args, config)
        if args.command == "build-image":
            return cmd_build_image(args, config)
        return cmd_doctor(args, config)
    except (TaskError, ConfigError, ValueError, FileNotFoundError) as exc:
        _out(f"error: {exc}")
        return EXIT_USAGE
    except LLMError as exc:
        _out(f"LLM error: {exc}")
        return EXIT_FAILED
    except ImportError as exc:  # the Docker SDK is missing from this environment
        _out(f"error: {exc}")
        return EXIT_USAGE
    except RuntimeError as exc:  # SandboxError, ImageBuildError (Docker not running, image missing, ...)
        _out(f"error: {exc}")
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
