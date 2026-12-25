#!/usr/bin/env python3
"""
Command-line interface for the SQL reporting toolkit.

Examples:
    python cli.py list
    python cli.py run monthly_revenue
    python cli.py run --all
    python cli.py run --all --export csv
    python cli.py run top_customers --export both --output-dir output
    python cli.py run --all --export xlsx   # one workbook, one sheet per report
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from reports import DEFAULT_DB, REPORTS, connect, run_all, run_report

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BASE_DIR / "output"


def print_table(name: str, df: pd.DataFrame, max_rows: int = 30) -> None:
    print(f"\n=== {name} ===")
    print(REPORTS[name]["description"])
    shown = df.head(max_rows)
    print(shown.to_string(index=False))
    if len(df) > max_rows:
        print(f"... ({len(df) - max_rows} more rows; export to CSV/Excel for all)")
    print(f"[{len(df)} rows]")


def export_csv(results: dict[str, pd.DataFrame], output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, df in results.items():
        path = output_dir / f"{name}.csv"
        df.to_csv(path, index=False)
        paths.append(path)
    return paths


def export_xlsx(results: dict[str, pd.DataFrame], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "sales_reports.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, df in results.items():
            df.to_excel(writer, sheet_name=name[:31], index=False)
            # Auto-fit column widths (capped) for readability.
            sheet = writer.sheets[name[:31]]
            for col, column in enumerate(df.columns, start=1):
                width = max(len(str(column)),
                            df[column].astype(str).str.len().max() if len(df) else 0)
                sheet.column_dimensions[
                    sheet.cell(row=1, column=col).column_letter
                ].width = min(width + 2, 42)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run SQL reports against the sample sales database.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB,
                        help=f"SQLite database (default: {DEFAULT_DB})")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List available reports")

    run = sub.add_parser("run", help="Run one report, or all with --all")
    run.add_argument("report", nargs="?", choices=list(REPORTS),
                     help="Report name (see `python cli.py list`)")
    run.add_argument("--all", action="store_true", help="Run every report")
    run.add_argument("--export", choices=["csv", "xlsx", "both"],
                     help="Also export results to the output directory")
    run.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    run.add_argument("--max-rows", type=int, default=30,
                     help="Rows to print per report (default: 30)")

    args = parser.parse_args(argv)

    if args.command == "list":
        for name, meta in REPORTS.items():
            print(f"{name:<26} {meta['description']}")
        return 0

    if not args.all and not args.report:
        parser.error("run needs a report name or --all")

    try:
        conn = connect(args.db)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

    with conn:
        results = run_all(conn) if args.all else {
            args.report: run_report(conn, args.report)}

    for name, df in results.items():
        print_table(name, df, max_rows=args.max_rows)

    if args.export in ("csv", "both"):
        for path in export_csv(results, args.output_dir):
            print(f"Wrote {path}")
    if args.export in ("xlsx", "both"):
        print(f"Wrote {export_xlsx(results, args.output_dir)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
