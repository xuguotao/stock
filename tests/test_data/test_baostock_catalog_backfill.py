from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime


class Client:
    def __init__(self, *, existing: set[date] | None = None, progress: list[tuple] | None = None) -> None:
        self.existing = existing or set()
        self.progress = progress or []
        self.calls: list[tuple[str, object]] = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        normalized = " ".join(sql.lower().split())
        if "from system.columns" in normalized:
            return [
                ("run_id",), ("observed_at",), ("ingested_at",), ("as_of_date",), ("symbol",),
                ("code",), ("name",), ("status",), ("raw_json",), ("snapshot_version",),
            ]
        if "from baostock_trade_dates final" in normalized:
            return [(date(2026, 8, 3),), (date(2026, 8, 4),), (date(2026, 8, 5),)]
        if "from baostock_catalog_backfill_progress final" in normalized and "select distinct" in normalized:
            return [(value,) for value in sorted(self.existing)]
        if "from baostock_catalog_backfill_progress final" in normalized:
            return self.progress
        if "from baostock_catalog_backfill_runs final" in normalized:
            return [(date(2026, 8, 3), date(2026, 8, 5), 101)]
        if normalized.startswith("insert into baostock_stock_catalog"):
            self.existing.update(row[3] for row in params)
        return []


class Source:
    def __init__(self) -> None:
        self.sessions = 0
        self.queries: list[date] = []

    @contextmanager
    def session(self):
        self.sessions += 1
        yield self

    def query(self, method, **kwargs):
        assert method == "query_all_stock"
        requested = date.fromisoformat(kwargs["day"])
        self.queries.append(requested)
        return [{"code": "sz.000001", "code_name": "平安银行", "tradeStatus": "1"}]


def test_backfill_reuses_one_session_skips_existing_dates_and_writes_batches() -> None:
    from src.data.baostock.catalog_backfill import run_stock_catalog_backfill

    client = Client(existing={date(2026, 8, 4)})
    source = Source()
    result = run_stock_catalog_backfill(
        client=client,
        source=source,
        start_date=date(2026, 8, 3),
        end_date=date(2026, 8, 5),
        run_id="run-1",
        snapshot_version=101,
        batch_size=2,
        now=lambda: datetime(2026, 8, 6, 9, 0),
    )

    assert result["status"] == "success"
    assert result["skipped_dates"] == 1
    assert result["completed_dates"] == 2
    assert source.sessions == 1
    assert source.queries == [date(2026, 8, 3), date(2026, 8, 5)]
    catalog_rows = [row for sql, rows in client.calls if sql.startswith("insert into baostock_stock_catalog") for row in rows]
    assert [row[3] for row in catalog_rows] == [date(2026, 8, 3), date(2026, 8, 5)]
    assert {row[-1] for row in catalog_rows} == {101}


def test_resume_only_retries_nonterminal_dates() -> None:
    from src.data.baostock.catalog_backfill import run_stock_catalog_backfill

    client = Client(progress=[
        (date(2026, 8, 3), "success", 1),
        (date(2026, 8, 4), "failed", 2),
    ])
    source = Source()
    result = run_stock_catalog_backfill(
        client=client,
        source=source,
        start_date=None,
        end_date=None,
        run_id="resume-1",
        resume=True,
        batch_size=10,
        now=lambda: datetime(2026, 8, 6, 9, 0),
        version_factory=lambda: 202,
    )

    assert result["status"] == "success"
    assert source.queries == [date(2026, 8, 4), date(2026, 8, 5)]
    catalog_rows = [row for sql, rows in client.calls if sql.startswith("insert into baostock_stock_catalog") for row in rows]
    assert {row[-1] for row in catalog_rows} == {202}


def test_refresh_existing_writes_a_new_snapshot_version() -> None:
    from src.data.baostock.catalog_backfill import run_stock_catalog_backfill

    client = Client(existing={date(2026, 8, 3), date(2026, 8, 4), date(2026, 8, 5)})
    source = Source()
    result = run_stock_catalog_backfill(
        client=client,
        source=source,
        start_date=date(2026, 8, 3),
        end_date=date(2026, 8, 5),
        run_id="refresh-1",
        snapshot_version=202,
        refresh_existing=True,
        batch_size=10,
        now=lambda: datetime(2026, 8, 6, 9, 0),
    )

    assert result["completed_dates"] == 3
    assert source.queries == [date(2026, 8, 3), date(2026, 8, 4), date(2026, 8, 5)]


def test_backfill_uses_null_safe_date_parsing_for_mixed_ingestion_audit_params() -> None:
    from src.data.baostock.catalog_backfill import run_stock_catalog_backfill

    client = Client()
    run_stock_catalog_backfill(
        client=client,
        source=Source(),
        start_date=date(2026, 8, 3),
        end_date=date(2026, 8, 3),
        run_id="run-safe-date",
        snapshot_version=101,
        now=lambda: datetime(2026, 8, 6, 9, 0),
    )

    sql = next(sql for sql, _ in client.calls if "from baostock_ingestion_runs" in sql)
    assert "toDateOrNull(JSONExtractString(request_params_json, 'as_of_date'))" in sql


def test_backfill_reports_start_date_progress_and_terminal_status() -> None:
    from src.data.baostock.catalog_backfill import run_stock_catalog_backfill

    events = []
    run_stock_catalog_backfill(
        client=Client(existing={date(2026, 8, 4)}),
        source=Source(),
        start_date=date(2026, 8, 3),
        end_date=date(2026, 8, 5),
        run_id="run-progress",
        snapshot_version=101,
        now=lambda: datetime(2026, 8, 6, 9, 0),
        progress=events.append,
    )

    assert events[0] == {"stage": "started", "total_dates": 2, "skipped_dates": 1}
    assert events[1]["stage"] == "fetching"
    assert events[1]["processed_dates"] == 1
    assert events[1]["total_dates"] == 2
    assert events[-1]["stage"] == "completed"
    assert events[-1]["failed_dates"] == 0
