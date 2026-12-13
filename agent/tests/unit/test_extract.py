from trdabench.agent.extract import extract_code


def test_python_fence():
    ex = extract_code("Açıklama\n```python\nresult = 1\n```\nbitti")
    assert ex.method == "fenced_python" and ex.parse_ok and ex.code == "result = 1\n"
    assert ex.flags["assigns_result"] is True


def test_last_parsing_python_block_wins():
    reply = "```python\nresult = 1\n```\ntext\n```python\nresult = 2\n```"
    assert extract_code(reply).code == "result = 2\n"


def test_last_block_broken_takes_previous_good_one():
    reply = "```python\nresult = 1\n```\n```python\nresult = (\n```"
    ex = extract_code(reply)
    assert ex.code == "result = 1\n" and ex.parse_ok


def test_all_blocks_broken_returns_last_with_error():
    ex = extract_code("```python\nresult = (\n```")
    assert ex.method == "fenced_python" and not ex.parse_ok
    assert ex.syntax_error and ex.syntax_error["line"] == 1
    assert ex.code


def test_generic_fence():
    ex = extract_code("```\nimport pandas as pd\nresult = 3\n```")
    assert ex.method == "fenced_generic" and ex.parse_ok


def test_python_preferred_over_generic():
    ex = extract_code("```\nprint('x')\n```\n```py\nresult = 5\n```")
    assert ex.method == "fenced_python" and ex.code == "result = 5\n"


def test_unfenced_code():
    ex = extract_code("import pandas as pd\nresult = 4")
    assert ex.method == "unfenced" and ex.parse_ok


def test_prose_only_is_none():
    ex = extract_code("I cannot answer that question.")
    assert ex.method == "none" and ex.code == "" and not ex.found


def test_other_language_fence_is_none():
    assert extract_code("```bash\npip install x\n```").method == "none"


def test_crlf_and_turkish_text():
    reply = "```python\r\nimport pandas as pd\r\ndf = pd.read_csv(DATA_PATH)\r\nresult = df[df['Şehir'] == 'İstanbul']['Tutar'].sum()\r\n```\r\n"
    ex = extract_code(reply)
    assert ex.parse_ok and "\r" not in ex.code and "'İstanbul'" in ex.code
    assert ex.flags["uses_data_path"] is True


def test_unclosed_fence_accepted():
    ex = extract_code("```python\nresult = 7\n")
    assert ex.method == "fenced_python" and ex.unclosed_fence and ex.parse_ok


def test_flags_reassign_and_hardcoded_path():
    ex = extract_code("```python\nimport pandas as pd\nDATA_PATH = 'satis.csv'\ndf = pd.read_csv('veri/satis.xlsx')\n```")
    assert ex.flags["reassigns_data_path"] is True
    assert ex.flags["hardcoded_data_paths"] == ["satis.csv", "veri/satis.xlsx"]
    assert ex.flags["assigns_result"] is False


def test_flags_on_unparseable_code_use_regex():
    ex = extract_code("```python\nDATA_PATH = 'a.csv'\nresult = (\n```")
    assert not ex.parse_ok
    assert ex.flags["reassigns_data_path"] is True and ex.flags["hardcoded_data_paths"] == ["a.csv"]


def test_chart_path_is_not_a_data_path():
    ex = extract_code("```python\nimport matplotlib.pyplot as plt\nplt.savefig(f'{OUT_DIR}/chart.png')\nresult = 1\n```")
    assert ex.flags["hardcoded_data_paths"] == []
