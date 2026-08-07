"""Manual, resumable backfill for latest Baostock catalog snapshots."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable
from uuid import uuid4

from .clickhouse import (
    BAOSTOCK_STOCK_CATALOG_COLUMNS,
    assert_baostock_table_contract,
    ensure_baostock_catalog_backfill_tables,
    insert_raw_rows,
)
from .stock_catalog import collect_stock_catalog


TERMINAL_DATE_STATUSES = {"success", "no_data"}


@dataclass(frozen=True)
class _DateOutcome:
    as_of_date: date
    status: str
    attempts: int
    returned_rows: int
    rows: list[tuple[object, ...]]
    snapshot_version: int
    error: str = ""


def run_stock_catalog_backfill(
    *,
    client: Any,
    source: Any,
    start_date: date | None,
    end_date: date | None,
    run_id: str | None = None,
    resume: bool = False,
    refresh_existing: bool = False,
    batch_size: int = 20,
    max_attempts: int = 3,
    snapshot_version: int | None = None,
    version_factory: Callable[[], int] = time.time_ns,
    now: Callable[[], datetime] = datetime.now,
    sleeper: Callable[[float], None] = time.sleep,
    progress: Callable[[dict[str, object]], None] | None = None,
) -> dict[str, Any]:
    """Backfill one raw catalog snapshot per trade date without duplicate visible rows."""
    if batch_size < 1 or max_attempts < 1:
        raise ValueError("batch_size and max_attempts must be positive")
    if resume and (start_date is not None or end_date is not None):
        raise ValueError("resume reads its date range from the original run")
    if not resume and (start_date is None or end_date is None or end_date < start_date):
        raise ValueError("start_date and end_date are required and ordered")

    ensure_baostock_catalog_backfill_tables(client)
    assert_baostock_table_contract(client, "baostock_stock_catalog")
    run_id = run_id or uuid4().hex
    provided_snapshot_version = snapshot_version is not None
    version_counter = max(int(snapshot_version or 0), version_factory())
    if resume:
        run = client.execute(
            "select start_date, end_date, snapshot_version from baostock_catalog_backfill_runs final "
            "where run_id = %(run_id)s",
            {"run_id": run_id},
        )
        if not run:
            raise ValueError(f"unknown catalog backfill run: {run_id}")
        start_date, end_date, snapshot_version = run[0]
        snapshot_version = int(snapshot_version)
        prior_progress = {
            row[0]: (str(row[1]), int(row[2]))
            for row in client.execute(
                "select as_of_date, status, attempt_count from baostock_catalog_backfill_progress final "
                "where run_id = %(run_id)s",
                {"run_id": run_id},
            )
        }
    else:
        snapshot_version = int(snapshot_version or version_counter)
        prior_progress = {}

    trade_dates = [
        row[0]
        for row in client.execute(
            "select calendar_date from baostock_trade_dates final "
            "where calendar_date >= %(start_date)s and calendar_date <= %(end_date)s "
            "and is_trading_day = 1 order by calendar_date",
            {"start_date": start_date, "end_date": end_date},
        )
    ]
    if not trade_dates:
        raise RuntimeError("no trading dates found; synchronize baostock_trade_dates before backfill")
    existing = set()
    if not refresh_existing and not resume:
        existing = {
            row[0]
            for row in client.execute(
                "select distinct as_of_date from baostock_catalog_backfill_progress final "
                "where status in ('success', 'no_data') and as_of_date >= %(start_date)s and as_of_date <= %(end_date)s",
                {"start_date": start_date, "end_date": end_date},
            )
        }
        existing.update(
            row[0]
            for row in client.execute(
                "select distinct as_of_date from ("
                "select toDateOrNull(JSONExtractString(request_params_json, 'as_of_date')) as as_of_date "
                "from baostock_ingestion_runs where task_key = 'baostock_stock_catalog_sync' and status = 'success'"
                ") where as_of_date >= %(start_date)s and as_of_date <= %(end_date)s",
                {"start_date": start_date, "end_date": end_date},
            )
        )
    if resume:
        targets = [day for day in trade_dates if prior_progress.get(day, ("", 0))[0] not in TERMINAL_DATE_STATUSES]
        skipped_dates = len(trade_dates) - len(targets)
    else:
        targets = [day for day in trade_dates if day not in existing]
        skipped_dates = len(trade_dates) - len(targets)

    _report(progress, {"stage": "started", "total_dates": len(targets), "skipped_dates": skipped_dates})

    started_at = now()
    params = {
        "start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
        "refresh_existing": refresh_existing, "batch_size": batch_size, "max_attempts": max_attempts,
    }
    if not resume:
        _insert_run(client, run_id, start_date, end_date, snapshot_version, "running", started_at, None, 0, 0, "", params, _next_version())

    outcomes: list[_DateOutcome] = []
    try:
        if targets:
            with source.session() as session:
                for offset in range(0, len(targets), batch_size):
                    batch = []
                    for day in targets[offset:offset + batch_size]:
                        outcome = _collect_date(
                            session, day,
                            snapshot_version if provided_snapshot_version and not resume else version_factory(),
                            max_attempts, now, sleeper,
                        )
                        batch.append(outcome)
                        reported = [*outcomes, *batch]
                        _report(progress, {
                            "stage": "fetching", "total_dates": len(targets), "skipped_dates": skipped_dates,
                            "processed_dates": len(reported),
                            "completed_dates": sum(item.status == "success" for item in reported),
                            "no_data_dates": sum(item.status == "no_data" for item in reported),
                            "failed_dates": sum(item.status == "failed" for item in reported),
                            "returned_rows": sum(item.returned_rows for item in reported),
                        })
                    _write_batch(client, run_id, batch, now)
                    outcomes.extend(batch)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        _insert_run(client, run_id, start_date, end_date, snapshot_version, "failed", started_at, now(), 0, 0, error, params, _next_version())
        _report(progress, {"stage": "failed", "total_dates": len(targets), "skipped_dates": skipped_dates, "error": error})
        raise

    completed_dates = sum(item.status == "success" for item in outcomes)
    no_data_dates = sum(item.status == "no_data" for item in outcomes)
    failed_dates = sum(item.status == "failed" for item in outcomes)
    returned_rows = sum(item.returned_rows for item in outcomes)
    written_rows = sum(len(item.rows) for item in outcomes)
    status = "success" if not failed_dates else "failed"
    error = "" if not failed_dates else f"{failed_dates} catalog dates failed"
    result = {
        "run_id": run_id, "status": status, "start_date": start_date, "end_date": end_date,
        "snapshot_version": snapshot_version, "skipped_dates": skipped_dates, "completed_dates": completed_dates,
        "no_data_dates": no_data_dates, "failed_dates": failed_dates,
        "returned_rows": returned_rows, "written_rows": written_rows,
    }
    _insert_run(client, run_id, start_date, end_date, snapshot_version, status, started_at, now(), returned_rows, written_rows, error, params, _next_version())
    _report(progress, {
        "stage": "completed", "total_dates": len(targets), "skipped_dates": skipped_dates,
        "processed_dates": len(outcomes), "completed_dates": completed_dates, "no_data_dates": no_data_dates,
        "failed_dates": failed_dates, "returned_rows": returned_rows, "written_rows": written_rows,
    })
    return result


def _collect_date(session: Any, as_of_date: date, snapshot_version: int, max_attempts: int, now: Callable[[], datetime], sleeper: Callable[[float], None]) -> _DateOutcome:
    error = ""
    for attempt in range(1, max_attempts + 1):
        try:
            values = collect_stock_catalog(session, as_of_date.isoformat())
            observed_at = now()
            rows = [
                ("", observed_at, observed_at, as_of_date, row["symbol"], row["code"], row["name"], row["status"], row["raw_json"], snapshot_version)
                for row in values
            ]
            return _DateOutcome(as_of_date, "success" if rows else "no_data", attempt, len(values), rows, snapshot_version)
        except Exception as exc:  # source errors remain visible and are retried at the date boundary
            error = f"{type(exc).__name__}: {exc}"
            if attempt < max_attempts:
                sleeper(min(2 ** (attempt - 1), 4))
    return _DateOutcome(as_of_date, "failed", max_attempts, 0, [], snapshot_version, error)


def _write_batch(client: Any, run_id: str, outcomes: list[_DateOutcome], now: Callable[[], datetime]) -> None:
    rows = [
        (run_id, *row[1:])
        for outcome in outcomes
        for row in outcome.rows
    ]
    insert_raw_rows(client, "baostock_stock_catalog", BAOSTOCK_STOCK_CATALOG_COLUMNS, rows)
    updated_at = now()
    client.execute(
        "insert into baostock_catalog_backfill_progress "
        "(run_id, as_of_date, status, attempt_count, returned_rows, written_rows, error_summary, snapshot_version, updated_at, progress_version) values",
        [
            (run_id, item.as_of_date, item.status, item.attempts, item.returned_rows, len(item.rows), item.error, item.snapshot_version, updated_at, _next_version())
            for item in outcomes
        ],
    )


def _insert_run(client: Any, run_id: str, start_date: date, end_date: date, snapshot_version: int, status: str, started_at: datetime, finished_at: datetime | None, returned_rows: int, written_rows: int, error: str, params: dict[str, object], run_version: int) -> None:
    client.execute(
        "insert into baostock_catalog_backfill_runs "
        "(run_id, start_date, end_date, snapshot_version, status, started_at, finished_at, returned_rows, written_rows, error_summary, params_json, run_version) values",
        [(run_id, start_date, end_date, snapshot_version, status, started_at, finished_at, returned_rows, written_rows, error, json.dumps(params, ensure_ascii=False, sort_keys=True), run_version)],
    )


def _next_version() -> int:
    return time.time_ns()


def _report(callback: Callable[[dict[str, object]], None] | None, event: dict[str, object]) -> None:
    if callback is not None:
        callback(event)
