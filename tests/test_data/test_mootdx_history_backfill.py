from __future__ import annotations

from datetime import date
from threading import Barrier, Lock
from time import sleep

import pandas as pd

from src.data.models import StockInfo


class FakeClient:
    def __init__(self) -> None:
        self.inserts: list[tuple[str, list[tuple]]] = []

    def execute(self, sql, params=None):
        if "insert into" in sql.lower():
            self.inserts.append((sql, params or []))
        return []


class ResumeClient(FakeClient):
    def execute(self, sql, params=None):
        normalized = sql.lower()
        if "from mootdx_history_backfill_members" in normalized:
            return [("000001.SZ", 0, "000001", "平安银行", 0)]
        if "from mootdx_history_backfill_progress" in normalized:
            return [("000001.SZ", "running", 800, 1, 800, date(2023, 1, 1), date(2026, 8, 4), 1)]
        return super().execute(sql, params)


class PageSource:
    def fetch_stock_list(self):
        return [StockInfo(symbol="000001.SZ", code="000001", name="平安银行")]

    def fetch_daily_history_page(self, symbol, *, start, offset):
        pages = {
            0: [
                {"date": date(2026, 8, 4), "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 100, "amount": 1000, "symbol": symbol},
                {"date": date(2026, 8, 1), "open": 9, "high": 10, "low": 8, "close": 9.5, "volume": 120, "amount": 1100, "symbol": symbol},
            ],
            2: [{"date": date(2026, 7, 31), "open": 8, "high": 9, "low": 7, "close": 8.5, "volume": 130, "amount": 1200, "symbol": symbol}],
        }
        return pd.DataFrame(pages.get(start, []))


def test_backfill_freezes_members_writes_pages_and_advances_checkpoint() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    client = FakeClient()
    result = run_mootdx_daily_history_backfill(client=client, source=PageSource(), run_id="run-1", page_size=2)

    assert result["status"] == "succeeded"
    assert result["completed_symbols"] == 1
    assert result["inserted_rows"] == 3
    inserted_sql = "\n".join(sql for sql, _ in client.inserts).lower()
    assert "insert into mootdx_history_backfill_members" in inserted_sql
    assert "insert into mootdx_stock_daily_history" in inserted_sql
    progress_rows = [row for sql, rows in client.inserts if "insert into mootdx_history_backfill_progress" in sql.lower() for row in rows]
    assert [row[3] for row in progress_rows] == [2, 4]
    assert progress_rows[0][2:6] == ("running", 2, 1, 2)
    assert progress_rows[-1][2:6] == ("completed", 4, 2, 3)


def test_backfill_resume_uses_durable_next_start_without_refreezing_members() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    class ResumeSource(PageSource):
        def fetch_stock_list(self):
            raise AssertionError("resume must use frozen members")

        def fetch_daily_history_page(self, symbol, *, start, offset):
            assert start == 800
            return pd.DataFrame()

    client = ResumeClient()
    result = run_mootdx_daily_history_backfill(client=client, source=ResumeSource(), run_id="run-1", page_size=800, resume=True)

    assert result["status"] == "succeeded"
    inserted_sql = "\n".join(sql for sql, _ in client.inserts).lower()
    assert "insert into mootdx_history_backfill_members" not in inserted_sql
    progress_rows = [row for sql, rows in client.inserts if "insert into mootdx_history_backfill_progress" in sql.lower() for row in rows]
    assert progress_rows[-1][2:6] == ("completed", 1600, 1, 800)


def test_backfill_retries_a_page_with_a_fresh_worker_source() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    class FlakySource(PageSource):
        def __init__(self, failures: int) -> None:
            self.failures = failures

        def fetch_daily_history_page(self, symbol, *, start, offset):
            if self.failures:
                self.failures -= 1
                raise TimeoutError("temporary")
            return pd.DataFrame()

    sources = [FlakySource(1), FlakySource(0)]
    result = run_mootdx_daily_history_backfill(
        client=FakeClient(), source=PageSource(), run_id="retry", page_size=800,
        workers=1, max_attempts=2, source_factory=lambda index: sources[index],
    )

    assert result["status"] == "succeeded"
    assert result["no_data_symbols"] == 1


def test_backfill_reuses_one_worker_source_across_successful_pages() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    calls: list[int] = []

    class ThreePageSource(PageSource):
        def fetch_daily_history_page(self, symbol, *, start, offset):
            pages = {
                0: [{"date": date(2026, 8, 4), "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "amount": 10, "symbol": symbol}],
                1: [{"date": date(2026, 8, 1), "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "amount": 10, "symbol": symbol}],
            }
            return pd.DataFrame(pages.get(start, []))

    result = run_mootdx_daily_history_backfill(
        client=FakeClient(), source=ThreePageSource(), run_id="reuse", page_size=1,
        workers=1, source_factory=lambda index: calls.append(index) or ThreePageSource(),
    )

    assert result["status"] == "succeeded"
    assert calls == [0]


def test_backfill_rotates_worker_source_only_after_a_failed_page() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    calls: list[int] = []

    class FailingSource:
        def fetch_daily_history_page(self, symbol, *, start, offset):
            raise TimeoutError("temporary")

    class EmptySource:
        def fetch_daily_history_page(self, symbol, *, start, offset):
            return pd.DataFrame()

    def build(index):
        calls.append(index)
        return FailingSource() if index == 0 else EmptySource()

    client = FakeClient()
    result = run_mootdx_daily_history_backfill(
        client=client, source=PageSource(), run_id="rotate", page_size=800,
        workers=1, max_attempts=2, source_factory=build, server_pool=["one", "two"],
    )

    assert result["status"] == "succeeded"
    assert result["no_data_symbols"] == 1
    assert calls == [0, 1]
    progress_rows = [row for sql, rows in client.inserts if "insert into mootdx_history_backfill_progress" in sql.lower() for row in rows]
    assert progress_rows[-1][9] == "two"


def test_backfill_fetches_different_symbols_concurrently_with_worker_cap() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    class TwoStockSource(PageSource):
        def fetch_stock_list(self):
            return [StockInfo(symbol="000001.SZ", code="000001", name="甲"), StockInfo(symbol="600519.SH", code="600519", name="乙")]

    active = maximum = 0
    lock = Lock()

    class SlowSource:
        def fetch_daily_history_page(self, symbol, *, start, offset):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            sleep(0.03)
            with lock:
                active -= 1
            return pd.DataFrame()

    result = run_mootdx_daily_history_backfill(client=FakeClient(), source=TwoStockSource(), run_id="parallel", page_size=800, workers=2, source_factory=lambda _: SlowSource())

    assert result["status"] == "succeeded"
    assert maximum == 2


def test_backfill_batches_concurrent_page_rows_before_checkpoints() -> None:
    from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill

    class TwoStockSource(PageSource):
        def fetch_stock_list(self):
            return [StockInfo(symbol="000001.SZ", code="000001", name="甲"), StockInfo(symbol="600519.SH", code="600519", name="乙")]

    barrier = Barrier(2)

    class SynchronizedSource:
        def fetch_daily_history_page(self, symbol, *, start, offset):
            barrier.wait(timeout=1)
            return pd.DataFrame([{"date": date(2026, 8, 4), "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1, "amount": 10, "symbol": symbol}])

    client = FakeClient()
    result = run_mootdx_daily_history_backfill(
        client=client, source=TwoStockSource(), run_id="batched", page_size=800,
        workers=2, source_factory=lambda _: SynchronizedSource(),
    )

    assert result["status"] == "succeeded"
    daily_inserts = [rows for sql, rows in client.inserts if "insert into mootdx_stock_daily_history" in sql.lower()]
    progress_inserts = [rows for sql, rows in client.inserts if "insert into mootdx_history_backfill_progress" in sql.lower()]
    assert len(daily_inserts) == 1
    assert len(daily_inserts[0]) == 2
    assert len(progress_inserts) == 1
    assert len(progress_inserts[0]) == 2


def test_history_writer_splits_a_batch_before_the_clickhouse_partition_limit() -> None:
    from src.data.mootdx_history_backfill import partitioned_history_row_batches

    rows = [
        ("000001.SZ", date(2024, 1, 1)),
        ("000001.SZ", date(2024, 2, 1)),
        ("000001.SZ", date(2024, 3, 1)),
    ]

    batches = partitioned_history_row_batches(rows, max_partitions=2)

    assert [[row[1] for row in batch] for batch in batches] == [
        [date(2024, 1, 1), date(2024, 2, 1)],
        [date(2024, 3, 1)],
    ]


def test_history_rows_uses_tuple_iteration_without_dataframe_iterrows() -> None:
    from src.data.mootdx_history_backfill import history_rows

    frame = pd.DataFrame([
        {"symbol": "000001.SZ", "date": date(2026, 8, 4), "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 100, "amount": 1000},
    ])
    frame.iterrows = lambda: (_ for _ in ()).throw(AssertionError("iterrows must not be used"))

    rows = history_rows(frame, "run", date(2026, 8, 4))

    assert rows == [
        ("000001.SZ", date(2026, 8, 4), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "mootdx", "run", date(2026, 8, 4), "{}")
    ]
