"""Compare returned values with a Python aggregation oracle over the seeded rows."""

from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from analysis_engine import analyze
from store import initialize

QUESTIONS = {
    "orders": ("Số đơn đã thanh toán", "Có bao nhiêu đơn đã hoàn tất"),
    "buyers": ("Số khách mua hàng", "Đếm khách hàng mua hàng"),
    "units": ("Số lượng bán theo quý", "Bao nhiêu sản phẩm đã bán"),
    "refund": ("Số tiền hoàn tiền", "Tổng hoàn tiền đã ghi nhận"),
    "basket": ("Giá trị đơn trung bình", "Trung bình một đơn đã trả bao nhiêu"),
    "payment": (
        "Doanh thu chia theo phương thức",
        "Doanh thu thanh toán theo hình thức",
    ),
    "channel": ("Doanh thu từng kênh bán", "So sánh doanh thu theo kênh"),
    "category": ("Doanh thu cho từng danh mục", "Xếp doanh thu theo danh mục"),
    "growth": (
        "Tăng trưởng doanh thu so với quý trước",
        "Cho biết phần trăm tăng trưởng doanh thu",
    ),
    "cohort": (
        "Tỷ lệ khách quay lại theo nhóm mã giảm giá",
        "So sánh tỷ lệ khách quay lại có và không có mã",
    ),
}
LEVEL = {
    k: (
        "hard"
        if k in ("cohort", "growth")
        else "medium"
        if k in ("channel", "category", "payment")
        else "easy"
    )
    for k in QUESTIONS
}


def money_round(x):
    return float(x.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def oracle(db, metric, q, region):
    regions = dict(db.execute("SELECT id,name FROM regions"))
    customers = dict(db.execute("SELECT id,region_id FROM customers"))
    channel = dict(db.execute("SELECT id,name FROM channels"))
    categories = dict(db.execute("SELECT id,name FROM categories"))
    products = dict(db.execute("SELECT id,category_id FROM products"))
    payments = defaultdict(list)
    for order, method, amount in db.execute("SELECT * FROM payments"):
        payments[order].append((method, amount))
    returns = Counter()
    for order, value in db.execute("SELECT * FROM returns"):
        returns[order] += value
    lines = defaultdict(list)
    for o, p, n, price in db.execute("SELECT * FROM lines"):
        lines[o].append((p, n, price))
    totals = Counter()
    counts = Counter()
    distinct = defaultdict(set)
    returning = defaultdict(set)
    seen = set()
    for o, c, quarter, ch, coupon, status in db.execute(
        "SELECT * FROM orders ORDER BY id"
    ):
        if status != "paid" or region and regions[customers[c]] != region:
            continue
        repeat = c in seen
        seen.add(c)
        if q and quarter != q and metric != "growth":
            continue
        if metric in {"basket", "channel", "growth", "payment"} and not payments[o]:
            continue
        amount = sum(amount for _, amount in payments[o])
        if metric == "orders":
            totals[quarter] += 1
        elif metric == "buyers":
            distinct[quarter].add(c)
            totals[quarter] = len(distinct[quarter])
        elif metric == "units":
            totals[quarter] += sum(n for _, n, _ in lines[o])
        elif metric == "refund":
            totals[quarter] += returns.get(o, 0)
        elif metric == "basket":
            totals[quarter] += amount
            counts[quarter] += 1
        elif metric == "payment":
            for method, value in payments[o]:
                totals[method] += value
        elif metric == "channel":
            totals[channel[ch]] += amount
        elif metric == "category":
            for p, n, price in lines[o]:
                totals[categories[products[p]]] += n * price
        elif metric == "growth":
            totals[quarter] += amount
        elif metric == "cohort":
            key = (quarter, "With coupon" if coupon is not None else "Without coupon")
            distinct[key].add(c)
            if repeat:
                returning[key].add(c)
            totals[key] = len(returning[key])
            counts[key] = len(distinct[key])
    rows = []
    for k, v in sorted(totals.items()):
        if metric == "growth":
            if not q or q == k:
                previous = totals.get(k - 1)
                rows.append(
                    [
                        k,
                        None
                        if not previous
                        else money_round(Decimal(100) * (v - previous) / previous),
                    ]
                )
        elif metric == "cohort":
            rows.append([*k, money_round(Decimal(100) * v / counts[k])])
        else:
            rows.append(
                [k, money_round(Decimal(v) / counts[k]) if metric == "basket" else v]
            )
    return rows


def benchmark(path):
    cases = []
    with closing(sqlite3.connect(path)) as db:
        for metric, wording in QUESTIONS.items():
            for q in range(5):
                for i, region in enumerate(["", "South"]):
                    question = (
                        wording[(q + i) % 2]
                        + (f" quý {q}" if q else " cả năm")
                        + (" ở miền Nam" if region else "")
                        + "?"
                    )
                    expected = oracle(db, metric, q, region)
                    answer = analyze(path, question)
                    cases.append(
                        {
                            "question": question,
                            "level": LEVEL[metric],
                            "metric": metric,
                            "expected": expected,
                            "actual": answer["rows"],
                            "correct": answer["rows"] == expected,
                        }
                    )
    return {
        "method": "100 authored, in-grammar questions on synthetic retail data; Python aggregation oracle",
        "levels": {
            l: {
                "passed": sum(c["correct"] for c in cases if c["level"] == l),
                "total": sum(c["level"] == l for c in cases),
            }
            for l in ("easy", "medium", "hard")
        },
        "cases": cases,
    }


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "retail.sqlite"
        initialize(path)
        report = benchmark(path)
    print(json.dumps(report["levels"], indent=2))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    sys.exit(int(any(not c["correct"] for c in report["cases"])))
