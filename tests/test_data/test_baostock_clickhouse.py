from __future__ import annotations

from datetime import datetime

import pytest


class FakeClient:
    def __init__(self, columns: tuple[str, ...] = ()) -> None:
        self.columns, self.calls = columns, []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if "system.columns" in sql:
            return [(value,) for value in self.columns]
        return []


def test_ensure_tables_is_idempotent_and_insert_names_columns() -> None:
    from src.data.baostock.clickhouse import BaostockIngestionRun, ensure_baostock_tables, insert_ingestion_run
    client = FakeClient()
    ensure_baostock_tables(client)
    ensure_baostock_tables(client)
    insert_ingestion_run(client, BaostockIngestionRun("run-1", "baostock_trade_dates_sync", datetime(2026, 8, 5), None, "running", "{}", "0.9.3", 0, 0, ""))
    assert sum("create table if not exists baostock_ingestion_runs" in sql.lower() for sql, _ in client.calls) == 2
    assert any("create table if not exists baostock_trade_dates" in sql.lower() for sql, _ in client.calls)
    assert "(run_id, task_key, started_at" in client.calls[-1][0]


def test_contract_reports_missing_required_columns() -> None:
    from src.data.baostock.clickhouse import BAOSTOCK_INGESTION_RUN_COLUMNS, assert_baostock_table_contract
    with pytest.raises(RuntimeError, match="baostock_ingestion_runs.*missing.*task_key"):
        assert_baostock_table_contract(FakeClient((BAOSTOCK_INGESTION_RUN_COLUMNS[0],)), "baostock_ingestion_runs")
