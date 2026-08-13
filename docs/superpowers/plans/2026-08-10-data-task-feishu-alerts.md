# Data Task Feishu Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send one Feishu group message when a scheduled data task fails or is marked interrupted after a heartbeat timeout.

**Architecture:** A small notifier owns the `lark-cli` subprocess call and never raises into the scheduler. The existing `DataOpsRunner` invokes it at its two terminal exception paths. Runtime configuration controls whether notification is enabled and where it is sent.

**Tech Stack:** Python, pytest, existing `DataOpsRunner`, local `lark-cli`.

---

### Task 1: Notification adapter

**Files:**
- Create: `src/data_ops/notifications.py`
- Create: `tests/test_data_ops/test_notifications.py`

- [ ] **Step 1: Write failing tests**

```python
def test_send_failure_alert_uses_lark_cli_when_chat_is_configured():
    calls = []
    notifier = LarkCliNotifier(chat_id="oc_test", runner=lambda args: calls.append(args))
    notifier.send_task_alert(task_key="daily", task_label="日线", reason="连接失败", occurred_at=datetime(2026, 8, 10, 10, 0))
    assert calls[0][:4] == ["lark-cli", "im", "+messages-send", "--as"]

def test_missing_chat_id_does_not_run_external_command():
    notifier = LarkCliNotifier(chat_id="", runner=lambda _args: pytest.fail("must not run"))
    notifier.send_task_alert(task_key="daily", task_label="日线", reason="连接失败", occurred_at=datetime.now())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest -q tests/test_data_ops/test_notifications.py`

Expected: failure because `src.data_ops.notifications` does not exist.

- [ ] **Step 3: Implement the notifier**

```python
class LarkCliNotifier:
    def send_task_alert(self, *, task_key: str, task_label: str, reason: str, occurred_at: datetime) -> None:
        # invoke lark-cli with bot/chat configuration; catch and log all failures
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest -q tests/test_data_ops/test_notifications.py`

Expected: pass.

### Task 2: Runner integration and configuration

**Files:**
- Modify: `src/data_ops/config.py`
- Modify: `src/data_ops/runner.py`
- Modify: `.env.example`
- Modify: `tests/test_data_ops/test_config.py`
- Modify: `tests/test_data_ops/test_runner.py`

- [ ] **Step 1: Write failing runner tests**

```python
def test_runner_notifies_after_task_failure():
    alerts = []
    runner = DataOpsRunner(..., notifier=lambda **payload: alerts.append(payload))
    runner.run_once()
    assert alerts[0]["reason"] == "source unavailable"

def test_runner_notifies_when_stale_task_is_interrupted():
    alerts = []
    runner = DataOpsRunner(..., notifier=lambda **payload: alerts.append(payload))
    runner.run_once()
    assert "心跳超时" in alerts[0]["reason"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest -q tests/test_data_ops/test_runner.py tests/test_data_ops/test_config.py`

Expected: failure because Runner does not accept or invoke a notifier.

- [ ] **Step 3: Implement the smallest integration**

```python
class DataOpsRunner:
    def __init__(..., notifier: Callable[..., None] | None = None):
        self.notifier = notifier or (lambda **_payload: None)
```

Call the notifier immediately after the existing failure audit write and immediately after the existing stale interruption write. Build the production notifier from `DataOpsRuntimeConfig` in `main`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest -q tests/test_data_ops/test_runner.py tests/test_data_ops/test_config.py tests/test_data_ops/test_notifications.py`

Expected: pass.

### Task 3: Plain-language task inventory

**Files:**
- Create: `docs/data-task-inventory.md`

- [ ] **Step 1: Document every enabled scheduled task**

List each task's Chinese name, schedule, simple description, where it writes or checks data, and that it has Feishu coverage for failure and timeout.

- [ ] **Step 2: Document exclusions**

State that manual-only repair/backfill scripts are not covered by this implementation.

- [ ] **Step 3: Verify task inventory matches configuration**

Run: `python -c "from src.data_ops.models import default_task_configs; print('\\n'.join(c.task_key for c in default_task_configs() if c.enabled and c.schedule_kind != 'manual'))"`

Expected: every printed task is present in `docs/data-task-inventory.md`.

### Task 4: Final verification

**Files:**
- Test: `tests/test_data_ops/test_notifications.py`
- Test: `tests/test_data_ops/test_runner.py`
- Test: `tests/test_data_ops/test_config.py`

- [ ] **Step 1: Run focused test suite**

Run: `python -m pytest -q tests/test_data_ops/test_notifications.py tests/test_data_ops/test_runner.py tests/test_data_ops/test_config.py`

Expected: all tests pass.

- [ ] **Step 2: Check patch formatting**

Run: `git diff --check`

Expected: no output and exit code 0.
