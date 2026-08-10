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
    from src.data.baostock.clickhouse import BaostockIngestionRun, deduplicate_trade_dates, ensure_baostock_tables, insert_ingestion_run
    client = FakeClient()
    ensure_baostock_tables(client)
    ensure_baostock_tables(client)
    insert_ingestion_run(client, BaostockIngestionRun("run-1", "baostock_trade_dates_sync", datetime(2026, 8, 5), None, "running", "{}", "0.9.3", 0, 0, ""))
    assert sum("create table if not exists baostock_ingestion_runs" in sql.lower() for sql, _ in client.calls) == 2
    assert any("create table if not exists baostock_trade_dates" in sql.lower() for sql, _ in client.calls)
    assert "(run_id, task_key, started_at" in client.calls[-1][0]
    assert "ReplacingMergeTree(observed_at)" in next(sql for sql, _ in client.calls if "baostock_trade_dates" in sql)
    assert "order by calendar_date" in next(sql.lower() for sql, _ in client.calls if "baostock_trade_dates" in sql)
    deduplicate_trade_dates(client)
    assert client.calls[-1] == ("optimize table baostock_trade_dates final", None)


def test_contract_reports_missing_required_columns() -> None:
    from src.data.baostock.clickhouse import BAOSTOCK_INGESTION_RUN_COLUMNS, assert_baostock_table_contract
    with pytest.raises(RuntimeError, match="baostock_ingestion_runs.*missing.*task_key"):
        assert_baostock_table_contract(FakeClient((BAOSTOCK_INGESTION_RUN_COLUMNS[0],)), "baostock_ingestion_runs")


def test_migrate_trade_dates_rebuilds_and_retains_a_backup() -> None:
    from src.data.baostock.clickhouse import migrate_trade_dates_to_deduplicated_table

    client = FakeClient()
    migrate_trade_dates_to_deduplicated_table(client, backup_table="baostock_trade_dates_backup_20260805")

    statements = [sql.lower() for sql, _ in client.calls]
    assert statements[:2] == [
        "exists table baostock_trade_dates_backup_20260805",
        "exists table baostock_trade_dates_replacement",
    ]
    assert "create table baostock_trade_dates_replacement" in statements[2]
    assert "replacingmergetree(observed_at)" in statements[2]
    assert "insert into baostock_trade_dates_replacement" in statements[3]
    assert "argmax(is_trading_day, observed_at)" in statements[3]
    assert statements[4] == "optimize table baostock_trade_dates_replacement final"
    assert "uniqexact(calendar_date)" in statements[5]
    assert "rename table baostock_trade_dates to baostock_trade_dates_backup_20260805, baostock_trade_dates_replacement to baostock_trade_dates" == statements[6]


def test_catalog_backfill_tables_are_versioned_and_have_explicit_contracts() -> None:
    from src.data.baostock.clickhouse import (
        BAOSTOCK_STOCK_CATALOG_COLUMNS,
        assert_baostock_table_contract,
        ensure_baostock_catalog_backfill_tables,
    )

    client = FakeClient(BAOSTOCK_STOCK_CATALOG_COLUMNS)
    ensure_baostock_catalog_backfill_tables(client)
    assert_baostock_table_contract(client, "baostock_stock_catalog")

    statements = "\n".join(sql.lower() for sql, _ in client.calls)
    assert "snapshot_version uint64" in statements
    assert "replacingmergetree(snapshot_version)" in statements
    assert "order by (as_of_date, symbol)" in statements
    assert "create table if not exists baostock_catalog_backfill_runs" in statements
    assert "create table if not exists baostock_catalog_backfill_progress" in statements


def test_migrate_catalog_rebuilds_versioned_table_and_retains_backup() -> None:
    from src.data.baostock.clickhouse import migrate_stock_catalog_to_versioned_table

    client = FakeClient()
    migrate_stock_catalog_to_versioned_table(client, backup_table="baostock_stock_catalog_backup_20260806")

    statements = [sql.lower() for sql, _ in client.calls]
    assert statements[:2] == [
        "exists table baostock_stock_catalog_backup_20260806",
        "exists table baostock_stock_catalog_replacement",
    ]
    assert "create table baostock_stock_catalog_replacement" in statements[2]
    assert "replacingmergetree(snapshot_version)" in statements[2]
    assert "insert into baostock_stock_catalog_replacement" in statements[3]
    assert "argmax(raw_json, observed_at)" in statements[3]
    assert "uniqexact(tuple(as_of_date, symbol))" in statements[4]
    assert statements[5] == (
        "rename table baostock_stock_catalog to baostock_stock_catalog_backup_20260806, "
        "baostock_stock_catalog_replacement to baostock_stock_catalog"
    )
