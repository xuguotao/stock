from pathlib import Path


def test_web_data_ops_executors_and_frontend_monitor_clients_are_removed() -> None:
    backend = Path("src/web/backend")
    assert not (backend / "minute5_monitor.py").exists()
    assert not (backend / "quote_snapshot_monitor.py").exists()
    assert not (backend / "data_ops_scheduler.py").exists()

    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")
    assert "getMinute5Monitor" not in client
    assert "getQuoteSnapshotMonitor" not in client
    assert "getDataOpsScheduler" not in client
