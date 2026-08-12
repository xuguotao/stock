from __future__ import annotations

from datetime import date

import pytest


class _Client:
    def __init__(self, candidates: list[tuple[object, ...]]) -> None:
        self.candidates = candidates
        self.calls: list[tuple[str, object]] = []

    def execute(self, sql: str, params=None):
        self.calls.append((sql, params))
        if "select h.symbol" in sql.lower():
            return self.candidates
        return []


class _WriteClient(_Client):
    def __init__(self, candidates: list[tuple[object, ...]], *, fail_kline: bool = False) -> None:
        super().__init__(candidates)
        self.fail_kline = fail_kline

    def execute(self, sql: str, params=None):
        if "insert into mootdx_stock_kline" in sql.lower() and self.fail_kline:
            raise RuntimeError("kline unavailable")
        if "select max(ingest_seq)" in sql.lower():
            return [(8,)]
        return super().execute(sql, params)


def test_month_dry_run_reports_missing_and_changed_rows_without_writes() -> None:
    from src.data.mootdx_history_baseline import inspect_history_baseline_month

    client = _Client([
        ("000001.SZ", date(2023, 8, 14), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "missing"),
        ("000002.SZ", date(2023, 8, 14), 20.0, 21.0, 19.0, 20.5, 200, 2000.0, "changed"),
    ])

    result = inspect_history_baseline_month(
        client=client,
        source_run_id="history-run",
        month=date(2023, 8, 1),
    )

    assert result == {"month": "2023-08", "candidate_rows": 2, "missing_rows": 1, "changed_rows": 1, "invalid_rows": 0}
    assert not any("insert into" in sql.lower() for sql, _ in client.calls)


def test_invalid_authoritative_row_fails_before_kline_write() -> None:
    from src.data.mootdx_history_baseline import validate_history_baseline_rows

    with pytest.raises(ValueError, match="invalid history baseline row"):
        validate_history_baseline_rows([
            ("000001.SZ", date(2023, 8, 14), 10.0, 9.0, 11.0, 10.5, 100, 1000.0, "missing"),
        ])


def test_month_write_marks_ingestion_succeeded_only_after_kline_insert() -> None:
    from src.data.mootdx_history_baseline import run_history_baseline_month

    client = _WriteClient([
        ("000001.SZ", date(2023, 8, 14), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "missing"),
        ("000002.SZ", date(2023, 8, 14), 20.0, 21.0, 19.0, 20.5, 200, 2000.0, "changed"),
    ])

    result = run_history_baseline_month(
        client=client, source_run_id="history-run", month=date(2023, 8, 1), run_id="baseline-aug",
    )

    assert result["status"] == "succeeded"
    statements = [sql.lower() for sql, _ in client.calls]
    running = next(index for index, sql in enumerate(statements) if "insert into mootdx_ingestion_runs" in sql)
    kline = next(index for index, sql in enumerate(statements) if "insert into mootdx_stock_kline" in sql)
    succeeded = [index for index, sql in enumerate(statements) if "insert into mootdx_ingestion_runs" in sql][-1]
    assert running < kline < succeeded
    inserts = [(sql, rows) for sql, rows in client.calls if "insert into mootdx_stock_kline" in sql.lower()]
    assert len(inserts[0][1]) == 2
    assert all(len(row) == 14 and row[10] == "mootdx_history_baseline" and row[-1] == 9 for row in inserts[0][1])


def test_failed_month_is_not_marked_succeeded() -> None:
    from src.data.mootdx_history_baseline import run_history_baseline_month

    client = _WriteClient([
        ("000001.SZ", date(2023, 8, 14), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "missing"),
    ], fail_kline=True)

    with pytest.raises(RuntimeError, match="kline unavailable"):
        run_history_baseline_month(
            client=client, source_run_id="history-run", month=date(2023, 8, 1), run_id="baseline-aug",
        )

    audit_rows = [row for sql, rows in client.calls if "insert into mootdx_ingestion_runs" in sql.lower() for row in rows]
    assert [row[5] for row in audit_rows] == ["running", "failed"]


def test_sync_success_audit_failure_supersedes_ingestion_success_with_failed_terminal() -> None:
    from src.data.mootdx_history_baseline import run_history_baseline_month

    class _SyncAuditFailClient(_WriteClient):
        def execute(self, sql: str, params=None):
            if "insert into mootdx_sync_runs" in sql.lower() and params and params[0][4] == "succeeded":
                raise RuntimeError("sync audit unavailable")
            return super().execute(sql, params)

    client = _SyncAuditFailClient([
        ("000001.SZ", date(2023, 8, 14), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "missing"),
    ])

    with pytest.raises(RuntimeError, match="sync audit unavailable"):
        run_history_baseline_month(client=client, source_run_id="history-run", month=date(2023, 8, 1))

    audit_rows = [row for sql, rows in client.calls if "insert into mootdx_ingestion_runs" in sql.lower() for row in rows]
    assert [(row[5], row[8]) for row in audit_rows] == [("running", 1), ("succeeded", 2), ("failed", 3)]


def test_month_dry_run_never_allocates_an_ingestion_sequence() -> None:
    from src.data.mootdx_history_baseline import run_history_baseline_month

    client = _WriteClient([
        ("000001.SZ", date(2023, 8, 14), 10.0, 11.0, 9.0, 10.5, 100, 1000.0, "missing"),
    ])

    result = run_history_baseline_month(
        client=client, source_run_id="history-run", month=date(2023, 8, 1), dry_run=True,
    )

    assert result["candidate_rows"] == 1
    assert not any("insert into" in sql.lower() for sql, _ in client.calls)


def test_candidate_comparison_excludes_failed_or_running_ingestion_rows() -> None:
    from src.data.mootdx_history_baseline import inspect_history_baseline_month

    client = _Client([])

    inspect_history_baseline_month(client=client, source_run_id="history-run", month=date(2023, 8, 1))

    query = next(sql for sql, _ in client.calls if "from mootdx_stock_daily_history" in sql)
    assert "ingestion.status = 'succeeded'" in query
    assert "k.ingest_seq = 0" in query
