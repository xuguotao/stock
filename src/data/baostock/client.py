"""Small, raw-preserving boundary around one Baostock SDK session."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator


class BaostockClientError(RuntimeError):
    """Raised when Baostock rejects a login or public API request."""


class BaostockSession:
    def __init__(self, api: Any) -> None:
        self._api = api

    def query(self, method: str, /, **kwargs: Any) -> list[dict[str, str]]:
        try:
            result = getattr(self._api, method)(**kwargs)
        except AttributeError as exc:
            raise BaostockClientError(f"baostock {method} is not a public API") from exc
        _raise_for_error(result, method)
        fields = [str(field) for field in getattr(result, "fields", [])]
        rows: list[dict[str, str]] = []
        while result.next():
            values = result.get_row_data()
            rows.append(dict(zip(fields, values, strict=True)))
        return rows


class BaostockClient:
    def __init__(self, *, login_fn: Callable[[], Any] | None = None, logout_fn: Callable[[], Any] | None = None, api: Any | None = None) -> None:
        if login_fn is None or logout_fn is None or api is None:
            try:
                import baostock as bs
            except ModuleNotFoundError as exc:
                raise RuntimeError("baostock is not installed; run uv sync --extra market") from exc
            login_fn, logout_fn, api = login_fn or bs.login, logout_fn or bs.logout, api or bs
        self._login_fn, self._logout_fn, self._api = login_fn, logout_fn, api

    @contextmanager
    def session(self) -> Iterator[BaostockSession]:
        _raise_for_error(self._login_fn(), "login")
        try:
            yield BaostockSession(self._api)
        finally:
            self._logout_fn()


def _raise_for_error(result: Any, operation: str) -> None:
    code = str(getattr(result, "error_code", ""))
    if code == "0":
        return
    raise BaostockClientError(f"baostock {operation} failed ({code}): {getattr(result, 'error_msg', 'unknown error')}")
