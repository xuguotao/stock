"""Audited monthly calibration from the immutable Mootdx history backfill."""

from __future__ import annotations

import json
from datetime import date, datetime, time
from typing import Any
from uuid import uuid4

from src.data.mootdx_sync.clickhouse import (
    _allocate_ingest_seq,
    _mark_ingestion_run_failed,
    _write_ingestion_run_row,
    _write_run_row,
)


BASELINE_TASK_KEY = "mootdx_history_baseline"
BASELINE_SOURCE = "mootdx_history_baseline"
BASELINE_CUTOFF = date(2026, 8, 4)


def inspect_history_baseline_month(*, client: Any, source_run_id: str, month: date) -> dict[str, Any]:
    """Return the current calibration set for one natural month without writes."""
    start, end = _month_bounds(month)
    rows = _candidate_rows(client, source_run_id=source_run_id, start_date=start, end_date=end)
    validate_history_baseline_rows(rows)
    return {
        "month": start.strftime("%Y-%m"),
        "candidate_rows": len(rows),
        "missing_rows": sum(row[8] == "missing" for row in rows),
        "changed_rows": sum(row[8] == "changed" for row in rows),
        "invalid_rows": 0,
    }


def run_history_baseline_month(
    *, client: Any, source_run_id: str, month: date, run_id: str | None = None, dry_run: bool = False
) -> dict[str, Any]:
    """Calibrate one month with append-only run and raw-fact audits.

    Existing effective daily rows are never updated or deleted.  Changed keys get
    a newer ReplacingMergeTree version; missing keys get their first version.
    """
    start, end = _month_bounds(month)
    if dry_run:
        return inspect_history_baseline_month(client=client, source_run_id=source_run_id, month=start)
    run_id = run_id or uuid4().hex
    started_at = datetime.now().replace(microsecond=0)
    ingest_seq = _allocate_ingest_seq(client, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at)
    params = {"source_run_id": source_run_id, "start_date": start.isoformat(), "end_date": end.isoformat()}
    ingestion_succeeded = False
    try:
        _write_run_row(client, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at, status="running",
                       params=params, result={}, error="")
        rows = _candidate_rows(client, source_run_id=source_run_id, start_date=start, end_date=end)
        validate_history_baseline_rows(rows)
        now = datetime.now().replace(microsecond=0)
        payload = _kline_rows(rows=rows, source_run_id=source_run_id, migration_run_id=run_id, ingested_at=now, ingest_seq=ingest_seq)
        if payload:
            client.execute(
                "insert into mootdx_stock_kline "
                "(datetime, trade_date, frequency, symbol, open, high, low, close, volume, amount, source, ingested_at, raw_json, ingest_seq) values",
                payload,
            )
        result = {
            "source_run_id": source_run_id, "start_date": start.isoformat(), "end_date": end.isoformat(),
            "candidate_rows": len(rows), "missing_rows": sum(row[8] == "missing" for row in rows),
            "changed_rows": sum(row[8] == "changed" for row in rows), "inserted_rows": len(payload),
            "invalid_rows": 0, "ingest_seq": ingest_seq,
        }
        finished_at = datetime.now().replace(microsecond=0)
        _write_ingestion_run_row(
            client, ingest_seq=ingest_seq, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at,
            finished_at=finished_at, status="succeeded", row_count=len(payload), error="", version=2,
        )
        ingestion_succeeded = True
        _write_run_row(client, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at,
                       status="succeeded", params=params, result=result, error="")
        return {"run_id": run_id, "status": "succeeded", **result}
    except Exception as exc:
        if ingestion_succeeded:
            # ReplacingMergeTree must receive a strictly newer terminal record
            # when the later sync-audit write fails; otherwise the successful
            # row could remain readable despite the batch being incomplete.
            _write_ingestion_run_row(
                client, ingest_seq=ingest_seq, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at,
                finished_at=datetime.now().replace(microsecond=0), status="failed", row_count=0,
                error=f"{type(exc).__name__}: {str(exc)[:240]}", version=3,
            )
        else:
            _mark_ingestion_run_failed(client, ingest_seq=ingest_seq, run_id=run_id, task_key=BASELINE_TASK_KEY,
                                       started_at=started_at, exc=exc)
        _write_run_row(client, run_id=run_id, task_key=BASELINE_TASK_KEY, started_at=started_at,
                       status="failed", params=params, result={}, error=f"{type(exc).__name__}: {exc}")
        raise


def validate_history_baseline_rows(rows: list[tuple[object, ...]]) -> None:
    for row in rows:
        try:
            _symbol, _trade_date, open_, high, low, close, volume, amount = row[:8]
            valid = close > 0 and high >= low and low <= open_ <= high and low <= close <= high and volume >= 0 and amount >= 0
        except (IndexError, TypeError):
            valid = False
        if not valid:
            raise ValueError("invalid history baseline row")


def _candidate_rows(client: Any, *, source_run_id: str, start_date: date, end_date: date) -> list[tuple[object, ...]]:
    return list(client.execute(
        """select h.symbol, h.trade_date, h.open, h.high, h.low, h.close, h.volume, h.amount,
        if(o.symbol = '', 'missing', 'changed') as action
        from (select symbol, trade_date, open, high, low, close, volume, amount
              from mootdx_stock_daily_history final
              where backfill_run_id = %(source_run_id)s and trade_date >= %(start_date)s and trade_date <= %(end_date)s) h
        left join (select k.symbol, k.trade_date, k.open, k.high, k.low, k.close, k.volume, k.amount
                   from mootdx_stock_kline final as k
                   left join (select * from mootdx_ingestion_runs final) as ingestion
                     on k.ingest_seq = ingestion.ingest_seq
                   where k.frequency = 'daily' and k.trade_date >= %(start_date)s and k.trade_date <= %(end_date)s
                     and (k.ingest_seq = 0 or ingestion.status = 'succeeded')) o
          on h.symbol = o.symbol and h.trade_date = o.trade_date
        where o.symbol = '' or h.open != o.open or h.high != o.high or h.low != o.low or h.close != o.close
           or h.volume != o.volume or h.amount != o.amount
        order by h.symbol, h.trade_date""",
        {"source_run_id": source_run_id, "start_date": start_date, "end_date": end_date},
    ))


def month_already_succeeded(*, client: Any, source_run_id: str, month: date) -> bool:
    """Whether a month has a success terminal audit for this exact history source."""
    start, end = _month_bounds(month)
    rows = client.execute(
        """select count()
        from mootdx_sync_runs as sync
        inner join (select * from mootdx_ingestion_runs final) as ingestion on sync.run_id = ingestion.run_id
        where sync.task_key = %(task_key)s and sync.status = 'succeeded'
          and ingestion.task_key = %(task_key)s and ingestion.status = 'succeeded'
          and JSONExtractString(sync.params_json, 'source_run_id') = %(source_run_id)s
          and JSONExtractString(sync.params_json, 'start_date') = %(start_date)s
          and JSONExtractString(sync.params_json, 'end_date') = %(end_date)s""",
        {"task_key": BASELINE_TASK_KEY, "source_run_id": source_run_id,
         "start_date": start.isoformat(), "end_date": end.isoformat()},
    )
    return bool(rows and int(rows[0][0]))


def _kline_rows(*, rows: list[tuple[object, ...]], source_run_id: str, migration_run_id: str, ingested_at: datetime, ingest_seq: int) -> list[tuple]:
    return [
        (datetime.combine(trade_date, time(15)), trade_date, "daily", symbol, float(open_), float(high), float(low),
         float(close), int(volume), float(amount), BASELINE_SOURCE, ingested_at,
         json.dumps({"history_backfill_run_id": source_run_id, "history_baseline_run_id": migration_run_id, "action": action}, ensure_ascii=False), ingest_seq)
        for symbol, trade_date, open_, high, low, close, volume, amount, action in rows
    ]


def _month_bounds(month: date) -> tuple[date, date]:
    start = date(month.year, month.month, 1)
    if start > BASELINE_CUTOFF:
        raise ValueError(f"month must not start after {BASELINE_CUTOFF.isoformat()}")
    if start.month == 12:
        next_month = date(start.year + 1, 1, 1)
    else:
        next_month = date(start.year, start.month + 1, 1)
    return start, min(BASELINE_CUTOFF, date.fromordinal(next_month.toordinal() - 1))
