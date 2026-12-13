# Data profiler – Context Card

The profiler reads a CSV or Excel file **before any code is written** and describes it for the agent: encoding, separator, where the table starts, header and footnote rows, number and date formats, total / cumulative rows, sheets, units. Its output is the Context Card in the agent's schema (`agent/docs/interfaces.md`, section 4). Owner: Zehra.

It needs only the Python standard library and `openpyxl` (no pandas).

## Files

```
profiler.py        the profiler; context_card(path, mode, compact) returns the card as a dict
eval_profiler.py   checks it against the traps we know are in data/ (raw + injected files)
eval_unseen.py     checks it on files it has never seen: generated tables with known traps + real public files
tests/             hand-written files in formats it was not built on (EVDS, municipal, written Turkish dates)
make_tasks.py      builds agent task files from data/output/questions.csv, with and without cards
output/            generated (do not edit): profiler_eval.md, summaries/, cards/, tasks/
```

## Two card modes

`agent/docs/interfaces.md` asks that hints about fixing a trap stay out of the default card. So:

| Mode | What the card holds | Use |
|---|---|---|
| `facts` (default) | What the file contains: layout, columns with samples, observations such as "240 rows carry a month-range label ('Ocak-Ekim')". No advice. | The main experiment |
| `hints` | Facts + a `HINT:` after each observation + a suggested `read_hint` call. Labelled `card_mode: "hints"` in the card. | Upper-bound condition only |

Every finding has a stable code (`ENCODING_CP1254`, `NUM_AMBIGUOUS_DOT`, `CUMULATIVE_ROWS`, `ORDER_BROKEN`, …), so results can be analysed per trap.

Cards are built to fit the agent's limits (6,000 characters, lists cut after 10 items): columns and observations are dicts, runs of year columns are merged (`B–T`), sheets that differ only in one metadata value are collapsed, and tasks with several files get compact cards. All 22 tasks fit in both modes without truncation.

## Run (from inside `profiler/`)

```
python profiler.py "../data/raw/<file>.xlsx"                 # readable summary, facts only
python profiler.py "../data/raw/<file>.xlsx" --mode hints     # summary with hints
python profiler.py "../data/injected/<file>.csv" --json       # the card exactly as the agent receives it
python eval_profiler.py                                       # known traps found? (exit 0 = all)
python eval_unseen.py [--real]                                # unseen files: 300 held-out generated (+ real public) files
python eval_unseen.py --split dev -n 1000 --show-failures     # the split to look at while changing the profiler
python -m pytest -q tests                                     # new-format cases (EVDS, units, gaps, Turkish dates)
python make_tasks.py                                          # output/tasks/tasks_{nocard,facts,hints}.jsonl
```

Then, from inside `agent/`:

```
trdabench batch --tasks ..\profiler\output\tasks\tasks_nocard.jsonl --out runs\nocard.jsonl
trdabench batch --tasks ..\profiler\output\tasks\tasks_facts.jsonl  --card-mode external --out runs\facts.jsonl
trdabench batch --tasks ..\profiler\output\tasks\tasks_hints.jsonl  --card-mode external --out runs\hints.jsonl
```

Same 22 questions in three conditions: no card, facts card, hints card. `expected` in each task is the machine-readable `correct_value` from `questions.csv`; it is never shown to the model.

## Evaluation (`output/profiler_eval.md`)

- Known traps found: **62/62** across the 4 raw and 4 injected TÜİK files.
- Logged injections detected: **15/15** (`data/injected/injection_log.csv`).
- Clean tables (`data/clean/`) produce no false alarms, only true notes (Turkish letters, text periods).

The profiler was developed on these files, so this shows that it finds what we know is there; it is not an unbiased accuracy estimate.

## Unseen files (`output/profiler_eval_unseen.md`)

`eval_unseen.py` checks that the profiler does not just know our 8 files. Each test file is generated from a seed with its own topic, column names, labels (districts, countries, products), size, layout (long, wide years, month names) and a random set of traps; the generator records what it put in. For every file it checks that the card is built and fits the agent's 6,000 characters, that the data rows are located, that every injected trap is reported and nothing else, and (CSV) that the file read with **only the facts in the card** gives back exactly the generated numbers. `--real` adds a few public files nobody here built the profiler on.

Seeds 0–9999 (`--split dev`) are for debugging; seeds from 100000 (`--split test`, the default) are the held-out set. Do not change the profiler to fix a test seed: once you have, that seed range no longer measures unseen data, so move the test range.

Held-out result (300 files): cards built 300/300, within limits 300/300, data rows 300/300, CSV read back from the card 178/178, injected traps found 1275/1275, 1 false alarm (a country list where Türkiye's values happened to equal the sum of the other rows in one column; see below). Real public files: 4/4, all expected findings, no false alarms.

What the unseen-data check changed in the profiler:
- `'86.047'` or `'12,345'` alone never decides the number format. The column's other values, then the other columns of the file, then plain whole numbers below 1000 in the column decide it; with no evidence the card says `NUM_AMBIGUOUS_FORMAT` instead of guessing. (Before, `'12,345'` in an English file was reported as Turkish decimal and read 1000× too small.)
- `Türkiye` is a total row only with evidence (its values are the sums of the other rows, or its code `[TR]` starts the other rows' codes). Before, every list of countries got a false `TOTAL_ROW`.
- Row order is compared as dates, so `DD.MM.YYYY` periods get `DESC_ORDER` / `ORDER_BROKEN` too.
- A merged group label above the header (`Yıllar` over the year columns) is a header row, not metadata.
- New: `NA_IS_VALUE` ('NA' = North America in a text column; pandas reads it as missing), `SENTINEL_VALUE` (-9.99 / -1 / 9999 meaning "no data"), `HEADER_SHORTER` (data rows wider than the header; pandas shifts the names), `NUM_EN_FORMAT` with evidence, `NUM_MIXED_FORMAT`.
- Fixed a crash on multi-sheet workbooks with year columns.
- `MISSING_TOKEN` only in numeric columns; `CODE_PREFIX` only when it is a pattern of the column (≥ 20 % of values), not one odd value.

**Limit of this check:** the generator only makes trap *types* the profiler already knows, so it shows the profiler is not tied to our 8 files, but it cannot find a trap type nobody has thought of. New types come from real files: when a file from EVDS, an open-data portal or a teammate shows a gap, add it as a hand-written case to `tests/test_new_formats.py` (failing first), then fix the profiler.

Known weakness: the sum check for country totals accepts a match in half of the numeric columns, which can happen by chance with few columns (the one false alarm above).

## Found by the profiler

The raw vehicle file is not fully sorted: 2022-04 sits below 2022-03 (Excel rows 113–116). Code that relies on row order (diff, shift, "previous row") is silently wrong there. Added to `data/docs/data_cards.md`.

## New formats (`tests/test_new_formats.py`)

Gaps found on EVDS and municipal test files (team decisions, follow-up 5), each now a test:

| Gap | Now |
| --- | --- |
| `(Bin TL)` unit line not reported | `UNIT_SCALE` ("a value of 1 means 1.000 TL"), also from column names (`Gelir (Milyon TL)`); `unit` in the card. A unit without a scale (`(TL/kg)`) only sets `unit`. |
| EVDS `01-01-2025` not a date | `DD-MM-YYYY` and `DD.MM.YYYY HH:MM` are dates (`DATE_DMY`). The card says whether day-first is proven (a day above 12) or only the Turkish convention; month-first files get `DATE_MDY`. |
| Gaps in a time series not checked | `SERIES_GAPS` for daily / hourly / monthly / yearly series (daily: weekends and weekdays counted separately), `SERIES_NO_VALUE` for dates present with every value empty (EVDS holidays). Unsorted or unevenly repeated dates (transactions) are not treated as a series. |
| First data row with empty cells taken as a header | A header row needs evidence: text where the column holds numbers or dates, or (Excel) a merged or shaded band over the number columns, as in TÜİK's second header row. A row with only empty value cells is data otherwise. |
| `17 Eylül 2025 Çarşamba` not a date | `DATE_TR_TEXT` for day + Turkish month + year (+ weekday) and `Ocak 2025`; dates whose weekday is wrong are counted. |

Effect on the 22 TÜİK tasks: one card changes (`tuik_vehicle_registrations_tr`, the `DATE_DMY` text now says that day-first is not proven by that file, and the date column's dtype label reads "day-first dates"); all other cards are byte-identical.
