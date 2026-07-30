# Mootdx Reconcile 后置 Baostock 核验 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在单日 manual Mootdx reconcile 终态后，自动创建一次同日残余缺口的 Baostock 核验请求，绝不自动回补。

**Architecture:** 在 maintenance runner 完成 durable manual request 前执行一个窄的 follow-up 协调器。协调器从质量服务读取该 `trade_date` 的残余标的，并复用 repository 的 durable request API 创建或复用 verify request；前端只展示该链路和继续保留人工回补按钮。

**Tech Stack:** Python/FastAPI、ClickHouse durable request audit、Vue 3、pytest。

---

### Task 1: 后置协调器的请求契约

**Files:**
- Modify: `src/data_ops/runner.py`
- Test: `tests/test_data_ops/test_runner.py`

- [ ] 写一个失败测试：manual reconcile 有残余项时，runner 完成后调用 follow-up 并传递 request ID、trade_date。
- [ ] 运行该测试，确认现有 runner 没有 follow-up 调用而失败。
- [ ] 增加可选 follow-up 回调；仅当 task key 为 reconcile 且 params 只有 trade_date 时调用，且不改变主任务终态。
- [ ] 重跑测试并提交。

### Task 2: 同日残余核验请求创建

**Files:**
- Modify: `src/data_ops/handlers.py`
- Modify: `src/web/backend/app.py`
- Test: `tests/test_data_ops/test_handlers.py`

- [ ] 写失败测试：质量服务返回残余符号时只创建包含该日期的 verify request；无残余时不创建。
- [ ] 运行失败测试。
- [ ] 实现 follow-up 协调器，复用 repository request API 与已有 active-request 去重。
- [ ] 运行 handlers/runner 测试并提交。

### Task 3: 页面状态与回归测试

**Files:**
- Modify: `frontend/src/pages/DailyKlineQuality.vue`
- Test: `tests/test_frontend/test_mootdx_quality_pages.py`

- [ ] 写失败测试：页面文本明确说明 reconcile 后会自动 Baostock 核验，但精准回补仍需人工确认。
- [ ] 运行失败测试。
- [ ] 添加状态说明，不新增自动回补按钮或调用。
- [ ] 运行前端测试与构建，提交。

### Task 4: 验证与文档

- [ ] 运行受影响 pytest、前端构建、`git diff --check`。
- [ ] 更新运行说明，明确后置核验失败不会自动重试或回补。
