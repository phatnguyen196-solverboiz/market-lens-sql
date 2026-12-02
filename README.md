# Market Lens SQL

Ask Vietnamese questions about a fictional retailer and inspect the exact SQL, chart, table and linked schema behind the answer. The seeded SQLite ledger covers 800 orders, 120 customers, four quarters and ten related tables.

![Returning customers by coupon use for one quarter](preview.png)

## Try it

Run `python app.py` with Python 3.11+ and open [the local workbench](http://127.0.0.1:8776). The application creates the fictional database on the first run. No API key or Python packages are required for the default path.

```sh
python app.py --ask "So sánh tỷ lệ khách quay lại theo nhóm mã giảm giá quý 2 ở miền Nam?"
python -m unittest -v
python benchmark.py
```

Click a suggestion or enter a question about order counts, distinct buyers, units, refunds, average order value, revenue by payment method, channel or category, quarter-over-quarter growth, or repeat buyers by coupon use. Add a quarter or region. The default planner maps these ten intents to parameterized SQL. Its supported vocabulary is visible in [the planner](analysis_engine.py).

## How the figures are calculated

Only paid orders enter the metrics. The returning-customer calculation first numbers each customer's paid purchases in chronological order, then filters the requested quarter. Within each coupon group the numerator counts distinct buyers with a repeat purchase and the denominator counts distinct buyers. A buyer can qualify for both coupon groups. Average order value combines split payments before calculating the per-order average. Growth uses the immediately preceding calendar quarter even when displaying only one quarter. It displays a null rate when the prior quarter is absent or its revenue is zero. Monetary amounts are displayed in whole VND, with two decimal places available for derived averages.

## Optional local language model

With Ollama running and a text-to-SQL-capable model already installed, run `python app.py --model YOUR_MODEL`. Set `OLLAMA_URL` to change the local service address. The model receives the question, selected table definitions and bound filter parameters. On a SQLite execution error, the planner can make one corrective request with the failed statement and error. The browser exposes the final SQL. The executor opens SQLite in read-only mode, restricts accessible tables and functions, limits queries by elapsed time and caps displayed results at 200 rows. Syntactically valid SQL still needs a semantic check.

## Evaluation

A separate CPU run used a real Qwen2.5-Coder 1.5B model via Ollama on three questions. It matched the Python oracle on the regional order count. Its channel query still referenced a missing column after repair, and its growth query returned different rows from the oracle. Ordered-row accuracy was **1/3**. [Live model outputs](model-results.json) · [Run log](https://github.com/phatnguyen196-solverboiz/market-lens-sql/actions/runs/46882216742)

The [100-case report](benchmark.json) records expected and actual ordered rows on five time scopes and two regional scopes. Its 50 easy, 30 medium and 20 hard cases exercise ten metric families. A separate Python oracle aggregates raw rows and counts customer sets independently of the SQL planner. The score describes template coverage over one synthetic dataset. A small hand-written ledger tests duplicate buyers, cancelled orders, split payments and missing quarters against fixed expected values. Other regression tests verify the model's repair payload, read-only enforcement, query limits and literal question rendering over HTTP.
