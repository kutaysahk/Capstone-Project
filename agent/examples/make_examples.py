"""Generate the example CSV files with Turkish-locale traps.

Deterministic: the same seed always writes byte-identical files.
Only the standard library is used, so this runs on any Python 3.10+.

    python examples/make_examples.py            # writes into examples/data/
    python examples/make_examples.py --out DIR

Files:
    satis_tr.csv          cp1254, ';' separator, decimal comma, thousands dot,
                          DD.MM.YYYY dates, upper-case Turkish city names
    satis_temiz.csv       the same rows as clean UTF-8: ',' separator, dot
                          decimal, ISO dates (the "clean twin")
    satis_ay_adlari.csv   UTF-8, dates written as "15 Mayıs 2025 Perşembe"
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import random
from pathlib import Path
from typing import List, NamedTuple

SEED = 7
N_ROWS = 120

CITIES = ["İSTANBUL", "İZMİR", "ANKARA", "BURSA", "IĞDIR", "ŞANLIURFA", "ÇANAKKALE"]
REGIONS = {
    "İSTANBUL": "Marmara", "BURSA": "Marmara", "ÇANAKKALE": "Marmara",
    "İZMİR": "Ege", "ANKARA": "İç Anadolu", "IĞDIR": "Doğu Anadolu",
    "ŞANLIURFA": "Güneydoğu Anadolu",
}
FIRST = ["Ayşe", "Mehmet", "Şükrü", "Gül", "İbrahim", "Çağla", "Ömer", "Özlem", "Ümit", "Ilgın"]
LAST = ["Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Öztürk", "Aydın", "Doğan", "Güneş", "Işık"]
PRODUCTS = ["Çay", "Kahve", "Şeker", "Un", "Zeytinyağı", "Peynir"]
MONTHS_TR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
             "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
DAYS_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


class Row(NamedTuple):
    customer: str
    city: str
    region: str
    product: str
    quantity: int
    amount: float  # TL, two decimals
    date: dt.date


def make_rows(seed: int = SEED, n: int = N_ROWS) -> List[Row]:
    rng = random.Random(seed)
    start = dt.date(2025, 1, 1)
    rows = []
    for _ in range(n):
        city = rng.choice(CITIES)
        quantity = rng.randint(1, 40)
        # Mix small and large amounts so thousands separators appear.
        amount = round(rng.choice([rng.uniform(15, 900), rng.uniform(1_000, 45_000)]), 2)
        rows.append(Row(
            customer=f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            city=city,
            region=REGIONS[city],
            product=rng.choice(PRODUCTS),
            quantity=quantity,
            amount=amount,
            date=start + dt.timedelta(days=rng.randint(0, 364)),
        ))
    return rows


def tr_number(value: float) -> str:
    """Format 12345.5 as '12.345,50'."""
    whole, frac = f"{value:,.2f}".split(".")
    return whole.replace(",", ".") + "," + frac


def tr_long_date(d: dt.date) -> str:
    """Format a date as '15 Mayıs 2025 Perşembe'."""
    return f"{d.day} {MONTHS_TR[d.month - 1]} {d.year} {DAYS_TR[d.weekday()]}"


HEADER = ["Müşteri", "Şehir", "Bölge", "Ürün", "Adet", "Tutar", "Tarih"]


def write_examples(out_dir: Path, seed: int = SEED) -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = make_rows(seed)

    dirty = out_dir / "satis_tr.csv"
    with dirty.open("w", encoding="cp1254", newline="") as f:
        w = csv.writer(f, delimiter=";", lineterminator="\r\n")
        w.writerow(HEADER)
        for r in rows:
            w.writerow([r.customer, r.city, r.region, r.product, r.quantity,
                        tr_number(r.amount), r.date.strftime("%d.%m.%Y")])

    clean = out_dir / "satis_temiz.csv"
    with clean.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=",", lineterminator="\n")
        w.writerow(HEADER)
        for r in rows:
            w.writerow([r.customer, r.city, r.region, r.product, r.quantity,
                        f"{r.amount:.2f}", r.date.isoformat()])

    months = out_dir / "satis_ay_adlari.csv"
    with months.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=",", lineterminator="\n")
        w.writerow(HEADER)
        for r in rows:
            w.writerow([r.customer, r.city, r.region, r.product, r.quantity,
                        f"{r.amount:.2f}", tr_long_date(r.date)])

    return [dirty, clean, months]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "data")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    for path in write_examples(args.out, args.seed):
        print(path)


if __name__ == "__main__":
    main()
