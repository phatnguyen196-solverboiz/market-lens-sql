"""Schema-linked Vietnamese analytics with one bounded execution-guided retry."""

import json
import re
import sqlite3
import unicodedata
import urllib.request
from store import SCHEMA, query

CATALOG = {
    "cohort": (("quay lai", "repeat"), "orders customers regions coupons"),
    "growth": (("tang truong", "growth"), "orders customers regions payments"),
    "category": (
        ("danh muc", "category"),
        "orders customers regions lines products categories",
    ),
    "channel": (("kenh", "channel"), "orders customers regions channels payments"),
    "refund": (("hoan tien", "refund"), "orders customers regions returns"),
    "payment": (
        ("thanh toan theo", "payment method", "phuong thuc"),
        "orders customers regions payments",
    ),
    "basket": (("trung binh", "average"), "orders customers regions payments"),
    "units": (
        ("san pham da ban", "units sold", "so luong ban"),
        "orders customers regions lines",
    ),
    "buyers": (("khach mua", "buyers", "khach hang mua"), "orders customers regions"),
    "orders": (("so don", "order count", "bao nhieu don"), "orders customers regions"),
}


def fold(text):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def link(question):
    text = fold(question)
    candidates = [
        k for k, (terms, _) in CATALOG.items() if any(t in text for t in terms)
    ]
    if len(candidates) != 1:
        raise ValueError("Choose one supported metric from the question examples.")
    quarters = re.findall(r"(?:quy\s*|\bq)(\d+)\b", text)
    if len(quarters) > 1 or any(q not in ("1", "2", "3", "4") for q in quarters):
        raise ValueError("Choose one quarter from 1 to 4, or all quarters.")
    regions = [
        region
        for token, region in [
            ("mien bac", "North"),
            ("mien nam", "South"),
            ("mien trung", "Central"),
            ("north", "North"),
            ("south", "South"),
            ("central", "Central"),
        ]
        if token in text
    ]
    if len(set(regions)) > 1:
        raise ValueError("Choose one region or all regions.")
    intent = candidates[0]
    return (
        intent,
        {"q": int(quarters[0]) if quarters else 0, "r": regions[0] if regions else ""},
        set(CATALOG[intent][1].split()),
    )


BASE = """ FROM orders o JOIN customers c ON c.id=o.customer_id JOIN regions r ON r.id=c.region_id """
WHERE = """ WHERE o.status='paid' AND (:r='' OR r.name=:r) """
Q = " AND (:q=0 OR o.quarter=:q)"
SPECS = {
    "orders": ("COUNT(*)", ""),
    "buyers": ("COUNT(DISTINCT o.customer_id)", ""),
    "units": ("SUM(l.quantity)", " JOIN lines l ON l.order_id=o.id"),
    "basket": (
        "ROUND(1.0*SUM(p.amount)/COUNT(DISTINCT o.id),2)",
        " JOIN payments p ON p.order_id=o.id",
    ),
    "refund": ("SUM(COALESCE(t.value,0))", " LEFT JOIN returns t ON t.order_id=o.id"),
}


def compile_sql(intent):
    if intent in SPECS:
        expr, join = SPECS[intent]
        return (
            "SELECT o.quarter AS quarter, "
            + expr
            + " AS value"
            + BASE
            + join
            + WHERE
            + Q
            + " GROUP BY o.quarter ORDER BY quarter"
        )
    if intent in ("payment", "channel", "category"):
        name, expr, join = {
            "payment": (
                "p.method",
                "SUM(p.amount)",
                " JOIN payments p ON p.order_id=o.id",
            ),
            "channel": (
                "h.name",
                "SUM(p.amount)",
                " JOIN channels h ON h.id=o.channel_id JOIN payments p ON p.order_id=o.id",
            ),
            "category": (
                "a.name",
                "SUM(l.quantity*l.unit_price)",
                " JOIN lines l ON l.order_id=o.id JOIN products p ON p.id=l.product_id JOIN categories a ON a.id=p.category_id",
            ),
        }[intent]
        return (
            "SELECT "
            + name
            + " AS label, "
            + expr
            + " AS value"
            + BASE
            + join
            + WHERE
            + Q
            + " GROUP BY label ORDER BY label"
        )
    if intent == "growth":
        return (
            "WITH totals AS (SELECT o.quarter AS quarter,SUM(p.amount) AS amount"
            + BASE
            + " JOIN payments p ON p.order_id=o.id"
            + WHERE
            + " GROUP BY o.quarter), "
            "trend AS (SELECT quarter,amount,LAG(amount) OVER(ORDER BY quarter) AS prior, "
            "LAG(quarter) OVER(ORDER BY quarter) AS prior_quarter FROM totals) "
            "SELECT quarter, CASE WHEN prior_quarter=quarter-1 THEN "
            "ROUND(100.0*(amount-prior)/NULLIF(prior,0),2) END AS value "
            "FROM trend WHERE :q=0 OR quarter=:q ORDER BY quarter"
        )
    return (
        "WITH history AS (SELECT o.quarter AS quarter,o.customer_id AS customer,CASE WHEN k.id IS NULL THEN 'Without coupon' ELSE 'With coupon' END AS cohort, "
        "ROW_NUMBER() OVER(PARTITION BY o.customer_id ORDER BY o.id) AS purchase"
        + BASE
        + " LEFT JOIN coupons k ON k.id=o.coupon_id"
        + WHERE
        + ") SELECT quarter,cohort,ROUND(100.0*COUNT(DISTINCT CASE WHEN purchase>1 THEN customer END)/COUNT(DISTINCT customer),2) AS value "
        "FROM history WHERE :q=0 OR quarter=:q GROUP BY quarter,cohort ORDER BY quarter,cohort"
    )


def local_model(url, model):
    def generate(question, intent, allowed, params, previous, error):
        schema = {t: SCHEMA[t] for t in sorted(allowed)}
        grain = (
            "One row per quarter even for a single selected quarter, sorted by quarter."
        )
        if intent in {"channel", "category", "payment"}:
            grain = "One row per named group, ordered alphabetically."
        if intent == "growth":
            grain += " Return percentage change in paid payment amounts from previous quarter, rounded to two decimals; first quarter NULL."
        if intent == "cohort":
            grain += " Within quarter and coupon cohort count distinct customers with a repeat paid purchase divided by distinct buyers, times 100. Determine prior purchases before the quarter filter."
        payload = {
            "model": model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "seed": 406, "num_predict": 450},
            "prompt": "Write one SQLite SELECT for the question. Return JSON with a sql field. "
            "Use named parameters :q (0 means all quarters), :r (empty means all regions). "
            "Paid orders have status 'paid'. Use order ID for chronology. Return ordered groups and a final numeric value column. "
            + grain
            + "\n"
            + json.dumps(
                {
                    "question": question,
                    "schema": schema,
                    "parameters": params,
                    "previous_sql": previous,
                    "sqlite_error": error,
                },
                ensure_ascii=False,
            ),
        }
        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=120) as response:
            sql = json.loads(json.load(response)["response"])["sql"]
            if not isinstance(sql, str) or not sql.strip():
                raise ValueError("Model returned an empty SQL statement")
            return sql

    return generate


def analyze(path, question, generator=None):
    intent, params, allowed = link(question)
    sql = ""
    error = ""
    attempts = []
    for _ in range(2):
        sql = (
            generator(question, intent, allowed, params, sql, error)
            if generator
            else compile_sql(intent)
        )
        attempts.append(sql)
        try:
            columns, rows = query(path, sql, params, allowed)
        except sqlite3.OperationalError as exc:
            error = str(exc)
            if generator and len(attempts) == 1:
                continue
            raise
        return dict(
            intent=intent,
            tables=sorted(allowed),
            parameters=params,
            sql=sql,
            attempts=attempts,
            columns=columns,
            rows=rows,
        )
