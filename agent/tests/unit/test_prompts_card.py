import json
from pathlib import Path

import pytest

from trdabench.agent.card import CardError, load_card, render_card
from trdabench.agent.prompts import PROMPT_VERSION, files_block, system_prompt, user_prompt

TRAP_WORDS = ["decimal", "cp1254", "encoding", "İ", "thousands", "sep=", "locale", "utf", "latin", "dayfirst", "semicolon"]


def test_system_prompt_has_no_trap_hints():
    text = system_prompt(10, "512m").lower()
    for word in TRAP_WORDS:
        assert word.lower() not in text, word


def test_system_prompt_states_contract_and_limits():
    text = system_prompt(10, "512m")
    assert "`result`" in text and "DATA_PATH" in text and "OUT_DIR" in text
    assert "10 seconds" in text and "512 MB" in text and "pandas 3.0.3" in text
    assert "```python" in text
    assert PROMPT_VERSION


def test_question_is_byte_identical():
    question = "İzmir'in 2025 nüfusu kaç? (ç, ğ, ı, İ, ö, ş, ü — 1.250,50 TL)"
    text = user_prompt(question, [Path("a.csv")])
    assert question in text
    assert text.count(question) == 1


def test_files_block_names_files_and_types():
    assert "veri.xlsx (xlsx file)" in files_block([Path("x/veri.xlsx")])
    multi = files_block([Path("a.xlsx"), Path("b.csv")])
    assert "DATA_PATHS" in multi and "1. a.xlsx" in multi and "2. b.csv" in multi
    assert "none" in files_block([])


def test_feedback_and_previous_code_blocks():
    text = user_prompt("Soru?", [Path("a.csv")], feedback="KeyError: 'Tutar' (line 3)", previous_code="x = 1\n")
    assert "=== PREVIOUS ATTEMPT ===" in text and "x = 1" in text
    assert "KeyError: 'Tutar' (line 3)" in text
    assert text.index("Soru?") < text.index("PREVIOUS ATTEMPT")


def test_no_feedback_no_blocks():
    text = user_prompt("Soru?", [Path("a.csv")])
    assert "FEEDBACK" not in text and "PREVIOUS" not in text and "DATA CONTEXT" not in text


CARD = {
    "encoding": "cp1254",
    "columns": [
        {"name": "Şehir", "dtype": "object", "samples": ["İSTANBUL  ", "İZMİR", "Iğdır"]},
        {"name": "Tutar", "dtype": "object", "samples": [str(i) for i in range(30)]},
    ],
    "locale_flags": {"decimal_comma"},
}


def render(card, **kw):
    params = dict(max_chars=6000, max_list_items=10, max_value_chars=200)
    params.update(kw)
    return render_card(card, **params)


def test_render_dict_is_deterministic_and_shows_spaces():
    first, second = render(CARD), render(CARD)
    assert first.text == second.text and first.source == "dict"
    assert '"İSTANBUL  "' in first.text
    assert "- name: \"Şehir\"" in first.text
    assert "(+20 more)" in first.text
    assert 'locale_flags: ["decimal_comma"]' in first.text


def test_render_json_string_equals_dict():
    as_json = json.dumps({k: (sorted(v) if isinstance(v, set) else v) for k, v in CARD.items()}, ensure_ascii=False)
    assert render(as_json).text == render({k: (sorted(v) if isinstance(v, set) else v) for k, v in CARD.items()}).text
    assert render(as_json).source == "json"


def test_render_text_and_files(tmp_path):
    assert render("Ayraç: noktalı virgül").text == "Ayraç: noktalı virgül"
    md = tmp_path / "card.md"
    md.write_text("# Kart\nsatır", encoding="utf-8")
    assert render(str(md)).text == "# Kart\nsatır" and render(md).source == "file:card.md"
    js = tmp_path / "card.json"
    js.write_text(json.dumps({"a": 1}), encoding="utf-8")
    assert render(js).text == "a: 1"


def test_render_caps():
    long = render({"v": "x" * 500}, max_value_chars=50)
    assert "[+452 chars]" in long.text
    cut = render("y" * 100, max_chars=40)
    assert cut.truncated and "[card truncated: 60 more characters]" in cut.text


def test_empty_and_none_cards():
    assert render(None) is None
    assert render("   ") is None


def test_card_errors(tmp_path):
    with pytest.raises(CardError):
        load_card(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(CardError):
        load_card(bad)
    with pytest.raises(CardError):
        load_card(42)  # type: ignore[arg-type]
