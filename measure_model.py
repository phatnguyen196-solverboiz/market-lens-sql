"""Record a separate live-model sample and compare every executed query with the Python oracle."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen
from analysis_engine import analyze, link, local_model
from benchmark import oracle
from store import initialize

MODEL = "qwen2.5-coder:1.5b"
URL = "http://127.0.0.1:11434"
QUESTIONS = [
    "Số đơn đã thanh toán quý 2 ở miền Nam?",
    "Doanh thu từng kênh bán quý 1?",
    "Tăng trưởng doanh thu theo quý?",
]
if __name__ == "__main__":
    cases = []
    with urlopen(URL + "/api/tags") as response:
        digest = next(
            r["digest"] for r in json.load(response)["models"] if r["name"] == MODEL
        )
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "ledger.sqlite"
        initialize(path)
        for question in QUESTIONS:
            start = time.perf_counter()
            intent, params, _ = link(question)
            with closing(sqlite3.connect(path)) as db:
                expected = oracle(db, intent, params["q"], params["r"])
            row = {"question": question, "expected": expected}
            try:
                result = analyze(path, question, local_model(URL, MODEL))
                row.update(
                    sql=result["sql"],
                    attempts=result["attempts"],
                    actual=result["rows"],
                    correct=result["rows"] == expected,
                )
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
                row.update(error=str(exc), correct=False)
            row["seconds"] = round(time.perf_counter() - start, 2)
            cases.append(row)
    report = {
        "model": MODEL,
        "digest": digest,
        "cases": cases,
        "exact": sum(c["correct"] for c in cases),
    }
    Path(sys.argv[1]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
