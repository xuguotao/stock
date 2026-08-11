from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient

from src.data_ops.models import DataOpsManualRequest, DataOpsTaskConfig, DataOpsTaskStatus
from src.web.backend.app import create_app


def test_importing_app_module_does_not_read_default_jobs_file() -> None:
    script = """
from pathlib import Path

default_jobs = (Path.cwd() / "data/web/jobs.json").resolve()
original_read_text = Path.read_text

def guarded_read_text(self, *args, **kwargs):
    if self.resolve() == default_jobs:
        raise RuntimeError(f"DEFAULT_JOBS_READ: {self}")
    return original_read_text(self, *args, **kwargs)

Path.read_text = guarded_read_text
import src.web.backend.app
"""

    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_lazy_asgi_entrypoint_creates_app_on_first_request(tmp_path, monkeypatch) -> None:
    import src.web.backend.app as app_module

    app_factory = app_module.create_app
    monkeypatch.setattr(app_module, "_default_app", None)
    monkeypatch.setattr(
        app_module,
        "create_app",
        lambda: app_factory(db_path=tmp_path / "jobs.json"),
    )

    response = TestClient(app_module.app).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


class FakeDataOpsRepository:
    def __init__(self) -> None:
        self.configs = {
            "quality_snapshot": DataOpsTaskConfig(
                task_key="quality_snapshot",
                enabled=True,
                schedule_kind="interval",
                schedule_config={"interval_seconds": 300},
            )
        }
        for task_key in ("mootdx_daily_gap_repair", "mootdx_daily_gap_verify", "mootdx_daily_gap_review"):
            self.configs[task_key] = DataOpsTaskConfig(task_key=task_key, enabled=False, schedule_kind="manual")
        self.manual_runs: list[tuple[str, dict | None]] = []
        self.manual_requests: dict[str, DataOpsManualRequest] = {}
        self.runs: list[dict] = []

    def ensure_tables(self):
        return None

    def seed_default_configs(self):
        return None

    def list_task_configs(self):
        return list(self.configs.values())

    def list_task_statuses(self, now=None):
        statuses = [
            DataOpsTaskStatus(
                task_key="quality_snapshot",
                enabled=self.configs["quality_snapshot"].enabled,
                status="success",
                schedule_kind=self.configs["quality_snapshot"].schedule_kind,
                schedule_config=self.configs["quality_snapshot"].schedule_config,
                last_started_at=datetime(2026, 6, 12, 10, 0),
                last_finished_at=datetime(2026, 6, 12, 10, 0, 3),
                last_result={"rows": 3},
                progress_percent=75,
                progress_stage="writing",
                progress_message="写入质量快照",
            )
        ]
        for key, config in self.configs.items():
            if key != "quality_snapshot":
                statuses.append(DataOpsTaskStatus(
                    task_key=key,
                    enabled=config.enabled,
                    status="idle",
                    schedule_kind=config.schedule_kind,
                    schedule_config=config.schedule_config,
                ))
        return statuses

    def list_task_runs(self, task_key, *, limit):
        runs = [run for run in self.runs if run["task_key"] == task_key]
        return sorted(runs, key=lambda run: run["started_at"], reverse=True)[:limit]

    def upsert_task_config(self, config, now=None):
        self.configs[config.task_key] = config

    def request_manual_run(self, task_key, *, manual_override=None, now=None):
        if task_key not in self.configs:
            raise KeyError(task_key)
        self.manual_runs.append((task_key, manual_override))
        request_id = f"request-{len(self.manual_runs)}"
        self.manual_requests[request_id] = DataOpsManualRequest(
            request_id=request_id,
            task_key=task_key,
            params=manual_override or {},
            requested_at=datetime(2026, 7, 27, 10, 0),
            status="pending",
        )
        return request_id

    def manual_request_lifecycle(self, request_id):
        request = self.manual_requests[request_id]
        return {"request": request, "run": None, "heartbeat": None}


def _app(repo: FakeDataOpsRepository, tmp_path):
    return create_app(
        db_path=tmp_path / "jobs.json",
        data_ops_repository=repo,
        auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False,
        auto_start_data_ops_scheduler=False,
    )


def test_data_ops_tasks_api_lists_persisted_task_status(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    response = client.get("/api/data/ops-tasks")

    assert response.status_code == 200
    payload = response.json()
    assert payload["items"][0]["task_key"] == "quality_snapshot"
    assert payload["items"][0]["enabled"] is True
    assert payload["items"][0]["status"] == "success"
    assert payload["items"][0]["last_result"] == {"rows": 3}
    assert payload["items"][0]["progress_percent"] == 75
    assert payload["items"][0]["progress_stage"] == "writing"
    assert payload["items"][0]["progress_message"] == "写入质量快照"
    assert payload["items"][0]["max_runtime_seconds"] == 1800
    assert payload["items"][0]["stale_after_seconds"] == 300
    assert payload["items"][0]["label"] == "数据质量快照"
    assert payload["items"][0]["source"] == {"key": "internal", "name": "内部计算"}
    assert payload["items"][0]["primary_data_type"] == "质量审计"
    assert payload["items"][0]["data_types"] == ["质量审计"]
    assert payload["items"][0]["operation_kind"] == "校验"
    assert payload["items"][0]["description"] == "生成数据质量快照。"
    assert payload["items"][0]["impact_scope"] == "数据健康监控"


def test_data_ops_tasks_api_reads_one_persisted_task_status(tmp_path) -> None:
    client = TestClient(_app(FakeDataOpsRepository(), tmp_path))

    response = client.get("/api/data/ops-tasks/quality_snapshot")

    assert response.status_code == 200
    assert response.json()["item"]["task_key"] == "quality_snapshot"
    assert response.json()["item"]["label"] == "数据质量快照"


def test_data_ops_tasks_api_rejects_unknown_single_task_status(tmp_path) -> None:
    response = TestClient(_app(FakeDataOpsRepository(), tmp_path)).get("/api/data/ops-tasks/missing")

    assert response.status_code == 404


def test_data_ops_task_runs_api_returns_newest_runs_with_audit_fields(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.runs = [{
        "run_id": "run-1", "task_key": "quality_snapshot", "status": "success",
        "started_at": datetime(2026, 7, 22, 10, 0), "finished_at": datetime(2026, 7, 22, 10, 1),
        "duration_seconds": 60.0, "result": {"rows": 1}, "error": "",
        "manual_request_id": None, "request_params": {},
    }, {
        "run_id": "run-2", "task_key": "quality_snapshot", "status": "failed",
        "started_at": datetime(2026, 7, 22, 11, 0), "finished_at": datetime(2026, 7, 22, 11, 2),
        "duration_seconds": 120.0, "result": {"rows": 2}, "error": "timeout",
        "manual_request_id": "request-2", "request_params": {"scope": "retry"},
    }]

    response = TestClient(_app(repo, tmp_path)).get("/api/data/ops-tasks/quality_snapshot/runs?limit=1")

    assert response.status_code == 200
    assert response.json() == {"items": [{
        "run_id": "run-2", "task_key": "quality_snapshot", "status": "failed",
        "started_at": "2026-07-22 11:00:00", "finished_at": "2026-07-22 11:02:00",
        "duration_seconds": 120.0, "result": {"rows": 2}, "error": "timeout",
        "manual_request_id": "request-2", "request_params": {"scope": "retry"},
    }]}


def test_data_ops_task_runs_api_rejects_unknown_task_and_invalid_limit(tmp_path) -> None:
    client = TestClient(_app(FakeDataOpsRepository(), tmp_path))

    missing = client.get("/api/data/ops-tasks/missing/runs")
    too_small = client.get("/api/data/ops-tasks/quality_snapshot/runs?limit=0")
    too_large = client.get("/api/data/ops-tasks/quality_snapshot/runs?limit=101")

    assert missing.status_code == 404
    assert too_small.status_code == 422
    assert too_large.status_code == 422


def test_data_ops_tasks_api_updates_config(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    response = client.put(
        "/api/data/ops-tasks/quality_snapshot/config",
        json={
            "enabled": False,
            "schedule_kind": "manual",
            "schedule_config": {},
            "max_runtime_seconds": 120,
            "stale_after_seconds": 60,
        },
    )

    assert response.status_code == 200
    assert repo.configs["quality_snapshot"].enabled is False
    assert repo.configs["quality_snapshot"].schedule_kind == "manual"
    assert response.json()["item"]["status"] == "success"


def test_universe_profile_rule_change_increments_rule_version(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["stock_universe_profile_refresh"] = DataOpsTaskConfig(
        task_key="stock_universe_profile_refresh",
        enabled=True,
        schedule_kind="daily_time",
        schedule_config={"time": "16:15", "lookback_days": 20, "min_trading_days": 15, "min_average_amount": 10_000_000, "min_listing_age_days": 0, "include_beijing": False},
    )
    client = TestClient(_app(repo, tmp_path))

    response = client.put("/api/data/ops-tasks/stock_universe_profile_refresh/config", json={
        "enabled": True, "schedule_kind": "daily_time",
        "schedule_config": {"time": "16:15", "lookback_days": 20, "min_trading_days": 15, "min_average_amount": 20_000_000, "min_listing_age_days": 0, "include_beijing": False},
        "max_runtime_seconds": 900, "stale_after_seconds": 300,
    })

    assert response.status_code == 200
    assert repo.configs["stock_universe_profile_refresh"].schedule_config["rule_version"] == 2


def test_data_ops_tasks_api_run_once_sets_manual_trigger_only(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    response = client.post("/api/data/ops-tasks/quality_snapshot/run-once")

    assert response.status_code == 200
    assert response.json() == {"task_key": "quality_snapshot", "manual_trigger": True, "request_id": "request-1"}
    assert repo.manual_runs == [("quality_snapshot", None)]


def test_data_ops_run_once_persists_validated_minute5_override_only(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["minute5_intraday_sync"] = DataOpsTaskConfig(
        task_key="minute5_intraday_sync", enabled=True, schedule_kind="market_interval", schedule_config={"interval_seconds": 60},
    )
    client = TestClient(_app(repo, tmp_path))

    response = client.post("/api/data/ops-tasks/minute5_intraday_sync/run-once", json={
        "manual_override": {"trade_date": "2026-07-22", "limit": 0, "include_st": False},
    })

    assert response.status_code == 200
    assert response.json() == {"task_key": "minute5_intraday_sync", "manual_trigger": True, "request_id": "request-1"}
    assert repo.manual_runs == [("minute5_intraday_sync", {"trade_date": "2026-07-22", "limit": 0, "include_st": False})]


def test_data_ops_run_once_rejects_uncontracted_override(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["post_close_maintenance"] = DataOpsTaskConfig(
        task_key="post_close_maintenance", enabled=True, schedule_kind="daily_time", schedule_config={"time": "15:10"},
    )
    client = TestClient(_app(repo, tmp_path))

    response = client.post("/api/data/ops-tasks/post_close_maintenance/run-once", json={"manual_override": {"trade_date": "2026-07-22"}})

    assert response.status_code == 422
    assert repo.manual_runs == []


def test_data_ops_run_once_persists_reconcile_trade_date_only(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["mootdx_daily_kline_reconcile"] = DataOpsTaskConfig(
        task_key="mootdx_daily_kline_reconcile",
        enabled=True,
        schedule_kind="daily_time",
        schedule_config={"time": "16:05"},
    )

    response = TestClient(_app(repo, tmp_path)).post(
        "/api/data/ops-tasks/mootdx_daily_kline_reconcile/run-once",
        json={"manual_override": {"trade_date": "2026-07-29"}},
    )

    assert response.status_code == 200
    assert repo.manual_runs == [("mootdx_daily_kline_reconcile", {"trade_date": "2026-07-29"})]


def test_data_ops_run_once_rejects_reconcile_scope_expansion(tmp_path) -> None:
    rejected_overrides = (
        {},
        {"trade_date": "2026-07-29", "limit": 1},
        {"trade_date": "2026-07-29", "symbols": ["000001.SZ"]},
        {"trade_date": "2026-07-29", "start_date": "2026-07-01"},
    )
    for override in rejected_overrides:
        repo = FakeDataOpsRepository()
        repo.configs["mootdx_daily_kline_reconcile"] = DataOpsTaskConfig(
            task_key="mootdx_daily_kline_reconcile",
            enabled=True,
            schedule_kind="daily_time",
            schedule_config={"time": "16:05"},
        )

        response = TestClient(_app(repo, tmp_path)).post(
            "/api/data/ops-tasks/mootdx_daily_kline_reconcile/run-once",
            json={"manual_override": override},
        )

        assert response.status_code == 422
        assert repo.manual_runs == []


def test_data_ops_manual_request_contract_rejects_unknown_fields(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["minute5_intraday_sync"] = DataOpsTaskConfig(
        task_key="minute5_intraday_sync", enabled=True, schedule_kind="market_interval", schedule_config={"interval_seconds": 60},
    )
    repo.configs["quote_snapshot_capture"] = DataOpsTaskConfig(
        task_key="quote_snapshot_capture", enabled=True, schedule_kind="market_interval", schedule_config={"interval_seconds": 10},
    )
    client = TestClient(_app(repo, tmp_path))

    unexpected_request_field = client.post("/api/data/ops-tasks/minute5_intraday_sync/run-once", json={
        "manual_override": {}, "unexpected": True,
    })
    unexpected_minute5_override = client.post("/api/data/ops-tasks/minute5_intraday_sync/run-once", json={
        "manual_override": {"trade_date": "2026-07-22", "unexpected": True},
    })
    unexpected_quote_override = client.post("/api/data/ops-tasks/quote_snapshot_capture/run-once", json={
        "manual_override": {"unexpected": True},
    })

    assert unexpected_request_field.status_code == 422
    assert unexpected_minute5_override.status_code == 422
    assert unexpected_quote_override.status_code == 422
    assert repo.manual_runs == []


def test_legacy_minute5_route_queues_runner_task_without_web_job(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    repo.configs["minute5_intraday_sync"] = DataOpsTaskConfig(
        task_key="minute5_intraday_sync", enabled=True, schedule_kind="market_interval", schedule_config={"interval_seconds": 60},
    )
    app = create_app(db_path=tmp_path / "jobs.json", data_ops_repository=repo)

    response = TestClient(app).post("/api/data/sync-minute5", json={"trade_date": "2026-07-22", "limit": 0, "include_st": False})

    assert response.status_code == 200
    assert response.json()["deprecated"] is True
    assert response.json()["migration_target"] == "/api/data/ops-tasks/minute5_intraday_sync/run-once"
    assert repo.manual_runs == [("minute5_intraday_sync", {"trade_date": "2026-07-22", "limit": 0, "include_st": False})]
    assert TestClient(app).get("/api/jobs").json()["items"] == []


def test_data_ops_tasks_api_unknown_task_returns_404(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    response = client.post("/api/data/ops-tasks/missing/run-once")

    assert response.status_code == 404


def test_mootdx_monitor_api_returns_persisted_monitor_snapshot(tmp_path) -> None:
    class FakeMootdxMonitor:
        def snapshot(self, *, audit_limit: int = 50):
            assert audit_limit == 50
            return {
                "tasks": [{"task_key": "mootdx_stock_catalog_sync", "label": "股票目录同步", "status": "idle"}],
                "audits": [{"task_key": "stock_catalog", "audit": {"status": "healthy", "reasons": []}}],
                "health": {"catalog": {"status": "healthy", "symbols": 4996}},
            }

    app = create_app(
        db_path=tmp_path / "jobs.json",
        data_ops_repository=FakeDataOpsRepository(),
        mootdx_monitor_service=FakeMootdxMonitor(),
        auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False,
        auto_start_data_ops_scheduler=False,
    )

    response = TestClient(app).get("/api/data/mootdx/monitor")

    assert response.status_code == 200
    assert response.json()["health"]["catalog"]["symbols"] == 4996


def test_mootdx_quality_apis_return_quality_snapshots(tmp_path) -> None:
    class FakeMootdxQuality:
        def catalog_quality(self, *, event_limit: int = 200):
            assert event_limit == 12
            return {"summary": {"symbols": 4996}, "daily_changes": [], "events": []}

        def daily_quality(self, *, lookback_days: int = 30, missing_limit: int = 200):
            assert lookback_days == 15
            assert missing_limit == 40
            return {"summary": {"latest_trade_date": "2026-07-09"}, "daily_coverage": [], "missing_details": []}

    app = create_app(
        db_path=tmp_path / "jobs.json",
        data_ops_repository=FakeDataOpsRepository(),
        mootdx_quality_service=FakeMootdxQuality(),
        auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False,
        auto_start_data_ops_scheduler=False,
    )
    client = TestClient(app)

    catalog_response = client.get("/api/data/mootdx/catalog-quality?event_limit=12")
    daily_response = client.get("/api/data/mootdx/daily-quality?lookback_days=15&missing_limit=40")

    assert catalog_response.status_code == 200
    assert catalog_response.json()["summary"]["symbols"] == 4996
    assert daily_response.status_code == 200
    assert daily_response.json()["summary"]["latest_trade_date"] == "2026-07-09"


def test_mootdx_daily_history_quality_routes_are_read_only_and_bounded(tmp_path) -> None:
    class FakeMootdxQuality:
        def daily_history_summary(self, *, start_date, end_date):
            assert start_date.isoformat() == "2026-07-01"
            assert end_date.isoformat() == "2026-07-29"
            return {"items": [{"trade_date": "2026-07-29", "missing_symbols": 3}]}

        def daily_gap_details(self, *, trade_date, offset, limit):
            assert trade_date.isoformat() == "2026-07-29"
            assert (offset, limit) == (1, 10)
            return {"trade_date": "2026-07-29", "total": 3, "items": []}

    repo = FakeDataOpsRepository()
    client = TestClient(create_app(
        db_path=tmp_path / "jobs.json", data_ops_repository=repo,
        mootdx_quality_service=FakeMootdxQuality(), auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False, auto_start_data_ops_scheduler=False,
    ))

    history = client.get("/api/data/mootdx/daily-quality/history?start_date=2026-07-01&end_date=2026-07-29")
    gaps = client.get("/api/data/mootdx/daily-quality/gaps?trade_date=2026-07-29&offset=1&limit=10")
    invalid = client.get("/api/data/mootdx/daily-quality/history?start_date=2026-07-01&end_date=2026-11-01")

    assert history.status_code == gaps.status_code == 200
    assert invalid.status_code == 400
    assert repo.manual_runs == []


def test_mootdx_daily_gap_operations_create_durable_requests_and_never_run_in_web(tmp_path) -> None:
    calls = []

    def repair_runner(**kwargs):
        calls.append(kwargs)
        return {"inserted": {"mootdx_stock_kline": 2}, "failed": {}}

    app = create_app(
        db_path=tmp_path / "jobs.json",
        data_ops_repository=FakeDataOpsRepository(),
        auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False,
        auto_start_data_ops_scheduler=False,
    )
    client = TestClient(app)

    repair = client.post(
        "/api/data/mootdx/daily-quality/repair",
        json={
            "items": [
                {
                    "symbol": "000504.SZ",
                    "start_date": "2026-06-11",
                    "end_date": "2026-06-11",
                    "evidence": "缺口前后交易日均有日线记录",
                }
            ]
        },
    )

    verify = client.post("/api/data/mootdx/daily-quality/verify", json={"items": [{
        "symbol": "000505.SZ", "start_date": "2026-06-12", "end_date": "2026-06-12", "evidence": "待核验",
        "trade_dates": ["2026-06-12"],
    }]})
    review = client.post("/api/data/mootdx/daily-quality/review-no-repair", json={
        "symbol": "000506.SZ", "start_date": "2026-06-13", "end_date": "2026-06-13", "reason": "人工确认停牌",
    })

    assert repair.status_code == verify.status_code == review.status_code == 200
    assert repair.json() == {"task_key": "mootdx_daily_gap_repair", "manual_trigger": True, "request_id": "request-1"}
    assert verify.json() == {"task_key": "mootdx_daily_gap_verify", "manual_trigger": True, "request_id": "request-2"}
    assert review.json() == {"task_key": "mootdx_daily_gap_review", "manual_trigger": True, "request_id": "request-3"}
    assert calls == []
    lifecycle = client.get("/api/data/ops-manual-requests/request-2")
    assert lifecycle.status_code == 200
    assert lifecycle.json()["request"] == {
        "request_id": "request-2", "task_key": "mootdx_daily_gap_verify", "params": {
            "items": [{"symbol": "000505.SZ", "start_date": "2026-06-12", "end_date": "2026-06-12", "evidence": "待核验", "trade_dates": ["2026-06-12"]}],
        }, "requested_at": "2026-07-27 10:00:00", "status": "pending", "claimed_by": None, "claimed_at": None,
        "run_id": None, "consumed_at": None, "error": "",
    }


def test_mootdx_daily_gap_manual_request_rejects_undeclared_fields(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    response = client.post("/api/data/mootdx/daily-quality/verify", json={"items": [{
        "symbol": "000524.SZ", "start_date": "2026-07-10", "end_date": "2026-07-13",
        "trade_dates": ["2026-07-10", "2026-07-13"], "evidence": "跨周末连续缺口", "unexpected": True,
    }]})

    assert response.status_code == 422
    assert repo.manual_runs == []


def test_mootdx_daily_gap_manual_request_rejects_reversed_date_ranges(tmp_path) -> None:
    repo = FakeDataOpsRepository()
    client = TestClient(_app(repo, tmp_path))

    repair = client.post("/api/data/mootdx/daily-quality/repair", json={"items": [{
        "symbol": "000524.SZ", "start_date": "2026-07-13", "end_date": "2026-07-10", "evidence": "无效区间",
    }]})
    review = client.post("/api/data/mootdx/daily-quality/review-no-repair", json={
        "symbol": "000524.SZ", "start_date": "2026-07-13", "end_date": "2026-07-10", "reason": "无效区间",
    })

    assert repair.status_code == review.status_code == 422
    assert repo.manual_runs == []


def test_daily_quality_frontend_polls_its_manual_request_not_jobstore() -> None:
    page = (Path(__file__).parents[2] / "frontend/src/pages/DailyKlineQuality.vue").read_text()
    client = (Path(__file__).parents[2] / "frontend/src/api/client.ts").read_text()

    assert "getDataOpsManualRequest" in page
    assert "getJob(" not in page
    assert "/api/jobs" not in page
    assert "result.request_id" in page
    assert "item.block_missing_dates[0]" in page
    assert "item.block_missing_dates.at(-1)" in page
    assert "getDataOpsManualRequest(requestId" in client
