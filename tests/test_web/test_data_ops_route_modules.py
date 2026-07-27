from __future__ import annotations

from fastapi.testclient import TestClient

from src.web.backend.app import create_app
from src.web.backend.data_ops_routes import router as data_ops_router
from src.web.backend.mootdx_routes import router as mootdx_router
from src.web.backend.research_adjustment_routes import router as research_adjustment_router


class _Repository:
    def ensure_tables(self) -> None:
        return None

    def seed_default_configs(self) -> None:
        return None

    def list_task_statuses(self):
        return []


class _Monitor:
    def snapshot(self, *, audit_limit: int = 50):
        return {"audit_limit": audit_limit}


class _Quality:
    def catalog_quality(self, *, event_limit: int = 200):
        return {"event_limit": event_limit}


class _Audits:
    def list_audits(self, *, limit: int, decision: str | None):
        return {"limit": limit, "decision": decision}


def test_target_routers_are_mounted_and_use_create_app_injections(tmp_path) -> None:
    app = create_app(
        db_path=tmp_path / "jobs.json",
        data_ops_repository=_Repository(),
        mootdx_monitor_service=_Monitor(),
        mootdx_quality_service=_Quality(),
        research_adjustment_refresh_audit_service=_Audits(),
    )
    client = TestClient(app)

    mounted_routes = {route.path for route in app.routes}

    assert data_ops_router.routes
    assert mootdx_router.routes
    assert research_adjustment_router.routes
    route_modules = {route.path: route.endpoint.__module__ for route in app.routes if hasattr(route, "endpoint")}
    assert route_modules["/api/data/ops-tasks"] == "src.web.backend.data_ops_routes"
    assert route_modules["/api/data/mootdx/monitor"] == "src.web.backend.mootdx_routes"
    assert route_modules["/api/data/research-adjustment-refresh-audits"] == "src.web.backend.research_adjustment_routes"
    assert "/api/data/ops-tasks" in mounted_routes
    assert client.get("/api/data/mootdx/monitor?audit_limit=7").json() == {"audit_limit": 7}
    assert client.get("/api/data/mootdx/catalog-quality?event_limit=8").json() == {"event_limit": 8}
    assert client.get("/api/data/research-adjustment-refresh-audits?limit=9").json() == {"limit": 9, "decision": None}
