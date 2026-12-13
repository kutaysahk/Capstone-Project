import csv
import sqlite3
import threading

import pytest

from trdabench.trace import SCHEMA_VERSION, TraceStore
from trdabench.trace.store import parse_bool


def log(store, run_id, attempt_id, tmp_path, status="ok", files=None):
    data = tmp_path / "veri.csv"
    data.write_text("a\n1\n", encoding="utf-8")
    execution = {
        "status": status, "status_detail": "", "error": None if status == "ok" else
        {"type": "KeyError", "message": "'Tutar'", "line_no": 2},
        "result": {"present": True, "type": "number", "value": 5},
        "timings": {"exec_s": 0.1}, "files": files or [],
    }
    generation = {
        "messages": [{"role": "user", "content": "Şehir?"}], "card_mode": "none", "card": None,
        "llm": {"text": "```python\nresult = 5\n```", "prompt_tokens": None, "completion_tokens": 9, "wall_s": 1.5},
        "extraction": {"code": "result = 5\n", "method": "fenced_python", "parse_ok": True, "flags": {}},
    }
    return store.log_attempt(run_id, attempt_id=attempt_id, attempt_no=1, question="İzmir'in nüfusu?",
                             data_files=[data], generation=generation, execution=execution,
                             task_id="N2", expected="4,504,185")


def test_roundtrip(tmp_path):
    with TraceStore(tmp_path / "t.sqlite") as store:
        assert store.schema_version == SCHEMA_VERSION
        run_id = store.start_run({"llm": {"model": "m"}}, model="m", model_digest="d", prompt_version="1.0", image="img")
        log(store, run_id, "a1", tmp_path)
        store.update_run_versions(run_id, {"pandas": "3.0.3"})
        store.update_run_versions(run_id, {"pandas": "other"})  # first one wins
        store.finish_run(run_id)
        run = store.get_run(run_id)
        assert run["config"] == {"llm": {"model": "m"}} and run["versions"] == {"pandas": "3.0.3"}
        assert run["finished_at"] is not None
        row = store.get_attempt("a1")
        assert row["question"] == "İzmir'in nüfusu?" and row["prompt_tokens"] is None
        assert row["completion_tokens"] == 9 and row["parse_ok"] is True
        assert row["result"]["value"] == 5 and row["messages"][0]["content"] == "Şehir?"
        assert len(row["data_sha256"][0]) == 64
        assert [a["attempt_id"] for a in store.attempts(run_id)] == ["a1"]


def test_reopen_keeps_data_and_rejects_newer_schema(tmp_path):
    path = tmp_path / "t.sqlite"
    with TraceStore(path) as store:
        log(store, store.start_run({}), "a1", tmp_path)
    with TraceStore(path) as store:
        assert store.get_attempt("a1") is not None
    conn = sqlite3.connect(path)
    conn.execute("UPDATE schema_version SET version = 99")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        TraceStore(path)


def test_thread_safe_writes(tmp_path):
    with TraceStore(tmp_path / "t.sqlite") as store:
        run_id = store.start_run({})
        threads = [threading.Thread(target=log, args=(store, run_id, f"a{i}", tmp_path)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(store.attempts(run_id)) == 8


def test_export_and_import_annotations(tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"png")
    with TraceStore(tmp_path / "t.sqlite") as store:
        run_id = store.start_run({})
        log(store, run_id, "a1", tmp_path, files=[str(chart)])
        log(store, run_id, "a2", tmp_path, status="exception")
        out = store.export_annotations(tmp_path / "ann", run_id=run_id)
        folder = tmp_path / "ann" / "attempts" / "a1"
        assert (folder / "code.py").read_text(encoding="utf-8") == "result = 5\n"
        assert (folder / "chart.png").is_file() and (folder / "evidence.json").is_file()
        with open(out, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert [r["attempt_id"] for r in rows] == ["a1", "a2"]
        assert rows[0]["question"] == "İzmir'in nüfusu?" and rows[1]["error_type"] == "KeyError"
        rows[0].update(label="silent_wrong_filter", silent_error="evet", notes="İ/i eşleşmedi")
        with open(out, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        assert store.import_annotations(out, annotator="kutay") == 1
        ann = store.annotations("a1")[0]
        assert ann["silent_error"] is True and ann["label"] == "silent_wrong_filter" and ann["annotator"] == "kutay"


def test_export_filters_by_status(tmp_path):
    with TraceStore(tmp_path / "t.sqlite") as store:
        run_id = store.start_run({})
        log(store, run_id, "a1", tmp_path)
        log(store, run_id, "a2", tmp_path, status="exception")
        out = store.export_annotations(tmp_path / "ann", statuses=["ok"])
        with open(out, encoding="utf-8-sig", newline="") as handle:
            assert [r["attempt_id"] for r in csv.DictReader(handle)] == ["a1"]


def test_import_semicolon_csv_and_errors(tmp_path):
    with TraceStore(tmp_path / "t.sqlite") as store:
        log(store, store.start_run({}), "a1", tmp_path)
        good = tmp_path / "excel.csv"
        good.write_text('attempt_id;label;silent_error;notes\na1;ok;hayır;"dedi ki ""İzmir""; tamam"\n', encoding="utf-8-sig")
        assert store.import_annotations(good, annotator="z") == 1
        assert store.annotations("a1")[0]["silent_error"] is False
        assert store.annotations("a1")[0]["notes"] == 'dedi ki "İzmir"; tamam'
        unknown = tmp_path / "unknown.csv"
        unknown.write_text("attempt_id,label,silent_error,notes\nzz,x,,\n", encoding="utf-8")
        with pytest.raises(ValueError, match="unknown attempt_id"):
            store.import_annotations(unknown, annotator="z")
        missing = tmp_path / "missing.csv"
        missing.write_text("attempt_id,label\na1,x\n", encoding="utf-8")
        with pytest.raises(ValueError, match="missing columns"):
            store.import_annotations(missing, annotator="z")


@pytest.mark.parametrize("text,value", [("Evet", True), ("1", True), ("no", False), ("", None), (None, None)])
def test_parse_bool(text, value):
    assert parse_bool(text) is value


def test_parse_bool_rejects_garbage():
    with pytest.raises(ValueError):
        parse_bool("belki")
