#!/usr/bin/env python3
"""Manually backfill versioned Baostock stock-catalog snapshots."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data.baostock.catalog_backfill import run_stock_catalog_backfill
from src.data.baostock.clickhouse import migrate_stock_catalog_to_versioned_table
from src.data.baostock.client import BaostockClient
from src.data.clickhouse_source import ClickHouseStockDataSource


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Backfill Baostock stock-catalog snapshots by completed trading date.")
    parser.add_argument("--start-date", type=date.fromisoformat, help="Inclusive first date, YYYY-MM-DD.")
    parser.add_argument("--end-date", type=date.fromisoformat, help="Inclusive final date; defaults to the latest completed trading date.")
    parser.add_argument("--resume", metavar="RUN_ID", help="Resume a prior catalog-backfill run.")
    parser.add_argument("--refresh-existing", action="store_true", help="Request dates that already have a visible catalog snapshot.")
    parser.add_argument("--batch-size", type=int, choices=range(1, 101), default=20, metavar="1..100")
    parser.add_argument("--max-attempts", type=int, choices=range(1, 6), default=3, metavar="1..5")
    parser.add_argument("--dry-run", action="store_true", help="Print the date range without creating tables or writing data.")
    parser.add_argument("--migrate", action="store_true", help="Perform the one-time versioned-table migration and exit.")
    parser.add_argument("--backup-table", help="Required only to override the generated migration backup table name.")
    args = parser.parse_args(argv)
    if args.migrate and args.dry_run:
        parser.error("--migrate cannot be combined with --dry-run")
    if args.backup_table and not args.migrate:
        parser.error("--backup-table requires --migrate")
    if args.resume and (args.start_date is not None or args.end_date is not None):
        parser.error("--resume cannot be combined with --start-date or --end-date")
    if not args.resume and not args.migrate and args.start_date is None:
        parser.error("--start-date is required unless --resume is used")
    if args.end_date is not None and args.start_date is not None and args.end_date < args.start_date:
        parser.error("--end-date must not be earlier than --start-date")
    return args


def latest_completed_trade_date(client, *, today: date | None = None) -> date:
    today = today or date.today()
    rows = client.execute(
        "select max(calendar_date) from baostock_trade_dates final "
        "where is_trading_day = 1 and calendar_date < %(today)s",
        {"today": today},
    )
    if not rows or rows[0][0] is None:
        raise RuntimeError("baostock_trade_dates has no completed trading date; synchronize its calendar first")
    return rows[0][0]


def main(argv=None) -> int:
    args = parse_args(argv)
    client = ClickHouseStockDataSource()._client_instance()
    if args.migrate:
        backup = args.backup_table or f"baostock_stock_catalog_backup_{datetime.now():%Y%m%d%H%M%S}"
        migrate_stock_catalog_to_versioned_table(client, backup_table=backup)
        print(json.dumps({"status": "migrated", "backup_table": backup}, ensure_ascii=False))
        return 0
    if args.dry_run:
        if args.resume:
            rows = client.execute(
                "select start_date, end_date from baostock_catalog_backfill_runs final where run_id = %(run_id)s",
                {"run_id": args.resume},
            )
            if not rows:
                raise RuntimeError(f"unknown catalog backfill run: {args.resume}")
            start_date, end_date = rows[0]
        else:
            start_date = args.start_date
            end_date = args.end_date or latest_completed_trade_date(client)
        print(json.dumps({"status": "dry_run", "start_date": start_date, "end_date": end_date}, ensure_ascii=False, default=str))
        return 0
    progress_started_at = monotonic()
    def render_progress(event: dict[str, object]) -> None:
        elapsed = max(monotonic() - progress_started_at, 0.001)
        processed = int(event.get("processed_dates", 0))
        total = int(event.get("total_dates", 0))
        remaining = max(total - processed, 0)
        eta = remaining / (processed / elapsed) if processed else 0.0
        line = (
            f"Baostock 目录回填 {processed}/{total} | 跳过 {event.get('skipped_dates', 0)} "
            f"| 成功 {event.get('completed_dates', 0)} | 无数据 {event.get('no_data_dates', 0)} "
            f"| 失败 {event.get('failed_dates', 0)} | 行数 {event.get('returned_rows', 0)} "
            f"| 已用 {elapsed:.0f}s | 预计剩余 {eta:.0f}s"
        )
        print(f"\r{line}", end="", file=sys.stderr, flush=True)
        if event["stage"] in {"completed", "failed"}:
            print(file=sys.stderr, flush=True)

    result = run_stock_catalog_backfill(
        client=client,
        source=BaostockClient(),
        start_date=args.start_date,
        end_date=args.end_date or (None if args.resume else latest_completed_trade_date(client)),
        run_id=args.resume,
        resume=bool(args.resume),
        refresh_existing=args.refresh_existing,
        batch_size=args.batch_size,
        max_attempts=args.max_attempts,
        progress=render_progress,
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
