# Mootdx / Baostock 日线历史双源基线 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an auditable, resumable historical daily-bar baseline experiment that independently captures Mootdx and Baostock into stage tables and classifies every frozen `symbol × trade_date` comparison without modifying existing production daily-bar tables.

**Architecture:** A focused baseline module owns immutable run manifests, source request audit, source-specific stage rows, normalization, and comparison. A thin data-ops handler starts or resumes one named baseline run and reports durable progress; it never calls the existing daily sync, reconciliation, repair, or quality-page paths. The experiment has a mandatory probe mode that records source paging semantics before full capture may be requested.

**Tech Stack:** Python 3.13, pandas, ClickHouse MergeTree tables, existing `MootdxSource`, existing `BaostockSource`, existing data-ops runner, pytest.

---

## File structure

- Create `src/data/daily_bar_baseline.py`: immutable models, source normalization, probe, shard capture, comparison and summary orchestration.
- Create `src/data/daily_bar_baseline_store.py`: ClickHouse DDL and explicit insert/read queries for the five baseline tables.
- Create `src/data_ops/daily_bar_baseline.py`: validated runner-facing entry point; no web or UI dependency.
- Modify `src/data_ops/handlers.py`, `src/data_ops/models.py`, `src/data_ops/runner.py`: one manual-only `mootdx_daily_bar_baseline` task.
- Create `scripts/run_daily_bar_baseline.py`: CLI using the same baseline module and contracts.
- Modify `src/data/mootdx_sync/clickhouse.py`: expose a narrowly named bootstrap helper without changing `ensure_mootdx_tables()`.
- Create `tests/test_data/test_daily_bar_baseline.py` and `tests/test_data_ops/test_daily_bar_baseline.py`; extend `tests/test_data/test_mootdx_clickhouse_sync.py`.
- Modify `docs/data_ops_runner_deployment.md`.

### Task 1: Define source evidence and comparison rules

**Files:**
- Create: `src/data/daily_bar_baseline.py`
- Test: `tests/test_data/test_daily_bar_baseline.py`

- [ ] **Step 1: Write failing tests for unit conversion and error precedence**

```python
def test_equal_mootdx_lots_and_baostock_shares_are_both_match():
    mootdx = evidence(source="mootdx", raw_volume=100, normalized_volume_shares=10_000)
    baostock = evidence(source="baostock", raw_volume=10_000, normalized_volume_shares=10_000)
    assert classify_daily_bar_pair(mootdx, baostock).category == "both_match"


def test_source_error_is_not_missing():
    assert classify_daily_bar_pair(valid_mootdx(), None, baostock_request_status="error").category == "source_error"
```

- [ ] **Step 2: Verify tests fail**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k 'match or error'`

Expected: FAIL because the baseline module does not exist.

- [ ] **Step 3: Implement immutable models and classifier**

Create frozen `DailyBarEvidence`, `DailyBarComparison`, and versioned `ComparisonTolerance`. Implement `normalize_mootdx_daily_frame()`, `normalize_baostock_daily_frame()`, `_is_valid_ohlcv()`, and `classify_daily_bar_pair()`. Categories are exactly `both_match`, `price_conflict`, `amount_or_volume_conflict`, `mootdx_only`, `baostock_only`, `both_missing`, `source_error`, and `invalid_row`. Error status takes precedence over all missing classifications; Mootdx volume is multiplied by 100 before comparison.

- [ ] **Step 4: Verify tests pass**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k 'match or error'`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/data/daily_bar_baseline.py tests/test_data/test_daily_bar_baseline.py
git commit -m "feat: add daily bar baseline comparison rules"
```

### Task 2: Add isolated stage and audit storage

**Files:**
- Create: `src/data/daily_bar_baseline_store.py`
- Modify: `src/data/mootdx_sync/clickhouse.py`
- Test: `tests/test_data/test_daily_bar_baseline.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] **Step 1: Write failing bootstrap isolation tests**

```python
def test_baseline_bootstrap_creates_five_experiment_tables(client):
    ensure_daily_bar_baseline_tables(client)
    ddl = "\n".join(client.sql).lower()
    assert "create table if not exists daily_bar_baseline_requests" in ddl
    assert "create table if not exists mootdx_daily_bars_stage" in ddl
    assert "create table if not exists baostock_daily_bars_stage" in ddl
    assert "create table if not exists daily_bar_comparison_stage" in ddl
    assert "create table if not exists daily_bar_baseline_runs" in ddl
    assert "alter table mootdx_stock_kline" not in ddl
```

- [ ] **Step 2: Verify tests fail**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py tests/test_data/test_mootdx_clickhouse_sync.py -k baseline`

Expected: FAIL because the helper does not exist.

- [ ] **Step 3: Implement explicit append-only repository methods**

Create five append-only MergeTree tables: run manifest, request audit, Mootdx evidence, Baostock evidence, comparison. Stage and comparison tables partition by `toYYYYMM(trade_date)`; run/request tables partition by `toYYYYMM(started_at)`. Implement only explicit-column methods: `start_run`, `write_request`, `write_evidence`, `write_comparisons`, `finish_run`, `completed_shards`, and `read_window`. Empty and failed source calls write request audit rows but no fake evidence rows. Existing `ensure_mootdx_tables()` must remain unchanged.

- [ ] **Step 4: Verify tests pass**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py tests/test_data/test_mootdx_clickhouse_sync.py -k baseline`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/data/daily_bar_baseline_store.py src/data/mootdx_sync/clickhouse.py tests/test_data/test_daily_bar_baseline.py tests/test_data/test_mootdx_clickhouse_sync.py
git commit -m "feat: add isolated daily bar baseline tables"
```

### Task 3: Implement probe-only capability discovery

**Files:**
- Modify: `src/data/daily_bar_baseline.py`
- Test: `tests/test_data/test_daily_bar_baseline.py`

- [ ] **Step 1: Write failing probe test**

```python
def test_probe_records_requests_but_never_writes_stage_rows(store):
    result = probe_daily_bar_sources(
        symbols=["000001.SZ", "600519.SH"], trade_date=date(2026, 7, 27),
        mootdx_source=RecordingMootdx(), baostock_source=RecordingBaostock(), store=store,
    )
    assert result["status"] == "succeeded"
    assert result["mootdx"]["offsets_tested"] == [20, 800]
    assert store.request_rows
    assert store.evidence_rows == []
```

- [ ] **Step 2: Verify test fails**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k probe`

Expected: FAIL because `probe_daily_bar_sources` does not exist.

- [ ] **Step 3: Implement probe**

Call `MootdxSource.select_daily_server()` once; test only offsets 20 and 800 against the configured sample and date; open one Baostock `daily_session()` for the sample. Persist request audit and probe result JSON, but never call `write_evidence`. A failed or ambiguous probe produces a failed run and disables capture for that baseline run.

- [ ] **Step 4: Verify test passes and commit**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k probe`

Expected: PASS.

```bash
git add src/data/daily_bar_baseline.py tests/test_data/test_daily_bar_baseline.py
git commit -m "feat: add daily bar source capability probe"
```

### Task 4: Capture source-isolated resumable shards

**Files:**
- Modify: `src/data/daily_bar_baseline.py`
- Modify: `src/data/daily_bar_baseline_store.py`
- Test: `tests/test_data/test_daily_bar_baseline.py`

- [ ] **Step 1: Write failing capture/resume tests**

```python
def test_mootdx_capture_writes_only_mootdx_stage(store):
    result = capture_daily_bar_shard(
        baseline_run_id="run-1", source="mootdx", symbols=["000001.SZ"],
        start_date=date(2026, 7, 20), end_date=date(2026, 7, 27),
        source_adapter=RecordingMootdx(), store=store,
    )
    assert result["evidence_rows"] == 2
    assert store.mootdx_rows and not store.baostock_rows


def test_completed_shard_skips_source_call(store):
    store.mark_completed("run-1", "mootdx", "shard-1")
    result = capture_daily_bar_shard(
        baseline_run_id="run-1", source="mootdx", shard_key="shard-1",
        symbols=["000001.SZ"], start_date=date(2026, 7, 20), end_date=date(2026, 7, 27),
        source_adapter=FailIfCalledMootdx(), store=store,
    )
    assert result["status"] == "skipped_completed"
```

- [ ] **Step 2: Verify tests fail**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k 'capture or completed'`

Expected: FAIL because shard capture does not exist.

- [ ] **Step 3: Implement deterministic capture**

Introduce `BaselineShard` with `baseline_run_id`, source, sorted symbols, dates and SHA-256 `shard_key`. Reject capture without a successful probe. For each source/symbol request, insert audit before the call; valid bars go only to that source stage table. Empty/error responses remain request-only. Baostock reuses one task session; Mootdx reuses one selected source and probe-approved paging mode. Return durable `processed`/ `total` progress.

- [ ] **Step 4: Verify tests pass and commit**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k 'capture or completed'`

Expected: PASS.

```bash
git add src/data/daily_bar_baseline.py src/data/daily_bar_baseline_store.py tests/test_data/test_daily_bar_baseline.py
git commit -m "feat: capture resumable dual-source baseline shards"
```

### Task 5: Compare frozen source windows and produce summaries

**Files:**
- Modify: `src/data/daily_bar_baseline.py`
- Modify: `src/data/daily_bar_baseline_store.py`
- Test: `tests/test_data/test_daily_bar_baseline.py`

- [ ] **Step 1: Write failing comparison test**

```python
def test_comparison_classifies_match_only_source_and_error(store):
    store.seed_mootdx_valid("run-1", "000001.SZ", date(2026, 7, 27), volume=100)
    store.seed_baostock_valid("run-1", "000001.SZ", date(2026, 7, 27), volume=10_000)
    store.seed_mootdx_valid("run-1", "000002.SZ", date(2026, 7, 27), volume=100)
    store.seed_request_error("run-1", "baostock", "000003.SZ", date(2026, 7, 27))
    result = compare_daily_bar_shard(
        baseline_run_id="run-1", symbols=["000001.SZ", "000002.SZ", "000003.SZ"],
        start_date=date(2026, 7, 27), end_date=date(2026, 7, 27), store=store,
    )
    assert result["categories"] == {"both_match": 1, "mootdx_only": 1, "source_error": 1}
```

- [ ] **Step 2: Verify test fails**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k comparison`

Expected: FAIL because comparison orchestration does not exist.

- [ ] **Step 3: Implement comparison and summary**

Read only evidence and request audit belonging to one frozen `baseline_run_id`. Generate one comparison for each expected symbol/date in the shard; write it append-only. Implement `baseline_summary()` grouped by date, category, source and code prefix. Do not read or write any existing daily-bar table.

- [ ] **Step 4: Verify tests pass and commit**

Run: `uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py -k comparison`

Expected: PASS.

```bash
git add src/data/daily_bar_baseline.py src/data/daily_bar_baseline_store.py tests/test_data/test_daily_bar_baseline.py
git commit -m "feat: compare staged daily bar evidence"
```

### Task 6: Add a manual-only runner task, CLI, and operational documentation

**Files:**
- Create: `src/data_ops/daily_bar_baseline.py`
- Create: `scripts/run_daily_bar_baseline.py`
- Modify: `src/data_ops/handlers.py`
- Modify: `src/data_ops/models.py`
- Modify: `src/data_ops/runner.py`
- Modify: `docs/data_ops_runner_deployment.md`
- Test: `tests/test_data_ops/test_daily_bar_baseline.py`

- [ ] **Step 1: Write failing handler validation test**

```python
def test_capture_requires_a_successful_probe():
    with pytest.raises(ValueError, match="successful probe"):
        run_daily_bar_baseline({"mode": "capture", "baseline_run_id": "run-1"}, runner=FakeRunner())
```

- [ ] **Step 2: Verify test fails**

Run: `uv run --no-sync pytest -q tests/test_data_ops/test_daily_bar_baseline.py`

Expected: FAIL because the manual task does not exist.

- [ ] **Step 3: Implement the one task contract**

Register only manual `mootdx_daily_bar_baseline`. Modes are exactly `probe`, `capture`, `compare`, and `summary`; no schedule is added. Capture accepts only a frozen run plus one source/shard or bounded symbols/date range generated from the run manifest. Forward progress to data-ops. The CLI calls the same handler functions and refuses capture without a successful probe. Document deployment/restart requirements, probe-first sequence, halt conditions, and the prohibition on v2/production-table writes.

- [ ] **Step 4: Verify data-ops tests pass**

Run: `uv run --no-sync pytest -q tests/test_data_ops/test_daily_bar_baseline.py`

Expected: PASS.

- [ ] **Step 5: Run full scoped verification and commit**

Run:

```bash
uv run --no-sync pytest -q tests/test_data/test_daily_bar_baseline.py tests/test_data_ops/test_daily_bar_baseline.py tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_runner.py
uv run --no-sync ruff check src/data/daily_bar_baseline.py src/data/daily_bar_baseline_store.py src/data_ops/daily_bar_baseline.py scripts/run_daily_bar_baseline.py
git diff --check
```

Expected: all commands exit 0.

```bash
git add src/data_ops/daily_bar_baseline.py scripts/run_daily_bar_baseline.py src/data_ops/handlers.py src/data_ops/models.py src/data_ops/runner.py docs/data_ops_runner_deployment.md tests/test_data_ops/test_daily_bar_baseline.py docs/superpowers/plans/2026-07-31-mootdx-dual-source-historical-baseline.md
git commit -m "feat: add dual-source daily bar baseline task"
```

## Explicit post-implementation boundary

Code completion does not authorize deployment, maintenance-runner restart, live table creation, or full historical capture. Those require a separate read-only environment check and explicit operational approval. The first approved live operation must be `probe`; only after its audit review may an operator authorize bounded source-capture shards.
