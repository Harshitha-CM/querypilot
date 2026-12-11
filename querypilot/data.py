"""Deterministic synthetic e-commerce dataset (SYNTHETIC: generated with a fixed seed, no real customers)."""
from __future__ import annotations
import random
from datetime import date, timedelta
import duckdb
import pandas as pd

SEED = 42
START, END = date(2024, 1, 1), date(2025, 6, 30)
COUNTRIES = ["USA", "India", "UK", "Germany", "Canada", "Australia", "France", "Brazil"]
SEGMENTS = ["Consumer", "SMB", "Enterprise"]
CATEGORIES = {
    "Electronics": ["Headphones", "Smart Speaker", "Webcam", "Keyboard", "Monitor", "Power Bank", "Router", "Tablet"],
    "Home": ["Desk Lamp", "Air Purifier", "Blender", "Coffee Maker", "Vacuum", "Bookshelf", "Cookware Set", "Throw Blanket"],
    "Apparel": ["Rain Jacket", "Running Shoes", "Denim Jeans", "Wool Sweater", "Cotton Tee", "Sun Hat", "Backpack", "Belt"],
    "Sports": ["Yoga Mat", "Dumbbell Set", "Tennis Racket", "Bike Helmet", "Water Bottle", "Jump Rope", "Camping Tent", "Hiking Boots"],
    "Beauty": ["Face Serum", "Sunscreen", "Shampoo", "Perfume", "Lip Balm", "Hair Dryer", "Body Lotion", "Nail Kit"],
}
PRICE_RANGE = {"Electronics": (30, 450), "Home": (15, 220), "Apparel": (12, 140), "Sports": (9, 180), "Beauty": (6, 90)}


def build_frames(seed: int = SEED) -> dict[str, pd.DataFrame]:
    rng = random.Random(seed)
    customers = []
    for cid in range(1, 401):
        signup = START + timedelta(days=rng.randint(0, (END - START).days - 30))
        customers.append((cid, f"Customer {cid:03d}", rng.choices(COUNTRIES, [30, 18, 12, 10, 10, 8, 7, 5])[0],
                          rng.choices(SEGMENTS, [65, 25, 10])[0], signup))
    products, pid = [], 0
    for cat, names in CATEGORIES.items():
        lo, hi = PRICE_RANGE[cat]
        for n in names:
            pid += 1
            price = round(rng.uniform(lo, hi), 2)
            products.append((pid, n, cat, price, round(price * rng.uniform(0.45, 0.8), 2)))
    prices = {p[0]: p for p in products}
    orders, items = [], []
    for oid in range(1, 6001):
        cid, _, _, _, signup = rng.choice(customers)
        span = (END - signup).days
        odate = signup + timedelta(days=rng.randint(0, span))
        status = rng.choices(["completed", "returned", "cancelled"], [85, 8, 7])[0]
        orders.append((oid, cid, odate, status, rng.choices(["web", "mobile", "store"], [50, 35, 15])[0]))
        for p in rng.sample(range(1, len(products) + 1), rng.randint(1, 4)):
            items.append((oid, p, rng.randint(1, 5), rng.choice([0, 0, 0, 0.05, 0.1, 0.15, 0.2, 0.3])))
    return {
        "customers": pd.DataFrame(customers, columns=["customer_id", "name", "country", "segment", "signup_date"]),
        "products": pd.DataFrame(products, columns=["product_id", "name", "category", "unit_price", "unit_cost"]),
        "orders": pd.DataFrame(orders, columns=["order_id", "customer_id", "order_date", "status", "channel"]),
        "order_items": pd.DataFrame(items, columns=["order_id", "product_id", "quantity", "discount"]),
    }


def load(con: duckdb.DuckDBPyConnection, seed: int = SEED) -> None:
    for name, df in build_frames(seed).items():
        con.register("_tmp", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM _tmp")
        con.unregister("_tmp")
    con.execute("ALTER TABLE customers ALTER signup_date TYPE DATE")
    con.execute("ALTER TABLE orders ALTER order_date TYPE DATE")


# Business definitions shown to the agent (and relied on by the benchmark).
BUSINESS_RULES = """\
- Revenue counts ONLY orders with status = 'completed': SUM(quantity * unit_price * (1 - discount)).
- Gross profit = SUM(quantity * (unit_price * (1 - discount) - unit_cost)) over completed orders.
- Average order value (AOV) = revenue / number of completed orders.
- Return rate = returned orders / (completed + returned orders); cancelled orders are excluded.
- Data covers orders from 2024-01-01 to 2025-06-30. Dates are DATE type; use DuckDB SQL syntax."""
