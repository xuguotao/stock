from __future__ import annotations

from datetime import date
import subprocess
import sys

import pytest


def test_catalog_backfill_cli_parses_manual_controls() -> None:
    from scripts.data.backfill_baostock_stock_catalog import parse_args

    args = parse_args([
        "--start-date", "2000-01-01", "--end-date", "2026-08-05", "--batch-size", "25",
        "--max-attempts", "2", "--refresh-existing",
    ])

    assert args.start_date == date(2000, 1, 1)
    assert args.end_date == date(2026, 8, 5)
    assert args.batch_size == 25
    assert args.max_attempts == 2
    assert args.refresh_existing is True


def test_catalog_backfill_cli_requires_start_date_unless_resuming() -> None:
    from scripts.data.backfill_baostock_stock_catalog import parse_args

    with pytest.raises(SystemExit):
        parse_args([])
    assert parse_args(["--resume", "run-1"]).resume == "run-1"


def test_catalog_backfill_cli_rejects_dry_run_migration() -> None:
    from scripts.data.backfill_baostock_stock_catalog import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--migrate", "--dry-run"])


def test_catalog_backfill_cli_help_is_read_only() -> None:
    completed = subprocess.run(
        [sys.executable, "scripts/data/backfill_baostock_stock_catalog.py", "--help"],
        capture_output=True, text=True, check=False,
    )

    assert completed.returncode == 0
    assert "Baostock stock-catalog snapshots" in completed.stdout
