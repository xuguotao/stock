#!/usr/bin/env python3
"""Calibrate Mootdx online daily bars from an approved maximum-history run."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_history_baseline import (
    BASELINE_CUTOFF, inspect_history_baseline_month, month_already_succeeded, run_history_baseline_month,
)


DEFAULT_SOURCE_RUN_ID = "9317b6f02a724637baa3f9592c1ece12"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run-id", default=DEFAULT_SOURCE_RUN_ID)
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(1990, 12, 1))
    parser.add_argument("--end-date", type=date.fromisoformat, default=BASELINE_CUTOFF)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true", help="Re-evaluate the range; succeeded months become audited no-ops.")
    return parser.parse_args(argv)


def months_between(start: date, end: date) -> list[date]:
    if start > end:
        raise ValueError("start-date must not be after end-date")
    current = date(start.year, start.month, 1)
    final = date(end.year, end.month, 1)
    months: list[date] = []
    while current <= final:
        months.append(current)
        current = date(current.year + 1, 1, 1) if current.month == 12 else date(current.year, current.month + 1, 1)
    return months


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    end_date = min(args.end_date, BASELINE_CUTOFF)
    client = ClickHouseStockDataSource()._client_instance()
    result = []
    skipped_months = 0
    for month in months_between(args.start_date, end_date):
        if args.resume and month_already_succeeded(client=client, source_run_id=args.source_run_id, month=month):
            skipped_months += 1
            continue
        operation = inspect_history_baseline_month if args.dry_run else run_history_baseline_month
        payload = operation(client=client, source_run_id=args.source_run_id, month=month)
        result.append(payload)
        print(json.dumps(payload, ensure_ascii=False, default=str), flush=True)
    print(json.dumps({"months": len(result), "candidate_rows": sum(int(row["candidate_rows"]) for row in result),
                      "inserted_rows": sum(int(row.get("inserted_rows", 0)) for row in result),
                      "dry_run": args.dry_run, "resume": args.resume, "skipped_months": skipped_months}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
