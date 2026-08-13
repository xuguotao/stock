from datetime import date

import pytest


def test_classify_key_prioritizes_readable_coverage() -> None:
    from src.data.mootdx_daily_history_quality_census import classify_key

    assert classify_key(online_readable=True, history_present=False, no_data=False, review_reason="") == ("covered", "online_succeeded_ingestion")


def test_classify_key_preserves_explicit_no_data_evidence() -> None:
    from src.data.mootdx_daily_history_quality_census import classify_key

    assert classify_key(online_readable=False, history_present=False, no_data=True, review_reason="", no_data_reason="gap_verification_no_data") == ("source_confirmed_no_data", "gap_verification_no_data")


@pytest.mark.parametrize(
    ("online_readable", "history_present", "no_data", "review_reason", "expected"),
    [
        (False, False, True, "", ("source_confirmed_no_data", "history_progress_no_data")),
        (False, True, False, "", ("needs_review", "history_present_online_missing")),
        (False, False, False, "gap_verdict_available", ("needs_review", "gap_verdict_available")),
        (False, False, False, "", ("source_missing", "history_source_absent")),
        (False, False, True, "gap_verdict_available", ("source_confirmed_no_data", "history_progress_no_data")),
    ],
)
def test_classify_key_keeps_unconfirmed_absence_distinct(
    online_readable: bool, history_present: bool, no_data: bool, review_reason: str, expected: tuple[str, str]
) -> None:
    from src.data.mootdx_daily_history_quality_census import classify_key

    assert classify_key(
        online_readable=online_readable,
        history_present=history_present,
        no_data=no_data,
        review_reason=review_reason,
    ) == expected


def test_month_bounds_rejects_inverted_range() -> None:
    from src.data.mootdx_daily_history_quality_census import month_bounds

    with pytest.raises(ValueError, match="start_date"):
        month_bounds(date(2026, 8, 1), date(2026, 7, 31))


def test_run_census_uses_monthly_reads_and_excludes_failed_ingestion_rows() -> None:
    from src.data.mootdx_daily_history_quality_census import CensusOptions, run_census

    client = _CensusClient()
    report = run_census(client, CensusOptions(start_date=date(2026, 7, 1), end_date=date(2026, 7, 2), sample_limit=3))

    counts = report["months"][0]["counts"]
    assert counts["expected_keys"] == 2
    assert counts["covered"] == 1
    assert counts["needs_review"] == 1
    assert counts["source_confirmed_no_data"] == 0
    assert counts["source_missing"] == 0
    assert counts["close_le_zero"] == 1
    assert counts["high_lt_low"] == 1
    assert counts["open_or_close_outside_range"] == 1
    assert counts["volume_lt_zero"] == 1
    assert counts["amount_lt_zero"] == 1
    assert counts["duplicate_effective_keys"] == 0
    assert all("start_date" in params and "end_date" in params for query, params in client.queries if "trade_date >=" in query)
    assert not any(word in " ".join(query.lower().split()) for query, _params in client.queries for word in (" insert ", " update ", " delete ", " optimize ", " alter "))


def test_run_census_marks_no_data_and_source_missing_and_marks_calendar_gap_unavailable() -> None:
    from src.data.mootdx_daily_history_quality_census import CensusOptions, render_markdown, run_census

    client = _CensusClient(no_data=True, calendar_only_first_day=True)
    report = run_census(client, CensusOptions(start_date=date(2026, 7, 1), end_date=date(2026, 7, 2)))

    counts = report["months"][0]["counts"]
    assert counts["expected_keys"] == 1
    assert counts["source_confirmed_no_data"] == 1
    assert counts["calendar_unavailable_days"] == 0
    assert "source_confirmed_no_data" in render_markdown(report)


def test_run_census_counts_legacy_mootdx_sequence_zero_as_covered() -> None:
    from src.data.mootdx_daily_history_quality_census import CensusOptions, run_census

    client = _CensusClient(legacy_only=True)
    report = run_census(client, CensusOptions(start_date=date(2026, 7, 1), end_date=date(2026, 7, 1)))

    assert report["months"][0]["counts"]["covered"] == 1
    assert report["months"][0]["counts"]["needs_review"] == 0


class _CensusClient:
    def __init__(self, *, no_data: bool = False, calendar_only_first_day: bool = False, legacy_only: bool = False) -> None:
        self.no_data = no_data
        self.calendar_only_first_day = calendar_only_first_day
        self.legacy_only = legacy_only
        self.queries: list[tuple[str, dict[str, object]]] = []

    def execute(self, query: str, params: dict[str, object] | None = None):
        normalized = " ".join(query.lower().split())
        values = params or {}
        self.queries.append((normalized, values))
        if "from mootdx_history_backfill_runs" in normalized:
            return [("succeeded", date(2026, 8, 4), date(2026, 8, 4))]
        if "from mootdx_history_backfill_members" in normalized:
            return [("000001.SZ",)]
        if "from stocks final" in normalized:
            return [("000001", date(1991, 4, 3))]
        if "from mootdx_history_backfill_progress" in normalized:
            return [("000001.SZ", "no_data" if self.no_data else "completed")]
        if normalized == "select min(date), max(date) from trade_calendar final":
            return [(date(2020, 1, 2), date(2026, 8, 4))]
        if "select date from trade_calendar" in normalized and "is_open = 1" in normalized:
            dates = [(date(2026, 7, 1),), (date(2026, 7, 2),)]
            if self.calendar_only_first_day:
                dates = dates[:1]
            return [row for row in dates if row[0] <= values["end_date"]]
        if "select date from trade_calendar" in normalized:
            return [(date(2026, 7, 1),)] if self.calendar_only_first_day else [(date(2026, 7, 1),), (date(2026, 7, 2),)]
        if "from mootdx_stock_daily_history" in normalized:
            return [] if self.no_data else [("000001.SZ", date(2026, 7, 2))]
        if "from mootdx_stock_kline" in normalized:
            if self.no_data:
                return []
            if self.legacy_only:
                return [("000001.SZ", date(2026, 7, 1), 1.0, 2.0, 1.0, 1.0, 1, 1.0, 0, "missing_run")]
            return [
                ("000001.SZ", date(2026, 7, 1), 0.0, 1.0, 2.0, 0.0, -1, -2.0, 17, "succeeded"),
                ("000001.SZ", date(2026, 7, 2), 1.0, 2.0, 1.0, 1.0, 1, 1.0, 18, "failed"),
            ]
        if "from mootdx_daily_gap_verifications" in normalized:
            return []
        raise AssertionError(query)
