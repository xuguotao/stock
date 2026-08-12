"""Best-effort notifications for scheduled data-operation failures."""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from datetime import datetime


TASK_LABELS = {
    "stock_master_sync": "股票主数据同步",
    "post_close_maintenance": "盘后维护",
    "minute5_intraday_sync": "5 分钟行情同步",
    "quote_snapshot_capture": "实时行情快照采集",
    "quote_rollup_refresh": "行情快照聚合刷新",
    "quality_snapshot": "数据质量快照",
    "stock_readiness_snapshot": "股票数据就绪检查",
    "research_adjustment_refresh": "研究复权数据刷新",
    "mootdx_daily_server_health": "Mootdx 日线服务器健康检查",
    "mootdx_stock_catalog_sync": "Mootdx 股票目录同步",
    "mootdx_daily_kline_sync": "Mootdx 日线主同步",
    "mootdx_daily_kline_reconcile": "Mootdx 日线缺口核对",
    "mootdx_xdxr_sync": "Mootdx 除权除息同步",
    "stock_universe_profile_refresh": "股票池标签刷新",
    "baostock_stock_catalog_daily_sync": "Baostock 每日证券目录同步",
}


class LarkCliNotifier:
    """Send a best-effort text alert through the locally configured Lark CLI."""

    def __init__(
        self,
        *,
        chat_id: str,
        command: str = "lark-cli",
        runner: Callable[[list[str], float], None] | None = None,
    ) -> None:
        self.chat_id = chat_id.strip()
        self.command = command.strip() or "lark-cli"
        self.runner = runner or _run_command

    def send_task_alert(
        self,
        *,
        task_key: str,
        reason: str,
        occurred_at: datetime,
        task_label: str | None = None,
    ) -> None:
        if not self.chat_id:
            return
        label = task_label or TASK_LABELS.get(task_key, task_key)
        message = (
            "【数据任务异常】\n"
            f"任务：{label}（{task_key}）\n"
            f"时间：{occurred_at:%Y-%m-%d %H:%M:%S}\n"
            f"原因：{reason}"
        )
        command = [
            self.command,
            "im",
            "+messages-send",
            "--as",
            "bot",
            "--chat-id",
            self.chat_id,
            "--text",
            message,
        ]
        try:
            self.runner(command, 10.0)
        except Exception:  # noqa: BLE001 - alert delivery must not stop data operations.
            logging.exception("飞书异常通知发送失败：任务=%s", task_key)


def _run_command(command: list[str], timeout: float) -> None:
    subprocess.run(command, check=True, timeout=timeout, capture_output=True, text=True)
