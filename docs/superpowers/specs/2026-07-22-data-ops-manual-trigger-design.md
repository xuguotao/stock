# Data Ops Manual Trigger Migration Design

## Goal

Make the independent data-ops runner the sole execution plane for formal manual data operations. The Web service becomes a persistent control and observation plane only.

## Current-state inventory

| Existing Web operation | Current execution path | Migration target |
| --- | --- | --- |
| 5-minute bar sync | `/api/data/sync-minute5` creates a Web `BackgroundTask` | `minute5_intraday_sync` manual trigger |
| 5-minute monitor | Web-owned `Minute5UpdateMonitor` thread | persisted `minute5_intraday_sync` `market_interval` config |
| Quote snapshot monitor | Web-owned `QuoteSnapshotMonitor` thread | persisted `quote_snapshot_capture` `market_interval` config |
| Daily maintenance | `/api/data/daily-maintenance` creates a Web `BackgroundTask` | `post_close_maintenance` manual trigger |
| Data-ops scheduler | Web-owned `DataOpsScheduler` thread | runner schedules `post_close_maintenance` |

The current live Web service reports all three Web-owned loops as stopped. The independent realtime, intraday, and maintenance runners are active.

## Architecture

`data_ops_task_config` remains the single control record per task. A manual request sets `manual_trigger=true`, `manual_triggered_at`, and a bounded `schedule_config.manual_override` object. A manual override can only contain fields declared for its target task; the Web API validates it before persisting and the repository clears it atomically with trigger consumption after the runner records a terminal run.

The runner merges the override only for that run, preserving the ordinary schedule configuration. It writes the normal started/progress/terminal heartbeat and run audit records. The Web reads the persisted task status and never invokes a sync runner, starts a monitor thread, or starts the deprecated scheduler.

## Parameter contract

| Task | Permitted single-run fields |
| --- | --- |
| `minute5_intraday_sync` | `trade_date`, `limit`, `symbols`, `include_st` |
| `quote_snapshot_capture` | `limit`, `include_st`, `chunk_size`, `timeout_seconds`, `quote_endpoint` |
| `post_close_maintenance` | no additional parameters |

Each value is validated by Pydantic at the API boundary. A manual request replaces an unconsumed override for the same task, making the latest explicit user request the sole persisted request. The request response identifies the queued task; the later runner run and heartbeat are the authoritative execution result.

## Compatibility and removal

The old endpoints remain for one release only as deprecated adapters:

- `/api/data/sync-minute5` accepts its existing payload and queues `minute5_intraday_sync`.
- `/api/data/daily-maintenance` queues `post_close_maintenance` only when its legacy options equal the runner-supported default; otherwise it returns HTTP 410 with the migration target.
- monitor and scheduler start/stop/run-once endpoints return HTTP 410 with a migration target; they cannot start a Web thread.

The frontend is migrated to task operations and will not call deprecated monitor, scheduler, or JobStore endpoints. Remove compatibility endpoints after the frontend and any documented callers use `/api/data/ops-tasks` exclusively for one release.

## Verification

Tests cover API persistence, override validation, repository cleanup, runner parameter merge, terminal run records, and heartbeats. The frontend is type-checked and production-built. A documented read-only SQL query verifies the configuration, latest run, and heartbeat chain without triggering a real job.
