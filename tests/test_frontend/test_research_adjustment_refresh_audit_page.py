from pathlib import Path


def test_refresh_audit_page_is_registered_with_read_only_api_contract() -> None:
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")
    router = Path("frontend/src/router.ts").read_text(encoding="utf-8")
    page = Path("frontend/src/pages/ResearchAdjustmentRefreshAudits.vue").read_text(encoding="utf-8")

    assert "ResearchAdjustmentRefreshAudit" in client
    assert "getResearchAdjustmentRefreshAudits" in client
    assert "getResearchAdjustmentRefreshAudit" in client
    assert "/api/data/research-adjustment-refresh-audits" in client
    assert "research-adjustment-refresh-audits" in router
    assert "研究复权刷新审计" in router
    assert "getResearchAdjustmentRefreshAudits" in page
    assert "getResearchAdjustmentRefreshAudit" in page
    assert "el-drawer" in page
    assert "published" in page and "noop" in page and "blocked" in page and "failed" in page
    assert "upstream_status" in page and "published_run_id" in page and "block_reason" in page
