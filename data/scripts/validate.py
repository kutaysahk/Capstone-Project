"""Validate the clean tables in clean/ against the raw TÜİK files.

Usage:   python scripts/validate.py <raw_dir> <clean_dir>
         python scripts/validate.py          (defaults: data/raw data/clean)
Exit code 0 if every check passes, 1 otherwise.

The raw files are read here with openpyxl, independently of clean.py,
so a bug in clean.py cannot hide itself.
"""
import sys
import warnings
from pathlib import Path

import openpyxl
import pandas as pd

warnings.filterwarnings("ignore")
DATA = Path(__file__).resolve().parents[1]  # defaults when no arguments are given
RAW, CLEAN = (Path(sys.argv[1]), Path(sys.argv[2])) if len(sys.argv) > 2 else (DATA / "raw", DATA / "clean")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def raw_sheets(code):
    path = next(p for p in RAW.glob("*.xlsx") if code in p.name)
    return openpyxl.load_workbook(path, data_only=True).worksheets


def rows(ws, first_row):
    return [r for r in ws.iter_rows(min_row=first_row, values_only=True) if r[0] is not None]


def months_between(first, last):
    return pd.period_range(first, last, freq="M").strftime("%Y-%m").tolist()


provinces = pd.read_csv(CLEAN / "provinces.csv")
pop = pd.read_csv(CLEAN / "province_population.csv")
gdp = pd.read_csv(CLEAN / "province_gdp.csv")
veh = pd.read_csv(CLEAN / "vehicle_registrations_monthly.csv")
cpi = pd.read_csv(CLEAN / "cpi_monthly.csv")

# ---------------------------------------------------------------- provinces
print("\n== provinces")
check("81 rows", len(provinces) == 81, f"{len(provinces)} rows")
for col in ["province_code", "province_name", "province_key"]:
    check(f"{col} is unique", provinces[col].is_unique)
check("province_key is ASCII lowercase", provinces.province_key.str.fullmatch(r"[a-z]+").all())

# ---------------------------------------------------------------- population
print("\n== province_population")
check("no duplicate (province_code, year)", not pop.duplicated(["province_code", "year"]).any())
check("every province has 26 years (2000–2025)",
      (pop.groupby("province_code").year.nunique() == 26).all() and pop.year.min() == 2000 and pop.year.max() == 2025)
check("measure = estimate for 2000–2006, adnks for 2007–2025",
      ((pop.year <= 2006) == (pop.measure == "estimate")).all())
check("all province codes exist in provinces", pop.province_code.isin(provinces.province_code).all())
diff = {}
for ws in raw_sheets("ADNKS_T30"):
    header = [str(x).strip() for x in next(ws.iter_rows(min_row=7, max_row=7, values_only=True))]
    total = next(ws.iter_rows(min_row=9, max_row=9, values_only=True))
    assert str(total[0]).strip() == "Toplam"
    for i, y in enumerate(header[1:], start=1):
        diff[int(y)] = int(pop[pop.year == int(y)].population.sum() - total[i])
reg = {y: d for y, d in diff.items() if y >= 2007}
est = {y: d for y, d in diff.items() if y < 2007}
check(f"ADNKS years: sum of 81 provinces = raw 'Toplam' row exactly ({len(reg)} years)",
      len(reg) == 19 and all(d == 0 for d in reg.values()), str({y: d for y, d in reg.items() if d}) if any(reg.values()) else "")
# Known property of the RAW data: TÜİK rounds the province estimates and the Türkiye estimate separately.
check(f"estimate years: sum of 81 provinces within ±10 persons of 'Toplam' ({len(est)} years, known raw rounding)",
      len(est) == 7 and all(abs(d) <= 10 for d in est.values()), f"differences: {est}")

# ---------------------------------------------------------------- GDP
print("\n== province_gdp")
check("810 rows, 81 provinces × 10 years (2015–2024)",
      len(gdp) == 810 and (gdp.groupby("year").province_code.nunique() == 81).all()
      and sorted(gdp.year.unique()) == list(range(2015, 2025)))
check("no missing or non-positive values", (gdp[["gdp_per_capita_try", "gdp_per_capita_usd"]] > 0).all().all())
ratio = gdp.assign(r=gdp.gdp_per_capita_try / gdp.gdp_per_capita_usd).groupby("year").r
spread = (ratio.max() / ratio.min() - 1).max()
check("TRY/USD ratio is the same for every province within a year (same exchange rate)", spread < 1e-6,
      f"max relative spread {spread:.2e}")
bad = []
for ws in raw_sheets("UH_BH_KISI_BASI"):
    year = int(str(next(ws.iter_rows(min_row=4, max_row=4, values_only=True))[0]).split(":")[1])
    raw = {str(r[1]).split("]")[0][1:]: (r[2], r[3]) for r in rows(ws, 9)}
    sub = gdp[gdp.year == year].set_index("province_code")
    for code, (t, u) in raw.items():
        if abs(sub.loc[code, "gdp_per_capita_try"] - t) > 1e-6 or abs(sub.loc[code, "gdp_per_capita_usd"] - u) > 1e-6:
            bad.append(f"{year} {code}")
check("every value equals the raw cell (all 10 sheets)", not bad, ", ".join(bad[:5]))

# ---------------------------------------------------------------- vehicles
print("\n== vehicle_registrations_monthly")
periods = sorted(veh.period.unique())
check("no gaps in months", periods == months_between(periods[0], periods[-1]),
      f"{periods[0]} – {periods[-1]}, {len(periods)} months")
check("8 vehicle types every month", (veh.groupby("period").vehicle_type.nunique() == 8).all())
check("no duplicate (period, vehicle_type)", not veh.duplicated(["period", "vehicle_type"]).any())
raw_rows = rows(raw_sheets("MOTORLU_KARA_TASIT_KAYDI")[0], 9)
monthly = {r[0].strip(): r for r in raw_rows if "-" not in r[1]}
cumulative = {(r[0].strip(), r[1].strip()): r for r in raw_rows if "-" in r[1]}
by_month = veh.groupby("period")[["registered", "deregistered"]].sum()
bad = [p for p, r in monthly.items() if (by_month.loc[p, "deregistered"], by_month.loc[p, "registered"]) != (r[2], r[3])]
check(f"sum of 8 types = raw 'Toplam' columns, every month ({len(monthly)} months)", len(monthly) == 262 and not bad,
      ", ".join(bad[:5]))
# Every cumulative row "Ocak-<month>" must equal the running total from January.
bad = []
cum = by_month.copy()
cum["year"] = cum.index.str[:4]
cum = cum.groupby("year")[["registered", "deregistered"]].cumsum()
for (p, label), r in cumulative.items():
    if (cum.loc[p, "deregistered"], cum.loc[p, "registered"]) != (r[2], r[3]):
        bad.append(f"{p} {label}")
check(f"running totals = raw cumulative rows ({len(cumulative)} rows)", len(cumulative) == 240 and not bad,
      ", ".join(bad[:5]))

# ---------------------------------------------------------------- CPI
print("\n== cpi_monthly")
periods = cpi.period.tolist()
check("no gaps in months, sorted ascending", periods == months_between(periods[0], periods[-1]),
      f"{periods[0]} – {periods[-1]}, {len(periods)} months")
check("2025 average index = 100 (base year)", abs(cpi[cpi.year == 2025].cpi_index.mean() - 100) < 0.01,
      f"{cpi[cpi.year == 2025].cpi_index.mean():.4f}")
c = cpi.set_index("period")
mom = (c.cpi_index / c.cpi_index.shift(1) - 1) * 100
yoy = (c.cpi_index / c.cpi_index.shift(12) - 1) * 100
d_mom = (mom - c.mom_change_pct).abs().max()
d_yoy = (yoy - c.yoy_change_pct).abs().max()
check("monthly change matches index (±0.05 pp)", d_mom < 0.05, f"max deviation {d_mom:.3f} pp")
check("annual change matches index (±0.05 pp)", d_yoy < 0.05, f"max deviation {d_yoy:.3f} pp")
raw = {r[0].strip(): r[1] for r in rows(raw_sheets("TUFE_SDMX_TT10")[0], 11)}
check("every index value equals the raw cell", all(abs(c.loc[p, "cpi_index"] - v) < 1e-9 for p, v in raw.items()))

# ---------------------------------------------------------------- joins
print("\n== joins")
j = gdp.merge(pop, on=["province_code", "year"])
check("population × GDP: 810 rows (81 provinces × 2015–2024)", len(j) == 810, f"{len(j)} rows")
j = veh.merge(cpi, on="period", how="left")
check("every vehicle month has a CPI value", j.cpi_index.notna().all())

print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks passed")
sys.exit(0 if all(RESULTS) else 1)
