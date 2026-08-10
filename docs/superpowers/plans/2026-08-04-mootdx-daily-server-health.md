# Mootdx Daily Server Health Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a standalone data-ops health check that selects a valid Mootdx daily-server pool and atomically persists its diagnostic configuration.

**Architecture:** Keep candidate discovery, bounded single-server probing, health selection, runtime-path/config handling, and atomic persistence in `src/data_ops/mootdx_daily_server_health.py`. The CLI delegates to this module. All external edges—clock, TCP connection, Mootdx-client factory, and filesystem target—remain injectable for deterministic tests.

**Tech Stack:** Python 3.13, pandas, mootdx 0.11.7, pytest, standard-library threading/socket/pathlib/json.

---

### Task 1: Establish the public contracts and candidate/runtime path helpers

**Files:**
- Create: `tests/test_data_ops/test_mootdx_daily_server_health.py`
- Create: `src/data_ops/mootdx_daily_server_health.py`

- [ ] **Step 1: Write failing tests for Mootdx HQ candidate conversion and runtime path resolution**

```python
def test_hq_servers_are_read_from_mootdx_host_list_and_deduplicated() -> None:
    hosts = [{"addr": "1.1.1.1", "port": 7709, "site": "one"}, {"addr": "1.1.1.1", "port": "7709", "site": "duplicate"}]
    assert discover_hq_servers(hosts) == [Server("1.1.1.1", 7709, "one")]


def test_runtime_path_uses_data_ops_runtime_dir_or_project_default(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATA_OPS_RUNTIME_DIR", str(tmp_path / "runtime"))
    assert runtime_config_path() == tmp_path / "runtime" / "mootdx_daily_servers.json"
```

- [ ] **Step 2: Run the tests to verify they fail because the module does not exist**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: collection fails with `ModuleNotFoundError`.

- [ ] **Step 3: Implement the smallest public types and helpers**

```python
@dataclass(frozen=True)
class Server:
    host: str
    port: int
    site: str


def discover_hq_servers(hosts: Iterable[Mapping[str, Any]]) -> list[Server]:
    # keep first valid addr/port/site record for every host:port


def runtime_config_path(*, environ: Mapping[str, str] | None = None) -> Path:
    # DATA_OPS_RUNTIME_DIR/mootdx_daily_servers.json, otherwise repository-root/runtime/...
```

- [ ] **Step 4: Run the contract tests to verify they pass**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: PASS.

### Task 2: Build and verify the bounded per-server business probe

**Files:**
- Modify: `tests/test_data_ops/test_mootdx_daily_server_health.py`
- Modify: `src/data_ops/mootdx_daily_server_health.py`

- [ ] **Step 1: Write failing tests for each acceptance outcome**

```python
def test_one_empty_daily_sample_remains_healthy() -> None: ...
def test_two_empty_daily_samples_reject_server() -> None: ...
def test_empty_quote_response_rejects_server() -> None: ...
def test_request_timeout_rejects_server() -> None: ...
def test_invalid_ohlcv_rejects_server() -> None: ...
```

Tests pass a fake TCP connector and fake client factory. The fake client returns pandas frames for the four sentinels, waits to trigger the bounded wrapper, or returns an invalid OHLCV row. Assertions inspect `status`, `failure_class`, `tcp`, `quotes`, each `daily_samples` item, `score`, and `latency_ms`.

- [ ] **Step 2: Run only the five new tests and verify expected failures**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: failures because `probe_server` and bounded probe behavior are absent.

- [ ] **Step 3: Implement one serial probe flow with hard timeout boundaries**

```python
def probe_server(server: Server, *, tcp_connect: TcpConnect, client_factory: ClientFactory, now: Clock, request_timeout_seconds: float = 3, server_timeout_seconds: float = 12) -> dict[str, Any]:
    # TCP, one batch quote call, then each five-bar daily call in sentinel order.
    # Record every phase and return a complete result; do not raise endpoint failures.


def run_bounded(operation: Callable[[], Any], timeout_seconds: float) -> Any:
    # daemon worker thread; raise TimeoutError if it remains alive.


def has_valid_ohlcv(frame: pd.DataFrame) -> bool:
    # validate one usable OHLCV row without sharing project adapter internals.
```

- [ ] **Step 4: Run the probe test file to verify all probe tests pass**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: PASS.

### Task 3: Select the pool and make unavailable state durable

**Files:**
- Modify: `tests/test_data_ops/test_mootdx_daily_server_health.py`
- Modify: `src/data_ops/mootdx_daily_server_health.py`

- [ ] **Step 1: Write failing tests for pool selection, expiry, and prior-pool preservation**

```python
def test_select_healthy_servers_orders_by_score_then_latency_and_keeps_five() -> None: ...
def test_failed_round_keeps_unexpired_previous_pool_but_marks_config_unavailable(tmp_path) -> None: ...
def test_expired_configuration_is_unavailable_and_cannot_supply_previous_pool(tmp_path) -> None: ...
```

- [ ] **Step 2: Run the new tests and verify expected failures**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: failures because selection/config construction is absent.

- [ ] **Step 3: Implement selection and configuration construction**

```python
def select_healthy_servers(results: Sequence[Mapping[str, Any]], *, checked_at: datetime) -> list[dict[str, Any]]:
    # sort (-score, latency_ms, host, port), add checked_at, keep five.


def read_valid_previous_pool(path: Path, *, now: datetime) -> list[dict[str, Any]]:
    # return only healthy_servers from valid, non-expired JSON.


def build_config(*, results: Sequence[Mapping[str, Any]], previous_pool: Sequence[Mapping[str, Any]], checked_at: datetime) -> dict[str, Any]:
    # fixed schema, 20-minute expiry, all_results, summary.available/reason.
```

- [ ] **Step 4: Run the probe/config test file to verify it passes**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: PASS.

### Task 4: Atomically write full rounds, provide bounded concurrency, and expose CLI

**Files:**
- Modify: `tests/test_data_ops/test_mootdx_daily_server_health.py`
- Modify: `src/data_ops/mootdx_daily_server_health.py`
- Create: `scripts/refresh_mootdx_daily_servers.py`

- [ ] **Step 1: Write failing tests for atomic write and full round orchestration**

```python
def test_write_config_uses_same_directory_temporary_file_and_atomic_replace(monkeypatch, tmp_path) -> None: ...
def test_refresh_writes_all_results_and_returns_nonzero_when_no_server_is_healthy(tmp_path) -> None: ...
```

The atomic test replaces the module's `os.replace` and asserts its source is a temporary sibling and its target is the requested JSON. The round test injects three-or-less worker behavior and all unhealthy probe results, then validates persisted diagnostics and return status.

- [ ] **Step 2: Run the tests and verify expected failures**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q`

Expected: failures because writer/orchestrator/CLI are absent.

- [ ] **Step 3: Implement persistence, max-three round orchestration, and CLI**

```python
def write_config_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    # mkdir, NamedTemporaryFile(dir=path.parent), json dump, flush/fsync, os.replace.


def refresh_daily_servers(*, output_path: Path | None = None, hosts: Iterable[Mapping[str, Any]] | None = None, ...) -> tuple[int, dict[str, Any]]:
    # retrieve mootdx.server.hosts["HQ"] only when hosts was not injected; ThreadPoolExecutor(max_workers=3).
```

CLI calls `refresh_daily_servers()`, prints a compact JSON summary, and exits with its returned code. It must not invoke `mootdx.server.bestip`, `config.setup`, database clients, or existing sync jobs.

- [ ] **Step 4: Run unit tests and CLI help**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q && uv run python scripts/refresh_mootdx_daily_servers.py --help`

Expected: tests pass and help exits 0 without a network call.

### Task 5: Document operational contract and run final checks

**Files:**
- Modify: `docs/notes/mootdx-data-source.md`

- [ ] **Step 1: Add a concise data-ops health-pool section**

Document `DATA_OPS_RUNTIME_DIR`, output filename/default, top-level and server fields, twenty-minute validity, stale/failed semantics, manual command, and that optional scheduling must run below the validity interval but is not installed by this change.

- [ ] **Step 2: Run required final verification**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py -q && uv run python scripts/refresh_mootdx_daily_servers.py --help && git diff --check`

Expected: all tests pass, CLI help exits 0, and diff check produces no output.

- [ ] **Step 3: Inspect scope and Git status**

Run: `git status --short && git diff --stat`

Expected: only the health module, script, tests, Mootdx documentation, design, and plan are changed/untracked. Do not stage, commit, push, deploy, or create a scheduler.

### Task 6: Register a durable data-ops health-check task

**Files:**
- Modify: `tests/test_data_ops/test_mootdx_daily_server_health.py`
- Modify: `tests/test_data_ops/test_handlers.py`
- Modify: `tests/test_data_ops/test_models.py`
- Modify: `src/data_ops/mootdx_daily_server_health.py`
- Modify: `src/data_ops/mootdx_tasks.py`
- Modify: `src/data_ops/handlers.py`
- Modify: `src/data_ops/runner.py`
- Modify: `docs/notes/mootdx-data-source.md`
- Modify: `docs/data_ops_runner_deployment.md`

- [ ] **Step 1: Write failing tests for completion-time expiry and the data-ops handler**

```python
def test_refresh_starts_ttl_after_probe_round_finishes(tmp_path) -> None: ...
def test_mootdx_daily_server_health_handler_returns_compact_audit_summary() -> None: ...
def test_mootdx_daily_server_health_handler_raises_when_round_is_unavailable() -> None: ...
```

- [ ] **Step 2: Run target tests and verify expected failures**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py tests/test_data_ops/test_handlers.py -q`

Expected: failures because the completion clock and handler are absent.

- [ ] **Step 3: Implement isolated handler and completion-time configuration expiry**

```python
def run_mootdx_daily_server_health(params, runner=refresh_daily_servers) -> dict[str, Any]:
    # Return only output path and summary. Raise RuntimeError with the compact
    # summary after writing the local JSON when no fresh healthy pool exists.
```

The task must call no market-data write function and must not include `all_results` in its returned audit payload.

- [ ] **Step 4: Register the task with the maintenance runner**

Add one enabled `MootdxTaskDefinition` with key `mootdx_daily_server_health`, schedule kind `interval`, `interval_seconds: 900`, `max_runtime_seconds: 720`, and `stale_after_seconds: 780`; map its handler separately from Mootdx sync definitions and include its key in `TASK_GROUPS["maintenance"]`.

- [ ] **Step 5: Run the data-ops test slice**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_models.py tests/test_data_ops/test_runner.py -q`

Expected: PASS.

- [ ] **Step 6: Document deployment environment and no-install boundary**

Document `DATA_OPS_RUNTIME_DIR`, the 15-minute task cadence, local JSON versus compact audit result, and that this change does not install/restart a runner or enable deployment itself.

- [ ] **Step 7: Run final checks**

Run: `uv run pytest tests/test_data_ops/test_mootdx_daily_server_health.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_models.py tests/test_data_ops/test_runner.py -q && git diff --check`

Expected: PASS and no whitespace errors; do not stage, commit, push, deploy, restart, or execute the runner.
