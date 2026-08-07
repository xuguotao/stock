#!/usr/bin/env python3
"""Build versioned, fail-closed research adjustment candidates from Mootdx."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data.research_adjustment_build import (  # noqa: F401,E402
    CandidateBuilder,
    _csv_list,
    _daily_bars,
    _default_symbols,
    _xdxr_events,
    build_research_adjustment_data,
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build versioned, research-only adjustment candidates.")
    parser.add_argument("--symbols", type=_csv_list, default=None, help="Comma-separated explicit symbols.")
    parser.add_argument("--formula-version", default="v1", help="Published adjustment formula version.")
    parser.add_argument("--full", action="store_true", help="Rebuild all symbols; default builds only changed symbols.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = build_research_adjustment_data(
            symbols=args.symbols, formula_version=args.formula_version, full=args.full
        )
    except (RuntimeError, ValueError, OSError, ConnectionError) as exc:
        print(f"research adjustment build failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
