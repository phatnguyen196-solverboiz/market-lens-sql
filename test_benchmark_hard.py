import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmark_hard import (
    candidate_runner,
    case_gold,
    edge_ledger,
    evaluate_case,
    load_cases,
)
from typed_planner import PlanRejected


class HardBenchmarkTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "fixture.sqlite"
        edge_ledger(self.path)
        self.cases = {case["id"]: case for case in load_cases()}

    def test_edge_oracle_checks_missing_quarters_split_payments_and_cohort(self):
        expected = {
            "h01": [[2, "With coupon", 50.0], [2, "Without coupon", 50.0]],
            "h05": [[1, None], [2, 900.0], [4, None]],
            "h06": [[4, None]],
            "h09": [[2, None]],
            "h13": [["Card", 700], ["Cash", 300]],
            "h15": [[2, 200.0]],
            "h19": [[2, 25]],
            "h22": [],
        }
        for cid, rows in expected.items():
            with self.subTest(cid=cid):
                self.assertEqual(case_gold(self.path, self.cases[cid]), rows)

    def test_empty_rows_for_the_wrong_scope_are_not_an_exact_match(self):
        def analyze(path, question, trace):
            return {
                "intent": "orders",
                "parameters": {"q": 3, "r": "North"},
                "rows": [],
                "sql": "SELECT 1 WHERE 0",
                "attempts": [],
            }

        case = self.cases["h22"]
        self.assertFalse(
            evaluate_case(self.path, case, analyze, PlanRejected)["correct"]
        )

    def test_invalid_model_output_and_server_errors_do_not_count_as_abstentions(self):
        invalid = PlanRejected("Model returned invalid output.")
        invalid.plan_attempts = [{"raw": "{}", "error": "Missing fields."}]
        clarify = PlanRejected("Choose one supported metric.")
        clarify.plan_attempts = [{"intent": "clarify"}]
        for error, status, correct in [
            (invalid, "error", False),
            (TimeoutError("Backend deadline"), "error", False),
            (clarify, "abstained", True),
        ]:
            with (
                self.subTest(error=error),
                patch("typed_planner.model_analysis") as model,
            ):
                model.return_value.side_effect = error
                analyze, abstention = candidate_runner("http://127.0.0.1", "mock")
                result = evaluate_case(
                    self.path, self.cases["a06"], analyze, abstention
                )
                self.assertEqual(
                    (result["status"], result["correct"]), (status, correct)
                )
