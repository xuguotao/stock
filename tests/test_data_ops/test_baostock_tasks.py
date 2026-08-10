from __future__ import annotations

import pytest


def test_baostock_tasks_have_explicit_parameter_contracts_and_daily_catalog_schedule() -> None:
    from src.data_ops.baostock_tasks import BAOSTOCK_TASK_DEFINITIONS, validate_baostock_task_params

    assert [item.task_key for item in BAOSTOCK_TASK_DEFINITIONS] == [
        "baostock_ingestion_audit", "baostock_trade_dates_sync", "baostock_stock_catalog_sync",
        "baostock_stock_catalog_daily_sync", "baostock_stock_basic_sync",
    ]
    daily = next(item for item in BAOSTOCK_TASK_DEFINITIONS if item.task_key == "baostock_stock_catalog_daily_sync")
    assert daily.enabled is True
    assert daily.schedule_kind == "daily_time"
    assert daily.schedule_config == {"time": "17:30"}
    assert validate_baostock_task_params("baostock_trade_dates_sync", {"start_date": "2026-01-01", "end_date": "2026-01-02"}) == {"start_date": "2026-01-01", "end_date": "2026-01-02"}
    with pytest.raises(ValueError, match="required parameters"):
        validate_baostock_task_params("baostock_trade_dates_sync", {})


def test_default_configs_and_handlers_register_the_baostock_framework() -> None:
    from src.data_ops.handlers import build_default_handlers
    from src.data_ops.models import default_task_configs

    configs = {item.task_key: item for item in default_task_configs()}
    assert configs["baostock_stock_catalog_sync"].enabled is False
    assert configs["baostock_stock_catalog_sync"].schedule_kind == "manual"
    assert configs["baostock_stock_catalog_daily_sync"].enabled is True
    assert configs["baostock_stock_catalog_daily_sync"].schedule_config == {"time": "17:30"}
    result = build_default_handlers()["baostock_ingestion_audit"]({"manual_request_id": "request-1", "runner_run_id": "run-1"})
    assert result == {"request_id": "request-1", "run_id": "run-1", "status": "framework_ready"}


def test_runner_fails_baostock_task_before_handler_when_schema_contract_is_incompatible() -> None:
    from datetime import datetime
    from src.data_ops.models import DataOpsTaskConfig
    from src.data_ops.runner import DataOpsRunner, DataOpsRunnerConfig
    from tests.test_data_ops.test_runner import FakeRepository

    class Repository(FakeRepository):
        def assert_baostock_write_contract(self):
            raise RuntimeError("baostock_ingestion_runs schema contract missing required columns: task_key")

    repo = Repository(DataOpsTaskConfig("baostock_ingestion_audit", True, "interval", {"interval_seconds": 0}))
    called = False
    def handler(_params):
        nonlocal called
        called = True
        return {}
    result = DataOpsRunner(repository=repo, handlers={"baostock_ingestion_audit": handler}, config=DataOpsRunnerConfig("runner", once=True), clock=lambda: datetime(2026, 8, 5)).run_once()
    assert called is False
    assert result == {"executed": 0, "failed": 1, "skipped": 0}


def test_metadata_handler_passes_validated_request_and_runner_id() -> None:
    from src.data_ops.handlers import build_default_handlers
    calls = []
    handler = build_default_handlers(baostock_metadata_runner=lambda **kwargs: calls.append(kwargs) or {"written_rows": 1})["baostock_trade_dates_sync"]
    assert handler({"start_date": "2026-01-01", "end_date": "2026-01-02", "runner_run_id": "run-1"}) == {"written_rows": 1}
    assert calls == [{"task_key": "baostock_trade_dates_sync", "params": {"start_date": "2026-01-01", "end_date": "2026-01-02"}, "run_id": "run-1"}]


def test_daily_catalog_handler_keeps_runner_progress_and_run_id() -> None:
    from src.data_ops.handlers import build_default_handlers

    calls = []
    progress = lambda *_args, **_kwargs: None
    handler = build_default_handlers(
        baostock_daily_catalog_runner=lambda **kwargs: calls.append(kwargs) or {"status": "success"}
    )["baostock_stock_catalog_daily_sync"]

    assert handler({"time": "17:30", "progress": progress, "runner_run_id": "run-1"}) == {"status": "success"}
    assert calls == [{"run_id": "run-1", "progress": progress}]
