from __future__ import annotations

import pytest


class Result:
    def __init__(self, code: str = "0", msg: str = "ok", fields: list[str] | None = None, rows: list[list[str]] | None = None) -> None:
        self.error_code, self.error_msg, self.fields, self.rows, self.index = code, msg, fields or [], rows or [], 0

    def next(self) -> bool:
        return self.index < len(self.rows)

    def get_row_data(self) -> list[str]:
        value = self.rows[self.index]
        self.index += 1
        return value


def test_session_logs_out_and_preserves_result_data() -> None:
    from src.data.baostock.client import BaostockClient

    calls: list[str] = []
    class Api:
        def query_trade_dates(self, **kwargs):
            assert kwargs == {"start_date": "2026-01-01"}
            return Result(fields=["calendar_date", "is_trading_day"], rows=[["2026-01-01", "0"]])

    client = BaostockClient(login_fn=lambda: calls.append("login") or Result(), logout_fn=lambda: calls.append("logout"), api=Api())
    with client.session() as session:
        assert session.query("query_trade_dates", start_date="2026-01-01") == [{"calendar_date": "2026-01-01", "is_trading_day": "0"}]
    assert calls == ["login", "logout"]


def test_login_or_query_error_is_translated_and_logout_is_guaranteed() -> None:
    from src.data.baostock.client import BaostockClient, BaostockClientError

    calls: list[str] = []
    class Api:
        def query_all_stock(self):
            return Result("100", "network")

    client = BaostockClient(login_fn=lambda: Result(), logout_fn=lambda: calls.append("logout"), api=Api())
    with pytest.raises(BaostockClientError, match="query_all_stock.*network"):
        with client.session() as session:
            session.query("query_all_stock")
    assert calls == ["logout"]


def test_login_failure_does_not_open_a_session_or_logout() -> None:
    from src.data.baostock.client import BaostockClient, BaostockClientError

    client = BaostockClient(login_fn=lambda: Result("1", "denied"), logout_fn=lambda: pytest.fail("logout"), api=object())
    with pytest.raises(BaostockClientError, match="login.*denied"):
        with client.session():
            pass
