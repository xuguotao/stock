"""Read-only, monthly quality census for Mootdx daily history."""

from __future__ import annotations

import json
from calendar import monthrange
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from typing import Any, Iterable

HISTORY_SOURCE_RUN = "9317b6f02a724637baa3f9592c1ece12"
CLASSIFICATIONS = ("covered", "source_confirmed_no_data", "needs_review", "source_missing")
QUERY_CONTRACT_VERSION = "mootdx-daily-history-quality-census/v1"


@dataclass(frozen=True)
class CensusOptions:
    start_date: date
    end_date: date
    source_run_id: str = HISTORY_SOURCE_RUN
    symbols: tuple[str, ...] = ()
    sample_limit: int = 20


def month_bounds(start_date: date, end_date: date) -> list[tuple[date, date]]:
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    result = []
    current = date(start_date.year, start_date.month, 1)
    while current <= end_date:
        last = date(current.year, current.month, monthrange(current.year, current.month)[1])
        result.append((max(current, start_date), min(last, end_date)))
        current = date(current.year + (current.month == 12), 1 if current.month == 12 else current.month + 1, 1)
    return result


def classify_key(*, online_readable: bool, history_present: bool, no_data: bool, review_reason: str, no_data_reason: str = "history_progress_no_data") -> tuple[str, str]:
    if online_readable:
        return "covered", "online_succeeded_ingestion"
    if no_data:
        return "source_confirmed_no_data", no_data_reason
    if history_present:
        return "needs_review", "history_present_online_missing"
    if review_reason:
        return "needs_review", review_reason
    return "source_missing", "history_source_absent"


def run_census(client: Any, options: CensusOptions) -> dict[str, Any]:
    """Return a bounded-query census. This function intentionally never writes."""
    if options.sample_limit < 1:
        raise ValueError("sample_limit must be positive")
    source = _one(client.execute(
        "select status, started_at, finished_at from mootdx_history_backfill_runs final where run_id = %(run_id)s",
        {"run_id": options.source_run_id},
    ))
    if not source or str(source[0]) != "succeeded":
        raise ValueError(f"history source run is not succeeded: {options.source_run_id}")
    members = _members(client, options)
    lifecycle = _lifecycle(client, members, options.source_run_id)
    progress = _progress(client, options.source_run_id)
    calendar_bounds = _calendar_bounds(client)
    monthly = [
        _census_month(client, options, start, end, members, lifecycle, progress, calendar_bounds)
        for start, end in month_bounds(options.start_date, options.end_date)
    ]
    totals: Counter[str] = Counter()
    for row in monthly:
        for key, value in row["counts"].items():
            totals[key] += int(value)
    return {
        "contract_version": QUERY_CONTRACT_VERSION,
        "source_run": {"run_id": options.source_run_id, "status": str(source[0]), "started_at": _iso(source[1]), "finished_at": _iso(source[2])},
        "parameters": {"start_date": options.start_date.isoformat(), "end_date": options.end_date.isoformat(), "symbols": len(members), "sample_limit": options.sample_limit},
        "months": monthly,
        "totals": dict(sorted(totals.items())),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# Mootdx 日线历史范围质量普查", "", f"范围：{report['parameters']['start_date']} 至 {report['parameters']['end_date']}  ", f"history source run：`{report['source_run']['run_id']}`", "", "| 月份 | 应有键 | covered | no_data | needs_review | source_missing |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for month in report["months"]:
        counts = month["counts"]
        lines.append("| {month} | {expected_keys} | {covered} | {no_data} | {review} | {missing} |".format(month=month["month"], expected_keys=counts["expected_keys"], covered=counts["covered"], no_data=counts["source_confirmed_no_data"], review=counts["needs_review"], missing=counts["source_missing"]))
    for month in report["months"]:
        if not month["samples"]:
            continue
        lines.extend(["", f"## {month['month']} 样例"])
        for classification in CLASSIFICATIONS:
            for sample in month["samples"].get(classification, []):
                lines.append(f"- `{sample['symbol']}` {sample['trade_date']} — {classification}: {sample['reason']}")
    return "\n".join(lines) + "\n"


def json_text(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"


def symbols_fingerprint(symbols: Iterable[str]) -> str:
    return sha256("\n".join(sorted(set(symbols))).encode()).hexdigest()


def _census_month(client: Any, options: CensusOptions, start: date, end: date, members: set[str], lifecycle: dict[str, date | None], progress: dict[str, str], calendar_bounds: tuple[date | None, date | None]) -> dict[str, Any]:
    params = {"start_date": start, "end_date": end, "run_id": options.source_run_id, "symbols": tuple(sorted(members))}
    trade_dates = {row[0] for row in client.execute("select date from trade_calendar final where is_open = 1 and date >= %(start_date)s and date <= %(end_date)s", params)}
    history = {(str(row[0]), row[1]) for row in client.execute("select symbol, trade_date from mootdx_stock_daily_history final where backfill_run_id = %(run_id)s and trade_date >= %(start_date)s and trade_date <= %(end_date)s and symbol in %(symbols)s", params)}
    online_rows = client.execute("select k.symbol, k.trade_date, k.open, k.high, k.low, k.close, k.volume, k.amount, k.ingest_seq, ifNull(i.status, 'missing_run') from (select * from mootdx_stock_kline final where frequency = 'daily' and trade_date >= %(start_date)s and trade_date <= %(end_date)s and symbol in %(symbols)s) as k left join (select * from mootdx_ingestion_runs final) as i on k.ingest_seq = i.ingest_seq", params)
    online: dict[tuple[str, date], list[tuple[Any, ...]]] = defaultdict(list)
    for row in online_rows:
        online[(str(row[0]), row[1])].append(row)
    verdicts = {(str(row[0]), row[1]): str(row[2]) for row in client.execute("select symbol, trade_date, argMax(verdict, verified_at) from mootdx_daily_gap_verifications final where frequency = 'daily' and trade_date >= %(start_date)s and trade_date <= %(end_date)s and symbol in %(symbols)s group by symbol, trade_date", params)}
    expected = {(symbol, day) for day in trade_dates for symbol in members if lifecycle.get(symbol) is not None and lifecycle[symbol] <= day}
    calendar_start, calendar_end = calendar_bounds
    unavailable_days = sum(1 for day in _days(start, end) if calendar_start is None or calendar_end is None or day < calendar_start or day > calendar_end)
    counts: Counter[str] = Counter(expected_symbols=len({symbol for symbol, _ in expected}), expected_keys=len(expected), calendar_unavailable_days=unavailable_days)
    samples: dict[str, list[dict[str, Any]]] = defaultdict(list)
    anomalies: Counter[str] = Counter()
    duplicate_effective = 0
    for key, rows in online.items():
        readable = [row for row in rows if _is_readable_online_row(row)]
        if readable:
            duplicate_effective += max(0, len(readable) - 1)
            for row in readable:
                _anomalies(anomalies, row)
    for symbol, trade_date in sorted(expected):
        rows = online.get((symbol, trade_date), [])
        readable = any(_is_readable_online_row(row) for row in rows)
        verdict = verdicts.get((symbol, trade_date), "")
        review_reason = f"gap_verdict_{verdict}" if verdict in {"available", "error"} else ""
        no_data_reason = "history_progress_no_data" if progress.get(symbol) == "no_data" else "gap_verification_no_data"
        classification, reason = classify_key(online_readable=readable, history_present=(symbol, trade_date) in history, no_data=progress.get(symbol) == "no_data" or verdict == "no_data", review_reason=review_reason, no_data_reason=no_data_reason)
        counts[classification] += 1
        if len(samples[classification]) < options.sample_limit:
            samples[classification].append({"symbol": symbol, "trade_date": trade_date.isoformat(), "reason": reason, "history_source_run": options.source_run_id, "online_ingestion_statuses": sorted({str(row[9]) for row in rows}), "gap_verdict": verdict or None})
    counts["missing_keys"] = counts["expected_keys"] - counts["covered"]
    counts["duplicate_effective_keys"] = duplicate_effective
    for key, value in anomalies.items():
        counts[key] = value
    for classification in CLASSIFICATIONS:
        counts[classification] += 0
    return {"month": start.strftime("%Y-%m"), "range": {"start_date": start.isoformat(), "end_date": end.isoformat()}, "counts": {key: int(counts[key]) for key in sorted(counts)}, "samples": {key: samples[key] for key in CLASSIFICATIONS if samples[key]}}


def _members(client: Any, options: CensusOptions) -> set[str]:
    rows = client.execute("select symbol from mootdx_history_backfill_members where run_id = %(run_id)s", {"run_id": options.source_run_id})
    frozen = {str(row[0]) for row in rows}
    requested = set(options.symbols)
    return frozen & requested if requested else frozen


def _lifecycle(client: Any, members: set[str], source_run_id: str) -> dict[str, date | None]:
    if not members:
        return {}
    codes = tuple(sorted({symbol.split(".")[0] for symbol in members}))
    stock_rows = client.execute("select symbol, toDateOrNull(nullIf(list_date, '')) from stocks final where symbol in %(codes)s", {"codes": codes})
    values = {str(row[0]): row[1] for row in stock_rows}
    earliest_rows = client.execute("select symbol, min(trade_date) from mootdx_stock_daily_history final where backfill_run_id = %(run_id)s and symbol in %(symbols)s group by symbol", {"run_id": source_run_id, "symbols": tuple(sorted(members))})
    earliest = {str(row[0]): row[1] for row in earliest_rows}
    return {symbol: values.get(symbol.split(".")[0]) or earliest.get(symbol) for symbol in members}


def _progress(client: Any, run_id: str) -> dict[str, str]:
    return {str(row[0]): str(row[1]) for row in client.execute("select symbol, status from mootdx_history_backfill_progress final where run_id = %(run_id)s", {"run_id": run_id})}


def _calendar_bounds(client: Any) -> tuple[date | None, date | None]:
    row = _one(client.execute("select min(date), max(date) from trade_calendar final"))
    return (row[0], row[1]) if row else (None, None)


def _anomalies(counts: Counter[str], row: tuple[Any, ...]) -> None:
    _symbol, _day, open_, high, low, close, volume, amount, _seq, _status = row
    counts["close_le_zero"] += int(close <= 0)
    counts["high_lt_low"] += int(high < low)
    counts["open_or_close_outside_range"] += int(open_ < low or open_ > high or close < low or close > high)
    counts["volume_lt_zero"] += int(volume < 0)
    counts["amount_lt_zero"] += int(amount < 0)


def _is_readable_online_row(row: tuple[Any, ...]) -> bool:
    """Accept succeeded ingestion runs plus the immutable pre-ingestion Mootdx baseline."""
    _symbol, _day, _open, _high, _low, _close, _volume, _amount, ingest_seq, ingestion_status = row
    return ingestion_status == "succeeded" or int(ingest_seq) == 0


def _days(start: date, end: date) -> Iterable[date]:
    from datetime import timedelta
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def _one(rows: list[tuple[Any, ...]]) -> tuple[Any, ...] | None:
    return rows[0] if rows else None


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return value.isoformat() if isinstance(value, date) else None
