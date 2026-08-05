# Baostock Phase 0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an independently runnable, audit-ready Baostock raw-data foundation without querying Baostock or creating ClickHouse objects during this change.

**Architecture:** `src.data.baostock` owns SDK session/error normalization and Baostock-only ClickHouse DDL, row contracts, and ingestion-run audits. `src.data_ops` owns disabled manual task definitions, parameter validation, handler registration, and runner-time schema checks; it continues to use the existing data-ops lifecycle audit tables.

**Tech Stack:** Python 3.12, pytest, clickhouse-driver-compatible client seam, Baostock 0.9.3 optional dependency.

---

### Task 1: Define Baostock raw-storage contracts

**Files:**
- Create: `docs/baostock-data-dictionary.md`
- Modify: `docs/superpowers/specs/2026-08-05-baostock-raw-data-source-design.md`

- [x] **Step 1: Document every planned `baostock_*` table.**

Specify `MergeTree` engine, partition and ordering keys, append-only uniqueness semantics, source lineage, `run_id`/`observed_at`/`ingested_at`/`raw_json` fields, and state that all tables have no TTL. For example:

```markdown
| Table | Engine / key | Lineage / uniqueness |
| --- | --- | --- |
| `baostock_ingestion_runs` | `MergeTree`, `ORDER BY (task_key, started_at, run_id)` | One terminal or running audit observation per `run_id`; append-only. |
```

- [x] **Step 2: Verify scope language.**

Run: `rg -n "TODO|TBD|TTL|mootdx_" docs/baostock-data-dictionary.md`

Expected: no unresolved field markers; any `mootdx_` text is an explicit exclusion rather than a dependency.

### Task 2: Add test-first SDK client boundary

**Files:**
- Create: `tests/test_data/test_baostock_client.py`
- Create: `src/data/baostock/__init__.py`
- Create: `src/data/baostock/client.py`

- [x] **Step 1: Write failing session tests.**

```python
def test_session_always_logs_out_and_preserves_result_rows() -> None:
    client = BaostockClient(login_fn=ok_login, logout_fn=record_logout, api=api)
    with client.session() as session:
        assert session.query("query_trade_dates", start_date="2026-01-01") == [{"calendar_date": "2026-01-01"}]
    assert calls == ["login", "logout"]
```

- [x] **Step 2: Run the focused test and observe missing-module failure.**

Run: `uv run pytest tests/test_data/test_baostock_client.py -q`

Expected: FAIL because `src.data.baostock.client` does not exist.

- [x] **Step 3: Implement the smallest public client.**

```python
@contextmanager
def session(self) -> Iterator[BaostockSession]:
    _raise_for_error(self._login_fn(), "login")
    try:
        yield BaostockSession(self._api)
    finally:
        self._logout_fn()
```

Implement `BaostockSession.query(method, **kwargs)` using the API method, translate nonzero `error_code`, and convert the `ResultData` cursor to `list[dict[str, str]]` without coercing field names or values.

- [x] **Step 4: Run focused client tests.**

Run: `uv run pytest tests/test_data/test_baostock_client.py -q`

Expected: PASS.

### Task 3: Add test-first ClickHouse infrastructure

**Files:**
- Create: `tests/test_data/test_baostock_clickhouse.py`
- Create: `src/data/baostock/clickhouse.py`

- [x] **Step 1: Write failing DDL, explicit-insert, and schema-contract tests.**

```python
def test_schema_contract_fails_before_source_access_when_required_column_is_missing() -> None:
    with pytest.raises(RuntimeError, match="baostock_ingestion_runs.*missing"):
        assert_baostock_table_contract(FakeClient(columns=("run_id",)), "baostock_ingestion_runs")
```

- [x] **Step 2: Run the focused test and observe missing-module failure.**

Run: `uv run pytest tests/test_data/test_baostock_clickhouse.py -q`

Expected: FAIL because `src.data.baostock.clickhouse` does not exist.

- [x] **Step 3: Implement the DDL and write seams.**

```python
def insert_ingestion_run(client: Any, row: BaostockIngestionRun) -> None:
    client.execute(
        "insert into baostock_ingestion_runs "
        f"({', '.join(BAOSTOCK_INGESTION_RUN_COLUMNS)}) values",
        [row.as_tuple()],
    )
```

Implement `ensure_baostock_tables`, `assert_baostock_table_contract`, and explicit-column inserts. Do not include a TTL or any Mootdx table reference.

- [x] **Step 4: Run focused ClickHouse tests.**

Run: `uv run pytest tests/test_data/test_baostock_clickhouse.py -q`

Expected: PASS.

### Task 4: Register disabled manual data-ops task framework

**Files:**
- Create: `tests/test_data_ops/test_baostock_tasks.py`
- Create: `src/data_ops/baostock_tasks.py`
- Modify: `src/data_ops/models.py`
- Modify: `src/data_ops/handlers.py`
- Modify: `src/data_ops/runner.py`

- [x] **Step 1: Write failing registration and runner-audit tests.**

```python
def test_disabled_manual_baostock_request_runs_with_request_and_runner_audit_ids() -> None:
    result = runner.run_once()
    assert repo.started_request == ("request-1", {"start_date": "2026-01-01", "end_date": "2026-01-02"})
    assert result == {"executed": 1, "failed": 0, "skipped": 0}
```

- [x] **Step 2: Run the focused test and observe the missing task-definition failure.**

Run: `uv run pytest tests/test_data_ops/test_baostock_tasks.py -q`

Expected: FAIL because Baostock task definitions are absent.

- [x] **Step 3: Implement definitions, validation, handlers, and schema preflight.**

```python
BaostockTaskDefinition(
    task_key="baostock_trade_dates_sync",
    schedule_kind="manual",
    schedule_config={},
    enabled=False,
    required_params=("start_date", "end_date"),
)
```

Register the three Phase 1 task keys plus a `baostock_ingestion_audit` framework key, each disabled/manual. Validate only each key's declared request parameters; handlers only report their accepted params and do not call the SDK. Before a Baostock handler runs, call the repository's Baostock schema contract method when available.

- [x] **Step 4: Run focused data-ops tests.**

Run: `uv run pytest tests/test_data_ops/test_baostock_tasks.py tests/test_data_ops/test_models.py tests/test_data_ops/test_runner.py -q`

Expected: PASS.

### Task 5: Run complete scoped verification

**Files:**
- Test: `tests/test_data/test_baostock_source.py`
- Test: `tests/test_data/test_baostock_client.py`
- Test: `tests/test_data/test_baostock_clickhouse.py`
- Test: `tests/test_data_ops/test_baostock_tasks.py`

- [x] **Step 1: Run all Baostock-focused tests.**

Run: `uv run pytest tests/test_data/test_baostock_source.py tests/test_data/test_baostock_client.py tests/test_data/test_baostock_clickhouse.py tests/test_data_ops/test_baostock_tasks.py -q`

Expected: PASS.

- [x] **Step 2: Inspect the diff for whitespace errors.**

Run: `git diff --check`

Expected: no output and exit status 0.

- [x] **Step 3: Review database and deployment scope.**

Run: `git diff -- docs/baostock-data-dictionary.md src/data/baostock src/data_ops`

Expected: no command that executes DDL at import time, no data synchronization, no deployment/restart command, and no `mootdx_*` write path.
