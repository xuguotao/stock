from __future__ import annotations

from datetime import datetime


class Session:
    def __init__(self, responses): self.responses = responses
    def query(self, name, **kwargs): return self.responses[name](**kwargs) if callable(self.responses[name]) else self.responses[name]


def test_collectors_preserve_raw_rows_and_explicit_metadata_keys() -> None:
    from src.data.baostock.stock_catalog import collect_stock_catalog
    from src.data.baostock.stock_basic import collect_stock_basic
    from src.data.baostock.trade_dates import collect_trade_dates
    session = Session({
        "query_trade_dates": lambda **kwargs: [{"calendar_date": "2026-01-02", "is_trading_day": "1"}],
        "query_all_stock": [{"code": "sz.000001", "code_name": "平安银行", "tradeStatus": "1"}],
        "query_stock_basic": lambda **kwargs: [{"code": kwargs["code"], "ipoDate": "1991-04-03", "outDate": "", "type": "1", "status": "1"}],
    })
    assert collect_trade_dates(session, "2026-01-01", "2026-01-03")[0]["calendar_date"] == "2026-01-02"
    assert collect_stock_catalog(session, "2026-01-03")[0]["symbol"] == "000001.SZ"
    basics, failures = collect_stock_basic(session, symbols=["000001.SZ"])
    assert basics[0]["ipo_date"] == "1991-04-03" and basics[0]["raw_json"]
    assert failures == []


def test_stock_basic_continues_after_individual_failure() -> None:
    from src.data.baostock.stock_basic import collect_stock_basic
    def query(**kwargs):
        if kwargs["code"] == "sz.000002": raise RuntimeError("network")
        return [{"code": kwargs["code"], "ipoDate": "", "outDate": "", "type": "1", "status": "1"}]
    rows, failures = collect_stock_basic(Session({"query_stock_basic": query}), symbols=["000001.SZ", "000002.SZ"])
    assert len(rows) == 1 and failures == [{"symbol": "000002.SZ", "error": "network"}]
