from __future__ import annotations

from fastapi.testclient import TestClient

from src.web.backend.app import create_app


def test_minute5_monitor_endpoints_are_deprecated_and_cannot_start_web_loop(tmp_path) -> None:
    client = TestClient(create_app(db_path=tmp_path / "jobs.json"))

    response = client.post("/api/data/minute5-monitor/start", json={"trade_date": "2026-07-22", "limit": 0})

    assert response.status_code == 410
    assert response.json()["detail"] == {
        "deprecated": True,
        "migration_target": "/api/data/ops-tasks/minute5_intraday_sync/config",
        "removal_condition": "前端及已文档化调用方完成 data-ops task API 迁移后移除",
    }
