from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_mootdx_daily_history.py"


def _module():
    spec = importlib.util.spec_from_file_location("mootdx_history_benchmark_cli", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_benchmark_cli_defaults_to_one_thousand_symbols_and_twelve_workers() -> None:
    args = _module().parse_args([])

    assert args.limit == 1000
    assert args.workers == 12
    assert args.recreate_tables is True


def test_benchmark_cli_accepts_the_year_partitioned_v2_variant() -> None:
    args = _module().parse_args(["--variant", "v2"])

    assert args.variant == "v2"
