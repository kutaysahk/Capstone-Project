"""Build the clean tables defined in docs/target_schema.md from the raw TÜİK files.

Used by answer_key.py and inject.py.
Run on its own to write the clean tables as CSV:
    python scripts/clean.py <raw_dir> <output_dir>
    python scripts/clean.py            (defaults: data/raw data/clean)
"""
import re
import sys
import warnings
from pathlib import Path

import pandas as pd

warnings.filterwarnings("ignore")

TR_TO_ASCII = str.maketrans("çğıİöşüÇĞIÖŞÜ", "cgiiosucgiosu")

# Column pairs in the raw vehicle file, in order (each pair: deregistered, registered).
# The first pair (columns C–D) is the "Toplam" (total) and is skipped.
VEHICLE_TYPES = ["car", "minibus", "bus", "small_truck", "truck", "motorcycle", "special_purpose", "tractor"]


def province_key(name):
    """Map Turkish letters to ASCII FIRST, then lowercase. The order matters:
    'İzmir'.lower() gives 'i̇zmir' (i + combining dot) in plain Python."""
    return name.strip().translate(TR_TO_ASCII).lower()


def find_file(raw_dir, code):
    """Find a raw file by the TÜİK dataset code in its name (works even if the file is renamed)."""
    matches = [p for p in Path(raw_dir).glob("*.xlsx") if code in p.name]
    assert len(matches) == 1, f"{code}: found {len(matches)} files"
    return matches[0]


def raw_files(raw_dir):
    return {
        "vehicles": find_file(raw_dir, "MOTORLU_KARA_TASIT_KAYDI"),
        "population": find_file(raw_dir, "ADNKS_T30"),
        "gdp": find_file(raw_dir, "UH_BH_KISI_BASI"),
        "cpi": find_file(raw_dir, "TUFE_SDMX_TT10"),
    }


def provinces_and_gdp(path):
    sheets = pd.read_excel(path, sheet_name=None, header=None)
    parts = []
    for df in sheets.values():
        # Year comes from metadata row 4 ("Zaman: 2024"), NOT from the sheet name ("A 2009 2024").
        year = int(re.search(r"Zaman:\s*(\d{4})", df.iloc[3, 0]).group(1))
        d = df.iloc[8:89, [1, 2, 3]].copy()  # Excel rows 9–89: the 81 provinces (row 8 = Türkiye)
        d.columns = ["raw", "gdp_per_capita_try", "gdp_per_capita_usd"]
        d["province_code"] = d["raw"].str.extract(r"\[(\w+)\]", expand=False)
        d["province_name"] = d["raw"].str.replace(r"^\[\w+\]\s*", "", regex=True).str.strip()
        d["year"] = year
        parts.append(d)
    gdp = pd.concat(parts, ignore_index=True)
    provinces = gdp[["province_code", "province_name"]].drop_duplicates().reset_index(drop=True)
    provinces["province_key"] = provinces["province_name"].map(province_key)
    gdp = gdp[["province_code", "year", "gdp_per_capita_try", "gdp_per_capita_usd"]].astype(
        {"gdp_per_capita_try": float, "gdp_per_capita_usd": float})
    assert len(provinces) == 81 and provinces["province_key"].is_unique and len(gdp) == 810
    return (provinces.sort_values("province_code").reset_index(drop=True),
            gdp.sort_values(["year", "province_code"]).reset_index(drop=True))


def province_population(path, provinces):
    sheets = pd.read_excel(path, sheet_name=None, header=None)
    parts = []
    for sheet_name, df in sheets.items():
        years = [int(str(x).strip()) for x in df.iloc[6, 1:]]
        d = df.iloc[9:90].copy()  # Excel rows 10–90: the 81 provinces (row 9 = "Toplam")
        d.columns = ["province"] + years
        long = d.melt(id_vars="province", var_name="year", value_name="population")
        long["measure"] = "estimate" if "TAHMIN" in sheet_name else "adnks"
        parts.append(long)
    pop = pd.concat(parts, ignore_index=True)
    pop["province_key"] = pop["province"].map(province_key)
    pop = pop.merge(provinces[["province_key", "province_code"]], on="province_key", how="left")
    assert pop["province_code"].notna().all() and len(pop) == 2106
    pop = pop.astype({"year": int, "population": int})
    return (pop[["province_code", "year", "population", "measure"]]
            .sort_values(["year", "province_code"]).reset_index(drop=True))


def vehicle_registrations_monthly(path):
    df = pd.read_excel(path, header=None).iloc[8:]
    df = df[~df[1].str.contains("-")]  # drop cumulative rows ("Ocak-…")
    rows = []
    for _, r in df.iterrows():
        period = r[0].strip()
        for i, vtype in enumerate(VEHICLE_TYPES):
            rows.append({
                "period": period, "year": int(period[:4]), "month": int(period[5:7]), "vehicle_type": vtype,
                "registered": int(r[5 + 2 * i]), "deregistered": int(r[4 + 2 * i]),
            })
    out = pd.DataFrame(rows)
    assert len(out) == 2096
    return out.sort_values(["period", "vehicle_type"]).reset_index(drop=True)


def cpi_monthly(path):
    df = pd.read_excel(path, header=None).iloc[10:].copy()
    df.columns = ["period", "cpi_index", "mom_change_pct", "ytd_change_pct", "yoy_change_pct", "avg12_change_pct"]
    df["period"] = df["period"].str.strip()
    df["year"] = df["period"].str[:4].astype(int)
    df["month"] = df["period"].str[5:7].astype(int)
    value_cols = ["cpi_index", "mom_change_pct", "ytd_change_pct", "yoy_change_pct", "avg12_change_pct"]
    df[value_cols] = df[value_cols].astype(float)
    assert len(df) == 263
    return df[["period", "year", "month"] + value_cols].sort_values("period").reset_index(drop=True)


def build_all(raw_dir):
    f = raw_files(raw_dir)
    provinces, gdp = provinces_and_gdp(f["gdp"])
    return {
        "provinces": provinces,
        "province_population": province_population(f["population"], provinces),
        "province_gdp": gdp,
        "vehicle_registrations_monthly": vehicle_registrations_monthly(f["vehicles"]),
        "cpi_monthly": cpi_monthly(f["cpi"]),
    }


if __name__ == "__main__":
    data_dir = Path(__file__).resolve().parents[1]  # defaults when no arguments are given
    raw_arg = sys.argv[1] if len(sys.argv) > 1 else str(data_dir / "raw")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else data_dir / "clean"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, table in build_all(raw_arg).items():
        table.to_csv(out_dir / f"{name}.csv", index=False, encoding="utf-8")
        print(f"{name}: {len(table)} rows")
