"""Catalog universe resolution and lifecycle helpers for Mootdx sync."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.core.constants import is_st

from .common import _json, _market_code, _now


def _resolve_symbols(
    source: Any,
    *,
    symbols: list[str] | None,
    limit: int,
    client: Any | None = None,
    include_beijing: bool = False,
) -> list[str]:
    if symbols:
        result = list(dict.fromkeys(symbols))
    else:
        result = _latest_catalog_symbols(client, include_beijing=include_beijing)
        if not result:
            result = [stock.symbol for stock in source.fetch_stock_list() if not getattr(stock, "is_st", False)]
    if limit > 0:
        return result[:limit]
    return result


def _resolve_xdxr_symbols(
    source: Any,
    *,
    limit: int,
    client: Any | None = None,
    include_beijing: bool = False,
) -> list[str]:
    """Resolve the historical company-action universe, not the strategy universe."""
    result = _latest_catalog_symbols(
        client,
        include_beijing=include_beijing,
        include_st=True,
        include_inactive=True,
    )
    if not result:
        result = [stock.symbol for stock in source.fetch_stock_list()]
    return result[:limit] if limit > 0 else result


def _latest_catalog_symbols(
    client: Any | None,
    *,
    include_beijing: bool,
    include_st: bool = False,
    include_inactive: bool = False,
) -> list[str]:
    if client is None:
        return []
    try:
        rows = client.execute(
            "select symbol, argMax(market, captured_at), argMax(is_st, captured_at), argMax(is_active, captured_at) "
            "from mootdx_stock_catalog group by symbol order by symbol"
        )
    except Exception:  # noqa: BLE001 - empty or missing catalog falls back to source stock list.
        return []
    symbols = []
    allowed_markets = {0, 1, *({2} if include_beijing else set())}
    for row in rows:
        symbol = str(row[0] or "")
        market = int(row[1])
        is_st_flag = int(row[2])
        is_active_flag = int(row[3]) if len(row) > 3 else 1
        if (
            symbol
            and market in allowed_markets
            and (include_st or not is_st_flag)
            and (include_inactive or is_active_flag)
        ):
            symbols.append(symbol)
    return symbols


def _stock_catalog_rows(
    source: Any,
    symbols: list[str] | None,
    client: Any,
    *,
    run_id: str,
) -> tuple[list[tuple], dict[str, Any], list[tuple]]:
    captured_at = _now()
    selected = set(symbols) if symbols is not None else None
    latest = _latest_catalog_by_symbol(client)
    source_snapshot: dict[str, tuple] = {}
    source_rows = source.fetch_stock_list()
    for stock in source_rows:
        if selected is not None and stock.symbol not in selected:
            continue
        market_code = _market_code(stock.symbol)
        is_st_flag = 1 if stock.is_st or is_st(stock.name) else 0
        # Mootdx may expose newly listed stock codes as integers, while the
        # ClickHouse catalog schema stores ``code`` as String.
        source_snapshot[stock.symbol] = (market_code, str(stock.code or ""), stock.name, is_st_flag)
    source_symbols = set(source_snapshot)
    common_symbols = source_symbols & set(latest)
    previous_active_symbols = {symbol for symbol, snapshot in latest.items() if snapshot[4]}
    audit = _catalog_audit({"source_symbols": len(source_symbols)}, previous_symbols=len(previous_active_symbols))
    snapshot_healthy = audit["status"] == "healthy"
    rows = []
    dormant_symbols = 0
    for symbol, current in source_snapshot.items():
        previous = latest.get(symbol)
        reactivated = previous is not None and not previous[4]
        if previous is not None and previous[:4] == current and previous[4] and previous[5] == 0:
            continue
        rows.append(_catalog_row(
            captured_at, symbol, current, is_active=1, missing_catalog_runs=0,
            last_seen_at=captured_at, deactivated_at=None,
            reactivated_at=captured_at if reactivated else None,
        ))
    if snapshot_healthy:
        for symbol in sorted(set(latest) - source_symbols):
            previous = latest[symbol]
            next_missing_runs = previous[5] + 1
            next_active = 0 if next_missing_runs >= 2 else previous[4]
            if not next_active:
                dormant_symbols += 1
            rows.append(_catalog_row(
                captured_at, symbol, previous[:4], is_active=next_active,
                missing_catalog_runs=next_missing_runs, last_seen_at=previous[6],
                deactivated_at=captured_at if previous[4] and not next_active else previous[7],
                reactivated_at=None,
            ))
    diagnostics: dict[str, Any] = {
        "source_symbols": len(source_symbols),
        "inserted_symbols": len(rows),
        "new_symbols": len(source_symbols - set(latest)),
        "changed_symbols": sum(source_snapshot[symbol] != latest[symbol][:4] for symbol in common_symbols),
        "removed_symbols": len(set(latest) - source_symbols),
        "dormant_symbols": dormant_symbols,
        "st_changed_symbols": sum(source_snapshot[symbol][3] != latest[symbol][3] for symbol in common_symbols),
    }
    diagnostics["audit"] = audit
    return rows, diagnostics, _catalog_change_event_rows(
        captured_at=captured_at,
        source_snapshot=source_snapshot,
        latest_snapshot=latest,
        run_id=run_id,
        snapshot_healthy=snapshot_healthy,
    )


def _catalog_change_event_rows(
    *,
    captured_at: datetime,
    source_snapshot: dict[str, tuple],
    latest_snapshot: dict[str, tuple],
    run_id: str,
    snapshot_healthy: bool,
) -> list[tuple]:
    rows = []
    for symbol in sorted(set(source_snapshot) - set(latest_snapshot)):
        rows.append(_catalog_change_event_row(captured_at, symbol, "added", None, source_snapshot[symbol], run_id))
    if snapshot_healthy:
        for symbol in sorted(set(latest_snapshot) - set(source_snapshot)):
            previous = latest_snapshot[symbol]
            if previous[4] and previous[5] + 1 >= 2:
                rows.append(_catalog_change_event_row(captured_at, symbol, "removed", previous[:4], None, run_id))
    for symbol in sorted(set(source_snapshot) & set(latest_snapshot)):
        previous = latest_snapshot[symbol][:4]
        current = source_snapshot[symbol]
        if previous[2] != current[2]:
            rows.append(_catalog_change_event_row(captured_at, symbol, "name_changed", previous, current, run_id))
        if previous[3] != current[3]:
            rows.append(_catalog_change_event_row(captured_at, symbol, "st_changed", previous, current, run_id))
        if previous[0] != current[0]:
            rows.append(_catalog_change_event_row(captured_at, symbol, "market_changed", previous, current, run_id))
    return rows


def _catalog_change_event_row(
    event_at: datetime,
    symbol: str,
    event_type: str,
    previous: tuple | None,
    current: tuple | None,
    run_id: str,
) -> tuple:
    return (
        event_at,
        symbol,
        event_type,
        _json(_catalog_snapshot_json(previous)),
        _json(_catalog_snapshot_json(current)),
        run_id,
        "mootdx",
    )


def _catalog_snapshot_json(snapshot: tuple | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    return {"market": snapshot[0], "code": snapshot[1], "name": snapshot[2], "is_st": snapshot[3]}


def _catalog_audit(diagnostics: dict[str, Any], *, previous_symbols: int) -> dict[str, Any]:
    if diagnostics["source_symbols"] == 0:
        return {"status": "failed", "reasons": ["catalog_source_empty"]}
    if previous_symbols and abs(diagnostics["source_symbols"] - previous_symbols) / previous_symbols > 0.02:
        return {"status": "degraded", "reasons": ["catalog_count_changed"]}
    return {"status": "healthy", "reasons": []}


def _latest_catalog_by_symbol(client: Any) -> dict[str, tuple]:
    if client is None:
        return {}
    try:
        rows = client.execute(
            "select symbol, argMax(market, captured_at), argMax(code, captured_at), "
            "argMax(name, captured_at), argMax(is_st, captured_at), argMax(is_active, captured_at), "
            "argMax(missing_catalog_runs, captured_at), argMax(last_seen_at, captured_at), "
            "argMax(deactivated_at, captured_at) "
            "from mootdx_stock_catalog group by symbol"
        )
    except Exception:  # noqa: BLE001 - missing table or unreadable catalog => treat as empty.
        return {}
    return {
        row[0]: (
            int(row[1]), row[2], row[3], int(row[4]),
            int(row[5]) if len(row) > 5 else 1,
            int(row[6]) if len(row) > 6 else 0,
            row[7] if len(row) > 7 else None,
            row[8] if len(row) > 8 else None,
        )
        for row in rows
    }


def _catalog_row(
    captured_at: datetime,
    symbol: str,
    snapshot: tuple,
    *,
    is_active: int,
    missing_catalog_runs: int,
    last_seen_at: datetime | None,
    deactivated_at: datetime | None,
    reactivated_at: datetime | None,
) -> tuple:
    return (
        captured_at, snapshot[0], symbol, snapshot[1], snapshot[2], snapshot[3], is_active,
        missing_catalog_runs, last_seen_at, deactivated_at, reactivated_at, "mootdx",
        _json({"symbol": symbol, "code": snapshot[1], "name": snapshot[2]}),
    )
