# Mootdx 同步模块化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 Mootdx ClickHouse 同步拆分为职责清晰的模块，同时保持同步门面、任务键、写入行和审计语义兼容。

**Architecture:** 保留 `src/data/mootdx_clickhouse_sync.py` 为稳定门面；新增 `src/data/mootdx_sync/`，让编排、catalog、K 线、XDXR 与 ClickHouse 辅助分别拥有实现和写入边界。先以契约测试锁定门面和 data-ops 行为，再逐域移动既有函数，不改 SQL 语义或业务规则。

**Tech Stack:** Python 3、pytest、pandas、ClickHouse client test doubles。

---

## File structure

- Create: `src/data/mootdx_sync/__init__.py` — 内部包标记。
- Create: `src/data/mootdx_sync/common.py` — 纯转换、日期/数值/JSON 与共享 `ProgressCallback`。
- Create: `src/data/mootdx_sync/clickhouse.py` — 建表 SQL、读写、ingest sequence、运行审计和分区优化。
- Create: `src/data/mootdx_sync/catalog.py` — 股票池解析、目录快照、生命周期与变化事件。
- Create: `src/data/mootdx_sync/kline.py` — 日线、分钟/指数 K 线、日线状态和缺口验证。
- Create: `src/data/mootdx_sync/xdxr.py` — XDXR 事件、版本、观测和逐标的审计。
- Create: `src/data/mootdx_sync/orchestrator.py` — 同步门面实现、任务分派与公共审计生命周期。
- Modify: `src/data/mootdx_clickhouse_sync.py` — 稳定导出、常量兼容重导出和门面委托。
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`、`tests/test_data_ops/test_handlers.py`、必要时 `tests/test_data_ops/test_runner.py`。
- Modify: `docs/todo.md` — 记录完成状态。

### Task 1: Lock public façade and handler contracts

**Files:**
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Modify: `tests/test_data_ops/test_handlers.py`

- [x] **Step 1: Add a façade result-shape test.**

```python
def test_sync_facade_keeps_public_result_contract() -> None:
    result = sync_mootdx_offline_data(
        client=IngestionSequenceClickHouse(), source=FakeSource(),
        tasks=["stock_catalog"], ensure_tables=False,
    )
    assert set(result) == {
        "run_id", "ingest_seq", "trade_date", "tasks", "symbols",
        "inserted", "failed", "diagnostics", "duration_seconds",
    }
    assert result["tasks"] == ["stock_catalog"]
```

- [x] **Step 2: Add task-key-to-façade handler coverage.**

```python
@pytest.mark.parametrize("task_key,sync_task", [
    ("mootdx_stock_catalog_sync", "stock_catalog"),
    ("mootdx_daily_kline_sync", "stock_kline_daily"),
    ("mootdx_daily_kline_reconcile", "stock_kline_daily"),
    ("mootdx_xdxr_sync", "xdxr"),
])
def test_mootdx_handler_keeps_task_key_to_facade_contract(task_key, sync_task) -> None:
    calls = []
    handlers = build_default_handlers(
        mootdx_sync_runner=lambda **kwargs: calls.append(kwargs) or {"failed": {}}
    )
    handlers[task_key]({"trade_date": "2026-07-09"})
    assert calls[0]["tasks"] == [sync_task]
```

- [x] **Step 3: Run the characterization tests.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py -k 'facade or mootdx_handler'`

Expected: PASS against unchanged code.

- [x] **Step 4: Commit.**

```bash
git add tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py
git commit -m "test: lock mootdx sync facade contracts"
```

### Task 2: Extract common and ClickHouse helpers

**Files:**
- Create: `src/data/mootdx_sync/__init__.py`
- Create: `src/data/mootdx_sync/common.py`
- Create: `src/data/mootdx_sync/clickhouse.py`
- Modify: `src/data/mootdx_clickhouse_sync.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [x] **Step 1: Add a direct insertion-shape test.**

```python
def test_clickhouse_insert_helper_keeps_xdxr_symbol_audit_shape() -> None:
    client = FakeClickHouse()
    insert_rows(client, "mootdx_xdxr_symbol_runs", [("run", "000001.SZ")])
    statement, rows = client.inserts[-1]
    assert "insert into mootdx_xdxr_symbol_runs" in statement.lower()
    assert rows == [("run", "000001.SZ")]
```

- [x] **Step 2: Move implementations without altering SQL.**

Move table/view constants, `ensure_mootdx_tables`, `_insert_rows`, ingest sequence functions, schema assurance, run writes and partition optimization to `clickhouse.py`. Move `_market_code`, `_nullable_*`, `_safe_frame`, `_float`, `_json`, `_now`, `_row_datetime`, `_ymd_date` and `ProgressCallback` to `common.py`. Re-export currently direct-imported public names from the façade.

- [x] **Step 3: Verify helper and table contracts.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'ensure_mootdx_tables or ingestion or insert_rows or xdxr_current_view'`

Expected: PASS; SQL text and audit row positions stay unchanged.

- [x] **Step 4: Commit.**

```bash
git add src/data/mootdx_sync src/data/mootdx_clickhouse_sync.py tests/test_data/test_mootdx_clickhouse_sync.py
git commit -m "refactor: extract mootdx clickhouse helpers"
```

### Task 3: Extract catalog and universe resolution

**Files:**
- Create: `src/data/mootdx_sync/catalog.py`
- Modify: `src/data/mootdx_clickhouse_sync.py` — 直接更新兼容别名。
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [x] **Step 1: Confirm existing catalog source-failure audit coverage is preserved during extraction.**

```python
def test_catalog_source_failure_writes_failed_ingestion_audit_and_propagates() -> None:
    class BrokenSource(FakeSource):
        def fetch_stock_list(self):
            raise RuntimeError("catalog unavailable")
    client = IngestionSequenceClickHouse()
    with pytest.raises(RuntimeError, match="catalog unavailable"):
        sync_mootdx_offline_data(
            client=client, source=BrokenSource(),
            tasks=["stock_catalog"], ensure_tables=False,
        )
    assert any("insert into mootdx_ingestion_runs" in sql.lower() for sql, _ in client.inserts)
```

- [x] **Step 2: Move catalog functions unchanged.**

Move `_resolve_symbols`, `_resolve_xdxr_symbols`, `_latest_catalog_symbols`, `_stock_catalog_rows`, all catalog event helpers and `_latest_catalog_by_symbol` to `catalog.py`. Preserve query text, ST/inactive filtering, lifecycle thresholds and tuple shapes.

- [x] **Step 3: Verify catalog contracts.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'catalog or resolve_symbols or source_failure'`

Expected: PASS, including source-empty behavior and failed ingestion audit.

- [x] **Step 4: Commit.**

```bash
git add src/data/mootdx_sync/catalog.py src/data/mootdx_clickhouse_sync.py tests/test_data/test_mootdx_clickhouse_sync.py
git commit -m "refactor: extract mootdx catalog sync"
```

### Task 4: Extract K-line and daily-gap behavior

**Files:**
- Create: `src/data/mootdx_sync/kline.py`
- Modify: `src/data/mootdx_clickhouse_sync.py` — 直接更新兼容别名。
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`, `tests/test_data_ops/test_handlers.py`

- [x] **Step 1: Add a daily write-failure final-audit test.**

```python
def test_daily_write_failure_is_recorded_in_final_run_audit() -> None:
    client = FailingDailyWriteClickHouse()
    result = sync_mootdx_offline_data(
        client=client, source=FakeSource(),
        tasks=["stock_kline_daily"], ensure_tables=False,
    )
    assert "stock_kline_daily" in result["failed"]
    assert any("insert into mootdx_sync_runs" in sql.lower() for sql, _ in client.inserts)
```

- [x] **Step 2: Move K-line functions unchanged.**

Move `_symbols_missing_daily_kline`, daily row/filter/status functions, intraday and index row functions, Baostock verification functions, `verify_mootdx_daily_gaps` and related builders to `kline.py`. Re-export `verify_mootdx_daily_gaps` from façade because handlers import it.

- [x] **Step 3: Verify daily, minute, backfill and handler contracts.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py -k 'daily or kline or intraday or gap or baostock or mootdx'`

Expected: PASS, including empty results, source failures, backfill date filters and write failures.

- [x] **Step 4: Commit.**

```bash
git add src/data/mootdx_sync/kline.py src/data/mootdx_clickhouse_sync.py tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py
git commit -m "refactor: extract mootdx kline sync"
```

### Task 5: Extract XDXR observations and versions

**Files:**
- Create: `src/data/mootdx_sync/xdxr.py`
- Modify: `src/data/mootdx_clickhouse_sync.py` — 直接更新兼容别名。
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [x] **Step 1: Add XDXR write-failure outer-audit coverage.**

```python
def test_xdxr_write_failure_records_outer_failure_and_symbol_audit() -> None:
    client = FailingXdxrWriteClickHouse()
    result = sync_mootdx_offline_data(
        client=client, source=FakeSource(), tasks=["xdxr"], ensure_tables=False,
    )
    assert "xdxr" in result["failed"]
    assert any("insert into mootdx_sync_runs" in sql.lower() for sql, _ in client.inserts)
```

- [x] **Step 2: Move all XDXR functions as one domain.**

Move `_xdxr_rows`, `_xdxr_version_rows`, latest-hash query, event/hash helpers to `xdxr.py`. Preserve the three-consecutive-error circuit breaker, null behavior, version suppression and observation/run row semantics.

- [x] **Step 3: Verify XDXR contracts.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'xdxr'`

Expected: PASS, including empty/source/write failure, circuit breaker, event version deduplication and observations.

- [x] **Step 4: Commit.**

```bash
git add src/data/mootdx_sync/xdxr.py src/data/mootdx_clickhouse_sync.py tests/test_data/test_mootdx_clickhouse_sync.py
git commit -m "refactor: extract mootdx xdxr sync"
```

### Task 6: Finish orchestration and compatibility façade

**Files:**
- Create: `src/data/mootdx_sync/orchestrator.py`
- Modify: `src/data/mootdx_clickhouse_sync.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`, `tests/test_data_ops/test_handlers.py`, `tests/test_data_ops/test_runner.py`

- [x] **Step 1: Lock the exact public signature.**

```python
def test_sync_facade_signature_is_keyword_only_and_compatible() -> None:
    signature = inspect.signature(sync_mootdx_offline_data)
    assert list(signature.parameters) == [
        "client", "source", "baostock_source", "symbols", "trade_date", "frequencies",
        "tasks", "include_beijing", "limit", "ensure_tables", "recheck_no_data",
        "daily_mode", "daily_offset", "start_date", "end_date", "daily_reconcile", "progress",
    ]
```

- [x] **Step 2: Move façade implementation to the orchestrator.**

Move `DEFAULT_TASKS`, `DEFAULT_INDEX_SYMBOLS`, `_run_task`, quote/finance/probe row builders and the body of `sync_mootdx_offline_data` to `orchestrator.py`. Preserve task dispatch, K-line-only ingest-seq augmentation, optimize calls, final `mootdx_sync_runs` and `mootdx_ingestion_runs` writes, progress callbacks and exception paths exactly. Import the implementation directly from the façade.

- [x] **Step 3: Run the relevant sync and data-ops tests.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py`

Expected: PASS with task keys, result structure, diagnostics and error propagation unchanged.

- [x] **Step 4: Commit.**

```bash
git add src/data/mootdx_sync/orchestrator.py src/data/mootdx_clickhouse_sync.py tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py
git commit -m "refactor: modularize mootdx sync facade"
```

### Task 7: Update tracking and verify delivery

**Files:**
- Modify: `docs/todo.md`
- Modify: `docs/superpowers/plans/2026-07-27-mootdx-sync-modularization.md`

- [x] **Step 1: Update the todo entry.**

Replace the unchecked clause mentioning `src/data/mootdx_clickhouse_sync.py` with a checked item saying Mootdx sync was split into `mootdx_sync` data-domain modules and link to this plan.

- [x] **Step 2: Run final verification.**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py && git diff --check`

Expected: PASS and no whitespace errors.

- [x] **Step 3: Commit tracking documentation.**

```bash
git add docs/todo.md docs/superpowers/plans/2026-07-27-mootdx-sync-modularization.md
git commit -m "docs: record mootdx sync modularization"
```

## Plan self-review

- Coverage: tasks 1 and 6 protect façade and handler compatibility; tasks 2–5 cover the requested responsibility boundaries; task 7 covers focused tests and diff hygiene.
- No database operation is included: all writes are exercised only through test doubles.
- The plan does not modify data sources, security pools, frequencies, adjustment formulae, table schemas, runner configuration, deployment or historical data.
