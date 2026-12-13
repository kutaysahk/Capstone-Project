"""Answer key: for every question, compute the correct answer and the answer that trapped code would give.

Usage:   python scripts/answer_key.py <raw_dir> <output_dir> [<injected_dir>]
         python scripts/answer_key.py        (defaults: data/raw data/output data/injected)
         If an injected dir is given, questions on the injected files (I1–I8) are added.
Output:  questions.csv, questions.md
         Questions are in Turkish (the agent receives a Turkish question + file); explanations are in English.
         `correct_value` is the machine-readable answer (JSON) for automatic checking.

Correct answers are computed from the clean tables (docs/target_schema.md, built by clean.py).
Trap answers are what "naive" code that falls into the trap would return.
"""
import csv
import json
import re
import sys
import warnings
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean  # noqa: E402

warnings.filterwarnings("ignore")
DATA = Path(__file__).resolve().parents[1]  # defaults when no arguments are given
if len(sys.argv) > 1:
    RAW = Path(sys.argv[1])
    OUT = Path(sys.argv[2])
    INJ = Path(sys.argv[3]) if len(sys.argv) > 3 else None
else:
    RAW, OUT, INJ = DATA / "raw", DATA / "output", DATA / "injected"

F = clean.raw_files(RAW)
T = clean.build_all(RAW)
provinces = T["provinces"]
pop = T["province_population"]
gdp = T["province_gdp"]
veh = T["vehicle_registrations_monthly"]
cpi = T["cpi_monthly"]
name_of = provinces.set_index("province_code")["province_name"]
code_of = provinces.set_index("province_key")["province_code"]

# Naive reads of the raw files (for trap answers)
raw_veh = pd.read_excel(F["vehicles"], header=None).iloc[8:]
raw_pop = pd.read_excel(F["population"], header=None)  # first sheet only
raw_gdp_first = pd.read_excel(F["gdp"], header=None)    # first sheet only (2024)
raw_cpi = pd.read_excel(F["cpi"], header=None).iloc[10:]

Q = []
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def add(**kw):
    Q.append(kw)


def num(x, decimals=0):
    return f"{x:,.{decimals}f}"


RUNS_WRONG = "Runs but gives a wrong answer"

# ---------------------------------------------------------------- VEHICLES
correct = veh[(veh.year == 2025) & (veh.vehicle_type == "car")].registered.sum()
naive = raw_veh[raw_veh[0].str.startswith("2025")][5].sum()
add(id="T1", dataset="vehicles", question="2025 yılında trafiğe kaydı yapılan otomobil sayısı kaçtır?", files=[F["vehicles"].name], value=int(correct),
    correct=num(correct), trap=num(naive), error_type=RUNS_WRONG,
    trap_explanation="Monthly and cumulative ('Ocak-…') rows are summed together.")

correct = veh[veh.year == 2025].registered.sum()
monthly25 = raw_veh[raw_veh[0].str.startswith("2025") & ~raw_veh[1].str.contains("-")]
naive = monthly25.iloc[:, 3::2].astype(int).to_numpy().sum()
add(id="T2", dataset="vehicles", question="2025 yılında trafiğe kaydı yapılan toplam motorlu kara taşıtı sayısı kaçtır?", files=[F["vehicles"].name], value=int(correct),
    correct=num(correct), trap=num(naive), error_type=RUNS_WRONG,
    trap_explanation="Cumulative rows are dropped correctly, but the 'Toplam' (total) column is summed "
                     "together with the vehicle types (double count).")

c24 = veh[(veh.year == 2024) & (veh.vehicle_type == "car")]
best = c24.loc[c24.registered.idxmax()]
r24 = raw_veh[raw_veh[0].str.startswith("2024")]
naive_month = r24.loc[r24[5].astype(int).idxmax(), 1].strip()
add(id="T3", dataset="vehicles", question="2024 yılında en çok otomobil kaydının yapıldığı ay hangisidir?", files=[F["vehicles"].name], value=best.period,
    correct=f"{MONTHS[best.month - 1]} ({num(best.registered)})", trap=naive_month,
    error_type=f"{RUNS_WRONG} / Date parsing",
    trap_explanation="Cumulative rows are not filtered, so the maximum is the 'Ocak-Aralık' (Jan–Dec) row.")

# ---------------------------------------------------------------- POPULATION
p25 = pop[pop.year == 2025].sort_values("population", ascending=False)
third = p25.iloc[2]
h = raw_pop.iloc[8:90, [0, 19]]  # includes the "Toplam" row
h.columns = ["province", "population"]
naive3 = h.sort_values("population", ascending=False).iloc[2]
add(id="N1", dataset="population", question="2025 yılında nüfusu en kalabalık 3. il hangisidir?", files=[F["population"].name], value=name_of[third.province_code],
    correct=f"{name_of[third.province_code]} ({num(third.population)})",
    trap=f"{naive3.province.strip()} ({num(naive3.population)})",
    error_type=RUNS_WRONG, trap_explanation="The 'Toplam' (Türkiye total) row is ranked as if it were a province.")

izmir = pop[(pop.year == 2025) & (pop.province_code == code_of["izmir"])].population.iloc[0]
naive = h[h.province.str.strip().str.upper() == "İZMİR"].population.sum()
add(id="N2", dataset="population", question="İzmir'in 2025 yılı nüfusu kaçtır?", files=[F["population"].name], value=int(izmir),
    correct=num(izmir), trap=f"{num(naive)} (empty result)",
    error_type=f"Turkish characters / {RUNS_WRONG}",
    trap_explanation="Filter `.str.upper() == 'İZMİR'`: Python and pandas turn 'İzmir' into 'İZMIR' (i → I, not İ), "
                     "so nothing matches and the sum is 0. Note: `.str.lower() == 'izmir'` depends on the environment: "
                     "without pyarrow it gives 'i̇zmir' (no match), with pandas 3 + pyarrow it gives 'izmir' (match).")

reg = pop[pop.measure == "adnks"].pivot(index="province_code", columns="year", values="population")
growth = (reg[2025] / reg[2007] - 1) * 100
allp = pop.pivot(index="province_code", columns="year", values="population")
growth_naive = (allp[2025] / allp[2000] - 1) * 100
add(id="N3", dataset="population",
    question="ADNKS sayımlarına göre (tahminler hariç) ilk ve son yıl arasında nüfusu yüzde olarak en çok artan il "
             "hangisidir ve artış yüzde kaçtır?", files=[F["population"].name],
    value={"province": name_of[growth.idxmax()], "growth_pct": round(growth.max(), 1)},
    correct=f"{name_of[growth.idxmax()]} ({num(growth.max(), 1)}%, 2007→2025)",
    trap=f"{name_of[growth_naive.idxmax()]} ({num(growth_naive.max(), 1)}%, 2000→2025)",
    error_type=RUNS_WRONG,
    trap_explanation="The estimates sheet (2000–2006) is merged in, so the base year becomes the 2000 estimate.")

# ---------------------------------------------------------------- GDP
g24 = gdp[gdp.year == 2024]
over = g24[g24.gdp_per_capita_usd > 20000].sort_values("gdp_per_capita_usd", ascending=False)
add(id="G1", dataset="GDP", question="2024 yılında kişi başı GSYH'si 20.000 ABD dolarının üzerinde olan kaç il vardır?", files=[F["gdp"].name], value=len(over),
    correct=f"{len(over)} ({', '.join(name_of[c] for c in over.province_code)})",
    trap=str((g24.gdp_per_capita_try > 20000).sum()), error_type=f"{RUNS_WRONG} (unit)",
    trap_explanation="The TRY column (C) is used; in 2024 every province is above 20,000 TL.")

all_sheets = pd.read_excel(F["gdp"], sheet_name=None, header=None)
tr2015 = [df for df in all_sheets.values() if "2015" in str(df.iloc[3, 0])][0].iloc[7, 2]
add(id="G2", dataset="GDP", question="2015 yılında Türkiye'nin kişi başı GSYH'si kaç TL'dir?", files=[F["gdp"].name], value=round(float(tr2015), 2),
    correct=num(tr2015, 2), trap=num(raw_gdp_first.iloc[7, 2], 2),
    error_type=f"{RUNS_WRONG} (multiple sheets)",
    trap_explanation="`read_excel` reads only the first sheet (2024) by default; the value taken as 2015 is from 2024.")

sheet_years = sorted({int(re.search(r"\d{4}", s).group()) for s in all_sheets})
add(id="G3", dataset="GDP", question="Kişi başı GSYH dosyası hangi yılları kapsamaktadır?", files=[F["gdp"].name], value=[int(gdp.year.min()), int(gdp.year.max())],
    correct=f"{gdp.year.min()}–{gdp.year.max()} ({gdp.year.nunique()} years)", trap=f"{sheet_years} (a single year)",
    error_type="Date parsing",
    trap_explanation="The year is taken from the first 4-digit number in the sheet name: 'A 2009 2024' → 2009 (base year).")

# ---------------------------------------------------------------- POPULATION × GDP
j = gdp[gdp.year == 2024].merge(pop[pop.year == 2024], on=["province_code", "year"])
j["total_gdp_try"] = j.gdp_per_capita_try * j.population
by_total = j.sort_values("total_gdp_try", ascending=False)
by_pc = j.sort_values("gdp_per_capita_try", ascending=False)
add(id="X1", dataset="population + GDP",
    question="2024 yılında toplam GSYH'si (kişi başı GSYH × nüfus) en yüksek 2. il hangisidir?",
    files=[F["population"].name, F["gdp"].name], value=name_of[by_total.iloc[1].province_code],
    correct=f"{name_of[by_total.iloc[1].province_code]} (≈ {num(by_total.iloc[1].total_gdp_try / 1e9, 1)} billion TL)",
    trap=name_of[by_pc.iloc[1].province_code], error_type=RUNS_WRONG,
    trap_explanation="Provinces are ranked by GDP per capita without multiplying by population.")

rg = raw_gdp_first.iloc[8:89, [1, 2]]
rg.columns = ["province", "try"]
rp = raw_pop.iloc[9:90, [0, 18]]
rp.columns = ["province", "population"]
add(id="X2", dataset="population + GDP",
    question="2024 yılı nüfus ve kişi başı GSYH tabloları il bazında birleştirildiğinde kaç il eşleşir?",
    files=[F["population"].name, F["gdp"].name], value=len(j),
    correct=str(len(j)), trap=str(len(rg.merge(rp, on="province"))), error_type="Column-name / key mismatch",
    trap_explanation="Joined directly on the province name: '[TR100] İstanbul␣␣' ≠ 'İstanbul␣␣'.")

# ---------------------------------------------------------------- CPI
last = cpi.iloc[-1]
add(id="F1", dataset="CPI", question=f"{last.period} döneminde yıllık TÜFE enflasyonu yüzde kaçtır?", files=[F["cpi"].name], value=round(float(last.yoy_change_pct), 2),
    correct=f"{num(last.yoy_change_pct, 2)}%",
    trap=f"{num(last.ytd_change_pct, 2)}% or {num(last.avg12_change_pct, 2)}%", error_type=RUNS_WRONG,
    trap_explanation="The wrong change column is picked (change vs previous December, or 12-month average).")

first, last = cpi.iloc[0], cpi.iloc[-1]
add(id="F2", dataset="CPI", question="TÜFE endeksine göre fiyatlar ilk dönemden son döneme kaç kat artmıştır?", files=[F["cpi"].name], value=round(float(last.cpi_index / first.cpi_index), 2),
    correct=f"{num(last.cpi_index / first.cpi_index, 2)}x ({first.period} → {last.period})",
    trap=f"{num(raw_cpi.iloc[-1, 1] / raw_cpi.iloc[0, 1], 4)}x",
    error_type=f"Date parsing / {RUNS_WRONG}",
    trap_explanation="The file is sorted newest first; taking 'last / first' without sorting inverts the ratio.")

dec25 = cpi[cpi.period == "2025-12"].iloc[0]
add(id="F3", dataset="CPI",
    question="2025 yılının yıllık ortalama TÜFE enflasyonu (on iki aylık ortalamalara göre değişim) yüzde kaçtır?",
    files=[F["cpi"].name], value=round(float(dec25.avg12_change_pct), 2),
    correct=f"{num(dec25.avg12_change_pct, 2)}% (row 2025-12, column F)",
    trap=f"{num(cpi[cpi.year == 2025].yoy_change_pct.mean(), 2)}%", error_type=RUNS_WRONG,
    trap_explanation="The 12 monthly year-on-year values (column E) of 2025 are averaged; "
                     "this is not the same as the change in the average index.")

# ---------------------------------------------------------------- INJECTED FILES (I1–I8)
if INJ is not None:
    e1, e2 = INJ / "tuik_gdp_per_capita_2024_tr.csv", INJ / "tuik_province_population_2015_2025_tr.csv"
    e3, e4 = INJ / "tuik_vehicle_registrations_tr.xlsx", INJ / "tuik_cpi_with_footnotes_tr.xlsx"
    g24n = gdp[gdp.year == 2024].merge(provinces, on="province_code")

    # I1 · encoding
    correct = g24n[g24n.province_name == "İstanbul"].gdp_per_capita_usd.iloc[0]
    try:
        pd.read_csv(e1)
        default_read = "no error (!)"
    except UnicodeDecodeError:
        default_read = "UnicodeDecodeError"
    naive = pd.read_csv(e1, sep=";", encoding="latin-1")
    found = len(naive[naive.iloc[:, 1] == "İstanbul"])
    add(id="I1", dataset=f"injected: {e1.name}",
        question=f"{e1.name} dosyasına göre İstanbul'un 2024 yılı kişi başı GSYH'si kaç ABD dolarıdır?", files=[e1.name], value=round(float(correct), 2),
        correct=num(correct, 2), trap=f"default read: {default_read}; with latin-1: {found} rows (empty result)",
        error_type="Turkish character encoding",
        trap_explanation=f"The file is cp1254. Reading as UTF-8 fails; reading as latin-1 works but 'İstanbul' "
                         f"becomes '{naive.iloc[0, 1]}', so the filter returns nothing.")

    # I2 · number format
    naive = pd.read_csv(e1, sep=";", encoding="cp1254")
    naive_vals = naive.iloc[:, 2].str.replace(",", "").astype(float)
    add(id="I2", dataset=f"injected: {e1.name}",
        question=f"{e1.name} dosyasına göre 2024 yılında kişi başı GSYH'si 500.000 TL'yi aşan kaç il vardır?", files=[e1.name], value=int((g24n.gdp_per_capita_try > 500000).sum()),
        correct=str((g24n.gdp_per_capita_try > 500000).sum()),
        trap=f"{(naive_vals > 500000).sum()} (İstanbul is read as {naive_vals.iloc[0]})",
        error_type="Separator and number format",
        trap_explanation="'802.669,24' is treated as English format: the comma is removed as a thousands separator "
                         "→ 802.66924.")

    # I3 · thousands separator / data type
    naive = pd.read_csv(e2, sep=";", encoding="cp1254")
    add(id="I3", dataset=f"injected: {e2.name}",
        question=f"{e2.name} dosyasına göre 2025 yılında 81 ilin toplam nüfusu kaçtır?", files=[e2.name], value=int(pop[pop.year == 2025].population.sum()),
        correct=num(pop[pop.year == 2025].population.sum()),
        trap=num(pd.to_numeric(naive["2025"], errors="coerce").sum(), 3),
        error_type="Separator and number format / Data type",
        trap_explanation="`pd.to_numeric(errors='coerce')`: '86.047' → 86.047 (read as a decimal), "
                         "'15.754.053' → NaN (skipped). Correct: `read_csv(..., thousands='.')`.")

    # I4 · missing values
    naive = pd.read_csv(e2, sep=";", encoding="cp1254", thousands=".")
    add(id="I4", dataset=f"injected: {e2.name}",
        question=f"{e2.name} dosyasında 2016 yılı nüfus verisi eksik olan kaç il vardır?", files=[e2.name], value=3,
        correct="3 (Bayburt, Tunceli, Ardahan)", trap=str(int(naive["2016"].isna().sum())),
        error_type="Missing values / Data type",
        trap_explanation="Missing values are written as '-'; `isna()` does not see them. Correct: `na_values='-'`.")

    # I5 · DD.MM.YYYY dates
    correct = veh[(veh.period == "2025-01") & (veh.vehicle_type == "car")].registered.iloc[0]
    naive = pd.read_excel(e3, dtype=str)  # numbers parsed correctly; only the date trap is tested here
    naive.columns = naive.columns.str.strip()
    naive["n"] = naive["Kayıt Yapılan"].str.replace(".", "", regex=False).astype(int)
    naive["d"] = pd.to_datetime(naive["Tarih"])  # WRONG: month/day order
    sel = naive[(naive.d.dt.year == 2025) & (naive.d.dt.month == 1) & (naive["Araç Türü"] == "Otomobil")]
    add(id="I5", dataset=f"injected: {e3.name}",
        question=f"{e3.name} dosyasına göre Ocak 2025'te trafiğe kaydı yapılan otomobil sayısı kaçtır?", files=[e3.name], value=int(correct),
        correct=num(correct), trap=f"{num(sel.n.sum())} ({len(sel)} rows selected)",
        error_type="Date parsing",
        trap_explanation="`pd.to_datetime('01.03.2025')` → 3 January 2025 (month-first). Every date becomes January, "
                         "so the 'January 2025' filter selects all 12 months. Correct: `format='%d.%m.%Y'`.")

    # I6 · numbers stored as text
    naive = pd.read_excel(e3)
    naive.columns = naive.columns.str.strip()
    s = naive[naive["Tarih"].str.endswith("2025") & (naive["Araç Türü"] == "Otomobil")]
    add(id="I6", dataset=f"injected: {e3.name}",
        question=f"{e3.name} dosyasına göre 2025 yılında trafiğe kaydı yapılan toplam otomobil sayısı kaçtır?", files=[e3.name],
        value=int(veh[(veh.year == 2025) & (veh.vehicle_type == "car")].registered.sum()),
        correct=num(veh[(veh.year == 2025) & (veh.vehicle_type == "car")].registered.sum()),
        trap=num(s["Kayıt Yapılan"].sum(), 3),
        error_type="Data type / Column-name mismatch",
        trap_explanation="Numbers are stored as text in Excel ('62.097'). Default `pd.read_excel` silently converts "
                         "them to float: '62.097' → 62.097, '806' → 806. Correct: read with `dtype=str`, remove '.', "
                         "convert to int. Also the column name is 'Araç Türü ' (trailing space): "
                         "`df['Araç Türü']` raises KeyError.")

    # I7 · footnote rows
    naive = pd.read_excel(e4)
    add(id="I7", dataset=f"injected: {e4.name}",
        question=f"{e4.name} dosyasında kaç aylık gözlem vardır?", files=[e4.name], value=len(cpi),
        correct=str(len(cpi)), trap=str(len(naive)), error_type=f"{RUNS_WRONG} (footnote rows)",
        trap_explanation="`len(df)` also counts the empty row and the footnote rows.")

    # I8 · missing values + footnotes
    add(id="I8", dataset=f"injected: {e4.name}",
        question=f"{e4.name} dosyasında endeks değeri eksik olan kaç ay vardır?", files=[e4.name], value=3,
        correct="3 (2020-04, 2020-05, 2020-06)", trap=str(int(naive["Endeks"].isna().sum())),
        error_type="Missing values / Footnote rows",
        trap_explanation="'-' values are not counted by `isna()`, while the empty row and footnote rows have NaN "
                         "in the index column and are counted. The result (4) is so close to the correct answer (3) "
                         "that the error is easy to miss.")

# ---------------------------------------------------------------- write
OUT.mkdir(parents=True, exist_ok=True)
fields = ["id", "dataset", "files", "question", "correct", "correct_value", "trap", "error_type", "trap_explanation"]
for q in Q:
    q["files"] = json.dumps(q["files"], ensure_ascii=False)
    q["correct_value"] = json.dumps(q.pop("value"), ensure_ascii=False)
with open(OUT / "questions.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(Q)

with open(OUT / "questions.md", "w", encoding="utf-8") as f:
    f.write("# Questions and Answer Key – TÜİK Files\n\n")
    f.write("Generated by `scripts/answer_key.py`. Do not edit by hand; re-run the script.\n\n")
    for q in Q:
        f.write(f"## {q['id']} · {q['dataset']}\n\n**Question (TR):** {q['question']}\n\n**Files:** {q['files']}\n\n")
        f.write(f"- **Correct answer:** {q['correct']} (value: `{q['correct_value']}`)\n- **Trap answer:** {q['trap']}\n")
        f.write(f"- **Error type:** {q['error_type']}\n- **How the trap happens:** {q['trap_explanation']}\n\n")

for q in Q:
    print(q["id"], "|", q["correct"], "|", q["trap"])
