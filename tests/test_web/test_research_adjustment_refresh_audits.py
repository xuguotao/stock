from __future__ import annotations

from datetime import datetime


def test_refresh_audit_list_maps_all_decisions_and_tolerates_json() -> None:
    from src.web.backend.research_adjustment_refresh_audits import ResearchAdjustmentRefreshAuditService

    class FakeClient:
        def __init__(self) -> None:
            self.query = ""
            self.params = None

        def execute(self, query, params=None):
            self.query, self.params = query, params
            return [
                ("refresh-published", datetime(2026, 7, 22, 10), "prior-1", 9, "published", "", '{"xdxr":"success"}', "run-1", '{"factor_rows":12}'),
                ("refresh-noop", datetime(2026, 7, 22, 9), "prior-1", 9, "noop", "no_upstream_changes", "not-json", None, "[]"),
                ("refresh-blocked", datetime(2026, 7, 22, 8), None, 0, "blocked", "upstream_xdxr_failed", "", None, None),
                ("refresh-failed", datetime(2026, 7, 22, 7), "prior-0", 7, "failed", "builder timeout", '["invalid"]', None, '{bad'),
            ]

    client = FakeClient()
    payload = ResearchAdjustmentRefreshAuditService(client=client).list_audits(limit=500)

    assert [item["decision"] for item in payload["items"]] == ["published", "noop", "blocked", "failed"]
    assert payload["items"][0]["upstream_status"] == {"xdxr": "success"}
    assert payload["items"][0]["details"] == {"factor_rows": 12}
    assert payload["items"][1]["upstream_status"] == {}
    assert payload["items"][1]["details"] == {}
    assert payload["items"][2]["details"] == {}
    assert payload["items"][3]["upstream_status"] == {}
    assert payload["items"][3]["details"] == {}
    assert payload["items"][3]["details_json"] == "{bad"
    assert "from research_adjustment_refresh_audits " in client.query.lower()
    assert "research_adjustment_refresh_audits final" not in client.query.lower()
    assert client.params == {"limit": 100}


def test_refresh_audit_list_filters_and_empty_table_are_stable() -> None:
    from src.web.backend.research_adjustment_refresh_audits import ResearchAdjustmentRefreshAuditService

    class EmptyClient:
        def __init__(self) -> None:
            self.query = ""
            self.params = None

        def execute(self, query, params=None):
            self.query, self.params = query, params
            return []

    client = EmptyClient()
    assert ResearchAdjustmentRefreshAuditService(client=client).list_audits(decision="blocked") == {"items": []}
    assert "decision = %(decision)s" in client.query
    assert client.params == {"limit": 30, "decision": "blocked"}


def test_refresh_audit_detail_includes_linked_published_run() -> None:
    from src.web.backend.research_adjustment_refresh_audits import ResearchAdjustmentRefreshAuditService

    class FakeClient:
        def execute(self, query, params=None):
            if "from research_adjustment_refresh_audits " in query:
                return [("refresh-1", datetime(2026, 7, 22, 10), "previous-1", 9, "published", "", '{"xdxr":"success"}', "run-1", '{"factor_rows":12}')]
            if "from research_adjustment_runs final" in query:
                return [("run-1", "v1", "published", datetime(2026, 7, 22, 10, 1), datetime(2026, 7, 22, 9), 10)]
            raise AssertionError(query)

    item = ResearchAdjustmentRefreshAuditService(client=FakeClient()).get_audit("refresh-1")

    assert item == {
        "refresh_id": "refresh-1", "attempted_at": "2026-07-22 10:00:00", "previous_run_id": "previous-1", "previous_input_ingest_seq": 9,
        "decision": "published", "block_reason": "", "upstream_status": {"xdxr": "success"}, "upstream_status_json": '{"xdxr":"success"}',
        "published_run_id": "run-1", "details": {"factor_rows": 12}, "details_json": '{"factor_rows":12}',
        "published_run": {"run_id": "run-1", "formula_version": "v1", "status": "published", "published_at": "2026-07-22 10:01:00", "input_watermark": "2026-07-22 09:00:00", "input_ingest_seq": 10},
    }


def test_refresh_audit_detail_returns_none_when_missing() -> None:
    from src.web.backend.research_adjustment_refresh_audits import ResearchAdjustmentRefreshAuditService

    class EmptyClient:
        def execute(self, query, params=None):
            return []

    assert ResearchAdjustmentRefreshAuditService(client=EmptyClient()).get_audit("missing") is None
