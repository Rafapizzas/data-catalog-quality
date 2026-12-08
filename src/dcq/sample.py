"""Synthetic 'Lumen Books' CSVs with *known, counted* defects.

The generator returns how many defects of each kind it injected, so tests can prove the checks find
exactly those (no misses, no false alarms).
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

COUNTRIES = ["ES", "IE", "PT", "FR", "IT", "NL"]
CATEGORIES = ["fiction", "history", "science", "children", "cooking"]
FIRST = ["Ana", "Liam", "Sofia", "Pablo", "Aoife", "Carlos", "Niamh", "Lucia"]
LAST = ["Garcia", "Murphy", "Lopez", "Kelly", "Ruiz", "Ryan", "Silva", "Byrne"]
REFERENCE = date(2025, 4, 1)


def _write(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def generate(out: Path, seed: int = 1) -> dict[str, int]:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    truth = {
        "dup_customer_ids": 4, "null_emails": 7, "bad_emails": 5, "invalid_country": 3,
        "future_signups": 2, "negative_price": 2, "orphan_orders": 9, "bad_qty": 6,
        "revenue_mismatch": 5, "stale_daily_sales": 1,
    }  # fmt: skip

    customers = []
    for cid in range(1, 201):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        customers.append(
            [cid, first, last, f"{first.lower()}.{last.lower()}{cid}@example.com",
             f"+34 6{rng.randint(10_000_000, 99_999_999)}", rng.choice(COUNTRIES),
             (date(2023, 1, 1) + timedelta(days=rng.randint(0, 700))).isoformat()]
        )  # fmt: skip
    idx = rng.sample(
        range(200),
        truth["null_emails"]
        + truth["bad_emails"]
        + truth["invalid_country"]
        + truth["future_signups"],
    )
    a = truth["null_emails"]
    b = a + truth["bad_emails"]
    c = b + truth["invalid_country"]
    for i in idx[:a]:
        customers[i][3] = ""
    for i in idx[a:b]:
        customers[i][3] = customers[i][3].replace("@", "_at_")
    for i in idx[b:c]:
        customers[i][5] = "XX"
    for i in idx[c:]:
        customers[i][6] = (REFERENCE + timedelta(days=30)).isoformat()
    dup_sources = [
        r
        for r in customers
        if r[3] and "_at_" not in r[3] and r[5] != "XX" and r[6] <= REFERENCE.isoformat()
    ]
    for src in rng.sample(dup_sources, truth["dup_customer_ids"]):
        customers.append(list(src))  # same id again
    _write(
        out / "customers.csv",
        ["customer_id", "first_name", "last_name", "email", "phone", "country", "signup_date"],
        customers,
    )

    products = [
        [pid, f"Book {pid}", rng.choice(CATEGORIES), round(rng.uniform(6, 45), 2)]
        for pid in range(1, 51)
    ]
    for i in rng.sample(range(50), truth["negative_price"]):
        products[i][3] = -abs(products[i][3])
    _write(out / "products.csv", ["product_id", "title", "category", "list_price"], products)

    orders = []
    for oid in range(1, 1501):
        pid = rng.randint(1, 50)
        price = abs(products[pid - 1][3])
        qty = rng.randint(1, 4)
        orders.append(
            [oid, rng.randint(1, 200), pid, (date(2025, 1, 1) + timedelta(days=rng.randrange(90))).isoformat(),
             rng.choices(["paid", "cancelled", "refunded"], weights=[85, 8, 7])[0], qty, price, round(qty * price, 2)]
        )  # fmt: skip
    pool = list(range(1500))
    rng.shuffle(pool)
    n_or, n_q, n_m = truth["orphan_orders"], truth["bad_qty"], truth["revenue_mismatch"]
    for i in pool[:n_or]:
        orders[i][1] = 9000 + i
    for i in pool[n_or : n_or + n_q]:
        orders[i][5] = rng.choice([0, -1])
        orders[i][7] = round(orders[i][5] * orders[i][6], 2)
    for i in pool[n_or + n_q : n_or + n_q + n_m]:
        orders[i][7] = round(orders[i][7] + 10, 2)
    _write(
        out / "orders.csv",
        [
            "order_id",
            "customer_id",
            "product_id",
            "order_date",
            "status",
            "qty",
            "unit_price",
            "revenue",
        ],
        orders,
    )

    daily: dict[tuple[str, str], list[float]] = {}
    for o in orders:
        if o[4] == "paid" and o[3] <= "2025-03-20":  # pipeline stopped on 20 March
            cat = products[o[2] - 1][2]
            row = daily.setdefault((o[3], cat), [0.0, 0])
            row[0] += o[7]
            row[1] += 1
    _write(
        out / "daily_sales.csv", ["ds", "category", "revenue", "orders"],
        [[k[0], k[1], round(v[0], 2), v[1]] for k, v in sorted(daily.items())],
    )  # fmt: skip

    cust: dict[int, list[float]] = {}
    for o in orders:
        row = cust.setdefault(o[1], [0, 0.0])
        row[0] += 1
        row[1] += o[7]
    _write(
        out / "customer_value.csv", ["customer_id", "orders", "revenue"],
        [[k, v[0], round(v[1], 2)] for k, v in sorted(cust.items())],
    )  # fmt: skip
    return truth
