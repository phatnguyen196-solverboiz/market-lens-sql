import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from analysis_engine import analyze, compile_sql, link
from store import initialize, query
from benchmark import benchmark


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.sqlite"
        initialize(self.db)

    def test_all_one_hundred_questions_against_independent_aggregations(self):
        report = benchmark(self.db)
        self.assertEqual(len({r["question"] for r in report["cases"]}), 100)
        self.assertEqual(
            [r["question"] for r in report["cases"] if not r["correct"]], []
        )

    def test_one_real_sqlite_error_is_available_to_the_second_attempt(self):
        attempts = []

        def generator(question, intent, tables, params, previous, error):
            attempts.append((previous, error))
            return (
                "SELECT missing_column FROM orders"
                if not previous
                else compile_sql(intent)
            )

        result = analyze(self.db, "Số đơn quý 2", generator)
        self.assertIn("no such column", attempts[1][1])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(result["rows"], analyze(self.db, "Số đơn quý 2")["rows"])

    def test_repeat_failure_stops_after_one_retry(self):
        calls = []

        def broken(*args):
            calls.append(args)
            return "SELECT missing FROM orders"

        with self.assertRaises(sqlite3.OperationalError):
            analyze(self.db, "Số đơn", broken)
        self.assertEqual(len(calls), 2)

    def test_read_only_table_scope_and_row_limit(self):
        a = {"orders"}
        for sql in [
            "DELETE FROM orders",
            "SELECT * FROM customers",
            "PRAGMA user_version",
        ]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                query(self.db, sql, {}, a)
        with self.assertRaisesRegex(ValueError, "row"):
            query(self.db, "SELECT id FROM orders", {}, a)
        self.assertEqual(
            query(self.db, "SELECT count(id) FROM orders", {}, a)[1], [[800]]
        )

    def test_deadline_and_ambiguous_questions(self):
        with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
            query(
                self.db,
                "SELECT count(a.id) FROM orders a CROSS JOIN orders b",
                {},
                {"orders"},
                timeout=0,
            )
        for text in [
            "Thời tiết hôm nay?",
            "Số đơn quý 8",
            "Số đơn quý 1 và quý 2",
            "Số đơn miền Nam và miền Bắc",
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                link(text)
