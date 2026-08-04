"""mootdx data source adapter.

The adapter keeps mootdx optional and explicit. It normalizes the online
standard stock market APIs into this project's existing DataSource schemas.
"""

from __future__ import annotations

from datetime import date
from queue import Queue
from threading import Thread
from time import perf_counter
from typing import Any, Callable

import pandas as pd

from src.core.constants import format_symbol, is_st
from src.data.base import DataSourceBase
from src.data.models import FinancialStatement, StockInfo


MootdxFactory = Callable[..., Any]

MOOTDX_FREQUENCIES: dict[str, str | int] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "60m": "1h",
    "1h": "1h",
    "daily": "day",
    "day": "day",
    "week": "week",
    "month": "mon",
}

_MARKET_SUFFIX = {0: "SZ", 1: "SH", 2: "BJ"}
DEFAULT_DAILY_SERVER = ("117.34.114.27", 7709)
DEFAULT_DAILY_SERVER_CANDIDATES = (
    DEFAULT_DAILY_SERVER,
    ("220.178.55.71", 7709),
)


class MootdxSource(DataSourceBase):
    """Online mootdx source for A-share quotes, stock lists, and K-lines."""

    name = "mootdx"

    def __init__(
        self,
        *,
        client: Any | None = None,
        quotes_factory: MootdxFactory | None = None,
        rate_limit: float = 0.2,
        bestip: bool = False,
        server: tuple[str, int] | None = None,
        timeout: int = 15,
        quiet: bool = True,
        verbose: int = 0,
        daily_server_candidates: tuple[tuple[str, int], ...] = DEFAULT_DAILY_SERVER_CANDIDATES,
        daily_probe_timeout_seconds: float = 5.0,
        daily_probe_total_timeout_seconds: float = 15.0,
        include_beijing: bool = False,
        default_offset: int = 800,
        affair_files_fetcher: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        super().__init__(rate_limit=rate_limit)
        self._client = client
        self._quotes_factory = quotes_factory
        self._bestip = bestip
        self._server = server
        self._timeout = timeout
        self._quiet = quiet
        self._verbose = verbose
        self._daily_server_candidates = daily_server_candidates
        self._daily_probe_timeout_seconds = daily_probe_timeout_seconds
        self._daily_probe_total_timeout_seconds = daily_probe_total_timeout_seconds
        self._daily_server_diagnostics: dict[str, Any] = {}
        self._include_beijing = include_beijing
        self._default_offset = default_offset
        self._affair_files_fetcher = affair_files_fetcher

    def _client_instance(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            self._client = self._new_client(server=self._server, bestip=self._bestip, timeout=self._timeout)
        except ModuleNotFoundError as exc:
            raise RuntimeError("mootdx is not installed; install the market extra with `uv sync --extra market`.") from exc
        return self._client

    @property
    def daily_server_diagnostics(self) -> dict[str, Any]:
        return self._daily_server_diagnostics

    def select_daily_server(self) -> dict[str, Any]:
        """Select a quote server using bounded quote and daily-bar business probes."""
        requested = self._server or DEFAULT_DAILY_SERVER
        candidates = _unique_servers((requested, *self._daily_server_candidates))
        started = perf_counter()
        results: list[dict[str, Any]] = []
        self._daily_server_diagnostics = {
            "requested_server": _server_text(requested),
            "selected_server": "",
            "candidates": results,
            "switched": False,
            "final_failure_reason": "",
        }
        for server in candidates:
            elapsed = perf_counter() - started
            if elapsed >= self._daily_probe_total_timeout_seconds:
                results.append(_probe_result(server, "failed", "timeout", elapsed))
                break
            attempt_started = perf_counter()
            try:
                client = self._client if self._client is not None and server == requested else self._new_client(
                    server=server,
                    bestip=False,
                    timeout=min(self._timeout, max(1, int(self._daily_probe_timeout_seconds))),
                )
                quotes = _run_bounded(
                    lambda: _safe_frame(client.quotes(symbol=["000001", "600519"])),
                    min(self._daily_probe_timeout_seconds, self._daily_probe_total_timeout_seconds - elapsed),
                )
                if quotes.empty:
                    raise _DailyProbeFailure("empty_response")
                elapsed = perf_counter() - started
                bars = _run_bounded(
                    lambda: _safe_frame(client.bars(symbol="000001", frequency="day", start=0, offset=5)),
                    min(self._daily_probe_timeout_seconds, self._daily_probe_total_timeout_seconds - elapsed),
                )
                if bars.empty or not _has_valid_daily_ohlcv(bars):
                    raise _DailyProbeFailure("business_unavailable")
            except _DailyProbeFailure as exc:
                results.append(_probe_result(server, "failed", exc.failure_class, perf_counter() - attempt_started))
                continue
            except TimeoutError:
                results.append(_probe_result(server, "failed", "timeout", perf_counter() - attempt_started))
                continue
            except Exception as exc:  # noqa: BLE001 - endpoint-specific failure is recorded and failover continues.
                results.append(_probe_result(server, "failed", "connection_error", perf_counter() - attempt_started, str(exc)))
                continue
            self._client = client
            self._server = server
            self._daily_server_diagnostics["selected_server"] = _server_text(server)
            self._daily_server_diagnostics["switched"] = server != requested
            results.append(_probe_result(server, "healthy", "", perf_counter() - attempt_started))
            return self._daily_server_diagnostics
        failure_classes = [str(item["failure_class"]) for item in results if item["failure_class"]]
        final_reason = failure_classes[-1] if failure_classes else "business_unavailable"
        self._daily_server_diagnostics["final_failure_reason"] = final_reason
        raise RuntimeError(f"mootdx daily server unavailable: {final_reason}")

    def _new_client(self, *, server: tuple[str, int] | None, bestip: bool, timeout: int) -> Any:
        if self._quotes_factory is None:
            from mootdx.quotes import Quotes

            factory = Quotes.factory
        else:
            factory = self._quotes_factory
        kwargs: dict[str, Any] = {
            "market": "std", "bestip": bestip, "timeout": timeout,
            "quiet": self._quiet, "verbose": self._verbose,
        }
        if server is not None:
            kwargs["server"] = server
        return factory(**kwargs)

    def fetch_stock_list(self) -> list[StockInfo]:
        client = self._client_instance()
        markets = [0, 1, *([2] if self._include_beijing else [])]
        stocks: list[StockInfo] = []
        seen: set[str] = set()
        for market in markets:
            self._wait_for_rate_limit()
            try:
                frame = client.stocks(market=market)
            except Exception:
                if market != 2:
                    raise
                frame = _beijing_stock_frame(client)
            if frame is None or frame.empty or "code" not in frame.columns:
                continue
            for _, row in frame.iterrows():
                code = str(row.get("code") or "").zfill(6)
                if not code or not code.isdigit():
                    continue
                if not _is_supported_stock_code(code, market):
                    continue
                symbol = _symbol_for_market(code, market)
                if symbol in seen:
                    continue
                name = _clean_text(row.get("name"))
                seen.add(symbol)
                stocks.append(StockInfo(symbol=symbol, code=code, name=name, is_st=is_st(name)))
        return stocks

    def fetch_realtime_quotes(self, symbols: list[str]) -> pd.DataFrame:
        if not symbols:
            return pd.DataFrame()
        client = self._client_instance()
        self._wait_for_rate_limit()
        frame = client.quotes(symbol=[_code(symbol) for symbol in symbols])
        return normalize_mootdx_quotes(frame)

    def fetch_bars(
        self,
        symbol: str,
        start: date,
        end: date,
        frequency: str = "daily",
        offset: int | None = None,
    ) -> pd.DataFrame:
        if frequency not in {"daily", "day"}:
            return pd.DataFrame()
        client = self._client_instance()
        self._wait_for_rate_limit()
        frame = client.bars(symbol=_code(symbol), frequency=MOOTDX_FREQUENCIES["daily"], start=0, offset=offset or self._default_offset)
        normalized = normalize_mootdx_bars(frame, symbol)
        if normalized.empty:
            return normalized
        daily = pd.DataFrame({
            "date": normalized["datetime"].dt.date,
            "open": normalized["open"],
            "high": normalized["high"],
            "low": normalized["low"],
            "close": normalized["close"],
            "volume": normalized["volume"],
            "amount": normalized["amount"],
            "adjusted_close": normalized["close"],
            "symbol": normalized["symbol"],
        })
        mask = (daily["date"] >= start) & (daily["date"] <= end)
        return daily.loc[mask].sort_values("date").reset_index(drop=True)

    def fetch_daily_history_page(
        self,
        symbol: str,
        *,
        start: int,
        offset: int = 800,
    ) -> pd.DataFrame:
        """Return one unfiltered, newest-to-oldest-offset page of daily bars.

        Mootdx caps a single daily-bar request at 800 rows.  Long-running
        history backfills advance ``start`` by the returned page size and own
        persistence and retry policy outside this source adapter.
        """
        if start < 0:
            raise ValueError("daily history page start must be non-negative")
        if offset <= 0:
            raise ValueError("daily history page offset must be positive")
        client = self._client_instance()
        self._wait_for_rate_limit()
        frame = client.bars(
            symbol=_code(symbol),
            frequency=MOOTDX_FREQUENCIES["daily"],
            start=start,
            offset=min(offset, 800),
        )
        normalized = normalize_mootdx_bars(frame, symbol)
        if normalized.empty:
            return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume", "amount", "adjusted_close", "symbol"])
        return pd.DataFrame({
            "date": normalized["datetime"].dt.date,
            "open": normalized["open"],
            "high": normalized["high"],
            "low": normalized["low"],
            "close": normalized["close"],
            "volume": normalized["volume"],
            "amount": normalized["amount"],
            "adjusted_close": normalized["close"],
            "symbol": normalized["symbol"],
        }).sort_values("date", ascending=False).reset_index(drop=True)

    def fetch_intraday_bars(
        self,
        symbol: str,
        trade_date: date,
        frequency: str = "5m",
    ) -> pd.DataFrame:
        mootdx_frequency = MOOTDX_FREQUENCIES.get(frequency)
        if mootdx_frequency is None or frequency in {"daily", "day", "week", "month"}:
            return pd.DataFrame()
        client = self._client_instance()
        self._wait_for_rate_limit()
        frame = client.bars(symbol=_code(symbol), frequency=mootdx_frequency, start=0, offset=self._default_offset)
        normalized = normalize_mootdx_bars(frame, symbol)
        if normalized.empty:
            return normalized
        mask = normalized["datetime"].dt.date == trade_date
        return normalized.loc[mask].reset_index(drop=True)

    def fetch_financials(self, symbol: str) -> list[FinancialStatement]:
        return []

    def fetch_minutes(self, symbol: str, trade_date: date) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.minutes(symbol=_code(symbol), date=trade_date.strftime("%Y%m%d")))

    def fetch_realtime_minute(self, symbol: str) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.minute(symbol=_code(symbol)))

    def fetch_transactions(self, symbol: str, trade_date: date | None = None, *, start: int = 0, offset: int = 800) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        if trade_date is None:
            return _safe_frame(client.transaction(symbol=_code(symbol), start=start, offset=offset))
        return _safe_frame(client.transactions(symbol=_code(symbol), start=start, offset=offset, date=trade_date.strftime("%Y%m%d")))

    def fetch_xdxr(self, symbol: str) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.xdxr(symbol=_code(symbol)))

    def fetch_finance_frame(self, symbol: str) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.finance(symbol=_code(symbol)))

    def fetch_index_bars(self, symbol: str = "000001", frequency: str = "daily") -> pd.DataFrame:
        mootdx_frequency = MOOTDX_FREQUENCIES.get(frequency, frequency)
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.index(symbol=_code(symbol), frequency=mootdx_frequency, start=0, offset=self._default_offset))

    def fetch_f10_catalog(self, symbol: str) -> pd.DataFrame:
        client = self._client_instance()
        self._wait_for_rate_limit()
        return _safe_frame(client.F10C(symbol=_code(symbol)))

    def fetch_f10_detail(self, symbol: str, title: str) -> str:
        client = self._client_instance()
        self._wait_for_rate_limit()
        value = client.F10(symbol=_code(symbol), name=title)
        return "" if value is None else str(value)

    def fetch_affair_files(self) -> list[dict[str, Any]]:
        if self._affair_files_fetcher is not None:
            return self._affair_files_fetcher()
        try:
            from mootdx.affair import Affair
        except ModuleNotFoundError as exc:
            raise RuntimeError("mootdx is not installed; install the market extra with `uv sync --extra market`.") from exc
        return list(Affair.files())


def normalize_mootdx_quotes(frame: pd.DataFrame | None) -> pd.DataFrame:
    if frame is None or frame.empty or "code" not in frame.columns:
        return pd.DataFrame()
    rows = []
    for _, row in frame.iterrows():
        code = str(row.get("code") or "").zfill(6)
        if not code or not code.isdigit():
            continue
        price = _float(row.get("price"))
        prev_close = _float(row.get("last_close"))
        change_pct = ((price - prev_close) / prev_close * 100) if prev_close else 0.0
        rows.append({
            "symbol": _symbol_from_row(code, row),
            "price": price,
            "open": _float(row.get("open")),
            "prev_close": prev_close,
            "high": _float(row.get("high")),
            "low": _float(row.get("low")),
            "volume": int(_float(row.get("volume", row.get("vol")))),
            "amount": _float(row.get("amount")),
            "change_pct": change_pct,
            "timestamp": str(row.get("servertime") or ""),
        })
    return pd.DataFrame(rows)


def normalize_mootdx_bars(frame: pd.DataFrame | None, symbol: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    source = frame.reset_index(drop=True).copy()
    if "datetime" not in source.columns and isinstance(frame.index, pd.DatetimeIndex):
        source["datetime"] = frame.index
    if "datetime" not in source.columns:
        return pd.DataFrame()
    datetimes = pd.to_datetime(source["datetime"], errors="coerce")
    source = source.loc[datetimes.notna()].copy()
    datetimes = datetimes.loc[datetimes.notna()]
    if source.empty:
        return pd.DataFrame()
    rows = pd.DataFrame({
        "datetime": datetimes.reset_index(drop=True),
        "symbol": format_symbol(symbol),
        "open": source["open"].map(_float).reset_index(drop=True),
        "high": source["high"].map(_float).reset_index(drop=True),
        "low": source["low"].map(_float).reset_index(drop=True),
        "close": source["close"].map(_float).reset_index(drop=True),
        "volume": source.get("volume", source.get("vol", pd.Series([0] * len(source)))).map(_turnover_float).astype(int).reset_index(drop=True),
        "amount": source.get("amount", pd.Series([0.0] * len(source))).map(_turnover_float).reset_index(drop=True),
    })
    rows["time"] = rows["datetime"].dt.time
    return rows[["datetime", "time", "symbol", "open", "high", "low", "close", "volume", "amount"]].sort_values("datetime").reset_index(drop=True)


def _safe_frame(value: Any) -> pd.DataFrame:
    if isinstance(value, pd.DataFrame):
        return value
    return pd.DataFrame()


class _DailyProbeFailure(RuntimeError):
    def __init__(self, failure_class: str) -> None:
        super().__init__(failure_class)
        self.failure_class = failure_class


def _run_bounded(operation: Callable[[], pd.DataFrame], timeout_seconds: float) -> pd.DataFrame:
    """Return promptly even when a legacy Mootdx call ignores its socket timeout."""
    result: Queue[tuple[bool, Any]] = Queue(maxsize=1)

    def run() -> None:
        try:
            result.put((True, operation()))
        except Exception as exc:  # noqa: BLE001 - re-raised in caller's thread.
            result.put((False, exc))

    thread = Thread(target=run, daemon=True)
    thread.start()
    thread.join(max(0.01, timeout_seconds))
    if thread.is_alive():
        raise TimeoutError("mootdx daily business probe timed out")
    successful, value = result.get_nowait()
    if not successful:
        raise value
    return value


def _has_valid_daily_ohlcv(frame: pd.DataFrame) -> bool:
    required = ("open", "high", "low", "close")
    if any(column not in frame.columns for column in required):
        return False
    volume_column = "volume" if "volume" in frame.columns else "vol" if "vol" in frame.columns else None
    if volume_column is None:
        return False
    numeric = frame[[*required, volume_column]].apply(pd.to_numeric, errors="coerce")
    valid = numeric.notna().all(axis=1)
    valid &= numeric["high"] >= numeric["low"]
    valid &= numeric[volume_column] >= 0
    return bool(valid.any())


def _unique_servers(servers: tuple[tuple[str, int], ...]) -> tuple[tuple[str, int], ...]:
    return tuple(dict.fromkeys((str(host), int(port)) for host, port in servers))


def _server_text(server: tuple[str, int]) -> str:
    return f"{server[0]}:{server[1]}"


def _probe_result(server: tuple[str, int], status: str, failure_class: str, duration_seconds: float, error: str = "") -> dict[str, Any]:
    return {
        "server": _server_text(server),
        "status": status,
        "failure_class": failure_class,
        "duration_seconds": round(duration_seconds, 3),
        **({"error": error[:240]} if error else {}),
    }


def _code(symbol: str) -> str:
    return symbol.strip().upper().split(".", 1)[0].zfill(6)


def _symbol_for_market(code: str, market: int) -> str:
    suffix = _MARKET_SUFFIX.get(int(market))
    if suffix is None:
        return format_symbol(code)
    return f"{code.zfill(6)}.{suffix}"


def _beijing_stock_frame(client: Any) -> pd.DataFrame:
    """Use TDX's raw market-2 listing API, which Mootdx 0.11 does not expose."""
    raw_client = getattr(client, "client", None)
    if raw_client is None:
        return pd.DataFrame()
    count = int(raw_client.get_security_count(market=2) or 0)
    rows: list[dict[str, Any]] = []
    for start in range(0, count, 1000):
        batch = raw_client.get_security_list(market=2, start=start) or []
        rows.extend(batch)
    return pd.DataFrame(rows)


def _symbol_from_row(code: str, row: pd.Series) -> str:
    market = row.get("market")
    if market is None or pd.isna(market):
        return format_symbol(code)
    try:
        return _symbol_for_market(code, int(market))
    except (TypeError, ValueError):
        return format_symbol(code)


def _is_supported_stock_code(code: str, market: int) -> bool:
    if market == 0:
        return code.startswith(("000", "001", "002", "003", "300", "301"))
    if market == 1:
        return code.startswith(("600", "601", "603", "605", "688", "689"))
    if market == 2:
        return code.startswith(("4", "8", "9"))
    return False


def _clean_text(value: Any) -> str:
    return str(value or "").replace("\x00", "").strip()


def _float(value: Any) -> float:
    try:
        if value is None or pd.isna(value):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _turnover_float(value: Any) -> float:
    number = _float(value)
    return 0.0 if abs(number) < 1e-8 else number
