"""Reference solution: read each injected file CORRECTLY and answer questions I1–I8.

Usage:   python scripts/reference_solution.py <injected_dir> <clean_dir>
         python scripts/reference_solution.py   (defaults: data/injected data/clean)
Exit code 0 if every injected file round-trips to the clean tables, 1 otherwise.

Each reader shows the correct handling of one trap. The result is checked against
the clean tables (clean/), so this script also proves that the injected files carry
the same data as the clean tables, only in a harder format.
"""
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
DATA = Path(__file__).resolve().parents[1]  # defaults when no arguments are given
INJ, CLEAN = (Path(sys.argv[1]), Path(sys.argv[2])) if len(sys.argv) > 2 else (DATA / "injected", DATA / "clean")
RESULTS = []

TR_TO_ASCII = str.maketrans("çğıİöşüÇĞIÖŞÜ", "cgiiosucgiosu")
VEHICLE_TYPE_EN = {"Otomobil": "car", "Minibüs": "minibus", "Otobüs": "bus", "Kamyonet": "small_truck",
                   "Kamyon": "truck", "Motosiklet": "motorcycle", "Özel Amaçlı": "special_purpose",
                   "Traktör": "tractor"}


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def province_key(name):
    return name.strip().translate(TR_TO_ASCII).lower()  # ASCII first, THEN lowercase


provinces = pd.read_csv(CLEAN / "provinces.csv")
pop = pd.read_csv(CLEAN / "province_population.csv")
gdp = pd.read_csv(CLEAN / "province_gdp.csv")
veh = pd.read_csv(CLEAN / "vehicle_registrations_monthly.csv")
cpi = pd.read_csv(CLEAN / "cpi_monthly.csv")


# ---------------------------------------------------------------- E1: GDP CSV
def read_gdp_csv(path):
    df = pd.read_csv(
        path,
        encoding="cp1254",   # trap: Turkish Windows encoding, not UTF-8
        sep=";",             # trap: semicolon separator
        decimal=",",         # trap: '802.669,24' → decimal comma ...
        thousands=".",       # ... and thousands dot
    )
    df.columns = ["province_code", "province_name", "gdp_per_capita_try", "gdp_per_capita_usd"]
    df["year"] = 2024
    return df


e1 = read_gdp_csv(INJ / "tuik_gdp_per_capita_2024_tr.csv")
ref = gdp[gdp.year == 2024].merge(provinces, on="province_code")
m = e1.merge(ref, on="province_code", suffixes=("", "_clean"))
print("\n== E1 tuik_gdp_per_capita_2024_tr.csv")
check("81 provinces, names match", len(m) == 81 and (m.province_name == m.province_name_clean).all())
check("values match clean table (file is rounded to 2 decimals)",
      np.allclose(m.gdp_per_capita_try, m.gdp_per_capita_try_clean, atol=0.005)
      and np.allclose(m.gdp_per_capita_usd, m.gdp_per_capita_usd_clean, atol=0.005))
i1 = e1.loc[e1.province_name == "İstanbul", "gdp_per_capita_usd"].iloc[0]
i2 = int((e1.gdp_per_capita_try > 500000).sum())
print(f"I1: İstanbul 2024 GDP per capita = {i1:,.2f} USD")
print(f"I2: provinces above 500,000 TL in 2024 = {i2}")


# ---------------------------------------------------------------- E2: population CSV
def read_population_csv(path):
    df = pd.read_csv(
        path,
        encoding="cp1254",
        sep=";",
        thousands=".",       # trap: '15.754.053' is one number, '86.047' is NOT 86.047
        na_values="-",       # trap: missing values written as '-'
    )
    long = df.melt(id_vars="İl", var_name="year", value_name="population")
    long["year"] = long["year"].astype(int)
    long["province_key"] = long["İl"].map(province_key)
    long = long.merge(provinces[["province_key", "province_code"]], on="province_key", how="left")
    return long[["province_code", "year", "population"]]


e2 = read_population_csv(INJ / "tuik_province_population_2015_2025_tr.csv")
m = e2.merge(pop, on=["province_code", "year"], suffixes=("", "_clean"))
known = m.dropna(subset=["population"])
print("\n== E2 tuik_province_population_2015_2025_tr.csv")
check("all 81 provinces map to a province_code", e2.province_code.notna().all())
check("81 × 11 rows, non-missing values match clean table",
      len(m) == 891 and (known.population == known.population_clean).all())
missing = e2[e2.population.isna()].merge(provinces, on="province_code")
check("exactly 3 missing values, all in 2016", len(missing) == 3 and (missing.year == 2016).all())
i3 = int(e2[e2.year == 2025].population.sum())
print(f"I3: total population of 81 provinces in 2025 = {i3:,}")
print(f"I4: provinces with missing 2016 population = {len(missing)} ({', '.join(missing.province_name)})")


# ---------------------------------------------------------------- E3: vehicles Excel
def read_vehicles_xlsx(path):
    df = pd.read_excel(path, dtype=str)  # trap: without dtype=str, '62.097' silently becomes 62.097
    df.columns = df.columns.str.strip()  # trap: 'Araç Türü ' has a trailing space
    date = pd.to_datetime(df["Tarih"], format="%d.%m.%Y")  # trap: day-first; default reads 01.03 as 3 January
    out = pd.DataFrame({
        "period": date.dt.strftime("%Y-%m"),
        "year": date.dt.year,
        "month": date.dt.month,
        "vehicle_type": df["Araç Türü"].map(VEHICLE_TYPE_EN),
        "registered": df["Kayıt Yapılan"].str.replace(".", "", regex=False).astype(int),
        "deregistered": df["Kaydı Silinen"].str.replace(".", "", regex=False).astype(int),
    })
    return out


e3 = read_vehicles_xlsx(INJ / "tuik_vehicle_registrations_tr.xlsx")
m = e3.merge(veh, on=["period", "vehicle_type"], suffixes=("", "_clean"))
print("\n== E3 tuik_vehicle_registrations_tr.xlsx")
check("2,096 rows, every vehicle type mapped", len(e3) == 2096 and e3.vehicle_type.notna().all())
check("all values match clean table", len(m) == 2096 and (m.registered == m.registered_clean).all()
      and (m.deregistered == m.deregistered_clean).all())
cars = e3[e3.vehicle_type == "car"]
i5 = int(cars[cars.period == "2025-01"].registered.sum())
i6 = int(cars[cars.year == 2025].registered.sum())
print(f"I5: cars registered in January 2025 = {i5:,}")
print(f"I6: cars registered in 2025 = {i6:,}")


# ---------------------------------------------------------------- E4: CPI Excel with footnotes
def read_cpi_xlsx(path):
    df = pd.read_excel(path, na_values="-")  # trap: missing values written as '-'
    df = df[df["Dönem"].astype(str).str.fullmatch(r"\d{4}-\d{2}")]  # trap: drop empty row + footnote rows
    df = df.rename(columns={"Dönem": "period", "Endeks": "cpi_index", "Aylık Değişim (%)": "mom_change_pct",
                            "Yılbaşına Göre Değişim (%)": "ytd_change_pct", "Yıllık Değişim (%)": "yoy_change_pct",
                            "12 Aylık Ortalama Değişim (%)": "avg12_change_pct"})
    return df.sort_values("period").reset_index(drop=True)  # trap: file is newest first


e4 = read_cpi_xlsx(INJ / "tuik_cpi_with_footnotes_tr.xlsx")
m = e4.merge(cpi, on="period", suffixes=("", "_clean"))
known = m.dropna(subset=["cpi_index"])
print("\n== E4 tuik_cpi_with_footnotes_tr.xlsx")
check("263 monthly rows after dropping footnotes", len(e4) == 263 and len(m) == 263)
check("non-missing index values and all change rates match clean table",
      np.allclose(known.cpi_index, known.cpi_index_clean)
      and all(np.allclose(m[c], m[f"{c}_clean"]) for c in
              ["mom_change_pct", "ytd_change_pct", "yoy_change_pct", "avg12_change_pct"]))
gaps = e4[e4.cpi_index.isna()].period.tolist()
print(f"I7: monthly observations = {len(e4)}")
print(f"I8: months with missing index = {len(gaps)} ({', '.join(gaps)})")

print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks passed")
sys.exit(0 if all(RESULTS) else 1)
