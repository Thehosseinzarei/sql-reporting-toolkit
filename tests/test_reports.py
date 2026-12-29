"""Unit tests for reports.py against a small synthetic database.

Run from the project root:
    python -m unittest discover -s tests
"""

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from reports import list_reports, run_all, run_report  # noqa: E402

SCHEMA = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY, name TEXT, email TEXT,
    region TEXT, segment TEXT, signup_date TEXT);
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY, name TEXT, category TEXT,
    unit_price REAL, unit_cost REAL);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY, customer_id INTEGER,
    product_id INTEGER, order_date TEXT, quantity INTEGER,
    unit_price REAL, discount_pct REAL, revenue REAL,
    status TEXT, channel TEXT);
"""

# Completed revenue: 100 (Jan) + 50 (Jan) + 200 (Feb) = 350.
# The cancelled 999 order must never appear in any report.
ORDERS = [
    (1, 1, 1, "2025-01-10", 1, 100.0, 0.0, 100.0, "completed", "online"),
    (2, 2, 2, "2025-01-20", 1, 50.0, 0.0, 50.0, "completed", "online"),
    (3, 1, 1, "2025-02-05", 2, 100.0, 0.0, 200.0, "completed", "store"),
    (4, 2, 1, "2025-02-06", 1, 999.0, 0.0, 999.0, "cancelled", "online"),
]


def make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?)",
        [(1, "Anna", "anna@example.com", "North", "Consumer", "2024-06-01"),
         (2, "Ben", "ben@example.com", "South", "Enterprise", "2024-07-01")])
    conn.executemany(
        "INSERT INTO products VALUES (?, ?, ?, ?, ?)",
        [(1, "Laptop", "Electronics", 100.0, 60.0),
         (2, "Desk", "Furniture", 50.0, 30.0)])
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     ORDERS)
    conn.commit()
    return conn


class TestReports(unittest.TestCase):
    def setUp(self):
        self.conn = make_conn()

    def tearDown(self):
        self.conn.close()

    def test_all_eight_reports_run_and_are_non_empty(self):
        self.assertEqual(len(list_reports()), 8)
        results = run_all(self.conn)
        self.assertEqual(set(results), set(list_reports()))
        for name, frame in results.items():
            self.assertFalse(frame.empty, name)

    def test_monthly_revenue_counts_completed_only(self):
        monthly = run_report(self.conn, "monthly_revenue")
        self.assertEqual(list(monthly["month"]), ["2025-01", "2025-02"])
        self.assertEqual(list(monthly["revenue_eur"]), [150.0, 200.0])
        self.assertEqual(list(monthly["orders"]), [2, 1])
        self.assertEqual(list(monthly["active_customers"]), [2, 1])

    def test_revenue_reconciles_across_reports(self):
        monthly_total = run_report(
            self.conn, "monthly_revenue")["revenue_eur"].sum()
        category_total = run_report(
            self.conn, "revenue_by_category")["revenue_eur"].sum()
        region_total = run_report(
            self.conn, "revenue_by_region")["revenue_eur"].sum()
        self.assertEqual(monthly_total, 350.0)
        self.assertAlmostEqual(category_total, monthly_total)
        self.assertAlmostEqual(region_total, monthly_total)

    def test_top_customers_share_of_total(self):
        top = run_report(self.conn, "top_customers")
        self.assertEqual(top.iloc[0]["customer_id"], 1)
        self.assertEqual(top.iloc[0]["total_revenue_eur"], 300.0)
        self.assertAlmostEqual(top["pct_of_total_revenue"].sum(), 100.0,
                               places=1)

    def test_repeat_purchase_rate(self):
        repeat = run_report(self.conn, "repeat_purchase_rate")
        overall = repeat[repeat["segment"] == "ALL SEGMENTS"].iloc[0]
        # Anna bought twice, Ben once (his second order was cancelled).
        self.assertEqual(overall["customers_who_bought"], 2)
        self.assertEqual(overall["repeat_customers"], 1)
        self.assertEqual(overall["repeat_purchase_rate_pct"], 50.0)

    def test_yoy_is_null_without_previous_year(self):
        yoy = run_report(self.conn, "yoy_growth")
        self.assertTrue(yoy["yoy_growth_pct"].isna().all())

    def test_rolling_average_counts_empty_month_as_zero(self):
        # March has no completed order. A 3-row window would average
        # Jan+Feb+Apr for April; a 3-calendar-month window must use
        # Feb + Mar(0) + Apr instead.
        self.conn.execute(
            "INSERT INTO orders VALUES (5, 1, 1, '2025-04-05', 1, 300.0,"
            " 0.0, 300.0, 'completed', 'online')")
        rolling = run_report(self.conn, "rolling_3m_avg_revenue")
        self.assertEqual(list(rolling["month"]),
                         ["2025-01", "2025-02", "2025-03", "2025-04"])
        self.assertEqual(list(rolling["revenue_eur"]),
                         [150.0, 200.0, 0.0, 300.0])
        self.assertAlmostEqual(rolling.iloc[3]["rolling_3m_avg_eur"],
                               round((200.0 + 0.0 + 300.0) / 3, 2))

    def test_yoy_compares_same_calendar_month_despite_gap(self):
        # Feb 2024 is missing entirely. Without a calendar spine,
        # LAG(..., 12) would compare Jan 2025 against Dec 2023's row
        # position and Mar 2025 against Jan 2024.
        conn = make_conn()
        conn.execute("DELETE FROM orders")
        conn.executemany(
            "INSERT INTO orders VALUES (?, 1, 1, ?, 1, ?, 0.0, ?,"
            " 'completed', 'online')",
            [(1, "2024-01-10", 100.0, 100.0),
             (2, "2024-03-10", 300.0, 300.0),
             (3, "2025-01-10", 150.0, 150.0),
             (4, "2025-03-10", 150.0, 150.0)])
        yoy = run_report(conn, "yoy_growth").set_index("month")
        self.assertEqual(yoy.loc["2025-01", "yoy_growth_pct"], 50.0)
        self.assertEqual(yoy.loc["2025-03", "yoy_growth_pct"], -50.0)
        # Feb 2025 vs a zero-revenue Feb 2024: undefined, not a crash.
        self.assertTrue(yoy.loc["2025-02", "yoy_growth_pct"] !=
                        yoy.loc["2025-02", "yoy_growth_pct"])  # NaN
        conn.close()

    def test_unknown_report_raises(self):
        with self.assertRaises(KeyError):
            run_report(self.conn, "no_such_report")


if __name__ == "__main__":
    unittest.main()
