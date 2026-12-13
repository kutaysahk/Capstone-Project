"""Profiler on files it has never seen: generated tables with known traps.

The profiler was developed on 8 TÜİK files, so eval_profiler.py shows only that it finds what we
know is there. This script asks the other question: does it still work on data it has never seen?

Each file is generated from a random seed with its own topic, column names, labels, size, layout
and a random subset of traps; none of it comes from the TÜİK files. The generator records which
traps it put in (ground truth), and the script checks for every file:

  1. the Context Card is built at all (no exception) and fits the agent's limits once rendered;
  2. the layout is right (first and last data row);
  3. every injected trap is reported (recall) and no trap is reported that was not injected
     (precision; purely informative codes such as TURKISH_I are not counted);
  4. CSV only: reading the file with nothing but the facts in the card (encoding, separator,
     skipped rows, number format, missing tokens) gives back exactly the generated numbers.

Seeds are split: --split dev (seeds 0–9999) is for looking at failures while fixing the profiler,
--split test (seeds 100000+) is the held-out set to report. Do not tune on test.

Usage (from inside profiler/):
    python eval_unseen.py                      # 300 test files, writes output/profiler_eval_unseen.md
    python eval_unseen.py --split dev -n 100 --show-failures
"""
import argparse
import csv
import io
import json
import random
import shutil
import sys
import tempfile
import traceback
from collections import Counter, defaultdict
from pathlib import Path

from profiler import context_card, profile

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
sys.path.insert(0, str(HERE.parent / "agent" / "src"))
try:
    from trdabench.agent.card import render_card  # the agent's own renderer, to check the card fits
except Exception:  # agent package not importable: fall back to a JSON length check
    render_card = None

CARD_MAX_CHARS = 6000

# Codes that describe the file without being a trap we inject; they never count as false alarms.
INFORMATIVE = {"TURKISH_I", "HEADER_TURKISH", "PERIOD_TEXT", "MIXED_NUMERIC_TYPES", "PRECISION_VARIES",
               "EMPTY_ROWS", "DISPLAY_ROUNDED"}

# ---------------------------------------------------------------- vocabulary (not from the TÜİK files)
TOPICS = [
    ("Hastane başvuruları", ["Poliklinik başvurusu", "Acil başvurusu", "Yatan hasta"], "kişi"),
    ("Elektrik tüketimi", ["Mesken", "Sanayi", "Ticarethane", "Tarımsal sulama"], "MWh"),
    ("Su abonelikleri", ["Konut", "İşyeri", "Resmi kurum"], "adet"),
    ("Öğrenci sayıları", ["İlkokul", "Ortaokul", "Lise", "Üniversite"], "kişi"),
    ("Turist girişleri", ["Hava yolu", "Deniz yolu", "Kara yolu"], "kişi"),
    ("Konut satışları", ["İpotekli satış", "İlk el satış", "İkinci el satış"], "adet"),
    ("Hal fiyatları", ["Domates", "Biber", "Patlıcan", "Salatalık"], "TL/kg"),
    ("Kütüphane ödünç", ["Yetişkin", "Çocuk", "Süreli yayın"], "adet"),
    ("Toplu taşıma yolcu", ["Metro", "Otobüs", "Vapur", "Tramvay"], "yolculuk"),
    ("Doğalgaz tüketimi", ["Konut", "Sanayi", "Elektrik santrali"], "bin m3"),
    ("Passenger traffic", ["Domestic", "International", "Transit"], "passengers"),
    ("Retail sales", ["Food", "Clothing", "Electronics", "Fuel"], "units"),
]
PLACES = ["Çankaya", "Kadıköy", "Bornova", "Nilüfer", "Seyhan", "Selçuklu", "Merkezefendi", "Atakum",
          "İlkadım", "Şahinbey", "Tepebaşı", "Odunpazarı", "Ortahisar", "Kepez", "Muratpaşa", "Osmangazi",
          "Yenimahalle", "Keçiören", "Üsküdar", "Beşiktaş", "Karşıyaka", "Buca", "Pamukkale", "Battalgazi",
          "Yeşilyurt", "Palandöken", "Ilgaz", "Iğdır Merkez", "Akdeniz", "Toroslar"]
PLACE_HDR = ["İlçe", "Bölge", "Şube", "Birim", "Location", "District"]
COUNTRIES = ["Türkiye", "Almanya", "Fransa", "İtalya", "Yunanistan", "Bulgaristan", "Gürcistan", "İran", "Irak",
             "Mısır", "İspanya", "Hollanda", "Belçika", "Avusturya", "Macaristan", "Romanya"]
PERIOD_HDR = ["Dönem", "Tarih", "Ay", "Period", "Date"]
TR_MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
             "Ekim", "Kasım", "Aralık"]
MISSING = ["-", "..", "...", "x"]


# ---------------------------------------------------------------- number writing
def fmt_tr(v, dec):
    """Turkish format: 1.234.567,89"""
    s = f"{abs(v):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + s


def fmt_en(v, dec):
    return f"{v:,.{dec}f}"


def fmt_plain(v, dec):
    return f"{v:.{dec}f}" if dec else str(int(v))


# ---------------------------------------------------------------- generator
def make_case(seed, fmt=None):
    """Return a case: grid (list of rows), sheets, traps (set of codes), truth (layout and values)."""
    rng = random.Random(seed)
    fmt = fmt or rng.choice(["csv", "csv", "xlsx"])
    topic, measures, unit = rng.choice(TOPICS)
    measures = rng.sample(measures, rng.randint(1, len(measures)))
    traps = set()
    shape = rng.choice(["long", "long", "wide_years", "months"])

    # ---- number style for value columns
    dec = rng.choice([0, 0, 1, 2])
    scale = rng.choice(["small", "big", "big", "mixed"])  # big/mixed: thousands separators show up
    top_exp = rng.choice([5.9, 6.7])  # 6.7: some values above a million
    if fmt == "csv":
        style = rng.choice(["plain", "tr", "tr", "en"])
    else:
        style = rng.choice(["native", "native", "text_plain", "text_tr"])
    if style == "en" and scale == "small":
        style = "plain"

    def value():
        lo, hi = {"small": (0.3, 2.99), "big": (3, top_exp), "mixed": (0.3, top_exp)}[scale]
        v = 10 ** rng.uniform(lo, hi)
        return round(v, dec) if dec else int(v)

    def write(v):
        if style == "native":
            return v
        if style in ("tr", "text_tr"):
            return fmt_tr(v, dec)
        if style == "en":
            return fmt_en(v, dec)
        return fmt_plain(v, dec)

    # ---- rows of the table (label columns, numbers)
    header, body, nums = [], [], []  # nums: the true numbers, None where missing
    place_hdr = rng.choice(PLACE_HDR)
    if rng.random() < 0.15:  # countries, Türkiye among them: Türkiye is an item here, not a total
        place_hdr = rng.choice(["Ülke", "Country"])
        places = ["Türkiye"] + rng.sample(COUNTRIES[1:], rng.randint(3, 12))
        rng.shuffle(places)
    else:
        places = rng.sample(PLACES, rng.randint(4, 14))
    if rng.random() < 0.25 and shape != "months":
        codes = [f"[TR{rng.randint(10, 99)}{i}]" for i in range(len(places))]
        places = [f"{c} {p}" for c, p in zip(codes, places)]
        code_prefix = True
    else:
        code_prefix = False

    order_desc = order_broken = False
    if shape == "long":
        start_year = rng.randint(2005, 2020)
        n_periods = rng.randint(8, 40)
        date_style = rng.choice(["ym", "ym", "dmy", "iso"])
        periods = []
        for i in range(n_periods):
            y, m = start_year + i // 12, i % 12 + 1
            periods.append({"ym": f"{y}-{m:02d}", "dmy": f"01.{m:02d}.{y}", "iso": f"{y}-{m:02d}-01"}[date_style])
        if date_style == "dmy":
            traps.add("DATE_DMY")
        one_place = rng.random() < 0.5
        if one_place:
            code_prefix = False  # no place column
            keys = [(p,) for p in periods]
            header = [rng.choice(PERIOD_HDR)] + measures
        else:
            keys = [(p, pl) for p in periods for pl in places[:rng.randint(2, 4)]]
            header = [rng.choice(PERIOD_HDR), place_hdr] + measures
        if one_place and rng.random() < 0.2:
            keys.reverse()
            order_desc = True
            traps.add("DESC_ORDER")
        if one_place and len(keys) >= 20 and rng.random() < 0.2:
            i = rng.randint(3, len(keys) - 4)
            keys[i], keys[i + 1] = keys[i + 1], keys[i]
            order_broken = True
            traps.add("ORDER_BROKEN")
        for k in keys:
            vals = [value() for _ in measures]
            body.append(list(k) + vals)
    elif shape == "wide_years":
        years = list(range(rng.randint(2005, 2015), rng.randint(2018, 2025) + 1))
        header = [place_hdr] + [str(y) for y in years]
        traps.add("WIDE_YEARS")
        for pl in places:
            body.append([pl] + [value() for _ in years])
    else:  # months: year column + Turkish month names, optionally with cumulative rows
        header = ["Yıl", "Ay"] + measures
        traps.add("MONTH_NAMES_TR")
        cumulative = rng.random() < 0.5
        for y in range(rng.randint(2015, 2021), 2024):
            for m in range(12):
                body.append([str(y), TR_MONTHS[m]] + [value() for _ in measures])
                if cumulative and m in (2, 5, 8):
                    body.append([str(y), f"Ocak-{TR_MONTHS[m]}"] + [value() for _ in measures])
        if cumulative:
            traps.add("CUMULATIVE_ROWS")

    if code_prefix:
        traps.add("CODE_PREFIX")
    n_label = 1 if shape == "wide_years" else (2 if shape == "months" or len(header) - len(measures) == 2 else 1)

    # total row (sum of the item rows) at the top or bottom of the table
    if shape == "wide_years" and rng.random() < 0.3:
        tot = [rng.choice(["Toplam", "Genel Toplam", "Total"])] + [
            round(sum(r[c] for r in body), dec) if dec else sum(r[c] for r in body) for c in range(1, len(header))]
        body.insert(0, tot) if rng.random() < 0.5 else body.append(tot)
        traps.add("TOTAL_ROW")

    # missing values written as a token
    if rng.random() < 0.35:
        tok = rng.choice(MISSING)
        cells = [(r, c) for r in range(len(body)) for c in range(n_label, len(header))]
        for r, c in rng.sample(cells, max(1, min(len(cells) // 15, rng.randint(1, 8)))):
            body[r][c] = tok
        traps.add("MISSING_TOKEN")

    # the true numbers, then the written cells
    for row in body:
        nums.append([v if isinstance(v, (int, float)) else None for v in row[n_label:]])
        for c in range(n_label, len(row)):
            if isinstance(row[c], (int, float)):
                row[c] = write(row[c])

    # what the number style means for the card. '86.047' / '12,345' alone can be read both ways, so a column
    # is only knowable if the file has an unambiguous value (two groups, or a decimal part) or the column also
    # has plain whole numbers below 1000; otherwise the card must say the format is unclear.
    if style in ("tr", "text_tr", "en") and any(v is not None and v >= 1000 for row in nums for v in row):
        file_clear = dec > 0 or any(v is not None and v >= 1_000_000 for row in nums for v in row)
        for c in range(len(header) - n_label):
            col = [row[c] for row in nums if row[c] is not None]
            grouped = [v for v in col if v >= 1000]
            if not grouped:
                continue
            clear = file_clear or any(v < 1000 for v in col)
            if not clear:
                traps.add("NUM_AMBIGUOUS_FORMAT")
            elif style == "en":
                traps.add("NUM_EN_FORMAT")
            elif dec or any(v >= 1_000_000 for v in col):
                traps.add("NUM_TR_FORMAT")
                if not dec and any(v < 1_000_000 for v in grouped):
                    traps.add("NUM_AMBIGUOUS_DOT")
            else:
                traps.add("NUM_AMBIGUOUS_DOT")
    if style in ("tr", "text_tr") and dec:
        traps.add("NUM_TR_FORMAT")  # decimal comma, even below 1000
    if style.startswith("text_"):
        traps.add("NUM_AS_TEXT")

    # trailing spaces in labels / headers
    if rng.random() < 0.15:
        for row in body:
            if isinstance(row[0], str) and rng.random() < 0.5:
                row[0] = row[0] + " "
        if any(isinstance(row[0], str) and row[0].endswith(" ") for row in body):
            traps.add("TRAILING_SPACES")
    if rng.random() < 0.15:
        c = rng.randrange(len(header))
        header[c] = " " + header[c] + " "
        traps.add("HEADER_SPACES")

    # rows above and below the table
    top = []
    if rng.random() < 0.4:
        top = [[f"{topic} ({unit})"] + [None] * (len(header) - 1)]
        if unit.split()[0] in ("bin", "milyon", "milyar"):
            traps.add("UNIT_SCALE")  # e.g. 'Doğalgaz tüketimi (bin m3)'
        if rng.random() < 0.5:
            top.append([f"Kaynak kurum: Belediye {rng.randint(1, 99)}"] + [None] * (len(header) - 1))
        if rng.random() < 0.5:
            top.append([None] * len(header))
        traps.add("METADATA_ROWS")
    bottom = []
    if rng.random() < 0.35:
        bottom = [[None] * len(header)] if rng.random() < 0.5 else []
        bottom.append([rng.choice(["Kaynak: ", "Not: ", "(*) ", "Source: "]) + "Veriler geçicidir."] + [None] * (len(header) - 1))
        if rng.random() < 0.5:
            bottom.append(["(1) Rakamlar yuvarlanmıştır."] + [None] * (len(header) - 1))
        traps.add("FOOTNOTE_ROWS")

    header_rows = [header]
    if fmt == "xlsx" and shape == "wide_years" and rng.random() < 0.5:
        # two header rows: a group label above the year columns
        header_rows = [[None] + ["Yıllar"] + [None] * (len(header) - 2), header]
        traps.add("MULTIROW_HEADER")

    grid = top + header_rows + body + bottom
    first_data = len(top) + len(header_rows) + 1  # 1-based
    truth = {"seed": seed, "format": fmt, "shape": shape, "style": style, "topic": topic,
             "data_rows": [first_data, first_data + len(body) - 1], "n_rows": len(body),
             "n_label": n_label, "numbers": nums, "header_len": len(header_rows), "top": len(top)}

    sheets = [("Veri" if rng.random() < 0.5 else "Sheet1", grid)]
    if fmt == "xlsx" and rng.random() < 0.25:
        for k in range(rng.randint(1, 4)):
            sheets.append((f"{2020 + k}", grid))  # same layout, more sheets
        traps.add("MULTI_SHEET")

    if fmt == "csv":
        truth["encoding"] = rng.choice(["utf-8", "utf-8", "utf-8-sig", "cp1254"])
        truth["separator"] = ";" if style == "tr" else rng.choice([",", ",", ";", "\t", "|"])
        if style == "en" and truth["separator"] == ",":
            truth["separator"] = ";"
        non_ascii = any(isinstance(v, str) and not v.isascii() for row in grid for v in row)
        if truth["encoding"] == "cp1254" and non_ascii:
            traps.add("ENCODING_CP1254")
        if truth["separator"] != ",":
            traps.add("SEPARATOR")
    return {"grid": grid, "sheets": sheets, "traps": traps, "truth": truth, "merged": len(header_rows) == 2}


def write_case(case, folder):
    t = case["truth"]
    name = f"unseen_{t['seed']}.{t['format']}"
    path = Path(folder) / name
    if t["format"] == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=t["separator"], lineterminator="\r\n")
        for row in case["grid"]:
            w.writerow(["" if v is None else v for v in row])
        path.write_bytes(buf.getvalue().encode(t["encoding"]))
    else:
        import openpyxl
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for sname, grid in case["sheets"]:
            ws = wb.create_sheet(sname)
            for row in grid:
                ws.append(row)
            if case["merged"]:
                r = t["top"] + 1
                ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=len(grid[-1]))
        wb.save(path)
    return path


# ---------------------------------------------------------------- checks
def card_length(card):
    if render_card is not None:
        rc = render_card(card, max_chars=10 ** 9, max_list_items=10, max_value_chars=200)
        return len(rc.text) if rc else 0
    return len(json.dumps(card, ensure_ascii=False))


def read_with_card(path, card, truth):
    """Read a CSV using only facts in the card; return the numbers or raise."""
    raw = Path(path).read_bytes()
    text = raw.decode(card["encoding"])
    rows = list(csv.reader(io.StringIO(text), delimiter=card["separator"]))
    skip = len(card.get("metadata_rows", []))
    # metadata rows are listed by number; blank lines between them and the header are not, so skip to header
    start = max(card.get("metadata_rows", [0]) or [0])
    start = start if skip else 0
    while start < len(rows) and not any(c.strip() for c in rows[start]):
        start += 1
    data = rows[start + card["header_rows"]: start + card["header_rows"] + card["n_rows"]]
    tokens = set()
    for col in card["columns"].values():
        tokens |= set(col.get("missing_tokens") or col.get("missing_tokens (all columns)") or {})
    th, de = card.get("thousands"), card.get("decimal")
    out = []
    for row in data:
        vals = []
        for cell in row[truth["n_label"]:]:
            s = cell.strip()
            if s == "" or s in tokens:
                vals.append(None)
                continue
            if th:
                s = s.replace(th, "")
            if de:
                s = s.replace(de, ".")
            vals.append(float(s))
        out.append(vals)
    return out


def same_numbers(a, b):
    if len(a) != len(b):
        return False
    for ra, rb in zip(a, b):
        if len(ra) != len(rb):
            return False
        for x, y in zip(ra, rb):
            if (x is None) != (y is None) or (x is not None and abs(x - y) > 1e-6 * max(1, abs(y))):
                return False
    return True


def evaluate(case, folder):
    t = case["truth"]
    res = {"seed": t["seed"], "format": t["format"], "shape": t["shape"], "traps": sorted(case["traps"])}
    path = write_case(case, folder)
    try:
        p = profile(path)
        card = context_card(path, "facts")
        context_card(path, "hints")
        context_card(path, "facts", compact=True)
    except Exception:
        res["error"] = traceback.format_exc(limit=3)
        return res
    res["card_chars"] = card_length(card)
    found = {f["code"] for f in p["findings"]}
    res["found"] = sorted(found)
    res["missed"] = sorted(case["traps"] - found)
    res["false"] = sorted(found - case["traps"] - INFORMATIVE)
    s0 = p["sheets"][0]
    res["layout_ok"] = s0["data_rows"] == t["data_rows"]
    res["layout"] = {"got": s0["data_rows"], "want": t["data_rows"]}
    if t["format"] == "csv" and "NUM_AMBIGUOUS_FORMAT" in case["traps"]:
        res["read_ok"] = None  # the file cannot settle the number format; the card must say so (checked above)
    elif t["format"] == "csv":
        try:
            got = read_with_card(path, card, t)
            res["read_ok"] = same_numbers(got, t["numbers"])
        except Exception as e:
            res["read_ok"] = False
            res["read_error"] = f"{type(e).__name__}: {e}"
    return res


# ---------------------------------------------------------------- real public files (needs network)
# Files nobody on the team built the profiler on. `expect`: codes that must be reported; `forbid`: codes
# that would be false alarms (e.g. Türkiye in a list of countries is not a total row).
REAL = [
    ("https://raw.githubusercontent.com/datasets/population/master/data/population.csv", [], ["TOTAL_ROW"]),
    ("https://raw.githubusercontent.com/datasets/gdp/master/data/gdp.csv", [], ["TOTAL_ROW"]),
    ("https://raw.githubusercontent.com/datasets/airport-codes/master/data/airport-codes.csv",
     ["NA_IS_VALUE"], ["MISSING_TOKEN", "CODE_PREFIX"]),
    ("https://raw.githubusercontent.com/datasets/co2-ppm/master/data/co2-mm-mlo.csv",
     ["HEADER_SHORTER", "SENTINEL_VALUE"], []),
]


def real_files(folder):
    import urllib.request
    lines = ["", "## Real public files", "", "| File | Card built | Expected found | False alarms | All findings |",
             "| --- | --- | --- | --- | --- |"]
    ok = True
    for url, expect, forbid in REAL:
        path = Path(folder) / url.rsplit("/", 1)[1]
        try:
            urllib.request.urlretrieve(url, path)
        except Exception as e:
            lines.append(f"| {path.name} | not downloaded ({type(e).__name__}) | – | – | – |")
            continue
        try:
            context_card(path)
            codes = {f["code"] for f in profile(path)["findings"]}
        except Exception as e:
            lines.append(f"| {path.name} | **crash** {type(e).__name__} | – | – | – |")
            ok = False
            continue
        miss, bad = [c for c in expect if c not in codes], [c for c in forbid if c in codes]
        ok &= not miss and not bad
        lines.append(f"| {path.name} | yes | {len(expect) - len(miss)}/{len(expect)}{' missing ' + str(miss) if miss else ''} | "
                     f"{', '.join(bad) or 'none'} | {', '.join(sorted(codes)) or '–'} |")
    return "\n".join(lines) + "\n", ok


# ---------------------------------------------------------------- report
def report(results, split, n):
    ok = [r for r in results if "error" not in r]
    lines = ["# Profiler on unseen files", "",
             "Generated by `profiler/eval_unseen.py`. Do not edit by hand.", "",
             f"{len(results)} generated files (split `{split}`, seeds listed in failures). Topics, column names, labels, "
             "sizes, layouts and traps are drawn at random; none come from the TÜİK files the profiler was built on.", "",
             "## Summary", "",
             "| Check | Result |", "| --- | --- |",
             f"| Context Card built (facts, hints, compact) | {len(ok)}/{len(results)} |"]
    fits = sum(r["card_chars"] <= CARD_MAX_CHARS for r in ok)
    lines.append(f"| Card fits the agent limit ({CARD_MAX_CHARS} chars) | {fits}/{len(ok)} |")
    lines.append(f"| Data rows located correctly | {sum(r['layout_ok'] for r in ok)}/{len(ok)} |")
    csvs = [r for r in ok if r.get("read_ok") is not None]
    unclear = sum(1 for r in ok if "read_ok" in r and r["read_ok"] is None)
    lines.append(f"| CSV read back correctly using only the card's facts | {sum(r['read_ok'] for r in csvs)}/{len(csvs)} |")
    lines.append(f"| CSV whose number format the file cannot settle (card must say so; not read back) | {unclear} |")
    tp = sum(len(r["traps"]) - len(r["missed"]) for r in ok)
    allp = sum(len(r["traps"]) for r in ok)
    fp = sum(len(r["false"]) for r in ok)
    lines.append(f"| Injected traps reported (recall) | {tp}/{allp} ({tp / max(allp, 1):.1%}) |")
    lines.append(f"| Trap reports that were not injected | {fp} (precision {tp / max(tp + fp, 1):.1%}) |")
    lines.append(f"| Files with every trap found and no false alarm | "
                 f"{sum(not r['missed'] and not r['false'] for r in ok)}/{len(ok)} |")

    lines += ["", "## Per trap", "", "| Code | Injected | Found | Recall | False alarms |", "| --- | --- | --- | --- | --- |"]
    inj, hit, fal = Counter(), Counter(), Counter()
    for r in ok:
        for c in r["traps"]:
            inj[c] += 1
            hit[c] += c not in r["missed"]
        for c in r["false"]:
            fal[c] += 1
    for c in sorted(set(inj) | set(fal)):
        lines.append(f"| {c} | {inj[c]} | {hit[c]} | {hit[c] / inj[c]:.0%} | {fal[c]} |" if inj[c]
                     else f"| {c} | 0 | – | – | {fal[c]} |")

    bad = [r for r in results if "error" in r or r["missed"] or r["false"] or not r["layout_ok"] or r.get("read_ok") is False]
    lines += ["", f"## Failures ({len(bad)} files)", ""]
    if not bad:
        lines.append("None.")
    for r in bad[:40]:
        if "error" in r:
            lines.append(f"- seed {r['seed']} ({r['format']}, {r['shape']}): **crash** `{r['error'].strip().splitlines()[-1]}`")
            continue
        parts = []
        if r["missed"]:
            parts.append(f"missed {r['missed']}")
        if r["false"]:
            parts.append(f"false {r['false']}")
        if not r["layout_ok"]:
            parts.append(f"data rows {r['layout']['got']} instead of {r['layout']['want']}")
        if r.get("read_ok") is False:
            parts.append("CSV not read back correctly" + (f" ({r['read_error']})" if r.get("read_error") else ""))
        lines.append(f"- seed {r['seed']} ({r['format']}, {r['shape']}): " + "; ".join(parts))
    if len(bad) > 40:
        lines.append(f"- … {len(bad) - 40} more")
    lines += ["", "Re-create any file with `python eval_unseen.py --keep <folder> --seeds <seed>`."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", choices=["dev", "test"], default="test")
    ap.add_argument("-n", type=int, default=300, help="number of files")
    ap.add_argument("--seeds", type=int, nargs="*", help="exact seeds (overrides --split/-n)")
    ap.add_argument("--keep", help="folder to keep the generated files in")
    ap.add_argument("--show-failures", action="store_true")
    ap.add_argument("--no-write", action="store_true", help="do not write output/profiler_eval_unseen.md")
    ap.add_argument("--real", action="store_true", help="also download and check a few real public files")
    a = ap.parse_args()
    base = 0 if a.split == "dev" else 100000
    seeds = a.seeds if a.seeds else range(base, base + a.n)
    folder = Path(a.keep) if a.keep else Path(tempfile.mkdtemp(prefix="unseen_"))
    folder.mkdir(parents=True, exist_ok=True)
    import warnings
    warnings.filterwarnings("ignore")
    real_ok = True
    try:
        results = [evaluate(make_case(s), folder) for s in seeds]
        text = report(results, a.split if not a.seeds else "seeds", len(results))
        if a.real:
            real_text, real_ok = real_files(folder)
            text += real_text
            print(real_text)
    finally:
        if not a.keep:
            shutil.rmtree(folder, ignore_errors=True)
    if a.show_failures or a.seeds:
        print(text)
    else:
        print("\n".join(text.split("\n## Per trap")[0].splitlines()[-9:]))
    if not a.no_write and not a.seeds and a.split == "test":
        OUT.mkdir(exist_ok=True)
        (OUT / "profiler_eval_unseen.md").write_text(text, encoding="utf-8")
        print(f"written {OUT / 'profiler_eval_unseen.md'}")
    ok = all("error" not in r for r in results) and real_ok
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
