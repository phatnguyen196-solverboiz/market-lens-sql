"""Evaluate paired model routes against hand-labeled Vietnamese questions and Python rows."""

import argparse
import hashlib
import json
import math
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from analysis_engine import CATALOG, analyze, link, local_model
from benchmark import oracle
from store import SCHEMA, initialize

ROOT = Path(__file__).resolve().parent
MODEL = "qwen2.5-coder:1.5b"
URL = "http://127.0.0.1:11434"


def load_cases(path=ROOT / "hard_questions.json"):
    cases = json.loads(path.read_text(encoding="utf-8"))
    for field in ("id", "question"):
        values = [case[field] for case in cases]
        if len(set(values)) != len(values):
            raise ValueError(f"Duplicate benchmark {field}")
    for case in cases:
        if case["ledger"] not in {"edge", "seeded"}:
            raise ValueError(f"Unexpected ledger in {case['id']}")
        plan = case["expected"]
        if plan is not None and (
            plan["intent"] not in CATALOG
            or type(plan["q"]) is not int
            or plan["q"] not in range(5)
            or plan["r"] not in {"", "North", "South", "Central"}
        ):
            raise ValueError(f"Invalid expected plan in {case['id']}")
        if (plan is None) != (case["category"] == "abstention"):
            raise ValueError(f"Abstentions require an explicit label in {case['id']}")
    return cases


def edge_ledger(path):
    with closing(sqlite3.connect(path)) as db, db:
        for table, fields in SCHEMA.items():
            db.execute(f"CREATE TABLE {table} ({fields})")
        db.executescript((ROOT / "hard_ledger.sql").read_text(encoding="utf-8"))


def case_gold(path, case):
    expected = case["expected"]
    if expected is None:
        return None
    with closing(sqlite3.connect(path)) as db:
        return oracle(db, expected["intent"], expected["q"], expected["r"])


class LegacyAbstention(ValueError):
    pass


def legacy_runner(url, model):
    request = local_model(url, model)

    def run(path, question, trace):
        try:
            link(question)
        except ValueError as error:
            raise LegacyAbstention(str(error)) from error

        def generate(question, intent, allowed, params, previous, error):
            attempt = {"previous": previous, "sqlite_error": error}
            trace.append(attempt)
            sql = request(question, intent, allowed, params, previous, error)
            attempt["sql"] = sql
            return sql

        return analyze(path, question, generate)

    return run, LegacyAbstention


def candidate_runner(url, model):
    from typed_planner import PlanRejected, model_analysis

    request = model_analysis(url, model)

    def run(path, question, trace):
        try:
            return request(path, question)
        except PlanRejected as error:
            trace.extend(getattr(error, "plan_attempts", ()))
            if trace and trace[-1].get("intent") != "clarify":
                raise ValueError(str(error)) from error
            raise

    return run, PlanRejected


def evaluate_case(path, case, runner, abstention):
    expected = case["expected"]
    wanted_rows = case_gold(path, case)
    result = {"id": case["id"], "status": "error", "correct": False}
    attempts = []
    start = time.perf_counter()
    try:
        reply = runner(path, case["question"], attempts)
    except abstention as error:
        result.update(status="abstained", correct=expected is None, reason=str(error))
        if attempts:
            result.update(trace=attempts, model_calls=len(attempts))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        result.update(reason=f"{type(error).__name__}: {error}")
        if attempts:
            result.update(trace=attempts, model_calls=len(attempts))
    else:
        plan = {"intent": reply["intent"], **reply["parameters"]}
        actual = reply["rows"]
        result.update(
            status="answered",
            plan=plan,
            rows=actual,
            sql=reply["sql"],
            sql_attempts=reply["attempts"],
            correct=expected == plan and wanted_rows == actual,
        )
        if attempts:
            result.update(trace=attempts, model_calls=len(attempts))
        for key in ("plan_attempts", "model_calls"):
            if key in reply:
                result[key] = reply[key]
    result["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
    return result


def counts(records):
    elapsed = sorted(r["elapsed_ms"] for r in records)
    supported = [r for r in records if r["category"] != "abstention"]
    return {
        "correct": sum(r["correct"] for r in records),
        "total": len(records),
        "query_accuracy": {
            "correct": sum(r["correct"] for r in supported),
            "total": len(supported),
        },
        "answered": sum(r["status"] == "answered" for r in records),
        "abstained": sum(r["status"] == "abstained" for r in records),
        "errors": sum(r["status"] == "error" for r in records),
        "median_ms": round(median(elapsed), 2),
        "p95_ms": elapsed[math.ceil(0.95 * len(elapsed)) - 1],
    }


def summarize(cases, modes):
    summary = {}
    for mode in modes:
        groups = defaultdict(list)
        for case in cases:
            record = dict(case["runs"][mode], category=case["category"])
            groups[case["category"]].append(record)
            if case["category"] != "regression":
                groups["hard_total"].append(record)
        summary[mode] = {name: counts(rows) for name, rows in groups.items()}
    return summary


def measure(cases, modes, url, model):
    with urlopen(url.rstrip("/") + "/api/tags", timeout=30) as response:
        digest = next(
            r["digest"] for r in json.load(response)["models"] if r["name"] == model
        )
    runners = {
        mode: (legacy_runner if mode == "legacy" else candidate_runner)(url, model)
        for mode in modes
    }
    outcomes = []
    with TemporaryDirectory() as tmp:
        paths = {name: Path(tmp) / f"{name}.sqlite" for name in ("seeded", "edge")}
        initialize(paths["seeded"])
        edge_ledger(paths["edge"])
        for case in cases:
            path = paths[case["ledger"]]
            row = dict(case, expected_rows=case_gold(path, case), runs={})
            for mode, (runner, abstention) in runners.items():
                result = evaluate_case(path, case, runner, abstention)
                row["runs"][mode] = result
                mark = "correct" if result["correct"] else "wrong"
                print(
                    f"{case['id']} {mode}: {result['status']} ({mark}, {result['elapsed_ms']:.0f} ms)",
                    flush=True,
                )
            outcomes.append(row)
    return {
        "model": model,
        "digest": digest,
        "modes": modes,
        "fixture_sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("hard_questions.json", "hard_ledger.sql")
        },
        "scoring": (
            "Supported cases require the hand-labeled metric, quarter and region and "
            "exact ordered rows from a Python aggregation oracle. Unsupported cases "
            "require an explicit domain abstention. Network and execution errors count "
            "as failures. hard_total excludes the original three regression questions."
        ),
        "summary": summarize(outcomes, modes),
        "cases": outcomes,
    }


def merge_reports(paths, cases):
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    first = reports[0]
    metadata = ("model", "digest", "modes", "scoring", "fixture_sha256")
    if any(any(report[key] != first[key] for key in metadata) for report in reports):
        raise ValueError("Incompatible model or scoring metadata in shards")
    combined = {}
    for report in reports:
        for case in report["cases"]:
            case_id = case["id"]
            if case_id in combined:
                raise ValueError(f"Duplicate case in benchmark shards: {case_id}")
            combined[case_id] = case
    if set(combined) != {case["id"] for case in cases}:
        raise ValueError("Benchmark shards do not contain the full fixture")
    outcomes = [combined[case["id"]] for case in cases]
    return {
        **{key: first[key] for key in metadata},
        "summary": summarize(outcomes, first["modes"]),
        "cases": outcomes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=["legacy", "candidate", "both"], default="both"
    )
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--url", default=URL)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=ROOT / "hard_questions.json")
    parser.add_argument("--ids", nargs="+", help="Run only the specified case IDs")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument(
        "--merge", nargs="+", type=Path, help="Combine benchmark shards"
    )
    args = parser.parse_args()
    cases = load_cases(args.fixture)
    if args.merge:
        report = merge_reports(args.merge, cases)
    else:
        if not 0 <= args.shard < args.shards:
            parser.error("shard index must fall within the shard count")
        selected = set(args.ids or (case["id"] for case in cases))
        unknown = selected - {case["id"] for case in cases}
        if unknown:
            parser.error(f"unknown case IDs: {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case["id"] in selected][
            args.shard :: args.shards
        ]
        if not cases:
            parser.error("no cases selected")
        modes = ["legacy", "candidate"] if args.mode == "both" else [args.mode]
        report = measure(cases, modes, args.url, args.model)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
