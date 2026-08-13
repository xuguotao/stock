from __future__ import annotations

from src.data import research_adjustment_refresh as refresh_module


class _Client:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.inserts: list[tuple[str, object]] = []

    def execute(self, query: str, params: object = None) -> list[tuple[object, ...]]:
        if "mootdx_ingestion_runs" in query:
            return self.rows
        if "insert into research_adjustment_refresh_audits" in query.lower():
            self.inserts.append((query, params))
        return []


class _Store:
    def __init__(self, client: _Client) -> None:
        self.client = client

    def ensure_tables(self) -> None:
        pass

    def current_run(self, formula_version: str) -> dict[str, object]:
        assert formula_version == "v1"
        return {"run_id": "previous", "input_ingest_seq": 4}


def test_refresh_publishes_when_only_xdxr_has_new_success(monkeypatch) -> None:
    client = _Client([(5, "xdxr", "succeeded", "xdxr-run", 10, None, "")])
    monkeypatch.setattr(refresh_module, "ResearchAdjustmentStore", _Store)
    calls: list[dict[str, object]] = []

    def builder(**kwargs: object) -> dict[str, object]:
        calls.append(kwargs)
        return {"run_id": "published"}

    result = refresh_module.refresh_research_adjustments(client=client, builder=builder)

    assert result["decision"] == "published"
    assert result["published_run_id"] == "published"
    assert calls == [{"client": client, "formula_version": "v1"}]
    assert len(client.inserts) == 1


def test_refresh_publishes_when_history_baseline_has_new_success(monkeypatch) -> None:
    client = _Client([(5, "mootdx_history_baseline", "succeeded", "baseline-run", 10, None, "")])
    monkeypatch.setattr(refresh_module, "ResearchAdjustmentStore", _Store)

    result = refresh_module.refresh_research_adjustments(
        client=client, builder=lambda **_kwargs: {"run_id": "baseline-snapshot"},
    )

    assert result["decision"] == "published"


def test_refresh_blocks_failed_upstream_run_even_when_it_wrote_no_rows(monkeypatch) -> None:
    client = _Client([
        (5, "stock_kline_daily", "failed", "daily-run", 0, "2026-07-29 10:00:00", "治理收口：运行超过10天未终态，且无写入行及活动执行证据"),
        (6, "xdxr", "succeeded", "xdxr-run", 10, "2026-07-29 10:01:00", ""),
    ])
    monkeypatch.setattr(refresh_module, "ResearchAdjustmentStore", _Store)
    builder_calls: list[dict[str, object]] = []
    result = refresh_module.refresh_research_adjustments(
        client=client,
        builder=lambda **kwargs: builder_calls.append(kwargs) or {"run_id": "must-not-publish"},
    )

    assert result["decision"] == "blocked"
    assert result["block_reason"] == "upstream_not_succeeded:stock_kline_daily"
    assert builder_calls == []


def test_refresh_blocks_failure_with_written_rows_and_preserves_published_snapshot(monkeypatch) -> None:
    client = _Client([(5, "xdxr", "failed", "xdxr-run", 1, "2026-07-29 10:00:00", "write failed")])
    monkeypatch.setattr(refresh_module, "ResearchAdjustmentStore", _Store)
    builder_calls: list[dict[str, object]] = []

    result = refresh_module.refresh_research_adjustments(
        client=client,
        builder=lambda **kwargs: builder_calls.append(kwargs) or {"run_id": "must-not-publish"},
    )

    assert result["decision"] == "blocked"
    assert result["block_reason"] == "upstream_not_succeeded:xdxr"
    assert result["published_run_id"] is None
    assert builder_calls == []


def test_refresh_blocks_failed_or_running_runs_without_finished_at(monkeypatch) -> None:
    client = _Client([
        (5, "stock_kline_daily", "failed", "daily-run", 0, None, "治理收口：运行超过10天未终态，且无写入行及活动执行证据"),
        (6, "xdxr", "running", "xdxr-run", 0, None, ""),
    ])
    monkeypatch.setattr(refresh_module, "ResearchAdjustmentStore", _Store)

    result = refresh_module.refresh_research_adjustments(
        client=client,
        builder=lambda **_kwargs: {"run_id": "must-not-publish"},
    )

    assert result["decision"] == "blocked"
    assert result["block_reason"] == "upstream_not_succeeded:stock_kline_daily,xdxr"
