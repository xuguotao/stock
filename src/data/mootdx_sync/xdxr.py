"""XDXR extraction and append-only versioning helpers."""

from __future__ import annotations

import json
from datetime import date
from hashlib import sha256
from time import perf_counter
from typing import Any

from . import common as _common_helpers


def _xdxr_rows(source: Any, symbols: list[str], *, run_id: str = "") -> tuple[list[tuple], list[tuple], dict[str, Any]]:
    ingested_at = _common_helpers._now()
    rows: list[tuple] = []
    audit_rows: list[tuple] = []
    empty_symbols: list[str] = []
    success_symbols: list[str] = []
    failed_symbols: list[dict[str, str]] = []
    invalid_event_rows = 0
    request_seconds = 0.0
    parse_seconds = 0.0
    consecutive_errors = 0
    circuit_breaker_triggered = False
    for symbol in symbols:
        requested_at = _common_helpers._now()
        request_started = perf_counter()
        try:
            frame = source.fetch_xdxr(symbol)
        except Exception as exc:  # noqa: BLE001 - xdxr diagnostics should keep the batch auditable.
            request_ms = (perf_counter() - request_started) * 1000
            request_seconds += request_ms / 1000
            error = f"{type(exc).__name__}: {str(exc)}"[:240]
            failed_symbols.append({"symbol": symbol, "error": error})
            audit_rows.append((run_id, symbol, requested_at, "error", 0, request_ms, None, error, []))
            consecutive_errors += 1
            if consecutive_errors >= 3:
                circuit_breaker_triggered = True
                break
            continue
        request_ms = (perf_counter() - request_started) * 1000
        request_seconds += request_ms / 1000
        parse_started = perf_counter()
        frame = _common_helpers._safe_frame(frame)
        if frame.empty:
            empty_symbols.append(symbol)
            parse_ms = (perf_counter() - parse_started) * 1000
            parse_seconds += parse_ms / 1000
            audit_rows.append((run_id, symbol, requested_at, "empty", 0, request_ms, parse_ms, "", list(frame.columns)))
            consecutive_errors = 0
            continue
        symbol_event_rows = 0
        for _, row in _common_helpers._safe_frame(frame).iterrows():
            event_date = _common_helpers._ymd_date(row)
            if event_date is None:
                invalid_event_rows += 1
                continue
            rows.append((
                symbol,
                event_date,
                int(_common_helpers._float(row.get("category"))),
                str(row.get("name") or ""),
                _common_helpers._nullable_float(row.get("fenhong")),
                _common_helpers._nullable_float(row.get("peigujia")),
                _common_helpers._nullable_float(row.get("songzhuangu")),
                _common_helpers._nullable_float(row.get("peigu")),
                _common_helpers._nullable_float(row.get("suogu")),
                _common_helpers._nullable_float(row.get("panqianliutong")),
                _common_helpers._nullable_float(row.get("panhouliutong")),
                _common_helpers._nullable_float(row.get("qianzongguben")),
                _common_helpers._nullable_float(row.get("houzongguben")),
                ingested_at,
                _common_helpers._json(row.to_dict()),
            ))
            symbol_event_rows += 1
        parse_ms = (perf_counter() - parse_started) * 1000
        parse_seconds += parse_ms / 1000
        success_symbols.append(symbol)
        audit_rows.append((
            run_id,
            symbol,
            requested_at,
            "success",
            symbol_event_rows,
            request_ms,
            parse_ms,
            "",
            list(frame.columns),
        ))
        consecutive_errors = 0
    diagnostics = {
        "target_symbols": len(symbols),
        "requested_symbols": len(audit_rows),
        "success_symbols": len(success_symbols),
        "event_rows": len(rows),
        "empty_symbols_count": len(empty_symbols),
        "invalid_event_rows": invalid_event_rows,
        "failed_symbols_count": len(failed_symbols),
        "failed_symbols_sample": failed_symbols[:20],
        "request_seconds": round(request_seconds, 6),
        "parse_seconds": round(parse_seconds, 6),
        "circuit_breaker_triggered": circuit_breaker_triggered,
    }
    return rows, audit_rows, diagnostics


def _xdxr_version_rows(
    client: Any | None,
    event_rows: list[tuple],
    audit_rows: list[tuple],
    *,
    ingest_seq: int,
) -> tuple[list[tuple], list[tuple]]:
    """Return changed event versions and one immutable observation per attempted symbol."""
    hashes_by_key = {_xdxr_event_key(row): _xdxr_content_hash(row) for row in event_rows}
    latest_hashes = _latest_xdxr_content_hashes(
        client,
        sorted({str(row[1]) for row in audit_rows}),
    )
    observed_at = _common_helpers._now()
    versions = []
    for row in event_rows:
        event_key = _xdxr_event_key(row)
        content_hash = hashes_by_key[event_key]
        if latest_hashes.get(event_key) == content_hash:
            continue
        versions.append((
            ingest_seq,
            *row[:13],
            content_hash,
            row[14],
            observed_at,
            0,
        ))
    hashes_by_symbol: dict[str, list[str]] = {}
    for (symbol, _, _), content_hash in hashes_by_key.items():
        hashes_by_symbol.setdefault(symbol, []).append(content_hash)
    observations = []
    for _, symbol, _, status, event_count, request_ms, parse_ms, error, _ in audit_rows:
        succeeded = status in {"success", "empty"}
        event_set_hash = _event_set_hash(hashes_by_symbol.get(symbol, [])) if succeeded else ""
        observations.append((
            ingest_seq,
            symbol,
            observed_at,
            "succeeded" if succeeded else "failed",
            event_count,
            event_set_hash,
            request_ms,
            parse_ms,
            error,
        ))
    return versions, observations


def _latest_xdxr_content_hashes(client: Any | None, symbols: list[str]) -> dict[tuple[str, date, int], str]:
    if client is None or not symbols:
        return {}
    escaped_symbols = ", ".join(f"'{symbol.replace(chr(39), chr(39) * 2)}'" for symbol in symbols)
    rows = client.execute(
        "select version.symbol, version.event_date, version.category, "
        "argMax(version.content_hash, version.ingest_seq) "
        "from mootdx_xdxr_event_versions as version "
        "inner join (select ingest_seq from mootdx_ingestion_runs final where status = 'succeeded') as run "
        "on version.ingest_seq = run.ingest_seq "
        f"where version.symbol in ({escaped_symbols}) "
        "group by version.symbol, version.event_date, version.category"
    )
    return {
        (str(row[0]), row[1], int(row[2])): str(row[3])
        for row in rows
    }


def _xdxr_content_hash(row: tuple) -> str:
    business_values = [value.isoformat() if isinstance(value, date) else value for value in row[:13]]
    payload = json.dumps(business_values, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def _xdxr_event_key(row: tuple) -> tuple[str, date, int]:
    return str(row[0]), row[1], int(row[2])


def _event_set_hash(content_hashes: list[str]) -> str:
    payload = json.dumps(sorted(content_hashes), separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()
