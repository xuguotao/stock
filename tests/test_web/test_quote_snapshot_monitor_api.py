from __future__ import annotations

from fastapi.testclient import TestClient

from src.web.backend.app import create_app


def test_quote_snapshot_monitor_endpoints_are_deprecated_and_cannot_start_web_loop(tmp_path) -> None:
    client = TestClient(create_app(db_path=tmp_path / "jobs.json"))

    response = client.post("/api/data/quote-snapshot-monitor/start", json={"interval_seconds": 10, "limit": 0})

    assert response.status_code == 410
    assert response.json()["detail"]["deprecated"] is True
    assert response.json()["detail"]["migration_target"] == "/api/data/ops-tasks/quote_snapshot_capture/config"
