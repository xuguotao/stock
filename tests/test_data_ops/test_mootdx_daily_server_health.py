from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from src.data_ops.mootdx_daily_server_health import (
    Server,
    build_config,
    discover_hq_servers,
    probe_server,
    read_runtime_config,
    read_valid_previous_pool,
    refresh_daily_servers,
    runtime_config_path,
    select_healthy_servers,
    write_config_atomic,
)


CHECKED_AT = datetime(2026, 8, 4, 8, 0, tzinfo=UTC)
SENTINELS = ("000001.SZ", "600519.SH", "300750.SZ", "688277.SH")


class FakeClient:
    def __init__(self, *, quotes: pd.DataFrame, bars: dict[str, pd.DataFrame], delay_seconds: float = 0, bar_delay_seconds: float = 0) -> None:
        self._quotes = quotes
        self._bars = bars
        self._delay_seconds = delay_seconds
        self._bar_delay_seconds = bar_delay_seconds
        self.close_calls = 0
        self.bar_calls: list[str] = []

    def close(self) -> None:
        self.close_calls += 1

    def quotes(self, *, symbol: list[str]) -> pd.DataFrame:
        if self._delay_seconds:
            time.sleep(self._delay_seconds)
        return self._quotes.copy()

    def bars(self, *, symbol: str, frequency: str, start: int, offset: int) -> pd.DataFrame:
        assert frequency == "day"
        assert start == 0
        assert offset == 5
        self.bar_calls.append(symbol)
        if self._bar_delay_seconds:
            time.sleep(self._bar_delay_seconds)
        return self._bars[symbol].copy()


def valid_quotes() -> pd.DataFrame:
    return pd.DataFrame({"code": [symbol.split(".")[0] for symbol in SENTINELS], "price": [10.0] * 4})


def valid_bars() -> pd.DataFrame:
    return pd.DataFrame([
        {"datetime": f"2026-07-{day:02d} 15:00", "open": 9.0, "high": 11.0, "low": 8.0, "close": 10.0, "volume": 100}
        for day in range(28, 33)
    ])


def client_factory(client: FakeClient):
    def build(*, server: tuple[str, int], timeout: int) -> FakeClient:
        assert server == ("127.0.0.1", 7709)
        assert timeout >= 1
        return client

    return build


def test_hq_servers_are_read_from_mootdx_host_list_and_deduplicated() -> None:
    hosts = [
        {"addr": "1.1.1.1", "port": 7709, "site": "one"},
        {"addr": "1.1.1.1", "port": "7709", "site": "duplicate"},
        {"addr": "2.2.2.2", "port": 7727, "site": "two"},
    ]

    assert discover_hq_servers(hosts) == [Server("1.1.1.1", 7709, "one"), Server("2.2.2.2", 7727, "two")]


def test_runtime_path_uses_data_ops_runtime_dir_or_project_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_OPS_RUNTIME_DIR", str(tmp_path / "runtime"))
    assert runtime_config_path() == tmp_path / "runtime" / "mootdx_daily_servers.json"
    monkeypatch.delenv("DATA_OPS_RUNTIME_DIR")
    assert runtime_config_path().name == "mootdx_daily_servers.json"
    assert runtime_config_path().parent.name == "runtime"


def test_one_empty_daily_sample_remains_healthy() -> None:
    client = FakeClient(quotes=valid_quotes(), bars={symbol.split(".")[0]: valid_bars() for symbol in SENTINELS})
    client._bars["688277"] = pd.DataFrame()

    result = probe_server(Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client), now=lambda: CHECKED_AT)

    assert result["status"] == "healthy"
    assert result["score"] == 3
    assert result["daily_samples"]["688277.SH"]["status"] == "failed"
    assert result["daily_samples"]["688277.SH"]["failure_class"] == "empty_response"
    assert client.close_calls == 1


def test_two_empty_daily_samples_reject_server() -> None:
    client = FakeClient(quotes=valid_quotes(), bars={symbol.split(".")[0]: valid_bars() for symbol in SENTINELS})
    client._bars["300750"] = pd.DataFrame()
    client._bars["688277"] = pd.DataFrame()

    result = probe_server(Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client), now=lambda: CHECKED_AT)

    assert result["status"] == "unhealthy"
    assert result["failure_class"] == "daily_coverage_insufficient"
    assert result["score"] == 2


def test_empty_quote_response_rejects_server() -> None:
    client = FakeClient(quotes=pd.DataFrame(), bars={})

    result = probe_server(Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client), now=lambda: CHECKED_AT)

    assert result["status"] == "unhealthy"
    assert result["failure_class"] == "quote_empty"
    assert result["quotes"]["status"] == "failed"


def test_request_timeout_rejects_server() -> None:
    client = FakeClient(quotes=valid_quotes(), bars={}, delay_seconds=0.05)

    result = probe_server(
        Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client),
        now=lambda: CHECKED_AT, request_timeout_seconds=0.01,
    )

    assert result["status"] == "unhealthy"
    assert result["failure_class"] == "timeout"
    assert result["quotes"]["failure_class"] == "timeout"


def test_daily_timeout_stops_remaining_serial_requests() -> None:
    client = FakeClient(
        quotes=valid_quotes(), bars={symbol.split(".")[0]: valid_bars() for symbol in SENTINELS}, bar_delay_seconds=0.05
    )

    result = probe_server(
        Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client),
        now=lambda: CHECKED_AT, request_timeout_seconds=0.01,
    )

    assert result["failure_class"] == "timeout"
    assert client.bar_calls == ["000001"]


def test_invalid_ohlcv_rejects_server() -> None:
    invalid = pd.DataFrame([
        {"datetime": f"2026-07-{day:02d}", "open": 12.0, "high": 11.0, "low": 8.0, "close": 10.0, "volume": 100}
        for day in range(28, 33)
    ])
    client = FakeClient(quotes=valid_quotes(), bars={symbol.split(".")[0]: valid_bars() for symbol in SENTINELS})
    client._bars["688277"] = invalid

    result = probe_server(Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client), now=lambda: CHECKED_AT)

    assert result["status"] == "unhealthy"
    assert result["failure_class"] == "invalid_ohlcv"
    assert result["daily_samples"]["688277.SH"]["failure_class"] == "invalid_ohlcv"


def test_short_daily_response_is_invalid() -> None:
    client = FakeClient(quotes=valid_quotes(), bars={symbol.split(".")[0]: valid_bars() for symbol in SENTINELS})
    client._bars["688277"] = valid_bars().head(1)

    result = probe_server(Server("127.0.0.1", 7709, "test"), tcp_connect=lambda *_: None, client_factory=client_factory(client), now=lambda: CHECKED_AT)

    assert result["failure_class"] == "invalid_ohlcv"
    assert result["daily_samples"]["688277.SH"]["failure_class"] == "invalid_ohlcv"


def test_select_healthy_servers_orders_by_score_then_latency_and_keeps_every_healthy_server() -> None:
    results = [
        {"status": "healthy", "host": f"1.1.1.{number}", "port": 7709, "server": f"1.1.1.{number}:7709", "site": "test", "score": score, "latency_ms": latency}
        for number, score, latency in [(1, 3, 20), (2, 4, 90), (3, 4, 10), (4, 3, 5), (5, 3, 6), (6, 3, 7)]
    ]

    selected = select_healthy_servers(results, checked_at=CHECKED_AT)

    assert [item["server"] for item in selected] == ["1.1.1.3:7709", "1.1.1.2:7709", "1.1.1.4:7709", "1.1.1.5:7709", "1.1.1.6:7709", "1.1.1.1:7709"]
    assert all(item["checked_at"] == "2026-08-04T08:00:00Z" for item in selected)


def test_failed_round_keeps_unexpired_previous_pool_but_marks_config_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "mootdx_daily_servers.json"
    previous = {"expires_at": "2026-08-04T08:20:00Z", "healthy_servers": [{"server": "1.1.1.1:7709"}], "summary": {"available": True}}
    path.write_text(json.dumps(previous), encoding="utf-8")

    prior_pool = read_valid_previous_pool(path, now=CHECKED_AT)
    config = build_config(results=[{"status": "unhealthy", "host": "1.1.1.1", "port": 7709, "server": "1.1.1.1:7709", "failure_class": "quote_empty"}], previous_pool=prior_pool, checked_at=CHECKED_AT)

    assert config["healthy_servers"] == previous["healthy_servers"]
    assert config["previous_healthy_servers"] == previous["healthy_servers"]
    assert config["summary"]["available"] is False
    assert config["summary"]["unavailable_reason"] == "no_healthy_servers"


def test_consecutive_failed_rounds_keep_the_original_pool_until_its_expiry(tmp_path: Path) -> None:
    path = tmp_path / "mootdx_daily_servers.json"
    original_pool = [{"server": "1.1.1.1:7709"}]
    path.write_text(json.dumps({"expires_at": "2026-08-04T08:20:00Z", "healthy_servers": original_pool, "summary": {"available": True}}), encoding="utf-8")
    unhealthy = lambda candidate: {"status": "unhealthy", "host": candidate.host, "port": candidate.port, "server": candidate.text, "failure_class": "tcp_unreachable"}
    server = Server("1.1.1.1", 7709, "test")

    _code, first = refresh_daily_servers(output_path=path, servers=[server], probe=unhealthy, now=lambda: CHECKED_AT + timedelta(minutes=5))
    _code, second = refresh_daily_servers(output_path=path, servers=[server], probe=unhealthy, now=lambda: CHECKED_AT + timedelta(minutes=10))

    assert first["healthy_servers"] == original_pool
    assert second["healthy_servers"] == original_pool
    assert second["expires_at"] == "2026-08-04T08:20:00Z"


def test_expired_configuration_is_unavailable_and_cannot_supply_previous_pool(tmp_path: Path) -> None:
    path = tmp_path / "mootdx_daily_servers.json"
    path.write_text(json.dumps({"expires_at": "2026-08-04T07:59:59Z", "healthy_servers": [{"server": "1.1.1.1:7709"}]}), encoding="utf-8")

    assert read_valid_previous_pool(path, now=CHECKED_AT) == []
    assert read_runtime_config(path, now=CHECKED_AT)["summary"]["unavailable_reason"] == "config_expired"
    config = build_config(results=[], previous_pool=[], checked_at=CHECKED_AT)

    assert config["healthy_servers"] == []
    assert config["summary"]["available"] is False
    assert config["summary"]["unavailable_reason"] == "no_healthy_servers"


def test_write_config_uses_same_directory_temporary_file_and_atomic_replace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "nested" / "mootdx_daily_servers.json"
    calls: list[tuple[Path, Path]] = []

    def replace(source: str | Path, target: str | Path) -> None:
        calls.append((Path(source), Path(target)))

    monkeypatch.setattr("src.data_ops.mootdx_daily_server_health.os.replace", replace)

    write_config_atomic(path, {"schema_version": 1})

    assert calls == [(calls[0][0], path)]
    assert calls[0][0].parent == path.parent
    assert calls[0][0].suffix == ".tmp"
    assert calls[0][0].exists()


def test_refresh_writes_all_results_and_returns_nonzero_when_no_server_is_healthy(tmp_path: Path) -> None:
    path = tmp_path / "mootdx_daily_servers.json"
    server = Server("1.1.1.1", 7709, "test")

    exit_code, config = refresh_daily_servers(
        output_path=path,
        servers=[server],
        probe=lambda candidate: {"status": "unhealthy", "host": candidate.host, "port": candidate.port, "server": "1.1.1.1:7709", "failure_class": "tcp_unreachable"},
        now=lambda: CHECKED_AT,
    )

    assert exit_code != 0
    assert len(config["all_results"]) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["summary"]["available"] is False


def test_refresh_starts_ttl_after_probe_round_finishes(tmp_path: Path) -> None:
    path = tmp_path / "mootdx_daily_servers.json"
    moments = iter([CHECKED_AT, CHECKED_AT + timedelta(minutes=9)])

    _exit_code, config = refresh_daily_servers(
        output_path=path,
        servers=[Server("1.1.1.1", 7709, "test")],
        probe=lambda candidate: {
            "status": "healthy", "host": candidate.host, "port": candidate.port,
            "server": candidate.text, "score": 4, "latency_ms": 1.0,
        },
        now=lambda: next(moments),
    )

    assert config["checked_at"] == "2026-08-04T08:09:00Z"
    assert config["expires_at"] == "2026-08-04T08:29:00Z"


def test_cli_help_is_read_only() -> None:
    completed = subprocess.run(
        [sys.executable, "scripts/data/refresh_mootdx_daily_servers.py", "--help"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0
    assert "Refresh the local Mootdx daily-server health pool" in completed.stdout
