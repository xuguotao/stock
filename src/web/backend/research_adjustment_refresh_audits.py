"""Read-only queries for research adjustment refresh audit records."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from src.data.clickhouse_source import ClickHouseStockDataSource


class ResearchAdjustmentRefreshAuditService:
    """Map refresh audit rows into a stable dashboard response contract."""

    def __init__(self, *, client: Any | None = None) -> None:
        self._client = client

    def list_audits(self, *, limit: int = 30, decision: str | None = None) -> dict[str, list[dict[str, Any]]]:
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
        if decision:
            clauses.append("decision = %(decision)s")
            params["decision"] = decision
        where = f"where {' and '.join(clauses)}" if clauses else ""
        rows = self._query(
            "select refresh_id, attempted_at, previous_run_id, previous_input_ingest_seq, decision, block_reason, "
            "upstream_status, published_run_id, details_json from research_adjustment_refresh_audits "
            f"{where} order by attempted_at desc, refresh_id desc limit %(limit)s",
            params,
        )
        return {"items": [_audit_record(row) for row in rows]}

    def get_audit(self, refresh_id: str) -> dict[str, Any] | None:
        rows = self._query(
            "select refresh_id, attempted_at, previous_run_id, previous_input_ingest_seq, decision, block_reason, "
            "upstream_status, published_run_id, details_json from research_adjustment_refresh_audits "
            "where refresh_id = %(refresh_id)s order by attempted_at desc limit 1",
            {"refresh_id": refresh_id},
        )
        if not rows:
            return None
        record = _audit_record(rows[0])
        published_run_id = record["published_run_id"]
        record["published_run"] = self._published_run(published_run_id) if published_run_id else None
        return record

    def _published_run(self, run_id: str) -> dict[str, Any] | None:
        rows = self._query(
            "select run_id, formula_version, status, published_at, input_watermark, input_ingest_seq "
            "from research_adjustment_runs final where run_id = %(run_id)s order by published_at desc limit 1",
            {"run_id": run_id},
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "run_id": str(row[0]), "formula_version": str(row[1] or ""), "status": str(row[2] or ""),
            "published_at": _iso(row[3]), "input_watermark": _iso(row[4]),
            "input_ingest_seq": int(row[5]) if row[5] is not None else None,
        }

    def _query(self, query: str, params: dict[str, Any] | None = None) -> list[tuple]:
        try:
            return self._clickhouse().execute(query, params)
        except Exception:  # noqa: BLE001 - dashboard reads remain available when audit storage is unavailable.
            return []

    def _clickhouse(self) -> Any:
        if self._client is None:
            self._client = ClickHouseStockDataSource()._client_instance()
        return self._client


def _audit_record(row: tuple) -> dict[str, Any]:
    upstream_status_json = _text(row[6])
    details_json = _text(row[8])
    return {
        "refresh_id": str(row[0]), "attempted_at": _iso(row[1]), "previous_run_id": _nullable_text(row[2]),
        "previous_input_ingest_seq": int(row[3] or 0), "decision": str(row[4] or ""), "block_reason": _text(row[5]),
        "upstream_status": _json_object(upstream_status_json), "upstream_status_json": upstream_status_json,
        "published_run_id": _nullable_text(row[7]), "details": _json_object(details_json), "details_json": details_json,
    }


def _json_object(value: str) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _nullable_text(value: Any) -> str | None:
    text = _text(value)
    return text or None
