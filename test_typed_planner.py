"""Exercise the real Ollama wire protocol without downloading a model."""

import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from analysis_engine import compile_sql, link
from store import initialize
from typed_planner import PlanRejected, model_analysis


@contextmanager
def ollama_http(*outputs):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(
                (self.path, self.headers.get_content_type(), json.loads(data))
            )
            index = len(requests) - 1
            if index >= len(outputs):
                self.send_error(500, "Unexpected extra model call")
                return
            output = outputs[index]
            envelope = {
                "response": output if isinstance(output, str) else json.dumps(output)
            }
            body = json.dumps(envelope).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            yield url, requests
        finally:
            server.shutdown()
            thread.join(timeout=3)


@contextmanager
def ollama_fixture(*outputs):
    with ollama_http(*outputs) as (url, requests):
        yield model_analysis(url, "fixture"), requests


class TypedPlannerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "retail.sqlite"
        initialize(self.path)
        self.missing_db = Path(temp.name) / "must-not-query.sqlite"

    def test_wire_schema_and_compiler_own_channel_join(self):
        question = "Doanh thu từng kênh bán quý 1?"
        output = {"intent": "channel", "q": 1, "r": ""}
        with ollama_fixture(output) as (analyze, requests):
            result = analyze(self.path, question)
        self.assertEqual(len(requests), 1)
        path, content_type, sent = requests[0]
        self.assertEqual((path, content_type), ("/api/generate", "application/json"))
        self.assertEqual(sent["model"], "fixture")
        self.assertIs(sent["stream"], False)
        self.assertIn(question, sent["prompt"])
        schema = sent["format"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertCountEqual(schema["required"], ["intent", "q", "r"])
        self.assertEqual(schema["properties"]["intent"]["enum"], ["channel"])
        self.assertEqual(schema["properties"]["q"]["enum"], [1])
        self.assertEqual(result["sql"], compile_sql("channel"))
        self.assertEqual(result["parameters"], {"q": 1, "r": ""})
        self.assertEqual(
            result["rows"],
            [["Mobile", 14222000], ["Shop", 11760000], ["Web", 10654000]],
        )

    def test_cli_model_mode_binds_a_roman_quarter_on_a_new_paraphrase(self):
        question = "Doanh số quý II ở miền Nam cao hay thấp hơn quý liền trước bao nhiêu phần trăm?"
        with self.assertRaises(ValueError):
            link(question)
        with ollama_http({"intent": "growth", "q": 2, "r": "South"}) as (url, requests):
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("app.py").resolve()),
                    "--db",
                    str(self.path),
                    "--model",
                    "fixture",
                    "--ask",
                    question,
                ],
                env={**os.environ, "OLLAMA_URL": url, "PYTHONUTF8": "1"},
                capture_output=True,
                encoding="utf-8",
                timeout=10,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(requests), 1)
        answer = json.loads(result.stdout)
        self.assertEqual(answer["intent"], "growth")
        self.assertEqual(answer["parameters"], {"q": 2, "r": "South"})
        self.assertEqual(answer["rows"], [[2, -11.5]])

    def test_dropped_explicit_filters_are_repaired_before_execution(self):
        question = "Số đơn đã thanh toán quý 2 ở miền Nam?"
        lost = {"intent": "orders", "q": 0, "r": ""}
        corrected = {"intent": "orders", "q": 2, "r": "South"}
        with ollama_fixture(lost, corrected) as (analyze, requests):
            result = analyze(self.path, question)
        self.assertEqual(result["rows"], [[2, 54]])
        self.assertEqual(result["parameters"], {"q": 2, "r": "South"})
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["model_calls"], 2)
        self.assertEqual(len(result["plan_attempts"]), 2)
        self.assertIn(question, requests[1][2]["prompt"])
        self.assertNotEqual(requests[0][2]["prompt"], requests[1][2]["prompt"])

    def test_persistent_bad_plan_stops_without_a_database_or_sql_fallback(self):
        question = "Tăng trưởng doanh thu theo quý?"
        extra_sql = {"intent": "growth", "q": 0, "r": "", "sql": "SELECT 0"}
        boolean_quarter = {"intent": "growth", "q": False, "r": ""}
        with (
            ollama_fixture(extra_sql, boolean_quarter) as (analyze, requests),
            self.assertRaises(PlanRejected),
        ):
            analyze(self.missing_db, question)
        self.assertEqual(len(requests), 2)
        self.assertFalse(self.missing_db.exists())

    def test_unknown_intent_and_malformed_json_do_not_execute(self):
        invalid = {"intent": "gross_profit", "q": 0, "r": ""}
        with (
            ollama_fixture(invalid, "not valid JSON") as (analyze, requests),
            self.assertRaises(PlanRejected),
        ):
            analyze(self.missing_db, "Ngân sách tuyển dụng là bao nhiêu?")
        self.assertEqual(len(requests), 2)

    def test_an_invented_quarter_or_region_never_narrows_an_unfiltered_question(self):
        invented = {"intent": "growth", "q": 2, "r": "South"}
        corrected = {"intent": "growth", "q": 0, "r": ""}
        with ollama_fixture(invented, corrected) as (analyze, requests):
            result = analyze(self.path, "Tăng trưởng doanh thu theo quý?")
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["sql"], compile_sql("growth"))
        self.assertEqual(result["parameters"], {"q": 0, "r": ""})
        self.assertEqual(result["rows"], [[1, None], [2, 3.10], [3, 2.83], [4, -8.72]])

    def test_model_clarification_abstains_without_retry_or_fallback(self):
        clarify = {"intent": "clarify", "q": 0, "r": ""}
        with (
            ollama_fixture(clarify) as (analyze, requests),
            self.assertRaises(PlanRejected),
        ):
            analyze(self.missing_db, "Ngân sách tuyển dụng là bao nhiêu?")
        self.assertEqual(len(requests), 1)

    def test_contradictory_scope_is_rejected_before_any_model_call(self):
        cases = (
            "Số đơn quý 1 và quý 2?",
            "Số đơn quý 8?",
            "Số đơn ở miền Nam và miền Bắc?",
            "Số đơn theo độ tuổi ở miền Nam?",
        )
        with ollama_fixture() as (analyze, requests):
            for question in cases:
                with self.subTest(question=question), self.assertRaises(PlanRejected):
                    analyze(self.missing_db, question)
        self.assertEqual(requests, [])

    def test_model_cannot_replace_grounded_channel_with_order_count(self):
        wrong = {"intent": "orders", "q": 1, "r": ""}
        right = {"intent": "channel", "q": 1, "r": ""}
        with ollama_fixture(wrong, right) as (analyze, requests):
            result = analyze(self.path, "Doanh thu theo kênh trong quý 1?")
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["intent"], "channel")
        self.assertIn("error", result["plan_attempts"][0])

    def test_model_selects_a_metric_when_no_vocabulary_rule_matches(self):
        question = "Quý 1, có bao nhiêu đơn vị hàng hóa được khách lấy?"
        with ollama_fixture({"intent": "units", "q": 1, "r": ""}) as (
            analyze,
            requests,
        ):
            result = analyze(self.path, question)
        choices = requests[0][2]["format"]["properties"]["intent"]["enum"]
        self.assertIn("clarify", choices)
        self.assertIn("buyers", choices)
        self.assertIn("units", choices)
        self.assertEqual(result["sql"], compile_sql("units"))
