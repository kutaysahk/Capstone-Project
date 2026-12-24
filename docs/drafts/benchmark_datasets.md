# Benchmark datasets: inventory and data cards

Prepared by Zehra Kolat · 24 December 2026

## Summary

All 7 REAL slots of the benchmark have a candidate: 5 CSV and 2 XLSX, plus 1 spare XLSX. The one open risk is that the two XLSX candidates (ds01 and ds08) may not reach the minimum of 2 formal traps required by trap-report.

- **CSV slots (ds03–ds07):** 5 candidates. 4 clearly meet the formal trap requirement; Yıllara Göre İl Nüfusları sits exactly at the minimum (2 traps).
- **XLSX slots (ds01, ds08):** both contain many silent errors, but probably only 1 formal trap each. The final count will come from `tdagent benchmark trap-report` in M6.
- **No file has been added to the repo yet.** The files are stored outside the repo until the M6 dataset-change PR.
- Every file is kept exactly as downloaded. None was opened in Excel or re-saved.
- All files were downloaded on 24.12.2026. Their sha256 values were computed twice that day and matched.

| Slot | Dataset | Source | Format | Formal traps |
| --- | --- | --- | --- | --- |
| ds01 (dev) | İstanbul Barajları Günlük Doluluk Oranları | İSKİ / İBB | XLSX | Borderline (0–1) |
| ds03 (test) | Günlük Araç Sayımı 2024 | İBB | CSV | 3 |
| ds04 (test) | Ay ve Yıllara Göre Kaydı Yapılan ve Kaydı Silinen Motorlu Kara Taşıtları Sayısı | TÜİK | CSV | 2 |
| ds05 (test) | 2024 Yılı Günlük Sebze ve Meyve Hal Fiyatları | İzmir BB | CSV | 2 |
| ds06 (test) | 2006 - 2015 Hava Kalitesi Ölçüm Değerleri | İzmir BB | CSV | 2 |
| ds07 (test) | Yıllara Göre İl Nüfusları | TÜİK | CSV | 2 |
| ds08 (test) | İSKİ 2023 Yılı İlçe ve Mahalle Bazlı Gelen ve Cevaplanan Kanal Arıza Sayısı | İSKİ / İBB | XLSX | Borderline (1) |
| Spare | İSKİ 2022 Yılı İlçe ve Mahalle Bazlı Gelen ve Cevaplanan Kanal Arıza Sayısı | İSKİ / İBB | XLSX | Borderline (1) |

Dataset names are kept in their original Turkish, as published by the source. Slot numbers are a proposal; the final assignment belongs to R1 in M6.

## Selection criteria

Every candidate was checked against ARCHITECTURE v1.2 §1.1 and §1.3 and ROADMAP v1.0 §8.4.1.

| Criterion | Requirement | Reference |
| --- | --- | --- |
| File | One file; .csv or .xlsx (only the first sheet is read); no .xls | ARCHITECTURE §1.1 |
| Size | ≤ 20 MB, ≤ 200,000 rows, ≤ 60 columns | ARCHITECTURE §1.1 |
| Encoding | utf-8, utf-8-sig, cp1254, iso-8859-9 | ARCHITECTURE §1.1 |
| Delimiter | `;` `,` `\t` `\|` | ARCHITECTURE §1.1 |
| Layout | No multiple relevant sheets, pivot tables or merged headers | ARCHITECTURE §1.3 #10 |
| Personal data | No real personal data | ARCHITECTURE §1.3 #11 |
| Integrity | Kept as downloaded; no re-save or conversion; never opened in a GUI editor | ROADMAP §8.4.1, ARCHITECTURE §7.5.2 |
| Traps | At least 2 Turkish traps in trap-report | ROADMAP §8.4.1 |
| Queries | Must support 3 easy, 4 medium and 3 visualization queries; more than 40 categories in a chart triggers a warning | ROADMAP §8.4.1 |

Formal trap list:

- Non-UTF-8 encoding
- `;` or tab delimiter
- TR\_NUMERIC (comma decimal, dot thousands separator)
- DATE\_DMY / DATE\_TR\_MONTH
- Turkish I letters (İ, ı) in categorical values
- TOTAL\_ROW at the end of the file
- Preamble rows at the top
- Codes with leading zeros

The “silent errors” listed in this document are outside the formal list. They are data properties that the profiler does not flag but that lead to wrong results. They are recorded separately for the RQ3 failure-mode analysis.

## Inventory

All 8 files are stored exactly as downloaded. The sha256 values below are the ones that should appear in the manifest after `make checksums`.

| Slot | Original file name | Size (bytes) | Rows × columns | Encoding · delimiter | sha256 |
| --- | --- | --- | --- | --- | --- |
| ds01 | istanbul-dams-daily-occupancy-rates.xlsx | 871,515 | 8,520 × 12 | XLSX, single sheet (“Sayfa2”) | `49969fecf9e253b07c54a476334515d425fe3fc944a9750b18a7283d4e0f44d3` |
| ds03 | 2024\_gunluk\_arac\_sayim.csv | 4,549,963 | 73,571 × 6 | utf-8-sig · `;` | `4aa157a1fc3954ee7fef278e74f79d2d6ca67f09b7cb98b9e337d653b1466454` |
| ds04 | Ay\_ve\_Yıllara\_Göre\_Kaydı\_Yapılan\_ve\_Kaydı\_Silinen\_Motorlu\_Kara\_Taşıtları\_Sayısı\_TR\_DF\_MOTORLU\_KARA\_TASIT\_KAYDI\_V1\_1.0.csv | 1,353,541 | 9,072 × 14 | utf-8-sig · `;` | `00354c387532650c0877bebff72a63067ee454be8d512d1099c9b8ef19fc22b1` |
| ds05 | izbb-sebzemeyve-hal-fiyatlari.csv | 1,637,530 | 34,001 × 7 | utf-8 · `;` | `28040bedd31df0c89d3eab9571038a116631a6c7c5a202ce55fd40ef4d8fbf33` |
| ds06 | hava-kalitesi-olcum-degerleri\_2006-2015.csv | 2,288,622 | 74,285 × 6 | ASCII (utf-8 compatible) · `;` | `699c0bb5229a758765bc9932748c741171b23f9b79f42e196036111d302a1b25` |
| ds07 | Yıllara\_Göre\_İl\_Nüfusları\_TR\_DF\_ADNKS\_T30\_1.1.csv | 177,559 | 1,578 × 12 | utf-8 · `;` | `079f902d89348dfa69f42e1a2d8d971127e47e981b9d232948df0eda35b1d8cd` |
| ds08 | iski-ilce-ve-mahalle-bazl-gelen-ve-cevaplanan-kanal-arza-says-2023.xlsx | 38,612 | 973 × 5 | XLSX, single sheet (“Export Worksheet”) | `bc1e8d466ad0a34f5d07eb2d5ca5fb1ae4df80d6f64ded300e98aee77a31375e` |
| Spare | iski-ilce-ve-mahalle-bazl-gelen-ve-cevaplanan-kanal-arza-says-2022.xlsx | 43,764 | 974 × 5 | XLSX, single sheet (“Export Worksheet”) | `c6756a6e72c79b60e6148997c5510f70fe97ec496bc981b18c1f8ab9ed7c0900` |

Row counts exclude the header row. All CSVs use CRLF line endings. Every file is inside the envelope: the largest is 4.5 MB, the longest 74,285 rows, the widest 14 columns.

## Data cards

Each card holds what SOURCE.md and dataset.yaml need. Licenses marked “to be verified” must be checked on the source page before the file is added to the repo. Column names, values and examples are quoted exactly as they appear in the data.

### ds01: İstanbul Barajları Günlük Doluluk Oranları

| Field | Value |
| --- | --- |
| Source | İSKİ, İBB Açık Veri Portalı: [dataset page](https://data.ibb.gov.tr/dataset/istanbul-barajlari-gunluk-doluluk-oranlari/resource/af0b3902-cfd9-4096-85f7-e2c3017e4f21) |
| License | İBB Açık Veri Lisansı (İBB Open Data License) |
| Category | REAL, dev |
| Structure | Single sheet, no merged cells. Wide format: Tarih + 10 dam columns + 1 empty untitled column. Daily, 23.10.2000 – 19.02.2024, no missing days. |
| Columns | Tarih, Ömerli, Darlık, Elmalı, Terkos, Alibey, Büyükçekmece, Sazlıdere, Kazandere, Pabuçdere, Istrancalar |
| Formal traps | Borderline. DATE\_DMY appears in only 130 rows. İ/ı appears only in headers. |
| Silent errors | For 130 days (1 Nisan – 8 Ağustos 2023) dates are text (“1.4.2023”) and values are percentages (33.43) instead of 0–1 ratios. Alibey has 210 days (2000–2008) where missing values are stored as 0. Cells display as percentages and dates as mm-dd-yy. |
| Query ideas | Yearly mean occupancy of Ömerli; mean for summer 2023 (scale trap); month with the lowest occupancy; bar chart comparing the 10 dams in 2020 |
| Limitations | No categorical column, so a Turkish text-filter query can only target column selection. |

### ds03: Günlük Araç Sayımı 2024

| Field | Value |
| --- | --- |
| Source | İBB Ulaşım Dairesi Başkanlığı, İBB Açık Veri Portalı: [dataset page](https://data.ibb.gov.tr/dataset/gunluk-arac-sayimi) |
| License | İBB Açık Veri Lisansı (İBB Open Data License) |
| Category | REAL, test |
| Structure | Long format, one row per sensor per day. 337 days, 269 sensor numbers, 251 sensor names. |
| Columns | Tarih, Sensor Adi, Sensor No, X Koordinati, Y Koordinati, ARAC TOPLAM |
| Formal traps | 3: `;` delimiter, DATE\_DMY (01.01.2024), İ/ı in categorical values (107 sensor names, e.g. “İstanbul Havalimanı Çıkış”, “İhsaniye Kavşağı”) |
| Silent errors | 18 names are shared by more than one sensor. 126 rows contain a tab character inside the name; 12 names have extra spaces. 29 days are missing. The number of reporting sensors per day varies from 29 to 244. |
| Query ideas | Sensors named “İstanbul Havalimanı”; monthly mean vehicle count; weekday vs weekend difference; bar chart of the 10 busiest sensors |
| Limitations | No empty cells. With 251 categories, charts need a top-N filter. |

### ds04: Ay ve Yıllara Göre Kaydı Yapılan ve Kaydı Silinen Motorlu Kara Taşıtları Sayısı

| Field | Value |
| --- | --- |
| Source | TÜİK Veri Portalı: [data page](https://veriportali.tuik.gov.tr/tr/databrowser/tuik/categories/15/15_2/15_2_1/TR,DF_MOTORLU_KARA_TASIT_KAYDI_V1,1.0). CSV export settings: Etiket formatı “Ad”, Sütun ayırıcı `;`, Metin niteleyici `"` |
| License | TÜİK terms of use (to be verified) |
| Category | REAL, test |
| Structure | Long format, monthly, 2005-01 – 2026-11. 9 vehicle types (including “Toplam”) × 2 indicators × monthly and cumulative periods. 6 columns are completely empty. |
| Columns | Coğrafi Kapsam, Gözlem Sıklığı, İstatistiksel Gösterge, Ay, Araç Türü, Ölçü Birimi, Zaman, Gözlem Değeri, plus 6 empty metadata columns |
| Formal traps | 2: `;` delimiter, Turkish letters in categorical values (“Özel Amaçlı”, “Kaydı Silinen”). The Ay column may count as DATE\_TR\_MONTH; not certain. |
| Silent errors | The Ay column mixes monthly values (“Kasım”) with cumulative ones (“Ocak-Kasım”). “Toplam” is listed as a vehicle type and equals the sum of the other 8. Registered and deregistered counts share one column. |
| Query ideas | Rows for Otomobil; total registrations in 2025 by vehicle type; deregistered/registered ratio; line chart of Otomobil registrations by year |
| Limitations | No missing values; all values are integers. |

### ds05: 2024 Yılı Günlük Sebze ve Meyve Hal Fiyatları

| Field | Value |
| --- | --- |
| Source | İzmir BB Tarımsal Hizmetler Dairesi, İzmir Açık Veri Portalı: [resource page](https://acikveri.bizizmir.com/tr/dataset/sebze-ve-meyve-hal-fiyatlari/resource/71ab2fea-f2f5-4401-85cf-dba09baf5135); downloaded with “Kaynağa git” |
| License | İzmir Büyükşehir Belediyesi Açık Veri Lisansı (to be verified). A fallback source under the project’s source policy. |
| Category | REAL, test |
| Structure | Long format, one row per product per day. 2024-01-02 – 2024-12-31, 306 days. 3 product types, 159 products, 3 units. |
| Columns | TARIH, MAL\_TURU, MAL\_ADI, BIRIM, ASGARI\_UCRET, AZAMI\_UCRET, ORTALAMA\_UCRET |
| Formal traps | 2: `;` delimiter, İ/ı in categorical values (“İTHAL”, “bağ”, “LİMON”) |
| Silent errors | 61 product names contain double spaces and 6 have trailing spaces. İ and I are mixed (“BİBER” but “KIVI  İTHAL”). Units are mixed: kg, bağ, adet. 60 days have no records. |
| Query ideas | İTHAL products; monthly mean price of DOMATES; price range (AZAMI − ASGARI); bar chart of mean price by MAL\_TURU |
| Limitations | No empty cells. Dates are ISO; decimals use a dot. |

### ds06: 2006 - 2015 Hava Kalitesi Ölçüm Değerleri

| Field | Value |
| --- | --- |
| Source | İzmir BB Çevre Koruma ve Kontrol Dairesi, İzmir Açık Veri Portalı: [resource page](https://acikveri.bizizmir.com/tr/dataset/hava-kalitesi-olcum-degerleri/resource/76e68790-d650-4928-9d33-a01eb6525d83); downloaded with “İndir” |
| License | İzmir Büyükşehir Belediyesi Açık Veri Lisansı. A fallback source under the project’s source policy. |
| Category | REAL, test |
| Structure | Long format; each row is one station, one pollutant and one daily measurement. 01.01.2006 – 31.12.2015, 3,652 days, 7 stations, 7 pollutants. |
| Columns | OLCUM\_TARIHI, BOLGE\_ID, BOLGE\_ADI, GAZ\_ID, GAZ\_ADI, OLCUM\_DEGERI |
| Formal traps | 2: `;` delimiter, DATE\_DMY (01.01.2006) |
| Silent errors | 39% of rows have day ≤ 12, so day and month can be swapped silently. 46% of OLCUM\_DEGERI values are empty: CO, NO, NO2, NOX and O3 have no values at all, and PM10 and SO2 are about 21% empty. All pollutants share one value column. |
| Query ideas | Measurements for BORNOVA; mean PM10 by station in 2010; share of missing values per pollutant; number of days above the limit (50); line chart of PM10 by year |
| Limitations | Station names are written without Turkish characters (CIGLI, SIRINYER). Values are integers. |

### ds07: Yıllara Göre İl Nüfusları

| Field | Value |
| --- | --- |
| Source | TÜİK Veri Portalı: [data page](https://veriportali.tuik.gov.tr/tr/databrowser/tuik/TR,DF_ADNKS_T30,1.1). CSV export settings: Etiket formatı “Ad”, Sütun ayırıcı `;`, Metin niteleyici `"` |
| License | TÜİK terms of use (to be verified) |
| Category | REAL, test |
| Structure | Long format, yearly, 2007–2025. 81 provinces plus “Toplam” and “Türkiye”. 4 columns are constant and 5 are completely empty. |
| Columns | Coğrafi Kapsam (TR), Gözlem Sıklığı (A), İstatistiksel Gösterge (NG\_ADNKS), İkamet edilen yer (\_T), ADNKS Gösterge (NUFUS), Zaman (2007), Gözlem Değeri, plus 5 empty metadata columns |
| Formal traps | 2: `;` delimiter, İ/ı in categorical values (İstanbul, Iğdır, Isparta, Kırıkkale) |
| Silent errors | Both “Toplam” and “Türkiye” rows hold the national total, so code that sums all rows triples the population. These rows are at the top of the file, so they do not count as TOTAL\_ROW. Column names carry code suffixes. |
| Query ideas | Population trend of Iğdır; provinces with the largest drop between 2022 and 2023; percentage growth 2007–2025; bar chart of the 10 most populous provinces |
| Limitations | The weakest CSV candidate: no missing values, no decimals, 83 categories. It can be replaced if a better İBB CSV is found. |

### ds08: İSKİ 2023 Yılı İlçe ve Mahalle Bazlı Gelen ve Cevaplanan Kanal Arıza Sayısı

| Field | Value |
| --- | --- |
| Source | İSKİ, İBB Açık Veri Portalı: [resource page](https://data.ibb.gov.tr/dataset/iski-ilce-ve-mahalle-bazli-gelen-ve-cevaplanan-kanal-ariza-sayisi/resource/4efa8ceb-60a1-485a-a42e-4a1f0acf36ca) |
| License | İBB Açık Veri Lisansı (İBB Open Data License) |
| Category | REAL, test |
| Structure | Single sheet, no merged cells, one header row. 2023 (Mart). 40 district values, 817 neighbourhoods. The portal preview failed to load this file (“0 records”). |
| Columns | YIL, ILCE, MAHALLE, GELEN\_ARIZA, GIDERILEN ARIZA |
| Formal traps | Borderline, 1: uppercase İ in categorical values (ŞİŞLİ, İNÖNÜ MAH) |
| Silent errors | One row has a district outside İstanbul (“DÜZCE”). YIL is stored as text (‘2023’). Abbreviated district names (B.ÇEKMECE, G.O.PAŞA, K.ÇEKMECE). 89 neighbourhood names occur in more than one district. “MAH” and “MAH.” are mixed (112 names end with a dot). Headers are inconsistent (underscore vs space). In 18 rows the resolved count is lower than the incoming count. |
| Query ideas | Neighbourhoods of ŞİŞLİ; total faults per district; resolution rate (GIDERILEN / GELEN); bar chart of the 10 neighbourhoods with the most faults |
| Limitations | No date column and no empty cells. The formal trap count may fall below the trap-report requirement. |

### Spare: İSKİ 2022 Yılı İlçe ve Mahalle Bazlı Gelen ve Cevaplanan Kanal Arıza Sayısı

| Field | Value |
| --- | --- |
| Source | İSKİ, İBB Açık Veri Portalı: [resource page](https://data.ibb.gov.tr/dataset/iski-ilce-ve-mahalle-bazli-gelen-ve-cevaplanan-kanal-ariza-sayisi/resource/12c7d043-82ab-4794-9198-063784d1102f) |
| License | İBB Açık Veri Lisansı (İBB Open Data License) |
| Category | Spare (can replace ds08) |
| Structure | Single sheet, no merged cells, one header row. 2022. 39 districts, 818 neighbourhoods. |
| Columns | Yıl, İlçe, Mahalle, Gelen Arıza, Cevaplanan Arıza |
| Formal traps | Borderline, 1: uppercase İ in categorical values |
| Silent errors | Abbreviated district names; the same neighbourhood name in different districts (“CUMHURİYET MAH” in 11 districts); “MAH” and “MAH.” mixed; in 14 rows the answered count is lower than the incoming count. |
| Limitations | Lacks the DÜZCE and text-year traps of the 2023 file. |

The 2019 file of the same dataset was rejected: its data is on the third sheet and the first sheet is metadata. The Konya trafik-2025.csv file was also rejected: it has no categorical column and 0 formal traps.

## Risks and next steps

The main risk is the XLSX slots. If ds01 and ds08 fail the 2-trap requirement in trap-report, a replacement XLSX must be found before M6. ROADMAP is frozen, so changing the requirement is not an option.

- [ ] Verify the licenses marked “to be verified” (TÜİK, İzmir hal fiyatları) on their own pages
- [ ] Search for a spare XLSX: an İBB file with a single sheet, no merged headers, and a preamble row at the top or a TOPLAM row at the bottom
- [ ] Until M6 (W10), keep the files outside the repo, read-only, under their original names. Placing them under `benchmark/datasets` now makes check\_env.sh check 7 (DATASET\_CHECKSUMS) FAIL.
- [ ] In M6, run `tdagent benchmark trap-report` on every file and compare the results with the estimates in this document
- [ ] Write SOURCE.md and dataset.yaml for every REAL file (templates below)
- [ ] In the dataset-change PR, run `make checksums`, match the sha256 values against the inventory and get 2 approvals. All of this must finish before the F1 test-set lock.

Templates (filled in for ds03):

```markdown
# SOURCE — ds03
- URL: https://data.ibb.gov.tr/dataset/gunluk-arac-sayimi
- License: İBB Açık Veri Lisansı (İBB Open Data License)
- Download date: 2026-12-24
- Original file name: 2024_gunluk_arac_sayim.csv
- Note: kept as downloaded; never opened or re-saved
```

```yaml
id: ds03
category: REAL
source_url: https://data.ibb.gov.tr/dataset/gunluk-arac-sayimi
license: İBB Açık Veri Lisansı
sha256: 4aa157a1fc3954ee7fef278e74f79d2d6ca67f09b7cb98b9e337d653b1466454
notes: "; delimiter, DATE_DMY, İ/ı in Sensor Adi; duplicate sensor names, tab characters in names"
```

The template fields come from the list in ROADMAP §8.4.1 (id, category, source URL, license, sha256, notes). If the repo schema differs, the repo schema wins.
