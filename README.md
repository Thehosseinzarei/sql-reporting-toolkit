# SQL Reporting Toolkit

A small, working analytics toolkit in **Python + SQLite**: it generates a
realistic two-year sales dataset, then answers eight common business
questions with hand-written SQL — CTEs, window functions, cohort analysis —
and exports the results to CSV and Excel.

Built by **Hossein** — big data / Python automation / SQL reporting,
MSc Computer Science student in Finland, with a background in financial
data. Portfolio: <https://thehosseinzarei.github.io/>

## What it does

1. `generate_data.py` builds a reproducible sample database
   (`data/sales.db`, plus CSV copies) with a seeded RNG: customers,
   products, and orders with growth, Q4 seasonality, repeat buyers,
   segment-based quantities/discounts, and a small share of cancelled and
   refunded orders.
2. `reports.py` holds the report library: each report is a named SQL
   string with a documented business question and technique, plus a thin
   pandas wrapper (`run_report`, `run_all`).
3. `cli.py` lists reports, runs one or all of them, prints tables, and
   exports CSV files and/or a single Excel workbook (one sheet per report).

All reports count only `status = 'completed'` orders, so every revenue
figure reconciles across reports.

## Quick start

```bash
pip install -r requirements.txt

python generate_data.py                 # create data/sales.db (+ CSVs)
python cli.py list                      # see the 8 reports
python cli.py run monthly_revenue       # run one report
python cli.py run --all                 # run everything
python cli.py run --all --export both   # + CSVs and output/sales_reports.xlsx
```

Options: `generate_data.py --seed 7 --customers 2500 --orders 6000`,
`cli.py --db path/to.db run cohort_retention --export csv`.

Use it as a library:

```python
from reports import connect, run_report, run_all

df = run_report(connect(), "cohort_retention")
all_reports = run_all(connect())        # dict[str, pandas.DataFrame]
```

## Schema

| Table | Columns |
|---|---|
| `customers` | `customer_id` PK, `name`, `email`, `region` (North/South/East/West/Central), `segment` (Consumer / Small Business / Enterprise), `signup_date` |
| `products` | `product_id` PK, `name`, `category` (6 categories), `unit_price`, `unit_cost` |
| `orders` | `order_id` PK, `customer_id` FK, `product_id` FK, `order_date`, `quantity`, `unit_price` (at time of sale), `discount_pct`, `revenue` (= quantity × unit_price × (1 − discount_pct)), `status` (completed/cancelled/refunded), `channel` |

Indexes on `orders(order_date)`, `orders(customer_id)`,
`orders(product_id)`, and `orders(status)`.

## The reports

| Report | Question it answers | SQL technique |
|---|---|---|
| `monthly_revenue` | Revenue, orders, active customers, and average order value per month? | `GROUP BY strftime('%Y-%m', ...)`, `COUNT(DISTINCT ...)` |
| `rolling_3m_avg_revenue` | What is the smoothed revenue trend? | Recursive calendar CTE (empty months = €0) + `AVG() OVER (ROWS BETWEEN 2 PRECEDING ...)` |
| `yoy_growth` | How does each month compare with the same month last year? | Recursive calendar CTE + `LAG(revenue, 12) OVER (ORDER BY month)`, so a missing month cannot shift the comparison |
| `cohort_retention` | Of customers who first bought in month X, how many bought again 1, 2, 3 … months later? | CTEs: first purchase per customer, month-offset arithmetic, retention = active / cohort size |
| `top_customers` | Who are the 20 most valuable customers, and what share of revenue are they? | CTE + `RANK() OVER (...)`, share via `SUM() OVER ()` |
| `revenue_by_category` | Which categories drive revenue and gross margin? | JOIN `products`, margin from `unit_cost`, share via `SUM(SUM(...)) OVER ()` |
| `revenue_by_region` | How does revenue split by region × segment? | JOIN `customers`, two-dimensional `GROUP BY` |
| `repeat_purchase_rate` | What share of customers buy more than once, by segment? | CTE of orders per customer + conditional aggregation, `UNION ALL` total row |

## Verified run (seed 42, defaults)

Generated and run end-to-end; numbers below are from that actual run.

- **2,500 customers, 33 products, 6,000 orders**
  (5,662 completed, 231 cancelled, 107 refunded)
- **Date range:** 2024-01-01 … 2025-12-31 (24 months)
- **Completed revenue:** **€1,136,598.87**
- **Reconciliation:** monthly revenue, revenue by category, and revenue by
  region each sum to exactly €1,136,598.87
- Monthly revenue grows from **€27,149.82 (2024-01)** to
  **€93,591.59 (2025-12)**; the 3-month rolling average ends at
  **€84,184.22**
- **Year-on-year growth** in 2025 averages **+57.2%** across the 12 months
  (e.g. 2025-12: €93,591.59 vs €64,931.34, +44.1%)
- **Top category:** Electronics — €391,436.39 (34.4% of revenue, 38.0%
  gross margin); highest margin is Home & Kitchen at 41.6%
- **Repeat purchase rate:** 73.5% overall (1,396 of 1,900 customers who
  bought; 2.98 orders per customer)
- **Top 20 customers** together account for 5.25% of revenue; the top
  customer spent €4,101.57 over 8 orders
- **Cohort example:** the 2024-01 cohort (118 customers) shows 11.9%
  active again after 1 month, 7.6% after 6 months, 14.4% after 12 months
  (month 0 is 100% by construction — verified for every cohort)
- All 8 reports return non-empty results (24 / 24 / 24 / 233 / 20 / 6 / 15 /
  4 rows), and the Excel export contains all 8 sheets, each non-empty

Example output (`monthly_revenue`, first and last rows; full files in
`output/`):

```text
   month  orders  active_customers  revenue_eur  avg_order_value_eur
 2024-01     126               118     27149.82               215.47
 2024-02     138               128     26127.85               189.33
 2024-03     138               131     28642.89               207.56
     ...
 2025-11     428               387     88647.78               207.12
 2025-12     471               418     93591.59               198.71
```

## Project layout

```text
sql-reporting-toolkit/
├── generate_data.py   # seeded dataset generator -> data/sales.db + CSVs
├── reports.py         # 8 named SQL reports + pandas wrappers
├── cli.py             # list / run / export (CSV, Excel) command line
├── data/              # generated CSVs (sales.db is git-ignored, rebuild it)
├── output/            # example exports (monthly_revenue.csv,
│                      #   revenue_by_category.csv committed; rest generated)
├── requirements.txt   # pandas, openpyxl
└── LICENSE            # MIT
```

## Tests

```bash
python -m unittest discover -s tests
```

Runs all eight reports against a small synthetic database and checks
that only completed orders count, that revenue reconciles across the
monthly / category / region reports, that the repeat-purchase and
top-customer figures are exact, and that a month with no completed
orders counts as €0 in the rolling average and cannot shift the
year-on-year comparison to the wrong month.

## Tech stack

Python 3 · SQLite (CTEs, window functions) · pandas · openpyxl · argparse

## Author

Hossein — portfolio: <https://thehosseinzarei.github.io/>

## License

MIT — see [LICENSE](LICENSE).
