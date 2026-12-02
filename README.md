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

The sample command asks: “Compare the Q2 repeat-customer rate by coupon use in the South.” The command uses Vietnamese because that is the workbench’s input language.

Click an English-labeled suggestion to run its Vietnamese query, or enter a question in Vietnamese about order counts, distinct buyers, units, refunds, average order value, revenue by payment method, channel or category, quarter-over-quarter growth, or repeat buyers by coupon use. Add a quarter or region. The default planner maps these ten intents to parameterized SQL. Its supported vocabulary is visible in [the planner](analysis_engine.py).

## How the figures are calculated

Only paid orders enter the metrics. The returning-customer calculation first numbers each customer's paid purchases in chronological order, then filters the requested quarter. Within each coupon group the numerator counts distinct buyers with a repeat purchase and the denominator counts distinct buyers. A buyer can qualify for both coupon groups. Average order value combines split payments before calculating the per-order average. Growth uses the immediately preceding calendar quarter even when displaying only one quarter. It displays a null rate when the prior quarter is absent or its revenue is zero. Monetary amounts are displayed in whole VND, with two decimal places available for derived averages.

## Optional Qwen planner

With Ollama running, try:

```sh
ollama pull qwen2.5-coder:1.5b
python app.py --model qwen2.5-coder:1.5b
```

Set `OLLAMA_URL` to change the local service address. The planner uses a domain vocabulary to identify likely metrics and rejects recognized unsupported groupings. Qwen receives a constrained JSON schema. An unambiguous vocabulary match constrains the metric to one choice. Where the vocabulary matches several metrics or gives no evidence, Qwen chooses from the applicable options or asks for clarification. Explicit quarter and region filters stay fixed across model calls. One retry handles a malformed or incompatible plan. A valid metric compiles to parameterized SQL with the appropriate joins, grouping and window functions. The browser exposes the SQL and linked tables. SQLite opens in read-only mode with table and function restrictions, a time limit and a 200-row cap.

The planner supports one metric, one region or all regions, and one quarter or all quarters in the sample year. The recognized quarter forms include Arabic and Roman numerals, such as `quý 2` and `quý II`. A question can still be assigned to the wrong metric, so check the returned measure and axes.

## Evaluation

The initial free-form SQL pipeline scored **1/3** with Qwen2.5-Coder 1.5B. The channel query joined `customers` as `T2`, tried to group by a nonexistent `T2.name` and repeated that query after SQLite reported the missing column. The correct grouping uses `channels.name` through `orders.channel_id`. The growth query returned `SUM(payments.amount)` by quarter. It executed successfully and produced revenue totals where the expected metric was the percentage change from the preceding calendar quarter. Those cases motivated the move to a typed metric plan and a shared SQL compiler. [Initial model outputs](model-results.json)

The [hard benchmark](hard_questions.json) contains the original three questions, 23 additional answerable questions and six questions that should be declined. A [separate 12-question set](holdout_questions.json) uses independently written questions with both answerable and out-of-scope requests. The suites cover distinct customer cohorts, missing quarters, split payments and multi-table joins on the seeded ledger and a [small hand-authored ledger](hard_ledger.sql). Both pipelines use the same model weights. A supported question scores only when the metric, scope and ordered rows all match independently computed Python expectations. A refusal scores only on an out-of-scope case. The benchmark records SQL, plan attempts and latency for inspection.

| Suite | Legacy prompt-to-SQL | Constrained Qwen pipeline |
| --- | ---: | ---: |
| Original three, replayed on the same run | 0/3 | 3/3 |
| Additional hard queries | 1/23 | 23/23 |
| Out-of-scope questions in the hard suite | 5/6 | 5/6 |
| Independently written follow-up queries | 0/10 | 6/10 |
| Out-of-scope questions in the follow-up suite | 2/2 | 2/2 |

The run used Qwen2.5-Coder 1.5B with Ollama 0.12.11 on CPU. The older 1/3 smoke run remains available above. In the paired run, legacy SQL also missed the previously correct order-count question. The compiler owns the SQL in the constrained pipeline. The 26 answerable questions in the main suite had a single grounded metric. The follow-up set still exposed mistakes in free metric selection, including two questions that mapped incorrectly to order count. The pipeline also returned order count for a request for order count and average order value that should have been declined. The evaluation covers a fictional fixed retail catalog. [Main results and SQL traces](hard-model-results.json) · [Follow-up results](holdout-model-results.json) · [Run log](https://github.com/phatnguyen196-solverboiz/market-lens-sql/actions/runs/46892658540)

```sh
python benchmark_hard.py --out hard-model-results.json
python benchmark_hard.py --fixture holdout_questions.json --out holdout-model-results.json
```

The [100-case report](benchmark.json) records expected and actual ordered rows on five time scopes and two regional scopes. Its 50 easy, 30 medium and 20 hard cases exercise ten metric families. A separate Python oracle aggregates raw rows and counts customer sets independently of the SQL planner. The score describes template coverage over one synthetic dataset. A small hand-written ledger tests duplicate buyers, cancelled orders, split payments and missing quarters against fixed expected values. Other regression tests verify the model's repair payload, read-only enforcement, query limits and literal question rendering over HTTP.
