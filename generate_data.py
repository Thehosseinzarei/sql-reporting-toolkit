#!/usr/bin/env python3
"""
Generate a realistic, reproducible sample sales dataset in SQLite.

Creates three tables -- customers, products, orders -- covering two years
(2024-01-01 to 2025-12-31) with growth, seasonality, repeat customers,
discounts, and a small share of cancelled / refunded orders.

Usage:
    python generate_data.py                 # writes data/sales.db + CSVs
    python generate_data.py --seed 7 --orders 8000
"""

from __future__ import annotations

import argparse
import csv
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "data" / "sales.db"

REGIONS = ["North", "South", "East", "West", "Central"]
REGION_WEIGHTS = [0.24, 0.22, 0.20, 0.19, 0.15]
SEGMENTS = ["Consumer", "Small Business", "Enterprise"]
SEGMENT_WEIGHTS = [0.65, 0.25, 0.10]
CHANNELS = ["Online", "Retail", "Partner"]
CHANNEL_WEIGHTS = [0.55, 0.30, 0.15]

# category -> (product name stems, price range in EUR)
CATALOGUE = {
    "Electronics": (["Wireless Headphones", "Bluetooth Speaker", "Smart Watch",
                     "USB-C Hub", "Mechanical Keyboard", "Webcam HD",
                     "Noise-Cancelling Earbuds", "Portable SSD 1TB"], (29, 349)),
    "Home & Kitchen": (["Espresso Maker", "Air Fryer", "Ceramic Cookware Set",
                        "Robot Vacuum", "LED Desk Lamp", "Blender Pro"], (24, 299)),
    "Fitness": (["Yoga Mat Premium", "Adjustable Dumbbell", "Resistance Band Set",
                 "Heart-Rate Monitor", "Foam Roller"], (12, 179)),
    "Office": (["Ergonomic Chair", "Standing Desk", "Monitor Arm",
                "Notebook Pack", "Desk Organiser"], (9, 449)),
    "Outdoor": (["Trail Backpack 40L", "Insulated Bottle", "Camping Lantern",
                 "Waterproof Jacket", "Trekking Poles"], (15, 219)),
    "Beauty": (["Vitamin C Serum", "Electric Toothbrush", "Hair Dryer Ionic",
                "Skincare Set"], (11, 129)),
}

FIRST_NAMES = ["Aino", "Eero", "Sofia", "Matti", "Emma", "Juhani", "Olivia",
               "Aleksi", "Ella", "Onni", "Venla", "Leo", "Aada", "Niilo",
               "Lilja", "Elias", "Helmi", "Oliver", "Aili", "Väinö", "Sara",
               "Mikael", "Anna", "Juho", "Maria", "Antti", "Laura", "Pekka",
               "Tiina", "Jari"]
LAST_NAMES = ["Korhonen", "Virtanen", "Mäkinen", "Nieminen", "Mäkelä",
              "Hämäläinen", "Laine", "Järvinen", "Lehtonen", "Lehtinen",
              "Saarinen", "Laitinen", "Koskinen", "Järvi", "Karjalainen",
              "Aho", "Rinne", "Tuominen", "Heikkinen", "Salmi"]

SCHEMA = """
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS customers;

CREATE TABLE customers (
    customer_id  INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    email        TEXT NOT NULL UNIQUE,
    region       TEXT NOT NULL,
    segment      TEXT NOT NULL,
    signup_date  TEXT NOT NULL          -- ISO date YYYY-MM-DD
);

CREATE TABLE products (
    product_id   INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    category     TEXT NOT NULL,
    unit_price   REAL NOT NULL CHECK (unit_price > 0),
    unit_cost    REAL NOT NULL CHECK (unit_cost > 0)
);

CREATE TABLE orders (
    order_id     INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers (customer_id),
    product_id   INTEGER NOT NULL REFERENCES products (product_id),
    order_date   TEXT NOT NULL,         -- ISO date YYYY-MM-DD
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    unit_price   REAL NOT NULL,         -- price at time of sale
    discount_pct REAL NOT NULL DEFAULT 0 CHECK (discount_pct BETWEEN 0 AND 0.9),
    revenue      REAL NOT NULL,         -- quantity * unit_price * (1 - discount_pct)
    status       TEXT NOT NULL CHECK (status IN ('completed', 'cancelled', 'refunded')),
    channel      TEXT NOT NULL
);

CREATE INDEX idx_orders_date     ON orders (order_date);
CREATE INDEX idx_orders_customer ON orders (customer_id);
CREATE INDEX idx_orders_product  ON orders (product_id);
CREATE INDEX idx_orders_status   ON orders (status);
"""


def build_customers(rng: random.Random, n: int, start: date, end: date):
    customers = []
    used_emails: set[str] = set()
    span_days = (end - start).days
    for cid in range(1, n + 1):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        # ~60% signed up before the window opens; the rest join during it.
        if rng.random() < 0.60:
            signup = start - timedelta(days=rng.randint(1, 540))
        else:
            signup = start + timedelta(days=int(span_days * (rng.random() ** 1.3)))
        email = f"{first.lower()}.{last.lower()}{cid}@example.com"
        email = (email.replace("ä", "a").replace("ö", "o").replace("å", "a"))
        assert email not in used_emails
        used_emails.add(email)
        customers.append((
            cid, f"{first} {last}", email,
            rng.choices(REGIONS, REGION_WEIGHTS)[0],
            rng.choices(SEGMENTS, SEGMENT_WEIGHTS)[0],
            signup.isoformat(),
        ))
    return customers


def build_products(rng: random.Random):
    products, pid = [], 1
    for category, (names, (lo, hi)) in CATALOGUE.items():
        for name in names:
            price = round(rng.uniform(lo, hi), 2)
            cost = round(price * rng.uniform(0.45, 0.72), 2)
            products.append((pid, name, category, price, cost))
            pid += 1
    return products


def build_orders(rng, customers, products, n_orders, start, end):
    """Orders with a growth trend, Q4 seasonality, and repeat buyers."""
    # A minority of customers buy often (Pareto-style activity weights).
    weights = [1.0 / (1 + (i % 50)) if i % 7 == 0 else rng.uniform(0.2, 1.0)
               for i in range(len(customers))]
    signup = {c[0]: date.fromisoformat(c[5]) for c in customers}
    segment = {c[0]: c[4] for c in customers}
    total_days = (end - start).days

    seasonal = {1: 0.92, 2: 0.90, 3: 1.00, 4: 1.00, 5: 1.05, 6: 0.98,
                7: 0.88, 8: 0.95, 9: 1.05, 10: 1.12, 11: 1.30, 12: 1.42}
    month_weights = []
    for i in range(24):
        m = (start.month - 1 + i) % 12 + 1
        growth = 1.0 + 0.55 * (i / 23)          # +55% over two years
        month_weights.append(growth * seasonal[m])

    orders = []
    oid = 1
    attempts = 0
    while len(orders) < n_orders and attempts < n_orders * 20:
        attempts += 1
        # Pick a month by weight: steady growth over 24 months plus
        # seasonality (Q4 peak, midsummer dip), then a random day in it.
        month_idx = rng.choices(range(24), weights=month_weights)[0]
        year = start.year + (start.month - 1 + month_idx) // 12
        month = (start.month - 1 + month_idx) % 12 + 1
        if month == 12:
            next_month = date(year + 1, 1, 1)
        else:
            next_month = date(year, month + 1, 1)
        days_in_month = (next_month - date(year, month, 1)).days
        day = date(year, month, rng.randint(1, days_in_month))

        customer = rng.choices(customers, weights=weights)[0]
        cid = customer[0]
        if day < signup[cid]:
            continue

        product = rng.choice(products)
        pid, _, _, list_price, _ = product
        seg = segment[cid]
        if seg == "Enterprise":
            quantity = rng.choices([1, 2, 3, 5, 10], [0.35, 0.3, 0.2, 0.1, 0.05])[0]
            discount = rng.choices([0, 0.05, 0.10, 0.15], [0.4, 0.3, 0.2, 0.1])[0]
        elif seg == "Small Business":
            quantity = rng.choices([1, 2, 3, 4], [0.55, 0.25, 0.12, 0.08])[0]
            discount = rng.choices([0, 0.05, 0.10], [0.6, 0.25, 0.15])[0]
        else:
            quantity = rng.choices([1, 2, 3], [0.78, 0.17, 0.05])[0]
            discount = rng.choices([0, 0.05, 0.10, 0.20], [0.7, 0.15, 0.1, 0.05])[0]

        unit_price = round(list_price * rng.uniform(0.97, 1.03), 2)
        revenue = round(quantity * unit_price * (1 - discount), 2)
        status = rng.choices(["completed", "cancelled", "refunded"],
                             [0.94, 0.04, 0.02])[0]
        channel = rng.choices(CHANNELS, CHANNEL_WEIGHTS)[0]
        orders.append((oid, cid, pid, day.isoformat(), quantity, unit_price,
                       discount, revenue, status, channel))
        oid += 1

    orders.sort(key=lambda o: o[3])
    # Re-number order_id chronologically.
    return [(i + 1,) + o[1:] for i, o in enumerate(orders)]


def write_csv(path: Path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def generate(db_path: Path = DEFAULT_DB, seed: int = 42,
             n_customers: int = 2500, n_orders: int = 6000,
             write_csvs: bool = True) -> dict:
    rng = random.Random(seed)
    start, end = date(2024, 1, 1), date(2025, 12, 31)

    customers = build_customers(rng, n_customers, start, end)
    products = build_products(rng)
    orders = build_orders(rng, customers, products, n_orders, start, end)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)
        conn.executemany("INSERT INTO products  VALUES (?,?,?,?,?)", products)
        conn.executemany("INSERT INTO orders    VALUES (?,?,?,?,?,?,?,?,?,?)", orders)
        conn.commit()

    if write_csvs:
        data_dir = db_path.parent
        write_csv(data_dir / "customers.csv",
                  ["customer_id", "name", "email", "region", "segment", "signup_date"], customers)
        write_csv(data_dir / "products.csv",
                  ["product_id", "name", "category", "unit_price", "unit_cost"], products)
        write_csv(data_dir / "orders.csv",
                  ["order_id", "customer_id", "product_id", "order_date", "quantity",
                   "unit_price", "discount_pct", "revenue", "status", "channel"], orders)

    completed = [o for o in orders if o[8] == "completed"]
    summary = {
        "db_path": str(db_path),
        "customers": len(customers),
        "products": len(products),
        "orders": len(orders),
        "completed_orders": len(completed),
        "date_min": min(o[3] for o in orders),
        "date_max": max(o[3] for o in orders),
        "completed_revenue": round(sum(o[7] for o in completed), 2),
    }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite file to create")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--customers", type=int, default=2500)
    parser.add_argument("--orders", type=int, default=6000)
    parser.add_argument("--no-csv", action="store_true", help="Skip writing CSV copies")
    args = parser.parse_args()

    s = generate(args.db, args.seed, args.customers, args.orders,
                 write_csvs=not args.no_csv)
    print(f"Database : {s['db_path']}")
    print(f"Customers: {s['customers']:,}")
    print(f"Products : {s['products']:,}")
    print(f"Orders   : {s['orders']:,}  ({s['completed_orders']:,} completed)")
    print(f"Date range: {s['date_min']} .. {s['date_max']}")
    print(f"Completed revenue: EUR {s['completed_revenue']:,.2f}")


if __name__ == "__main__":
    main()
