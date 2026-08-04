from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.data.mootdx_source import MootdxSource, normalize_mootdx_bars, normalize_mootdx_quotes


class FakeMootdxClient:
    def __init__(self) -> None:
        self.bar_calls: list[tuple[str, str | int, int, int]] = []

    def stocks(self, market: int) -> pd.DataFrame:
        if market == 0:
            return pd.DataFrame([
                {"code": "000001", "name": "平安银行"},
                {"code": "395001", "name": "主板Ａ股"},
            ])
        if market == 1:
            return pd.DataFrame([
                {"code": "600519", "name": "贵州茅台\x00"},
                {"code": "999999", "name": "上证指数"},
            ])
        return pd.DataFrame([
            {"code": "920001", "name": "北证样本"},
        ])

    def quotes(self, symbol: list[str]) -> pd.DataFrame:
        return pd.DataFrame([
            {
                "code": "000001",
                "price": 10.5,
                "last_close": 10.0,
                "open": 10.1,
                "high": 10.8,
                "low": 10.0,
                "vol": 1234,
                "volume": 123400,
                "amount": 567890.0,
                "servertime": "2026-07-09 14:30:00",
            }
        ])

    def bars(self, symbol: str, frequency: str | int, start: int = 0, offset: int = 800, **kwargs) -> pd.DataFrame:
        self.bar_calls.append((symbol, frequency, start, offset))
        return pd.DataFrame(
            [
                {
                    "open": 10.1,
                    "close": 10.4,
                    "high": 10.5,
                    "low": 10.0,
                    "vol": 100,
                    "amount": 100000.0,
                    "datetime": "2026-07-09 09:35",
                    "volume": 10000,
                },
                {
                    "open": 10.4,
                    "close": 10.6,
                    "high": 10.7,
                    "low": 10.3,
                    "vol": 120,
                    "amount": 130000.0,
                    "datetime": "2026-07-09 09:40",
                    "volume": 12000,
                },
            ]
        )


def test_fetch_stock_list_normalizes_supported_markets() -> None:
    source = MootdxSource(client=FakeMootdxClient(), include_beijing=True)

    stocks = source.fetch_stock_list()

    assert [item.symbol for item in stocks] == ["000001.SZ", "600519.SH", "920001.BJ"]
    assert [item.name for item in stocks] == ["平安银行", "贵州茅台", "北证样本"]


def test_fetch_stock_list_reads_beijing_from_raw_tdx_client_when_mootdx_rejects_market_two() -> None:
    class RawClient:
        def get_security_count(self, market):
            assert market == 2
            return 1

        def get_security_list(self, market, start):
            assert (market, start) == (2, 0)
            return [{"code": "920001", "name": "北证样本"}]

    class Client(FakeMootdxClient):
        client = RawClient()

        def stocks(self, market):
            if market == 2:
                raise RuntimeError("市场代码错误, 目前只支持沪深市场")
            return super().stocks(market)

    stocks = MootdxSource(client=Client(), include_beijing=True).fetch_stock_list()

    assert [item.symbol for item in stocks] == ["000001.SZ", "600519.SH", "920001.BJ"]


def test_fetch_realtime_quotes_normalizes_project_quote_schema() -> None:
    source = MootdxSource(client=FakeMootdxClient())

    quotes = source.fetch_realtime_quotes(["000001.SZ"])

    assert quotes.to_dict("records") == [
        {
            "symbol": "000001.SZ",
            "price": 10.5,
            "open": 10.1,
            "prev_close": 10.0,
            "high": 10.8,
            "low": 10.0,
            "volume": 123400,
            "amount": 567890.0,
            "change_pct": pytest.approx(5.0),
            "timestamp": "2026-07-09 14:30:00",
        }
    ]


def test_fetch_daily_bars_filters_range_and_uses_project_schema() -> None:
    source = MootdxSource(client=FakeMootdxClient())

    bars = source.fetch_bars("000001.SZ", date(2026, 7, 9), date(2026, 7, 9), "daily")

    assert list(bars.columns) == [
        "date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "adjusted_close",
        "symbol",
    ]
    assert bars.iloc[0].to_dict() == {
        "date": date(2026, 7, 9),
        "open": 10.1,
        "high": 10.5,
        "low": 10.0,
        "close": 10.4,
        "volume": 10000,
        "amount": 100000.0,
        "adjusted_close": 10.4,
        "symbol": "000001.SZ",
    }


def test_fetch_daily_history_page_forwards_page_offset_without_date_filtering() -> None:
    client = FakeMootdxClient()
    source = MootdxSource(client=client)

    bars = source.fetch_daily_history_page("000001.SZ", start=800, offset=999)

    assert client.bar_calls == [("000001", "day", 800, 800)]
    assert list(bars.columns) == ["date", "open", "high", "low", "close", "volume", "amount", "adjusted_close", "symbol"]
    assert bars["date"].tolist() == [date(2026, 7, 9), date(2026, 7, 9)]


def test_fetch_intraday_bars_normalizes_datetime_and_frequency_alias() -> None:
    source = MootdxSource(client=FakeMootdxClient())

    bars = source.fetch_intraday_bars("000001.SZ", date(2026, 7, 9), "5m")

    assert list(bars.columns) == ["datetime", "time", "symbol", "open", "high", "low", "close", "volume", "amount"]
    assert bars["datetime"].dt.strftime("%Y-%m-%d %H:%M").tolist() == ["2026-07-09 09:35", "2026-07-09 09:40"]
    assert bars["time"].astype(str).tolist() == ["09:35:00", "09:40:00"]


def test_normalizers_return_empty_frame_for_missing_datetime_or_code() -> None:
    assert normalize_mootdx_bars(pd.DataFrame([{"open": 1.0}]), "000001.SZ").empty
    assert normalize_mootdx_quotes(pd.DataFrame([{"price": 1.0}])).empty


def test_normalize_mootdx_bars_coerces_denormal_zero_turnover_noise() -> None:
    frame = pd.DataFrame([
        {
            "datetime": "2026-07-09 15:00",
            "open": 2.36,
            "high": 2.36,
            "low": 2.36,
            "close": 2.36,
            "vol": 5.877471754111438e-39,
            "volume": 5.877471754111438e-39,
            "amount": 5.877471754111438e-39,
        }
    ])

    bars = normalize_mootdx_bars(frame, "000008.SZ")

    assert bars.iloc[0]["volume"] == 0
    assert bars.iloc[0]["amount"] == 0.0


def test_lazy_import_reports_optional_dependency_when_missing() -> None:
    source = MootdxSource(quotes_factory=lambda **kwargs: (_ for _ in ()).throw(ModuleNotFoundError("mootdx")))

    with pytest.raises(RuntimeError, match="mootdx is not installed"):
        source.fetch_realtime_quotes(["000001.SZ"])


def test_mootdx_source_exposes_f10_helpers() -> None:
    class Client:
        def F10C(self, symbol):
            return pd.DataFrame([{"title": "最新提示"}])

        def F10(self, symbol, name):
            return "详情正文"

    source = MootdxSource(client=Client())

    assert source.fetch_f10_catalog("000001.SZ").iloc[0]["title"] == "最新提示"
    assert source.fetch_f10_detail("000001.SZ", "最新提示") == "详情正文"


def test_mootdx_source_fetch_affair_files_uses_injected_fetcher() -> None:
    source = MootdxSource(client=object(), affair_files_fetcher=lambda: [{"filename": "gpcw20260331.zip"}])

    assert source.fetch_affair_files() == [{"filename": "gpcw20260331.zip"}]


class DailyProbeClient:
    def __init__(self, *, quotes: pd.DataFrame, bars: pd.DataFrame) -> None:
        self._quotes = quotes
        self._bars = bars
        self.calls: list[tuple[str, object]] = []

    def quotes(self, symbol: list[str]) -> pd.DataFrame:
        self.calls.append(("quotes", symbol))
        return self._quotes.copy()

    def bars(self, symbol: str, frequency: str, start: int, offset: int) -> pd.DataFrame:
        self.calls.append(("bars", (symbol, frequency, start, offset)))
        return self._bars.copy()


def _probe_quotes() -> pd.DataFrame:
    return pd.DataFrame([{"code": "000001", "price": 10.0, "last_close": 9.8}])


def _probe_bars() -> pd.DataFrame:
    return pd.DataFrame([{
        "datetime": "2026-07-30 15:00", "open": 9.8, "high": 10.2, "low": 9.7,
        "close": 10.0, "volume": 1000, "amount": 10000.0,
    }])


def test_daily_server_selector_prefers_healthy_requested_server_and_records_probe() -> None:
    requested = ("117.34.114.27", 7709)
    created: list[tuple[str, int]] = []

    def factory(**kwargs):
        created.append(kwargs["server"])
        return DailyProbeClient(quotes=_probe_quotes(), bars=_probe_bars())

    source = MootdxSource(quotes_factory=factory, server=requested, daily_server_candidates=(("220.178.55.71", 7709),))

    probe = source.select_daily_server()

    assert probe["requested_server"] == "117.34.114.27:7709"
    assert probe["selected_server"] == "117.34.114.27:7709"
    assert probe["switched"] is False
    assert probe["candidates"] == [{"server": "117.34.114.27:7709", "status": "healthy", "failure_class": "", "duration_seconds": pytest.approx(probe["candidates"][0]["duration_seconds"])}]
    assert created == [requested]


def test_daily_server_selector_switches_after_empty_quote_and_daily_response() -> None:
    requested = ("123.125.108.90", 7709)
    fallback = ("117.34.114.27", 7709)

    def factory(**kwargs):
        if kwargs["server"] == requested:
            return DailyProbeClient(quotes=pd.DataFrame(), bars=pd.DataFrame())
        return DailyProbeClient(quotes=_probe_quotes(), bars=_probe_bars())

    source = MootdxSource(quotes_factory=factory, server=requested, daily_server_candidates=(fallback,))

    probe = source.select_daily_server()

    assert probe["selected_server"] == "117.34.114.27:7709"
    assert probe["switched"] is True
    assert probe["candidates"][0]["failure_class"] == "empty_response"
    assert probe["candidates"][1]["status"] == "healthy"


def test_daily_server_selector_rejects_quote_only_endpoint_as_business_unavailable() -> None:
    requested = ("123.125.108.90", 7709)

    source = MootdxSource(
        quotes_factory=lambda **kwargs: DailyProbeClient(quotes=_probe_quotes(), bars=pd.DataFrame()),
        server=requested,
        daily_server_candidates=(),
    )

    with pytest.raises(RuntimeError, match="business_unavailable"):
        source.select_daily_server()

    assert source.daily_server_diagnostics["candidates"][0]["failure_class"] == "business_unavailable"
