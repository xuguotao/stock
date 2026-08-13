#!/usr/bin/env python3
"""Run the read-only monthly Mootdx daily-history quality census."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data.clickhouse_source import ClickHouseStockDataSource  # noqa: E402
from src.data.mootdx_daily_history_quality_census import (  # noqa: E402
    HISTORY_SOURCE_RUN,
    CensusOptions,
    json_text,
    render_markdown,
    run_census,
    symbols_fingerprint,
)
from src.data_ops.repository import ClickHouseDataOpsRepository  # noqa: E402

TASK_KEY = "mootdx_daily_history_quality_census"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--source-run", default=HISTORY_SOURCE_RUN)
    parser.add_argument("--symbols-file", type=Path)
    parser.add_argument("--sample-limit", type=int, default=20)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("reports/mootdx_daily_history_quality_census"))
    args = parser.parse_args(argv)
    if args.start_date is None or args.end_date is None:
        parser.error("--start-date and --end-date must be provided together")
    if args.start_date > args.end_date:
        parser.error("--start-date must not be after --end-date")
    if args.sample_limit < 1:
        parser.error("--sample-limit must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    symbols = _symbols(args.symbols_file)
    options = CensusOptions(args.start_date, args.end_date, args.source_run, tuple(symbols), args.sample_limit)
    audit_params = {
        "start_date": args.start_date.isoformat(), "end_date": args.end_date.isoformat(), "source_run": args.source_run,
        "dry_run": bool(args.dry_run), "symbols_file": str(args.symbols_file) if args.symbols_file else None,
        "symbols_sha256": symbols_fingerprint(symbols), "sample_limit": args.sample_limit,
    }
    repository = None
    run_id = None
    if not args.dry_run:
        repository = _repository()
        run_id = repository.start_run(TASK_KEY, "manual-cli", request_params=audit_params, now=datetime.now())
    try:
        report = run_census(_client(), options)
        paths = _write_reports(args.output_dir, run_id or uuid4().hex, report)
        summary = dict(report.get("totals", {}))
        summary.update({"report_json": str(paths[0]), "report_markdown": str(paths[1]), "dry_run": bool(args.dry_run)})
    except Exception as exc:  # noqa: BLE001 - terminal audit must reflect failure.
        if repository is not None and run_id is not None:
            repository.finish_run(run_id, "failed", {}, f"{type(exc).__name__}: {exc}", now=datetime.now())
        print(f"质量普查失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if repository is not None and run_id is not None:
        repository.finish_run(run_id, "success", summary, "", now=datetime.now())
    print(json_text(report), end="")
    return 0


def _symbols(path: Path | None) -> list[str]:
    if path is None:
        return []
    return sorted({line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")})


def _write_reports(output_dir: Path, run_id: str, report: dict) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{run_id}.json"
    markdown_path = output_dir / f"{run_id}.md"
    json_path.write_text(json_text(report), encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def _client():
    return ClickHouseStockDataSource()._client_instance()


def _repository():
    return ClickHouseDataOpsRepository()


if __name__ == "__main__":
    raise SystemExit(main())
