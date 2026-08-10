from __future__ import annotations

from datetime import datetime
from contextlib import contextmanager


class Session:
    def __init__(self, responses): self.responses = responses
    def query(self, name, **kwargs): return self.responses[name](**kwargs) if callable(self.responses[name]) else self.responses[name]


def test_collectors_preserve_raw_rows_and_explicit_metadata_keys() -> None:
    from src.data.baostock.stock_catalog import collect_stock_catalog
    from src.data.baostock.stock_basic import collect_stock_basic
    from src.data.baostock.trade_dates import collect_trade_dates
    session = Session({
        "query_trade_dates": lambda **kwargs: [{"calendar_date": "2026-01-02", "is_trading_day": "1"}],
        "query_all_stock": [{"code": "sz.000001", "code_name": "平安银行", "tradeStatus": "1"}],
        "query_stock_basic": lambda **kwargs: [{"code": kwargs["code"], "ipoDate": "1991-04-03", "outDate": "", "type": "1", "status": "1"}],
    })
    assert collect_trade_dates(session, "2026-01-01", "2026-01-03")[0]["calendar_date"] == "2026-01-02"
    assert collect_stock_catalog(session, "2026-01-03")[0]["symbol"] == "000001.SZ"
    basics, failures = collect_stock_basic(session, symbols=["000001.SZ"])
    assert basics[0]["ipo_date"] == "1991-04-03" and basics[0]["raw_json"]
    assert failures == []


def test_stock_basic_continues_after_individual_failure() -> None:
    from src.data.baostock.stock_basic import collect_stock_basic
    def query(**kwargs):
        if kwargs["code"] == "sz.000002": raise RuntimeError("network")
        return [{"code": kwargs["code"], "ipoDate": "", "outDate": "", "type": "1", "status": "1"}]
    rows, failures = collect_stock_basic(Session({"query_stock_basic": query}), symbols=["000001.SZ", "000002.SZ"])
    assert len(rows) == 1 and failures == [{"symbol": "000002.SZ", "error": "network"}]


def test_trade_date_ingestion_chunks_by_year_and_materializes_deduplication() -> None:
    from src.data.baostock.ingestion import run_baostock_metadata

    queries = []

    class Source:
        @contextmanager
        def session(self):
            class TradeDateSession:
                def query(self, name, **kwargs):
                    queries.append((name, kwargs))
                    return [{"calendar_date": kwargs["start_date"], "is_trading_day": "1"}]
            yield TradeDateSession()

    class Client:
        def __init__(self): self.calls = []
        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            return []

    client = Client()
    result = run_baostock_metadata(
        task_key="baostock_trade_dates_sync",
        params={"start_date": "2025-12-31", "end_date": "2026-01-02"},
        run_id="run-1",
        client=client,
        source=Source(),
    )

    assert queries == [
        ("query_trade_dates", {"start_date": "2025-12-31", "end_date": "2025-12-31"}),
        ("query_trade_dates", {"start_date": "2026-01-01", "end_date": "2026-01-02"}),
    ]
    calendar_inserts = [params for sql, params in client.calls if sql.startswith("insert into baostock_trade_dates ")]
    assert [len(rows) for rows in calendar_inserts] == [1, 1]
    assert result["returned_rows"] == result["written_rows"] == 2
    assert any(sql == "optimize table baostock_trade_dates final" for sql, _ in client.calls)


def test_catalog_ingestion_writes_a_snapshot_version() -> None:
    from src.data.baostock.ingestion import run_baostock_metadata

    class Source:
        @contextmanager
        def session(self):
            yield Session({
                "query_all_stock": [{"code": "sz.000001", "code_name": "平安银行", "tradeStatus": "1"}],
            })

    class Client:
        def __init__(self): self.calls = []
        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            return []

    client = Client()
    run_baostock_metadata(
        task_key="baostock_stock_catalog_sync",
        params={"as_of_date": "2026-08-05"},
        run_id="run-1",
        client=client,
        source=Source(),
    )

    catalog_insert = next(params for sql, params in client.calls if sql.startswith("insert into baostock_stock_catalog"))
    assert "snapshot_version" in next(sql for sql, _ in client.calls if sql.startswith("insert into baostock_stock_catalog"))
    assert catalog_insert[0][-1] > 0


def test_daily_catalog_sync_resolves_latest_trade_date_and_skips_completed_snapshot() -> None:
    from src.data.baostock.ingestion import run_baostock_daily_catalog_sync

    class Source:
        @contextmanager
        def session(self):
            yield Session({"query_all_stock": [{"code": "sz.000001", "code_name": "平安银行", "tradeStatus": "1"}]})

    class Client:
        def __init__(self): self.calls = []
        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            normalized = " ".join(sql.lower().split())
            if "from system.columns" in normalized:
                table = params["table"]
                return [(name,) for name in ({
                    "baostock_ingestion_runs": ("run_id", "task_key", "started_at", "finished_at", "status", "request_params_json", "sdk_version", "returned_rows", "written_rows", "error_summary"),
                    "baostock_stock_catalog": ("run_id", "observed_at", "ingested_at", "as_of_date", "symbol", "code", "name", "status", "raw_json", "snapshot_version"),
                }[table])]
            if "from baostock_trade_dates final" in normalized:
                return [(datetime(2026, 8, 5).date(),)]
            return []

    client = Client()
    result = run_baostock_daily_catalog_sync(
        run_id="run-daily", client=client, source=Source(), now=lambda: datetime(2026, 8, 5, 17, 30),
    )

    assert result == {"as_of_date": "2026-08-05", "status": "success", "returned_rows": 1, "written_rows": 1}
    assert any(sql.startswith("insert into baostock_stock_catalog") for sql, _ in client.calls)

    class CompletedClient(Client):
        def execute(self, sql, params=None):
            if "from baostock_ingestion_runs" in " ".join(sql.lower().split()):
                return [(datetime(2026, 8, 5).date(),)]
            return super().execute(sql, params)

    completed = CompletedClient()
    skipped = run_baostock_daily_catalog_sync(
        run_id="run-daily-2", client=completed, source=Source(), now=lambda: datetime(2026, 8, 5, 17, 30),
    )
    assert skipped == {"as_of_date": "2026-08-05", "status": "skipped", "returned_rows": 0, "written_rows": 0}
    assert not any(sql.startswith("insert into baostock_stock_catalog") for sql, _ in completed.calls)
