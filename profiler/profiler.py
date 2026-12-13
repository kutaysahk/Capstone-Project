"""Data profiler: inspect a CSV or Excel file BEFORE any code is written and produce a Context Card.

The Context Card tells the agent how the file must be read: encoding, separator, number and
date formats, where the table starts, which rows are totals / cumulative / footnotes, and which
values look like numbers but are not. It is built only from the file itself (no knowledge of
the question), with the standard library + openpyxl, so it runs anywhere.

Usage:
    python profiler.py <file> [...]                          # readable summary (facts only)
    python profiler.py <file> --mode hints                   # summary with handling hints
    python profiler.py <file> --json [--mode hints]          # the Context Card the agent receives
    python profiler.py <file> [...] --out cards [--mode ...] # write <file>.<mode>.json cards
In code:
    from profiler import context_card
    card = context_card("data.xlsx")            # dict in the agent's schema (agent/docs/interfaces.md §4)

Two card modes (agent/docs/interfaces.md: hints must be a separate, labelled configuration):
- facts (default): what the file contains, no advice;
- hints: facts + how to handle each finding + a suggested read call.

Every finding has a stable `code` (e.g. ENCODING_CP1254, NUM_AMBIGUOUS_DOT) so that cards can be
checked automatically (see eval_profiler.py).
"""
import csv
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

MAX_ROWS = 20000  # enough for typical public tables; keeps memory small

# ---------------------------------------------------------------- patterns
TR_MONTHS = ["ocak", "subat", "mart", "nisan", "mayis", "haziran", "temmuz", "agustos", "eylul",
             "ekim", "kasim", "aralik"]
TR_DAYS = ["pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar"]  # Monday first
TR_TO_ASCII = str.maketrans("çğıİöşüÇĞIÖŞÜ", "cgiiosucgiosu")
TURKISH_LETTERS = set("çğıİöşüÇĞÖŞÜ")
MISSING_TOKENS = {"-", "--", "..", "...", "—", "–", "x", "X", "NA", "N/A", "n/a", "na", ":", "?"}
TOTAL_WORDS = {"toplam", "genel toplam", "turkiye toplami", "total", "grand total"}  # a total by their wording
# A country name is a total only in a table of its parts (provinces, regions), not in a list of countries,
# so these labels need evidence from the data (see confirmed_total).
AREA_TOTALS = {"turkiye", "turkey", "tr"}
TOTAL_LABELS = TOTAL_WORDS | AREA_TOTALS
# What pandas.read_csv / read_excel turn into NaN by default.
PANDAS_NA = {"", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND", "1.#QNAN", "<NA>", "N/A",
             "NA", "NULL", "NaN", "None", "n/a", "nan", "null"}
SENTINELS = {-1, -9, -99, -999, -9999, -9.99, -99.9, -99.99, -999.9, 999, 9999, 99999, 999999}
FOOTNOTE_START = re.compile(r"^(kaynak|not|notlar|source|note|\(\*|\*|\(-\)|\(\d+\))", re.I)

RE = {
    "date_dmy": re.compile(r"^\d{1,2}([./-])\d{1,2}\1\d{4}$"),                      # 17.09.2025, 01-01-2025 (EVDS)
    "date_dmy_time": re.compile(r"^\d{1,2}([./-])\d{1,2}\1\d{4}[ T]\d{1,2}:\d{2}(:\d{2})?$"),  # 09.02.2017 20:00
    "date_tr_text": re.compile(r"^(\d{1,2} )?([a-z]+) (\d{4})( [a-z]+)?$"),           # 17 Eylül 2025 Çarşamba (after norm)
    "unit_line": re.compile(r"^\(([^()]{1,40})\)$"),                                 # (Bin TL)
    "date_iso": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "period_ym": re.compile(r"^\d{4}-\d{2}$"),
    "year": re.compile(r"^(19|20)\d{2}$"),
    "tr_thousands": re.compile(r"^-?\d{1,3}(\.\d{3})+(,\d+)?$"),   # 1.234.567 or 1.234,56
    "tr_decimal": re.compile(r"^-?\d+,\d+$"),                     # 12,5
    "en_thousands": re.compile(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$"),  # 1,234,567.89
    "plain_int": re.compile(r"^-?\d+$"),
    "plain_dec": re.compile(r"^-?\d+\.\d+$"),
    "code_prefix": re.compile(r"^\[[^\]]+\]\s*"),
    "meta_kv": re.compile(r"^\s*([^:]{2,40}):\s*(.+?)\s*$"),
}
AMBIGUOUS_DOT = re.compile(r"^-?[1-9]\d{0,2}\.\d{3}$")    # '86.047': thousands in Turkish, decimal in English
AMBIGUOUS_COMMA = re.compile(r"^-?[1-9]\d{0,2},\d{3}$")  # '12,345': decimal in Turkish, thousands in English


def norm(s):
    """Turkish-safe comparison key: ASCII letters first, then lowercase, single spaces."""
    return re.sub(r"\s+", " ", str(s).strip().translate(TR_TO_ASCII).lower())


def col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ---------------------------------------------------------------- value classification
def classify(v):
    """Return the kind of a single cell value."""
    if v is None:
        return "empty"
    if isinstance(v, bool):
        return "text"
    if isinstance(v, int):
        return "num_int"
    if isinstance(v, float):
        return "num_float"
    if hasattr(v, "year"):
        return "date_native"
    s = str(v).strip()
    if s == "":
        return "empty"
    if s in MISSING_TOKENS:
        return "missing_token"
    if RE["date_dmy"].match(s):
        return "date_dmy"
    if RE["date_dmy_time"].match(s):
        return "date_dmy_time"
    if RE["date_iso"].match(s):
        return "date_iso"
    if RE["period_ym"].match(s):
        return "period_ym"
    if RE["year"].match(s):
        return "year_text"
    if AMBIGUOUS_DOT.match(s):
        return "num_ambiguous_dot"
    if AMBIGUOUS_COMMA.match(s):
        return "num_ambiguous_comma"
    if RE["tr_thousands"].match(s) or RE["tr_decimal"].match(s):
        return "num_tr"
    if RE["en_thousands"].match(s):
        return "num_en"
    if RE["plain_int"].match(s):
        return "num_plain_int"
    if RE["plain_dec"].match(s):
        return "num_plain_dec"
    n = norm(s)
    if n in TR_MONTHS:
        return "month_tr"
    m = RE["date_tr_text"].match(n)
    if m and m.group(2) in TR_MONTHS and (not m.group(4) or m.group(4).strip() in TR_DAYS):
        return "date_tr_text"
    parts = n.split("-")
    if len(parts) == 2 and all(p.strip() in TR_MONTHS for p in parts):
        return "cumulative_period"
    return "text"


NUMERIC_KINDS = {"num_int", "num_float", "num_tr", "num_en", "num_plain_int", "num_plain_dec", "num_ambiguous_dot",
                 "num_ambiguous_comma"}
TEXT_NUMERIC_KINDS = NUMERIC_KINDS - {"num_int", "num_float"}


def number_style(count, file_style=None):
    """Decide how ',' and '.' are used in one column, from evidence only. Returns (style, basis).

    style: "tr" (1.234,5), "en" (1,234.5), "mixed", "unknown" or None (no separators to interpret).
    basis: "column" (unambiguous values in this column), "file" (other columns of the file),
    "pattern" (separator always followed by 3 digits next to plain integers below 1000).
    '86.047' or '12,345' alone can be read both ways, so they never decide by themselves.
    """
    tr, en = count["num_tr"], count["num_en"] + count["num_plain_dec"]
    ad, ac = count["num_ambiguous_dot"], count["num_ambiguous_comma"]
    if not (tr or count["num_en"] or ad or ac):
        return None, None
    if tr and en:
        return "mixed", "column"
    if tr:
        return "tr", "column"
    if en:
        return "en", "column"
    if file_style in ("tr", "en"):
        return file_style, "file"
    if count.get("small_int") and bool(ad) != bool(ac):
        return ("tr" if ad else "en"), "pattern"
    return "unknown", None


def to_number(v, style=None):
    """Number from a cell, using the column's number style; None if it is not a number."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if style == "tr":
        s = s.replace(".", "").replace(",", ".")
    elif style == "en":
        s = s.replace(",", "")
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


def confirmed_total(grid, r, rows, columns, label_col):
    """Why row r is an aggregate of the other rows, or None: its values are their sums (within its group),
    or its bracket code is the start of other rows' codes ('[TR]' above '[TR10]')."""
    code = RE["code_prefix"].match(str(grid[r][label_col] or "").strip())
    if code:
        c = code.group(0).strip()[1:-1]
        below = [q for q in rows if q != r and (m := RE["code_prefix"].match(str(grid[q][label_col] or "").strip()))
                 and m.group(0).strip()[1:-1].startswith(c) and m.group(0).strip()[1:-1] != c]
        if len(below) >= 2:
            return f"its code [{c}] starts the codes of {len(below)} other rows"
    num_cols = [c for c in columns if c.get("num_style") is not None or c["type"] in NUMERIC_KINDS]
    key_cols = [i for i, c in enumerate(columns) if c not in num_cols and i != label_col and c["type"] != "empty"]
    group = [q for q in rows if q != r and all(grid[q][i] == grid[r][i] for i in key_cols)]
    if len(group) < 2:
        return None
    hits = tries = 0
    for c in num_cols:
        i = next(j for j, cc in enumerate(columns) if cc is c)
        tot = to_number(grid[r][i], c.get("num_style"))
        parts = [to_number(grid[q][i], c.get("num_style")) for q in group]
        parts = [x for x in parts if x is not None]
        if tot is None or not parts or tot == 0:
            continue
        tries += 1
        hits += abs(sum(parts) - tot) <= 0.01 * abs(tot)
    return "its values are the sums of the other rows" if tries and hits >= 0.5 * tries else None


def file_number_style(sheets):
    """'tr' or 'en' when the file's unambiguous numbers all follow one convention, else None."""
    c = Counter()
    for sh in sheets:
        for row in sh["grid"]:
            for v in row:
                if isinstance(v, str):
                    c[classify(v)] += 1
    tr, en = c["num_tr"], c["num_en"] + c["num_plain_dec"]
    return "tr" if tr and not en else "en" if en and not tr else None


# ---------------------------------------------------------------- readers
def sniff_encoding(raw: bytes):
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", "UTF-8 byte-order mark"
    try:
        raw.decode("utf-8")
        return "utf-8", "decodes as UTF-8"
    except UnicodeDecodeError as e:
        pass
    text = raw.decode("cp1254", errors="replace")
    tr = sum(ch in TURKISH_LETTERS for ch in text)
    return "cp1254", f"not valid UTF-8; cp1254 gives {tr} Turkish letters (e.g. 'İ', 'ş', 'ğ')"


def sniff_separator(text):
    lines = [ln for ln in text.splitlines()[:50] if ln.strip()]
    best, best_score = ",", -1
    for sep in [";", ",", "\t", "|"]:
        counts = [len(next(csv.reader([ln], delimiter=sep))) for ln in lines]
        common = Counter(counts).most_common(1)[0]
        score = common[0] * common[1] if common[0] > 1 else 0  # many columns, consistently
        if score > best_score:
            best, best_score = sep, score
    return best


def read_csv_grid(path):
    raw = Path(path).read_bytes()
    enc, why = sniff_encoding(raw)
    text = raw.decode(enc)
    sep = sniff_separator(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=sep))[:MAX_ROWS]
    width = max((len(r) for r in rows), default=0)
    grid = [[(c if c != "" else None) for c in r] + [None] * (width - len(r)) for r in rows]
    newline = "CRLF" if b"\r\n" in raw[:5000] else "LF"
    return {"encoding": enc, "encoding_evidence": why, "separator": sep, "newline": newline}, [
        {"name": None, "grid": grid, "text_types": None, "formats": None, "merged": [], "filled": None}]


def read_xlsx_sheets(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        grid, text_types, formats, filled = [], [], [], []
        for r_i, row in enumerate(ws.iter_rows()):
            if r_i >= MAX_ROWS:
                break
            grid.append([c.value for c in row])
            text_types.append([c.data_type == "s" for c in row])
            formats.append([c.number_format for c in row])
            filled.append([bool(getattr(c, "fill", None) and c.fill.fill_type) for c in row])
        merged = [(m.min_row - 1, m.max_row - 1, m.min_col - 1, m.max_col - 1) for m in ws.merged_cells.ranges]
        sheets.append({"name": ws.title, "grid": grid, "text_types": text_types, "formats": formats, "merged": merged,
                       "filled": filled})
    return {}, sheets


# ---------------------------------------------------------------- table layout
def nonempty(row):
    return [i for i, v in enumerate(row) if v is not None and str(v).strip() != ""]


DATE_KINDS = {"period_ym", "date_dmy", "date_dmy_time", "date_iso", "year_text", "month_tr", "cumulative_period",
              "date_native", "date_tr_text"}


def coarse(kind):
    if kind == "empty":
        return "empty"
    if kind in NUMERIC_KINDS or kind == "missing_token":
        return "num"
    if kind in DATE_KINDS:
        return "date"
    return "text"


def find_layout(grid, merged=(), filled=None):
    """Split a sheet into metadata rows, header rows, data rows and trailing footnote rows (0-based).

    Table rows have 2+ filled cells. Each column gets its dominant kind (number / date / text) from the
    lower part of the table; header rows are the top table rows whose cells do not match those kinds.
    A row right above the table whose only value is a merged cell spanning 2+ columns is a header row
    (a group label over several columns), not metadata.
    """
    n = len(grid)
    table = [r for r in range(n) if len(nonempty(grid[r])) >= 2]
    while table and table[0] > 0 and any(r0 == table[0] - 1 and c1 > c0 for (r0, r1, c0, c1) in merged):
        table.insert(0, table[0] - 1)
    if not table:
        return {"metadata": [r for r in range(n) if nonempty(grid[r])], "header": [], "data": (n, n - 1),
                "footnotes": [], "empty_inside": []}
    first_t, last_t = table[0], table[-1]
    width = max(len(r) for r in grid)
    sample = table[max(1, len(table) // 5):] or table
    dom = {}
    for c in range(width):
        kinds = Counter(coarse(classify(grid[r][c])) for r in sample if c < len(grid[r]))
        kinds.pop("empty", None)
        if kinds:
            dom[c] = kinds.most_common(1)[0][0]
    typed = [c for c, k in dom.items() if k in ("num", "date")]

    def status(r):
        """'header' or 'data' when the typed columns show it; 'undecided' when they are all empty in this row."""
        if not typed:
            return "header" if r == first_t else "data"  # all-text table: only the first row can be the header
        cells = [c for c in typed if c < len(grid[r]) and coarse(classify(grid[r][c])) != "empty"]
        if not cells:
            return "header" if styled_like_header(r) else "undecided"
        return "header" if sum(coarse(classify(grid[r][c])) != dom[c] for c in cells) / len(cells) >= 0.5 else "data"

    def styled_like_header(r):
        """Excel only: a row whose number columns are covered by a merged cell, or are shaded while the number
        cells below are not, is part of the header (TÜİK puts a merged, shaded band under the column names)."""
        if any(r0 <= r <= r1 and any(c0 <= c <= c1 for c in typed) for (r0, r1, c0, c1) in merged):
            return True
        if not filled:
            return False
        def shaded(q):
            return [filled[q][c] for c in typed if c < len(filled[q])]
        body = [x for q in sample[-20:] for x in shaded(q)]
        mine = shaded(r)
        return bool(mine) and sum(mine) > 0.5 * len(mine) and sum(body) < 0.2 * max(len(body), 1)

    def note_line(r):
        cells = nonempty(grid[r])
        txt = str(grid[r][cells[0]]).strip() if len(cells) == 1 else ""
        return bool(RE["unit_line"].match(txt) or FOOTNOTE_START.match(txt) or RE["meta_kv"].match(txt))

    # Header rows need evidence (text where the column holds numbers or dates). A row with its typed cells
    # all empty (a holiday in EVDS, a missing first value) is data unless a header row follows it.
    candidates = [r for r in range(first_t, last_t + 1) if nonempty(grid[r])][:12]
    last_header = None
    for r in candidates:
        st = status(r)
        if st == "header":
            last_header = r
        elif st == "data":
            break
    data_start = first_t if last_header is None else last_header + 1
    while data_start <= last_t and (not nonempty(grid[data_start]) or note_line(data_start)):
        data_start += 1
    header = [r for r in range(first_t, data_start) if nonempty(grid[r])]
    metadata = [r for r in range(first_t) if nonempty(grid[r])]
    footnotes = [r for r in range(last_t + 1, n) if nonempty(grid[r])]
    empty_inside = [r for r in range(data_start, last_t + 1) if not nonempty(grid[r])]
    return {"metadata": metadata, "header": header, "data": (data_start, last_t), "footnotes": footnotes,
            "empty_inside": empty_inside}


def header_names(grid, header_rows, merged, width):
    """One name per column, joining multi-row headers and spreading merged cells across their span."""
    names = [[] for _ in range(width)]
    for r in header_rows:
        row = list(grid[r]) + [None] * (width - len(grid[r]))
        filled = list(row)
        for (r0, r1, c0, c1) in merged:
            if r0 <= r <= r1:
                for c in range(c0, min(c1, width - 1) + 1):
                    filled[c] = grid[r0][c0] if c0 < len(grid[r0]) else None
        for c in range(width):
            v = filled[c]
            if v is not None and str(v).strip() and (not names[c] or names[c][-1] != str(v)):
                names[c].append(str(v))
    return [" | ".join(parts) if parts else None for parts in names]


# ---------------------------------------------------------------- findings
def add(findings, code, fact, hint=None, **where):
    """fact = what the file contains (always in the card); hint = how to handle it (only in hints mode)."""
    findings.append({"code": code, "fact": fact, "hint": hint, **where})


def analyse_column(c, name, values, text_flags, fmts, findings, sheet, file_style=None):
    where = {"sheet": sheet, "column": col_letter(c), "column_name": name}
    kinds = [classify(v) for v in values]
    count = Counter(k for k in kinds if k != "empty")
    total = sum(count.values())
    if not total:
        return {"column": col_letter(c), "name": name, "type": "empty"}
    main = count.most_common(1)[0][0]
    raw_strings = [v for v in values if isinstance(v, str)]

    if any(v != v.strip() for v in raw_strings if v.strip()):
        n = sum(1 for v in raw_strings if v.strip() and v != v.strip())
        add(findings, "TRAILING_SPACES", f"{n} values have leading/trailing spaces (e.g. {next(v for v in raw_strings if v.strip() and v != v.strip())!r}).", "Strip values before comparing or filtering.", **where)
    if text_flags is not None:
        as_text = [k for k, t in zip(kinds, text_flags) if t and k in TEXT_NUMERIC_KINDS]
        if as_text and len(as_text) >= 0.5 * total:
            add(findings, "NUM_AS_TEXT", f"{len(as_text)} numeric-looking values are stored as text cells in Excel.", "pd.read_excel converts some of them silently (e.g. '62.097' -> 62.097); read with dtype=str and convert yourself.", **where)
    count["small_int"] = sum(1 for v, k in zip(values, kinds) if k == "num_plain_int" and abs(int(str(v).strip())) < 1000)
    style, basis = number_style(count, file_style)
    def first(*ks):
        return str(next(v for v, k in zip(values, kinds) if k in ks)).strip()
    why = {"column": "other values in this column show it",
           "file": "other columns of this file use the same convention",
           "pattern": "the separator is always followed by exactly 3 digits and the column also holds plain whole numbers below 1000"}.get(basis, "")
    if style == "tr":
        if count["num_tr"] or count["num_ambiguous_comma"]:
            ex = first("num_tr", "num_ambiguous_comma")
            has_comma = bool(count["num_ambiguous_comma"]) or any("," in str(v) for v, k in zip(values, kinds) if k == "num_tr")
            add(findings, "NUM_TR_FORMAT", f"Numbers are written in Turkish format (e.g. {ex!r}): '.' separates thousands" + (", ',' marks decimals." if has_comma else "."), "Use thousands='.'" + (", decimal=','." if has_comma else "."), **where)
        if count["num_ambiguous_dot"]:
            ex = first("num_ambiguous_dot")
            add(findings, "NUM_AMBIGUOUS_DOT", f"{count['num_ambiguous_dot']} values like {ex!r} have a single '.' followed by 3 digits; in this column '.' separates thousands ({ex!r} = {ex.replace('.', '')}), because {why}.", f"Default parsing reads {ex!r} as the decimal {ex}; remove '.' before converting.", **where)
    elif style == "en":
        if count["num_en"] or count["num_ambiguous_comma"]:
            ex = first("num_en", "num_ambiguous_comma")
            extra = f" ({ex!r} = {ex.replace(',', '')}, because {why})" if not count["num_en"] else ""
            add(findings, "NUM_EN_FORMAT", f"Numbers use ',' as thousands separator (English format){extra}.", "Use thousands=','.", **where)
    elif style == "mixed":
        add(findings, "NUM_MIXED_FORMAT", f"The column mixes Turkish-format numbers (e.g. {first('num_tr')!r}) with English-format ones (e.g. {first('num_en', 'num_plain_dec')!r}).", "Convert value by value; a single thousands/decimal setting is wrong for part of the column.", **where)
    elif style == "unknown":
        ex = first("num_ambiguous_dot", "num_ambiguous_comma")
        sep = "." if "." in ex else ","
        add(findings, "NUM_AMBIGUOUS_FORMAT", f"{count['num_ambiguous_dot'] + count['num_ambiguous_comma']} values like {ex!r} can be read two ways ({ex.replace(sep, '')} or {ex.replace(',', '.')}), and nothing in the file settles which.", "Decide from what the column measures (e.g. a count cannot have decimals) and say which reading you used.", **where)
    others = Counter(coarse(k) for k in kinds if k not in ("empty", "missing_token"))
    numeric_col = bool(others) and others.most_common(1)[0][0] == "num"
    na_values = Counter(v.strip() for v in raw_strings if v.strip() in PANDAS_NA)
    if na_values and others and not numeric_col:
        tok, n = na_values.most_common(1)[0]
        ex = [v for v, _ in Counter(v.strip() for v in raw_strings if v.strip() not in PANDAS_NA).most_common(3)]
        add(findings, "NA_IS_VALUE", f"{n} cells hold {tok!r} as a real value in a text column (next to values like {ex}), e.g. a code; pandas reads {tok!r} as missing by default.", "Read with keep_default_na=False (and list the real missing markers in na_values).", **where)
    if count["missing_token"] and (numeric_col or not others):
        toks = sorted({str(v).strip() for v, k in zip(values, kinds) if k == "missing_token"})
        add(findings, "MISSING_TOKEN", f"{count['missing_token']} cells hold {toks} instead of a number (missing values).", f"isna() does not see them; use na_values={toks}.", **where)
    if count["date_dmy"] or count["date_dmy_time"]:
        texts = [str(v).strip() for v, k in zip(values, kinds) if k in ("date_dmy", "date_dmy_time")]
        ex = texts[0]
        sep = re.search(r"[./-]", ex).group(0)
        parts = [re.split(r"[./-]", t.split()[0]) for t in texts]
        first_big = any(int(a) > 12 for a, b, _ in parts)
        second_big = any(int(b) > 12 for a, b, _ in parts)
        timed = " %H:%M" if count["date_dmy_time"] else ""
        if second_big and not first_big:
            add(findings, "DATE_MDY", f"Dates are text in month-first MM{sep}DD{sep}YYYY form (e.g. {ex!r}; a second part above 12 shows it).", f"Use format='%m{sep}%d{sep}%Y{timed}'.", **where)
        else:
            proof = "a first part above 12 shows it" if first_big else "no value has a day above 12, so day-first is the Turkish convention, not proven by the file"
            form = f"DD{sep}MM{sep}YYYY" + (" HH:MM" if timed else "")
            add(findings, "DATE_DMY", f"Dates are text in day-first {form} form (e.g. {ex!r}; {proof}).", f"pd.to_datetime without format reads them month-first or fails; use format='%d{sep}%m{sep}%Y{timed}'.", **where)
    if count["date_tr_text"]:
        texts = [str(v).strip() for v, k in zip(values, kinds) if k == "date_tr_text"]
        wrong = [t for t in texts if (k := period_key(t)) and k[2] and (m := RE["date_tr_text"].match(norm(t))) and m.group(4)
                 and _weekday(k) != TR_DAYS.index(m.group(4).strip())]
        extra = f" {len(wrong)} of them name the wrong weekday for their date (e.g. {wrong[0]!r})." if wrong else ""
        add(findings, "DATE_TR_TEXT", f"Dates are written out in Turkish (e.g. {texts[0]!r}): day, month name, year" + (", weekday" if any(len(t.split()) == 4 for t in texts) else "") + f".{extra}",
            "pd.to_datetime cannot read Turkish month names; map the month names (Ocak=1 … Aralık=12) yourself and drop the weekday.", **where)
    if count["period_ym"] and main == "period_ym":
        add(findings, "PERIOD_TEXT", "Periods are text in 'YYYY-MM' form.", "Parse them or compare them as strings.", **where)
    if count["month_tr"]:
        add(findings, "MONTH_NAMES_TR", "Values include Turkish month names (Ocak … Aralık).", "Map them to month numbers yourself; locale parsing is not available.", **where)
    if count["cumulative_period"]:
        ex = next(str(v).strip() for v, k in zip(values, kinds) if k == "cumulative_period")
        add(findings, "CUMULATIVE_ROWS", f"{count['cumulative_period']} rows carry a month-range label (e.g. {ex!r}): cumulative totals from January, mixed with the monthly rows.", "Drop them before summing or ranking months.", **where)
    coded = sum(1 for v in raw_strings if v.strip() and RE["code_prefix"].match(v.strip()))
    if coded and coded >= 0.2 * sum(1 for v in raw_strings if v.strip()):
        ex = next(v.strip() for v in raw_strings if RE["code_prefix"].match(v.strip()))
        add(findings, "CODE_PREFIX", f"Labels start with a code in brackets (e.g. {ex!r}).", "Strip the code, or use it as the key, before joining on names.", **where)
    if any(ch in "İı" for v in raw_strings for ch in v):
        add(findings, "TURKISH_I", "Values contain the Turkish letters 'İ'/'ı'.", "str.lower()/upper() are not Turkish-aware ('İzmir'.upper() -> 'İZMIR'); compare with a normalised key.", **where)
    if numeric_col:
        nums = [x for x in (to_number(v, style) for v, k in zip(values, kinds) if k in NUMERIC_KINDS) if x is not None]
        if len(nums) >= 20:
            v, n = Counter(nums).most_common(1)[0]
            rest = [x for x in nums if x != v]
            if rest and n >= max(5, 0.02 * len(nums)) and (
                    (v < 0 and sum(x < 0 for x in rest) <= 0.02 * len(rest))
                    or (v in SENTINELS and (v > 3 * max(rest) > 0 or v < min(rest)))):
                shown = int(v) if float(v).is_integer() else v
                add(findings, "SENTINEL_VALUE", f"{n} cells hold {shown} while the other values range {min(rest):g}…{max(rest):g}: a code for 'no data', not a measurement.", f"Treat {shown} as missing before computing (na_values=[{shown!r}] or replace).", **where)
    ints, floats = count["num_int"], count["num_float"]
    if ints and floats:
        add(findings, "MIXED_NUMERIC_TYPES", f"Column mixes {ints} integer and {floats} decimal values.", "Cast to float.", **where)
    if fmts is not None and (ints or floats):
        nums = [(v, f) for v, f in zip(values, fmts) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        decs = Counter(len(repr(float(v)).split(".")[1].rstrip("0")) for v, _ in nums if isinstance(v, float))
        shown = Counter(f for _, f in nums).most_common(1)[0][0]
        shown_dec = len(shown.split(".")[1]) if "." in shown and shown.replace(".", "").replace("0", "").replace("#", "").replace(",", "") == "" else None
        if shown_dec is not None and decs and max(decs) > shown_dec:
            add(findings, "DISPLAY_ROUNDED", f"Excel displays {shown_dec} decimals (format {shown!r}) but the stored values have up to {max(decs)}.", "Use the stored values; do not round to what Excel shows.", **where)
        elif shown_dec and ints and not floats:
            add(findings, "DISPLAY_ROUNDED", f"Whole numbers are displayed with {shown_dec} decimals (format {shown!r}).", "They are integers.", **where)
        few = sum(n for d, n in decs.items() if d <= 2)
        many = sum(n for d, n in decs.items() if d >= 5)
        if few >= 5 and many >= 5:
            add(findings, "PRECISION_VARIES", f"Decimal places vary within the column (count by number of decimals: {dict(sorted(decs.items()))}).", "Some values are rounded more than others; do not compare them exactly.", **where)
    out = {"column": col_letter(c), "name": name, "type": main, "non_empty": total}
    if style:
        out["num_style"] = style
        out["decimal_comma"] = style == "tr" and any("," in str(v) for v, k in zip(values, kinds) if k in ("num_tr", "num_ambiguous_comma"))
    return out


def period_key(v):
    """Sortable (year, month, day) for a date-like cell, else None. Text is compared as dates, not strings."""
    if hasattr(v, "year") and hasattr(v, "month"):
        return (v.year, v.month, getattr(v, "day", 1), getattr(v, "hour", 0) * 60 + getattr(v, "minute", 0))
    k = classify(v)
    s = str(v).strip() if v is not None else ""
    try:
        if k == "year_text":
            return (int(s), 0, 0, 0)
        if k in ("period_ym", "date_iso"):
            parts = [int(x) for x in s.split("-")]
            return tuple(parts + [0] * (4 - len(parts)))
        if k in ("date_dmy", "date_dmy_time"):
            d, m, y = (int(x) for x in re.split(r"[./-]", s.split()[0]))
            hm = s.split()[1].split(":") if " " in s else ["0", "0"]
            return (y, m, d, int(hm[0]) * 60 + int(hm[1]))
        if k == "date_tr_text":
            g = RE["date_tr_text"].match(norm(s))
            return (int(g.group(3)), TR_MONTHS.index(g.group(2)) + 1, int(g.group(1) or 0), 0)
    except (ValueError, AttributeError):
        return None
    return None


def _weekday(key):
    import datetime
    try:
        return datetime.date(key[0], key[1], key[2]).weekday()
    except ValueError:
        return None


def series_gaps(keys):
    """Missing periods in a regular time series. keys: period_key tuples in row order.

    Returns None when the column is not a regular series (unsorted, irregular repeats such as transaction dates,
    or too short); otherwise (frequency, first, last, missing periods as keys)."""
    import datetime
    keys = [k for k in keys if k]
    if len(keys) < 6:
        return None
    steps = [(a < b) - (a > b) for a, b in zip(keys, keys[1:]) if a != b]
    if not steps or max(steps.count(1), steps.count(-1)) < 0.9 * len(steps):
        return None  # not ordered by time: events, not a series
    counts = Counter(keys)
    if len(set(counts.values())) > 1:
        return None  # periods repeat unevenly (e.g. several transactions per day): not a series per period
    present = sorted(counts)
    if all(k[1] == 0 for k in present):
        freq, full = "yearly", [(y, 0, 0, 0) for y in range(present[0][0], present[-1][0] + 1)]
    elif all(k[2] == 0 for k in present):
        freq, full, (y, m) = "monthly", [], present[0][:2]
        while (y, m) <= present[-1][:2]:
            full.append((y, m, 0, 0))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    else:
        try:
            dates = [datetime.datetime(k[0], k[1], k[2]) + datetime.timedelta(minutes=k[3]) for k in present]
        except ValueError:
            return None
        gaps = Counter(b - a for a, b in zip(dates, dates[1:]))
        step = min(gaps)
        if step not in (datetime.timedelta(days=1), datetime.timedelta(hours=1)):
            return None
        freq = "daily" if step == datetime.timedelta(days=1) else "hourly"
        full, d = [], dates[0]
        while d <= dates[-1]:
            full.append((d.year, d.month, d.day, d.hour * 60 + d.minute))
            d += step
        if len(full) > 50 * len(present):
            return None
    missing = [k for k in full if k not in counts]
    return freq, present[0], present[-1], missing


def show_key(k, freq):
    if freq == "yearly":
        return f"{k[0]}"
    if freq == "monthly":
        return f"{k[0]}-{k[1]:02d}"
    if freq == "hourly":
        return f"{k[0]}-{k[1]:02d}-{k[2]:02d} {k[3] // 60:02d}:{k[3] % 60:02d}"
    return f"{k[0]}-{k[1]:02d}-{k[2]:02d}"


SCALE_WORDS = {"bin": 1_000, "thousand": 1_000, "thousands": 1_000, "1000": 1_000, "1.000": 1_000,
               "milyon": 1_000_000, "million": 1_000_000, "millions": 1_000_000, "mn": 1_000_000,
               "milyar": 1_000_000_000, "billion": 1_000_000_000, "billions": 1_000_000_000, "bn": 1_000_000_000}
UNIT_WORDS = {"tl", "try", "usd", "$", "eur", "euro", "dolar", "avro", "kisi", "adet", "ton", "kg", "%", "yuzde", "m3",
              "kwh", "mwh", "gwh", "km", "ha", "dekar", "hane", "person", "persons", "units", "tonnes", "litre", "lt"}


def parse_unit(text):
    """(scale, unit) from a short unit text such as 'Bin TL', 'Milyon $', '%'; (None, None) if it is not one."""
    words = [w for w in re.split(r"[\s/']+", norm(text)) if w]
    if not words or len(words) > 4:
        return None, None
    scale = next((SCALE_WORDS[w] for w in words if w in SCALE_WORDS), None)
    if scale or any(w in UNIT_WORDS for w in words):
        return scale, text.strip()
    return None, None


def unit_rest(text):
    """'Bin TL' -> 'TL' (the unit without its scale word)."""
    rest = [w for w in text.split() if norm(w) not in SCALE_WORDS]
    return " ".join(rest) or "units"


def label_column(grid, data_rows, width):
    """First column that is mostly text in the data rows (the row label)."""
    for c in range(width):
        kinds = [classify(grid[r][c]) for r in data_rows if c < len(grid[r])]
        k = Counter(x for x in kinds if x != "empty")
        if k and k.most_common(1)[0][0] in {"text", "period_ym", "date_dmy", "date_dmy_time", "date_iso", "date_tr_text",
                                             "month_tr", "year_text", "cumulative_period"}:
            return c
    return 0


def profile_sheet(sheet, findings, n_sheets, file_style=None):
    grid, name = sheet["grid"], sheet["name"]
    width = max((len(r) for r in grid), default=0)
    grid = [list(r) + [None] * (width - len(r)) for r in grid]
    lay = find_layout(grid, sheet["merged"], sheet.get("filled"))
    d0, d1 = lay["data"]
    data_rows = [r for r in range(d0, d1 + 1) if nonempty(grid[r])]
    loc = {"sheet": name}

    # metadata ("Key: value" lines above the table)
    metadata = {}
    for r in lay["metadata"]:
        txt = str(grid[r][nonempty(grid[r])[0]])
        m = RE["meta_kv"].match(txt)
        if m:
            metadata[m.group(1).strip()] = m.group(2).strip()
        else:
            metadata.setdefault("title", txt.strip())
    if lay["metadata"]:
        add(findings, "METADATA_ROWS", f"Rows {lay['metadata'][0] + 1}–{lay['metadata'][-1] + 1} hold titles/metadata above the table.", "Skip them when reading.", **loc)
    meta_norm = {norm(k): v for k, v in metadata.items()}
    all_meta = norm(" ".join([name or ""] + [f"{k} {v}" for k, v in metadata.items()]))
    if "tahmin" in all_meta or "estimate" in all_meta:
        add(findings, "ESTIMATES", f"Sheet {name!r} holds estimates (tahmin), not measured values.", "Do not mix estimates with measured data.", **loc)
    for key in ("baz yili", "temel donem/yil", "temel donem", "temel yil", "base year"):
        if key in meta_norm:
            add(findings, "BASE_YEAR", f"Metadata names a base year/period {meta_norm[key]!r}.", "It is an index or price base, not the first year of data.", **loc)
            break
    if "zaman" in meta_norm and RE["year"].match(meta_norm["zaman"].strip()):
        add(findings, "YEAR_IN_METADATA", f"The year ({meta_norm['zaman']}) appears only in the metadata line 'Zaman', not as a column.", "Add the year to the rows yourself.", **loc)
    unit = next((v for k, v in metadata.items() if "birim" in norm(k) or "unit" in norm(k)), None)
    # a unit or scale line above the table or right under the header, e.g. '(Bin TL)' or 'Birim: Milyon TL'
    unit_rows = [r for r in lay["metadata"] + lay["header"] if len(nonempty(grid[r])) == 1]
    for r in unit_rows:
        txt = str(grid[r][nonempty(grid[r])[0]]).strip()
        for cand in [m.group(1) for m in re.finditer(r"\(([^()]{1,40})\)", txt)] + [v for k, v in metadata.items() if txt.startswith(k) and ("birim" in norm(k) or "unit" in norm(k))]:
            scale, unit_text = parse_unit(cand)
            if unit_text:
                unit = unit_text
                if scale:
                    add(findings, "UNIT_SCALE", f"Row {r + 1} says the values are in {cand.strip()!r}: a value of 1 in the table means {scale:,} {unit_rest(cand)}.".replace(",", "."),
                        f"Multiply by {scale:,} (or keep the unit and state it) when the question asks for plain amounts.".replace(",", "."), **loc)
                break

    # header
    names = header_names(grid, lay["header"], [m for m in sheet["merged"]], width)
    hdr_merged = [m for m in sheet["merged"] if lay["header"] and m[0] <= lay["header"][-1] and m[1] >= lay["header"][0]]
    if len(lay["header"]) > 1 or hdr_merged:
        add(findings, "MULTIROW_HEADER", f"Header spans {len(lay['header'])} rows ({', '.join(str(r + 1) for r in lay['header'])})"
            + (f" with {len(hdr_merged)} merged cells" if hdr_merged else "") + ".", "Build column names yourself (header=None + positions).", **loc)
    raw_names = [grid[lay["header"][-1]][c] if lay["header"] else None for c in range(width)]
    spaced = [str(v) for v in raw_names if isinstance(v, str) and v.strip() and v != v.strip()]
    if spaced:
        add(findings, "HEADER_SPACES", f"Column names with leading/trailing spaces: {spaced}.", "Strip df.columns.", **loc)
    tr_names = [str(v).strip() for v in raw_names if v and any(ch in TURKISH_LETTERS for ch in str(v))]
    if tr_names:
        add(findings, "HEADER_TURKISH", f"Column names contain Turkish letters: {tr_names[:6]}.", "Type them exactly or rename the columns.", **loc)
    year_cols = [p.strip() for nm in names if nm for p in nm.split(" | ") if RE["year"].match(p.strip())]
    if len(year_cols) >= 3:
        add(findings, "WIDE_YEARS", f"{len(year_cols)} columns are years ({year_cols[0]}…{year_cols[-1]}); the years are column names, not values.", "Melt to long format and cast year to int.", **loc)
    tot_cols = [col_letter(c) for c, nm in enumerate(names) if nm and any(norm(p) in TOTAL_LABELS for p in nm.split(" | "))]
    if tot_cols:
        add(findings, "TOTAL_COLUMN", f"Column(s) {', '.join(tot_cols)} are labelled as totals (Toplam) of the other columns.", "Summing all columns double-counts.", **loc)
    scaled = []
    for c, nm in enumerate(names):
        for m in re.finditer(r"\(([^()]{1,40})\)", nm or ""):
            sc, ut = parse_unit(m.group(1))
            if sc:
                scaled.append((c, m.group(1).strip(), sc))
                break
    for c, ut, sc in scaled:
        add(findings, "UNIT_SCALE", f"Column name says the values are in {ut!r}: a value of 1 means {sc:,} {unit_rest(ut)}.".replace(",", "."),
            f"Multiply by {sc:,} when the question asks for plain amounts.".replace(",", "."), sheet=name, column=col_letter(c), column_name=names[c])
    header_text = norm(" ".join(n for n in names if n))
    units = [u for u, keys in {"TRY": ["try", "tl", "turk lirasi"], "USD": ["usd", "$", "dolar"]}.items()
             if any(re.search(rf"(^|[\s\[(]){re.escape(k)}([\s\])]|$)", header_text) for k in keys)]
    if len(units) > 1:
        add(findings, "MULTI_UNIT", f"Values are given in more than one unit side by side ({' and '.join(units)}).", "Pick the column for the unit the question asks for.", **loc)
    change_cols = [nm for nm in names if nm and ("degisim" in norm(nm.split(" | ")[-1]) or "change" in norm(nm.split(" | ")[-1]))]
    if len(change_cols) >= 2:
        add(findings, "SIMILAR_COLUMNS", f"{len(change_cols)} different change-rate columns: {'; '.join(c.split(' | ')[-1].strip() for c in change_cols)}.", "Choose by exact meaning (annual inflation = change vs the same month last year).", **loc)

    named = [c for c in range(width) if names[c]]
    if lay["header"] and named:
        extra = [c for c in range(max(named) + 1, width) if any(grid[r][c] not in (None, "") for r in data_rows)]
        if extra:
            n_extra = sum(1 for r in data_rows if any(grid[r][c] not in (None, "") for c in extra))
            add(findings, "HEADER_SHORTER", f"The header names {len(named)} columns but {n_extra} data rows have {max(extra) + 1} fields: column(s) {', '.join(col_letter(c) for c in extra)} have no name.",
                "pandas then takes the first column as the index and every name moves one column to the left; check df.columns against the data (index_col=False, or name the columns yourself).", **loc)

    # columns
    columns = []
    for c in range(width):
        vals = [grid[r][c] for r in data_rows]
        tflags = [sheet["text_types"][r][c] for r in data_rows] if sheet["text_types"] else None
        fmts = [sheet["formats"][r][c] for r in data_rows] if sheet["formats"] else None
        columns.append(analyse_column(c, names[c], vals, tflags, fmts, findings, name, file_style))

    # rows: totals, order, footnotes
    lc = label_column(grid, data_rows, width)
    def total_label(r):
        for i, v in enumerate(grid[r]):
            key = norm(RE["code_prefix"].sub("", v.strip())) if isinstance(v, str) else None
            if key in TOTAL_WORDS:
                return v.strip(), None
            if key in AREA_TOTALS:
                why = confirmed_total(grid, r, data_rows, columns, i)
                if why:
                    return v.strip(), why
        return None
    totals = [(r + 1, *t) for r in data_rows if (t := total_label(r))]
    if totals:
        why = f" ({totals[0][2]})" if totals[0][2] else ""
        add(findings, "TOTAL_ROW", f"Row(s) {[t[0] for t in totals[:5]]} are total rows ({totals[0][1]!r}){why} among the item rows.", "Exclude them from sums, rankings and counts.", **loc)
    period_rows = [r for r in data_rows if period_key(grid[r][lc]) is not None]
    periods = [str(grid[r][lc]).strip() for r in period_rows]
    keys = [period_key(grid[r][lc]) for r in period_rows]
    if len(periods) >= 3:
        up = [i for i in range(len(keys) - 1) if keys[i] < keys[i + 1]]
        down = [i for i in range(len(keys) - 1) if keys[i] > keys[i + 1]]
        if len(down) > len(up):
            add(findings, "DESC_ORDER", f"Rows run newest first ({periods[0]} … {periods[-1]}).", "Sort before 'first/last', diff or pct_change.", **loc)
        breaks, main_dir = (up, "newest first") if len(down) > len(up) else (down, "oldest first")
        if breaks and len(breaks) <= 0.05 * len(periods):
            rows_txt = ", ".join(f"{period_rows[i] + 1}–{period_rows[i + 1] + 1} ({periods[i]} then {periods[i + 1]})" for i in breaks[:3])
            add(findings, "ORDER_BROKEN", f"Rows are mostly {main_dir} but the order breaks {len(breaks)} time(s): rows {rows_txt}.", "Never rely on row position; sort by the period column.", **loc)
    # time series: missing periods, and periods present without a value
    date_col = lc if period_key(next((grid[r][lc] for r in data_rows if grid[r][lc] is not None), None)) else next(
        (i for i, c in enumerate(columns) if c["type"] in DATE_KINDS - {"month_tr", "cumulative_period"}), None)
    if date_col is not None:
        keys = [period_key(grid[r][date_col]) for r in data_rows]
        g = series_gaps(keys)
        if g:
            freq, first, last, missing = g
            span = f"{freq} series from {show_key(first, freq)} to {show_key(last, freq)}"
            if missing:
                detail = ""
                if freq == "daily":
                    we = sum(1 for k in missing if _weekday(k) in (5, 6))
                    detail = f" ({we} Saturdays/Sundays, {len(missing) - we} weekdays)"
                ex = ", ".join(show_key(k, freq) for k in [k for k in missing if freq != "daily" or _weekday(k) < 5][:3] or missing[:3])
                add(findings, "SERIES_GAPS", f"Column {col_letter(date_col)} is a {span}; {len(missing)} {freq.replace('ily', 'y').replace('ly', '')}s are absent{detail}, e.g. {ex}.",
                    "Rows are not one per period: shift/diff/pct_change and 'previous period' span the gap. Reindex to the full calendar, or say which periods you compare.", **loc)
            num_idx = [i for i, c in enumerate(columns) if c.get("num_style") is not None or c["type"] in NUMERIC_KINDS]
            # rows present with every value cell empty (missing tokens are reported as MISSING_TOKEN);
            # only for one row per period, as in an EVDS download where holidays are empty rows
            no_value = [r for r in data_rows if num_idx and all(classify(grid[r][i]) == "empty" for i in num_idx)]
            if no_value and len(set(k for k in keys if k)) == len([k for k in keys if k]):
                add(findings, "SERIES_NO_VALUE", f"{len(no_value)} rows of the {span} have a date but no value (e.g. {str(grid[no_value[0]][date_col]).strip()!r}, row {no_value[0] + 1}), e.g. holidays.",
                    "Drop or fill them explicitly; mean/count and 'last value' change depending on what you do.", **loc)

    if lay["footnotes"]:
        ex = str(grid[lay["footnotes"][0]][nonempty(grid[lay["footnotes"][0]])[0]]).strip()
        add(findings, "FOOTNOTE_ROWS", f"{len(lay['footnotes'])} footnote rows below the table (rows {lay['footnotes'][0] + 1}–{lay['footnotes'][-1] + 1}, e.g. {ex!r}).", "Drop them.", **loc)
    if lay["empty_inside"]:
        add(findings, "EMPTY_ROWS", f"Empty rows inside the table: {[r + 1 for r in lay['empty_inside'][:5]]}.", None, **loc)

    if n_sheets > 1 and name and len(re.findall(r"(?:19|20)\d{2}", name)) > 1:
        add(findings, "SHEETNAME_YEARS", f"Sheet names contain more than one year (e.g. {name!r}).", "A regex taking the first year from the sheet name gets the wrong year.", **loc)

    return {
        "name": name, "rows": len(grid), "cols": width, "metadata": metadata, "unit": unit,
        "metadata_rows": [r + 1 for r in lay["metadata"]], "header_rows": [r + 1 for r in lay["header"]],
        "data_rows": [d0 + 1, d1 + 1], "n_data_rows": len(data_rows), "label_column": col_letter(lc),
        "footnote_rows": [r + 1 for r in lay["footnotes"]], "columns": columns,
    }


def letters_to_ranges(cols):
    """['C','D','E','G'] -> 'C–E, G'."""
    def idx(c):
        n = 0
        for ch in c:
            n = n * 26 + ord(ch) - 64
        return n
    nums = sorted({idx(c) for c in cols})
    out, start = [], nums[0]
    for a, b in zip(nums, nums[1:] + [None]):
        if b != a + 1:
            out.append(col_letter(start - 1) if start == a else f"{col_letter(start - 1)}–{col_letter(a - 1)}")
            if b:
                start = b
    return ", ".join(out)


def merge_findings(findings, n_sheets):
    """One finding per code (per sheet when there is one sheet): repeated column findings are merged."""
    merged = {}
    for f in findings:
        key = (f["code"], f.get("sheet") if n_sheets == 1 else None)
        if key not in merged:
            merged[key] = {**f, "columns": [], "sheets": []}
        m = merged[key]
        if f.get("column") and f["column"] not in m["columns"]:
            m["columns"].append(f["column"])
        if f.get("sheet") is not None and f["sheet"] not in m["sheets"]:
            m["sheets"].append(f["sheet"])
    out = []
    for m in merged.values():
        m.pop("column", None)
        m.pop("column_name", None)
        m.pop("sheet", None)
        if m["columns"]:
            m["where"] = "columns " + letters_to_ranges(m["columns"])
        if n_sheets > 1 and m["sheets"]:
            m["where"] = (m.get("where", "") + f" ({len(m['sheets'])}/{n_sheets} sheets)").strip()
        out.append(m)
    return out


# ---------------------------------------------------------------- public API
def profile(path):
    path = Path(path)
    findings = []
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        info, sheets = read_xlsx_sheets(path)
        fmt = "xlsx"
    else:
        info, sheets = read_csv_grid(path)
        fmt = "csv"
        if info["encoding"] == "cp1254":
            add(findings, "ENCODING_CP1254", f"Encoding is cp1254 (Turkish Windows): {info['encoding_evidence']}.", "Use encoding='cp1254'; UTF-8 fails and latin-1 garbles 'İ'/'ş'.")
        if info["separator"] != ",":
            add(findings, "SEPARATOR", f"Fields are separated by {info['separator']!r}.", f"Use sep={info['separator']!r}.")
    if len(sheets) > 1:
        add(findings, "MULTI_SHEET", f"The workbook has {len(sheets)} sheets: {[s['name'] for s in sheets][:6]}{' …' if len(sheets) > 6 else ''}.", "pd.read_excel reads only the first by default; use sheet_name=None.")
    file_style = file_number_style(sheets)
    sheet_cards = [profile_sheet(s, findings, len(sheets), file_style) for s in sheets]
    unique = merge_findings(findings, len(sheets))
    card = {"file": path.name, "format": fmt, "size_kb": round(path.stat().st_size / 1024, 1), **info,
            "sheets": sheet_cards, "findings": unique}
    card["read_hint"] = read_hint(card)
    return card


def read_hint(card):
    codes = {f["code"] for f in card["findings"]}
    s0 = card["sheets"][0]
    if card["format"] == "csv":
        args = [f"encoding={card.get('encoding', 'utf-8')!r}", f"sep={card.get('separator', ',')!r}"]
        if "NUM_TR_FORMAT" in codes or "NUM_AMBIGUOUS_DOT" in codes:
            args += ["thousands='.'", "decimal=','"]
        elif "NUM_EN_FORMAT" in codes:
            args += ["thousands=','"]
        toks = sorted({t for f in card["findings"] if f["code"] == "MISSING_TOKEN" for t in re.findall(r"'([^']+)'", f["fact"].split(" instead")[0])})
        if toks:
            args.append(f"na_values={toks}")
        if s0["metadata_rows"]:
            args.append(f"skiprows={s0['header_rows'][0] - 1}")
        return f"pd.read_csv(path, {', '.join(args)})"
    args = ["sheet_name=None" if "MULTI_SHEET" in codes else f"sheet_name={s0['name']!r}"]
    if "MULTIROW_HEADER" in codes or s0["metadata_rows"]:
        args.append("header=None")
    if "NUM_AS_TEXT" in codes:
        args.append("dtype=str")
    if "MISSING_TOKEN" in codes:
        args.append("na_values=['-']")
    hint = f"pd.read_excel(path, {', '.join(args)})"
    if "header=None" in hint:
        hint += f"  # data rows are Excel rows {s0['data_rows'][0]}–{s0['data_rows'][1]} (iloc {s0['data_rows'][0] - 1}:{s0['data_rows'][1]})"
    if "FOOTNOTE_ROWS" in codes:
        hint += f"  # then drop footnote rows {s0['footnote_rows']} (keep rows whose first column is a period)"
    return hint


def render(card, max_findings=25, hints=True):
    """Readable summary of a profile (for people; the agent gets context_card())."""
    out = [f"CONTEXT CARD — {card['file']} ({card['format']}, {card['size_kb']} KB)"]
    if card["format"] == "csv":
        out.append(f"encoding={card['encoding']}, separator={card['separator']!r}, newline={card['newline']}")
    for s in card["sheets"][:3]:
        label = f"sheet {s['name']!r}: " if s["name"] else ""
        meta = f"; metadata rows {s['metadata_rows'][0]}–{s['metadata_rows'][-1]}" if s["metadata_rows"] else ""
        out.append(f"{label}{s['rows']} rows × {s['cols']} cols{meta}; header rows {s['header_rows']}; "
                   f"data rows {s['data_rows'][0]}–{s['data_rows'][1]} ({s['n_data_rows']}); unit: {s['unit'] or 'not stated'}")
        def short(nm):
            parts = [p.strip()[:40] for p in (nm or "").split(" | ")]
            return parts[0] if len(parts) == 1 else f"{parts[0]} / {parts[-1]}"
        cols = [f"{c['column']}={short(c['name'])!r}:{c['type']}" for c in s["columns"] if c["type"] != "empty"]
        out.append("  columns: " + ", ".join(cols[:20]) + (" …" if len(cols) > 20 else ""))
    if len(card["sheets"]) > 3:
        out.append(f"(+{len(card['sheets']) - 3} more sheets with the same layout)")
    out.append("FINDINGS:")
    for f in card["findings"][:max_findings]:
        where = f" [{f['where']}]" if f.get("where") else ""
        out.append(f"- {f['code']}{where}: {f['fact']}" + (f" → {f['hint']}" if hints and f.get("hint") else ""))
    if hints:
        out.append(f"READ HINT: {card['read_hint']}")
    return "\n".join(out)


# ---------------------------------------------------------------- Context Card for the agent
PROFILER_VERSION = "1.0"
LOCALE_FLAGS = {"ENCODING_CP1254": "cp1254_encoding", "SEPARATOR": "non_comma_separator",
                "NUM_TR_FORMAT": "decimal_comma_thousands_dot", "NUM_AMBIGUOUS_DOT": "thousands_dot_ambiguous",
                "DATE_DMY": "day_first_dates", "MONTH_NAMES_TR": "turkish_month_names",
                "TURKISH_I": "turkish_characters", "HEADER_TURKISH": "turkish_column_names",
                "NUM_AS_TEXT": "numbers_stored_as_text", "MISSING_TOKEN": "missing_value_tokens",
                "NUM_EN_FORMAT": "thousands_comma", "NUM_AMBIGUOUS_FORMAT": "number_format_unclear",
                "NUM_MIXED_FORMAT": "mixed_number_formats", "DATE_TR_TEXT": "turkish_written_dates",
                "DATE_MDY": "month_first_dates"}
DTYPE_LABEL = {"num_int": "integer", "num_float": "decimal number", "num_tr": "text: Turkish-format numbers",
               "num_ambiguous_dot": "text: digits with '.' groups",
               "num_ambiguous_comma": "text: digits with ',' groups", "num_en": "text: English-format numbers",
               "num_plain_int": "text: whole numbers", "num_plain_dec": "text: decimal numbers",
               "date_dmy": "text: day-first dates (DD.MM.YYYY / DD-MM-YYYY)", "date_dmy_time": "text: day-first dates with time",
               "date_tr_text": "text: dates written in Turkish", "date_iso": "text: YYYY-MM-DD dates", "period_ym": "text: YYYY-MM periods",
               "year_text": "text: years", "month_tr": "text: Turkish month names", "cumulative_period": "text: month ranges",
               "date_native": "date", "text": "text", "missing_token": "text: missing-value tokens", "empty": "empty"}
MODES = ("facts", "hints")


def _sheet_columns(sheet, grid_sheet, n_samples=3):
    """{column letter: {name, dtype, samples, null_count[, missing_tokens]}} for one sheet."""
    grid = grid_sheet["grid"]
    width = sheet["cols"]
    d0, d1 = sheet["data_rows"]
    rows = [r for r in range(d0 - 1, d1) if r < len(grid) and nonempty(grid[r])]
    out = {}
    for c in sheet["columns"]:
        if c["type"] == "empty":
            continue
        i = sum(26 ** k * (ord(ch) - 64) for k, ch in enumerate(reversed(c["column"]))) - 1
        vals = [grid[r][i] if i < len(grid[r]) else None for r in rows]
        samples, seen = [], set()
        for v in vals:
            if v is None or (isinstance(v, str) and not v.strip()) or repr(v) in seen:
                continue
            seen.add(repr(v))
            samples.append(v if isinstance(v, (int, float, str)) else str(v))
            if len(samples) == n_samples:
                break
        entry = {"name": c["name"], "dtype": DTYPE_LABEL.get(c["type"], c["type"]), "samples": samples,
                 "null_count": sum(1 for v in vals if v is None or (isinstance(v, str) and not v.strip()))}
        if n_samples < 3 and entry["null_count"] == 0:
            del entry["null_count"]
        toks = Counter(str(v).strip() for v in vals if classify(v) == "missing_token")
        if toks:
            entry["missing_tokens"] = dict(toks)
        out[c["column"]] = entry
    return _group_year_columns(out)


def _group_year_columns(cols):
    """Merge runs of 3+ consecutive year-named columns with the same dtype into one entry ('B–T')."""
    items = list(cols.items())
    out, i = {}, 0
    while i < len(items):
        j = i
        def is_year(k):
            return RE["year"].match(str(items[k][1]["name"] or "").split(" | ")[-1].strip()) is not None
        while j + 1 < len(items) and is_year(i) and is_year(j + 1) and items[j + 1][1]["dtype"] == items[i][1]["dtype"]:
            j += 1
        if j - i >= 2:
            first, last = items[i][1], items[j][1]
            group = {"names": f"{first['name']!s} … {last['name']!s} ({j - i + 1} year columns, one per year)",
                     "dtype": first["dtype"], "samples": first["samples"]}
            nulls = sum(it[1].get("null_count", 0) for it in items[i:j + 1])
            if nulls or "null_count" in first:
                group["null_count (all columns)"] = nulls
            toks = Counter()
            for it in items[i:j + 1]:
                toks.update(it[1].get("missing_tokens", {}))
            if toks:
                group["missing_tokens (all columns)"] = dict(toks)
                group["columns with missing tokens"] = [it[0] for it in items[i:j + 1] if it[1].get("missing_tokens")]
            out[f"{items[i][0]}–{items[j][0]}"] = group
            i = j + 1
        else:
            out[items[i][0]] = items[i][1]
            i += 1
    return out


def _collapse_sheets(sheets):
    """Sheets that differ from the first only in one metadata value become a single line."""
    names = list(sheets)
    first, rest = names[0], names[1:]
    keys = set()
    for n in rest:
        info = sheets[n]
        if not (isinstance(info, dict) and list(info) == ["same as the first sheet, except"]
                and list(info["same as the first sheet, except"]) == ["metadata"]
                and len(info["same as the first sheet, except"]["metadata"]) == 1):
            return sheets
        keys |= set(info["same as the first sheet, except"]["metadata"])
    if len(rest) < 3 or len(keys) != 1:
        return sheets
    k = keys.pop()
    vals = [sheets[n]["same as the first sheet, except"]["metadata"][k] for n in rest]
    return {first: sheets[first],
            f"{rest[0]} … {rest[-1]} ({len(rest)} sheets)": f"same layout as the first sheet; metadata '{k}' = {vals[0]} … {vals[-1]}"}


def context_card(path, mode="facts", compact=False):
    """The Context Card in the agent's schema (agent/docs/interfaces.md, section 4).

    compact=True keeps one sample per column and drops zero null counts (for tasks with several files).
    mode="facts" (default): only what the file contains. mode="hints": adds how to handle each finding
    and a suggested read call; this mode is labelled in the card because it changes the experiment.
    Lists are kept short and long structures are dicts, because the agent cuts lists after 10 items.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    path = Path(path)
    p = profile(path)
    codes = {f["code"] for f in p["findings"]}
    _, raw_sheets = read_xlsx_sheets(path) if p["format"] == "xlsx" else read_csv_grid(path)
    card = {"file": p["file"], "card_mode": mode}
    if not compact:
        card.update({"profiler_version": PROFILER_VERSION, "format": p["format"]})
    if p["format"] == "csv":
        card["encoding"] = p["encoding"]
        card["separator"] = p["separator"]
    styled = [c for sh in p["sheets"] for c in sh["columns"] if c.get("num_style")]
    styles = {c["num_style"] for c in styled}
    if styles == {"tr"}:
        card["thousands"] = "."
        if any(c["decimal_comma"] for c in styled):
            card["decimal"] = ","
    elif styles == {"en"} and "NUM_EN_FORMAT" in codes:
        card["thousands"] = ","
        card["decimal"] = "."
    elif len(styles) > 1 or styles & {"mixed", "unknown"}:
        card["number_format"] = "not one convention for the whole file; see observations"
    s0 = p["sheets"][0]
    ns = 1 if compact else 3
    first_cols = _sheet_columns(s0, raw_sheets[0], ns)
    if p["format"] == "xlsx":
        sheets = {}
        for s, raw in zip(p["sheets"], raw_sheets):
            info = {"rows": s["rows"], "metadata_rows": s["metadata_rows"], "header_rows": s["header_rows"],
                    "data_rows": f"{s['data_rows'][0]}–{s['data_rows'][1]} ({s['n_data_rows']} rows)"}
            if s["footnote_rows"]:
                info["footnote_rows"] = s["footnote_rows"]
            if s["unit"] and not any("birim" in norm(k) or "unit" in norm(k) for k in s["metadata"]):
                info["unit"] = s["unit"]
            if s["metadata"]:
                info["metadata"] = {k: v for k, v in s["metadata"].items() if not (compact and k == "title")}
            if s is not s0:
                cols = _sheet_columns(s, raw, ns)
                same_cols = cols.keys() == first_cols.keys() and all(cols[k].get("name", cols[k].get("names")) == first_cols[k].get("name", first_cols[k].get("names")) for k in cols)
                first = sheets[s0["name"]]
                diff = {k: v for k, v in info.items() if k != "metadata" and first.get(k) != v}
                meta_diff = {k: v for k, v in info.get("metadata", {}).items() if first.get("metadata", {}).get(k) != v}
                if meta_diff:
                    diff["metadata"] = meta_diff
                if not same_cols:
                    diff["columns"] = cols
                info = {"same as the first sheet, except": diff} if diff else "same as the first sheet"
            sheets[s["name"]] = info
        card["sheets"] = _collapse_sheets(sheets)
    else:
        card["header_rows"] = len(s0["header_rows"])
        card["n_rows"] = s0["n_data_rows"]
        if s0["unit"]:
            card["unit"] = s0["unit"]
        if s0["metadata_rows"]:
            card["metadata_rows"] = s0["metadata_rows"]
    card["columns"] = first_cols if p["format"] == "csv" else {"(first sheet)": first_cols}
    card["locale_flags"] = sorted({LOCALE_FLAGS[c] for c in codes if c in LOCALE_FLAGS})
    def key(f):
        where = f.get("where", "")
        if compact:
            where = re.sub(r"\s*\(\d+/\d+ sheets\)", "", where)
        return f["code"] + (f" ({where})" if where else "")
    def text(f):
        return f["fact"] + (f" HINT: {f['hint']}" if mode == "hints" and f.get("hint") else "")
    card["observations"] = {key(f): text(f) for f in p["findings"]}
    if mode == "hints":
        card["read_hint"] = p["read_hint"]
    return card


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Profile CSV/Excel files and print or save Context Cards.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--mode", choices=MODES, default="facts", help="facts (default) or hints")
    ap.add_argument("--json", action="store_true", help="print the agent card as JSON instead of the readable summary")
    ap.add_argument("--out", help="folder to write <file>.<mode>.json cards into")
    a = ap.parse_args()
    for f in a.files:
        if a.out:
            out = Path(a.out)
            out.mkdir(parents=True, exist_ok=True)
            target = out / f"{Path(f).stem}.{a.mode}.json"
            target.write_text(json.dumps(context_card(f, a.mode), ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"written {target}")
        elif a.json:
            print(json.dumps(context_card(f, a.mode), ensure_ascii=False, indent=2))
        else:
            print(render(profile(f), hints=a.mode == "hints"))
            print()
