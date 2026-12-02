"""Deterministic fictional retail data and read-only query execution."""

from contextlib import closing
from pathlib import Path
import random
import sqlite3
import time

SCHEMA = {
    "regions": "id INTEGER PRIMARY KEY, name TEXT",
    "customers": "id INTEGER PRIMARY KEY, region_id INTEGER REFERENCES regions(id)",
    "categories": "id INTEGER PRIMARY KEY, name TEXT",
    "products": "id INTEGER PRIMARY KEY, category_id INTEGER REFERENCES categories(id), price INTEGER",
    "coupons": "id INTEGER PRIMARY KEY, name TEXT",
    "channels": "id INTEGER PRIMARY KEY, name TEXT",
    "orders": "id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), quarter INTEGER, channel_id INTEGER REFERENCES channels(id), coupon_id INTEGER REFERENCES coupons(id), status TEXT",
    "lines": "order_id INTEGER REFERENCES orders(id), product_id INTEGER REFERENCES products(id), quantity INTEGER, unit_price INTEGER",
    "payments": "order_id INTEGER REFERENCES orders(id), method TEXT, amount INTEGER",
    "returns": "order_id INTEGER REFERENCES orders(id), value INTEGER",
}


def populate(db):
    rng = random.Random(406)
    for table, fields in SCHEMA.items():
        db.execute(f"CREATE TABLE {table} ({fields})")
    db.executemany(
        "INSERT INTO regions VALUES (?,?)", enumerate(["North", "South", "Central"], 1)
    )
    db.executemany(
        "INSERT INTO categories VALUES (?,?)",
        enumerate(["Home", "Paper", "Textiles"], 1),
    )
    db.executemany(
        "INSERT INTO channels VALUES (?,?)", enumerate(["Shop", "Web", "Mobile"], 1)
    )
    db.executemany(
        "INSERT INTO coupons VALUES (?,?)", enumerate(["Welcome", "Member"], 1)
    )
    for c in range(1, 121):
        db.execute("INSERT INTO customers VALUES (?,?)", (c, 1 + c % 3))
    for p in range(1, 22):
        db.execute(
            "INSERT INTO products VALUES (?,?,?)", (p, 1 + p % 3, 10000 + 2000 * p)
        )
    for o in range(1, 801):
        q = 1 + (o - 1) // 200
        status = "cancelled" if o % 11 == 0 else "paid"
        db.execute(
            "INSERT INTO orders VALUES (?,?,?,?,?,?)",
            (
                o,
                rng.randint(1, 120),
                q,
                rng.randint(1, 3),
                rng.choice([None, None, 1, 2]),
                status,
            ),
        )
        total = 0
        for _ in range(rng.randint(1, 4)):
            p = rng.randint(1, 21)
            qty = rng.randint(1, 4)
            price = 10000 + 2000 * p
            db.execute("INSERT INTO lines VALUES (?,?,?,?)", (o, p, qty, price))
            total += qty * price
        if status == "paid":
            db.execute(
                "INSERT INTO payments VALUES (?,?,?)",
                (o, rng.choice(["Cash", "Card"]), total),
            )
            if o % 13 == 0:
                db.execute("INSERT INTO returns VALUES (?,?)", (o, total // 4))


def initialize(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if (
            db.execute(
                "SELECT count(*) FROM sqlite_master WHERE name='orders'"
            ).fetchone()[0]
            == 0
        ):
            populate(db)


def query(path, sql, params, allowed, timeout=0.4):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    deadline = time.monotonic() + timeout
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")

        def authorize(action, table, column, *_):
            if action == sqlite3.SQLITE_READ:
                return sqlite3.SQLITE_OK if table in allowed else sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION:
                return (
                    sqlite3.SQLITE_OK
                    if column
                    in {
                        "sum",
                        "count",
                        "avg",
                        "min",
                        "max",
                        "round",
                        "coalesce",
                        "row_number",
                        "lag",
                        "nullif",
                    }
                    else sqlite3.SQLITE_DENY
                )
            return (
                sqlite3.SQLITE_OK
                if action == sqlite3.SQLITE_SELECT
                else sqlite3.SQLITE_DENY
            )

        db.set_authorizer(authorize)
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 500)
        cursor = db.execute(sql, params)
        rows = cursor.fetchmany(201)
        if len(rows) > 200:
            raise ValueError("Result exceeds the 200-row display limit")
        return [d[0] for d in cursor.description], [list(row) for row in rows]
