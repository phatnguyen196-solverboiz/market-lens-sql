import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from analysis_engine import analyze
from store import SCHEMA


class LedgerSemanticsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "edge-cases.sqlite"
        with closing(sqlite3.connect(self.path)) as db, db:
            for table, fields in SCHEMA.items():
                db.execute(f"CREATE TABLE {table} ({fields})")
            db.executescript(
                """
                INSERT INTO regions VALUES (1, 'South'), (2, 'North');
                INSERT INTO customers VALUES (1, 1), (2, 1), (3, 1), (4, 2);
                INSERT INTO coupons VALUES (1, 'Welcome');
                INSERT INTO channels VALUES (1, 'Shop'), (2, 'Web');
                INSERT INTO categories VALUES (1, 'Paper'), (2, 'Textiles');
                INSERT INTO products VALUES (1, 1, 500), (2, 2, 700);
                INSERT INTO orders VALUES
                    (1, 1, 1, 1, NULL, 'paid'),
                    (2, 2, 1, 2, NULL, 'cancelled'),
                    (3, 4, 1, 2, NULL, 'paid'),
                    (4, 1, 2, 1, 1, 'paid'),
                    (5, 1, 2, 1, 1, 'paid'),
                    (6, 1, 2, 2, NULL, 'paid'),
                    (7, 2, 2, 2, 1, 'paid'),
                    (8, 3, 2, 2, NULL, 'paid'),
                    (9, 4, 2, 1, 1, 'paid'),
                    (10, 2, 4, 2, NULL, 'paid');
                INSERT INTO payments VALUES
                    (1, 'Cash', 100), (2, 'Card', 9000), (3, 'Card', 600),
                    (4, 'Card', 100), (4, 'Cash', 50), (5, 'Cash', 50),
                    (6, 'Card', 200), (7, 'Card', 400), (8, 'Cash', 200),
                    (9, 'Card', 700), (10, 'Cash', 125);
                INSERT INTO lines VALUES
                    (4, 1, 2, 25), (4, 1, 1, 30), (4, 2, 1, 70),
                    (5, 1, 1, 50), (6, 2, 2, 100), (7, 2, 2, 200),
                    (8, 1, 2, 100), (9, 1, 1, 700);
                INSERT INTO returns VALUES (4, 10), (4, 15);
                """
            )

    def test_coupon_rate_uses_unique_buyers_and_prior_paid_history(self):
        south = analyze(self.path, "Tỷ lệ khách quay lại quý 2 miền Nam")
        # Buyer 1 repeats across both groups and has two coupon orders.
        # Buyer 2's cancelled Q1 order cannot make the Q2 coupon order a repeat.
        self.assertEqual(
            south["rows"], [[2, "With coupon", 50.0], [2, "Without coupon", 50.0]]
        )
        self.assertEqual(
            analyze(self.path, "Tỷ lệ khách quay lại quý 2")["rows"],
            [[2, "With coupon", 66.67], [2, "Without coupon", 50.0]],
        )
        self.assertEqual(south["tables"], ["coupons", "customers", "orders", "regions"])

    def test_order_level_aggregates_do_not_double_count_split_payments(self):
        cases = [
            ("Số đơn", [[2, 5]]),
            ("Số khách mua", [[2, 3]]),
            ("Giá trị đơn trung bình", [[2, 200.0]]),
            ("Doanh thu theo kênh", [["Shop", 200], ["Web", 800]]),
            ("Doanh thu theo phương thức", [["Card", 700], ["Cash", 300]]),
            ("Doanh thu theo danh mục", [["Paper", 330], ["Textiles", 670]]),
            ("Số tiền hoàn tiền", [[2, 25]]),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                result = analyze(self.path, f"{question} quý 2 miền Nam")
                self.assertEqual(result["rows"], expected)

    def test_growth_requires_the_immediately_previous_calendar_quarter(self):
        self.assertEqual(
            analyze(self.path, "Tăng trưởng doanh thu miền Nam")["rows"],
            [[1, None], [2, 900.0], [4, None]],
        )
        self.assertEqual(
            analyze(self.path, "Tăng trưởng doanh thu miền Nam quý 2")["rows"],
            [[2, 900.0]],
        )
