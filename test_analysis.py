import io
import json
import sqlite3
import unittest
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen

from analysis_engine import analyze, compile_sql, link, local_model
from app import create_server
from benchmark import benchmark
from store import initialize, query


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

    def test_model_retry_keeps_original_filters_and_schema_and_sends_sqlite_error(self):
        invalid = "SELECT missing FROM orders"
        valid = compile_sql("orders")

        def response(sql):
            return io.BytesIO(
                json.dumps({"response": json.dumps({"sql": sql})}).encode()
            )

        with patch(
            "urllib.request.urlopen", side_effect=[response(invalid), response(valid)]
        ) as request:
            result = analyze(
                self.db,
                "Số đơn quý 2 miền Nam",
                local_model("http://127.0.0.1:11434", "fixture"),
            )
        self.assertEqual(result["attempts"], [invalid, valid])
        self.assertEqual(
            result["rows"], analyze(self.db, "Số đơn quý 2 miền Nam")["rows"]
        )
        self.assertEqual(request.call_count, 2)
        context = []
        for call in request.call_args_list:
            sent = json.loads(call.args[0].data)
            self.assertEqual(
                call.args[0].full_url, "http://127.0.0.1:11434/api/generate"
            )
            self.assertEqual(sent["model"], "fixture")
            self.assertEqual(sent["format"], "json")
            payload = json.loads(sent["prompt"].split("\n", 1)[1])
            self.assertEqual(set(payload["schema"]), {"orders", "customers", "regions"})
            self.assertEqual(payload["parameters"], {"q": 2, "r": "South"})
            context.append(payload)
        self.assertEqual(context[0]["previous_sql"], "")
        self.assertEqual(context[0]["sqlite_error"], "")
        self.assertEqual(context[1]["previous_sql"], invalid)
        self.assertIn("no such column: missing", context[1]["sqlite_error"])

    def test_authorization_errors_do_not_trigger_a_repair(self):
        for sql in (
            "SELECT count(id) FROM products",
            "UPDATE orders SET status='cancelled'",
        ):
            with (
                self.subTest(sql=sql),
                patch("analysis_engine.compile_sql") as fallback,
            ):
                calls = []

                def rejected(*args):
                    calls.append(args)
                    return sql

                with self.assertRaises(sqlite3.DatabaseError) as caught:
                    analyze(self.db, "Số đơn", rejected)
                self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_AUTH)
                self.assertEqual(len(calls), 1)
                fallback.assert_not_called()
        self.assertEqual(
            query(
                self.db,
                "SELECT count(id) FROM orders WHERE status='paid'",
                {},
                {"orders"},
            )[1],
            [[728]],
        )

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
            query(self.db, "SELECT id FROM orders ORDER BY id LIMIT 200", {}, a)[1],
            [[i] for i in range(1, 201)],
        )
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

    def test_http_displays_query_as_literal_text_alongside_real_results(self):
        class QueryInput(HTMLParser):
            def __init__(self):
                super().__init__()
                self.values = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "input" and attrs.get("name") == "q":
                    self.values.append(attrs.get("value"))

        question = 'Số đơn quý 2 {{result}} "<3"'
        with create_server(self.db, None, port=0) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/?" + urlencode(
                    {"q": question}
                )
                with urlopen(url, timeout=5) as response:
                    self.assertEqual(response.headers.get_content_charset(), "utf-8")
                    page = response.read().decode()
            finally:
                server.shutdown()
                thread.join()
        parsed = QueryInput()
        parsed.feed(page)
        self.assertEqual(parsed.values, [question])
        expected_rows = analyze(self.db, question)["rows"]
        self.assertIn(f"<td>2</td><td>{expected_rows[0][1]}</td>", page)
