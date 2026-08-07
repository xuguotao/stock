#!/usr/bin/env python
"""Run a CSV-based backtest for fund tail-session advice rules."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.fund_tail_advice import (  # noqa: F401,E402
    FUNDS,
    PROXY_INDEXES,
    PROXY_NAMES,
    ProxySpec,
    download_fund_nav,
    download_inputs,
    download_proxy_index,
    download_sina_realtime_index,
    load_fund_universe,
    proxy_info_for,
    proxy_name_for,
    proxy_spec_for_candidate,
    read_csv,
    realtime_symbol_for,
)
from src.research.fund_tail_backtest import (  # noqa: E402
    classify_tail_signals,
    evaluate_latest_condition,
    evaluate_forward_returns,
    evaluate_prediction_profile,
    evaluate_proxy_fit,
    summarize_latest_signal,
    to_chinese_report,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backtest fund tail-session advice rules from CSV inputs."
    )
    parser.add_argument(
        "--data-dir",
        default="data/fund_tail",
        help="Directory containing <fund_code>_proxy.csv, optional <fund_code>_nav.csv, and optional benchmark.csv.",
    )
    parser.add_argument(
        "--report",
        default="reports/fund_tail_backtest.csv",
        help="Output Chinese CSV report path.",
    )
    parser.add_argument(
        "--raw-report",
        default="reports/fund_tail_backtest_raw.csv",
        help="Output raw English/internal CSV report path.",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download fund NAV and mapped proxy index CSV files with AKShare before running.",
    )
    parser.add_argument(
        "--start-date",
        default="20200101",
        help="Start date for proxy index download when --download is used.",
    )
    parser.add_argument(
        "--end-date",
        default="20500101",
        help="End date for proxy index download when --download is used.",
    )
    parser.add_argument(
        "--candidate-file",
        default=None,
        help="Optional candidate CSV. When provided, backtest this fund universe instead of the built-in watchlist.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    data_dir = Path(args.data_dir)
    funds, proxy_indexes, proxy_names = load_fund_universe(args.candidate_file)
    if args.download:
        download_inputs(
            data_dir,
            args.start_date,
            args.end_date,
            funds=funds,
            proxy_indexes=proxy_indexes,
        )

    benchmark_path = data_dir / "benchmark.csv"
    benchmark = read_csv(benchmark_path) if benchmark_path.exists() else None

    rows = []
    for code, name in funds.items():
        proxy = read_csv(data_dir / f"{code}_proxy.csv")
        nav_path = data_dir / f"{code}_nav.csv"
        nav = read_csv(nav_path) if nav_path.exists() else proxy

        signals = classify_tail_signals(proxy, benchmark=benchmark)
        metrics = evaluate_forward_returns(signals, nav)
        condition = evaluate_latest_condition(signals, nav)
        prediction = evaluate_prediction_profile(signals, nav)
        proxy_fit = evaluate_proxy_fit(nav, proxy)
        rows.append(
            summarize_latest_signal(
                name,
                code,
                signals,
                metrics,
                condition,
                prediction,
                proxy_info_for(code, proxy_indexes=proxy_indexes, proxy_names=proxy_names),
                proxy_fit,
            )
        )

    report = pd.DataFrame(rows)
    raw_report_path = Path(args.raw_report)
    raw_report_path.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(raw_report_path, index=False)

    chinese_report = to_chinese_report(report)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    chinese_report.to_csv(report_path, index=False)

    print(chinese_report.to_string(index=False))
    print(f"Report written to {report_path}")
    print(f"Raw report written to {raw_report_path}")


if __name__ == "__main__":
    main()
