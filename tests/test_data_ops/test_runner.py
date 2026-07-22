from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from src.data_ops.handlers import build_default_handlers
from src.data_ops.models import DataOpsTaskConfig, DataOpsTaskStatus
from src.data_ops.repository import ClickHouseDataOpsRepository
from src.data_ops.runner import DataOpsRunner, DataOpsRunnerConfig, default_runner_loop_interval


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

    def ensure_tables(self):
        self.ensure_called = True

    def seed_default_configs(self):
        self.seed_called = True

    def list_task_configs(self):
        return self.configs

    def list_task_statuses(self, now=None):
        return self.statuses

    def start_run(self, task_key, runner_id, now=None):
        self.started.append(task_key)
        return "run-1"

    def finish_run(self, run_id, status, result, error, now=None):
        self.finished.append((run_id, status, result, error))

    def write_heartbeat(self, runner_id, task_key, status, message, now=None):
        self.heartbeats.append((runner_id, task_key, status, message))

    def consume_manual_trigger(self, task_key, now=None):
        self.consumed.append(task_key)
        return True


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

    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": fail},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: True,
    )

    result = runner.run_once()

    assert repo.finished == [("run-1", "failed", {}, "boom")]
    assert result["failed"] == 1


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


def test_runner_consumes_manual_trigger_after_execution() -> None:
    repo = FakeRepository(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=False,
            schedule_kind="manual",
            schedule_config={},
            manual_trigger=True,
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"quality_snapshot": lambda params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 6, 12, 10, 0),
        is_trading_day=lambda value: False,
    )

    runner.run_once()

    assert repo.consumed == ["quality_snapshot"]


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
        )
    )
    runner = DataOpsRunner(
        repository=repo,
        handlers={"minute5_intraday_sync": lambda params: received.append(params) or {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-a", once=True),
        clock=lambda: datetime(2026, 7, 22, 10, 0),
        is_trading_day=lambda _value: True,
    )

    runner.run_once()

    assert len(received) == 1
    assert received[0]["interval_seconds"] == 60
    assert received[0]["include_st"] is False
    assert received[0]["trade_date"] == "2026-07-22"
    assert callable(received[0]["progress"])
    assert received[0]["manual_trigger"] is True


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

    result = runner.run_once()

    assert repo.started == ["stock_readiness_snapshot", "stock_readiness_repair", "quality_snapshot"]
    assert result == {"executed": 3, "failed": 0, "skipped": 0}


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
    runner = DataOpsRunner(
        repository=repo,
        handlers={"stock_readiness_snapshot": lambda params: {"rows": 1}},
        config=DataOpsRunnerConfig(runner_id="runner-maintenance", once=True, task_group="maintenance"),
        clock=lambda: datetime(2026, 7, 8, 15, 45),
        is_trading_day=lambda value: True,
    )

    result = runner.run_once()

    assert result == {"executed": 0, "failed": 0, "skipped": 1}
    assert repo.heartbeats[0][:3] == ("runner-maintenance", "stock_readiness_snapshot", "failed")
    assert json.loads(repo.heartbeats[0][3]) == {
        "percent": 100,
        "stage": "interrupted",
        "message": "上次运行心跳超时，已标记为中断",
    }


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
