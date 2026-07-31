"""Source-isolated historical daily-bar baseline primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal


ComparisonCategory = Literal[
    "both_match", "price_conflict", "amount_or_volume_conflict", "mootdx_only",
    "baostock_only", "both_missing", "source_error", "invalid_row",
]


@dataclass(frozen=True)
class ComparisonTolerance:
    rule_version: str = "v1"
    amount_relative: float = 0.00001
    volume_relative: float = 0.00001


@dataclass(frozen=True)
class DailyBarEvidence:
    baseline_run_id: str
    source_request_id: str
    source: Literal["mootdx", "baostock"]
    symbol: str
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    raw_volume: int
    raw_amount: float
    normalized_volume_shares: int
    source_status: str
    raw_json: str
    captured_at: datetime


@dataclass(frozen=True)
class DailyBarComparison:
    category: ComparisonCategory
    tolerance_rule_version: str = "v1"


def _is_valid_ohlcv(value: DailyBarEvidence) -> bool:
    if value.source_status != "valid":
        return False
    if min(value.open, value.high, value.low, value.close) <= 0:
        return False
    if value.high < max(value.open, value.low, value.close):
        return False
    if value.low > min(value.open, value.high, value.close):
        return False
    return value.normalized_volume_shares >= 0 and value.raw_amount >= 0


def _relative_difference(left: float, right: float) -> float:
    return abs(left - right) / max(abs(left), abs(right), 1.0)


def classify_daily_bar_pair(
    mootdx: DailyBarEvidence | None,
    baostock: DailyBarEvidence | None,
    *,
    mootdx_request_status: str = "success",
    baostock_request_status: str = "success",
    tolerance: ComparisonTolerance = ComparisonTolerance(),
) -> DailyBarComparison:
    if "error" in {mootdx_request_status, baostock_request_status}:
        return DailyBarComparison("source_error", tolerance.rule_version)
    if mootdx is not None and not _is_valid_ohlcv(mootdx):
        return DailyBarComparison("invalid_row", tolerance.rule_version)
    if baostock is not None and not _is_valid_ohlcv(baostock):
        return DailyBarComparison("invalid_row", tolerance.rule_version)
    if mootdx is None and baostock is None:
        return DailyBarComparison("both_missing", tolerance.rule_version)
    if mootdx is None:
        return DailyBarComparison("baostock_only", tolerance.rule_version)
    if baostock is None:
        return DailyBarComparison("mootdx_only", tolerance.rule_version)
    if (mootdx.open, mootdx.high, mootdx.low, mootdx.close) != (baostock.open, baostock.high, baostock.low, baostock.close):
        return DailyBarComparison("price_conflict", tolerance.rule_version)
    if _relative_difference(mootdx.raw_amount, baostock.raw_amount) > tolerance.amount_relative:
        return DailyBarComparison("amount_or_volume_conflict", tolerance.rule_version)
    if _relative_difference(mootdx.normalized_volume_shares, baostock.normalized_volume_shares) > tolerance.volume_relative:
        return DailyBarComparison("amount_or_volume_conflict", tolerance.rule_version)
    return DailyBarComparison("both_match", tolerance.rule_version)
