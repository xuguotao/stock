from __future__ import annotations

from datetime import date


def test_months_between_is_inclusive_and_month_aligned() -> None:
    from scripts.data.calibrate_mootdx_history_baseline import months_between

    assert months_between(date(2023, 8, 14), date(2023, 10, 1)) == [
        date(2023, 8, 1), date(2023, 9, 1), date(2023, 10, 1),
    ]


def test_resume_skips_months_already_succeeded_for_the_same_history_source(monkeypatch, capsys) -> None:
    from scripts.data import calibrate_mootdx_history_baseline as script

    class _Client:
        pass

    monkeypatch.setattr(script.ClickHouseStockDataSource, "_client_instance", lambda _self: _Client())
    monkeypatch.setattr(script, "month_already_succeeded", lambda **kwargs: kwargs["month"] == date(2023, 8, 1))
    calls: list[date] = []
    monkeypatch.setattr(script, "run_history_baseline_month", lambda **kwargs: calls.append(kwargs["month"]) or {"candidate_rows": 1, "inserted_rows": 1})

    assert script.main(["--start-date", "2023-08-01", "--end-date", "2023-09-30", "--resume"]) == 0
    assert calls == [date(2023, 9, 1)]
    assert '"skipped_months": 1' in capsys.readouterr().out
