"""
SQL reporting library for the sample sales database.

Every report is a named SQL string (CTEs and window functions where they
earn their keep) plus a thin pandas wrapper. All reports count only
``status = 'completed'`` orders, so revenue figures reconcile across reports.

    from reports import connect, run_report, run_all, REPORTS
    df = run_report(connect(), "monthly_revenue")
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "data" / "sales.db"


# --------------------------------------------------------------------------
# Report definitions: name -> (question it answers, SQL)
# --------------------------------------------------------------------------
REPORTS: dict[str, dict[str, str]] = {
    "monthly_revenue": {
        "description": "How much revenue, how many orders and customers per month?",
        "technique": "GROUP BY on strftime month bucket; COUNT(DISTINCT ...)",
        "sql": """
            SELECT
                strftime('%Y-%m', order_date)        AS month,
                COUNT(*)                             AS orders,
                COUNT(DISTINCT customer_id)          AS active_customers,
                ROUND(SUM(revenue), 2)               AS revenue_eur,
                ROUND(AVG(revenue), 2)               AS avg_order_value_eur
            FROM orders
            WHERE status = 'completed'
            GROUP BY month
            ORDER BY month
        """,
    },
    "rolling_3m_avg_revenue": {
        "description": "What is the smoothed revenue trend (3-month rolling average)?",
        "technique": "Recursive calendar CTE fills months with no completed "
                     "orders (revenue 0) so the window is 3 calendar months, "
                     "not 3 rows; AVG() OVER (ROWS BETWEEN 2 PRECEDING ...)",
        "sql": """
            WITH RECURSIVE monthly AS (
                SELECT strftime('%Y-%m', order_date) AS month,
                       SUM(revenue)                  AS revenue
                FROM orders
                WHERE status = 'completed'
                GROUP BY month
            ),
            bounds AS (
                SELECT MIN(month) AS first_month, MAX(month) AS last_month
                FROM monthly
            ),
            calendar(month) AS (
                SELECT first_month FROM bounds WHERE first_month IS NOT NULL
                UNION ALL
                SELECT strftime('%Y-%m', calendar.month || '-01', '+1 month')
                FROM calendar, bounds
                WHERE calendar.month < bounds.last_month
            ),
            filled AS (
                SELECT calendar.month AS month,
                       COALESCE(monthly.revenue, 0) AS revenue
                FROM calendar
                LEFT JOIN monthly ON monthly.month = calendar.month
            )
            SELECT
                month,
                ROUND(revenue, 2) AS revenue_eur,
                ROUND(AVG(revenue) OVER (
                    ORDER BY month
                    ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
                ), 2) AS rolling_3m_avg_eur
            FROM filled
            ORDER BY month
        """,
    },
    "yoy_growth": {
        "description": "How does each month compare with the same month last year?",
        "technique": "Recursive calendar CTE fills missing months first, so "
                     "LAG(revenue, 12) really is the same month last year "
                     "even when some month had no completed orders",
        "sql": """
            WITH RECURSIVE monthly AS (
                SELECT strftime('%Y-%m', order_date) AS month,
                       SUM(revenue)                  AS revenue
                FROM orders
                WHERE status = 'completed'
                GROUP BY month
            ),
            bounds AS (
                SELECT MIN(month) AS first_month, MAX(month) AS last_month
                FROM monthly
            ),
            calendar(month) AS (
                SELECT first_month FROM bounds WHERE first_month IS NOT NULL
                UNION ALL
                SELECT strftime('%Y-%m', calendar.month || '-01', '+1 month')
                FROM calendar, bounds
                WHERE calendar.month < bounds.last_month
            ),
            filled AS (
                SELECT calendar.month AS month,
                       COALESCE(monthly.revenue, 0) AS revenue
                FROM calendar
                LEFT JOIN monthly ON monthly.month = calendar.month
            ),
            with_lag AS (
                SELECT month, revenue,
                       LAG(revenue, 12) OVER (ORDER BY month) AS revenue_prev_year
                FROM filled
            )
            SELECT
                month,
                ROUND(revenue, 2)           AS revenue_eur,
                ROUND(revenue_prev_year, 2) AS revenue_same_month_prev_year_eur,
                CASE WHEN revenue_prev_year IS NULL OR revenue_prev_year = 0
                          THEN NULL
                     ELSE ROUND(100.0 * (revenue - revenue_prev_year)
                                / revenue_prev_year, 1)
                END AS yoy_growth_pct
            FROM with_lag
            ORDER BY month
        """,
    },
    "cohort_retention": {
        "description": "Of customers who first bought in month X, how many bought "
                       "again 1, 2, 3 ... months later?",
        "technique": "CTEs: first purchase per customer, month-offset arithmetic, "
                     "retention = active / cohort size",
        "sql": """
            WITH first_purchase AS (
                SELECT customer_id,
                       MIN(strftime('%Y-%m', order_date)) AS cohort_month
                FROM orders
                WHERE status = 'completed'
                GROUP BY customer_id
            ),
            activity AS (
                SELECT DISTINCT
                    fp.cohort_month,
                    o.customer_id,
                    -- whole months between cohort month and this order month
                    (CAST(strftime('%Y', o.order_date) AS INTEGER)
                     - CAST(substr(fp.cohort_month, 1, 4) AS INTEGER)) * 12
                    + (CAST(strftime('%m', o.order_date) AS INTEGER)
                       - CAST(substr(fp.cohort_month, 6, 2) AS INTEGER))
                        AS months_since_first
                FROM orders o
                JOIN first_purchase fp ON fp.customer_id = o.customer_id
                WHERE o.status = 'completed'
            ),
            cohort_size AS (
                SELECT cohort_month, COUNT(*) AS customers
                FROM first_purchase
                GROUP BY cohort_month
            )
            SELECT
                a.cohort_month,
                cs.customers AS cohort_customers,
                a.months_since_first,
                COUNT(DISTINCT a.customer_id) AS active_customers,
                ROUND(100.0 * COUNT(DISTINCT a.customer_id) / cs.customers, 1)
                    AS retention_pct
            FROM activity a
            JOIN cohort_size cs ON cs.cohort_month = a.cohort_month
            WHERE a.months_since_first BETWEEN 0 AND 12
            GROUP BY a.cohort_month, cs.customers, a.months_since_first
            ORDER BY a.cohort_month, a.months_since_first
        """,
    },
    "top_customers": {
        "description": "Who are the 20 most valuable customers, and what share "
                       "of total revenue do they represent?",
        "technique": "CTE + SUM() OVER () for share of total, RANK() window function",
        "sql": """
            WITH per_customer AS (
                SELECT
                    c.customer_id,
                    c.name,
                    c.region,
                    c.segment,
                    COUNT(*)               AS orders,
                    ROUND(SUM(o.revenue), 2) AS total_revenue_eur,
                    MIN(o.order_date)      AS first_order,
                    MAX(o.order_date)      AS last_order
                FROM orders o
                JOIN customers c ON c.customer_id = o.customer_id
                WHERE o.status = 'completed'
                GROUP BY c.customer_id, c.name, c.region, c.segment
            )
            SELECT
                RANK() OVER (ORDER BY total_revenue_eur DESC) AS revenue_rank,
                customer_id, name, region, segment, orders,
                total_revenue_eur,
                ROUND(100.0 * total_revenue_eur
                      / SUM(total_revenue_eur) OVER (), 2) AS pct_of_total_revenue,
                first_order, last_order
            FROM per_customer
            ORDER BY total_revenue_eur DESC
            LIMIT 20
        """,
    },
    "revenue_by_category": {
        "description": "Which product categories drive revenue and margin?",
        "technique": "JOIN products, gross margin from unit_cost, share via SUM() OVER ()",
        "sql": """
            SELECT
                p.category,
                COUNT(*)                          AS orders,
                SUM(o.quantity)                   AS units_sold,
                ROUND(SUM(o.revenue), 2)          AS revenue_eur,
                ROUND(100.0 * SUM(o.revenue)
                      / SUM(SUM(o.revenue)) OVER (), 1) AS pct_of_revenue,
                ROUND(SUM(o.revenue - o.quantity * p.unit_cost), 2)
                                                  AS gross_profit_eur,
                ROUND(100.0 * SUM(o.revenue - o.quantity * p.unit_cost)
                      / SUM(o.revenue), 1)        AS gross_margin_pct
            FROM orders o
            JOIN products p ON p.product_id = o.product_id
            WHERE o.status = 'completed'
            GROUP BY p.category
            ORDER BY revenue_eur DESC
        """,
    },
    "revenue_by_region": {
        "description": "How does revenue split across regions and customer segments?",
        "technique": "JOIN customers, two-dimensional GROUP BY, share via SUM() OVER ()",
        "sql": """
            SELECT
                c.region,
                c.segment,
                COUNT(DISTINCT c.customer_id)     AS customers,
                COUNT(*)                          AS orders,
                ROUND(SUM(o.revenue), 2)          AS revenue_eur,
                ROUND(100.0 * SUM(o.revenue)
                      / SUM(SUM(o.revenue)) OVER (), 1) AS pct_of_revenue,
                ROUND(AVG(o.revenue), 2)          AS avg_order_value_eur
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            WHERE o.status = 'completed'
            GROUP BY c.region, c.segment
            ORDER BY revenue_eur DESC
        """,
    },
    "repeat_purchase_rate": {
        "description": "What share of customers buy more than once, by segment?",
        "technique": "CTE counting orders per customer, conditional aggregation",
        "sql": """
            WITH per_customer AS (
                SELECT c.customer_id, c.segment, COUNT(*) AS orders
                FROM orders o
                JOIN customers c ON c.customer_id = o.customer_id
                WHERE o.status = 'completed'
                GROUP BY c.customer_id, c.segment
            )
            SELECT
                segment,
                COUNT(*) AS customers_who_bought,
                SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END)
                    AS repeat_customers,
                ROUND(100.0 * SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END)
                      / COUNT(*), 1) AS repeat_purchase_rate_pct,
                ROUND(AVG(orders), 2) AS avg_orders_per_customer
            FROM per_customer
            GROUP BY segment

            UNION ALL

            SELECT
                'ALL SEGMENTS',
                COUNT(*),
                SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END),
                ROUND(100.0 * SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END)
                      / COUNT(*), 1),
                ROUND(AVG(orders), 2)
            FROM per_customer
            ORDER BY repeat_purchase_rate_pct DESC
        """,
    },
}


def connect(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(
            f"Database not found: {db_path}\nRun `python generate_data.py` first."
        )
    return sqlite3.connect(db_path)


def list_reports() -> list[str]:
    return list(REPORTS)


def run_report(conn: sqlite3.Connection, name: str) -> pd.DataFrame:
    if name not in REPORTS:
        raise KeyError(f"Unknown report {name!r}. Available: {', '.join(REPORTS)}")
    return pd.read_sql_query(REPORTS[name]["sql"], conn)


def run_all(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    return {name: run_report(conn, name) for name in REPORTS}
