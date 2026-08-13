# Mootdx 日线核对质量口径修复 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让日线缺口核对按质量页的业务缺口执行，消除目录噪声导致的误失败。

**Architecture:** 在任务处理层将核对日期转换为 `MootdxQualityService` 的当日缺口清单，再把该清单作为底层同步的显式 `symbols` 输入。底层日线审计区分主同步和核对模式：仅主同步把低全量覆盖视作失败；核对保留其诊断结果而不抛出技术异常。

**Tech Stack:** Python、FastAPI、ClickHouse、pytest。

---

### Task 1: 为质量口径核对写回归测试

**Files:**
- Modify: `tests/test_data_ops/test_handlers.py`
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_mootdx_reconcile_passes_quality_gap_symbols_to_sync(monkeypatch):
    # Quality service reports only one business gap from a larger raw catalog.
    # Assert the runner receives that one explicit symbol.

def test_daily_reconcile_empty_business_gap_does_not_fail_audit():
    # A reconciliation target returning no rows retains diagnostics but has a
    # successful audit; the identical non-reconcile sync remains failed.
```

- [ ] **Step 2: Run the tests to verify RED**

Run: `pytest -q tests/test_data_ops/test_handlers.py tests/test_data/test_mootdx_clickhouse_sync.py -k 'quality_gap_symbols or reconcile_empty_business_gap'`

Expected: FAIL because handlers do not resolve quality gaps and the audit treats reconcile coverage as global coverage.

### Task 2: Route reconciliation through the quality gap plan

**Files:**
- Modify: `src/data_ops/handlers.py`
- Modify: `src/data/mootdx_sync/kline.py`

- [ ] **Step 1: Resolve the quality gap plan before calling the sync runner**

```python
if daily_reconcile:
    symbols = _daily_quality_gap_symbols(trade_date)
    result = runner(..., symbols=symbols, daily_reconcile=True)
```

- [ ] **Step 2: Restrict the low-coverage failure rule to full synchronization**

```python
if diagnostics["mode"] == "reconcile":
    return {"status": "healthy", "reasons": []}
```

- [ ] **Step 3: Run the focused tests to verify GREEN**

Run: `pytest -q tests/test_data_ops/test_handlers.py tests/test_data/test_mootdx_clickhouse_sync.py -k 'quality_gap_symbols or reconcile_empty_business_gap'`

Expected: PASS.

### Task 3: Verify regression boundaries

**Files:**
- Verify: `tests/test_data_ops/test_handlers.py`
- Verify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Verify: `tests/test_data_ops/test_runner.py`
- Verify: `tests/test_web/test_mootdx_monitor.py`

- [ ] **Step 1: Run the relevant suite and diff check**

Run: `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py tests/test_web/test_mootdx_monitor.py && git diff --check`

Expected: PASS and no whitespace errors.
