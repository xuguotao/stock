# Data Ops Manual Trigger Migration Design

## Goal

Make the independent data-ops runner the sole execution plane for formal manual data operations. The Web service becomes a persistent control and observation plane only.

## Current-state inventory

| Existing Web operation | Current execution path | Migration target |
| --- | --- | --- |
| 5-minute bar sync | `/api/data/sync-minute5` compatibility adapter | `minute5_intraday_sync` manual trigger |
| 5-minute monitor | Web-owned `Minute5UpdateMonitor` thread | persisted `minute5_intraday_sync` `market_interval` config |
| Quote snapshot monitor | Web-owned `QuoteSnapshotMonitor` thread | persisted `quote_snapshot_capture` `market_interval` config |
| Daily maintenance | `/api/data/daily-maintenance` compatibility adapter | `post_close_maintenance` manual trigger |
| Data-ops scheduler | Web-owned `DataOpsScheduler` thread | runner schedules `post_close_maintenance` |
| 5-minute quality repair | Web `BackgroundTask` repair endpoints | `minute5_quality_repair` manual trigger |
| Data-health repair | Web `BackgroundTask` repair endpoint | `data_health_repair` manual trigger |

The current live Web service reports all three Web-owned loops as stopped. The independent realtime, intraday, and maintenance runners are active.

## Architecture

`data_ops_task_config` remains the per-task control mirror. A manual request creates an immutable `data_ops_manual_requests` record (`request_id`, bounded params, requested time and lifecycle status) and mirrors the oldest pending request into `manual_trigger=true`, `manual_triggered_at`, and `manual_request_id`. A manual override can only contain fields declared for its target task; the Web API validates it before persisting.

The runner consumes the durable request in order, merges its override only for that run, and writes its `request_id` and params into the normal started/progress/terminal heartbeat and run audit records. After terminal audit it marks that request `success` or `failed` and reconciles the config mirror to the next pending request. The Web reads persisted task status and never invokes a sync runner, starts a monitor thread, or starts the deprecated scheduler. Each task key has exactly one runner consumer in the current deployment; task groups may run in parallel but do not compete for the same task.

## Parameter contract

| Task | Permitted single-run fields |
| --- | --- |
| `minute5_intraday_sync` | `trade_date`, `limit`, `symbols`, `include_st` |
| `quote_snapshot_capture` | `limit`, `include_st`, `chunk_size`, `timeout_seconds`, `quote_endpoint` |
| `post_close_maintenance` | no additional parameters |
| `minute5_quality_repair` | `repair_kind`, `trade_date`, `symbols`, `mode`, `limit` |
| `data_health_repair` | `action_keys` |

Each value is validated by Pydantic at the API boundary. Each click creates a distinct durable request, so repeated clicks cannot overwrite an unconsumed parameter set. The request response identifies the queued task and request ID; the later runner run and heartbeat are the authoritative execution result.

## Compatibility and removal

The old endpoints remain for one release only as deprecated adapters:

- `/api/data/sync-minute5` accepts its existing payload and queues `minute5_intraday_sync`.
- `/api/data/daily-maintenance` always returns HTTP 410 with the `post_close_maintenance` task API migration target.
- monitor and scheduler start/stop/run-once endpoints return HTTP 410 with a migration target; they cannot start a Web thread.

The frontend is migrated to task operations and will not call deprecated monitor, scheduler, or JobStore endpoints. Remove compatibility endpoints after the frontend and any documented callers use `/api/data/ops-tasks` exclusively for one release.

## Verification

Tests cover API persistence, override validation, durable request lifecycle, runner parameter merge, terminal run records, and heartbeats. The frontend is type-checked and production-built. A documented read-only SQL query verifies a request, its config mirror, run, and heartbeat chain without triggering a real job.
