from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from src.data_ops.handlers import build_default_handlers
from src.data_ops.models import DataOpsManualRequest, DataOpsTaskConfig, DataOpsTaskStatus
from src.data_ops.repository import ClickHouseDataOpsRepository
from src.data_ops.runner import DataOpsRunner, DataOpsRunnerConfig, _queue_mootdx_residual_gap_verify, default_runner_loop_interval


class FakeRepository:
    def __init__(self, config: DataOpsTaskConfig | list[DataOpsTaskConfig]) -> None:
        self.configs = config if isinstance(config, list) else [config]
        self.statuses = [
            DataOpsTaskStatus(
                task_key=item.task_key,
                enabled=item.enabled,
                status="idle",
                schedule_kind=item.schedule_kind,
                schedule_config=item.schedule_config,
            )
            for item in self.configs
        ]
        self.ensure_called = False
        self.seed_called = False
        self.started: list[str] = []
        self.finished: list[tuple[str, str, dict, str]] = []
        self.heartbeats: list[tuple[str, str, str, str]] = []
        self.consumed: list[str] = []
        self.pending_requests: dict[str, DataOpsManualRequest] = {}
        self.completed_requests: list[tuple[str, str, str, str]] = []

    def ensure_tables(self):
        self.ensure_called = True

    def seed_default_configs(self):
        self.seed_called = True

    def list_task_configs(self):
        return self.configs

    def list_task_statuses(self, now=None):
        return self.statuses

    def start_run(self, task_key, runner_id, manual_request_id=None, request_params=None, now=None):
        self.started.append(task_key)
        self.started_request = (manual_request_id, request_params)
        return "run-1"

    def finish_run(self, run_id, status, result, error, now=None):
        self.finished.append((run_id, status, result, error))

    def write_heartbeat(self, runner_id, task_key, status, message, now=None):
        self.heartbeats.append((runner_id, task_key, status, message))

    def consume_manual_trigger(self, task_key, manual_request_id=None, now=None):
        self.consumed.append((task_key, manual_request_id))
        return True

    def claim_next_manual_request(self, task_key, runner_id, now=None):
        return self.pending_requests.pop(task_key, None)

    def complete_manual_request(self, request_id, status, run_id, error, now=None):
        self.completed_requests.append((request_id, status, run_id, error))


def test_runner_executes_due_task_once() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: {"rows": 3}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )
    result = runner.run_once()

    assert repo.ensure_called is True
    assert repo.seed_called is True
    assert repo.started == ["quality_snapshot"]
    assert repo.finished == [("run-1", "success", {"rows": 3}, "")]
    assert result["executed"] == 1


def test_runner_records_failed_task() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )

    def fail(_params):
        raise RuntimeError("boom")

    alerts: list[dict[str, object]] = []
    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": fail},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
        notifier=lambda **payload: alerts.append(payload),
    )
    result = runner.run_once()

    assert repo.finished == [("run-1", "failed", {}, "boom")]
    assert result["failed"] == 1
    assert alerts == [{
        "task_key": "quality_snapshot",
        "reason": "boom",
        "occurred_at": datetime(2026, 6, 12, 10, 0),
    }]


def test_runner_audits_daily_mootdx_schema_contract_before_calling_handler() -> None:
    class IncompatibleKlineRepository(FakeRepository):
        def assert_mootdx_kline_write_contract(self):
            raise RuntimeError(
                "mootdx_stock_kline runner contract mootdx_stock_kline/v2/14-columns/ingest-seq: "
                "expected 14 columns, found 13"
            )

    repo = IncompatibleKlineRepository(
        DataOpsTaskConfig(
            task_key="mootdx_daily_kline_sync",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )
    handler_called = False

    def handler(_params):
        nonlocal handler_called
        handler_called = True
        return {"failed": {}}

    runner = DataOpsRunner(
        repository=repo,
        handlers={"mootdx_daily_kline_sync": handler},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 20, 15, 35),
        is_trading_day=lambda _value: True,
    )

    result = runner.run_once()

    assert handler_called is False
    assert result == {"executed": 0, "failed": 1, "skipped": 0}
    assert repo.finished == [("run-1", "failed", {}, "mootdx_stock_kline runner contract mootdx_stock_kline/v2/14-columns/ingest-seq: expected 14 columns, found 13")]
    assert repo.heartbeats[-1][2] == "failed"
    assert "14-columns" in repo.heartbeats[-1][3]


def test_runner_records_inner_mootdx_failure_as_failed_run_and_heartbeat() -> None:
    class InMemoryClickHouseClient:
        def __init__(self) -> None:
            self.configs: dict[str, dict] = {}
            self.runs: dict[str, dict] = {}
            self.heartbeats: dict[tuple[str, str], dict] = {}

        def execute(self, _query: str, _params=None):
            return []

    now = datetime(2026, 7, 16, 8, 30)
    client = InMemoryClickHouseClient()
    repository = ClickHouseDataOpsRepository(client=client)
    handlers = build_default_handlers(
        mootdx_sync_runner=lambda **_: {
            "tasks": ["stock_catalog"],
            "failed": {"stock_catalog": "AttributeError: bad code"},
        }
    )
    runner = DataOpsRunner(
        repository=repository,
        handlers=handlers,
        config=DataOpsRunnerConfig(
            runner_id="runner-maintenance",
            once=True,
            task_key="mootdx_stock_catalog_sync",
            task_group="maintenance",
        ),
        clock=lambda: now,
        is_trading_day=lambda _value: True,
    )

    result = runner.run_once()

    run = next(run for run in client.runs.values() if run["task_key"] == "mootdx_stock_catalog_sync")
    heartbeat = client.heartbeats[("runner-maintenance", "mootdx_stock_catalog_sync")]
    assert result == {"executed": 0, "failed": 1, "skipped": 0}
    assert run["status"] == "failed"
    assert "AttributeError: bad code" in run["error"]
    assert heartbeat["status"] == "failed"
    assert "AttributeError: bad code" in heartbeat["message"]


def test_legacy_13_column_daily_write_is_failed_in_all_three_audit_layers(monkeypatch) -> None:
    from src.data.models import StockInfo
    from src.data.mootdx_sync import orchestrator

    class FourteenColumnKlineClient:
        def __init__(self) -> None:
            self.inserts: list[tuple[str, list[tuple]]] = []

        def execute(self, sql: str, params=None):
            normalized = sql.lower()
            if "insert into mootdx_stock_kline" in normalized:
                row = (params or [()])[0]
                raise RuntimeError(f"Expected 14 columns, got {len(row)}")
            if "insert into" in normalized:
                self.inserts.append((sql, params or []))
            if "select max(ingest_seq)" in normalized:
                return [(0,)]
            return []

    class DailySource:
        def fetch_stock_list(self):
            return [StockInfo(symbol="000001.SZ", code="000001", name="平安银行")]

        def fetch_bars(self, symbol, start, end, frequency="daily", offset=None):
            return pd.DataFrame([{
                "date": start, "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5,
                "volume": 100, "amount": 1000.0, "symbol": symbol,
            }])

    client = FourteenColumnKlineClient()
    monkeypatch.setattr(orchestrator._clickhouse_helpers, "_with_ingest_seq", lambda rows, _ingest_seq: rows)
    sync = lambda **_kwargs: orchestrator.sync_mootdx_offline_data(  # noqa: E731 - injected runner seam.
        client=client,
        source=DailySource(),
        tasks=["stock_kline_daily"],
        trade_date=datetime(2026, 7, 20).date(),
        ensure_tables=False,
    )
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="mootdx_daily_kline_sync",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers=build_default_handlers(mootdx_sync_runner=sync),
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 20, 15, 35),
        is_trading_day=lambda _value: True,
    )

    result = runner.run_once()

    sync_rows = [rows for sql, rows in client.inserts if "insert into mootdx_sync_runs" in sql.lower()]
    ingestion_rows = [rows for sql, rows in client.inserts if "insert into mootdx_ingestion_runs" in sql.lower()]
    assert result == {"executed": 0, "failed": 1, "skipped": 0}
    assert sync_rows[-1][0][4] == "failed"
    assert "expected 14 columns" in sync_rows[-1][0][7]
    assert "got 13" in sync_rows[-1][0][7]
    assert ingestion_rows[-1][0][5] == "failed"
    assert repo.finished[0][1] == "failed"
    assert "expected 14 columns" in repo.finished[0][3]
    assert "got 13" in repo.finished[0][3]


def test_daily_gap_handlers_preserve_targeted_repair_and_explicit_verify_dates() -> None:
    repair_calls = []
    verify_calls = []
    review_calls = []
    handlers = build_default_handlers(
        mootdx_daily_gap_repair_runner=lambda **kwargs: repair_calls.append(kwargs) or {"requested_items": 1},
        mootdx_daily_gap_verify_runner=lambda **kwargs: verify_calls.append(kwargs) or {"available": 2, "no_data": 0, "error": 0},
        mootdx_daily_gap_review_writer=lambda **kwargs: review_calls.append(kwargs) or {"decision": "no_repair"},
    )

    repair = handlers["mootdx_daily_gap_repair"]({"items": [{
        "symbol": "000504.SZ", "start_date": "2026-06-11", "end_date": "2026-06-11", "evidence": "缺口",
    }]})
    verify = handlers["mootdx_daily_gap_verify"]({"items": [{
        "symbol": "000524.SZ", "start_date": "2026-07-10", "end_date": "2026-07-13", "evidence": "跨周末",
        "trade_dates": ["2026-07-10", "2026-07-13"],
    }]})
    review = handlers["mootdx_daily_gap_review"]({
        "symbol": "000524.SZ", "start_date": "2026-07-10", "end_date": "2026-07-13", "reason": "人工确认停牌",
        "manual_request_id": "request-1", "runner_run_id": "run-1",
    })

    assert repair["requested_items"] == 1
    assert repair_calls[0]["items"][0].symbol == "000504.SZ"
    assert repair_calls[0]["items"][0].start_date == date(2026, 6, 11)
    assert [value.isoformat() for value in verify_calls[0]["items"][0].trade_dates] == ["2026-07-10", "2026-07-13"]
    assert verify == {"available": 2, "no_data": 0, "error": 0}
    assert review == {"decision": "no_repair"}
    assert review_calls[0]["request_id"] == "request-1"
    assert review_calls[0]["runner_run_id"] == "run-1"


def test_runner_consumes_manual_trigger_after_execution() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=False,
                schedule_kind="manual",
                schedule_config={},
                manual_trigger=True,
                manual_request_id="request-quality",
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: False,
    )
    repo.pending_requests["quality_snapshot"] = DataOpsManualRequest(
        request_id="request-quality",
        task_key="quality_snapshot",
        params={},
        requested_at=datetime(2026, 6, 12, 9, 59),
        status="pending",
    )

    runner.run_once()

    assert repo.consumed == []
    assert repo.completed_requests == [("request-quality", "success", "run-1", "")]


def test_manual_single_day_mootdx_reconcile_runs_follow_up_after_terminal_success() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="mootdx_daily_kline_reconcile",
            enabled=False,
            schedule_kind="manual",
            schedule_config={},
            manual_trigger=True,
            manual_request_id="request-reconcile",
        )
    )
    repo.pending_requests["mootdx_daily_kline_reconcile"] = DataOpsManualRequest(
        request_id="request-reconcile",
        task_key="mootdx_daily_kline_reconcile",
        params={"trade_date": "2026-07-29"},
        requested_at=datetime(2026, 7, 30, 9, 0),
        status="pending",
    )
    follow_ups: list[tuple[str, date]] = []
    runner = DataOpsRunner(
        repository=repo,
        handlers={"mootdx_daily_kline_reconcile": lambda _params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 30, 9, 1),
        is_trading_day=lambda _value: True,
        mootdx_reconcile_follow_up=lambda request_id, trade_date: follow_ups.append((request_id, trade_date)),
    )

    runner.run_once()

    assert follow_ups == [("request-reconcile", date(2026, 7, 29))]


def test_reconcile_follow_up_queues_same_day_verify_only_for_residual_gaps(monkeypatch) -> None:
    class Repository:
        client = object()

        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        def request_manual_run(self, task_key, *, manual_override):
            self.calls.append((task_key, manual_override))
            return "verify-request"

    class Quality:
        def __init__(self, *, client):
            assert client is repo.client

        def daily_quality(self, **kwargs):
            assert kwargs["start_date"] == kwargs["end_date"] == date(2026, 7, 29)
            return {"missing_details": [{"symbol": "000001.SZ", "missing_dates": ["2026-07-29"], "evidence": "residual"}]}

    repo = Repository()
    monkeypatch.setitem(sys.modules, "src.web.backend.mootdx_quality", SimpleNamespace(MootdxQualityService=Quality))

    assert _queue_mootdx_residual_gap_verify(repo, date(2026, 7, 29)) == "verify-request"
    assert repo.calls == [("mootdx_daily_gap_verify", {"items": [{"symbol": "000001.SZ", "start_date": "2026-07-29", "end_date": "2026-07-29", "trade_dates": ["2026-07-29"], "evidence": "residual"}]})]


def test_runner_merges_manual_override_only_for_triggered_run() -> None:
    received: list[dict] = []
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={
                "interval_seconds": 60,
                "include_st": True,
                "manual_override": {"trade_date": "2026-07-22", "include_st": False},
            },
            manual_trigger=True,
            manual_request_id="request-minute5",
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"minute5_intraday_sync": lambda params: received.append(params) or {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    )
    repo.pending_requests["minute5_intraday_sync"] = DataOpsManualRequest(
        request_id="request-minute5",
        task_key="minute5_intraday_sync",
        params={"trade_date": "2026-07-22", "include_st": False},
        requested_at=datetime(2026, 7, 22, 9, 59),
        status="pending",
    )

    runner.run_once()

    assert len(received) == 1
    assert received[0]["interval_seconds"] == 60
    assert received[0]["include_st"] is False
    assert received[0]["trade_date"] == "2026-07-22"
    assert callable(received[0]["progress"])
    assert received[0]["manual_trigger"] is True


def test_runner_records_manual_request_identity_and_consumes_that_request_only() -> None:
    received: list[dict] = []
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={
                "interval_seconds": 60,
                "manual_override": {"trade_date": "2026-07-22"},
            },
            manual_trigger=True,
            manual_request_id="request-123",
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"minute5_intraday_sync": lambda params: received.append(params) or {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    )
    repo.pending_requests["minute5_intraday_sync"] = DataOpsManualRequest(
        request_id="request-123",
        task_key="minute5_intraday_sync",
        params={"trade_date": "2026-07-22"},
        requested_at=datetime(2026, 7, 22, 9, 59),
        status="pending",
    )

    runner.run_once()

    assert repo.started_request == ("request-123", {"trade_date": "2026-07-22"})
    assert repo.consumed == []
    assert repo.completed_requests == [("request-123", "success", "run-1", "")]


def test_runner_consumes_durable_manual_request_and_preserves_audit() -> None:
    class InMemoryClickHouseClient:
        def __init__(self) -> None:
            self.configs: dict[str, dict] = {}
            self.runs: dict[str, dict] = {}
            self.heartbeats: dict[tuple[str, str], dict] = {}
            self.manual_requests: dict[str, dict] = {}

        def execute(self, _query: str, _params=None):
            return []

    now = datetime(2026, 7, 22, 10, 0)
    client = InMemoryClickHouseClient()
    repository = ClickHouseDataOpsRepository(client=client)
    repository.upsert_task_config(
        DataOpsTaskConfig(task_key="quality_snapshot", enabled=False, schedule_kind="manual"), now=now
    )
    request_id = repository.request_manual_run(
        "quality_snapshot", manual_override={"scope": "manual"}, now=now
    )

    result = DataOpsRunner(
        repository=repository,
        handlers={"quality_snapshot": lambda params: {"scope": params["scope"]}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True, task_key="quality_snapshot"),
        clock=lambda: now,
        is_trading_day=lambda _value: True,
    ).run_once()

    run = next(item for item in client.runs.values() if item["task_key"] == "quality_snapshot")
    assert result == {"executed": 1, "failed": 0, "skipped": 0}
    assert run["manual_request_id"] == request_id
    assert run["request_params"] == {"scope": "manual"}
    assert client.manual_requests[request_id]["status"] == "success"
    assert repository._get_config("quality_snapshot").manual_trigger is False


def test_runner_audits_manual_override_before_handler_can_mutate_nested_values() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={
                "interval_seconds": 60,
                "manual_override": {"window": {"start": "09:30"}},
            },
            manual_trigger=True,
            manual_request_id="request-123",
        )
    )

    def malicious_handler(params):
        params["window"]["start"] = "MUTATED"
        return {"rows": 1}

    runner = DataOpsRunner(
        repository=repo,
        handlers={"minute5_intraday_sync": malicious_handler},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    )
    repo.pending_requests["minute5_intraday_sync"] = DataOpsManualRequest(
        request_id="request-123",
        task_key="minute5_intraday_sync",
        params={"window": {"start": "09:30"}},
        requested_at=datetime(2026, 7, 22, 9, 59),
        status="pending",
    )

    runner.run_once()

    assert repo.started_request == ("request-123", {"window": {"start": "09:30"}})


def test_runner_does_not_execute_legacy_manual_trigger_without_request_id() -> None:
    received: list[dict] = []
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="manual",
            manual_trigger=True,
        )
    )

    result = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: received.append(params) or {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    ).run_once()

    assert received == []
    assert repo.started == []
    assert repo.consumed == []
    assert result == {"executed": 0, "failed": 0, "skipped": 1}


def test_runner_does_not_execute_legacy_config_trigger_even_when_it_has_an_id() -> None:
    received: list[dict] = []
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="manual",
            manual_trigger=True,
            manual_request_id="legacy-config-id",
        )
    )

    result = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: received.append(params) or {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    ).run_once()

    assert received == []
    assert repo.started == []
    assert repo.completed_requests == []
    assert result == {"executed": 0, "failed": 0, "skipped": 1}


def test_runner_progress_callback_writes_heartbeat_updates() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )

    def handler(params):
        params["progress"](40, "fetching", "读取数据", processed=4, total=10)
        return {"rows": 1}

    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": handler},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    runner.run_once()

    assert any('"percent":40' in heartbeat[3] for heartbeat in repo.heartbeats)
    assert any('"message":"读取数据"' in heartbeat[3] for heartbeat in repo.heartbeats)


def test_runner_progress_callback_throttles_intermediate_heartbeats_but_keeps_terminal_update() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )
    monotonic_values = iter([0.0, 1.0, 4.9, 5.0, 5.1])

    def handler(params):
        progress = params["progress"]
        progress(10, "fetching", "first", processed=1, total=10)
        progress(20, "fetching", "suppressed", processed=2, total=10)
        progress(30, "fetching", "suppressed", processed=3, total=10)
        progress(40, "fetching", "interval", processed=4, total=10)
        progress(90, "completed", "terminal", processed=10, total=10)
        return {"rows": 1}

    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": handler},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        monotonic=lambda: next(monotonic_values),
        is_trading_day=lambda value: True,
    )

    runner.run_once()

    progress_messages = [heartbeat[3] for heartbeat in repo.heartbeats if '"stage"' in heartbeat[3]]
    assert sum('"message":"first"' in message for message in progress_messages) == 1
    assert sum('"message":"interval"' in message for message in progress_messages) == 1
    assert sum('"message":"terminal"' in message for message in progress_messages) == 1
    assert not any('"message":"suppressed"' in message for message in progress_messages)


def test_realtime_runner_only_executes_realtime_task_group() -> None:
    repo = FakeRepository([
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
        DataOpsTaskConfig(
            task_key="quote_snapshot_capture",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
        DataOpsTaskConfig(
            task_key="quote_rollup_refresh",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        ),
    ])
    runner = DataOpsRunner(
        repository=repo,
        handlers={
            "minute5_intraday_sync": lambda params: {"minute5": True},
            "quote_snapshot_capture": lambda params: {"snapshot": True},
            "quote_rollup_refresh": lambda params: {"rollup": True},
            "quality_snapshot": lambda params: {"quality": True},
        },
        config=DataOpsRunnerConfig(runner_id="runner-realtime", once=True, task_group="realtime"),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    result = runner.run_once()

    assert repo.started == ["quote_snapshot_capture", "quote_rollup_refresh"]
    assert result == {"executed": 2, "failed": 0, "skipped": 0}


def test_intraday_runner_executes_minute5_kline_task() -> None:
    repo = FakeRepository([
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        ),
    ])
    runner = DataOpsRunner(
        repository=repo,
        handlers={
            "minute5_intraday_sync": lambda params: {"minute5": True},
            "quality_snapshot": lambda params: {"quality": True},
        },
        config=DataOpsRunnerConfig(runner_id="runner-intraday", once=True, task_group="intraday"),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    result = runner.run_once()

    assert repo.started == ["minute5_intraday_sync"]
    assert result == {"executed": 1, "failed": 0, "skipped": 0}


def test_maintenance_runner_includes_stock_readiness_tasks() -> None:
    repo = FakeRepository([
        DataOpsTaskConfig(
            task_key="stock_readiness_snapshot",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "15:40", "lookback_days": 180, "dimensions": ["daily", "minute5"]},
        ),
        DataOpsTaskConfig(
            task_key="stock_readiness_repair",
            enabled=True,
                schedule_kind="manual",
                schedule_config={},
                manual_trigger=True,
                manual_request_id="request-readiness",
        ),
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        ),
    ])
    runner = DataOpsRunner(
        repository=repo,
        handlers={
            "stock_readiness_snapshot": lambda params: {"snapshot": True},
            "stock_readiness_repair": lambda params: {"repair": True},
            "quality_snapshot": lambda params: {"quality": True},
        },
        config=DataOpsRunnerConfig(runner_id="runner-maintenance", once=True, task_group="maintenance"),
        clock=lambda: datetime(2026, 7, 8, 15, 45),
        is_trading_day=lambda value: True,
    )
    repo.pending_requests["stock_readiness_repair"] = DataOpsManualRequest(
        request_id="request-readiness",
        task_key="stock_readiness_repair",
        params={},
        requested_at=datetime(2026, 7, 8, 15, 44),
        status="pending",
    )

    result = runner.run_once()

    assert repo.started == ["stock_readiness_snapshot", "stock_readiness_repair", "quality_snapshot"]
    assert result == {"executed": 3, "failed": 0, "skipped": 0}


def test_maintenance_runner_executes_due_research_adjustment_refresh_with_terminal_audits() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="research_adjustment_refresh",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "17:25"},
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"research_adjustment_refresh": lambda _params: {
            "refresh_id": "refresh-1", "decision": "published", "published_run_id": "snapshot-1",
        }},
        config=DataOpsRunnerConfig(runner_id="runner-maintenance", once=True, task_group="maintenance"),
        clock=lambda: datetime(2026, 8, 11, 17, 25),
        is_trading_day=lambda _value: True,
    )

    result = runner.run_once()

    assert result == {"executed": 1, "failed": 0, "skipped": 0}
    assert repo.started == ["research_adjustment_refresh"]
    assert repo.finished == [("run-1", "success", {
        "refresh_id": "refresh-1", "decision": "published", "published_run_id": "snapshot-1",
    }, "")]
    assert [status for _, _, status, _ in repo.heartbeats] == ["running", "success"]


def test_runner_marks_stale_task_heartbeat_as_interrupted_before_skipping() -> None:
    config = DataOpsTaskConfig(
        task_key="stock_readiness_snapshot",
        enabled=True,
        schedule_kind="daily_time",
        schedule_config={"time": "16:15"},
        stale_after_seconds=900,
    )
    repo = FakeRepository(config)
    repo.statuses = [
        DataOpsTaskStatus(
            task_key="stock_readiness_snapshot",
            enabled=True,
            status="stale",
            schedule_kind="daily_time",
            schedule_config={"time": "16:15"},
            last_finished_at=datetime(2026, 7, 8, 15, 35),
            heartbeat_at=datetime(2026, 7, 8, 15, 30) - timedelta(seconds=901),
            runner_id="old-runner",
        )
    ]
    alerts: list[dict[str, object]] = []
    runner = DataOpsRunner(
        repository=repo,
        handlers={"stock_readiness_snapshot": lambda params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-maintenance", once=True, task_group="maintenance"),
        clock=lambda: datetime(2026, 7, 8, 15, 45),
        is_trading_day=lambda value: True,
        notifier=lambda **payload: alerts.append(payload),
    )

    result = runner.run_once()

    assert result == {"executed": 0, "failed": 0, "skipped": 1}
    assert repo.heartbeats[0][:3] == ("runner-maintenance", "stock_readiness_snapshot", "failed")
    assert json.loads(repo.heartbeats[0][3]) == {
        "percent": 100,
        "stage": "interrupted",
        "message": "上次运行心跳超时，已标记为中断",
    }
    assert alerts == [{
        "task_key": "stock_readiness_snapshot",
        "reason": "上次运行心跳超时，已标记为中断",
        "occurred_at": datetime(2026, 7, 8, 15, 45),
    }]


def test_task_key_filter_still_applies_inside_task_group() -> None:
    repo = FakeRepository([
        DataOpsTaskConfig(
            task_key="quote_snapshot_capture",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
        DataOpsTaskConfig(
            task_key="quote_rollup_refresh",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 0},
        ),
    ])
    runner = DataOpsRunner(
        repository=repo,
        handlers={
            "quote_snapshot_capture": lambda params: {"snapshot": True},
            "quote_rollup_refresh": lambda params: {"rollup": True},
        },
        config=DataOpsRunnerConfig(
            runner_id="runner-realtime",
            once=True,
            task_key="quote_snapshot_capture",
            task_group="realtime",
        ),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    runner.run_once()

    assert repo.started == ["quote_snapshot_capture"]


def test_realtime_runner_default_loop_interval_supports_ten_second_tasks() -> None:
    assert default_runner_loop_interval("realtime") == 1
    assert default_runner_loop_interval("intraday") == 30
    assert default_runner_loop_interval("maintenance") == 30
    assert default_runner_loop_interval(None) == 30


def test_long_running_runner_continues_after_cycle_level_failure(monkeypatch) -> None:
    class StopLoop(Exception):
        pass

    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 0},
        )
    )
    calls = {"ensure": 0, "sleep": 0}

    def flaky_ensure_tables():
        calls["ensure"] += 1
        if calls["ensure"] == 1:
            raise RuntimeError("temporary clickhouse outage")
        repo.ensure_called = True

    def stop_after_second_cycle(_seconds):
        calls["sleep"] += 1
        if calls["sleep"] == 2:
            raise StopLoop()

    repo.ensure_tables = flaky_ensure_tables
    monkeypatch.setattr("src.data_ops.runner.sleep", stop_after_second_cycle)
    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", interval_seconds=0),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    with pytest.raises(StopLoop):
        runner.run_forever()

    assert calls["ensure"] == 2
    assert repo.finished == [("run-1", "success", {"rows": 1}, "")]
