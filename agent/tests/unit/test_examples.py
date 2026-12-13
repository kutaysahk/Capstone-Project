"""The example generator is deterministic and writes the intended traps."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("make_examples", REPO / "examples" / "make_examples.py")
make_examples = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_examples)


def test_deterministic(tmp_path):
    a = make_examples.write_examples(tmp_path / "a")
    b = make_examples.write_examples(tmp_path / "b")
    for x, y in zip(a, b):
        assert x.read_bytes() == y.read_bytes()


def test_traps_present(tmp_path):
    dirty, clean, months = make_examples.write_examples(tmp_path)
    raw = dirty.read_bytes()
    try:
        raw.decode("utf-8")
        decodes_as_utf8 = True
    except UnicodeDecodeError:
        decodes_as_utf8 = False
    assert not decodes_as_utf8, "dirty file must be cp1254, not UTF-8"
    text = raw.decode("cp1254")
    assert text.splitlines()[0] == "Müşteri;Şehir;Bölge;Ürün;Adet;Tutar;Tarih"
    assert "İSTANBUL" in text
    assert any("." in line.split(";")[5] and "," in line.split(";")[5] for line in text.splitlines()[1:])
    assert clean.read_text(encoding="utf-8").splitlines()[0].startswith("Müşteri,Şehir")
    assert any(m in months.read_text(encoding="utf-8") for m in make_examples.MONTHS_TR)


def test_tr_number_format():
    assert make_examples.tr_number(1250.5) == "1.250,50"
    assert make_examples.tr_number(850) == "850,00"
