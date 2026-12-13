# Clean Target Schema – TÜİK Files

Author: Zehra · Date: 2026-12-03 · Related: `manifest.csv`, `docs/data_cards.md`

This document defines **what every table looks like after cleaning**. The correct answers to the questions are computed from these clean tables. `scripts/clean.py` builds them:

```
python scripts/clean.py raw clean
```

---

## General rules

| Topic | Rule |
|---|---|
| Format | Long (tidy): one row per observation, one column per variable |
| Column names | English `snake_case`, lowercase, ASCII only, no spaces (`gdp_per_capita_try`) |
| Text values | Leading/trailing spaces removed. Province names keep their Turkish spelling (`İstanbul`). |
| Dates | `year` (int) + where needed `month` (int, 1–12) + `period` (ISO text `YYYY-MM`, e.g. `2026-10`) |
| Numbers | Counts as `int`; rates, indices and money as `float`. No rounding. |
| Units | Unit in the column name: `_try`, `_usd`, `_pct`. No separate unit column. |
| Total / Türkiye rows | **Not** in the clean tables (they can be derived). Used for validation: sum of provinces = Türkiye row. |
| Cumulative rows | **Not** in the clean tables. Used for validation: sum of 12 months = "Ocak-Aralık". |
| Missing values | Empty cell / `NaN`. Never filled with `0`. |
| Sort order | Time **ascending** (oldest first), then province code |
| Output file | `clean/<table_name>.csv` · UTF-8 · separator `,` · decimal `.` · one header row |

---

## Table 1: `provinces` (dimension table)

Source: GDP file, column B. **All province joins go through this table.**

| Column | Type | Description | Example |
|---|---|---|---|
| `province_code` | str | İBBS-3 (NUTS-3) province code, **primary key** | `TR100` |
| `province_name` | str | Official Turkish spelling | `İstanbul` |
| `province_key` | str | Matching key: Turkish letters → ASCII, then lowercase | `istanbul` |

- Expected rows: **81**. All three columns are unique.
- `province_key` rule: first `ç→c ğ→g ı→i İ→i ö→o ş→s ü→u` (uppercase too), **then** `.lower()`. In the reverse order, `'İzmir'.lower()` gives `'i̇zmir'` and matching breaks.

---

## Table 2: `province_population`

Source: population file, **both sheets combined**.

| Column | Type | Description | Example |
|---|---|---|---|
| `province_code` | str | → `provinces` | `TR100` |
| `year` | int | 2000–2025 | `2025` |
| `population` | int | Persons | `15754053` |
| `measure` | str | `adnks` (2007–2025, register count) or `estimate` (2000–2006) | `adnks` |

- Key: (`province_code`, `year`). Expected rows: **81 × 26 = 2,106**.
- `measure` is required so that estimates and register counts are never mixed by accident.
- Validation: for every year, `sum(population)` = the raw Toplam row (2025: 86,092,168).

---

## Table 3: `province_gdp`

Source: GDP file, **all 10 sheets combined**. The year is read from row 4 of each sheet ("Zaman: 2024"), not from the sheet name.

| Column | Type | Description | Example |
|---|---|---|---|
| `province_code` | str | → `provinces` | `TR100` |
| `year` | int | 2015–2024 | `2024` |
| `gdp_per_capita_try` | float | GDP per capita, TL, current prices | `802669.2435` |
| `gdp_per_capita_usd` | float | GDP per capita, US dollars | `24451.6094` |

- Key: (`province_code`, `year`). Expected rows: **81 × 10 = 810**.
- The Türkiye row (`[TR]`) is dropped. Validation for 2024: 503,075.56 TL / 15,325.13 USD.

---

## Table 4: `vehicle_registrations_monthly`

Source: vehicle file. **Monthly rows only**; cumulative ("Ocak-…") rows and the Toplam column are dropped.

| Column | Type | Description | Example |
|---|---|---|---|
| `period` | str | `YYYY-MM` | `2026-10` |
| `year` | int | | `2026` |
| `month` | int | 1–12 (from `period`, not from the Turkish month name) | `10` |
| `vehicle_type` | str | `car`, `minibus`, `bus`, `small_truck`, `truck`, `motorcycle`, `special_purpose`, `tractor` | `car` |
| `registered` | int | Vehicles registered in traffic (Trafiğe kaydı yapılan) | `62097` |
| `deregistered` | int | Vehicles deregistered from traffic (Trafikten kaydı silinen) | `806` |

- Key: (`period`, `vehicle_type`). Expected rows: **262 months × 8 types = 2,096**.
- Registered and deregistered are **separate columns** because they are different variables.
- Validation: for every month, the sum of 8 types = the raw Toplam column. 2025 car `registered` total = 1,120,427.

---

## Table 5: `cpi_monthly`

Source: CPI (TÜFE) file.

| Column | Type | Description | Example |
|---|---|---|---|
| `period` | str | `YYYY-MM` | `2026-11` |
| `year` | int | | `2026` |
| `month` | int | | `11` |
| `cpi_index` | float | 2025=100 | `142.33` |
| `mom_change_pct` | float | Change vs previous month | `1.11` |
| `ytd_change_pct` | float | Change vs December of previous year | `28.94` |
| `yoy_change_pct` | float | Change vs same month of previous year (**"annual inflation"**) | `30.08` |
| `avg12_change_pct` | float | Change based on 12-month averages | `31.13` |

- Key: `period`. Expected rows: **263** (2005-01 – 2026-11).
- All change columns are `float` (a few are int in the raw file).

---

## Join rules

| Join | Key | Note |
|---|---|---|
| `province_population` × `province_gdp` | (`province_code`, `year`) | Common years 2015–2024 → 810 rows. Tested: all 81 provinces match. |
| `province_population` / `province_gdp` × `provinces` | `province_code` | Take the province name from here when needed. |
| `vehicle_registrations_monthly` × `cpi_monthly` | `period` | Common period 2005-01 – 2026-10. The CPI row for 2026-11 has no match. |

Never join directly on the province name. A raw province name is first linked to `provinces` via `province_key`, then `province_code` is used.

---

## Open questions for the team

Open questions and decisions are kept in `docs/team_decisions.md`.
