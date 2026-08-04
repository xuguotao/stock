"""Resumable Mootdx maximum daily-history backfill workflow."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from threading import Lock
from types import SimpleNamespace
from typing import Any, Callable
from uuid import uuid4

import pandas as pd

from src.data.mootdx_sync.clickhouse import ensure_mootdx_history_tables


def run_mootdx_daily_history_backfill(
    *, client: Any, source: Any, run_id: str | None = None, page_size: int = 800,
    limit: int = 0, server_pool: list[str] | None = None, resume: bool = False,
    workers: int = 1, max_attempts: int = 3, source_factory: Callable[[int], Any] | None = None,
) -> dict[str, Any]:
    """Freeze the current source list then persist every available daily page.

    Each page is written before its symbol checkpoint.  A later resume can
    safely begin from the saved ``next_start`` without losing durable pages.
    """
    if not 1 <= page_size <= 800:
        raise ValueError("page_size must be between 1 and 800")
    if workers < 1 or max_attempts < 1:
        raise ValueError("workers and max_attempts must be positive")
    run_id = run_id or uuid4().hex
    now = datetime.now().replace(microsecond=0)
    if resume:
        if not run_id:
            raise ValueError("resume requires run_id")
        members = [
            SimpleNamespace(symbol=row[0], code=row[2], name=row[3], is_st=bool(row[4]))
            for row in client.execute(
                "select symbol, market, code, name, is_st from mootdx_history_backfill_members where run_id = %(run_id)s order by symbol",
                {"run_id": run_id},
            )
        ]
        progress = {row[0]: row[1:] for row in client.execute(
            "select symbol, status, next_start, page_count, row_count, earliest_date, latest_date, attempt_count "
            "from mootdx_history_backfill_progress final where run_id = %(run_id)s",
            {"run_id": run_id},
        )}
    else:
        members = list(source.fetch_stock_list())
        if limit > 0:
            members = members[:limit]
        progress = {}
    member_hash = hashlib.sha256(
        "\n".join(f"{stock.symbol}|{stock.code}|{stock.name}|{int(stock.is_st)}" for stock in members).encode()
    ).hexdigest()
    ensure_mootdx_history_tables(client)
    if not resume:
        client.execute("insert into mootdx_history_backfill_runs values", [(run_id, "running", now, None, now, 1, 1, len(members), member_hash, json.dumps(server_pool or [], ensure_ascii=False), json.dumps({"page_size": page_size}), "{}", "", now)])
        client.execute("insert into mootdx_history_backfill_members values", [(run_id, stock.symbol, _market(stock.symbol), str(stock.code), stock.name, int(stock.is_st), now, "{}") for stock in members])
    write_lock = Lock()

    def write_progress(
        stock: Any,
        *,
        status: str,
        start: int,
        page_count: int,
        row_count: int,
        dates: list[Any],
        attempts: int,
        worker_slot: int,
        error: str = "",
    ) -> None:
        with write_lock:
            client.execute(
                "insert into mootdx_history_backfill_progress values",
                [
                    (
                        run_id,
                        stock.symbol,
                        status,
                        start,
                        page_count,
                        row_count,
                        min(dates) if dates else None,
                        max(dates) if dates else None,
                        attempts,
                        (server_pool or [""])[worker_slot % max(1, len(server_pool or [""]))],
                        error,
                        datetime.now().replace(microsecond=0),
                    )
                ],
            )

    def process(stock: Any, worker_slot: int) -> dict[str, Any]:
        previous = progress.get(stock.symbol)
        if previous and previous[0] in {"completed", "no_data"}:
            return {"status": previous[0], "rows": 0}
        start = int(previous[1]) if previous else 0
        page_count = int(previous[2]) if previous else 0
        row_count = int(previous[3]) if previous else 0
        attempts = int(previous[6]) if previous else 0
        dates: list[Any] = [value for value in (previous[4:6] if previous else ()) if value is not None]
        status = "running"
        error = ""
        try:
            while True:
                page = None
                last_error: Exception | None = None
                for request_attempt in range(max_attempts):
                    try:
                        request_source = source_factory((worker_slot + request_attempt) % workers) if source_factory is not None else source
                        page = request_source.fetch_daily_history_page(stock.symbol, start=start, offset=page_size)
                        attempts += request_attempt + 1
                        break
                    except Exception as exc:  # endpoint retries preserve this page offset
                        last_error = exc
                if page is None:
                    raise RuntimeError(f"page retry exhausted: {last_error}")
                if not isinstance(page, pd.DataFrame):
                    raise RuntimeError("daily history page is not a DataFrame")
                _validate_page(page, stock.symbol)
                if not page.empty:
                    rows = [_history_row(row, run_id, now) for _, row in page.iterrows()]
                    with write_lock:
                        client.execute("insert into mootdx_stock_daily_history values", rows)
                    row_count += len(rows)
                    page_count += 1
                    dates.extend(page["date"].tolist())
                start += page_size
                if len(page) < page_size:
                    status = "completed" if row_count else "no_data"
                    break
                write_progress(
                    stock,
                    status="running",
                    start=start,
                    page_count=page_count,
                    row_count=row_count,
                    dates=dates,
                    attempts=attempts,
                    worker_slot=worker_slot,
                )
        except Exception as exc:  # per-symbol failures remain resumable and auditable
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        write_progress(
            stock,
            status=status,
            start=start,
            page_count=page_count,
            row_count=row_count,
            dates=dates,
            attempts=attempts,
            worker_slot=worker_slot,
            error=error,
        )
        return {"status": status, "rows": row_count}

    outcomes: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(process, stock, index % workers) for index, stock in enumerate(members)]
        for future in as_completed(futures):
            outcomes.append(future.result())
    completed = sum(item["status"] == "completed" for item in outcomes)
    no_data = sum(item["status"] == "no_data" for item in outcomes)
    failed = sum(item["status"] == "failed" for item in outcomes)
    inserted_rows = sum(item["rows"] for item in outcomes)
    final_status = "succeeded" if not failed else "failed"
    result = {"run_id": run_id, "status": final_status, "member_count": len(members), "completed_symbols": completed,
              "no_data_symbols": no_data, "failed_symbols": failed, "inserted_rows": inserted_rows}
    client.execute(
        "insert into mootdx_history_backfill_runs values",
        [(run_id, final_status, now, datetime.now().replace(microsecond=0), now, 1, 1, len(members), member_hash,
          json.dumps(server_pool or [], ensure_ascii=False), json.dumps({"page_size": page_size}), json.dumps(result), "", datetime.now().replace(microsecond=0))],
    )
    return result


def _validate_page(page: pd.DataFrame, symbol: str) -> None:
    if page.empty:
        return
    required = {"date", "open", "high", "low", "close", "volume", "amount", "symbol"}
    if not required.issubset(page.columns) or set(page["symbol"].astype(str)) != {symbol}:
        raise ValueError("invalid daily history page schema")
    if page["date"].duplicated().any() or page[["open", "high", "low", "close"]].le(0).any().any():
        raise ValueError("invalid daily history page values")


def _history_row(row: pd.Series, run_id: str, ingested_at: datetime) -> tuple:
    return (str(row["symbol"]), row["date"], float(row["open"]), float(row["high"]), float(row["low"]),
            float(row["close"]), int(row["volume"]), float(row["amount"]), "mootdx", run_id, ingested_at, "{}")


def _market(symbol: str) -> int:
    return {"SZ": 0, "SH": 1, "BJ": 2}.get(symbol.rsplit(".", 1)[-1], 255)
