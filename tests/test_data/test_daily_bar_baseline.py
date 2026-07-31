from datetime import date, datetime

from src.data.daily_bar_baseline import DailyBarEvidence, classify_daily_bar_pair


class _Client:
    def __init__(self) -> None:
        self.sql: list[str] = []

    def execute(self, sql: str, params=None):
        self.sql.append(sql)
        return []


def test_baseline_bootstrap_creates_five_experiment_tables() -> None:
    from src.data.daily_bar_baseline_store import ensure_daily_bar_baseline_tables

    client = _Client()
    ensure_daily_bar_baseline_tables(client)
    ddl = "\n".join(client.sql).lower()
    assert "create table if not exists daily_bar_baseline_requests" in ddl
    assert "create table if not exists mootdx_daily_bars_stage" in ddl
    assert "create table if not exists baostock_daily_bars_stage" in ddl
    assert "create table if not exists daily_bar_comparison_stage" in ddl
    assert "alter table mootdx_stock_kline" not in ddl


def _evidence(source: str, *, close: float = 10.0, raw_volume: int = 100, normalized_volume_shares: int = 10_000) -> DailyBarEvidence:
    return DailyBarEvidence(
        baseline_run_id="run-1", source_request_id=f"{source}-request", source=source,
        symbol="000001.SZ", trade_date=date(2026, 7, 27), open=9.8, high=10.2,
        low=9.7, close=close, raw_volume=raw_volume, raw_amount=1_000.0,
        normalized_volume_shares=normalized_volume_shares, source_status="valid",
        raw_json="{}", captured_at=datetime(2026, 7, 31, 10),
    )


def test_equal_mootdx_lots_and_baostock_shares_are_both_match() -> None:
    result = classify_daily_bar_pair(
        _evidence("mootdx"),
        _evidence("baostock", raw_volume=10_000, normalized_volume_shares=10_000),
    )
    assert result.category == "both_match"


def test_single_source_error_is_not_classified_as_missing() -> None:
    result = classify_daily_bar_pair(_evidence("mootdx"), None, baostock_request_status="error")
    assert result.category == "source_error"


def test_probe_records_requests_but_never_writes_stage_rows() -> None:
    import pandas as pd
    from contextlib import contextmanager
    from src.data.daily_bar_baseline import probe_daily_bar_sources

    class Store:
        request_rows: list[tuple] = []
        def start_probe(self, **_kwargs): return "probe-1"
        def write_probe_request(self, *args): self.request_rows.append(args)
        def finish_probe(self, *_args, **_kwargs): pass
    class Mootdx:
        def select_daily_server(self): return {"selected_server": "test:7709"}
        def fetch_bars(self, *_args, **_kwargs): return pd.DataFrame([{ "date": date(2026, 7, 27) }])
    class Baostock:
        @contextmanager
        def daily_session(self): yield self
        def fetch_daily_bars(self, *_args): return pd.DataFrame([{ "date": date(2026, 7, 27) }])

    store = Store()
    result = probe_daily_bar_sources(symbols=["000001.SZ"], trade_date=date(2026, 7, 27), mootdx_source=Mootdx(), baostock_source=Baostock(), store=store)
    assert result["status"] == "succeeded"
    assert result["mootdx"]["offsets_tested"] == [20, 800]
    assert len(store.request_rows) == 3
