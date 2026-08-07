#!/usr/bin/env python3
"""Refresh the local Mootdx daily-server health pool."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data_ops.mootdx_daily_server_health import refresh_daily_servers, runtime_config_path  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=f"Override runtime output path (default: {runtime_config_path()})",
    )
    args = parser.parse_args(argv)
    exit_code, config = refresh_daily_servers(output_path=args.output)
    print(json.dumps({"output": str(args.output or runtime_config_path()), "summary": config["summary"]}, ensure_ascii=False, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
