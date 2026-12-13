"""Hand-written files in formats the profiler was not built on (EVDS, municipal open data, Kutay's example).

eval_unseen.py generates files from trap types the profiler already knows, so it cannot show what the
profiler misses. These cases come from real formats seen outside TÜİK. Each one was a gap first (listed in
data/docs/team_decisions.md, follow-up 5); keep adding a case whenever a new file shows a new gap.

Run from inside profiler/:  python -m pytest -q tests
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from profiler import context_card, profile  # noqa: E402

EXAMPLE = Path(__file__).resolve().parents[2] / "agent" / "examples" / "data" / "satis_ay_adlari.csv"


def write(tmp_path, name, text, encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def codes(path):
    return {f["code"] for f in profile(path)["findings"]}


def fact(path, code):
    return next(f["fact"] for f in profile(path)["findings"] if f["code"] == code)


# ------------------------------------------------------------------ 1. unit / scale line
MUNICIPAL_BIN_TL = """Belediye bütçe giderleri
(Bin TL)
Yıl;Personel;Mal ve hizmet;Yatırım
2019;1.234;5.678;910
2020;1.345;6.012;1.120
2021;1.456;;1.450
2022;1.789;7.345;2.010
2023;2.034;8.120;2.560
"""


def test_unit_line_above_table(tmp_path):
    p = write(tmp_path, "butce.csv", MUNICIPAL_BIN_TL)
    assert "UNIT_SCALE" in codes(p)
    assert "1.000 TL" in fact(p, "UNIT_SCALE")
    card = context_card(p)
    assert card["unit"] == "Bin TL"
    assert card["header_rows"] == 1 and card["n_rows"] == 5


def test_unit_in_column_name(tmp_path):
    p = write(tmp_path, "gelir.csv", "Yıl,Vergi geliri (Milyon TL),Nüfus\n2020,1520,5639076\n2021,1890,5663322\n2022,2410,5782285\n")
    assert "UNIT_SCALE" in codes(p)
    assert "1.000.000" in fact(p, "UNIT_SCALE")


def test_unit_without_scale_is_not_a_scale(tmp_path):
    p = write(tmp_path, "fiyat.csv", "Ürün fiyatları\n(TL/kg)\nÜrün;Fiyat\nDomates;28,5\nBiber;41,0\nPatlıcan;35,25\n")
    assert "UNIT_SCALE" not in codes(p)
    assert context_card(p)["unit"] == "TL/kg"


# ------------------------------------------------------------------ 2. EVDS dates DD-MM-YYYY
EVDS = """Tarih,TP DK USD A YTL
01-01-2025,35.3600
02-01-2025,35.4100
03-01-2025,35.3900
06-01-2025,35.4400
07-01-2025,35.4800
08-01-2025,
09-01-2025,35.5200
10-01-2025,35.5600
15-01-2025,35.6100
16-01-2025,35.6500
"""


def test_evds_dates_are_dates(tmp_path):
    p = write(tmp_path, "evds.csv", EVDS)
    assert "DATE_DMY" in codes(p)
    assert "DD-MM-YYYY" in fact(p, "DATE_DMY")
    assert "day-first" in context_card(p)["columns"]["A"]["dtype"]


def test_month_first_dates_are_not_called_day_first(tmp_path):
    p = write(tmp_path, "us.csv", "Date,Value\n01/13/2025,1\n01/14/2025,2\n01/15/2025,3\n")
    assert "DATE_MDY" in codes(p) and "DATE_DMY" not in codes(p)


# ------------------------------------------------------------------ 3. gaps in a time series
def test_missing_days_reported(tmp_path):
    p = write(tmp_path, "evds.csv", EVDS)
    f = fact(p, "SERIES_GAPS")
    assert "daily series from 2025-01-01 to 2025-01-16" in f
    assert "6 days are absent (4 Saturdays/Sundays, 2 weekdays)" in f
    assert "2025-01-13" in f


def test_empty_value_rows_reported(tmp_path):
    p = write(tmp_path, "evds.csv", EVDS)
    assert "08-01-2025" in fact(p, "SERIES_NO_VALUE")


def test_missing_months_reported(tmp_path):
    rows = "\n".join(f"2024-{m:02d};{100 + m}" for m in (1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12))
    p = write(tmp_path, "aylik.csv", "Dönem;Abone\n" + rows + "\n")
    f = fact(p, "SERIES_GAPS")
    assert "monthly" in f and "1 months are absent" in f and "2024-04" in f


def test_complete_series_has_no_gap(tmp_path):
    rows = "\n".join(f"2024-{m:02d};{100 + m}" for m in range(1, 13))
    p = write(tmp_path, "aylik.csv", "Dönem;Abone\n" + rows + "\n")
    assert "SERIES_GAPS" not in codes(p)


def test_transaction_dates_are_not_a_series():
    # sales on random days: days without a sale are not gaps
    assert "SERIES_GAPS" not in codes(EXAMPLE)


# ------------------------------------------------------------------ 4. empty cell in the first data row
def test_first_row_with_empty_values_is_data(tmp_path):
    p = write(tmp_path, "ilce.csv", "İlçe;Nüfus;Hane\nÇankaya;;\nKeçiören;938568;301442\nMamak;669465;210330\nEtimesgut;622209;198220\n")
    s = profile(p)["sheets"][0]
    assert s["header_rows"] == [1]
    assert [c["name"] for c in s["columns"]] == ["İlçe", "Nüfus", "Hane"]
    assert context_card(p)["n_rows"] == 4


def test_first_row_with_one_empty_cell_is_data(tmp_path):
    p = write(tmp_path, "ilce.csv", "İlçe;Nüfus;Hane;Okul\nÇankaya;;350123;210\nKeçiören;938568;301442;180\nMamak;669465;210330;140\n")
    assert profile(p)["sheets"][0]["header_rows"] == [1]


def test_evds_first_day_empty_is_data(tmp_path):
    p = write(tmp_path, "evds.csv", "Tarih,TP DK USD A YTL,TP DK EUR A YTL\n01-01-2025,,\n02-01-2025,35.41,36.90\n03-01-2025,35.39,36.80\n06-01-2025,35.44,36.70\n")
    s = profile(p)["sheets"][0]
    assert s["header_rows"] == [1] and s["columns"][0]["name"] == "Tarih"


def test_excel_subheader_band_stays_header(tmp_path):
    # TÜİK style: a second header row whose number columns are one merged, empty band
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in [["Zaman", "2023", "2024"], ["İkamet edilen yer", None, None], ["Toplam", 85372377, 85664944],
                ["Ankara", 5782285, 5803482], ["İzmir", 4479525, 4493242]]:
        ws.append(row)
    ws.merge_cells("B2:C2")
    p = tmp_path / "nufus.xlsx"
    wb.save(p)
    assert profile(p)["sheets"][0]["header_rows"] == [1, 2]


# ------------------------------------------------------------------ 5. dates written in Turkish
def test_written_turkish_dates_kutay_example():
    assert "DATE_TR_TEXT" in codes(EXAMPLE)
    assert "17 Eylül 2025 Çarşamba" in fact(EXAMPLE, "DATE_TR_TEXT")


def test_wrong_weekday_reported(tmp_path):
    # 17 Eylül 2025 is a Wednesday (Çarşamba), not a Thursday
    p = write(tmp_path, "t.csv", "Tarih,Adet\n17 Eylül 2025 Perşembe,3\n18 Eylül 2025 Perşembe,4\n19 Eylül 2025 Cuma,5\n")
    assert "1 of them name the wrong weekday" in fact(p, "DATE_TR_TEXT")


def test_month_and_year_only(tmp_path):
    p = write(tmp_path, "t.csv", "Dönem;Değer\nOcak 2025;10\nŞubat 2025;12\nMart 2025;9\n")
    assert "DATE_TR_TEXT" in codes(p)


def test_date_with_time(tmp_path):
    p = write(tmp_path, "hava.csv", "Zaman,İstasyon,PM10\n09.02.2017 20:00,Kadıköy,41\n09.02.2017 21:00,Kadıköy,44\n09.02.2017 22:00,Kadıköy,39\n")
    assert "DD.MM.YYYY HH:MM" in fact(p, "DATE_DMY")
