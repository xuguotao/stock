"""ClickHouse repository for data operations task state."""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from typing import Any

from clickhouse_driver.errors import NetworkError

from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data_ops.models import (
    DataOpsTaskConfig,
    DataOpsManualRequest,
    DataOpsTaskStatus,
    RETIRED_TASK_KEYS,
    canonicalize_manual_override,
    decode_progress_message,
    default_task_configs,
    encode_progress_message,
    parse_schedule_config,
    scheduled_config_without_manual_override,
)
from src.data.mootdx_sync.clickhouse import assert_mootdx_stock_kline_schema_contract


class ClickHouseDataOpsRepository:
    def __init__(
        self,
        *,
        client: Any | None = None,
        host: str | None = None,
        user: str | None = None,
        password: str | None = None,
        database: str | None = None,
    ) -> None:
        self._source = None if client is not None else ClickHouseStockDataSource(host=host, user=user, password=password, database=database)
        self._client = client
        self._started_runs: dict[str, dict[str, Any]] = {}
        self._last_request_version = 0
        # clickhouse-driver.Client uses one socket and cannot execute concurrent queries.
        self._lock = threading.RLock()

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._source._client_instance()
        return self._client

    def _execute(self, query: str, params: Any = None):
        with self._lock:
            try:
                return self.client.execute(query, params)
            except (OSError, AttributeError, NetworkError):
                if self._source is None:
                    raise
                self._source._client = None
                self._client = None
                return self.client.execute(query, params)

    def ensure_tables(self) -> None:
        self._execute(
            """
            create table if not exists data_ops_task_config (
                task_key String,
                enabled UInt8,
                schedule_kind LowCardinality(String),
                schedule_config String,
                max_runtime_seconds UInt32,
                stale_after_seconds UInt32,
                manual_trigger UInt8,
                manual_triggered_at Nullable(DateTime),
                manual_request_id Nullable(String),
                request_version UInt64,
                updated_at DateTime
            )
            engine = ReplacingMergeTree(request_version)
            order by task_key
            """
        )

        self._execute(
            """
            create table if not exists data_ops_task_runs (
                run_id String,
                task_key String,
                status LowCardinality(String),
                started_at DateTime,
                finished_at Nullable(DateTime),
                duration_seconds Float64,
                result String,
                error String,
                manual_request_id Nullable(String),
                request_params String
            )
            engine = MergeTree
            partition by toYYYYMM(started_at)
            order by (task_key, started_at, run_id)
            """
        )
        self._execute("alter table data_ops_task_config add column if not exists manual_request_id Nullable(String)")
        self._execute("alter table data_ops_task_config add column if not exists request_version UInt64 default 0")
        self._execute("alter table data_ops_task_runs add column if not exists manual_request_id Nullable(String)")
        self._execute("alter table data_ops_task_runs add column if not exists request_params String default '{}'")
        self._execute(
            """
            create table if not exists data_ops_manual_requests (
                request_id String,
                task_key String,
                params String,
                requested_at DateTime,
                status LowCardinality(String),
                claimed_by Nullable(String),
                claimed_at Nullable(DateTime),
                run_id Nullable(String),
                consumed_at Nullable(DateTime),
                error String,
                request_version UInt64,
                updated_at DateTime
            )
            engine = ReplacingMergeTree(request_version)
            order by request_id
            """
        )

        self._execute("alter table data_ops_manual_requests add column if not exists request_version UInt64 default 0")
        self._execute(
            """
            create table if not exists data_ops_task_heartbeats (
                runner_id String,
                task_key String,
                heartbeat_at DateTime,
                status LowCardinality(String),
                message String
            )
            engine = ReplacingMergeTree(heartbeat_at)
            order by (runner_id, task_key)
            """
        )

    def assert_request_version_engine_compatibility(self) -> None:
        """Fail closed before consumption when an existing table keeps the old version key."""
        rows = self._execute(
            "select name, engine_full from system.tables "
            "where database = currentDatabase() "
            "and name in ('data_ops_task_config', 'data_ops_manual_requests')"
        )
        for name, engine_full in rows or []:
            if "ReplacingMergeTree(request_version)" not in str(engine_full).replace(" ", ""):
                raise RuntimeError(
                    f"{name} must use ReplacingMergeTree(request_version) before durable request consumption"
                )

    def assert_mootdx_kline_write_contract(self) -> None:
        """Verify the live raw-table shape before a daily Mootdx task consumes work."""
        assert_mootdx_stock_kline_schema_contract(self.client)

    def assert_baostock_write_contract(self) -> None:
        """Reject a Baostock task before its future source handler can run."""
        from src.data.baostock.clickhouse import assert_baostock_table_contract

        assert_baostock_table_contract(self.client, "baostock_ingestion_runs")

    def seed_default_configs(self, *, now: datetime | None = None) -> None:
        existing = {config.task_key: config for config in self.list_task_configs()}
        for config in default_task_configs():
            current = existing.get(config.task_key)
            if current is None:
                self.upsert_task_config(config, now=now)
                continue
            if _should_upgrade_default_config(current, config):
                self.upsert_task_config(
                    DataOpsTaskConfig(
                        task_key=current.task_key,
                        enabled=current.enabled,
                        schedule_kind=current.schedule_kind,
                        schedule_config={**config.schedule_config, **current.schedule_config},
                        max_runtime_seconds=current.max_runtime_seconds,
                        stale_after_seconds=current.stale_after_seconds,
                        manual_trigger=current.manual_trigger,
                        manual_triggered_at=current.manual_triggered_at,
                        manual_request_id=current.manual_request_id,
                        request_version=current.request_version,
                    ),
                    now=now,
                )

    def list_task_configs(self) -> list[DataOpsTaskConfig]:
        if hasattr(self.client, "configs"):
            return [_config_from_dict(row) for row in self.client.configs.values()]
        rows = self._execute(
            """
            select task_key, enabled, schedule_kind, schedule_config, max_runtime_seconds,
                   stale_after_seconds, manual_trigger, manual_triggered_at, manual_request_id, request_version, updated_at
            from data_ops_task_config final
            order by task_key
            """
        )
        return [
            DataOpsTaskConfig(
                task_key=str(row[0]),
                enabled=bool(row[1]),
                schedule_kind=str(row[2]),
                schedule_config=parse_schedule_config(row[3]),
                max_runtime_seconds=int(row[4]),
                stale_after_seconds=int(row[5]),
                manual_trigger=bool(row[6]),
                manual_triggered_at=row[7],
                manual_request_id=row[8],
                request_version=int(row[9] or 0),
                updated_at=row[10],
            )
            for row in rows
            if str(row[0]) not in RETIRED_TASK_KEYS
        ]

    def upsert_task_config(self, config: DataOpsTaskConfig, *, now: datetime | None = None) -> None:
        updated_at = now or datetime.now()
        request_version = self._next_request_version(config.request_version)
        row = {
            "task_key": config.task_key,
            "enabled": config.enabled,
            "schedule_kind": config.schedule_kind,
            "schedule_config": config.schedule_config_json,
            "max_runtime_seconds": config.max_runtime_seconds,
            "stale_after_seconds": config.stale_after_seconds,
            "manual_trigger": config.manual_trigger,
            "manual_triggered_at": config.manual_triggered_at,
            "manual_request_id": config.manual_request_id,
            "request_version": request_version,
            "updated_at": updated_at,
        }
        if hasattr(self.client, "configs"):
            self.client.configs[config.task_key] = row
            return
        self._execute(
            """
            insert into data_ops_task_config
            (task_key, enabled, schedule_kind, schedule_config, max_runtime_seconds,
             stale_after_seconds, manual_trigger, manual_triggered_at, manual_request_id, request_version, updated_at)
            values
            """,
            [(
                row["task_key"],
                int(row["enabled"]),
                row["schedule_kind"],
                row["schedule_config"],
                int(row["max_runtime_seconds"]),
                int(row["stale_after_seconds"]),
                int(row["manual_trigger"]),
                row["manual_triggered_at"],
                row["manual_request_id"],
                row["request_version"],
                row["updated_at"],
            )],
        )

    def request_manual_run(
        self,
        task_key: str,
        *,
        manual_override: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> str:
        # This process-local lock protects fake/in-process repositories. ClickHouse's
        # ReplacingMergeTree has no cross-process compare-and-swap, so callers must
        # still treat the request ID as an optimistic matching token on consumption.
        with self._lock:
            config = self._get_config(task_key)
            schedule_config = scheduled_config_without_manual_override(config.schedule_config)
            params = canonicalize_manual_override(manual_override or {})
            if task_key == "mootdx_daily_kline_reconcile":
                active_request = self._find_active_manual_request(task_key, params)
                if active_request is not None:
                    return active_request.request_id
            manual_request_id = uuid.uuid4().hex
            requested_at = now or datetime.now()
            self._upsert_manual_request(
                DataOpsManualRequest(
                    request_id=manual_request_id,
                    task_key=task_key,
                    params=params,
                    requested_at=requested_at,
                    status="pending",
                    request_version=0,
                ),
                now=requested_at,
            )
            self.upsert_task_config(
                DataOpsTaskConfig(
                    task_key=config.task_key,
                    enabled=config.enabled,
                    schedule_kind=config.schedule_kind,
                    schedule_config=schedule_config,
                    max_runtime_seconds=config.max_runtime_seconds,
                    stale_after_seconds=config.stale_after_seconds,
                    manual_trigger=True,
                    manual_triggered_at=requested_at,
                    manual_request_id=manual_request_id,
                    request_version=config.request_version,
                ),
                now=now,
            )
            return manual_request_id

    def _find_active_manual_request(
        self,
        task_key: str,
        params: dict[str, Any],
    ) -> DataOpsManualRequest | None:
        """Return the existing pending/running request with exactly these parameters.

        Reconcile requests are deliberately scoped to a single trade date.  Reusing
        an active request keeps a repeated browser submission traceable to the same
        durable request instead of enqueueing a second write for that date.
        """
        if hasattr(self.client, "manual_requests"):
            rows = [
                _manual_request_from_dict(row)
                for row in self.client.manual_requests.values()
                if (
                    row["task_key"] == task_key
                    and row["status"] in {"pending", "running"}
                    and canonicalize_manual_override(row["params"]) == params
                )
            ]
            return min(rows, key=lambda item: (item.requested_at, item.request_version, item.request_id)) if rows else None

        rows = self._execute(
            """
            select request_id, task_key, params, requested_at, status, claimed_by, claimed_at,
                   run_id, consumed_at, error, request_version
            from data_ops_manual_requests final
            where task_key = %(task_key)s
              and params = %(params)s
              and status in ('pending', 'running')
            order by requested_at asc, request_version asc, request_id asc
            limit 1
            """,
            {
                "task_key": task_key,
                "params": json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            },
        )
        return _manual_request_from_row(rows[0]) if rows else None

    def next_pending_manual_request(self, task_key: str) -> DataOpsManualRequest | None:
        if hasattr(self.client, "manual_requests"):
            rows = [
                _manual_request_from_dict(row)
                for row in self.client.manual_requests.values()
                if row["task_key"] == task_key and row["status"] == "pending"
            ]
            return min(rows, key=lambda item: (item.requested_at, item.request_version, item.request_id)) if rows else None
        rows = self._execute(
            """
            select request_id, task_key, params, requested_at, status, claimed_by, claimed_at,
                   run_id, consumed_at, error, request_version
            from data_ops_manual_requests final
            where task_key = %(task_key)s and status = 'pending'
            order by requested_at asc, request_version asc, request_id asc
            limit 1
            """,
            {"task_key": task_key},
        )
        return _manual_request_from_row(rows[0]) if rows else None

    def claim_next_manual_request(self, task_key: str, runner_id: str, *, now: datetime | None = None) -> DataOpsManualRequest | None:
        """Claim one durable request locally.

        Operational constraint: exactly one configured runner consumes each task key.
        ClickHouse ReplacingMergeTree is durable audit storage, not multi-consumer
        compare-and-swap claim storage; cross-process claims are therefore optimistic.
        """
        with self._lock:
            request = self.next_pending_manual_request(task_key)
            if request is None:
                return None
            claimed_at = now or datetime.now()
            claimed = DataOpsManualRequest(
                request_id=request.request_id,
                task_key=request.task_key,
                params=request.params,
                requested_at=request.requested_at,
                status="running",
                claimed_by=runner_id,
                claimed_at=claimed_at,
                request_version=request.request_version,
            )
            request_version = self._upsert_manual_request(claimed, now=claimed_at)
            return DataOpsManualRequest(
                request_id=claimed.request_id,
                task_key=claimed.task_key,
                params=claimed.params,
                requested_at=claimed.requested_at,
                status=claimed.status,
                claimed_by=claimed.claimed_by,
                claimed_at=claimed.claimed_at,
                request_version=request_version,
            )

    def complete_manual_request(
        self,
        request_id: str,
        *,
        status: str,
        run_id: str,
        error: str,
        now: datetime | None = None,
    ) -> None:
        if status not in {"success", "failed"}:
            raise ValueError("manual request completion status must be success or failed")
        with self._lock:
            request = self._get_manual_request(request_id)
            completed_at = now or datetime.now()
            self._upsert_manual_request(
                DataOpsManualRequest(
                    request_id=request.request_id,
                    task_key=request.task_key,
                    params=request.params,
                    requested_at=request.requested_at,
                    status=status,
                    claimed_by=request.claimed_by,
                    claimed_at=request.claimed_at,
                    run_id=run_id,
                    consumed_at=completed_at,
                    error=error,
                    request_version=request.request_version,
                ),
                now=completed_at,
            )
            self._reconcile_manual_trigger(request.task_key, now=completed_at)

    def _upsert_manual_request(self, request: DataOpsManualRequest, *, now: datetime | None = None) -> int:
        request_version = self._next_request_version(request.request_version)
        row = {
            "request_id": request.request_id,
            "task_key": request.task_key,
            "params": canonicalize_manual_override(request.params),
            "requested_at": request.requested_at,
            "status": request.status,
            "claimed_by": request.claimed_by,
            "claimed_at": request.claimed_at,
            "run_id": request.run_id,
            "consumed_at": request.consumed_at,
            "error": request.error,
            "request_version": request_version,
            "updated_at": now or datetime.now(),
        }
        if hasattr(self.client, "manual_requests"):
            self.client.manual_requests[request.request_id] = row
            return request_version
        self._execute(
            """
            insert into data_ops_manual_requests
            (request_id, task_key, params, requested_at, status, claimed_by, claimed_at,
             run_id, consumed_at, error, request_version, updated_at)
            values
            """,
            [(
                row["request_id"], row["task_key"], json.dumps(row["params"], ensure_ascii=False),
                row["requested_at"], row["status"], row["claimed_by"], row["claimed_at"],
                row["run_id"], row["consumed_at"], row["error"], row["request_version"], row["updated_at"],
            )],
        )
        return request_version

    def _get_manual_request(self, request_id: str) -> DataOpsManualRequest:
        if hasattr(self.client, "manual_requests"):
            return _manual_request_from_dict(self.client.manual_requests[request_id])
        rows = self._execute(
            """
            select request_id, task_key, params, requested_at, status, claimed_by, claimed_at,
                   run_id, consumed_at, error, request_version
            from data_ops_manual_requests final
            where request_id = %(request_id)s
            limit 1
            """,
            {"request_id": request_id},
        )
        if not rows:
            raise KeyError(request_id)
        return _manual_request_from_row(rows[0])

    def manual_request_lifecycle(self, request_id: str) -> dict[str, Any]:
        """Return one durable request with its own run and runner heartbeat."""
        request = self._get_manual_request(request_id)
        if hasattr(self.client, "runs"):
            rows = [row for row in self.client.runs.values() if row.get("manual_request_id") == request_id]
            run = max(rows, key=lambda row: row["started_at"]) if rows else None
        else:
            rows = self._execute(
                """
                select run_id, task_key, status, started_at, finished_at, duration_seconds, result, error,
                       manual_request_id, request_params
                from data_ops_task_runs
                where manual_request_id = %(request_id)s
                order by started_at desc, isNull(finished_at) asc, finished_at desc
                limit 1
                """,
                {"request_id": request_id},
            )
            run = _run_from_row(rows[0]) if rows else None
        if request.status != "running" or run is None or request.claimed_by is None:
            heartbeat = None
        elif hasattr(self.client, "heartbeats"):
            rows = [
                row for (runner_id, task_key), row in self.client.heartbeats.items()
                if task_key == request.task_key and runner_id == request.claimed_by and row["heartbeat_at"] >= run["started_at"]
            ]
            heartbeat = max(rows, key=lambda row: row["heartbeat_at"]) if rows else None
        else:
            runner_id = request.claimed_by
            rows = self._execute(
                """
                select runner_id, task_key, heartbeat_at, status, message
                from data_ops_task_heartbeats final
                where task_key = %(task_key)s and runner_id = %(runner_id)s and heartbeat_at >= %(started_at)s
                order by heartbeat_at desc
                limit 1
                """,
                {"task_key": request.task_key, "runner_id": runner_id, "started_at": run["started_at"]},
            )
            heartbeat = ({"runner_id": rows[0][0], "task_key": rows[0][1], "heartbeat_at": rows[0][2], "status": rows[0][3], "message": rows[0][4]} if rows else None)
        return {"request": request, "run": run, "heartbeat": heartbeat}

    def _reconcile_manual_trigger(self, task_key: str, *, now: datetime) -> None:
        """Mirror durable pending work into config; runner always reads the request table as authority."""
        pending = self.next_pending_manual_request(task_key)
        config = self._get_config(task_key)
        self.upsert_task_config(
            DataOpsTaskConfig(
                task_key=config.task_key,
                enabled=config.enabled,
                schedule_kind=config.schedule_kind,
                schedule_config=scheduled_config_without_manual_override(config.schedule_config),
                max_runtime_seconds=config.max_runtime_seconds,
                stale_after_seconds=config.stale_after_seconds,
                manual_trigger=pending is not None,
                manual_triggered_at=pending.requested_at if pending else None,
                manual_request_id=pending.request_id if pending else None,
                request_version=config.request_version,
            ),
            now=now,
        )

    def _next_request_version(self, previous_version: int = 0) -> int:
        """Produce an in-process strictly increasing ReplacingMergeTree version."""
        candidate = max(time.time_ns(), int(previous_version) + 1)
        self._last_request_version = max(self._last_request_version + 1, candidate)
        return self._last_request_version

    def consume_manual_trigger(
        self,
        task_key: str,
        *,
        manual_request_id: str | None,
        now: datetime | None = None,
    ) -> bool:
        """Deprecated unsafe config-only consumption path.

        A config row is merely a mirror of durable manual requests. Clearing it here
        could hide a request inserted by another process, so only
        ``complete_manual_request`` may reconcile the mirror after terminal audit.
        """
        del task_key, manual_request_id, now
        return False

    def start_run(
        self,
        task_key: str,
        runner_id: str,
        *,
        manual_request_id: str | None = None,
        request_params: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> str:
        run_id = uuid.uuid4().hex
        started_at = now or datetime.now()
        row = {
            "run_id": run_id,
            "task_key": task_key,
            "status": "running",
            "started_at": started_at,
            "finished_at": None,
            "duration_seconds": 0.0,
            "result": "{}",
            "error": "",
            "manual_request_id": manual_request_id,
            "request_params": canonicalize_manual_override(request_params or {}),
        }
        if hasattr(self.client, "runs"):
            self.client.runs[run_id] = row
            return run_id
        self._started_runs[run_id] = row
        self._execute(
            """
            insert into data_ops_task_runs
            (run_id, task_key, status, started_at, finished_at, duration_seconds, result, error,
             manual_request_id, request_params)
            values
            """,
            [
                (
                    row["run_id"], row["task_key"], row["status"], row["started_at"], row["finished_at"],
                    row["duration_seconds"], row["result"], row["error"], row["manual_request_id"],
                    json.dumps(row["request_params"], ensure_ascii=False, default=str),
                )
            ],
        )
        return run_id

    def finish_run(
        self,
        run_id: str,
        status: str,
        result: dict[str, Any],
        error: str,
        *,
        now: datetime | None = None,
    ) -> None:
        finished_at = now or datetime.now()
        if hasattr(self.client, "runs"):
            row = self.client.runs[run_id]
            row["status"] = status
            row["finished_at"] = finished_at
            row["duration_seconds"] = (finished_at - row["started_at"]).total_seconds()
            row["result"] = result
            row["error"] = error
            return
        # ClickHouse rows are append-only for run completion.
        running = self._run_row(run_id)
        started_at = running.get("started_at") or finished_at
        self._execute(
            """
            insert into data_ops_task_runs
            (run_id, task_key, status, started_at, finished_at, duration_seconds, result, error,
             manual_request_id, request_params)
            values
            """,
            [(
                run_id,
                running.get("task_key", ""),
                status,
                started_at,
                finished_at,
                (finished_at - started_at).total_seconds(),
                json.dumps(result, ensure_ascii=False, default=str),
                error,
                running.get("manual_request_id"),
                json.dumps(running.get("request_params") or {}, ensure_ascii=False, default=str),
            )],
        )

    def write_heartbeat(
        self,
        runner_id: str,
        task_key: str,
        status: str,
        message: str,
        *,
        now: datetime | None = None,
    ) -> None:
        heartbeat_at = now or datetime.now()
        row = {
            "runner_id": runner_id,
            "task_key": task_key,
            "heartbeat_at": heartbeat_at,
            "status": status,
            "message": message,
        }
        if hasattr(self.client, "heartbeats"):
            self.client.heartbeats[(runner_id, task_key)] = row
            return
        self._execute(
            """
            insert into data_ops_task_heartbeats
            (runner_id, task_key, heartbeat_at, status, message)
            values
            """,
            [(runner_id, task_key, heartbeat_at, status, message)],
        )

    def mark_task_interrupted(
        self,
        task_key: str,
        runner_id: str,
        message: str,
        *,
        now: datetime | None = None,
    ) -> None:
        interrupted_at = now or datetime.now()
        latest_run = self._latest_run(task_key)
        if latest_run and str(latest_run.get("status")) == "running":
            self.finish_run(latest_run["run_id"], "failed", {}, message, now=interrupted_at)
            if latest_run.get("manual_request_id"):
                self.complete_manual_request(
                    str(latest_run["manual_request_id"]),
                    status="failed",
                    run_id=latest_run["run_id"],
                    error=message,
                    now=interrupted_at,
                )
        self.write_heartbeat(
            runner_id,
            task_key,
            "failed",
            encode_progress_message(percent=100, stage="interrupted", message=message),
            now=interrupted_at,
        )

    def list_task_statuses(self, *, now: datetime | None = None) -> list[DataOpsTaskStatus]:
        current = now or datetime.now()
        statuses = []
        for config in self.list_task_configs():
            latest_run = self._latest_run(config.task_key)
            heartbeat = self._latest_heartbeat(config.task_key)
            status = "disabled" if not config.enabled else "idle"
            if latest_run:
                status = str(latest_run["status"])
            heartbeat_at = heartbeat.get("heartbeat_at") if heartbeat else None
            heartbeat_status = str(heartbeat.get("status") or "") if heartbeat else ""
            if heartbeat_status == "running":
                status = "running"
            elif status == "running" and heartbeat_status in {"failed", "success", "skipped"}:
                status = heartbeat_status
            if config.manual_trigger and status != "running":
                status = "queued"
            if (
                status == "running"
                and heartbeat_at
                and (current - heartbeat_at).total_seconds() > config.stale_after_seconds
            ):
                status = "stale"
            progress = decode_progress_message(heartbeat.get("message") if heartbeat else None)
            latest_error = str(latest_run.get("error") or "") if latest_run else ""
            latest_result = _decode_result(latest_run.get("result")) if latest_run else None
            if status == "running" and heartbeat_status == "running":
                latest_error = ""
                latest_result = {}
            if status == "failed" and heartbeat_status == "failed" and not latest_error:
                latest_error = str(progress.get("message") or heartbeat.get("message") or "")
            statuses.append(
                DataOpsTaskStatus(
                    task_key=config.task_key,
                    enabled=config.enabled,
                    status=status,
                    schedule_kind=config.schedule_kind,
                    schedule_config=config.schedule_config,
                    max_runtime_seconds=config.max_runtime_seconds,
                    stale_after_seconds=config.stale_after_seconds,
                    last_started_at=latest_run.get("started_at") if latest_run else None,
                    last_finished_at=latest_run.get("finished_at") if latest_run else None,
                    last_result=latest_result,
                    last_error=latest_error,
                    heartbeat_at=heartbeat_at,
                    runner_id=heartbeat.get("runner_id") if heartbeat else None,
                    progress_percent=_int_or_none(progress.get("percent")),
                    progress_stage=str(progress.get("stage")) if progress.get("stage") is not None else None,
                    progress_message=str(progress.get("message")) if progress.get("message") is not None else None,
                    progress_processed=_int_or_none(progress.get("processed")),
                    progress_total=_int_or_none(progress.get("total")),
                )
            )
        return statuses

    def list_task_runs(self, task_key: str, *, limit: int) -> list[dict[str, Any]]:
        """Return the most recently started runs for one configured task."""
        if hasattr(self.client, "runs"):
            rows = [row for row in self.client.runs.values() if row["task_key"] == task_key]
            rows.sort(key=lambda row: row["started_at"], reverse=True)
            return [_run_from_dict(row) for row in rows[:limit]]
        rows = self._execute(
            """
            select run_id,
                   tupleElement(run, 1) as task_key,
                   tupleElement(run, 2) as status,
                   tupleElement(run, 3) as started_at,
                   tupleElement(run, 4) as finished_at,
                   tupleElement(run, 5) as duration_seconds,
                   tupleElement(run, 6) as result,
                   tupleElement(run, 7) as error,
                   tupleElement(run, 8) as manual_request_id,
                   tupleElement(run, 9) as request_params
            from (
                select run_id,
                       argMax(
                           tuple(task_key, status, started_at, finished_at, duration_seconds, result, error,
                                 manual_request_id, request_params),
                           tuple(isNotNull(finished_at), finished_at)
                       ) as run
                from data_ops_task_runs
                where task_key = %(task_key)s
                group by run_id
            )
            order by started_at desc
            limit %(limit)s
            """,
            {"task_key": task_key, "limit": limit},
        )
        return [_run_from_dict(_run_from_row(row)) for row in rows]

    def _get_config(self, task_key: str) -> DataOpsTaskConfig:
        for config in self.list_task_configs():
            if config.task_key == task_key:
                return config
        raise KeyError(task_key)

    def _latest_fake_run(self, task_key: str) -> dict[str, Any] | None:
        if not hasattr(self.client, "runs"):
            return None
        rows = [row for row in self.client.runs.values() if row["task_key"] == task_key]
        return max(rows, key=lambda row: row["started_at"]) if rows else None

    def _latest_fake_heartbeat(self, task_key: str) -> dict[str, Any] | None:
        if not hasattr(self.client, "heartbeats"):
            return None
        rows = [row for (_runner, key), row in self.client.heartbeats.items() if key == task_key]
        return max(rows, key=lambda row: row["heartbeat_at"]) if rows else None

    def _latest_run(self, task_key: str) -> dict[str, Any] | None:
        if hasattr(self.client, "runs"):
            return self._latest_fake_run(task_key)
        rows = self._execute(
            """
            select run_id, task_key, status, started_at, finished_at, duration_seconds, result, error,
                   manual_request_id, request_params
            from data_ops_task_runs
            where task_key = %(task_key)s
            order by started_at desc, isNull(finished_at) asc, finished_at desc
            limit 1
            """,
            {"task_key": task_key},
        )
        if not rows:
            return None
        row = rows[0]
        return _run_from_row(row)

    def _latest_heartbeat(self, task_key: str) -> dict[str, Any] | None:
        if hasattr(self.client, "heartbeats"):
            return self._latest_fake_heartbeat(task_key)
        rows = self._execute(
            """
            select runner_id, task_key, heartbeat_at, status, message
            from data_ops_task_heartbeats final
            where task_key = %(task_key)s
            order by heartbeat_at desc
            limit 1
            """,
            {"task_key": task_key},
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "runner_id": row[0],
            "task_key": row[1],
            "heartbeat_at": row[2],
            "status": row[3],
            "message": row[4],
        }

    def _run_row(self, run_id: str) -> dict[str, Any]:
        if hasattr(self.client, "runs"):
            return self.client.runs[run_id]
        if run_id in self._started_runs:
            return self._started_runs[run_id]
        rows = self._execute(
            """
            select run_id, task_key, status, started_at, finished_at, duration_seconds, result, error,
                   manual_request_id, request_params
            from data_ops_task_runs
            where run_id = %(run_id)s
            order by (task_key = '') asc, isNull(finished_at) asc, finished_at desc
            limit 1
            """,
            {"run_id": run_id},
        )
        if not rows:
            return {}
        row = rows[0]
        return _run_from_row(row)


def _config_from_dict(row: dict[str, Any]) -> DataOpsTaskConfig:
    return DataOpsTaskConfig(
        task_key=str(row["task_key"]),
        enabled=bool(row["enabled"]),
        schedule_kind=str(row["schedule_kind"]),
        schedule_config=parse_schedule_config(row["schedule_config"]),
        max_runtime_seconds=int(row["max_runtime_seconds"]),
        stale_after_seconds=int(row["stale_after_seconds"]),
        manual_trigger=bool(row["manual_trigger"]),
        manual_triggered_at=row.get("manual_triggered_at"),
        manual_request_id=row.get("manual_request_id"),
        request_version=int(row.get("request_version") or 0),
        updated_at=row.get("updated_at"),
    )


def _manual_request_from_dict(row: dict[str, Any]) -> DataOpsManualRequest:
    return DataOpsManualRequest(
        request_id=str(row["request_id"]),
        task_key=str(row["task_key"]),
        params=canonicalize_manual_override(row.get("params") or {}),
        requested_at=row["requested_at"],
        status=str(row["status"]),
        claimed_by=row.get("claimed_by"),
        claimed_at=row.get("claimed_at"),
        run_id=row.get("run_id"),
        consumed_at=row.get("consumed_at"),
        error=str(row.get("error") or ""),
        request_version=int(row.get("request_version") or 0),
    )


def _manual_request_from_row(row: tuple[Any, ...]) -> DataOpsManualRequest:
    return DataOpsManualRequest(
        request_id=str(row[0]),
        task_key=str(row[1]),
        params=_decode_result(row[2]),
        requested_at=row[3],
        status=str(row[4]),
        claimed_by=row[5],
        claimed_at=row[6],
        run_id=row[7],
        consumed_at=row[8],
        error=str(row[9] or ""),
        request_version=int(row[10] or 0) if len(row) > 10 else 0,
    )


def _run_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    """Decode both current rows and pre-migration rows without losing run history."""
    return {
        "run_id": row[0],
        "task_key": row[1],
        "status": row[2],
        "started_at": row[3],
        "finished_at": row[4],
        "duration_seconds": row[5],
        "result": row[6],
        "error": row[7],
        "manual_request_id": row[8] if len(row) > 8 else None,
        "request_params": _decode_result(row[9]) if len(row) > 9 else {},
    }


def _run_from_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": row["run_id"],
        "task_key": row["task_key"],
        "status": row["status"],
        "started_at": row["started_at"],
        "finished_at": row.get("finished_at"),
        "duration_seconds": row.get("duration_seconds", 0.0),
        "result": _decode_result(row.get("result")),
        "error": row.get("error") or "",
        "manual_request_id": row.get("manual_request_id"),
        "request_params": _decode_result(row.get("request_params")),
    }


def _decode_result(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return {"raw": str(value)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _should_upgrade_default_config(current: DataOpsTaskConfig, default: DataOpsTaskConfig) -> bool:
    if (
        current.task_key == "stock_readiness_snapshot"
        and current.schedule_config == {"time": "15:40"}
        and default.schedule_config != current.schedule_config
    ):
        return True
    return (
        current.task_key in {
            "mootdx_stock_catalog_sync",
            "mootdx_daily_kline_sync",
            "mootdx_daily_kline_reconcile",
            "mootdx_xdxr_sync",
        }
        and any(key not in current.schedule_config for key in ("rate_limit", "timeout", "bestip"))
    )
