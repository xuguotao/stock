# Daily Quality Clarity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the daily-quality page prioritize actionable gaps, expose history-inventory progress/results, and remove the Element Plus radio warning.

**Architecture:** `DailyKlineQuality.vue` retains all existing API and manual-request behavior. It gains derived per-date action metrics, a filter default, and cancellation-aware UI state for the existing sequential history requests.

**Tech Stack:** Vue 3, Element Plus, TypeScript, pytest.

---

### Task 1: Add failing source-contract tests

**Files:**
- Modify: `tests/test_frontend/test_mootdx_quality_pages.py`
- Modify: `frontend/src/pages/DailyKlineQuality.vue`

- [ ] **Step 1: Write failing tests**

```python
def test_daily_quality_page_prioritizes_actionable_gaps() -> None:
    source = Path("frontend/src/pages/DailyKlineQuality.vue").read_text(encoding="utf-8")
    assert "待处理 {{ formatNumber(actionableGapCountFor(coverage.trade_date)) }}" in source
    assert "已解释 {{ formatNumber(resolvedNoDataCountFor(coverage.trade_date)) }}" in source
    assert "业务有效覆盖" in source
    assert "物理覆盖" in source
    assert "defaultGapFilter" in source

def test_daily_quality_page_explains_inventory_and_disabled_actions() -> None:
    source = Path("frontend/src/pages/DailyKlineQuality.vue").read_text(encoding="utf-8")
    assert "historyProgress" in source
    assert "已完成 {{ historyProgress.completedChunks }} / {{ historyProgress.totalChunks }} 段" in source
    assert "中止盘点" in source
    assert '<el-table :data="historyCoverage"' in source
    assert "本日没有待处理缺口" in source
    assert "请先勾选建议回补项" in source
    assert 'value="repair_candidate"' in source
```

- [ ] **Step 2: Verify RED**

Run: `pytest tests/test_frontend/test_mootdx_quality_pages.py -k 'prioritizes_actionable or explains_inventory' -v`

Expected: FAIL because these UI strings and derived state do not exist.

- [ ] **Step 3: Implement the smallest page change**

```ts
function actionableGapCountFor(tradeDate: string) {
  return gapsForDate(tradeDate).filter(item => item.classification === 'repair_candidate' || item.classification === 'needs_review').length
}
function defaultGapFilter(tradeDate: string) {
  return gapsForDate(tradeDate).some(item => item.classification === 'repair_candidate') ? 'repair_candidate' : 'all'
}
```

Add matching resolved-count and history-progress helpers; render action-first card/summary labels, disabled-action hints, a partial history table, and `value` radio attributes.

- [ ] **Step 4: Verify GREEN**

Run: `pytest tests/test_frontend/test_mootdx_quality_pages.py -k 'prioritizes_actionable or explains_inventory' -v`

Expected: PASS.

### Task 2: Run focused and visual verification

**Files:**
- Modify: `frontend/src/pages/DailyKlineQuality.vue`
- Modify: `tests/test_frontend/test_mootdx_quality_pages.py`

- [ ] **Step 1: Run the complete focused suite**

Run: `pytest tests/test_frontend/test_mootdx_quality_pages.py -v`

Expected: PASS.

- [ ] **Step 2: Build the frontend**

Run: `npm --prefix frontend run build`

Expected: successful build with no TypeScript error.

- [ ] **Step 3: Inspect expected interactions**

Open `http://localhost:5173/mootdx/daily-quality`; confirm the latest clean date has no enabled empty reconcile action, 07-27 defaults to the repair candidate, and history inventory exposes incremental progress.

- [ ] **Step 4: Validate and commit**

Run: `git diff --check`

Expected: no whitespace errors.

```bash
git add frontend/src/pages/DailyKlineQuality.vue tests/test_frontend/test_mootdx_quality_pages.py docs/superpowers/plans/2026-07-31-daily-quality-clarity.md
git commit -m "feat: clarify daily quality actions"
```
