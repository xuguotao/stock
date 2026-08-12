"""Standalone data operations runner."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from time import perf_counter, sleep
from typing import Any, Callable

from src.data_ops.config import load_data_ops_config
from src.data_ops.handlers import TaskHandler, build_default_handlers
from src.data_ops.mootdx_tasks import MOOTDX_TASK_KEYS
from src.data_ops.baostock_tasks import BAOSTOCK_TASK_KEYS
from src.data_ops.models import (
    encode_progress_message,
    canonicalize_manual_override,
    manual_override_for_task,
    scheduled_config_without_manual_override,
)
from src.data_ops.repository import ClickHouseDataOpsRepository
from src.data_ops.notifications import LarkCliNotifier
from src.data_ops.scheduler import should_run_task
from src.trading.scheduler import TradingScheduler

TASK_GROUPS: dict[str, set[str]] = {
    "realtime": {"quote_snapshot_capture", "quote_rollup_refresh"},
    "intraday": {"minute5_intraday_sync"},
    "maintenance": {
        "stock_master_sync",
        "quality_snapshot",
        "post_close_maintenance",
        "stock_readiness_snapshot",
        "stock_readiness_repair",
        "minute5_quality_repair",
        "data_health_repair",
        "mootdx_daily_gap_repair",
        "mootdx_daily_gap_verify",
        "mootdx_daily_gap_review",
        "research_adjustment_refresh",
        *MOOTDX_TASK_KEYS,
        *BAOSTOCK_TASK_KEYS,
    },
}

MOOTDX_KLINE_CONTRACT_TASK_KEYS = {
    "mootdx_daily_kline_sync",
    "mootdx_daily_kline_reconcile",
    "mootdx_daily_gap_repair",
}


def default_runner_loop_interval(task_group: str | None) -> int:
    return 1 if task_group == "realtime" else 30


@dataclass(frozen=True)
class DataOpsRunnerConfig:
    runner_id: str
    once: bool = False
    interval_seconds: int = 30
    task_key: str | None = None
    task_group: str | None = None
    log_dir: str = "logs"
    progress_heartbeat_interval_seconds: float = 5.0


class DataOpsRunner:
    def __init__(
        self,
        *,
        repository: Any,
        handlers: dict[str, TaskHandler],
        config: DataOpsRunnerConfig,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] | None = None,
        is_trading_day: Callable[[Any], bool] | None = None,
        mootdx_reconcile_follow_up: Callable[[str, date], Any] | None = None,
        notifier: Callable[..., None] | None = None,
    ) -> None:
        self.repository = repository
        self.handlers = handlers
        self.config = config
        self.clock = clock or datetime.now
        self.monotonic = monotonic or perf_counter
        self.is_trading_day = is_trading_day or TradingScheduler().is_trading_day
        self.mootdx_reconcile_follow_up = mootdx_reconcile_follow_up
        self.notifier = notifier

    def run_once(self) -> dict[str, int]:
        self.repository.ensure_tables()
        if hasattr(self.repository, "assert_request_version_engine_compatibility"):
            self.repository.assert_request_version_engine_compatibility()
        self.repository.seed_default_configs()
        now = self.clock()
        statuses = {status.task_key: status for status in self.repository.list_task_statuses(now=now)}
        executed = 0
        failed = 0
        skipped = 0
        for task_config in self.repository.list_task_configs():
            if not self._matches_task_group(task_config.task_key):
                continue
            if self.config.task_key and task_config.task_key != self.config.task_key:
                continue
            if statuses.get(task_config.task_key) and statuses[task_config.task_key].status == "stale":
                self._mark_stale_interrupted(task_config.task_key, now)
            handler = self.handlers.get(task_config.task_key)
            manual_request = None
            if handler is not None and hasattr(self.repository, "claim_next_manual_request"):
                manual_request = self.repository.claim_next_manual_request(
                    task_config.task_key,
                    self.config.runner_id,
                    now=now,
                )
            decision = should_run_task(
                replace(task_config, manual_trigger=False),
                statuses.get(task_config.task_key),
                now,
                is_trading_day=self.is_trading_day,
            )
            if manual_request is None and not decision.run:
                skipped += 1
                continue
            if manual_request is None and task_config.manual_trigger:
                self.repository.write_heartbeat(
                    self.config.runner_id,
                    task_config.task_key,
                    "skipped",
                    encode_progress_message(
                        percent=100,
                        stage="rejected",
                        message="配置镜像没有对应的持久化手工请求，未执行",
                    ),
                    now=now,
                )
                skipped += 1
                continue
            if handler is None:
                skipped += 1
                continue
            audit_params = (
                manual_request.params
                if manual_request is not None
                else manual_override_for_task(task_config.task_key, task_config.schedule_config)
                if task_config.manual_trigger
                else {}
            )
            manual_request_id = (
                manual_request.request_id
                if manual_request is not None
                else task_config.manual_request_id
                if task_config.manual_trigger
                else None
            )
            run_id = self.repository.start_run(
                task_config.task_key,
                self.config.runner_id,
                manual_request_id=manual_request_id,
                request_params=audit_params,
                now=now,
            )
            self.repository.write_heartbeat(
                self.config.runner_id,
                task_config.task_key,
                "running",
                encode_progress_message(percent=1, stage="started", message="任务已开始"),
                now=now,
            )
            try:
                self._assert_task_runtime_compatibility(task_config.task_key)
                params = scheduled_config_without_manual_override(task_config.schedule_config)
                if manual_request is not None or task_config.manual_trigger:
                    params.update(canonicalize_manual_override(audit_params))
                params["progress"] = self._progress_callback(task_config.task_key)
                params["manual_trigger"] = manual_request is not None or task_config.manual_trigger
                params["manual_request_id"] = manual_request_id
                params["runner_run_id"] = run_id
                result = handler(params)
            except Exception as exc:  # noqa: BLE001 - failures must be recorded and runner continues.
                failed += 1
                self.repository.finish_run(run_id, "failed", {}, str(exc), now=self.clock())
                self.repository.write_heartbeat(
                    self.config.runner_id,
                    task_config.task_key,
                    "failed",
                    encode_progress_message(percent=100, stage="failed", message=str(exc)),
                    now=self.clock(),
                )
                self._notify_task_alert(task_config.task_key, str(exc), self.clock())
                if manual_request is not None:
                    self.repository.complete_manual_request(
                        manual_request.request_id,
                        status="failed",
                        run_id=run_id,
                        error=str(exc),
                        now=self.clock(),
                    )
            else:
                executed += 1
                self.repository.finish_run(run_id, "success", result, "", now=self.clock())
                self.repository.write_heartbeat(
                    self.config.runner_id,
                    task_config.task_key,
                    "success",
                    encode_progress_message(percent=100, stage="completed", message="任务完成"),
                    now=self.clock(),
                )
                if manual_request is not None:
                    self.repository.complete_manual_request(
                        manual_request.request_id,
                        status="success",
                        run_id=run_id,
                        error="",
                        now=self.clock(),
                    )
            self._run_mootdx_reconcile_follow_up(manual_request)
            if manual_request is None and task_config.manual_trigger:
                self.repository.consume_manual_trigger(
                    task_config.task_key,
                    manual_request_id=manual_request_id,
                    now=self.clock(),
                )
        return {"executed": executed, "failed": failed, "skipped": skipped}

    def _run_mootdx_reconcile_follow_up(self, manual_request: Any | None) -> None:
        """Queue a residual-gap verification without changing the reconcile outcome."""
        if manual_request is None or manual_request.task_key != "mootdx_daily_kline_reconcile":
            return
        params = manual_request.params
        if set(params) != {"trade_date"}:
            return
        follow_up = self.mootdx_reconcile_follow_up
        if not callable(follow_up):
            return
        try:
            follow_up(manual_request.request_id, date.fromisoformat(str(params["trade_date"])))
        except Exception:  # noqa: BLE001 - a diagnostic follow-up cannot alter the terminal reconcile audit.
            logging.exception("mootdx reconcile residual-gap verification follow-up failed")

    def _assert_task_runtime_compatibility(self, task_key: str) -> None:
        if task_key in BAOSTOCK_TASK_KEYS:
            checker = getattr(self.repository, "assert_baostock_write_contract", None)
            if callable(checker):
                checker()
        if task_key not in MOOTDX_KLINE_CONTRACT_TASK_KEYS:
            return
        checker = getattr(self.repository, "assert_mootdx_kline_write_contract", None)
        if callable(checker):
            checker()

    def _matches_task_group(self, task_key: str) -> bool:
        if not self.config.task_group:
            return True
        return task_key in TASK_GROUPS[self.config.task_group]

    def _progress_callback(self, task_key: str) -> Callable[..., None]:
        last_durable_write_at: float | None = None

        def report(percent: int, stage: str, message: str, *, processed: int | None = None, total: int | None = None) -> None:
            nonlocal last_durable_write_at
            now_monotonic = self.monotonic()
            is_terminal = percent >= 90
            interval_elapsed = (
                last_durable_write_at is None
                or now_monotonic - last_durable_write_at >= self.config.progress_heartbeat_interval_seconds
            )
            if not is_terminal and not interval_elapsed:
                return
            self.repository.write_heartbeat(
                self.config.runner_id,
                task_key,
                "running",
                encode_progress_message(
                    percent=percent,
                    stage=stage,
                    message=message,
                    processed=processed,
                    total=total,
                ),
                now=self.clock(),
            )
            last_durable_write_at = now_monotonic

        return report

    def _mark_stale_interrupted(self, task_key: str, now: datetime) -> None:
        message = "上次运行心跳超时，已标记为中断"
        if hasattr(self.repository, "mark_task_interrupted"):
            self.repository.mark_task_interrupted(task_key, self.config.runner_id, message, now=now)
            self._notify_task_alert(task_key, message, now)
            return
        self.repository.write_heartbeat(
            self.config.runner_id,
            task_key,
            "failed",
            encode_progress_message(percent=100, stage="interrupted", message=message),
            now=now,
        )
        self._notify_task_alert(task_key, message, now)

    def _notify_task_alert(self, task_key: str, reason: str, occurred_at: datetime) -> None:
        if not callable(self.notifier):
            return
        try:
            self.notifier(task_key=task_key, reason=reason, occurred_at=occurred_at)
        except Exception:  # noqa: BLE001 - notification failure must not stop the runner.
            logging.exception("数据任务异常通知调用失败：任务=%s", task_key)

    def run_forever(self) -> None:
        while True:
            try:
                result = self.run_once()
            except Exception:  # noqa: BLE001 - a daemon runner should survive transient infrastructure failures.
                logging.exception("data ops cycle failed")
            else:
                logging.info("data ops cycle completed: %s", result)
            sleep(self.config.interval_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run standalone data operations tasks.")
    parser.add_argument("--once", action="store_true", help="Run one scheduler cycle and exit")
    parser.add_argument("--interval-seconds", type=int, default=None)
    parser.add_argument("--runner-id", default=None)
    parser.add_argument("--task-key", default=None)
    parser.add_argument("--task-group", choices=sorted(TASK_GROUPS), default=None)
    parser.add_argument("--config", dest="config_path", default=None)
    parser.add_argument("--log-dir", default=None)
    args = parser.parse_args(argv)

    runtime = load_data_ops_config(config_path=args.config_path)
    log_dir = args.log_dir or runtime.log_dir
    _configure_logging(log_dir)
    repository = ClickHouseDataOpsRepository(
        host=runtime.clickhouse_host,
        user=runtime.clickhouse_user,
        password=runtime.clickhouse_password,
        database=runtime.clickhouse_database,
    )
    runner = DataOpsRunner(
        repository=repository,
        handlers=build_default_handlers(),
        config=DataOpsRunnerConfig(
            runner_id=args.runner_id or runtime.runner_id,
            once=args.once,
            interval_seconds=args.interval_seconds
            if args.interval_seconds is not None
            else default_runner_loop_interval(args.task_group),
            task_key=args.task_key,
            task_group=args.task_group,
            log_dir=log_dir,
        ),
        mootdx_reconcile_follow_up=lambda _request_id, trade_date: _queue_mootdx_residual_gap_verify(
            repository, trade_date
        ),
        notifier=LarkCliNotifier(
            chat_id=runtime.lark_chat_id,
            command=runtime.lark_cli_command,
        ).send_task_alert,
    )
    try:
        if args.once:
            logging.info("data ops one-shot result: %s", runner.run_once())
        else:
            runner.run_forever()
    except Exception:
        logging.exception("data ops runner failed")
        return 1
    return 0


def _queue_mootdx_residual_gap_verify(repository: Any, trade_date: date) -> str | None:
    """Queue one same-day Baostock verification for remaining Mootdx gaps.

    This is intentionally a verification-only follow-up: writing with Baostock
    remains an explicit, separately audited manual operation.
    """
    from src.web.backend.mootdx_quality import MootdxQualityService

    quality = MootdxQualityService(client=repository.client).daily_quality(
        start_date=trade_date, end_date=trade_date, missing_limit=10_000
    )
    items = [
        {
            "symbol": item["symbol"],
            "start_date": trade_date.isoformat(),
            "end_date": trade_date.isoformat(),
            "trade_dates": [trade_date.isoformat()],
            "evidence": item["evidence"],
        }
        for item in quality["missing_details"]
        if trade_date.isoformat() in item["missing_dates"]
    ]
    if not items:
        return None
    return repository.request_manual_run("mootdx_daily_gap_verify", manual_override={"items": items})


def _configure_logging(log_dir: str) -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(Path(log_dir) / "data_ops_runner.log", encoding="utf-8"),
        ],
    )


if __name__ == "__main__":
    raise SystemExit(main())
