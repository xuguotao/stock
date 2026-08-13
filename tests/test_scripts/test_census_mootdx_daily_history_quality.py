from datetime import date, datetime

import pytest


def test_cli_dry_run_writes_reports_without_repository_audit(tmp_path, monkeypatch) -> None:
    from scripts.data import census_mootdx_daily_history_quality as cli

    monkeypatch.setattr(cli, "_client", lambda: object())
    monkeypatch.setattr(cli, "run_census", lambda _client, options: {"parameters": {"start_date": options.start_date.isoformat(), "end_date": options.end_date.isoformat()}, "source_run": {"run_id": options.source_run_id}, "months": [], "totals": {"covered": 0}})
    monkeypatch.setattr(cli, "_repository", lambda: (_ for _ in ()).throw(AssertionError("dry run must not audit")))

    assert cli.main(["--start-date", "2026-07-01", "--end-date", "2026-07-02", "--dry-run", "--output-dir", str(tmp_path)]) == 0
    assert list(tmp_path.glob("*.json"))
    assert list(tmp_path.glob("*.md"))


def test_cli_non_dry_run_finishes_existing_run_audit(tmp_path, monkeypatch) -> None:
    from scripts.data import census_mootdx_daily_history_quality as cli

    repository = _Repository()
    monkeypatch.setattr(cli, "_client", lambda: object())
    monkeypatch.setattr(cli, "_repository", lambda: repository)
    monkeypatch.setattr(cli, "run_census", lambda _client, options: {"parameters": {"start_date": options.start_date.isoformat(), "end_date": options.end_date.isoformat()}, "source_run": {"run_id": options.source_run_id}, "months": [], "totals": {"covered": 1}})

    assert cli.main(["--start-date", "2026-07-01", "--end-date", "2026-07-02", "--output-dir", str(tmp_path)]) == 0
    assert repository.started
    assert repository.finished[0][0:2] == ("run-1", "success")
    assert repository.finished[0][2]["covered"] == 1
    assert repository.finished[0][2]["dry_run"] is False
    assert repository.finished[0][3] == ""


def test_cli_requires_date_pair() -> None:
    from scripts.data.census_mootdx_daily_history_quality import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--start-date", "2026-07-01"])


def test_cli_marks_non_dry_run_failed_when_census_raises(tmp_path, monkeypatch) -> None:
    from scripts.data import census_mootdx_daily_history_quality as cli

    repository = _Repository()
    monkeypatch.setattr(cli, "_client", lambda: object())
    monkeypatch.setattr(cli, "_repository", lambda: repository)
    monkeypatch.setattr(cli, "run_census", lambda _client, _options: (_ for _ in ()).throw(RuntimeError("read failed")))

    assert cli.main(["--start-date", "2026-07-01", "--end-date", "2026-07-02", "--output-dir", str(tmp_path)]) == 1
    assert repository.finished[0][0:2] == ("run-1", "failed")
    assert "RuntimeError: read failed" in repository.finished[0][3]


class _Repository:
    def __init__(self) -> None:
        self.started = []
        self.finished = []

    def start_run(self, task_key, runner_id, *, request_params, now):
        self.started.append((task_key, runner_id, request_params, now))
        return "run-1"

    def finish_run(self, run_id, status, result, error, *, now):
        self.finished.append((run_id, status, result, error))
