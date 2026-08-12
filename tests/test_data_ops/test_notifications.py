from __future__ import annotations

from datetime import datetime

from src.data_ops.notifications import LarkCliNotifier


def test_notifier_sends_bot_message_to_configured_chat() -> None:
    calls: list[tuple[list[str], float]] = []
    notifier = LarkCliNotifier(
        chat_id="oc_test",
        command="lark-cli",
        runner=lambda command, timeout: calls.append((command, timeout)),
    )

    notifier.send_task_alert(
        task_key="mootdx_daily_kline_sync",
        task_label="日线主同步",
        reason="连接失败",
        occurred_at=datetime(2026, 8, 10, 15, 35),
    )

    command, timeout = calls[0]
    assert command[:6] == ["lark-cli", "im", "+messages-send", "--as", "bot", "--chat-id"]
    assert "oc_test" in command
    assert "日线主同步" in command[-1]
    assert "连接失败" in command[-1]
    assert timeout == 10.0


def test_notifier_does_nothing_when_chat_is_not_configured() -> None:
    notifier = LarkCliNotifier(
        chat_id="",
        command="lark-cli",
        runner=lambda *_args: (_ for _ in ()).throw(AssertionError("must not call CLI")),
    )

    notifier.send_task_alert(
        task_key="daily",
        task_label="日线",
        reason="连接失败",
        occurred_at=datetime(2026, 8, 10, 15, 35),
    )


def test_notifier_logs_cli_failure_without_raising(caplog) -> None:
    def fail(_command: list[str], _timeout: float) -> None:
        raise OSError("lark-cli missing")

    notifier = LarkCliNotifier(chat_id="oc_test", command="lark-cli", runner=fail)

    notifier.send_task_alert(
        task_key="daily",
        task_label="日线",
        reason="连接失败",
        occurred_at=datetime(2026, 8, 10, 15, 35),
    )

    assert "飞书异常通知发送失败" in caplog.text
