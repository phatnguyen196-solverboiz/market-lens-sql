"""Local browser interface and single-question CLI for Market Lens."""

import argparse
import json
import os
import re
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from analysis_engine import analyze
from store import initialize
from typed_planner import model_analysis

EXAMPLES = [
    (
        "Compare Q2 repeat-customer rates by coupon use in the South",
        "So sánh tỷ lệ khách quay lại theo nhóm mã giảm giá quý 2 ở miền Nam?",
    ),
    (
        "Q3 revenue by category",
        "Doanh thu theo danh mục quý 3?",
    ),
    (
        "Quarter-over-quarter revenue growth",
        "Tăng trưởng doanh thu theo quý?",
    ),
    (
        "Q1 order count",
        "Số đơn quý 1?",
    ),
]
PAGE = Path(__file__).with_name("page.html").read_text(encoding="utf-8")


def display(answer):
    headers = "".join("<th>" + escape(c) + "</th>" for c in answer["columns"])
    rows = "".join(
        "<tr>"
        + "".join(
            "<td>" + escape(str(v) if v is not None else "—") + "</td>" for v in r
        )
        + "</tr>"
        for r in answer["rows"]
    )
    values = [abs(r[-1]) for r in answer["rows"] if isinstance(r[-1], (int, float))]
    maximum = max([1, *values])
    bars = []
    for r in answer["rows"]:
        val = r[-1]
        if isinstance(val, (int, float)):
            label = " · ".join(map(str, r[:-1]))
            bars.append(
                f'<li><span>{escape(label)}</span><meter min="0" max="{maximum}" value="{abs(val)}"></meter><strong>{val:,}</strong></li>'
            )
    return (
        '<h2>Results</h2><ul class="bars">'
        + "".join(bars)
        + "</ul><table><thead><tr>"
        + headers
        + "</tr></thead><tbody>"
        + rows
        + "</tbody></table><details><summary>SQL and linked tables</summary><p>"
        + escape(", ".join(answer["tables"]))
        + "</p><pre>"
        + escape(answer["sql"])
        + "</pre></details>"
    )


def create_server(path, analyzer, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path != "/":
                self.send_error(404)
                return
            question = parse_qs(parts.query).get("q", [""])[0]
            result = ""
            if question:
                try:
                    if len(question) > 500:
                        raise ValueError("Question exceeds 500 characters.")
                    result = display((analyzer or analyze)(path, question))
                except Exception as exc:
                    result = '<p role="alert">' + escape(str(exc)) + "</p>"
            examples = "".join(
                '<a href="/?' + urlencode({"q": question}) + '">' + escape(label) + "</a>"
                for label, question in EXAMPLES
            )
            fields = dict(
                examples=examples, question=escape(question, quote=True), result=result
            )
            body = re.sub(
                r"\{\{(examples|question|result)\}\}", lambda m: fields[m[1]], PAGE
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(path, analyzer, port):
    with create_server(path, analyzer, port) as server:
        print(f"Open http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="retail.sqlite")
    parser.add_argument("--port", type=int, default=8776)
    parser.add_argument("--ask")
    parser.add_argument("--model", help="Optional installed Ollama model")
    args = parser.parse_args()
    initialize(args.db)
    analyzer = (
        model_analysis(os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"), args.model)
        if args.model
        else analyze
    )
    if args.ask:
        print(json.dumps(analyzer(args.db, args.ask), ensure_ascii=False, indent=2))
    else:
        serve(args.db, analyzer, args.port)
