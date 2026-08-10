#!/usr/bin/env python
"""Discover fund tail-session opportunities from an existing advice report."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.fund_tail_opportunities import (  # noqa: F401,E402
    discover_opportunities,
    refresh_candidate_advice,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover fund tail-session opportunities.")
    parser.add_argument("--trade-date", default=date.today().isoformat(), help="Trade date YYYY-MM-DD.")
    parser.add_argument("--advice-report", default="reports/fund_tail_backtest.csv")
    parser.add_argument("--raw-advice-report", default="reports/fund_tail_opportunity_backtest_raw.csv")
    parser.add_argument("--candidate-file", default="config/fund_tail_candidates.csv")
    parser.add_argument("--data-dir", default="data/fund_tail_opportunities")
    parser.add_argument("--start-date", default="20250101", help="Backtest start date YYYYMMDD.")
    parser.add_argument("--end-date", default=None, help="Backtest end date YYYYMMDD. Defaults to --trade-date.")
    parser.add_argument(
        "--refresh-advice",
        action="store_true",
        help="Download and generate an advice report for the candidate universe before discovering opportunities.",
    )
    parser.add_argument("--report", default="reports/fund_tail_opportunities.csv")
    parser.add_argument("--markdown", default="reports/fund_tail_opportunities/latest.md")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.refresh_advice:
        refresh_candidate_advice(
            trade_date=args.trade_date,
            candidate_file=args.candidate_file,
            data_dir=args.data_dir,
            advice_report=args.advice_report,
            raw_advice_report=args.raw_advice_report,
            start_date=args.start_date,
            end_date=args.end_date,
        )
    result = discover_opportunities(
        trade_date=args.trade_date,
        advice_report=args.advice_report,
        candidate_file=args.candidate_file,
        report=args.report,
        markdown=args.markdown,
    )
    print(result["markdown"])
    print(f"Opportunity report written to {result['report_path']}")


if __name__ == "__main__":
    main()
