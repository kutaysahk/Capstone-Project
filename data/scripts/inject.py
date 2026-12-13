"""Inject error types that the raw files do not contain naturally into COPIES of the data.

Usage:   python scripts/inject.py <raw_dir> <injected_dir>
         python scripts/inject.py            (defaults: data/raw data/injected)
Output:  4 injected files + injection_log.csv

Raw files are never modified. Copies are built from the clean tables (clean.py),
so the correct answers can always be computed from clean data.
The injected files deliberately keep Turkish column names, Turkish number/date formats
and Turkish values: these are the traps.
To switch an injection off, set it to False in ENABLED.
"""
import csv
import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean  # noqa: E402

ENABLED = {"E1": True, "E2": True, "E3": True, "E4": True}

# Fixed choices (not random), so every run produces identical files.
E2_MISSING_YEAR = 2016
E2_MISSING_PROVINCES = ["Bayburt", "Tunceli", "Ardahan"]
E4_MISSING_PERIODS = ["2020-04", "2020-05", "2020-06"]
E4_FOOTNOTES = ["Kaynak: TÜİK, Tüketici Fiyat Endeksi", "(-) Veri yok", "Not: Temel yıl 2025=100"]
VEHICLE_TYPE_TR = {"car": "Otomobil", "minibus": "Minibüs", "bus": "Otobüs", "small_truck": "Kamyonet",
                   "truck": "Kamyon", "motorcycle": "Motosiklet", "special_purpose": "Özel Amaçlı",
                   "tractor": "Traktör"}

LOG = []


def log(file, error_type, location, action, original_example, injected_example):
    LOG.append({"file": file, "error_type": error_type, "location": location, "action": action,
                "original_example": original_example, "injected_example": injected_example})


def tr_number(x, decimals=0):
    """1234567.891 -> '1.234.567,89' (Turkish format)."""
    s = f"{x:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def write_tr_csv(path, header, rows):
    """cp1254 encoding + ';' separator + Windows line endings."""
    with open(path, "w", encoding="cp1254", newline="") as f:
        w = csv.writer(f, delimiter=";", lineterminator="\r\n")
        w.writerow(header)
        w.writerows(rows)


def e1_gdp(t, out):
    name = "tuik_gdp_per_capita_2024_tr.csv"
    g = t["province_gdp"].query("year == 2024").merge(t["provinces"], on="province_code")
    rows = [[r.province_code, r.province_name, tr_number(r.gdp_per_capita_try, 2), tr_number(r.gdp_per_capita_usd, 2)]
            for r in g.itertuples()]
    write_tr_csv(out / name, ["İBBS-3 Kodu", "İl Adı", "Kişi Başı GSYH (TL)", "Kişi Başı GSYH ($)"], rows)
    ist = g[g.province_name == "İstanbul"].iloc[0]
    log(name, "Turkish character encoding", "whole file", "saved as cp1254", "UTF-8", "cp1254")
    log(name, "Separator and number format", "whole file", "separator ';', decimal ',', thousands '.'",
        f"{ist.gdp_per_capita_try}", tr_number(ist.gdp_per_capita_try, 2))
    log(name, "Column-name mismatch", "header row", "Turkish column names with spaces and parentheses",
        "gdp_per_capita_try", "Kişi Başı GSYH (TL)")


def e2_population(t, out):
    name = "tuik_province_population_2015_2025_tr.csv"
    p = t["province_population"].query("year >= 2015").merge(t["provinces"], on="province_code")
    wide = p.pivot(index="province_name", columns="year", values="population")
    wide = wide.loc[t["provinces"].province_name]  # province order: by İBBS-3 code
    years = list(wide.columns)
    rows = []
    for prov, r in wide.iterrows():
        row = [prov]
        for y in years:
            if y == E2_MISSING_YEAR and prov in E2_MISSING_PROVINCES:
                row.append("-")
                log(name, "Missing values", f"{prov} / {y}", "value replaced with '-'", tr_number(r[y]), "-")
            else:
                row.append(tr_number(r[y]))
        rows.append(row)
    write_tr_csv(out / name, ["İl"] + [str(y) for y in years], rows)
    log(name, "Turkish character encoding", "whole file", "saved as cp1254", "UTF-8", "cp1254")
    log(name, "Separator and number format", "all number cells", "separator ';', thousands separator '.'",
        str(wide.loc["İstanbul", 2025]), tr_number(wide.loc["İstanbul", 2025]))


def e3_vehicles(t, out):
    name = "tuik_vehicle_registrations_tr.xlsx"
    d = t["vehicle_registrations_monthly"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Taşıt Kayıt"
    ws.append(["Tarih", "Araç Türü ", "Kayıt Yapılan", "Kaydı Silinen"])
    for r in d.itertuples():
        ws.append([f"01.{r.month:02d}.{r.year}", VEHICLE_TYPE_TR[r.vehicle_type],
                   tr_number(r.registered), tr_number(r.deregistered)])
    for row in ws.iter_rows(min_row=2):  # numbers and dates stored as TEXT
        for c in row:
            c.data_type = "s"
            c.number_format = "@"
    wb.save(out / name)
    log(name, "Date parsing", "Tarih column", "period converted to DD.MM.YYYY text", "2025-03", "01.03.2025")
    log(name, "Data type", "Kayıt Yapılan, Kaydı Silinen",
        "numbers stored as TEXT with Turkish thousands separator", "62097", "'62.097' (text)")
    log(name, "Column-name mismatch", "Araç Türü column", "trailing space added to column name",
        "Araç Türü", "'Araç Türü '")


def e4_cpi(t, out):
    name = "tuik_cpi_with_footnotes_tr.xlsx"
    d = t["cpi_monthly"].sort_values("period", ascending=False)  # newest first, as in the raw file
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TÜFE"
    ws.append(["Dönem", "Endeks", "Aylık Değişim (%)", "Yılbaşına Göre Değişim (%)",
               "Yıllık Değişim (%)", "12 Aylık Ortalama Değişim (%)"])
    for r in d.itertuples():
        index_value = "-" if r.period in E4_MISSING_PERIODS else r.cpi_index
        if index_value == "-":
            log(name, "Missing values", f"{r.period} / Endeks", "value replaced with '-'", str(r.cpi_index), "-")
        ws.append([r.period, index_value, r.mom_change_pct, r.ytd_change_pct, r.yoy_change_pct, r.avg12_change_pct])
    ws.append([])
    for note in E4_FOOTNOTES:
        ws.append([note])
    wb.save(out / name)
    log(name, "Footnote rows", "below the table", f"1 empty row + {len(E4_FOOTNOTES)} footnote rows added",
        "-", " | ".join(E4_FOOTNOTES))


if __name__ == "__main__":
    data_dir = Path(__file__).resolve().parents[1]  # defaults when no arguments are given
    raw_dir = sys.argv[1] if len(sys.argv) > 1 else str(data_dir / "raw")
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else data_dir / "injected"
    out.mkdir(parents=True, exist_ok=True)
    tables = clean.build_all(raw_dir)
    for code, fn in [("E1", e1_gdp), ("E2", e2_population), ("E3", e3_vehicles), ("E4", e4_cpi)]:
        if ENABLED[code]:
            fn(tables, out)
    with open(out / "injection_log.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(LOG[0]))
        w.writeheader()
        w.writerows(LOG)
    for p in sorted(out.iterdir()):
        print(f"{p.name}: {p.stat().st_size / 1024:.1f} KB")
    print(f"{len(LOG)} injections logged")
