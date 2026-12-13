"""Build agent task files (JSONL) from data/output/questions.csv, with and without Context Cards.

Usage (from inside profiler/):
    python make_tasks.py                       # defaults: ../data, output/tasks
    python make_tasks.py --data ../data --out output/tasks

Writes three files with the same 22 tasks, one per experimental condition:
    tasks_nocard.jsonl   no card                      (agent.card = none)
    tasks_facts.jsonl    card_mode "facts" (default)  (run with --card-mode external)
    tasks_hints.jsonl    card_mode "hints"            (run with --card-mode external)
plus every card as JSON in output/cards/ for inspection.

Task lines follow agent/docs/interfaces.md §5: {"id", "question", "files", "card"?, "expected", ...meta}.
`expected` is the machine-readable `correct_value`; it is never shown to the model.
Tasks with several files get one compact card per file, so the cards fit the agent's 6,000-character cap.
"""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from profiler import context_card  # noqa: E402

HERE = Path(__file__).resolve().parent
ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
ap.add_argument("--data", default=str(HERE.parent / "data"), help="the data folder (default: ../data)")
ap.add_argument("--out", default=str(HERE / "output" / "tasks"), help="folder for the task files")
args = ap.parse_args()

DATA = Path(args.data).resolve()
OUT = Path(args.out).resolve()
CARDS = OUT.parent / "cards"
OUT.mkdir(parents=True, exist_ok=True)
CARDS.mkdir(parents=True, exist_ok=True)
SEARCH = [DATA / "raw", DATA / "injected"]


def locate(name):
    for folder in SEARCH:
        if (folder / name).is_file():
            return folder / name
    raise SystemExit(f"file not found in {[str(f) for f in SEARCH]}: {name}")


rows = list(csv.DictReader(open(DATA / "output" / "questions.csv", encoding="utf-8-sig")))
cache = {}


def card_for(path, mode, compact):
    key = (path, mode, compact)
    if key not in cache:
        cache[key] = context_card(path, mode, compact)
        if not compact:
            (CARDS / f"{path.stem}.{mode}.json").write_text(
                json.dumps(cache[key], ensure_ascii=False, indent=2), encoding="utf-8")
    return cache[key]


for mode in ("nocard", "facts", "hints"):
    lines = []
    for r in rows:
        files = [locate(n) for n in json.loads(r["files"])]
        task = {"id": r["id"], "question": r["question"],
                "files": [os.path.relpath(f, OUT).replace("\\", "/") for f in files]}
        if mode != "nocard":
            cards = [card_for(f, mode, compact=len(files) > 1) for f in files]
            task["card"] = cards[0] if len(cards) == 1 else cards
        task["expected"] = r["correct_value"]
        task.update({k: r[k] for k in ("dataset", "correct", "error_type", "trap") if r.get(k)})
        task["condition"] = mode
        lines.append(json.dumps(task, ensure_ascii=False))
    target = OUT / f"tasks_{mode}.jsonl"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{target.name}: {len(lines)} tasks")
print(f"cards: {len(list(CARDS.glob('*.json')))} files in {CARDS}")
