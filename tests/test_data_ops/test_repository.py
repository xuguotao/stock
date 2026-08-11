from __future__ import annotations

from datetime import datetime, timedelta
import threading
import time

from clickhouse_driver.errors import NetworkError

from src.data_ops.models import DataOpsTaskConfig, encode_progress_message
from src.data_ops.repository import ClickHouseDataOpsRepository


class FakeClickHouseClient:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.configs: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.heartbeats: dict[tuple[str, str], dict] = {}
        self.manual_requests: dict[str, dict] = {}

    def execute(self, query: str, params=None):
        self.commands.append(" ".join(query.split()))
        return []


class ConcurrentDetectingClient(FakeClickHouseClient):
    def __init__(self) -> None:
        super().__init__()
        self._active = 0
        self.max_active = 0
        self._state_lock = threading.Lock()

    def execute(self, query: str, params=None):
        with self._state_lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        time.sleep(0.02)
        with self._state_lock:
            self._active -= 1
        return super().execute(query, params)


def test_repository_serializes_concurrent_clickhouse_queries() -> None:
    client = ConcurrentDetectingClient()
    repo = ClickHouseDataOpsRepository(client=client)
    threads = [threading.Thread(target=repo._execute, args=("select 1",)) for _ in range(4)]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert client.max_active == 1


def test_repository_ensures_tables_and_seeds_defaults() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)

    repo.ensure_tables()
    repo.seed_default_configs(now=datetime(2026, 6, 12, 9, 0))

    assert any("data_ops_task_config" in command for command in client.commands)
    assert set(client.configs) == {
        "post_close_maintenance",
        "stock_master_sync",
        "minute5_intraday_sync",
        "quote_snapshot_capture",
        "quote_rollup_refresh",
        "quality_snapshot",
        "stock_readiness_snapshot",
        "stock_readiness_repair",
        "minute5_quality_repair",
        "data_health_repair",
        "mootdx_daily_gap_repair",
        "mootdx_daily_gap_verify",
        "mootdx_daily_gap_review",
        "research_adjustment_refresh",
        "mootdx_daily_server_health",
        "mootdx_stock_catalog_sync",
        "mootdx_daily_kline_sync",
        "mootdx_daily_kline_reconcile",
        "mootdx_xdxr_sync",
        "stock_universe_profile_refresh",
        "baostock_ingestion_audit",
            "baostock_trade_dates_sync",
            "baostock_stock_catalog_sync",
            "baostock_stock_catalog_daily_sync",
            "baostock_stock_basic_sync",
        }


def test_repository_migrates_manual_request_audit_columns_idempotently() -> None:
    client = FakeClickHouseClient()

    ClickHouseDataOpsRepository(client=client).ensure_tables()

    assert any(
        "alter table data_ops_task_config add column if not exists manual_request_id" in command
        for command in client.commands
    )
    assert any(
        "alter table data_ops_task_runs add column if not exists manual_request_id" in command
        for command in client.commands
    )
    assert any(
        "alter table data_ops_task_runs add column if not exists request_params" in command
        for command in client.commands
    )
    assert any(
        "data_ops_task_config" in command and "engine = ReplacingMergeTree(request_version)" in command
        for command in client.commands
    )
    assert any(
        "data_ops_manual_requests" in command and "engine = ReplacingMergeTree(request_version)" in command
        for command in client.commands
    )
    assert any(
        "alter table data_ops_manual_requests add column if not exists request_version" in command
        for command in client.commands
    )


def test_repository_returns_one_manual_request_lifecycle_with_its_run_and_heartbeat() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(DataOpsTaskConfig(task_key="mootdx_daily_gap_review", enabled=False, schedule_kind="manual"))
    request_id = repo.request_manual_run(
        "mootdx_daily_gap_review",
        manual_override={"symbol": "000001.SZ", "start_date": "2026-07-10", "end_date": "2026-07-10", "reason": "停牌"},
        now=datetime(2026, 7, 27, 10, 0),
    )
    request = repo.claim_next_manual_request("mootdx_daily_gap_review", "runner-maintenance", now=datetime(2026, 7, 27, 10, 1))
    assert request is not None
    run_id = repo.start_run("mootdx_daily_gap_review", "runner-maintenance", manual_request_id=request_id, request_params=request.params, now=datetime(2026, 7, 27, 10, 1))
    repo.write_heartbeat("runner-maintenance", "mootdx_daily_gap_review", "running", "写入审计", now=datetime(2026, 7, 27, 10, 2))
    repo.finish_run(run_id, "success", {"decision": "no_repair"}, "", now=datetime(2026, 7, 27, 10, 3))
    repo.complete_manual_request(request_id, status="success", run_id=run_id, error="", now=datetime(2026, 7, 27, 10, 3))

    lifecycle = repo.manual_request_lifecycle(request_id)

    assert lifecycle["request"].status == "success"
    assert lifecycle["request"].run_id == run_id
    assert lifecycle["run"]["manual_request_id"] == request_id
    assert lifecycle["heartbeat"] is None


def test_repository_lifecycle_returns_current_run_heartbeat_for_running_request() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(DataOpsTaskConfig(task_key="mootdx_daily_gap_review", enabled=False, schedule_kind="manual"))
    request_id = repo.request_manual_run("mootdx_daily_gap_review", manual_override={"symbol": "000001.SZ"}, now=datetime(2026, 7, 27, 10, 0))
    request = repo.claim_next_manual_request("mootdx_daily_gap_review", "runner-maintenance", now=datetime(2026, 7, 27, 10, 1))
    assert request is not None
    repo.start_run("mootdx_daily_gap_review", "runner-maintenance", manual_request_id=request_id, now=datetime(2026, 7, 27, 10, 1))
    repo.write_heartbeat("runner-maintenance", "mootdx_daily_gap_review", "running", "写入审计", now=datetime(2026, 7, 27, 10, 2))

    lifecycle = repo.manual_request_lifecycle(request_id)

    assert lifecycle["request"].status == "running"
    assert lifecycle["heartbeat"]["message"] == "写入审计"


def test_repository_lifecycle_does_not_attach_a_later_heartbeat_to_terminal_request() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(DataOpsTaskConfig(task_key="mootdx_daily_gap_review", enabled=False, schedule_kind="manual"))
    request_id = repo.request_manual_run("mootdx_daily_gap_review", manual_override={"symbol": "000001.SZ"}, now=datetime(2026, 7, 27, 10, 0))
    request = repo.claim_next_manual_request("mootdx_daily_gap_review", "runner-maintenance", now=datetime(2026, 7, 27, 10, 1))
    assert request is not None
    run_id = repo.start_run("mootdx_daily_gap_review", "runner-maintenance", manual_request_id=request_id, now=datetime(2026, 7, 27, 10, 1))
    repo.finish_run(run_id, "success", {"decision": "no_repair"}, "", now=datetime(2026, 7, 27, 10, 2))
    repo.complete_manual_request(request_id, status="success", run_id=run_id, error="", now=datetime(2026, 7, 27, 10, 2))
    repo.write_heartbeat("runner-maintenance", "mootdx_daily_gap_review", "running", "下一条请求", now=datetime(2026, 7, 27, 10, 3))

    lifecycle = repo.manual_request_lifecycle(request_id)

    assert lifecycle["heartbeat"] is None


def test_repository_marks_running_manual_request_failed_when_heartbeat_is_interrupted() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(DataOpsTaskConfig(task_key="mootdx_daily_gap_repair", enabled=False, schedule_kind="manual"))
    request_id = repo.request_manual_run("mootdx_daily_gap_repair", manual_override={"items": []}, now=datetime(2026, 7, 27, 10, 0))
    request = repo.claim_next_manual_request("mootdx_daily_gap_repair", "runner-maintenance", now=datetime(2026, 7, 27, 10, 1))
    assert request is not None
    run_id = repo.start_run("mootdx_daily_gap_repair", "runner-maintenance", manual_request_id=request_id, now=datetime(2026, 7, 27, 10, 1))

    repo.mark_task_interrupted("mootdx_daily_gap_repair", "runner-maintenance", "心跳超时", now=datetime(2026, 7, 27, 10, 10))

    lifecycle = repo.manual_request_lifecycle(request_id)
    assert lifecycle["request"].status == "failed"
    assert lifecycle["request"].run_id == run_id
    assert lifecycle["run"]["status"] == "failed"
    assert lifecycle["request"].error == "心跳超时"


def test_repository_upgrades_legacy_stock_readiness_snapshot_default_config() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="stock_readiness_snapshot",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "15:40"},
        ),
        now=datetime(2026, 7, 8, 10, 0),
    )

    repo.seed_default_configs(now=datetime(2026, 7, 8, 10, 1))

    snapshot = repo._get_config("stock_readiness_snapshot")
    assert snapshot.schedule_config == {
        "time": "15:40",
        "lookback_days": 180,
        "dimensions": ["daily", "minute5"],
    }


def test_repository_adds_mootdx_connection_defaults_without_overwriting_schedule() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="mootdx_daily_kline_sync",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "15:40", "limit": 300},
        ),
        now=datetime(2026, 7, 13, 23, 0),
    )

    repo.seed_default_configs(now=datetime(2026, 7, 13, 23, 1))

    daily = repo._get_config("mootdx_daily_kline_sync")
    assert daily.schedule_config == {
        "time": "15:40",
        "limit": 300,
        "rate_limit": 0.02,
        "timeout": 15,
        "bestip": False,
        "server": "117.34.114.27:7709",
        "daily_server_candidates": ["117.34.114.27:7709", "220.178.55.71:7709"],
    }


def test_repository_adds_mootdx_xdxr_connection_defaults_without_overwriting_schedule() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="mootdx_xdxr_sync",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "17:45", "limit": 300},
        ),
        now=datetime(2026, 7, 13, 23, 0),
    )

    repo.seed_default_configs(now=datetime(2026, 7, 13, 23, 1))

    xdxr = repo._get_config("mootdx_xdxr_sync")
    assert xdxr.schedule_config == {
        "time": "17:45",
        "limit": 300,
        "rate_limit": 0.02,
        "timeout": 10,
        "bestip": False,
    }


def test_repository_upserts_config_and_lists_status() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    now = datetime(2026, 6, 12, 9, 0)

    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=False,
            schedule_kind="manual",
            schedule_config={},
        ),
        now=now,
    )
    statuses = repo.list_task_statuses(now=now)

    assert statuses[0].task_key == "quality_snapshot"
    assert statuses[0].enabled is False
    assert statuses[0].status == "disabled"


def test_repository_records_run_and_heartbeat() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 6, 12, 10, 0)
    finished = started + timedelta(seconds=3)

    run_id = repo.start_run("quality_snapshot", "runner-a", now=started)
    repo.finish_run(run_id, "success", {"rows": 3}, "", now=finished)
    repo.write_heartbeat("runner-a", "quality_snapshot", "running", "working", now=started)

    assert client.runs[run_id]["status"] == "success"
    assert client.runs[run_id]["duration_seconds"] == 3.0
    assert client.heartbeats[("runner-a", "quality_snapshot")]["message"] == "working"


def test_repository_lists_task_runs_newest_first_with_decoded_audit_fields() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    earlier_run_id = repo.start_run(
        "quality_snapshot", "runner-a", manual_request_id="request-earlier",
        request_params={"scope": "daily"}, now=datetime(2026, 7, 22, 10, 0),
    )
    repo.finish_run(earlier_run_id, "success", {"rows": 3}, "", now=datetime(2026, 7, 22, 10, 1))
    later_run_id = repo.start_run(
        "quality_snapshot", "runner-b", manual_request_id="request-later",
        request_params={"scope": "retry"}, now=datetime(2026, 7, 22, 11, 0),
    )

    runs = repo.list_task_runs("quality_snapshot", limit=1)

    assert runs == [{
        "run_id": later_run_id, "task_key": "quality_snapshot", "status": "running",
        "started_at": datetime(2026, 7, 22, 11, 0), "finished_at": None,
        "duration_seconds": 0.0, "result": {}, "error": "",
        "manual_request_id": "request-later", "request_params": {"scope": "retry"},
    }]


def test_repository_lists_task_runs_from_clickhouse_in_started_order() -> None:
    class RunHistoryClient:
        def __init__(self) -> None:
            self.commands: list[str] = []
            self.params = None

        def execute(self, query: str, params=None):
            self.commands.append(" ".join(query.split()))
            self.params = params
            return [
                ("run-2", "quality_snapshot", "failed", datetime(2026, 7, 22, 11, 0),
                 datetime(2026, 7, 22, 11, 2), 120.0, '{"rows":2}', "timeout", "request-2", '{"scope":"retry"}'),
            ]

    client = RunHistoryClient()

    runs = ClickHouseDataOpsRepository(client=client).list_task_runs("quality_snapshot", limit=20)

    assert runs[0]["run_id"] == "run-2"
    assert runs[0]["result"] == {"rows": 2}
    assert runs[0]["request_params"] == {"scope": "retry"}
    assert client.params == {"task_key": "quality_snapshot", "limit": 20}
    assert any("order by started_at desc" in command and "limit %(limit)s" in command for command in client.commands)


def test_repository_lists_distinct_clickhouse_runs_preferring_terminal_append_row() -> None:
    running = (
        "run-2", "quality_snapshot", "running", datetime(2026, 7, 22, 11, 0),
        None, 0.0, "{}", "", "request-2", '{"scope":"retry"}',
    )
    finished = (
        "run-2", "quality_snapshot", "success", datetime(2026, 7, 22, 11, 0),
        datetime(2026, 7, 22, 11, 2), 120.0, '{"rows":2}', "", "request-2", '{"scope":"retry"}',
    )
    newer = (
        "run-3", "quality_snapshot", "running", datetime(2026, 7, 22, 12, 0),
        None, 0.0, "{}", "", None, "{}",
    )

    class AppendOnlyRunHistoryClient:
        def __init__(self) -> None:
            self.commands: list[str] = []
            self.params: dict | None = None
            self.source_rows = [running, finished, newer]

        def execute(self, query: str, params=None):
            command = " ".join(query.split())
            self.commands.append(command)
            self.params = params
            assert "argMax" in command
            assert "group by run_id" in command
            assert "tuple(isNotNull(finished_at),finished_at)" in "".join(command.split())
            task_rows = [row for row in self.source_rows if row[1] == params["task_key"]]
            latest_by_run_id = {}
            for row in task_rows:
                completion_rank = (row[4] is not None, row[4] or datetime.min)
                if row[0] not in latest_by_run_id or completion_rank > latest_by_run_id[row[0]][0]:
                    latest_by_run_id[row[0]] = (completion_rank, row)
            return sorted(
                (row for _rank, row in latest_by_run_id.values()), key=lambda row: row[3], reverse=True,
            )[:params["limit"]]

    client = AppendOnlyRunHistoryClient()

    runs = ClickHouseDataOpsRepository(client=client).list_task_runs("quality_snapshot", limit=2)

    assert len(runs) == 2
    assert [run["run_id"] for run in runs] == ["run-3", "run-2"]
    assert runs[0]["status"] == "running"
    assert runs[0]["finished_at"] is None
    assert runs[1]["status"] == "success"
    assert client.params == {"task_key": "quality_snapshot", "limit": 2}
    assert any("argMax" in command and "group by run_id" in command for command in client.commands)


def test_repository_latest_run_query_prefers_completed_append_row() -> None:
    class QueryOnlyClient:
        def __init__(self) -> None:
            self.commands: list[str] = []

        def execute(self, query: str, params=None):
            self.commands.append(" ".join(query.split()))
            return []

    client = QueryOnlyClient()
    repo = ClickHouseDataOpsRepository(client=client)

    repo._latest_run("quality_snapshot")

    assert any("order by started_at desc, isNull(finished_at) asc, finished_at desc" in command for command in client.commands)


def test_repository_reads_pre_audit_run_tuple_without_losing_history() -> None:
    class LegacyRunClient:
        def execute(self, query: str, params=None):
            if "from data_ops_task_runs" in query:
                return [
                    ("legacy-run", "quality_snapshot", "success", datetime(2026, 7, 1, 10, 0),
                     datetime(2026, 7, 1, 10, 1), 1.0, '{"rows":1}', "")
                ]
            return []

    run = ClickHouseDataOpsRepository(client=LegacyRunClient())._latest_run("quality_snapshot")

    assert run is not None
    assert run["manual_request_id"] is None
    assert run["request_params"] == {}


def test_repository_finish_run_can_complete_existing_clickhouse_run() -> None:
    class ExistingRunClient:
        def __init__(self) -> None:
            self.inserted: list[tuple] = []

        def execute(self, query: str, params=None):
            normalized = " ".join(query.split())
            if "select run_id, task_key, status, started_at" in normalized and "where run_id" in normalized:
                return [("run-existing", "quality_snapshot", "running", datetime(2026, 7, 8, 10, 0), None, 0.0, "{}", "")]
            if normalized.startswith("insert into data_ops_task_runs"):
                self.inserted.extend(params)
            return []

    client = ExistingRunClient()
    repo = ClickHouseDataOpsRepository(client=client)

    repo.finish_run("run-existing", "failed", {}, "interrupted", now=datetime(2026, 7, 8, 11, 0))

    assert client.inserted[0][1] == "quality_snapshot"
    assert client.inserted[0][2] == "failed"
    assert client.inserted[0][3] == datetime(2026, 7, 8, 10, 0)
    assert client.inserted[0][4] == datetime(2026, 7, 8, 11, 0)


def test_repository_decodes_heartbeat_progress() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    now = datetime(2026, 6, 12, 10, 0)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={},
        ),
        now=now,
    )
    repo.write_heartbeat(
        "runner-a",
        "quality_snapshot",
        "running",
        encode_progress_message(percent=45, stage="fetching", message="读取质量状态", processed=9, total=20),
        now=now,
    )

    status = repo.list_task_statuses(now=now)[0]

    assert status.status == "running"
    assert status.progress_percent == 45
    assert status.progress_stage == "fetching"
    assert status.progress_message == "读取质量状态"
    assert status.progress_processed == 9
    assert status.progress_total == 20


def test_repository_running_heartbeat_suppresses_previous_error() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 6, 12, 10, 0)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={},
        ),
        now=started,
    )
    run_id = repo.start_run("minute5_intraday_sync", "runner-a", now=started)
    repo.finish_run(run_id, "failed", {}, "previous failure", now=started + timedelta(seconds=10))
    repo.write_heartbeat(
        "runner-b",
        "minute5_intraday_sync",
        "running",
        encode_progress_message(percent=20, stage="fetching", message="继续同步"),
        now=started + timedelta(seconds=20),
    )

    status = repo.list_task_statuses(now=started + timedelta(seconds=30))[0]

    assert status.status == "running"
    assert status.last_error == ""
    assert status.runner_id == "runner-b"


def test_repository_failed_heartbeat_interrupts_unfinished_running_run() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 7, 8, 10, 0)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 300},
        ),
        now=started,
    )
    repo.start_run("quality_snapshot", "runner-a", now=started)
    repo.write_heartbeat("runner-b", "quality_snapshot", "failed", "interrupted", now=started + timedelta(hours=1))

    status = repo.list_task_statuses(now=started + timedelta(hours=1, minutes=1))[0]

    assert status.status == "failed"
    assert status.runner_id == "runner-b"


def test_repository_marks_latest_running_task_interrupted() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 7, 8, 10, 0)
    interrupted_at = started + timedelta(hours=1)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 300},
        ),
        now=started,
    )
    run_id = repo.start_run("quality_snapshot", "runner-a", now=started)

    repo.mark_task_interrupted("quality_snapshot", "runner-b", "上次运行心跳超时，已标记为中断", now=interrupted_at)

    assert client.runs[run_id]["status"] == "failed"
    assert client.runs[run_id]["finished_at"] == interrupted_at
    assert client.heartbeats[("runner-b", "quality_snapshot")]["status"] == "failed"


def test_repository_does_not_mark_completed_task_stale_after_heartbeat_grace() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 6, 12, 10, 0)
    finished = started + timedelta(seconds=3)
    checked = started + timedelta(seconds=400)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 300},
            stale_after_seconds=180,
        ),
        now=started,
    )
    run_id = repo.start_run("quality_snapshot", "runner-a", now=started)
    repo.finish_run(run_id, "success", {"rows": 3}, "", now=finished)
    repo.write_heartbeat("runner-a", "quality_snapshot", "success", "completed", now=finished)

    status = repo.list_task_statuses(now=checked)[0]

    assert status.status == "success"


def test_repository_marks_running_task_stale_after_heartbeat_grace() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 6, 12, 10, 0)
    checked = started + timedelta(seconds=400)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="interval",
            schedule_config={"interval_seconds": 300},
            stale_after_seconds=180,
        ),
        now=started,
    )
    repo.start_run("quality_snapshot", "runner-a", now=started)
    repo.write_heartbeat("runner-a", "quality_snapshot", "running", "working", now=started)

    status = repo.list_task_statuses(now=checked)[0]

    assert status.status == "stale"


def test_repository_manual_trigger_is_reconciled_after_durable_request_completion() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(task_key="quality_snapshot", enabled=True, schedule_kind="interval", schedule_config={}),
        now=datetime(2026, 6, 12, 9, 0),
    )

    request_id = repo.request_manual_run("quality_snapshot", now=datetime(2026, 6, 12, 9, 1))
    assert repo.list_task_configs()[0].manual_trigger is True

    repo.claim_next_manual_request("quality_snapshot", "runner-a", now=datetime(2026, 6, 12, 9, 2))
    repo.complete_manual_request(
        request_id,
        status="success",
        run_id="run-1",
        error="",
        now=datetime(2026, 6, 12, 9, 3),
    )
    assert repo.list_task_configs()[0].manual_trigger is False


def test_repository_manual_request_keeps_override_out_of_schedule_config() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 60},
        ),
        now=datetime(2026, 7, 22, 9, 0),
    )

    request_id = repo.request_manual_run(
        "minute5_intraday_sync",
        manual_override={"trade_date": "2026-07-22", "include_st": False},
        now=datetime(2026, 7, 22, 9, 1),
    )
    config = repo.list_task_configs()[0]
    assert config.schedule_config == {"interval_seconds": 60}
    assert client.manual_requests[request_id]["params"] == {
        "trade_date": "2026-07-22", "include_st": False,
    }


def test_repository_reuses_active_mootdx_reconcile_request_for_same_trade_date() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(task_key="mootdx_daily_kline_reconcile", enabled=True, schedule_kind="manual")
    )

    first_request_id = repo.request_manual_run(
        "mootdx_daily_kline_reconcile",
        manual_override={"trade_date": "2026-07-29"},
        now=datetime(2026, 7, 30, 9, 0),
    )
    duplicate_request_id = repo.request_manual_run(
        "mootdx_daily_kline_reconcile",
        manual_override={"trade_date": "2026-07-29"},
        now=datetime(2026, 7, 30, 9, 1),
    )

    assert duplicate_request_id == first_request_id
    assert len(client.manual_requests) == 1

    claimed = repo.claim_next_manual_request("mootdx_daily_kline_reconcile", "runner-a", now=datetime(2026, 7, 30, 9, 2))
    assert claimed is not None
    assert repo.request_manual_run(
        "mootdx_daily_kline_reconcile",
        manual_override={"trade_date": "2026-07-29"},
        now=datetime(2026, 7, 30, 9, 3),
    ) == first_request_id

    repo.complete_manual_request(
        first_request_id, status="success", run_id="run-1", error="", now=datetime(2026, 7, 30, 9, 4)
    )
    next_request_id = repo.request_manual_run(
        "mootdx_daily_kline_reconcile",
        manual_override={"trade_date": "2026-07-29"},
        now=datetime(2026, 7, 30, 9, 5),
    )

    assert next_request_id != first_request_id
    assert len(client.manual_requests) == 2


def test_repository_manual_request_id_is_persisted_and_only_matching_request_is_consumed() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="minute5_intraday_sync",
            enabled=True,
            schedule_kind="market_interval",
            schedule_config={"interval_seconds": 60},
        ),
        now=datetime(2026, 7, 22, 9, 0),
    )

    first_request_id = repo.request_manual_run(
        "minute5_intraday_sync",
        manual_override={"trade_date": "2026-07-22"},
        now=datetime(2026, 7, 22, 9, 1),
    )
    second_request_id = repo.request_manual_run(
        "minute5_intraday_sync",
        manual_override={"trade_date": "2026-07-23"},
        now=datetime(2026, 7, 22, 9, 2),
    )

    assert first_request_id != second_request_id
    assert repo.consume_manual_trigger(
        "minute5_intraday_sync", manual_request_id=first_request_id, now=datetime(2026, 7, 22, 9, 3)
    ) is False
    config = repo.list_task_configs()[0]
    assert config.manual_trigger is True
    assert config.manual_request_id == second_request_id
    assert config.schedule_config == {"interval_seconds": 60}
    assert client.manual_requests[second_request_id]["params"] == {"trade_date": "2026-07-23"}

    assert repo.consume_manual_trigger(
        "minute5_intraday_sync", manual_request_id=second_request_id, now=datetime(2026, 7, 22, 9, 4)
    ) is False
    assert repo.list_task_configs()[0].manual_trigger is True


def test_repository_keeps_newer_pending_manual_request_after_older_request_completes() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(task_key="quality_snapshot", enabled=True, schedule_kind="manual"),
        now=datetime(2026, 7, 22, 9, 0),
    )
    lifecycle_at = datetime(2026, 7, 22, 9, 1)
    first_request_id = repo.request_manual_run(
        "quality_snapshot", manual_override={"scope": "first"}, now=lifecycle_at
    )
    second_request_id = repo.request_manual_run(
        "quality_snapshot", manual_override={"scope": "second"}, now=lifecycle_at
    )
    pending_version = client.manual_requests[first_request_id]["request_version"]

    first = repo.claim_next_manual_request("quality_snapshot", "runner-a", now=lifecycle_at)
    assert first is not None
    assert first.request_id == first_request_id
    assert first.request_version > pending_version
    repo.complete_manual_request(
        first_request_id, status="success", run_id="run-first", error="", now=lifecycle_at
    )

    config = repo.list_task_configs()[0]
    assert config.manual_trigger is True
    assert repo.next_pending_manual_request("quality_snapshot").request_id == second_request_id
    assert client.manual_requests[first_request_id]["status"] == "success"
    assert client.manual_requests[first_request_id]["request_version"] > first.request_version
    assert client.manual_requests[second_request_id]["status"] == "pending"


def test_repository_records_manual_request_audit_on_task_run() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    started = datetime(2026, 7, 22, 10, 0)

    run_id = repo.start_run(
        "minute5_intraday_sync",
        "runner-a",
        manual_request_id="request-123",
        request_params={"trade_date": "2026-07-22", "include_st": False},
        now=started,
    )
    repo.finish_run(run_id, "success", {"rows": 3}, "", now=started + timedelta(seconds=1))

    run = client.runs[run_id]
    assert run["manual_request_id"] == "request-123"
    assert run["request_params"] == {"trade_date": "2026-07-22", "include_st": False}


def test_repository_rejects_missing_manual_request_id_when_consuming_trigger() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="quality_snapshot",
            enabled=True,
            schedule_kind="manual",
            manual_trigger=True,
        ),
        now=datetime(2026, 7, 22, 10, 0),
    )

    assert repo.consume_manual_trigger("quality_snapshot", manual_request_id=None) is False
    assert repo.list_task_configs()[0].manual_trigger is True


def test_repository_projects_pending_manual_trigger_as_queued_unless_runner_is_active() -> None:
    client = FakeClickHouseClient()
    repo = ClickHouseDataOpsRepository(client=client)
    now = datetime(2026, 7, 16, 10, 0)
    repo.upsert_task_config(
        DataOpsTaskConfig(
            task_key="mootdx_xdxr_sync",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "17:10"},
            manual_trigger=True,
            manual_triggered_at=now,
        ),
        now=now,
    )

    assert repo.list_task_statuses(now=now)[0].status == "queued"

    repo.write_heartbeat("runner-a", "mootdx_xdxr_sync", "running", "working", now=now)

    assert repo.list_task_statuses(now=now)[0].status == "running"


def test_repository_retries_once_after_clickhouse_socket_error() -> None:
    class BrokenThenWorkingSource:
        def __init__(self) -> None:
            self.calls = 0

        def _client_instance(self):
            self.calls += 1
            if self.calls == 1:
                class BrokenClient:
                    def execute(self, query, params=None):
                        raise OSError("bad fd")

                return BrokenClient()

            class WorkingClient:
                def execute(self, query, params=None):
                    return []

            return WorkingClient()

    source = BrokenThenWorkingSource()
    repo = ClickHouseDataOpsRepository()
    repo._source = source

    assert repo._execute("select 1") == []
    assert source.calls == 2


def test_repository_retries_once_after_clickhouse_network_error() -> None:
    class BrokenThenWorkingSource:
        def __init__(self) -> None:
            self.calls = 0

        def _client_instance(self):
            self.calls += 1
            if self.calls == 1:
                class BrokenClient:
                    def execute(self, query, params=None):
                        raise NetworkError("No route to host")

                return BrokenClient()

            class WorkingClient:
                def execute(self, query, params=None):
                    return []

            return WorkingClient()

    source = BrokenThenWorkingSource()
    repo = ClickHouseDataOpsRepository()
    repo._source = source

    assert repo._execute("select 1") == []
    assert source.calls == 2
