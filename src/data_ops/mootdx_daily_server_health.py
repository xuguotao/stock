"""Health-check Mootdx HQ servers for daily-bar availability.

This module deliberately avoids ``mootdx.quotes.Quotes.factory``: that
constructor initializes Mootdx's user-level configuration and can create
``~/.mootdx/config.json``.  We use the HQ list bundled by Mootdx and its TDX
dependency directly, so the health check has no user-config or database I/O.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Thread
from typing import Any, Callable, Iterable, Mapping, Sequence

import pandas as pd
import numpy as np


SCHEMA_VERSION = 1
CONFIG_FILENAME = "mootdx_daily_servers.json"
REQUEST_TIMEOUT_SECONDS = 3.0
SERVER_TIMEOUT_SECONDS = 12.0
CONFIG_TTL = timedelta(minutes=20)
MAX_CONCURRENT_SERVERS = 3
SENTINELS = ("000001.SZ", "600519.SH", "300750.SZ", "688277.SH")

Clock = Callable[[], datetime]
TcpConnect = Callable[[str, int, float], Any]
ClientFactory = Callable[..., Any]


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    site: str

    @property
    def text(self) -> str:
        return f"{self.host}:{self.port}"


def runtime_config_path(*, environ: Mapping[str, str] | None = None) -> Path:
    """Return the data-ops deployment-local health-pool location."""
    environment = os.environ if environ is None else environ
    configured_dir = environment.get("DATA_OPS_RUNTIME_DIR", "").strip()
    if configured_dir:
        return Path(configured_dir).expanduser() / CONFIG_FILENAME
    return Path(__file__).resolve().parents[2] / "runtime" / CONFIG_FILENAME


def discover_hq_servers(hosts: Iterable[Mapping[str, Any]]) -> list[Server]:
    """Convert Mootdx's ``server.hosts['HQ']`` records into unique servers."""
    servers: list[Server] = []
    seen: set[tuple[str, int]] = set()
    for item in hosts:
        host = str(item.get("addr") or "").strip()
        site = str(item.get("site") or "").strip()
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        if not host or not 0 < port <= 65535 or (host, port) in seen:
            continue
        seen.add((host, port))
        servers.append(Server(host=host, port=port, site=site))
    return servers


def mootdx_hq_servers() -> list[Server]:
    """Read the full built-in Mootdx HQ server list without invoking bestip."""
    from mootdx.server import hosts

    return discover_hq_servers(hosts["HQ"])


def probe_server(
    server: Server,
    *,
    tcp_connect: TcpConnect | None = None,
    client_factory: ClientFactory | None = None,
    now: Clock | None = None,
    request_timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    server_timeout_seconds: float = SERVER_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run TCP, quote, and serial daily-bar probes for one server."""
    clock = now or utc_now
    started = time.perf_counter()
    deadline = started + server_timeout_seconds
    result = _base_result(server)
    connector = tcp_connect or _tcp_connect
    factory = client_factory or _tdx_client_factory

    try:
        _bounded(lambda: connector(server.host, server.port, _remaining(deadline, request_timeout_seconds)), _remaining(deadline, request_timeout_seconds))
        result["tcp"] = {"status": "passed", "failure_class": "", "latency_ms": _elapsed_ms(started)}
    except TimeoutError:
        return _failed_result(result, "timeout", started, phase="tcp")
    except Exception as exc:  # noqa: BLE001 - network endpoints must be recorded, never raised.
        result["tcp"] = {"status": "failed", "failure_class": "tcp_unreachable", "error": _error_text(exc), "latency_ms": _elapsed_ms(started)}
        return _failed_result(result, "tcp_unreachable", started)

    client: Any | None = None
    try:
        client = _bounded(lambda: factory(server=(server.host, server.port), timeout=max(1, int(_remaining(deadline, request_timeout_seconds)))), _remaining(deadline, request_timeout_seconds))
        quote_started = time.perf_counter()
        quotes = _bounded(lambda: client.quotes(symbol=[_code(symbol) for symbol in SENTINELS]), _remaining(deadline, request_timeout_seconds))
        quote_codes = _quote_codes(quotes)
        result["quotes"] = {
            "status": "passed" if quote_codes else "failed",
            "failure_class": "" if quote_codes else "quote_empty",
            "covered_symbols": [symbol for symbol in SENTINELS if _code(symbol) in quote_codes],
            "coverage_count": len(quote_codes),
            "latency_ms": _elapsed_ms(quote_started),
        }
    except TimeoutError:
        result["quotes"] = {"status": "failed", "failure_class": "timeout", "covered_symbols": [], "coverage_count": 0, "latency_ms": _elapsed_ms(started)}
        _close_client(client)
        return _failed_result(result, "timeout", started)
    except Exception as exc:  # noqa: BLE001
        result["quotes"] = {"status": "failed", "failure_class": "exception", "error": _error_text(exc), "covered_symbols": [], "coverage_count": 0, "latency_ms": _elapsed_ms(started)}
        _close_client(client)
        return _failed_result(result, "exception", started)

    if not quote_codes:
        _close_client(client)
        return _failed_result(result, "quote_empty", started)
    if len(quote_codes) < 3:
        _close_client(client)
        return _failed_result(result, "quote_coverage_insufficient", started)

    invalid_ohlcv = False
    fatal_failure = ""
    for symbol in SENTINELS:
        sample_started = time.perf_counter()
        code = _code(symbol)
        try:
            bars = _bounded(lambda: client.bars(symbol=code, frequency="day", start=0, offset=5), _remaining(deadline, request_timeout_seconds))
            frame = _as_frame(bars)
            if frame.empty:
                result["daily_samples"][symbol] = _sample_result("failed", "empty_response", sample_started, row_count=0)
            elif not has_valid_ohlcv(frame):
                result["daily_samples"][symbol] = _sample_result("failed", "invalid_ohlcv", sample_started, row_count=len(frame))
                invalid_ohlcv = True
            else:
                result["daily_samples"][symbol] = _sample_result("passed", "", sample_started, row_count=len(frame))
        except TimeoutError:
            result["daily_samples"][symbol] = _sample_result("failed", "timeout", sample_started, row_count=0)
            fatal_failure = "timeout"
            break
        except Exception as exc:  # noqa: BLE001
            result["daily_samples"][symbol] = _sample_result("failed", "exception", sample_started, row_count=0, error=_error_text(exc))
            fatal_failure = "exception"
            break

    result["score"] = sum(1 for sample in result["daily_samples"].values() if sample["status"] == "passed")
    markets = {symbol.rsplit(".", 1)[1] for symbol, sample in result["daily_samples"].items() if sample["status"] == "passed"}
    if fatal_failure:
        _close_client(client)
        return _failed_result(result, fatal_failure, started)
    if invalid_ohlcv:
        _close_client(client)
        return _failed_result(result, "invalid_ohlcv", started)
    if result["score"] < 3:
        _close_client(client)
        return _failed_result(result, "daily_coverage_insufficient", started)
    if not {"SH", "SZ"}.issubset(markets):
        _close_client(client)
        return _failed_result(result, "market_coverage_insufficient", started)

    result["status"] = "healthy"
    result["failure_class"] = ""
    result["latency_ms"] = _elapsed_ms(started)
    result["checked_at"] = iso_datetime(clock())
    _close_client(client)
    return result


def has_valid_ohlcv(frame: pd.DataFrame) -> bool:
    required = ("open", "high", "low", "close")
    if any(column not in frame.columns for column in required):
        return False
    volume_column = "volume" if "volume" in frame.columns else "vol" if "vol" in frame.columns else None
    if volume_column is None:
        return False
    numeric = frame[[*required, volume_column]].apply(pd.to_numeric, errors="coerce")
    if len(numeric) < 5:
        return False
    valid = numeric.notna().all(axis=1) & np.isfinite(numeric).all(axis=1)
    valid &= numeric[list(required)].gt(0).all(axis=1)
    valid &= numeric["low"] <= numeric[["open", "close"]].min(axis=1)
    valid &= numeric[["open", "close"]].max(axis=1) <= numeric["high"]
    valid &= numeric[volume_column] >= 0
    return bool(valid.all())


def select_healthy_servers(results: Sequence[Mapping[str, Any]], *, checked_at: datetime) -> list[dict[str, Any]]:
    """Return at most five servers ordered by useful daily coverage then latency."""
    selected = [item for item in results if item.get("status") == "healthy"]
    selected.sort(key=lambda item: (-int(item.get("score", 0)), float(item.get("latency_ms", float("inf"))), str(item.get("host", "")), int(item.get("port", 0))))
    return [
        {
            "host": str(item["host"]),
            "port": int(item["port"]),
            "server": str(item["server"]),
            "score": int(item["score"]),
            "latency_ms": float(item["latency_ms"]),
            "checked_at": iso_datetime(checked_at),
        }
        for item in selected[:5]
    ]


def read_runtime_config(path: Path | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """Read a health config, returning an explicit unavailable state when invalid."""
    target = path or runtime_config_path()
    current = now or utc_now()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _unavailable_config("config_missing")
    except (OSError, json.JSONDecodeError, TypeError):
        return _unavailable_config("config_invalid")
    expires_at = _parse_datetime(payload.get("expires_at"))
    if expires_at is None or expires_at <= current:
        return _unavailable_config("config_expired")
    summary = payload.get("summary")
    if not isinstance(summary, Mapping) or not summary.get("available"):
        return _unavailable_config(str(summary.get("unavailable_reason") or "config_unavailable") if isinstance(summary, Mapping) else "config_unavailable")
    return payload


def read_valid_previous_pool(path: Path, *, now: datetime) -> list[dict[str, Any]]:
    pool, _expires_at = _read_previous_pool_state(path, now=now)
    return pool


def build_config(
    *,
    results: Sequence[Mapping[str, Any]],
    previous_pool: Sequence[Mapping[str, Any]],
    checked_at: datetime,
    previous_expires_at: datetime | None = None,
) -> dict[str, Any]:
    """Construct the complete durable result for this health-check round."""
    fresh_pool = select_healthy_servers(results, checked_at=checked_at)
    available = bool(fresh_pool)
    pool = fresh_pool if available else [dict(item) for item in previous_pool]
    tcp_passed = sum(1 for item in results if item.get("tcp", {}).get("status") == "passed")
    quote_passed = sum(1 for item in results if item.get("quotes", {}).get("coverage_count", 0) >= 3)
    daily_passed = sum(1 for item in results if int(item.get("score", 0)) >= 3)
    return {
        "schema_version": SCHEMA_VERSION,
        "checked_at": iso_datetime(checked_at),
        "expires_at": iso_datetime(previous_expires_at if not available and previous_pool and previous_expires_at else checked_at + CONFIG_TTL),
        "healthy_servers": pool,
        "previous_healthy_servers": [dict(item) for item in previous_pool],
        "all_results": [dict(item) for item in results],
        "summary": {
            "available": available,
            "unavailable_reason": "" if available else "no_healthy_servers",
            "candidate_count": len(results),
            "tcp_passed_count": tcp_passed,
            "quote_passed_count": quote_passed,
            "daily_passed_count": daily_passed,
            "healthy_count": len(fresh_pool),
            "retained_previous_pool": bool(not available and pool),
        },
    }


def write_config_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Persist JSON through a sibling temporary file and atomic replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = ""
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp", delete=False) as handle:
            temporary_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except Exception:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)
        raise


def refresh_daily_servers(
    *,
    output_path: Path | None = None,
    servers: Sequence[Server] | None = None,
    probe: Callable[[Server], dict[str, Any]] | None = None,
    now: Clock | None = None,
) -> tuple[int, dict[str, Any]]:
    """Probe all built-in HQ servers, write one complete result, and return CLI code."""
    clock = now or utc_now
    started_at = clock()
    path = output_path or runtime_config_path()
    candidates = list(servers) if servers is not None else mootdx_hq_servers()
    previous_pool, previous_expires_at = _read_previous_pool_state(path, now=started_at)
    worker = probe or (lambda candidate: probe_server(candidate, now=clock))
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=MAX_CONCURRENT_SERVERS) as executor:
        futures = {executor.submit(worker, candidate): index for index, candidate in enumerate(candidates)}
        ordered: dict[int, dict[str, Any]] = {}
        for future in as_completed(futures):
            index = futures[future]
            candidate = candidates[index]
            try:
                ordered[index] = future.result()
            except Exception as exc:  # noqa: BLE001 - a faulty worker must still yield a full round result.
                ordered[index] = _failed_result(_base_result(candidate), "exception", time.perf_counter(), error=_error_text(exc))
        results = [ordered[index] for index in range(len(candidates))]
    payload = build_config(
        results=results,
        previous_pool=previous_pool,
        previous_expires_at=previous_expires_at,
        checked_at=clock(),
    )
    write_config_atomic(path, payload)
    return (0 if payload["summary"]["available"] else 1), payload


def utc_now() -> datetime:
    return datetime.now(tz=UTC).replace(microsecond=0)


def iso_datetime(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _tdx_client_factory(*, server: tuple[str, int], timeout: int) -> Any:
    return _TdxProbeClient(server=server, timeout=timeout)


class _TdxProbeClient:
    """Minimal TDX adapter that does not activate Mootdx user configuration."""

    def __init__(self, *, server: tuple[str, int], timeout: int) -> None:
        from tdxpy.hq import TdxHq_API

        self._api = TdxHq_API()
        if not self._api.connect(server[0], server[1], time_out=timeout):
            raise ConnectionError(f"TDX connection failed: {server[0]}:{server[1]}")

    def quotes(self, *, symbol: list[str]) -> pd.DataFrame:
        markets = [_market_and_code(code) for code in symbol]
        return _as_frame(self._api.get_security_quotes(markets))

    def bars(self, *, symbol: str, frequency: str, start: int, offset: int) -> pd.DataFrame:
        if frequency != "day":
            raise ValueError(f"Unsupported frequency: {frequency}")
        market, code = _market_and_code(symbol)
        return _as_frame(self._api.get_security_bars(9, market, code, start, offset))

    def close(self) -> None:
        self._api.disconnect()


def _tcp_connect(host: str, port: int, timeout: float) -> None:
    with socket.create_connection((host, port), timeout=timeout):
        return None


def _close_client(client: Any | None) -> None:
    closer = getattr(client, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:  # noqa: BLE001 - cleanup cannot change the probe result.
            pass


def _base_result(server: Server) -> dict[str, Any]:
    return {
        "host": server.host,
        "port": server.port,
        "server": server.text,
        "site": server.site,
        "status": "unhealthy",
        "failure_class": "",
        "tcp": {"status": "pending", "failure_class": ""},
        "quotes": {"status": "pending", "failure_class": "", "covered_symbols": [], "coverage_count": 0},
        "daily_samples": {},
        "score": 0,
        "latency_ms": 0.0,
        "checked_at": "",
    }


def _failed_result(result: dict[str, Any], failure_class: str, started: float, *, phase: str = "", error: str = "") -> dict[str, Any]:
    if phase == "tcp":
        result["tcp"] = {"status": "failed", "failure_class": failure_class, "latency_ms": _elapsed_ms(started)}
    if error:
        result["error"] = error
    for symbol in SENTINELS:
        result["daily_samples"].setdefault(symbol, {"status": "skipped", "failure_class": "upstream_failure", "row_count": 0, "latency_ms": 0.0})
    result["status"] = "unhealthy"
    result["failure_class"] = failure_class
    result["latency_ms"] = _elapsed_ms(started)
    return result


def _sample_result(status: str, failure_class: str, started: float, *, row_count: int, error: str = "") -> dict[str, Any]:
    return {"status": status, "failure_class": failure_class, "row_count": row_count, "latency_ms": _elapsed_ms(started), **({"error": error} if error else {})}


def _as_frame(value: Any) -> pd.DataFrame:
    return value if isinstance(value, pd.DataFrame) else pd.DataFrame(value) if value is not None else pd.DataFrame()


def _quote_codes(frame: Any) -> set[str]:
    quotes = _as_frame(frame)
    if quotes.empty:
        return set()
    for column in ("code", "symbol"):
        if column in quotes.columns:
            return {_code(value) for value in quotes[column].dropna().astype(str) if _code(value) in {_code(item) for item in SENTINELS}}
    return set()


def _market_and_code(symbol: str) -> tuple[int, str]:
    code = _code(symbol)
    return (1 if code.startswith(("5", "6", "9")) else 0, code)


def _code(symbol: Any) -> str:
    return str(symbol).strip().upper().split(".", 1)[0].zfill(6)


def _bounded(operation: Callable[[], Any], timeout_seconds: float) -> Any:
    if timeout_seconds <= 0:
        raise TimeoutError("server deadline exceeded")
    result: Queue[tuple[bool, Any]] = Queue(maxsize=1)

    def run() -> None:
        try:
            result.put((True, operation()))
        except Exception as exc:  # noqa: BLE001
            result.put((False, exc))

    thread = Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        raise TimeoutError("mootdx request timed out")
    success, value = result.get_nowait()
    if not success:
        raise value
    return value


def _remaining(deadline: float, request_timeout_seconds: float) -> float:
    remaining = deadline - time.perf_counter()
    if remaining <= 0:
        raise TimeoutError("server deadline exceeded")
    return min(request_timeout_seconds, remaining)


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _error_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:240]}"


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _unavailable_config(reason: str) -> dict[str, Any]:
    return {"healthy_servers": [], "summary": {"available": False, "unavailable_reason": reason}}


def _read_previous_pool_state(path: Path, *, now: datetime) -> tuple[list[dict[str, Any]], datetime | None]:
    """Recover an unexpired pool even when its most recent probe round failed."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return [], None
    expires_at = _parse_datetime(payload.get("expires_at"))
    pool = payload.get("healthy_servers", [])
    if expires_at is None or expires_at <= now or not isinstance(pool, list):
        return [], None
    return [dict(item) for item in pool if isinstance(item, Mapping)], expires_at
