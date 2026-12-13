# Data Cards – TÜİK Files

Author: Zehra · Date: 2026-12-03 · File list: `manifest.csv`

Row numbers are **Excel row numbers** (starting at 1). When read with pandas `header=None`, pandas index = Excel row − 1.

Common to all four files:
- Every text cell ends with **two trailing spaces** ("Ekim␣␣", "İstanbul␣␣", "2025␣␣").
- Title/metadata rows above the table; no footnotes below it.
- No missing values; numbers are real numbers in Excel (not text).

---

## 1. Motor land vehicle registrations (monthly)

| | |
|---|---|
| File | `Ay ve Yıllara Göre Kaydı Yapılan ve Kaydı Silinen Motorlu Kara Taşıtları Sayısı (TR,DF_MOTORLU_KARA_TASIT_KAYDI_V1,1.0).xlsx` |
| Sheets | 1 (`TR M PN`) |
| Coverage | Türkiye, monthly, **2005-01 – 2026-10** (262 months, no gaps) |
| Unit | Count (number of vehicles) |
| Size | 510 rows × 20 columns |

**Row layout**

| Excel row | Content |
|---|---|
| 1–4 | Metadata: title, geographic coverage, frequency, "Ölçü Birimi: Sayı" |
| 5 | Empty |
| 6 | Header 1: vehicle type (merged cells, 2 columns per type) |
| 7 | Header 2: indicator (deregistered / registered) |
| 8 | Header 3: "Zaman", "Ay" |
| 9–510 | Data (502 rows), **newest month first** |

**Columns**

| Column | Meaning |
|---|---|
| A – Zaman | "YYYY-MM␣␣" as text (e.g. "2026-10␣␣") |
| B – Ay | Turkish month name ("Ekim␣␣") **or** cumulative period ("Ocak-Ekim␣␣") |
| C–D | Toplam (total): deregistered, registered |
| E–T | Same pair, in order: Otomobil (car), Minibüs (minibus), Otobüs (bus), Kamyonet (small truck), Kamyon (truck), Motosiklet (motorcycle), Özel Amaçlı (special purpose), Traktör (tractor) |

In every pair, **deregistered comes first, then registered**.

**Built-in traps**

| Trap | Detail | Error type (brief) |
|---|---|---|
| Cumulative rows | Two rows per month: monthly + cumulative "Ocak-…". January has no cumulative row. Summing without a filter inflates the result. | Runs but gives a wrong answer |
| Total column | C–D is the exact sum of the 8 types. Summing all columns doubles the result. | Runs but gives a wrong answer |
| Multi-row header | 3 header rows + merged cells. Default `read_excel` produces meaningless column names. | Column-name mismatch |
| Trailing spaces | "Ekim␣␣" ≠ "Ekim" | Column-name mismatch |
| Dates as text | "2026-10␣␣" is text; month names are Turkish; order is reversed | Date parsing |
| Wide format | 18 value columns → must be reshaped to long (type × indicator) | — |
| Incomplete year | 2026 has no November–December; a 2026 "annual total" is a partial year | Runs but gives a wrong answer |
| Order breaks once | Rows are newest first, but 2022-04 sits **below** 2022-03 (Excel rows 113–116). Code that relies on row position (diff, shift, "previous row") is silently wrong there. Found by `profiler.py`. | Runs but gives a wrong answer |
| Excel display | Cell format `#,##0.00`: integers display as "5.975,00" in Turkish Excel | — |

**Check values**
- Cars registered in 2025: **1,120,427** (sum of 12 monthly rows = the "Ocak-Aralık" row)
- Same question without filtering cumulative rows: 7,937,237 → wrong
- All vehicles registered in 2025: **2,368,538**; summing type columns + Toplam: 4,737,076 → wrong

---

## 2. Province population (ADNKS)

| | |
|---|---|
| File | `Yıllara Göre İl Nüfusları (TR,DF_ADNKS_T30,1.1).xlsx` |
| Sheets | **2**: `TR A NG_ADNKS NUFUS` (2007–2025, register count) and `TR A NG_ADNKS NUFUS_TAHMINI` (2000–2006, **estimates**) |
| Coverage | 81 provinces + Türkiye total, annual |
| Unit | Persons (not stated in the file, only "Nüfus") |
| Size | Sheet 1: 90 × 20; sheet 2: 90 × 8 |

**Row layout** (same on both sheets)

| Excel row | Content |
|---|---|
| 1–5 | Metadata: title, coverage, frequency, indicator, "ADNKS Gösterge: Nüfus" (sheet 2: "Nüfus tahmini") |
| 6 | Empty |
| 7 | Header: "Zaman" + years ("2007␣␣" … "2025␣␣") |
| 8 | "İkamet edilen yer" (sub-header, merged cell) |
| 9 | **Toplam** (Türkiye total) |
| 10–90 | 81 provinces |

**Columns**: A = province name; from B on, one column per year.

**Built-in traps**

| Trap | Detail | Error type (brief) |
|---|---|---|
| Turkish province names | 19 provinces contain İ/I/ı/Ş/Ç/Ğ. `'İzmir'.upper()` → `'İZMIR'`, so `== 'İZMİR'` matches nothing. `.str.lower()` depends on the environment (see team_decisions.md, Q5). | Runs but gives a wrong answer |
| Toplam row | Row 9 is the exact sum of the 81 provinces (2025: 86,092,168). Unfiltered sums double; "largest province" → "Toplam". | Runs but gives a wrong answer |
| Estimates sheet | 2000–2006 are estimates, 2007+ register counts. Merging and computing growth mixes two measures. | Runs but gives a wrong answer |
| Estimate totals don't add up | In the estimates sheet the 81 provinces sum to 1–5 persons **more** than the "Toplam" row (2000: +5, 2002: +4, 2001: 0). TÜİK rounds province and Türkiye estimates separately. ADNKS years (2007–2025) add up exactly. Found by `validate.py`. | Runs but gives a wrong answer |
| Years as text | Column headers "2025␣␣" are text | Data type / Column-name mismatch |
| Wide format | Years in columns → melt needed | — |
| Province order | Not alphabetical or by plate code: regional order | — |

**Check values**
- Türkiye population 2025: **86,092,168** (= sum of 81 provinces)
- İstanbul 2025: **15,754,053**

---

## 3. Regional GDP per capita

| | |
|---|---|
| File | `Kişi başına bölgesel gayrisafi yurt içi hasıla (TR,DF_UH_BH_KISI_BASI,1.0).xlsx` |
| Sheets | **10**, one per year: `A 2009 2024`, `A 2009 2023`, … `A 2009 2015` |
| Coverage | 81 provinces + Türkiye, annual, **2015–2024** |
| Unit | **Two units**: Turkish lira (TRY) and US dollars (USD), per capita, current prices |
| Size | Each sheet 89 × 4 |

**Row layout** (same on every sheet)

| Excel row | Content |
|---|---|
| 1–4 | Metadata: title, frequency, "Baz Yılı: 2009", **"Zaman: 2024"** (the year appears only here) |
| 5 | Empty |
| 6 | "Ölçü Birimi" + "[TRY] Türk Lirası", "[USD] ABD doları" |
| 7 | "Düzey Seviye", "Coğrafi Kapsam" |
| 8 | Türkiye (`[0] TR`, `[TR] Türkiye`) |
| 9–89 | 81 provinces |

**Columns**

| Column | Meaning |
|---|---|
| A – Düzey | "[0] TR" or "[3] İBBS-3 (81 İl)" |
| B – Coğrafi kapsam | İBBS-3 (NUTS-3) code + province name: "[TR100] İstanbul␣␣" |
| C | GDP per capita, TL (decimal) |
| D | GDP per capita, USD (decimal) |

**Built-in traps**

| Trap | Detail | Error type (brief) |
|---|---|---|
| Multiple sheets | `read_excel` reads only the first sheet (2024) by default | Runs but gives a wrong answer |
| Year only in metadata | No year column; the year is in row 4 or in the sheet name | Date parsing |
| Two years in sheet name | "A 2009 2024": a regex taking the first 4-digit number finds **2009** (base year) | Runs but gives a wrong answer |
| "Baz Yılı: 2009" | Not the first year of data; data starts in 2015 | — |
| [code] prefixes | "[TR100] İstanbul" ≠ "İstanbul" in the population file → join returns 0 rows | Column-name mismatch |
| TRY / USD | Two units in the same row; the wrong column is ~30× off | Runs but gives a wrong answer |
| Türkiye row | Row 8, not a province | Runs but gives a wrong answer |
| Per-capita values | Cannot be summed; multiply by population for a province total | Runs but gives a wrong answer |

**Check values**
- Türkiye GDP per capita 2024: **503,075.56 TL** / **15,325.13 USD**
- İstanbul 2024: **802,669.24 TL** / **24,451.61 USD**

---

## 4. Consumer price index (CPI / TÜFE)

| | |
|---|---|
| File | `Tüketici fiyat endeksi ve değişim oranları (TR,DF_TUFE_SDMX_TT10,1.0).xlsx` |
| Sheets | 1 (`TR M TUFE 2025 F_TFE 0`) |
| Coverage | Türkiye, monthly, **2005-01 – 2026-11** (263 months, no gaps) |
| Unit | Index (**2025=100**) and percent (%) |
| Size | 273 rows × 6 columns |

**Row layout**

| Excel row | Content |
|---|---|
| 1–7 | Metadata: title, coverage, frequency, classification, "Temel Dönem/Yıl: 2025", indicator, COICOP 2018 |
| 8 | Empty |
| 9 | Header: "Endeks-Değişim" + 5 indicator names |
| 10 | "Zaman" (sub-header, merged cell) |
| 11–273 | Data (263 rows), **newest month first** |

**Columns**

| Column | Meaning |
|---|---|
| A – Zaman | "YYYY-MM␣␣" as text |
| B – Endeks | Index, 2025=100 |
| C | Change vs previous month (%) |
| D | Change vs December of previous year (%) |
| E | Change vs same month of previous year (annual, %) |
| F | Change based on 12-month averages (%) |

**Built-in traps**

| Trap | Detail | Error type (brief) |
|---|---|---|
| 4 different change rates | "Annual inflation" = column E. Picking C, D or F gives a wrong answer. | Runs but gives a wrong answer |
| Base year 2025=100 | The 2005 index is ≈ 3.6; index levels are not prices. | Runs but gives a wrong answer |
| Decimal precision | Up to 2025: 6 decimals; from 2026: 2 decimals. Excel's `#,##0.00` format shows everything with 2 decimals, so the value pandas reads differs from what Excel shows. | Data type |
| Dates as text | "2026-11␣␣" is text, reversed order | Date parsing |
| Mixed types | A few change values are int (e.g. 2), the rest float | Data type |

**Check values**
- 2026-11 index: **142.33**; annual change: **30.08%**
- 2025-12 annual change: **30.89%**

---

## Cross-file (join) notes

| Join | Key | Watch out |
|---|---|---|
| Population × GDP | Province | GDP has "[TR100] İstanbul", population has "İstanbul". After removing the code, all 81 provinces match **one-to-one and in the same order**. Common years: **2015–2024**. Recommended key: İBBS-3 code (TR100…). |
| Vehicles × CPI | Month ("YYYY-MM") | CPI runs to 2026-11, vehicles to 2026-10 → inner and left joins return different row counts. Drop the vehicles' cumulative rows first. |
| GDP × EVDS | Year | The TRY/USD ratio in the GDP file can be cross-checked against the EVDS annual average USD rate. |

## Error types that are **not** in these files (injected — see `injected/injection_log.csv`)

- Turkish character encoding (cp1254)
- `;` separator and `1.234,56` number format
- Numbers stored as text
- Missing values ("-", empty cells)
- Footnote rows
- DD.MM.YYYY dates
