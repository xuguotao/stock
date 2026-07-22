from __future__ import annotations

from fastapi.testclient import TestClient

from src.web.backend.app import create_app


class _FakeAuditService:
    def __init__(self) -> None:
        self.list_calls: list[dict[str, object]] = []
        self.detail_calls: list[str] = []

    def list_audits(self, *, limit: int, decision: str | None):
        self.list_calls.append({"limit": limit, "decision": decision})
        return {"items": []}

    def get_audit(self, refresh_id: str):
        self.detail_calls.append(refresh_id)
        return None if refresh_id == "missing" else {"refresh_id": refresh_id}


def _client(service: _FakeAuditService) -> TestClient:
    return TestClient(create_app(
        research_adjustment_refresh_audit_service=service,
        auto_start_minute5_monitor=False,
        auto_start_quote_snapshot_monitor=False,
        auto_start_data_ops_scheduler=False,
    ))


def test_refresh_audit_api_lists_records_and_validates_decision() -> None:
    service = _FakeAuditService()
    client = _client(service)

    response = client.get("/api/data/research-adjustment-refresh-audits?limit=12&decision=blocked")
    invalid = client.get("/api/data/research-adjustment-refresh-audits?decision=unknown")

    assert response.status_code == 200
    assert response.json() == {"items": []}
    assert service.list_calls == [{"limit": 12, "decision": "blocked"}]
    assert invalid.status_code == 400


def test_refresh_audit_api_returns_detail_or_404() -> None:
    service = _FakeAuditService()
    client = _client(service)

    detail = client.get("/api/data/research-adjustment-refresh-audits/refresh-1")
    missing = client.get("/api/data/research-adjustment-refresh-audits/missing")

    assert detail.json() == {"item": {"refresh_id": "refresh-1"}}
    assert missing.status_code == 404
    assert service.detail_calls == ["refresh-1", "missing"]
