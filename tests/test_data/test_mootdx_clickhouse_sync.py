from __future__ import annotations

import inspect
from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest


def test_sync_mootdx_offline_data_public_signature_is_stable() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    assert list(inspect.signature(sync_mootdx_offline_data).parameters) == [
        "client",
        "source",
        "baostock_source",
        "symbols",
        "trade_date",
        "frequencies",
        "tasks",
        "include_beijing",
        "limit",
        "ensure_tables",
        "recheck_no_data",
        "daily_mode",
        "daily_offset",
        "start_date",
        "end_date",
        "daily_reconcile",
        "progress",
    ]


def test_compatibility_facade_reexports_domain_helpers_from_their_owners() -> None:
    from src.data.mootdx_clickhouse_sync import (
        _daily_kline_rows as facade_daily_kline_rows,
        _insert_rows as facade_insert_rows,
        _resolve_symbols as facade_resolve_symbols,
        _safe_frame as facade_safe_frame,
        _xdxr_rows as facade_xdxr_rows,
    )
    from src.data.mootdx_sync.catalog import _resolve_symbols
    from src.data.mootdx_sync.clickhouse import _insert_rows
    from src.data.mootdx_sync.common import _safe_frame
    from src.data.mootdx_sync.kline import _daily_kline_rows
    from src.data.mootdx_sync.xdxr import _xdxr_rows

    assert facade_resolve_symbols is _resolve_symbols
    assert facade_daily_kline_rows is _daily_kline_rows
    assert facade_xdxr_rows is _xdxr_rows
    assert facade_insert_rows is _insert_rows
    assert facade_safe_frame is _safe_frame


class FakeClickHouse:
    def __init__(self) -> None:
        self.sql: list[str] = []
        self.inserts: list[tuple[str, list[tuple]]] = []

    def execute(self, sql: str, params=None):
        self.sql.append(sql)
        if "insert into" in sql.lower():
            self.inserts.append((sql, params or []))
        return []


def test_clickhouse_insert_helper_keeps_xdxr_symbol_audit_shape() -> None:
    from src.data.mootdx_sync.clickhouse import insert_rows

    client = FakeClickHouse()
    insert_rows(client, "mootdx_xdxr_symbol_runs", [("run", "000001.SZ")])

    statement, rows = client.inserts[-1]
    assert "insert into mootdx_xdxr_symbol_runs" in statement.lower()
    assert rows == [("run", "000001.SZ")]


def test_history_backfill_tables_are_isolated_and_keep_daily_history_without_ttl() -> None:
    from src.data.mootdx_sync.clickhouse import ensure_mootdx_history_tables

    client = FakeClickHouse()
    ensure_mootdx_history_tables(client)

    ddl = "\n".join(client.sql).lower()
    assert "create table if not exists mootdx_history_backfill_runs" in ddl
    assert "create table if not exists mootdx_history_backfill_members" in ddl
    assert "create table if not exists mootdx_history_backfill_progress" in ddl
    assert "create table if not exists mootdx_stock_daily_history" in ddl
    assert "partition by toyyyymm(trade_date)" in ddl
    history_ddl = ddl[ddl.index("create table if not exists mootdx_stock_daily_history"):]
    assert " ttl " not in history_ddl


def test_ensure_mootdx_tables_removes_kline_ttl_for_permanent_daily_history() -> None:
    from src.data.mootdx_sync.clickhouse import ensure_mootdx_tables

    class _ClientWithLegacyTtl(FakeClickHouse):
        def execute(self, sql: str, params=None):
            super().execute(sql, params)
            if "from system.tables" in sql.lower() and "mootdx_stock_kline" in sql:
                return [("CREATE TABLE mootdx_stock_kline (...) TTL trade_date + interval 1095 day delete",)]
            return []

    client = _ClientWithLegacyTtl()

    ensure_mootdx_tables(client)

    assert any("alter table mootdx_stock_kline remove ttl" in sql.lower() for sql in client.sql)


class IngestionSequenceClickHouse(FakeClickHouse):
    """In-memory sequence responses for the append-only ingestion run audit."""

    def execute(self, sql: str, params=None):
        super().execute(sql, params)
        normalized = sql.lower()
        if "select max(ingest_seq)" in normalized:
            rows = [
                row
                for statement, values in self.inserts
                if "insert into mootdx_ingestion_runs" in statement.lower()
                for row in values
            ]
            if "status = 'succeeded'" in normalized:
                rows = [row for row in rows if row[5] == "succeeded"]
            return [(max((int(row[0]) for row in rows), default=0),)]
        if "select ingest_seq, status" in normalized and "mootdx_ingestion_runs" in normalized:
            latest_by_seq = {}
            for statement, values in self.inserts:
                if "insert into mootdx_ingestion_runs" not in statement.lower():
                    continue
                for row in values:
                    if row[0] not in latest_by_seq or row[8] > latest_by_seq[row[0]][8]:
                        latest_by_seq[row[0]] = row
            return [(seq, row[5]) for seq, row in sorted(latest_by_seq.items())]
        return []


class FailingDailyWriteClickHouse(IngestionSequenceClickHouse):
    """Reject only stock daily-bar writes while retaining final run audits."""

    def execute(self, sql: str, params=None):
        if "insert into mootdx_stock_kline" in sql.lower():
            raise RuntimeError("stock kline write failed")
        return super().execute(sql, params)


class FourteenColumnKlineClickHouse(IngestionSequenceClickHouse):
    """A schema-aware double which rejects the legacy 13-value daily protocol."""

    kline_columns = (
        "datetime", "trade_date", "frequency", "symbol", "open", "high", "low",
        "close", "volume", "amount", "source", "ingested_at", "raw_json", "ingest_seq",
    )

    def execute(self, sql: str, params=None):
        if "insert into mootdx_stock_kline" in sql.lower():
            for row in params or []:
                if len(row) != len(self.kline_columns):
                    raise RuntimeError(f"Expected {len(self.kline_columns)} columns, got {len(row)}")
        return super().execute(sql, params)


class AvailableGapEvidenceClickHouse(FourteenColumnKlineClickHouse):
    """A schema-aware double exposing the latest durable verification evidence."""

    def __init__(self, evidence: list[tuple[str, date, str]]) -> None:
        super().__init__()
        self.evidence = evidence

    def execute(self, sql: str, params=None):
        result = super().execute(sql, params)
        if "from mootdx_daily_gap_verifications" in sql.lower():
            return self.evidence
        return result


class SessionBaostockBars:
    def __init__(self, frame: pd.DataFrame | dict[str, pd.DataFrame]) -> None:
        self._frame = frame
        self.calls: list[str] = []

    @contextmanager
    def daily_session(self):
        self.calls.append("login")
        try:
            yield self
        finally:
            self.calls.append("logout")

    def fetch_daily_bars(self, symbol, start_date, end_date):
        if isinstance(self._frame, dict):
            return self._frame[symbol].copy()
        return self._frame.copy()


def test_kline_writer_rejects_legacy_13_column_row_with_contract_diagnostic() -> None:
    from src.data.mootdx_sync.clickhouse import insert_rows

    client = FourteenColumnKlineClickHouse()
    legacy_row = (datetime(2026, 7, 20), date(2026, 7, 20), "daily", "000001.SZ", 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "mootdx", datetime(2026, 7, 20), "{}")

    with pytest.raises(ValueError, match=r"mootdx_stock_kline write contract.*expected 14 columns.*got 13.*ingest_seq"):
        insert_rows(client, "mootdx_stock_kline", [legacy_row])


class FailingXdxrVersionWriteClickHouse(IngestionSequenceClickHouse):
    """Reject XDXR event-version writes while retaining final run audits."""

    def execute(self, sql: str, params=None):
        if "insert into mootdx_xdxr_event_versions" in sql.lower():
            raise RuntimeError("xdxr event-version write failed")
        return super().execute(sql, params)


class XdxrVersionClickHouse(IngestionSequenceClickHouse):
    """Test double which exposes previously written XDXR version hashes."""

    def execute(self, sql: str, params=None):
        result = super().execute(sql, params)
        if "from mootdx_xdxr_event_versions" not in sql.lower():
            return result
        latest_by_key = {}
        for statement, values in self.inserts:
            if "insert into mootdx_xdxr_event_versions" not in statement.lower():
                continue
            for row in values:
                latest_by_key[(row[1], row[2], row[3])] = row[14]
        return [(*key, content_hash) for key, content_hash in latest_by_key.items()]


class FakeSource:
    def fetch_stock_list(self):
        from src.data.models import StockInfo

        return [StockInfo(symbol="000001.SZ", code="000001", name="平安银行")]

    def fetch_realtime_quotes(self, symbols):
        return pd.DataFrame([
            {
                "symbol": symbols[0],
                "price": 10.5,
                "open": 10.1,
                "prev_close": 10.0,
                "high": 10.8,
                "low": 10.0,
                "volume": 100,
                "amount": 1000.0,
                "change_pct": 5.0,
                "timestamp": "2026-07-09 14:30:00",
            }
        ])

    def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
        return pd.DataFrame([
            {
                "date": date(2026, 7, 9),
                "open": 10.1,
                "high": 10.8,
                "low": 10.0,
                "close": 10.5,
                "volume": 100,
                "amount": 1000.0,
                "adjusted_close": 10.5,
                "symbol": symbol,
            }
        ])

    def fetch_intraday_bars(self, symbol, trade_date, frequency):
        return pd.DataFrame([
            {
                "datetime": pd.Timestamp("2026-07-09 14:45:00"),
                "time": pd.Timestamp("2026-07-09 14:45:00").time(),
                "symbol": symbol,
                "open": 10.1,
                "high": 10.8,
                "low": 10.0,
                "close": 10.5,
                "volume": 100,
                "amount": 1000.0,
            }
        ])

    def fetch_index_bars(self, symbol, frequency):
        return pd.DataFrame([
            {
                "datetime": pd.Timestamp("2026-07-09 15:00:00"),
                "open": 4000.0,
                "high": 4010.0,
                "low": 3990.0,
                "close": 4005.0,
                "volume": 100,
                "amount": 1000.0,
            }
        ])


    def fetch_xdxr(self, symbol):
        return pd.DataFrame([
            {
                "year": 2026,
                "month": 7,
                "day": 9,
                "category": 1,
                "name": "分红",
                "fenhong": 1.0,
            }
        ])

    def fetch_finance_frame(self, symbol):
        return pd.DataFrame([
            {
                "code": "000001",
                "industry": "银行",
                "updated_date": "20260709",
                "ipo_date": "19910403",
                "liutongguben": 1.0,
                "zongguben": 2.0,
                "zongzichan": 3.0,
                "jingzichan": 4.0,
                "zhuyingshouru": 5.0,
                "jinglirun": 6.0,
                "meigujingzichan": 7.0,
            }
        ])


def test_daily_sync_selects_server_before_catalog_and_audits_selected_endpoint() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class HealthyDailySource(FakeSource):
        def __init__(self) -> None:
            self.selected = False

        def select_daily_server(self):
            self.selected = True
            return {"requested_server": "123.125.108.90:7709", "selected_server": "117.34.114.27:7709", "candidates": [], "switched": True, "final_failure_reason": ""}

        def fetch_stock_list(self):
            assert self.selected
            return super().fetch_stock_list()

    client = IngestionSequenceClickHouse()
    result = sync_mootdx_offline_data(client=client, source=HealthyDailySource(), tasks=["stock_kline_daily"], trade_date=date(2026, 7, 9), ensure_tables=False)

    assert result["diagnostics"]["stock_kline_daily"]["server_selection"]["selected_server"] == "117.34.114.27:7709"
    run_rows = [rows for sql, rows in client.inserts if "insert into mootdx_sync_runs" in sql.lower()]
    assert "server_selection" in run_rows[-1][0][5]


def test_daily_sync_fails_before_symbol_loop_when_all_servers_are_unhealthy() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class UnhealthyDailySource:
        daily_server_diagnostics = {"requested_server": "123.125.108.90:7709", "selected_server": "", "candidates": [], "switched": False, "final_failure_reason": "business_unavailable"}

        def select_daily_server(self):
            raise RuntimeError("mootdx daily server unavailable: business_unavailable")

        def fetch_stock_list(self):
            raise AssertionError("must not resolve catalog or request symbols")

    client = IngestionSequenceClickHouse()
    result = sync_mootdx_offline_data(client=client, source=UnhealthyDailySource(), tasks=["stock_kline_daily"], trade_date=date(2026, 7, 9), ensure_tables=False)

    assert result["failed"]["stock_kline_daily"].endswith("business_unavailable")
    assert result["diagnostics"]["stock_kline_daily"]["server_selection"]["final_failure_reason"] == "business_unavailable"
    assert not any("mootdx_symbol_data_status" in sql.lower() for sql, _ in client.inserts)


class EmptyDailySource(FakeSource):
    def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
        return pd.DataFrame()


class BaostockBars:
    def __init__(self, frame: pd.DataFrame | None = None, error: Exception | None = None) -> None:
        self._frame = frame if frame is not None else pd.DataFrame()
        self._error = error

    def fetch_daily_bars(self, symbol, start_date, end_date):
        if self._error:
            raise self._error
        return self._frame.copy()


def test_sync_mootdx_offline_data_facade_returns_stable_result_shape() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    result = sync_mootdx_offline_data(
        client=IngestionSequenceClickHouse(),
        source=FakeSource(),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    assert set(result) == {
        "run_id",
        "ingest_seq",
        "trade_date",
        "tasks",
        "symbols",
        "inserted",
        "failed",
        "diagnostics",
        "duration_seconds",
    }
    assert result["tasks"] == ["stock_catalog"]


def test_stock_kline_daily_write_failure_records_final_run_audit() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FailingDailyWriteClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert "stock_kline_daily" in result["failed"]
    run_row = next(
        rows[0]
        for sql, rows in client.inserts
        if "insert into mootdx_sync_runs" in sql.lower()
    )
    assert run_row[4] == "failed"
    assert "stock_kline_daily" in run_row[7]
    assert "stock kline write failed" in run_row[7]


def test_xdxr_write_failure_records_final_run_audit() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FailingXdxrVersionWriteClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert "xdxr" in result["failed"]
    run_row = next(
        rows[0]
        for sql, rows in client.inserts
        if "insert into mootdx_sync_runs" in sql.lower()
    )
    assert run_row[4] == "failed"
    assert "xdxr" in run_row[7]
    assert "xdxr event-version write failed" in run_row[7]


def test_verify_daily_gaps_only_persists_the_explicit_missing_trading_dates() -> None:
    from src.data.mootdx_clickhouse_sync import verify_mootdx_daily_gaps

    client = FakeClickHouse()
    result = verify_mootdx_daily_gaps(
        client=client,
        baostock_source=BaostockBars(),
        items=[SimpleNamespace(
            symbol="000001.SZ",
            start_date=date(2026, 7, 10),
            end_date=date(2026, 7, 13),
            trade_dates=[date(2026, 7, 10), date(2026, 7, 13)],
        )],
    )

    rows = next(rows for sql, rows in client.inserts if "insert into mootdx_daily_gap_verifications" in sql.lower())
    assert [row[4] for row in rows] == [date(2026, 7, 10), date(2026, 7, 13)]
    assert result["no_data"] == 2


def test_verify_daily_gaps_reuses_one_baostock_session_for_multiple_items() -> None:
    from src.data.mootdx_clickhouse_sync import verify_mootdx_daily_gaps

    source = SessionBaostockBars(pd.DataFrame())
    verify_mootdx_daily_gaps(
        client=FakeClickHouse(),
        baostock_source=source,
        items=[
            SimpleNamespace(symbol="000001.SZ", start_date=date(2026, 7, 20), end_date=date(2026, 7, 20), trade_dates=None),
            SimpleNamespace(symbol="000002.SZ", start_date=date(2026, 7, 20), end_date=date(2026, 7, 20), trade_dates=None),
        ],
    )

    assert source.calls == ["login", "logout"]


def test_verify_daily_gaps_records_one_symbol_error_without_aborting_other_items() -> None:
    from src.data.mootdx_clickhouse_sync import verify_mootdx_daily_gaps

    class MixedVerificationSource(SessionBaostockBars):
        def fetch_daily_bars(self, symbol, start_date, end_date):
            if symbol == "000001.SZ":
                raise RuntimeError("network unavailable")
            return super().fetch_daily_bars(symbol, start_date, end_date)

    client = FakeClickHouse()
    source = MixedVerificationSource(pd.DataFrame())
    result = verify_mootdx_daily_gaps(
        client=client,
        baostock_source=source,
        items=[
            SimpleNamespace(symbol="000001.SZ", start_date=date(2026, 7, 20), end_date=date(2026, 7, 20), trade_dates=None),
            SimpleNamespace(symbol="000002.SZ", start_date=date(2026, 7, 20), end_date=date(2026, 7, 20), trade_dates=None),
        ],
    )

    rows = next(rows for sql, rows in client.inserts if "insert into mootdx_daily_gap_verifications" in sql.lower())
    assert [row[5] for row in rows] == ["error", "no_data"]
    assert result["requested_items"] == 2
    assert result["available"] == 0
    assert result["no_data"] == 1
    assert result["error"] == 1
    assert source.calls == ["login", "logout"]


def test_repair_daily_gaps_writes_only_latest_available_baostock_evidence() -> None:
    from src.data.mootdx_clickhouse_sync import repair_mootdx_daily_gaps

    target_date = date(2026, 7, 20)
    client = AvailableGapEvidenceClickHouse([("000001.SZ", target_date, "available")])
    source = SessionBaostockBars(pd.DataFrame([{
        "date": target_date, "symbol": "000001.SZ", "open": 10.1, "high": 10.8,
        "low": 10.0, "close": 10.5, "volume": 100, "amount": 1234.5, "tradestatus": 1,
    }]))

    result = repair_mootdx_daily_gaps(
        client=client,
        baostock_source=source,
        items=[SimpleNamespace(symbol="000001.SZ", start_date=target_date, end_date=target_date, trade_dates=[target_date])],
    )

    rows = next(rows for sql, rows in client.inserts if "insert into mootdx_stock_kline" in sql.lower())
    assert result["inserted"] == {"mootdx_stock_kline": 1}
    assert len(rows[0]) == 14
    assert rows[0][10] == "baostock"
    assert source.calls == ["login", "logout"]
    assert any(
        row[5] == "succeeded" and row[2] == "mootdx_daily_gap_repair"
        for sql, values in client.inserts
        if "insert into mootdx_ingestion_runs" in sql.lower()
        for row in values
    )


def test_repair_daily_gaps_rejects_unavailable_evidence_before_opening_baostock() -> None:
    from src.data.mootdx_clickhouse_sync import repair_mootdx_daily_gaps

    target_date = date(2026, 7, 20)
    client = AvailableGapEvidenceClickHouse([("000001.SZ", target_date, "no_data")])
    source = SessionBaostockBars(pd.DataFrame())

    with pytest.raises(ValueError, match="latest available Baostock evidence"):
        repair_mootdx_daily_gaps(
            client=client,
            baostock_source=source,
            items=[SimpleNamespace(symbol="000001.SZ", start_date=target_date, end_date=target_date, trade_dates=[target_date])],
        )

    assert source.calls == []
    assert not any("insert into mootdx_stock_kline" in sql.lower() for sql, _ in client.inserts)


def test_repair_daily_gaps_reuses_one_baostock_session_for_multiple_items() -> None:
    from src.data.mootdx_clickhouse_sync import repair_mootdx_daily_gaps

    target_date = date(2026, 7, 20)
    client = AvailableGapEvidenceClickHouse([
        ("000001.SZ", target_date, "available"),
        ("000002.SZ", target_date, "available"),
    ])
    source = SessionBaostockBars({
        "000001.SZ": pd.DataFrame([{
            "date": target_date, "symbol": "000001.SZ", "open": 10.1, "high": 10.8,
            "low": 10.0, "close": 10.5, "volume": 100, "amount": 1234.5, "tradestatus": 1,
        }]),
        "000002.SZ": pd.DataFrame([{
            "date": target_date, "symbol": "000002.SZ", "open": 20.1, "high": 20.8,
            "low": 20.0, "close": 20.5, "volume": 200, "amount": 2234.5, "tradestatus": 1,
        }]),
    })

    result = repair_mootdx_daily_gaps(
        client=client,
        baostock_source=source,
        items=[
            SimpleNamespace(symbol="000001.SZ", start_date=target_date, end_date=target_date, trade_dates=[target_date]),
            SimpleNamespace(symbol="000002.SZ", start_date=target_date, end_date=target_date, trade_dates=[target_date]),
        ],
    )

    assert result["inserted"] == {"mootdx_stock_kline": 2}
    assert source.calls == ["login", "logout"]


def test_repair_daily_gaps_marks_ingestion_audit_failed_when_write_fails() -> None:
    from src.data.mootdx_clickhouse_sync import repair_mootdx_daily_gaps

    class FailingRepairClient(AvailableGapEvidenceClickHouse):
        def execute(self, sql: str, params=None):
            if "insert into mootdx_stock_kline" in sql.lower():
                raise RuntimeError("stock kline write failed")
            return super().execute(sql, params)

    target_date = date(2026, 7, 20)
    client = FailingRepairClient([("000001.SZ", target_date, "available")])
    source = SessionBaostockBars(pd.DataFrame([{
        "date": target_date, "symbol": "000001.SZ", "open": 10.1, "high": 10.8,
        "low": 10.0, "close": 10.5, "volume": 100, "amount": 1234.5, "tradestatus": 1,
    }]))

    with pytest.raises(RuntimeError, match="stock kline write failed"):
        repair_mootdx_daily_gaps(
            client=client,
            baostock_source=source,
            items=[SimpleNamespace(symbol="000001.SZ", start_date=target_date, end_date=target_date, trade_dates=[target_date])],
        )

    ingestion_rows = [
        row
        for sql, values in client.inserts
        if "insert into mootdx_ingestion_runs" in sql.lower()
        for row in values
    ]
    assert ingestion_rows[-1][5] == "failed"
    assert ingestion_rows[-1][4] is not None
    assert "stock kline write failed" in ingestion_rows[-1][7]


def test_ensure_mootdx_tables_creates_only_prefixed_tables() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    joined = "\n".join(client.sql)
    assert "create table if not exists mootdx_sync_runs" in joined
    assert "create table if not exists mootdx_stock_catalog" in joined
    assert "is_active UInt8 default 1" in joined
    assert "alter table mootdx_stock_catalog add column if not exists is_active" in joined
    assert "create table if not exists mootdx_quote_snapshots" in joined
    assert "create table if not exists mootdx_stock_kline" in joined
    assert "create table if not exists mootdx_index_kline" in joined
    assert "create table if not exists stocks (" not in joined
    assert "create table if not exists daily_kline" not in joined
    assert "create table if not exists minute5_kline" not in joined


def test_ensure_mootdx_tables_migrates_raw_tables_and_creates_ingestion_audit() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    joined = " ".join("\n".join(client.sql).lower().split())
    assert "create table if not exists mootdx_ingestion_runs" in joined
    assert "ingest_seq uint64" in joined
    assert "alter table mootdx_stock_kline add column if not exists ingest_seq uint64 default 0" in joined
    assert "alter table mootdx_xdxr add column if not exists ingest_seq uint64 default 0" not in joined


def test_ensure_mootdx_tables_does_not_remove_missing_ingestion_run_ttl() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    class NoTtlClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            super().execute(sql, params)
            if "select create_table_query from system.tables" in sql.lower():
                return [("CREATE TABLE mootdx_ingestion_runs ENGINE = ReplacingMergeTree(version)",)]
            return []

    client = NoTtlClient()
    ensure_mootdx_tables(client)

    assert not any("alter table mootdx_ingestion_runs remove ttl" in sql.lower() for sql in client.sql)


def test_ensure_mootdx_tables_creates_append_only_xdxr_versions_and_current_view() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    joined = " ".join("\n".join(client.sql).lower().split())
    assert "create table if not exists mootdx_xdxr_event_versions" in joined
    assert "create table if not exists mootdx_xdxr_symbol_observations" in joined
    assert "create view if not exists mootdx_xdxr_current" in joined
    assert "argmax( tuple(" in joined
    assert "engine = mergetree" in joined


def test_xdxr_current_view_selects_whole_latest_tuple_including_nulls() -> None:
    from src.data.mootdx_clickhouse_sync import MOOTDX_XDXR_CURRENT_VIEW_SQL

    sql = " ".join(MOOTDX_XDXR_CURRENT_VIEW_SQL.lower().split())
    assert "argmax( tuple( version.fenhong, version.peigujia, version.songzhuangu, version.peigu, version.suogu" in sql
    assert "argmax(fenhong" not in sql


def test_sync_assigns_one_ingest_sequence_to_daily_kline_and_xdxr_rows() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = IngestionSequenceClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily", "xdxr"],
        ensure_tables=False,
    )

    kline_rows = next(rows for sql, rows in client.inserts if "insert into mootdx_stock_kline" in sql.lower())
    xdxr_rows = next(rows for sql, rows in client.inserts if "insert into mootdx_xdxr_event_versions" in sql.lower())
    assert result["ingest_seq"] > 0
    assert {row[-1] for row in kline_rows} == {result["ingest_seq"]}
    assert {row[0] for row in xdxr_rows} == {result["ingest_seq"]}


def test_sync_ingest_sequences_are_monotonic_across_runs() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = IngestionSequenceClickHouse()
    first = sync_mootdx_offline_data(
        client=client, source=FakeSource(), symbols=["000001.SZ"], tasks=["xdxr"], ensure_tables=False,
    )
    second = sync_mootdx_offline_data(
        client=client, source=FakeSource(), symbols=["000001.SZ"], tasks=["xdxr"], ensure_tables=False,
    )

    assert second["ingest_seq"] == first["ingest_seq"] + 1


def test_failed_ingestion_run_advances_the_settled_boundary_without_becoming_input() -> None:
    from src.data.mootdx_clickhouse_sync import _latest_settled_ingest_seq, sync_mootdx_offline_data

    client = IngestionSequenceClickHouse()
    succeeded = sync_mootdx_offline_data(
        client=client, source=FakeSource(), symbols=["000001.SZ"], tasks=["xdxr"], ensure_tables=False,
    )
    failed = sync_mootdx_offline_data(
        client=client, source=FakeSource(), symbols=["000001.SZ"], tasks=["not_a_task"], ensure_tables=False,
    )

    ingestion_rows = [
        row
        for sql, rows in client.inserts
        if "insert into mootdx_ingestion_runs" in sql.lower()
        for row in rows
    ]
    assert failed["failed"]
    assert any(row[0] == failed["ingest_seq"] and row[5] == "failed" for row in ingestion_rows)
    assert _latest_settled_ingest_seq(client) == failed["ingest_seq"]


@pytest.mark.parametrize("first_status", ["succeeded", "failed"])
def test_settled_boundary_waits_for_lower_sequence_before_advancing(first_status: str) -> None:
    from src.data.mootdx_clickhouse_sync import _latest_settled_ingest_seq, _write_ingestion_run_row

    client = IngestionSequenceClickHouse()
    started_at = datetime(2026, 7, 16, 12, 0, 0)
    _write_ingestion_run_row(
        client, ingest_seq=1, run_id="one", task_key="sync", started_at=started_at,
        finished_at=None, status="running", row_count=0, error="", version=1,
    )
    _write_ingestion_run_row(
        client, ingest_seq=2, run_id="two", task_key="sync", started_at=started_at,
        finished_at=started_at, status="succeeded", row_count=1, error="", version=2,
    )

    assert _latest_settled_ingest_seq(client) == 0

    _write_ingestion_run_row(
        client, ingest_seq=1, run_id="one", task_key="sync", started_at=started_at,
        finished_at=started_at, status=first_status, row_count=0, error="" if first_status == "succeeded" else "failed", version=2,
    )
    assert _latest_settled_ingest_seq(client) == 2


def test_sync_marks_allocated_sequence_failed_when_symbol_resolution_raises() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class BrokenCatalogSource(FakeSource):
        def fetch_stock_list(self):
            raise RuntimeError("catalog unavailable")

    client = IngestionSequenceClickHouse()
    with pytest.raises(RuntimeError, match="catalog unavailable"):
        sync_mootdx_offline_data(
            client=client,
            source=BrokenCatalogSource(),
            tasks=["xdxr"],
            ensure_tables=False,
        )

    ingestion_rows = [
        row
        for sql, rows in client.inserts
        if "insert into mootdx_ingestion_runs" in sql.lower()
        for row in rows
    ]
    assert ingestion_rows[-1][5] == "failed"
    assert ingestion_rows[-1][4] is not None
    assert "catalog unavailable" in ingestion_rows[-1][7]


def test_ensure_mootdx_tables_creates_daily_gap_audits() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    assert any("create table if not exists mootdx_daily_gap_verifications" in sql.lower() for sql in client.sql)
    assert any("create table if not exists mootdx_daily_gap_reviews" in sql.lower() for sql in client.sql)


def test_insert_catalog_rows_uses_explicit_lifecycle_column_order() -> None:
    from src.data.mootdx_clickhouse_sync import _insert_rows

    client = FakeClickHouse()
    _insert_rows(
        client,
        "mootdx_stock_catalog",
        [(datetime(2026, 7, 15), 0, "000001.SZ", "000001", "平安银行", 0, 1, 0, None, None, None, "mootdx", "{}")],
    )

    sql, rows = client.inserts[0]
    assert "insert into mootdx_stock_catalog (captured_at, market, symbol, code, name, is_st, is_active" in sql.lower()
    assert rows[0][6:8] == (1, 0)


def test_ensure_mootdx_tables_makes_xdxr_numeric_fields_nullable() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    joined = "\n".join(client.sql).lower()
    assert "fenhong nullable(float64)" in joined
    assert "suogu nullable(float64)" in joined
    assert not any("alter table mootdx_xdxr modify column" in sql.lower() for sql in client.sql)


def test_ensure_mootdx_tables_creates_daily_xdxr_events_view() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    view_sql = "\n".join(sql for sql in client.sql if "mootdx_daily_xdxr_events_view" in sql).lower()
    assert "create or replace view mootdx_daily_xdxr_events_view" in view_sql
    assert "mootdx_stock_kline final" in view_sql
    assert "mootdx_xdxr_current" in view_sql
    assert "mootdx_xdxr final" not in view_sql
    assert "groupuniqarray(category)" in view_sql
    assert "countif(category = 1)" in view_sql
    assert "k.symbol = e.symbol and k.trade_date = e.event_date" in view_sql


def test_ensure_mootdx_tables_creates_xdxr_symbol_audit_with_array_columns_and_ttl() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    audit_sql = next(sql.lower() for sql in client.sql if "create table if not exists mootdx_xdxr_symbol_runs" in sql.lower())
    assert "raw_columns array(string)" in audit_sql
    assert "ttl requested_at + interval 365 day delete" in audit_sql
    assert any(
        "alter table mootdx_xdxr_symbol_runs modify ttl requested_at + interval 365 day delete" in sql.lower()
        for sql in client.sql
    )


def test_ensure_mootdx_tables_migrates_legacy_xdxr_audit_string_column_without_data_loss() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    class LegacyAuditClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            super().execute(sql, params)
            if "from system.columns" in sql.lower():
                return [("String",)]
            return []

    client = LegacyAuditClient()
    ensure_mootdx_tables(client)

    sql = "\n".join(client.sql).lower()
    assert "rename column raw_columns to raw_columns_json" in sql
    assert "add column if not exists raw_columns array(string) default []" in sql


def test_ensure_mootdx_tables_adds_typed_xdxr_audit_column_after_interrupted_migration() -> None:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = FakeClickHouse()
    ensure_mootdx_tables(client)

    assert any(
        "alter table mootdx_xdxr_symbol_runs add column if not exists raw_columns array(string) default []" in sql.lower()
        for sql in client.sql
    )


def test_daily_sync_leaves_mootdx_miss_for_controlled_verification() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=EmptyDailySource(),
        baostock_source=BaostockBars(pd.DataFrame([{
            "date": date(2026, 6, 24), "symbol": "000001.SZ", "open": 10.1, "high": 10.8,
            "low": 10.0, "close": 10.5, "volume": 100, "amount": 1234.5, "tradestatus": 1,
        }])),
        symbols=["000001.SZ"],
        trade_date=date(2026, 6, 24),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert not any("insert into mootdx_stock_kline" in sql.lower() for sql, _ in client.inserts)
    assert not any("insert into mootdx_daily_gap_verifications" in sql.lower() for sql, _ in client.inserts)
    assert result["diagnostics"]["stock_kline_daily"]["empty_symbols_count"] == 1


def test_daily_sync_does_not_call_baostock_for_empty_mootdx_result() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class ExplodingBaostock:
        def fetch_daily_bars(self, *_args, **_kwargs):
            raise AssertionError("primary daily sync must not invoke Baostock")

    result = sync_mootdx_offline_data(
        client=FakeClickHouse(),
        source=EmptyDailySource(),
        baostock_source=ExplodingBaostock(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 6, 24),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["empty_symbols_count"] == 1
    assert daily["baostock"] == {"available": 0, "no_data": 0, "error": 0}


def test_daily_sync_does_not_create_baostock_evidence() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    no_data_client = FakeClickHouse()
    no_data_result = sync_mootdx_offline_data(
        client=no_data_client, source=EmptyDailySource(), baostock_source=BaostockBars(), symbols=["000001.SZ"],
        trade_date=date(2026, 6, 24), tasks=["stock_kline_daily"], ensure_tables=False,
    )
    assert not any("insert into mootdx_daily_gap_verifications" in sql.lower() for sql, _ in no_data_client.inserts)
    assert no_data_result["diagnostics"]["stock_kline_daily"]["known_no_data_symbols_count"] == 0


def test_daily_sync_does_not_mark_mootdx_miss_as_no_data() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FakeClickHouse()
    sync_mootdx_offline_data(
        client=client,
        source=EmptyDailySource(),
        baostock_source=BaostockBars(pd.DataFrame([{
            "date": date(2026, 6, 24), "symbol": "000524.SZ", "open": 8.95, "high": 8.95,
            "low": 8.95, "close": 8.95, "volume": 0, "amount": None, "tradestatus": 0,
        }])),
        symbols=["000524.SZ"],
        trade_date=date(2026, 6, 24),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert not any("insert into mootdx_stock_kline" in sql.lower() for sql, _ in client.inserts)
    assert not any("insert into mootdx_daily_gap_verifications" in sql.lower() for sql, _ in client.inserts)


def test_sync_default_tasks_writes_only_mootdx_tables() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        frequencies=["5m", "daily"],
        tasks=[
            "stock_catalog",
            "quote_snapshot",
            "stock_kline_daily",
            "stock_kline_intraday",
            "index_kline",
            "xdxr",
            "finance_snapshot",
        ],
        ensure_tables=False,
    )

    inserted_sql = "\n".join(sql for sql, _ in client.inserts)
    assert "insert into mootdx_stock_catalog" in inserted_sql
    assert "insert into mootdx_quote_snapshots" in inserted_sql
    assert "insert into mootdx_stock_kline" in inserted_sql
    assert "insert into mootdx_index_kline" in inserted_sql
    assert "insert into mootdx_xdxr" in inserted_sql
    assert "insert into mootdx_finance_snapshot" in inserted_sql
    assert "insert into daily_kline" not in inserted_sql
    assert "insert into minute5_kline" not in inserted_sql
    assert result["inserted"]["mootdx_stock_kline"] >= 2


def test_sync_extended_probe_tasks_write_probe_tables() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class ExtendedSource(FakeSource):
        def fetch_minutes(self, symbol, trade_date):
            return pd.DataFrame([{"price": 10.1, "vol": 100, "volume": 100}])

        def fetch_realtime_minute(self, symbol):
            return pd.DataFrame([{"price": 10.2, "vol": 120, "volume": 120}])

        def fetch_transactions(self, symbol, trade_date=None, start=0, offset=800):
            return pd.DataFrame([{"price": 10.2, "vol": 120, "volume": 120, "amount": 1224.0}])

        def fetch_f10_catalog(self, symbol):
            return pd.DataFrame([{"title": "最新提示"}])

        def fetch_f10_detail(self, symbol, title):
            return "公司经营正常"

        def fetch_affair_files(self):
            return [{"filename": "gpcw20260331.zip", "hash": "abc", "filesize": 123}]

    client = FakeClickHouse()
    sync_mootdx_offline_data(
        client=client,
        source=ExtendedSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=[
            "minutes_probe",
            "realtime_minute_probe",
            "transaction_probe",
            "historical_transaction_probe",
            "f10_catalog_probe",
            "f10_detail_probe",
            "affair_file_list_probe",
        ],
        ensure_tables=False,
    )

    inserted_sql = "\n".join(sql for sql, _ in client.inserts)
    assert "insert into mootdx_minutes" in inserted_sql
    assert "insert into mootdx_transactions" in inserted_sql
    assert "insert into mootdx_f10_catalog" in inserted_sql
    assert "insert into mootdx_f10_detail" in inserted_sql
    assert "insert into mootdx_affair_files" in inserted_sql


def test_insert_kline_rows_batches_by_partition() -> None:
    from src.data.mootdx_clickhouse_sync import _insert_rows

    client = FakeClickHouse()
    rows = [
        (pd.Timestamp("2026-07-09 15:00").to_pydatetime(), date(2026, 7, 9), "daily", "000001.SH"),
        (pd.Timestamp("2026-07-10 15:00").to_pydatetime(), date(2026, 7, 10), "daily", "000001.SH"),
        (pd.Timestamp("2026-07-10 09:35").to_pydatetime(), date(2026, 7, 10), "5m", "000001.SH"),
    ]

    _insert_rows(client, "mootdx_index_kline", rows)

    assert [len(params) for _, params in client.inserts] == [1, 1, 1]


class _CatalogClient:
    """Fake ClickHouse that returns canned latest catalog rows for SELECTs."""

    def __init__(self, latest_rows: list[tuple]) -> None:
        self.sql: list[str] = []
        self.inserts: list[tuple[str, list[tuple]]] = []
        self._latest_rows = latest_rows

    def execute(self, sql: str, params=None):
        self.sql.append(sql)
        if "insert into" in sql.lower():
            self.inserts.append((sql, params or []))
            return []
        return self._latest_rows


def test_stock_catalog_skips_unchanged_symbols() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    # existing latest matches FakeSource exactly (market SZ=0, code, name, is_st=0)
    client = _CatalogClient([("000001.SZ", 0, "000001", "平安银行", 0)])
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    assert result["inserted"].get("mootdx_stock_catalog", 0) == 0
    assert not any("mootdx_stock_catalog" in sql for sql, _ in client.inserts)
    assert not any("optimize" in s.lower() for s in client.sql)


def test_stock_catalog_inserts_changed_symbols() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    # existing name differs from FakeSource ("平安银行")
    client = _CatalogClient([("000001.SZ", 0, "000001", "旧名称", 0)])
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    assert result["inserted"]["mootdx_stock_catalog"] == 1
    assert any("optimize" in s.lower() and "mootdx_stock_catalog" in s for s in client.sql)


def test_stock_catalog_normalizes_numeric_source_codes_before_insert() -> None:
    from src.data.models import StockInfo
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class NumericCodeSource(FakeSource):
        def fetch_stock_list(self):
            return [StockInfo(symbol="001234.SZ", code=1234, name="测试新股")]

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=NumericCodeSource(),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    assert result["failed"] == {}
    catalog_insert = next(params for sql, params in client.inserts if "insert into mootdx_stock_catalog" in sql.lower())
    assert catalog_insert[0][3] == "1234"


def test_stock_catalog_uses_source_as_authoritative_pool_and_reports_changes() -> None:
    from src.data.models import StockInfo
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "argmax(market, captured_at), argmax(is_st" in sql.lower():
                return [("600001.SH", 1, 0)]
            if "argmax(market, captured_at), argmax(code" in sql.lower():
                return [("600001.SH", 1, "600001", "浦发银行", 0)]
            return []

    class Source(FakeSource):
        def fetch_stock_list(self):
            return [
                StockInfo(symbol="001234.SZ", code="001234", name="新上市"),
                StockInfo(symbol="600001.SH", code="600001", name="浦发银行"),
            ]

    client = CatalogClient()
    result = sync_mootdx_offline_data(
        client=client,
        source=Source(),
        trade_date=date(2026, 7, 9),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    catalog_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_stock_catalog" in sql.lower()
        for row in params
    ]
    assert [row[2] for row in catalog_rows] == ["001234.SZ"]
    assert catalog_rows[0][1] == 0
    assert result["diagnostics"]["stock_catalog"] == {
        "source_symbols": 2,
        "inserted_symbols": 1,
        "new_symbols": 1,
        "changed_symbols": 0,
        "removed_symbols": 0,
        "dormant_symbols": 0,
        "st_changed_symbols": 0,
        "audit": {
            "status": "degraded",
            "reasons": ["catalog_count_changed"],
        },
    }


def test_stock_catalog_writes_append_only_change_events() -> None:
    from src.data.models import StockInfo
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "argmax(market, captured_at), argmax(is_st" in sql.lower():
                return [("000001.SZ", 0, 0), ("000002.SZ", 0, 0)]
            if "argmax(market, captured_at), argmax(code" in sql.lower():
                return [
                    ("000001.SZ", 0, "000001", "旧名称", 0),
                    ("000002.SZ", 0, "000002", "已移除", 0),
                ]
            return []

    class Source(FakeSource):
        def fetch_stock_list(self):
            return [
                StockInfo(symbol="000001.SZ", code="000001", name="*ST新名称", is_st=True),
                StockInfo(symbol="000003.SZ", code="000003", name="新增股票"),
            ]

    client = CatalogClient()
    sync_mootdx_offline_data(
        client=client,
        source=Source(),
        trade_date=date(2026, 7, 9),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    event_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_catalog_change_events" in sql.lower()
        for row in params
    ]
    assert {row[2] for row in event_rows} == {"added", "name_changed", "st_changed"}
    assert {row[1] for row in event_rows} == {"000001.SZ", "000003.SZ"}


def test_stock_catalog_marks_second_successive_missing_symbol_dormant() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "argmax(market, captured_at), argmax(code" in sql.lower():
                return [("000002.SZ", 0, "000002", "观察中", 0, 1, 1)]
            return []

    class Source(FakeSource):
        def fetch_stock_list(self):
            from src.data.models import StockInfo

            return [StockInfo(symbol="000001.SZ", code="000001", name="仍在目录")]

    client = CatalogClient()
    result = sync_mootdx_offline_data(
        client=client,
        source=Source(),
        trade_date=date(2026, 7, 9),
        tasks=["stock_catalog"],
        ensure_tables=False,
    )

    catalog_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_stock_catalog" in sql.lower()
        for row in params
    ]
    dormant_row = next(row for row in catalog_rows if row[2] == "000002.SZ")
    assert dormant_row[6:8] == (0, 2)
    assert result["diagnostics"]["stock_catalog"]["dormant_symbols"] == 1


def test_daily_catalog_pool_excludes_dormant_symbols() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogPoolClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_stock_catalog" in sql.lower():
                return [("000001.SZ", 0, 0, 1), ("000002.SZ", 0, 0, 0)]
            return []

    class Source(FakeSource):
        def __init__(self) -> None:
            self.daily_symbols: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_symbols.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = Source()
    sync_mootdx_offline_data(
        client=CatalogPoolClient(),
        source=source,
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert source.daily_symbols == ["000001.SZ"]


def test_stock_kline_daily_retries_empty_symbol_with_larger_offsets() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class RetryDailySource(FakeSource):
        def __init__(self) -> None:
            self.daily_calls: list[tuple[str, int | None]] = []

        def fetch_stock_list(self):
            from src.data.models import StockInfo

            return [
                StockInfo(symbol="000001.SZ", code="000001", name="平安银行"),
                StockInfo(symbol="000002.SZ", code="000002", name="万科A"),
            ]

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_calls.append((symbol, offset))
            if symbol == "000002.SZ" and offset in {5, 20}:
                return pd.DataFrame()
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = RetryDailySource()
    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ", "000002.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert source.daily_calls == [
        ("000001.SZ", 5),
        ("000002.SZ", 5),
        ("000002.SZ", 20),
        ("000002.SZ", 800),
    ]
    assert result["inserted"]["mootdx_stock_kline"] == 2
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["target_symbols"] == 2
    assert daily["retry_success_count"] == 1
    assert daily["failed_symbols_count"] == 0
    assert daily["coverage_rate"] == 1.0
    assert any("optimize table mootdx_stock_kline partition" in sql.lower() for sql in client.sql)


def test_stock_kline_daily_records_phase_timings_in_existing_diagnostics() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    result = sync_mootdx_offline_data(
        client=FakeClickHouse(),
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
        progress=lambda *_args, **_kwargs: None,
    )

    timings = result["diagnostics"]["stock_kline_daily"]["timings"]
    assert timings["fetch_calls"] == 1
    assert timings["progress_calls"] >= 2
    for name in ("fetch_seconds", "normalize_seconds", "progress_seconds", "insert_seconds", "optimize_seconds"):
        assert isinstance(timings[name], float)
        assert timings[name] >= 0.0


def test_stock_kline_daily_records_failed_symbols_without_failing_task() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class FailingDailySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            if symbol == "000002.SZ":
                raise TimeoutError("tdx timeout")
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FailingDailySource(),
        symbols=["000001.SZ", "000002.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert result["failed"] == {}
    assert result["inserted"]["mootdx_stock_kline"] == 1
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["target_symbols"] == 2
    assert daily["failed_symbols_count"] == 1
    assert daily["failed_symbols_sample"][0]["symbol"] == "000002.SZ"
    assert daily["failed_symbols_sample"][0]["final_status"] == "failed"
    assert daily["coverage_rate"] == 0.5


def test_stock_kline_daily_drops_invalid_ohlc_rows() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class InvalidDailySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            return pd.DataFrame([
                {
                    "date": date(2026, 7, 9),
                    "open": 10.0,
                    "high": 9.0,
                    "low": 8.0,
                    "close": 10.5,
                    "volume": 100,
                    "amount": 1000.0,
                    "symbol": symbol,
                }
            ])

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=InvalidDailySource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert result["inserted"].get("mootdx_stock_kline", 0) == 0
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["dropped_rows"] == 1
    assert daily["inserted_rows"] == 0
    assert daily["coverage_rate"] == 0.0


def test_stock_kline_daily_uses_latest_catalog_pool_when_symbols_not_provided() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogPoolClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_stock_catalog" in sql.lower():
                return [
                    ("000001.SZ", 0, 0),
                    ("000002.SZ", 0, 0),
                    ("600000.SH", 1, 0),
                    ("688001.SH", 1, 1),
                    ("830001.BJ", 2, 0),
                ]
            return []

    class CatalogDailySource(FakeSource):
        def __init__(self) -> None:
            self.stock_list_calls = 0
            self.daily_symbols: list[str] = []

        def fetch_stock_list(self):
            self.stock_list_calls += 1
            return super().fetch_stock_list()

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_symbols.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = CatalogDailySource()
    client = CatalogPoolClient()
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert source.stock_list_calls == 0
    assert source.daily_symbols == ["000001.SZ", "000002.SZ", "600000.SH"]
    assert result["symbols"] == ["000001.SZ", "000002.SZ", "600000.SH"]


def test_xdxr_uses_catalog_pool_including_st_and_inactive_without_widening_daily_pool() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class CatalogPoolClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_stock_catalog" in sql.lower():
                return [
                    ("000001.SZ", 0, 0, 1),
                    ("002598.SZ", 0, 1, 1),
                    ("000004.SZ", 0, 0, 0),
                ]
            return []

    class HistoricalXdxrSource(FakeSource):
        def __init__(self) -> None:
            self.daily_symbols: list[str] = []
            self.xdxr_symbols: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_symbols.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

        def fetch_xdxr(self, symbol):
            self.xdxr_symbols.append(symbol)
            return pd.DataFrame()

    source = HistoricalXdxrSource()
    sync_mootdx_offline_data(
        client=CatalogPoolClient(),
        source=source,
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily", "xdxr"],
        ensure_tables=False,
    )

    assert source.daily_symbols == ["000001.SZ"]
    assert source.xdxr_symbols == ["000001.SZ", "002598.SZ", "000004.SZ"]


def test_stock_kline_daily_skips_symbols_marked_no_data() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class StatusClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_symbol_data_status" in sql.lower():
                return [("000002.SZ", "no_data")]
            return []

    class DailySource(FakeSource):
        def __init__(self) -> None:
            self.daily_symbols: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_symbols.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = DailySource()
    client = StatusClient()
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ", "000002.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert source.daily_symbols == ["000001.SZ"]
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["skipped_no_data_symbols_count"] == 1
    assert daily["skipped_no_data_symbols_sample"] == ["000002.SZ"]
    assert result["inserted"]["mootdx_stock_kline"] == 1


def test_daily_no_data_status_only_skips_the_verified_trade_date() -> None:
    from src.data.mootdx_clickhouse_sync import _should_skip_daily_symbol

    record = {
        "status": "no_data",
        "no_data_trade_date": date(2026, 7, 1),
    }

    assert _should_skip_daily_symbol(record, trade_date=date(2026, 7, 1)) is True
    assert _should_skip_daily_symbol(record, trade_date=date(2026, 7, 10)) is False


def test_stock_kline_daily_keeps_empty_all_offsets_unresolved() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class EmptyDailySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            return pd.DataFrame()

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=EmptyDailySource(),
        symbols=["301583.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    status_inserts = [
        params
        for sql, params in client.inserts
        if "insert into mootdx_symbol_data_status" in sql.lower()
    ]
    assert result["inserted"].get("mootdx_stock_kline", 0) == 0
    assert not status_inserts
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["new_no_data_symbols_count"] == 0
    assert daily["known_no_data_symbols_count"] == 0
    assert daily["empty_symbols_sample"] == ["301583.SZ"]


def test_stock_kline_daily_keeps_invalid_mootdx_rows_unresolved() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class InvalidDailySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            return pd.DataFrame([{
                "datetime": datetime(2026, 7, 9), "symbol": symbol, "open": 10.0,
                "high": 9.0, "low": 8.0, "close": 9.5, "volume": 100, "amount": 1000.0,
            }])

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=InvalidDailySource(),
        symbols=["301583.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    assert not any("insert into mootdx_symbol_data_status" in sql.lower() for sql, _ in client.inserts)
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["new_no_data_symbols_count"] == 0
    assert daily["empty_symbols_sample"] == ["301583.SZ"]


def test_stock_kline_daily_records_successful_symbols_as_active_status() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    status_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_symbol_data_status" in sql.lower()
        for row in params
    ]
    assert result["inserted"]["mootdx_stock_kline"] == 1
    assert any(row[0] == "000001.SZ" and row[2] == "active" and row[3] == "daily_bar_loaded" for row in status_rows)
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["active_status_updates_count"] == 1


def test_stock_kline_daily_records_failed_symbols_as_temporary_failed_status() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class FailingDailySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            if symbol == "000002.SZ":
                raise TimeoutError("tdx timeout")
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FailingDailySource(),
        symbols=["000001.SZ", "000002.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    status_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_symbol_data_status" in sql.lower()
        for row in params
    ]
    assert result["failed"] == {}
    assert any(row[0] == "000002.SZ" and row[2] == "temporary_failed" and row[3] == "fetch_error" for row in status_rows)
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["temporary_failed_status_updates_count"] == 1


def test_stock_kline_daily_preserves_failure_history_and_rechecks_expired_no_data() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    first_failure = datetime(2026, 7, 1, 15, 0)
    stale_no_data = datetime(2026, 6, 1, 15, 0)

    class StatusClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_symbol_data_status" in sql.lower():
                return [
                    ("000002.SZ", "temporary_failed", first_failure, first_failure, 2, None),
                    ("000003.SZ", "no_data", stale_no_data, stale_no_data, 0, None),
                ]
            return []

    class Source(FakeSource):
        def __init__(self) -> None:
            self.requested: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.requested.append(symbol)
            if symbol == "000002.SZ":
                raise TimeoutError("tdx timeout")
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    client = StatusClient()
    source = Source()
    sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000002.SZ", "000003.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
    )

    status_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_symbol_data_status" in sql.lower()
        for row in params
    ]
    failed_row = next(row for row in status_rows if row[0] == "000002.SZ")
    active_row = next(row for row in status_rows if row[0] == "000003.SZ")
    assert source.requested == ["000002.SZ", "000002.SZ", "000002.SZ", "000003.SZ"]
    assert failed_row[4] == first_failure
    assert failed_row[6] == 3
    assert active_row[4] == stale_no_data
    assert active_row[6] == 0


def test_stock_kline_daily_can_recheck_symbols_marked_no_data() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class StatusClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_symbol_data_status" in sql.lower():
                return [("000001.SZ", "no_data")]
            return []

    class DailySource(FakeSource):
        def __init__(self) -> None:
            self.daily_symbols: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_symbols.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = DailySource()
    result = sync_mootdx_offline_data(
        client=StatusClient(),
        source=source,
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
        recheck_no_data=True,
    )

    assert source.daily_symbols == ["000001.SZ"]
    assert result["inserted"]["mootdx_stock_kline"] == 1
    assert result["diagnostics"]["stock_kline_daily"]["skipped_no_data_symbols_count"] == 0


def test_daily_reconciliation_requests_only_symbols_missing_from_trade_date() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class KlineClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "insert into" in sql.lower():
                self.inserts.append((sql, params or []))
                return []
            if "from mootdx_stock_kline final" in sql.lower():
                return [("000001.SZ",)]
            return []

    class Source(FakeSource):
        def __init__(self) -> None:
            self.requested: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.requested.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = Source()
    result = sync_mootdx_offline_data(
        client=KlineClient(),
        source=source,
        symbols=["000001.SZ", "000002.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        daily_reconcile=True,
        ensure_tables=False,
    )

    assert source.requested == ["000002.SZ"]
    assert result["diagnostics"]["stock_kline_daily"]["reconciliation"] == {
        "candidate_symbols": 2,
        "missing_symbols": 1,
        "missing_symbols_sample": ["000002.SZ"],
    }
    assert result["diagnostics"]["stock_kline_daily"]["audit"] == {
        "status": "healthy",
        "reasons": [],
    }


def test_daily_reconciliation_treats_known_no_data_symbols_as_resolved() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class KlineClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            if "from mootdx_symbol_data_status" in sql.lower():
                return [("000001.SZ", "no_data")]
            return []

    class Source(FakeSource):
        def __init__(self) -> None:
            self.requested: list[str] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.requested.append(symbol)
            return super().fetch_bars(symbol, start, end, frequency, offset=offset)

    source = Source()
    result = sync_mootdx_offline_data(
        client=KlineClient(),
        source=source,
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        daily_reconcile=True,
        ensure_tables=False,
    )

    daily = result["diagnostics"]["stock_kline_daily"]
    assert source.requested == []
    assert daily["requested_symbols"] == 0
    assert daily["skipped_no_data_symbols_count"] == 1
    assert daily["coverage_rate"] == 1.0
    assert daily["audit"] == {"status": "healthy", "reasons": []}


def test_daily_reconciliation_empty_business_gap_does_not_fail_audit() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class KlineClient(FakeClickHouse):
        def execute(self, sql: str, params=None):
            self.sql.append(sql)
            return []

    class EmptySource(FakeSource):
        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            return pd.DataFrame()

    result = sync_mootdx_offline_data(
        client=KlineClient(),
        source=EmptySource(),
        symbols=["301717.SZ"],
        trade_date=date(2026, 8, 10),
        tasks=["stock_kline_daily"],
        daily_reconcile=True,
        ensure_tables=False,
    )

    assert result["diagnostics"]["stock_kline_daily"]["coverage_rate"] == 0.0
    assert result["diagnostics"]["stock_kline_daily"]["audit"] == {"status": "healthy", "reasons": []}


def test_stock_kline_daily_backfill_fetches_once_and_filters_date_range() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class BackfillSource(FakeSource):
        def __init__(self) -> None:
            self.daily_calls: list[tuple[str, int | None]] = []

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            self.daily_calls.append((symbol, offset))
            return pd.DataFrame([
                {
                    "date": date(2026, 7, 7),
                    "open": 9.8,
                    "high": 10.0,
                    "low": 9.7,
                    "close": 9.9,
                    "volume": 90,
                    "amount": 900.0,
                    "symbol": symbol,
                },
                {
                    "date": date(2026, 7, 8),
                    "open": 10.0,
                    "high": 10.3,
                    "low": 9.9,
                    "close": 10.2,
                    "volume": 100,
                    "amount": 1000.0,
                    "symbol": symbol,
                },
                {
                    "date": date(2026, 7, 9),
                    "open": 10.2,
                    "high": 10.8,
                    "low": 10.1,
                    "close": 10.5,
                    "volume": 120,
                    "amount": 1200.0,
                    "symbol": symbol,
                },
            ])

    source = BackfillSource()
    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        trade_date=date(2026, 7, 9),
        tasks=["stock_kline_daily"],
        ensure_tables=False,
        daily_mode="backfill",
        daily_offset=800,
        start_date=date(2026, 7, 8),
        end_date=date(2026, 7, 9),
    )

    assert source.daily_calls == [("000001.SZ", 800)]
    assert result["inserted"]["mootdx_stock_kline"] == 2
    inserted_rows = [
        row
        for sql, params in client.inserts
        if "insert into mootdx_stock_kline" in sql.lower()
        for row in params
    ]
    assert [row[1] for row in inserted_rows] == [date(2026, 7, 8), date(2026, 7, 9)]
    daily = result["diagnostics"]["stock_kline_daily"]
    assert daily["mode"] == "backfill"
    assert daily["daily_offset"] == 800
    assert daily["start_date"] == "2026-07-08"
    assert daily["end_date"] == "2026-07-09"
    assert daily["inserted_rows"] == 2
    optimize_sql = [sql.lower() for sql in client.sql if "optimize table mootdx_stock_kline partition" in sql.lower()]
    assert any("'2026-07-08','daily'" in sql for sql in optimize_sql)
    assert any("'2026-07-09','daily'" in sql for sql in optimize_sql)


def test_xdxr_rows_preserve_nulls_skip_invalid_dates_and_report_diagnostics() -> None:
    from src.data.mootdx_clickhouse_sync import _xdxr_rows

    class XdxrSource:
        def fetch_xdxr(self, symbol):
            if symbol == "000001.SZ":
                return pd.DataFrame([
                    {
                        "year": 2026,
                        "month": 6,
                        "day": 12,
                        "category": 1,
                        "name": "分红",
                        "fenhong": 1.0,
                        "suogu": None,
                        "panqianliutong": None,
                    },
                    {
                        "year": 2026,
                        "month": 6,
                        "day": 12,
                        "category": 2,
                        "name": "配股",
                        "peigu": 0.5,
                        "suogu": "",
                    },
                    {
                        "year": 2026,
                        "month": 13,
                        "day": 1,
                        "category": 1,
                        "name": "非法日期",
                    },
                ])
            return pd.DataFrame()

    rows, _audit_rows, diagnostics = _xdxr_rows(
        source=XdxrSource(),
        symbols=["000001.SZ", "000002.SZ"],
    )
    assert [(row[0], row[1], row[2]) for row in rows] == [
        ("000001.SZ", date(2026, 6, 12), 1),
        ("000001.SZ", date(2026, 6, 12), 2),
    ]
    assert rows[0][8] is None
    assert rows[0][9] is None
    assert rows[1][8] is None
    assert {key: diagnostics[key] for key in (
        "target_symbols",
        "requested_symbols",
        "success_symbols",
        "event_rows",
        "empty_symbols_count",
        "invalid_event_rows",
        "failed_symbols_count",
        "failed_symbols_sample",
        "circuit_breaker_triggered",
    )} == {
        "target_symbols": 2,
        "requested_symbols": 2,
        "success_symbols": 1,
        "event_rows": 2,
        "empty_symbols_count": 1,
        "invalid_event_rows": 1,
        "failed_symbols_count": 0,
        "failed_symbols_sample": [],
        "circuit_breaker_triggered": False,
    }
    assert diagnostics["request_seconds"] >= 0
    assert diagnostics["parse_seconds"] >= 0


def test_xdxr_task_writes_per_symbol_audits_and_stops_after_three_errors() -> None:
    from src.data.mootdx_clickhouse_sync import _run_task

    class AuditedXdxrSource:
        def fetch_xdxr(self, symbol):
            if symbol in {"000003.SZ", "000004.SZ", "000005.SZ"}:
                raise RuntimeError(f"source unavailable: {symbol}; {'x' * 300}")
            if symbol == "000002.SZ":
                return pd.DataFrame()
            return pd.DataFrame([{
                "year": 2026,
                "month": 7,
                "day": 14,
                "category": 1,
                "name": "分红",
            }])

    diagnostics = {}
    result = _run_task(
        task="xdxr",
        source=AuditedXdxrSource(),
        symbols=["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ", "000005.SZ", "000006.SZ"],
        run_id="xdxr-audit-run",
        trade_date=date(2026, 7, 14),
        frequencies=["daily"],
        diagnostics=diagnostics,
    )

    assert [(row[0], row[1], row[3]) for row in result["mootdx_xdxr_symbol_runs"]] == [
        ("xdxr-audit-run", "000001.SZ", "success"),
        ("xdxr-audit-run", "000002.SZ", "empty"),
        ("xdxr-audit-run", "000003.SZ", "error"),
        ("xdxr-audit-run", "000004.SZ", "error"),
        ("xdxr-audit-run", "000005.SZ", "error"),
    ]
    assert result["mootdx_xdxr_symbol_runs"][0][4] == 1
    assert result["mootdx_xdxr_symbol_runs"][1][4] == 0
    assert result["mootdx_xdxr_symbol_runs"][2][7].startswith("RuntimeError: source unavailable")
    assert len(result["mootdx_xdxr_symbol_runs"][2][7]) == 240
    assert diagnostics["xdxr"]["target_symbols"] == 6
    assert diagnostics["xdxr"]["requested_symbols"] == 5
    assert diagnostics["xdxr"]["success_symbols"] == 1
    assert diagnostics["xdxr"]["empty_symbols_count"] == 1
    assert diagnostics["xdxr"]["failed_symbols_count"] == 3
    assert diagnostics["xdxr"]["circuit_breaker_triggered"] is True
    assert diagnostics["xdxr"]["event_rows"] == 1
    assert diagnostics["xdxr"]["request_seconds"] >= 0
    assert diagnostics["xdxr"]["parse_seconds"] >= 0


def test_xdxr_circuit_breaker_marks_outer_sync_and_run_row_failed() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class FailingXdxrSource(FakeSource):
        def fetch_xdxr(self, symbol):
            raise RuntimeError("upstream unavailable")

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FailingXdxrSource(),
        symbols=["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert "xdxr" in result["failed"]
    assert "circuit breaker" in result["failed"]["xdxr"].lower()
    assert result["inserted"]["mootdx_xdxr_symbol_runs"] == 3
    run_row = next(rows[0] for sql, rows in client.inserts if "insert into mootdx_sync_runs" in sql.lower())
    assert run_row[4] == "failed"


def test_xdxr_individual_errors_below_circuit_threshold_keep_outer_sync_successful() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class PartiallyFailingXdxrSource(FakeSource):
        def fetch_xdxr(self, symbol):
            if symbol in {"000001.SZ", "000003.SZ"}:
                raise RuntimeError("single symbol unavailable")
            return super().fetch_xdxr(symbol)

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=PartiallyFailingXdxrSource(),
        symbols=["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert result["failed"] == {}
    assert result["diagnostics"]["xdxr"]["failed_symbols_count"] == 2
    assert result["diagnostics"]["xdxr"]["circuit_breaker_triggered"] is False
    run_row = next(rows[0] for sql, rows in client.inserts if "insert into mootdx_sync_runs" in sql.lower())
    assert run_row[4] == "success"


def test_xdxr_sync_writes_event_and_symbol_audit_rows() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = FakeClickHouse()
    result = sync_mootdx_offline_data(
        client=client,
        source=FakeSource(),
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert result["inserted"] == {
        "mootdx_xdxr_event_versions": 1,
        "mootdx_xdxr_symbol_observations": 1,
        "mootdx_xdxr_symbol_runs": 1,
    }
    assert not any("insert into mootdx_xdxr (symbol, event_date" in sql.lower() for sql, _ in client.inserts)
    assert any("insert into mootdx_xdxr_symbol_runs" in sql.lower() for sql, _ in client.inserts)
    assert any("insert into mootdx_xdxr_event_versions" in sql.lower() for sql, _ in client.inserts)
    assert any("insert into mootdx_xdxr_symbol_observations" in sql.lower() for sql, _ in client.inserts)


def test_repeated_identical_xdxr_fetch_writes_observation_not_new_version() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    client = XdxrVersionClickHouse()
    source = FakeSource()

    first = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )
    repeated = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert first["inserted"]["mootdx_xdxr_event_versions"] == 1
    assert repeated["inserted"]["mootdx_xdxr_event_versions"] == 0
    assert repeated["inserted"]["mootdx_xdxr_symbol_observations"] == 1


def test_missing_prior_event_records_observation_without_withdrawing_current_event() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class DisappearingEventSource(FakeSource):
        def __init__(self) -> None:
            self.include_event = True

        def fetch_xdxr(self, symbol):
            if self.include_event:
                return super().fetch_xdxr(symbol)
            return pd.DataFrame()

    client = XdxrVersionClickHouse()
    source = DisappearingEventSource()
    sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )
    source.include_event = False
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert result["inserted"]["mootdx_xdxr_event_versions"] == 0
    observation = next(
        row
        for sql, rows in reversed(client.inserts)
        if "insert into mootdx_xdxr_symbol_observations" in sql.lower()
        for row in rows
    )
    assert observation[3] == "succeeded"


def test_changed_xdxr_event_writes_a_new_event_version() -> None:
    from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

    class ChangingEventSource(FakeSource):
        def __init__(self) -> None:
            self.fenhong = 1.0

        def fetch_xdxr(self, symbol):
            return pd.DataFrame([{
                "year": 2026,
                "month": 7,
                "day": 9,
                "category": 1,
                "name": "分红",
                "fenhong": self.fenhong,
            }])

    client = XdxrVersionClickHouse()
    source = ChangingEventSource()
    sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )
    source.fenhong = 1.2
    result = sync_mootdx_offline_data(
        client=client,
        source=source,
        symbols=["000001.SZ"],
        tasks=["xdxr"],
        ensure_tables=False,
    )

    assert result["inserted"]["mootdx_xdxr_event_versions"] == 1
