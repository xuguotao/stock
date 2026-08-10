#!/usr/bin/env python
"""Generate a daily Chinese fund tail-session advice report."""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.fund_tail_advice import (  # noqa: F401,E402
    build_markdown_report,
    next_trading_day_label,
    pct,
)
from src.trading.scheduler import TradingScheduler  # noqa: E402


def run_backtest_script(
    *,
    python_bin: str,
    data_dir: Path,
    report: Path,
    raw_report: Path,
    start_date: str,
    end_date: str,
) -> None:
    cmd = [
        python_bin,
        str(ROOT / "scripts" / "fund" / "backtest_fund_tail_advice.py"),
        "--download",
        "--data-dir",
        str(data_dir),
        "--report",
        str(report),
        "--raw-report",
        str(raw_report),
        "--start-date",
        start_date,
        "--end-date",
        end_date,
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate daily fund tail-session advice.")
    parser.add_argument("--date", default=None, help="Trade date YYYY-MM-DD. Defaults to today.")
    parser.add_argument("--start-date", default="20250101", help="Backtest start date YYYYMMDD.")
    parser.add_argument("--data-dir", default="data/fund_tail")
    parser.add_argument("--report", default="reports/fund_tail_backtest.csv")
    parser.add_argument("--raw-report", default="reports/fund_tail_backtest_raw.csv")
    parser.add_argument("--output-dir", default="reports/fund_tail_advice")
    parser.add_argument("--force", action="store_true", help="Run outside trading day/tail session.")
    parser.add_argument("--skip-download", action="store_true", help="Use existing CSV report.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    trade_date = date.fromisoformat(args.date) if args.date else date.today()
    scheduler = TradingScheduler()
    if not args.force and not scheduler.is_trading_day(trade_date):
        print(f"{trade_date} is not a trading day. Use --force to run anyway.")
        return
    if not args.force and not scheduler.is_tail_session():
        print("Not in tail session. Use --force for a manual run.")
        return

    data_dir = ROOT / args.data_dir
    report_path = ROOT / args.report
    raw_report_path = ROOT / args.raw_report
    if not args.skip_download:
        run_backtest_script(
            python_bin=sys.executable,
            data_dir=data_dir,
            report=report_path,
            raw_report=raw_report_path,
            start_date=args.start_date,
            end_date=trade_date.strftime("%Y%m%d"),
        )

    report = pd.read_csv(report_path, dtype={"基金代码": str})
    markdown = build_markdown_report(report, trade_date=trade_date.isoformat())

    output_dir = ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    dated = output_dir / f"{trade_date.isoformat()}.md"
    latest = output_dir / "latest.md"
    dated.write_text(markdown, encoding="utf-8")
    latest.write_text(markdown, encoding="utf-8")

    print(markdown)
    print(f"Report saved: {dated}")
    print(f"Latest report: {latest}")


if __name__ == "__main__":
    main()
