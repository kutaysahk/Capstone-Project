"""Harness behaviour, tested without Docker."""

from __future__ import annotations

import json
import textwrap

import pytest

pytest.importorskip("pandas")
pytest.importorskip("matplotlib")

from harness_runner import run_daemon, run_once  # noqa: E402

TR_CSV = "Şehir;Tutar\nİSTANBUL;1.250,50\nİZMİR;850,00\nANKARA;12.300,20\n".encode("cp1254")


def code(src: str) -> str:
    return textwrap.dedent(src).strip() + "\n"


# --- result contract -------------------------------------------------------


def test_number_result(tmp_path):
    ev = run_once(tmp_path, "result = 1 + 2\n")
    assert ev["status"] == "ok"
    assert ev["result"] == {"present": True, "python_type": "int", "type": "number", "value": 3}
    assert json.loads((tmp_path / "xfer" / "result.json").read_text())["value"] == 3


def test_numpy_and_nan_results(tmp_path):
    ev = run_once(tmp_path, "import numpy as np\nresult = np.float64('nan')\n")
    assert ev["result"]["type"] == "number"
    assert ev["result"]["value"] is None and ev["result"]["special"] == "nan"


def test_string_bool_list_dict(tmp_path):
    ev = run_once(tmp_path, "result = {'a': [1, 2.5, 'x'], 'b': True}\n")
    assert ev["result"]["type"] == "dict"
    assert ev["result"]["value"] == {"a": [1, 2.5, "x"], "b": True}


def test_dataframe_result(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        result = pd.DataFrame({'Şehir': ['İSTANBUL', 'İZMİR'], 'Tutar': [1.5, None]})
    """))
    payload = ev["result"]["value"]
    assert ev["result"]["type"] == "dataframe"
    assert payload["columns"] == ["Şehir", "Tutar"]
    assert payload["records"] == [["İSTANBUL", 1.5], ["İZMİR", None]]
    assert payload["shape"] == [2, 2]


def test_series_result(tmp_path):
    ev = run_once(tmp_path, "import pandas as pd\nresult = pd.Series([3, 4], index=['a', 'b'], name='n')\n")
    assert ev["result"]["type"] == "series"
    assert ev["result"]["value"]["index"] == ["a", "b"]
    assert ev["result"]["value"]["values"] == [3, 4]


def test_missing_result(tmp_path):
    ev = run_once(tmp_path, "x = 5\n")
    assert ev["status"] == "ok"
    assert ev["result"] == {"present": False}


# --- failures --------------------------------------------------------------


def test_exception_faulty_line_inside_pandas(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        df = pd.DataFrame({'a': [1]})
        total = df['Tutar'].sum()
    """))
    assert ev["status"] == "exception"
    err = ev["error"]
    assert err["type"] == "KeyError"
    assert err["line_no"] == 3
    assert err["line_src"] == "total = df['Tutar'].sum()"
    assert err["in_pandas"] is True
    assert "<llm_code>" in err["traceback"]
    assert "executor_harness" not in err["traceback"]


def test_syntax_error_line(tmp_path):
    ev = run_once(tmp_path, "x = 1\ny = (2 +\n")
    assert ev["status"] == "exception"
    assert ev["error"]["type"] == "SyntaxError"
    assert ev["error"]["line_no"] is not None


def test_system_exit_captured(tmp_path):
    ev = run_once(tmp_path, "import sys\nresult = 1\nsys.exit(3)\n")
    assert ev["status"] == "system_exit"
    assert ev["exit_code"] == 3
    assert ev["result"]["value"] == 1


def test_keyboard_interrupt_is_baseexception(tmp_path):
    ev = run_once(tmp_path, "raise KeyboardInterrupt\n")
    assert ev["status"] == "exception"
    assert ev["error"]["type"] == "KeyboardInterrupt"


def test_stdout_captured_and_capped(tmp_path):
    ev = run_once(tmp_path, "print('merhaba')\nprint('x' * 50000)\n")
    assert ev["stdout"].startswith("merhaba\n")
    assert ev["stdout_truncated"] is True
    assert len(ev["stdout"]) <= 20_000


# --- conversion hooks ------------------------------------------------------


def test_read_csv_and_decimal_comma_loss_logged(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        df = pd.read_csv(DATA_PATH, sep=';', encoding='cp1254')
        df['Tutar'] = pd.to_numeric(df['Tutar'], errors='coerce')
        result = df['Tutar'].sum()
    """), csv_name="satis.csv", csv_bytes=TR_CSV)
    assert ev["status"] == "ok"
    read = next(c for c in ev["conversions"] if c["function"] == "read_csv")
    assert read["columns"] == ["Şehir", "Tutar"]
    assert read["kwargs"]["sep"] == "';'"
    conv = next(c for c in ev["conversions"] if c["function"] == "to_numeric")
    assert conv["column"] == "Tutar"
    assert conv["line_no"] == 3
    assert conv["nonnull_in"] == 3 and conv["nonnull_out"] == 0 and conv["lost"] == 3
    assert conv["lost_samples"] == ["1.250,50", "850,00", "12.300,20"]


def test_read_csv_encoding_error_logged(tmp_path):
    ev = run_once(tmp_path, "import pandas as pd\ndf = pd.read_csv(DATA_PATH)\n",
                  csv_name="satis.csv", csv_bytes=TR_CSV)
    assert ev["status"] == "exception"
    assert ev["error"]["type"] == "UnicodeDecodeError"
    assert "UnicodeDecodeError" in ev["conversions"][0]["error"]


def test_astype_failure_logged(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        s = pd.Series(['1.250,50', '3'], name='Tutar')
        s = s.astype(float)
    """))
    assert ev["status"] == "exception"
    conv = ev["conversions"][-1]
    assert conv["function"] == "Series.astype" and conv["column"] == "Tutar"
    assert "ValueError" in conv["error"]


def test_internal_pandas_astype_not_logged(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        df = pd.DataFrame({'g': ['a', 'b', 'a'], 'v': [1, 2, 3]})
        result = df.groupby('g')['v'].sum().to_dict()
    """))
    assert ev["conversions"] == []


def test_to_datetime_examples_recorded(tmp_path):
    ev = run_once(tmp_path, code("""
        import pandas as pd
        s = pd.Series(['04.05.2025', '06.07.2025'], name='Tarih')
        d = pd.to_datetime(s, dayfirst=True)
    """))
    conv = ev["conversions"][0]
    assert conv["function"] == "to_datetime"
    assert conv["examples"][0][0] == "04.05.2025"
    assert conv["examples"][0][1].startswith("2025-05-04")


# --- charts ------------------------------------------------------------------


def test_empty_chart_detected(tmp_path):
    ev = run_once(tmp_path, code("""
        import matplotlib.pyplot as plt
        plt.figure()
        plt.savefig(OUT_DIR + '/chart.png')
    """))
    chart = ev["charts"][0]
    assert chart["empty"] is True
    assert chart["saved_to"] == ["chart.png"]
    assert any(f["name"] == "chart.png" and f["copied"] for f in ev["files"])
    assert (tmp_path / "xfer" / "files" / "chart.png").is_file()


def test_bar_chart_data_and_labels(tmp_path):
    ev = run_once(tmp_path, code("""
        import matplotlib.pyplot as plt
        plt.bar(['Ege', 'Marmara'], [10.5, 20.0])
        plt.title('Bölgeler')
        plt.savefig('bolge.png')
    """))
    ax = ev["charts"][0]["axes"][0]
    assert ax["kinds"] == ["bar"]
    assert ax["title"] == "Bölgeler"
    series = ax["series"][0]
    assert series["x"]["values"] == ["Ege", "Marmara"]
    assert series["y"]["values"] == [10.5, 20.0]
    assert ev["charts"][0]["empty"] is False


def test_all_nan_line_is_empty(tmp_path):
    ev = run_once(tmp_path, code("""
        import matplotlib.pyplot as plt
        plt.plot([1, 2, 3], [float('nan')] * 3)
        plt.savefig('c.png')
    """))
    assert ev["charts"][0]["empty"] is True


def test_show_and_unsaved_figures_autosaved(tmp_path):
    ev = run_once(tmp_path, code("""
        import matplotlib
        matplotlib.use('TkAgg')
        import matplotlib.pyplot as plt
        plt.plot([1, 2], [3, 4])
        plt.show()
        plt.figure()
        plt.pie([1, 3], labels=['a', 'b'])
    """))
    assert ev["status"] == "ok"
    assert ev["backend_requests"] == ["TkAgg"]
    assert len(ev["charts"]) == 2
    assert all(c["auto_saved"] for c in ev["charts"])
    pie = ev["charts"][1]["axes"][0]["series"][0]
    assert pie["kind"] == "pie" and pie["x"]["values"] == ["a", "b"]
    assert pie["y"]["values"] == [0.25, 0.75]


def test_overlapping_labels_detected(tmp_path):
    ev = run_once(tmp_path, code("""
        import matplotlib.pyplot as plt
        names = [f'Kategori numarası {i}' for i in range(60)]
        plt.bar(names, range(60))
        plt.savefig('c.png')
    """))
    assert ev["charts"][0]["overlapping_xlabels"] is True


def test_plotly_show_saves_json(tmp_path):
    pytest.importorskip("plotly")
    ev = run_once(tmp_path, code("""
        import plotly.express as px
        fig = px.bar(x=['Ege', 'Marmara'], y=[1, 2])
        fig.show()
        fig.write_image('x.png')
    """))
    assert ev["status"] == "ok"
    item = ev["plotly"][0]
    assert item["requests"] == ["show", "write_image:x.png"]
    assert item["traces"][0]["y"]["values"] == [1, 2]
    assert (tmp_path / "xfer" / "files" / item["file"]).is_file()


# --- daemon mode -------------------------------------------------------------


def test_daemon_mode_runs_one_task(tmp_path):
    ev = run_daemon(tmp_path, "result = 'tamam'\n")
    assert ev["mode"] == "warm"
    assert ev["result"]["value"] == "tamam"
    assert ev["timings"]["import_s"] > 0
