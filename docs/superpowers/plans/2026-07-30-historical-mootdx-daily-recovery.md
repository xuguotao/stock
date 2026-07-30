# Historical Mootdx Daily Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only retained-history daily-coverage inventory, a date-scoped durable Mootdx reconcile request, and a date-safe Baostock precise-repair UI.

**Architecture:** Keep the existing runner and durable request table as the sole write plane. The Web layer whitelists one `trade_date` for reconcile; quality APIs provide 90-day summary chunks and single-day paginated gaps; the existing Vue page composes those APIs. Baostock remains an explicit post-Mootdx residual path.

**Tech Stack:** FastAPI, Pydantic, ClickHouse, pytest, Vue 3, TypeScript.

---

## File map

- `src/web/backend/data_ops_api.py`: strict reconcile override model and validator.
- `src/web/backend/mootdx_quality.py`: date-range coverage and single-day detail query methods.
- `src/web/backend/mootdx_routes.py`: read-only history and gap routes.
- `frontend/src/api/client.ts`: typed history, gap, and reconcile methods.
- `frontend/src/features/mootdx/dailyGapPayloads.ts`: selected-date precise-repair payload.
- `frontend/src/pages/DailyKlineQuality.vue`: history inventory and explicit single-date reconcile action.
- `tests/test_web/test_data_ops_tasks_api.py`, `tests/test_web/test_mootdx_quality.py`, `tests/test_frontend/test_mootdx_quality_pages.py`, `tests/test_data_ops/test_handlers.py`: regression coverage.
- `docs/notes/mootdx-data-source.md`: operator workflow.

### Task 1: Permit only one date in a reconcile request

**Files:**
- Modify: `src/web/backend/data_ops_api.py`
- Modify: `tests/test_web/test_data_ops_tasks_api.py`
- Modify: `tests/test_data_ops/test_handlers.py`

- [ ] **Step 1: Add API tests before changing validation.**

Add `mootdx_daily_kline_reconcile` to `FakeDataOpsRepository.configs`. Test the accepted request:

```python
response = TestClient(_app(repo, tmp_path)).post(
    "/api/data/ops-tasks/mootdx_daily_kline_reconcile/run-once",
    json={"manual_override": {"trade_date": "2026-07-29"}},
)
assert response.status_code == 200
assert repo.manual_runs == [(
    "mootdx_daily_kline_reconcile", {"trade_date": "2026-07-29"},
)]
```

Parametrize rejected payloads: `{}`, `{ "trade_date": "2026-07-29", "limit": 1 }`, `{ "trade_date": "2026-07-29", "symbols": ["000001.SZ"] }`, and `{ "trade_date": "2026-07-29", "start_date": "2026-07-01" }`. Each must be HTTP 422 with no manual run.

- [ ] **Step 2: Prove the accepted request currently fails.**

Run: `uv run --no-sync pytest tests/test_web/test_data_ops_tasks_api.py -k reconcile -v`  
Expected: accepted request fails with HTTP 422.

- [ ] **Step 3: Add the smallest whitelist model.**

Add to `data_ops_api.py`:

```python
class MootdxDailyKlineReconcileManualOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trade_date: date
```

In `validated_manual_override`, before the generic unsupported-task error, add:

```python
if task_key == "mootdx_daily_kline_reconcile":
    return MootdxDailyKlineReconcileManualOverrideRequest.model_validate(
        manual_override
    ).model_dump(mode="json")
```

Do not add any other fields.

- [ ] **Step 4: Verify runner parameter propagation.**

In `tests/test_data_ops/test_handlers.py`, capture an injected `mootdx_sync_runner` call and assert:

```python
assert call["tasks"] == ["stock_kline_daily"]
assert call["trade_date"] == date(2026, 7, 29)
assert call["daily_reconcile"] is True
assert call["limit"] == 0
```

- [ ] **Step 5: Run and commit the contract slice.**

Run: `uv run --no-sync pytest tests/test_web/test_data_ops_tasks_api.py tests/test_data_ops/test_handlers.py -v`  
Expected: PASS.

```bash
git add src/web/backend/data_ops_api.py tests/test_web/test_data_ops_tasks_api.py tests/test_data_ops/test_handlers.py
git commit -m "feat: allow date-scoped mootdx reconcile requests"
```

### Task 2: Add bounded, read-only history coverage APIs

**Files:**
- Modify: `src/web/backend/mootdx_quality.py`
- Modify: `src/web/backend/mootdx_routes.py`
- Create: `tests/test_web/test_mootdx_quality.py`
- Modify: `tests/test_web/test_data_ops_tasks_api.py`

- [ ] **Step 1: Write service tests with a fake ClickHouse client.**

Cover a three-day date range and an individual date with two missing symbols. Required assertions:

```python
summary = service.daily_history_summary(
    start_date=date(2026, 7, 20), end_date=date(2026, 7, 29),
)
assert summary["range"] == {"start_date": "2026-07-20", "end_date": "2026-07-29"}
assert summary["items"][0]["missing_symbols"] == 1

details = service.daily_gap_details(
    trade_date=date(2026, 7, 29), offset=1, limit=1,
)
assert details["total"] == 2
assert len(details["items"]) == 1
assert details["items"][0]["missing_dates"] == ["2026-07-29"]
```

- [ ] **Step 2: Prove the service tests fail.**

Run: `uv run --no-sync pytest tests/test_web/test_mootdx_quality.py -v`  
Expected: FAIL because the history methods do not exist.

- [ ] **Step 3: Extract the current coverage calculation behind explicit dates.**

Keep `daily_quality()` and its 180-day behavior unchanged. Extract a private helper that accepts ordered dates and returns coverage plus missing details. Add:

```python
def daily_history_summary(self, *, start_date: date, end_date: date) -> dict[str, Any]:
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    dates = self._calendar_dates(start_date=start_date, end_date=end_date)
    coverage, _details = self._daily_coverage_for_dates(dates)
    return {
        "range": {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        "universe_policy": "current_active_non_st_listed_by_trade_date",
        "items": coverage,
    }
```

Add `daily_gap_details()` using the same helper for exactly one date, then apply `offset:offset + limit` after filtering details to that date. Calendar SQL must use `date >= %(start_date)s and date <= %(end_date)s`; do not perform an unbounded full-retention group array query.

- [ ] **Step 4: Add strict read-only routes.**

Add these routes in `mootdx_routes.py`:

```python
@router.get("/api/data/mootdx/daily-quality/history")
def get_mootdx_daily_quality_history(request: Request, start_date: date, end_date: date) -> dict:
    if start_date > end_date or (end_date - start_date).days > 90:
        raise HTTPException(status_code=400, detail="history range must be between 1 and 90 days")
    return request.app.state.mootdx_quality_service.daily_history_summary(
        start_date=start_date, end_date=end_date,
    )

@router.get("/api/data/mootdx/daily-quality/gaps")
def get_mootdx_daily_quality_gaps(request: Request, trade_date: date, offset: int = 0, limit: int = 200) -> dict:
    if offset < 0 or not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="invalid gap pagination")
    return request.app.state.mootdx_quality_service.daily_gap_details(
        trade_date=trade_date, offset=offset, limit=limit,
    )
```

Test valid output, invalid range, invalid pagination, and that the fake repository receives no `request_manual_run` call.

- [ ] **Step 5: Run and commit the read-model slice.**

Run: `uv run --no-sync pytest tests/test_web/test_mootdx_quality.py tests/test_web/test_data_ops_tasks_api.py -v`  
Expected: PASS.

```bash
git add src/web/backend/mootdx_quality.py src/web/backend/mootdx_routes.py tests/test_web/test_mootdx_quality.py tests/test_web/test_data_ops_tasks_api.py
git commit -m "feat: expose bounded mootdx daily history quality"
```

### Task 3: Correct the precise-repair date boundary and add history controls

**Files:**
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/features/mootdx/dailyGapPayloads.ts`
- Modify: `frontend/src/pages/DailyKlineQuality.vue`
- Modify: `tests/test_frontend/test_mootdx_quality_pages.py`

- [ ] **Step 1: Write the failing selected-date payload test.**

Call `createDailyGapPreciseRepairPayload(items, "2026-07-29")`. Include an item with `available` only on 2026-07-28 and assert it is absent. Assert the only emitted item is:

```typescript
{
  symbol: '000001.SZ', start_date: '2026-07-29', end_date: '2026-07-29', evidence: '已核验',
}
```

- [ ] **Step 2: Prove it fails under the current helper.**

Run: `uv run --no-sync pytest tests/test_frontend/test_mootdx_quality_pages.py -k precise -v`  
Expected: FAIL because the helper considers every `block_missing_dates` value.

- [ ] **Step 3: Require the selected date in both helper signatures.**

Implement:

```typescript
export function createDailyGapPreciseRepairPayload(items: DailyGapDisplayItem[], selectedTradeDate: string): DailyGapPayloadItem[] {
  return items
    .filter((item) => item.verification_by_date[selectedTradeDate] === 'available')
    .map((item) => ({ symbol: item.symbol, start_date: selectedTradeDate, end_date: selectedTradeDate, evidence: item.evidence }))
}
```

Pass `selectedTradeDate` through `createDailyGapPreciseRepairBatches` and every existing page call site.

- [ ] **Step 4: Add typed API methods and a separate history panel.**

In `client.ts`, add typed calls for `/daily-quality/history`, `/daily-quality/gaps`, and:

```typescript
runMootdxDailyKlineReconcile(tradeDate: string) {
  return this.runDataOpsTaskOnce('mootdx_daily_kline_reconcile', { trade_date: tradeDate })
}
```

In `DailyKlineQuality.vue`, fetch consecutive 90-day windows ending at 2026-07-29, merge and sort summaries, and label the inventory as current-maintainable-universe coverage. Add an explicit date-level Mootdx action with a confirmation dialog showing the date and “仅该日缺失标的”. Poll only the returned request ID. Keep Baostock controls labeled as residual-only and disabled unless same-date `available` evidence exists.

- [ ] **Step 5: Run and commit the frontend slice.**

Run: `uv run --no-sync pytest tests/test_frontend/test_mootdx_quality_pages.py -v && npm --prefix frontend run build`  
Expected: all tests PASS and build exits 0.

```bash
git add frontend/src/api/client.ts frontend/src/features/mootdx/dailyGapPayloads.ts frontend/src/pages/DailyKlineQuality.vue tests/test_frontend/test_mootdx_quality_pages.py
git commit -m "feat: add safe mootdx history recovery controls"
```

### Task 4: Document, verify, and prepare release

**Files:**
- Modify: `docs/notes/mootdx-data-source.md`
- Modify: `docs/superpowers/specs/2026-07-30-historical-mootdx-daily-recovery-design.md` only if implementation changes the approved design

- [ ] **Step 1: Document the operator runbook.**

Document: inventory first; human confirms an ordered date list; one reconcile request per date; request-ID polling and before/after coverage; stop on failures/residuals; explicit Baostock verification and same-date available-only repair as a separate approval.

- [ ] **Step 2: Document the deployment boundary.**

State that no schema migration or schedule change is needed, but Web and maintenance runner must be released together and the existing maintenance-runner restart procedure must complete before using date-scoped requests.

- [ ] **Step 3: Run complete verification.**

Run:

```bash
uv run --no-sync pytest tests/test_web/test_data_ops_tasks_api.py tests/test_web/test_mootdx_quality.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py tests/test_frontend/test_mootdx_quality_pages.py -v
npm --prefix frontend run build
git diff --check
```

Expected: every command exits 0.

- [ ] **Step 4: Commit documentation.**

```bash
git add docs/notes/mootdx-data-source.md docs/superpowers/specs/2026-07-30-historical-mootdx-daily-recovery-design.md
git commit -m "docs: describe controlled historical mootdx recovery"
```

## Operations gate

Implementation, tests, and deployment must not create historical recovery requests. After release, inventory is run first; each production date remains a separately authorized durable request with its own terminal audit and before/after coverage evidence.

