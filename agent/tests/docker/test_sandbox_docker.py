"""End-to-end sandbox tests. Need Docker Desktop running and the image built:

    trdabench build-image
    pytest tests/docker -s -v

Every security rule from the thesis has one test here.
"""

from __future__ import annotations

import statistics
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest

docker = pytest.importorskip("docker")

from trdabench.config import load_config  # noqa: E402
from trdabench.sandbox import SandboxError, SandboxExecutor  # noqa: E402

pytestmark = pytest.mark.docker

CSV_TEXT = "Şehir;Tutar\nİSTANBUL;1.250,50\nİZMİR;850,00\n"


def code(src: str) -> str:
    return textwrap.dedent(src).strip() + "\n"


def _config(mode: str, tmp_root: Path):
    base = load_config().sandbox
    return replace(base, mode=mode, results_dir=str(tmp_root / "artifacts"))


def _executor(mode: str, tmp_root: Path) -> SandboxExecutor:
    try:
        return SandboxExecutor(_config(mode, tmp_root))
    except SandboxError as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="module")
def tmp_root(tmp_path_factory):
    return tmp_path_factory.mktemp("sandbox")


@pytest.fixture(scope="module")
def csv_file(tmp_root):
    path = tmp_root / "satis.csv"
    path.write_bytes(CSV_TEXT.encode("cp1254"))
    return path


@pytest.fixture(scope="module")
def warm(tmp_root):
    ex = _executor("warm", tmp_root)
    yield ex
    ex.close()


@pytest.fixture(scope="module")
def cold(tmp_root):
    ex = _executor("cold", tmp_root)
    yield ex
    ex.close()


def test_happy_path_with_chart(warm, csv_file):
    res = warm.run(code("""
        import pandas as pd
        import matplotlib.pyplot as plt
        df = pd.read_csv(DATA_PATH, sep=';', decimal=',', thousands='.', encoding='cp1254')
        result = float(df['Tutar'].sum())
        df.plot.bar(x='Şehir', y='Tutar')
        plt.savefig('/workspace/out/chart.png')
    """), csv_file)
    assert res.status == "ok", res.to_json(indent=2)
    assert res.result["value"] == pytest.approx(2100.5)
    assert not res.charts[0]["empty"]
    assert any(Path(f).name == "chart.png" and Path(f).is_file() for f in res.files)
    assert res.versions["pandas"]


def test_timeout_is_enforced_by_host(warm):
    res = warm.run("while True:\n    pass\n", None)
    assert res.status == "timeout" and res.timed_out
    assert res.timings.wall_s < warm.config.timeout_s + 5


def test_memory_limit(warm):
    res = warm.run("x = ' ' * (2 * 1024 ** 3)\n", None)
    assert res.oom_killed or (res.error and res.error.type == "MemoryError"), res.to_json(indent=2)


def test_fork_bomb_is_contained(warm):
    res = warm.run("import os\nwhile True:\n    os.fork()\n", None)
    assert res.status in ("exception", "timeout", "no_evidence"), res.to_json(indent=2)
    # The pool must still work afterwards.
    assert warm.run("result = 1\n", None).status == "ok"


def test_no_network(warm):
    res = warm.run(code("""
        import socket
        socket.create_connection(('1.1.1.1', 53), timeout=3)
    """), None)
    assert res.status == "exception"
    assert res.error.type in ("OSError", "TimeoutError", "socket.gaierror", "gaierror", "ConnectionRefusedError")


def test_data_is_read_only(warm, csv_file):
    res = warm.run("open(DATA_PATH, 'a').write('x')\n", csv_file)
    assert res.status == "exception"
    assert res.error.type in ("OSError", "PermissionError")


def test_root_filesystem_is_read_only(warm):
    res = warm.run("open('/opt/harness/x.txt', 'w').write('x')\n", None)
    assert res.status == "exception"


def test_runs_as_non_root(warm):
    res = warm.run("import os\nresult = [os.getuid(), os.getgid()]\n", None)
    assert res.result["value"] == [1000, 1000]


def test_sys_exit_is_captured(warm):
    res = warm.run("import sys\nsys.exit(2)\n", None)
    assert res.status == "system_exit" and res.code_exit_status == 2


def test_os_exit_leaves_no_evidence(warm):
    res = warm.run("import os\nos._exit(0)\n", None)
    assert res.status == "no_evidence"


def test_no_state_leak_between_attempts(warm):
    first = warm.run(code("""
        import builtins
        builtins.LEAK = 1
        open('/tmp/leak.txt', 'w').write('x')
        open('/workspace/out/leak.txt', 'w').write('x')
        result = 'written'
    """), None)
    assert first.status == "ok"
    second = warm.run(code("""
        import builtins, os
        result = [hasattr(builtins, 'LEAK'), os.path.exists('/tmp/leak.txt'),
                  os.path.exists('/workspace/out/leak.txt')]
    """), None)
    assert second.result["value"] == [False, False, False]


def test_turkish_trap_is_logged(warm, csv_file):
    res = warm.run(code("""
        import pandas as pd
        df = pd.read_csv(DATA_PATH, sep=';', encoding='cp1254')
        df['Tutar'] = pd.to_numeric(df['Tutar'], errors='coerce')
        result = df['Tutar'].sum()
    """), csv_file)
    assert res.status == "ok"
    lost = [c for c in res.conversions if c.get("function") == "to_numeric"][0]
    assert lost["lost"] == 2 and lost["lost_samples"] == ["1.250,50", "850,00"]


def test_cold_mode_works(cold):
    res = cold.run("result = 42\n", None)
    assert res.status == "ok" and res.mode == "cold" and res.result["value"] == 42


def test_latency_warm_vs_cold(warm, cold):
    snippet = "import pandas as pd\nresult = int(pd.Series([1, 2, 3]).sum())\n"
    warm_times = [warm.run(snippet, None).timings.wall_s for _ in range(5)]
    cold_times = [cold.run(snippet, None).timings.wall_s for _ in range(5)]
    print(f"\nwarm median {statistics.median(warm_times):.2f}s  {['%.2f' % t for t in warm_times]}")
    print(f"cold median {statistics.median(cold_times):.2f}s  {['%.2f' % t for t in cold_times]}")
    assert statistics.median(warm_times) < statistics.median(cold_times)


def test_pinned_versions_match_data_team(warm):
    res = warm.run("result = 1\n", None)
    assert res.versions["pandas"] == "3.0.3"
    assert res.versions["pyarrow"] == "24.0.0"
    assert res.versions["openpyxl"] == "3.1.5"


def test_pyarrow_lowercases_turkish_i_like_the_answer_key(warm):
    # The data team's answer key was built with pandas 3 + pyarrow: 'İzmir' -> 'izmir'.
    res = warm.run("import pandas as pd\nresult = pd.Series(['İzmir']).str.lower()[0]\n", None)
    assert res.status == "ok", res.to_json(indent=2)
    assert res.result["value"] == "izmir"


def test_excel_and_several_input_files(warm, tmp_root):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("openpyxl")
    xlsx = tmp_root / "nüfus.xlsx"
    pd.DataFrame({"İl": ["İstanbul", "İzmir"], "Nüfus": [15754053, 4504185]}).to_excel(xlsx, index=False)
    other = tmp_root / "ek.csv"
    other.write_text("a\n1\n", encoding="utf-8")
    res = warm.run(code("""
        import os
        import pandas as pd
        df = pd.read_excel(DATA_PATH)
        result = [int(df['Nüfus'].sum()), [os.path.basename(p) for p in DATA_PATHS]]
    """), [xlsx, other])
    assert res.status == "ok", res.to_json(indent=2)
    assert res.result["value"] == [15754053 + 4504185, ["nüfus.xlsx", "ek.csv"]]
    assert any(c["function"] == "read_excel" for c in res.conversions)
