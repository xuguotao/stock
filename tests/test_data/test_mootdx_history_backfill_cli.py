from __future__ import annotations

import subprocess
import sys


def test_history_backfill_cli_accepts_worker_and_resume_controls() -> None:
    from scripts.data.backfill_mootdx_daily_history import parse_args

    args = parse_args(["--workers", "4", "--resume", "existing-run", "--max-attempts", "3"])

    assert args.workers == 4
    assert args.resume == "existing-run"
    assert args.max_attempts == 3


def test_history_backfill_cli_defaults_to_twelve_workers() -> None:
    from scripts.data.backfill_mootdx_daily_history import parse_args

    assert parse_args([]).workers == 12


def test_history_backfill_cli_help_is_read_only() -> None:
    completed = subprocess.run(
        [sys.executable, "scripts/data/backfill_mootdx_daily_history.py", "--help"], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 0
    assert "maximum Mootdx daily history" in completed.stdout
