"""Resumable Mootdx maximum daily-history backfill workflow."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
from typing import Any, Callable
from uuid import uuid4

import pandas as pd

from src.data.mootdx_sync.clickhouse import (
    DEFAULT_HISTORY_BACKFILL_TABLES,
    HistoryBackfillTables,
    ensure_mootdx_history_tables,
)


class WorkerSourcePool:
    """Keep one live source per worker and recreate it only after a failure."""

    def __init__(
        self,
        *,
        workers: int,
        server_pool: list[str] | None,
        source: Any,
        source_factory: Callable[[int], Any] | None,
    ) -> None:
        self._source = source
        self._factory = source_factory
        self._pool_size = len(server_pool) if server_pool else workers
        self._indexes = {slot: slot % self._pool_size for slot in range(workers)}
        self._sources: dict[int, Any] = {}

    def source_for(self, slot: int) -> Any:
        if slot not in self._sources:
            self._sources[slot] = self._factory(self._indexes[slot]) if self._factory else self._source
        return self._sources[slot]

    def rotate(self, slot: int) -> Any:
        if self._factory is None:
            return self._source
        self._indexes[slot] = (self._indexes[slot] + 1) % self._pool_size
        self._sources[slot] = self._factory(self._indexes[slot])
        return self._sources[slot]

    def index_for(self, slot: int) -> int:
        return self._indexes[slot]


@dataclass
class _HistoryWriteRequest:
    rows: list[tuple]
    progress_row: tuple
    completed: Event
    error: Exception | None = None


class HistoryPageWriter:
    """Acknowledge a page only after its rows and checkpoint are durable."""

    def __init__(self, client: Any, tables: HistoryBackfillTables, *, max_pages: int = 16, batch_wait_seconds: float = 0.02) -> None:
        self._client = client
        self._tables = tables
        self._max_pages = max_pages
        self._batch_wait_seconds = batch_wait_seconds
        self._queue: Queue[_HistoryWriteRequest | None] = Queue(maxsize=max_pages * 2)
        self._thread = Thread(target=self._run, name="mootdx-history-writer", daemon=True)
        self._thread.start()

    def submit(self, rows: list[tuple], progress_row: tuple) -> None:
        request = _HistoryWriteRequest(rows=rows, progress_row=progress_row, completed=Event())
        self._queue.put(request)
        request.completed.wait()
        if request.error is not None:
            raise request.error

    def close(self) -> None:
        self._queue.put(None)
        self._thread.join()

    def _run(self) -> None:
        while True:
            first = self._queue.get()
            if first is None:
                return
            batch = [first]
            deadline = monotonic() + self._batch_wait_seconds
            while len(batch) < self._max_pages:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                try:
                    request = self._queue.get(timeout=remaining)
                except Empty:
                    break
                if request is None:
                    self._queue.put(None)
                    break
                batch.append(request)
            try:
                rows = [row for request in batch for row in request.rows]
                for row_batch in partitioned_history_row_batches(rows):
                    self._client.execute(f"insert into {self._tables.daily_history} values", row_batch)
                self._client.execute(
                    f"insert into {self._tables.progress} values",
                    [request.progress_row for request in batch],
                )
            except Exception as exc:  # all waiting workers retry their unchanged page offset
                for request in batch:
                    request.error = exc
            finally:
                for request in batch:
                    request.completed.set()


def partitioned_history_row_batches(rows: list[tuple], *, max_partitions: int = 96) -> list[list[tuple]]:
    """Keep every ClickHouse insert safely below its partition fan-out limit."""
    if max_partitions < 1:
        raise ValueError("max_partitions must be positive")
    batches: list[list[tuple]] = []
    batch: list[tuple] = []
    partitions: set[tuple[int, int]] = set()
    for row in rows:
        trade_date = row[1]
        partition = (trade_date.year, trade_date.month)
        if partition not in partitions and len(partitions) >= max_partitions:
            batches.append(batch)
            batch, partitions = [], set()
        batch.append(row)
        partitions.add(partition)
    if batch:
        batches.append(batch)
    return batches


def run_mootdx_daily_history_backfill(
    *, client: Any, source: Any, run_id: str | None = None, page_size: int = 800,
    limit: int = 0, server_pool: list[str] | None = None, resume: bool = False,
    workers: int = 1, max_attempts: int = 3, source_factory: Callable[[int], Any] | None = None,
    tables: HistoryBackfillTables = DEFAULT_HISTORY_BACKFILL_TABLES,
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
                f"select symbol, market, code, name, is_st from {tables.members} where run_id = %(run_id)s order by symbol",
                {"run_id": run_id},
            )
        ]
        progress = {row[0]: row[1:] for row in client.execute(
            "select symbol, status, next_start, page_count, row_count, earliest_date, latest_date, attempt_count "
            f"from {tables.progress} final where run_id = %(run_id)s",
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
    ensure_mootdx_history_tables(client, tables)
    if not resume:
        client.execute(f"insert into {tables.runs} values", [(run_id, "running", now, None, now, 1, 1, len(members), member_hash, json.dumps(server_pool or [], ensure_ascii=False), json.dumps({"page_size": page_size}), "{}", "", now)])
        client.execute(f"insert into {tables.members} values", [(run_id, stock.symbol, _market(stock.symbol), str(stock.code), stock.name, int(stock.is_st), now, "{}") for stock in members])
    worker_sources = WorkerSourcePool(
        workers=workers,
        server_pool=server_pool,
        source=source,
        source_factory=source_factory,
    )
    writer = HistoryPageWriter(client, tables)

    def progress_row(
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
    ) -> tuple:
        return (
            run_id,
            stock.symbol,
            status,
            start,
            page_count,
            row_count,
            min(dates) if dates else None,
            max(dates) if dates else None,
            attempts,
            (server_pool or [""])[worker_sources.index_for(worker_slot) % max(1, len(server_pool or [""]))],
            error,
            datetime.now().replace(microsecond=0),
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
        request_source = worker_sources.source_for(worker_slot)
        try:
            while True:
                page = None
                last_error: Exception | None = None
                for request_attempt in range(max_attempts):
                    try:
                        page = request_source.fetch_daily_history_page(stock.symbol, start=start, offset=page_size)
                        attempts += 1
                        break
                    except Exception as exc:  # endpoint retries preserve this page offset
                        last_error = exc
                        attempts += 1
                        request_source = worker_sources.rotate(worker_slot)
                if page is None:
                    raise RuntimeError(f"page retry exhausted: {last_error}")
                if not isinstance(page, pd.DataFrame):
                    raise RuntimeError("daily history page is not a DataFrame")
                _validate_page(page, stock.symbol)
                rows: list[tuple] = []
                if not page.empty:
                    rows = history_rows(page, run_id, now)
                    row_count += len(rows)
                    page_count += 1
                    dates.extend(page["date"].tolist())
                start += page_size
                status = ("completed" if row_count else "no_data") if len(page) < page_size else "running"
                writer.submit(rows, progress_row(
                    stock,
                    status=status,
                    start=start,
                    page_count=page_count,
                    row_count=row_count,
                    dates=dates,
                    attempts=attempts,
                    worker_slot=worker_slot,
                ))
                if len(page) < page_size:
                    break
        except Exception as exc:  # per-symbol failures remain resumable and auditable
            status, error = "failed", f"{type(exc).__name__}: {exc}"
            writer.submit([], progress_row(
                stock, status=status, start=start, page_count=page_count, row_count=row_count,
                dates=dates, attempts=attempts, worker_slot=worker_slot, error=error,
            ))
        return {"status": status, "rows": row_count}

    outcomes: list[dict[str, Any]] = []
    available_worker_slots: Queue[int] = Queue()
    for worker_slot in range(workers):
        available_worker_slots.put(worker_slot)

    def process_with_exclusive_slot(stock: Any) -> dict[str, Any]:
        worker_slot = available_worker_slots.get()
        try:
            return process(stock, worker_slot)
        finally:
            available_worker_slots.put(worker_slot)

    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(process_with_exclusive_slot, stock) for stock in members]
            for future in as_completed(futures):
                outcomes.append(future.result())
    finally:
        writer.close()
    completed = sum(item["status"] == "completed" for item in outcomes)
    no_data = sum(item["status"] == "no_data" for item in outcomes)
    failed = sum(item["status"] == "failed" for item in outcomes)
    inserted_rows = sum(item["rows"] for item in outcomes)
    final_status = "succeeded" if not failed else "failed"
    result = {"run_id": run_id, "status": final_status, "member_count": len(members), "completed_symbols": completed,
              "no_data_symbols": no_data, "failed_symbols": failed, "inserted_rows": inserted_rows}
    client.execute(
        f"insert into {tables.runs} values",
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


def history_rows(page: pd.DataFrame, run_id: str, ingested_at: datetime) -> list[tuple]:
    """Convert a validated history page without per-row Series allocation."""
    return [
        (
            str(row.symbol), row.date, float(row.open), float(row.high), float(row.low),
            float(row.close), int(row.volume), float(row.amount), "mootdx", run_id, ingested_at, "{}",
        )
        for row in page.itertuples(index=False)
    ]


def _market(symbol: str) -> int:
    return {"SZ": 0, "SH": 1, "BJ": 2}.get(symbol.rsplit(".", 1)[-1], 255)
