"""Evaluate the data profiler against traps we know are in our files.

Usage (from inside profiler/):
    python eval_profiler.py                      # defaults: ../data/raw, ../data/injected, output/
    python eval_profiler.py --data ../data --out output
Output:  a recall table per file, injection detection from injection_log.csv,
         output/profiler_eval.md and a readable summary per file in output/summaries/.

Note: the profiler was developed on these 8 files, so this is a check that it finds what we know is
there, not an unbiased accuracy estimate. Files it has never seen (EVDS, open data) are the real test.

Ground truth:
- natural traps in the raw files come from docs/data_cards.md (listed below as finding codes);
- injected traps come from injected/injection_log.csv (each logged injection must map to a finding).
Exit code 0 when every expected trap is found.
"""
import csv
import sys
from pathlib import Path

import argparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import profiler  # noqa: E402

HERE = Path(__file__).resolve().parent
ap = argparse.ArgumentParser(description="Evaluate the profiler on files with known traps.")
ap.add_argument("--data", default=str(HERE.parent / "data"), help="the data folder (default: ../data)")
ap.add_argument("--out", default=str(HERE / "output"), help="folder for profiler_eval.md and summaries")
a = ap.parse_args()
RAW, INJ, OUT = Path(a.data) / "raw", Path(a.data) / "injected", Path(a.out)

# file key (part of the file name) -> finding codes the profiler must report
EXPECTED = {
    # raw files: natural traps (docs/data_cards.md)
    "MOTORLU_KARA_TASIT_KAYDI": ["METADATA_ROWS", "MULTIROW_HEADER", "HEADER_SPACES", "TRAILING_SPACES", "PERIOD_TEXT",
                                 "MONTH_NAMES_TR", "CUMULATIVE_ROWS", "TOTAL_COLUMN", "DESC_ORDER", "ORDER_BROKEN",
                                 "DISPLAY_ROUNDED"],
    "ADNKS_T30": ["MULTI_SHEET", "METADATA_ROWS", "MULTIROW_HEADER", "TRAILING_SPACES", "TURKISH_I", "TOTAL_ROW",
                  "ESTIMATES", "WIDE_YEARS"],
    "UH_BH_KISI_BASI": ["MULTI_SHEET", "SHEETNAME_YEARS", "YEAR_IN_METADATA", "BASE_YEAR", "METADATA_ROWS",
                        "CODE_PREFIX", "MULTI_UNIT", "TOTAL_ROW", "TRAILING_SPACES", "TURKISH_I"],
    "TUFE_SDMX_TT10": ["METADATA_ROWS", "MULTIROW_HEADER", "TRAILING_SPACES", "PERIOD_TEXT", "DESC_ORDER",
                       "SIMILAR_COLUMNS", "BASE_YEAR", "DISPLAY_ROUNDED", "PRECISION_VARIES", "MIXED_NUMERIC_TYPES"],
    # injected copies: injected traps + traps kept from the source data
    "tuik_gdp_per_capita_2024_tr": ["ENCODING_CP1254", "SEPARATOR", "NUM_TR_FORMAT", "HEADER_TURKISH", "MULTI_UNIT",
                                    "TURKISH_I"],
    "tuik_province_population_2015_2025_tr": ["ENCODING_CP1254", "SEPARATOR", "NUM_TR_FORMAT", "NUM_AMBIGUOUS_DOT",
                                              "MISSING_TOKEN", "WIDE_YEARS", "TURKISH_I"],
    "tuik_vehicle_registrations_tr": ["NUM_AS_TEXT", "NUM_AMBIGUOUS_DOT", "DATE_DMY", "HEADER_SPACES", "HEADER_TURKISH"],
    "tuik_cpi_with_footnotes_tr": ["MISSING_TOKEN", "FOOTNOTE_ROWS", "DESC_ORDER", "SIMILAR_COLUMNS", "PERIOD_TEXT"],
}

# error_type in injection_log.csv -> findings that reveal it (any one is enough)
INJECTION_TO_CODES = {
    "Turkish character encoding": ["ENCODING_CP1254"],
    "Separator and number format": ["SEPARATOR", "NUM_TR_FORMAT", "NUM_AMBIGUOUS_DOT"],
    "Column-name mismatch": ["HEADER_SPACES", "HEADER_TURKISH"],
    "Missing values": ["MISSING_TOKEN"],
    "Date parsing": ["DATE_DMY"],
    "Data type": ["NUM_AS_TEXT"],
    "Footnote rows": ["FOOTNOTE_ROWS"],
}


def files():
    for p in sorted(RAW.glob("*.xlsx")) + sorted(INJ.glob("tuik_*")):
        key = next((k for k in EXPECTED if k in p.name), None)
        if key:
            yield key, p


cards, rows, all_ok = {}, [], True
for key, path in files():
    card = profiler.profile(path)
    cards[path.name] = card
    found = {f["code"] for f in card["findings"]}
    exp = set(EXPECTED[key])
    missing = sorted(exp - found)
    extra = sorted(found - exp)
    all_ok &= not missing
    rows.append({"file": path.name, "kind": "raw" if path.parent == RAW else "injected",
                 "found": len(exp & found), "expected": len(exp), "missing": missing, "extra": extra})

print(f"{'file':<45} {'found':>9}  missing")
for r in rows:
    name = r["file"] if len(r["file"]) <= 44 else r["file"][:41] + "..."
    print(f"{name:<45} {r['found']:>4}/{r['expected']:<4}  {', '.join(r['missing']) or '-'}")
tot_f, tot_e = sum(r["found"] for r in rows), sum(r["expected"] for r in rows)
print(f"\nexpected traps found: {tot_f}/{tot_e} ({100 * tot_f / tot_e:.0f}%)")

# injection log
inj_rows = list(csv.DictReader(open(INJ / "injection_log.csv", encoding="utf-8")))
hits = []
for r in inj_rows:
    card = cards.get(r["file"])
    codes = {f["code"] for f in card["findings"]} if card else set()
    hit = bool(codes & set(INJECTION_TO_CODES.get(r["error_type"], [])))
    hits.append({**r, "detected": hit})
    all_ok &= hit
n_hit = sum(h["detected"] for h in hits)
print(f"logged injections detected: {n_hit}/{len(hits)}")
for h in hits:
    if not h["detected"]:
        print(f"  MISSED: {h['file']} · {h['error_type']} · {h['location']}")

if True:
    cc = OUT / "summaries"
    cc.mkdir(parents=True, exist_ok=True)
    for name, card in cards.items():
        (cc / (Path(name).stem + ".txt")).write_text(profiler.render(card, hints=False), encoding="utf-8")
    with open(OUT / "profiler_eval.md", "w", encoding="utf-8") as f:
        f.write("# Profiler evaluation\n\nGenerated by `profiler/eval_profiler.py`. Do not edit by hand.\n\n"
                "The profiler was developed on these 8 files: this checks that it finds the known traps; "
                "it is not an unbiased accuracy estimate.\n\n")
        f.write(f"- Expected traps found: **{tot_f}/{tot_e}**\n- Logged injections detected: **{n_hit}/{len(hits)}**\n\n")
        f.write("| File | Kind | Found | Missing | Additional findings |\n| --- | --- | --- | --- | --- |\n")
        for r in rows:
            f.write(f"| {r['file']} | {r['kind']} | {r['found']}/{r['expected']} | {', '.join(r['missing']) or '–'} | {', '.join(r['extra']) or '–'} |\n")
        f.write("\n## Injections\n\n| File | Error type | Location | Detected |\n| --- | --- | --- | --- |\n")
        for h in hits:
            f.write(f"| {h['file']} | {h['error_type']} | {h['location']} | {'yes' if h['detected'] else 'NO'} |\n")
    print(f"written: {OUT / 'profiler_eval.md'}, {len(cards)} summaries in {cc}")

sys.exit(0 if all_ok else 1)
