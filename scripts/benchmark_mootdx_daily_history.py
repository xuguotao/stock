#!/usr/bin/env python3
"""Run a disposable, end-to-end Mootdx daily-history performance benchmark."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill
from src.data.mootdx_source import MootdxSource
from src.data.mootdx_sync.clickhouse import (
    BENCHMARK_HISTORY_BACKFILL_TABLES,
    BENCHMARK_V2_HISTORY_BACKFILL_TABLES,
    recreate_mootdx_history_benchmark_tables,
    recreate_mootdx_history_benchmark_v2_tables,
)
from src.data_ops.mootdx_daily_server_health import read_runtime_config


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark Mootdx maximum daily-history retrieval in disposable tables.")
    parser.add_argument("--limit", type=int, default=1000, choices=range(1, 10001), metavar="1..10000")
    parser.add_argument("--workers", type=int, default=12, choices=range(1, 22), metavar="1..21")
    parser.add_argument("--max-attempts", type=int, default=3, choices=range(1, 6))
    parser.add_argument("--variant", choices=("v1", "v2"), default="v1")
    parser.add_argument("--recreate-tables", action="store_true", default=True)
    parser.add_argument("--keep-tables", action="store_false", dest="recreate_tables")
    return parser.parse_args(argv)


def _healthy_servers() -> list[tuple[str, int]]:
    config = read_runtime_config()
    if not config.get("summary", {}).get("available"):
        raise RuntimeError("mootdx daily server pool is unavailable")
    servers = [(str(item["host"]), int(item["port"])) for item in config.get("healthy_servers", [])]
    if not servers:
        raise RuntimeError("mootdx daily server pool is empty")
    return servers


def _source_factory(servers: list[tuple[str, int]]):
    def build(index: int) -> MootdxSource:
        primary = servers[index % len(servers)]
        fallbacks = tuple(server for server in servers if server != primary)
        return MootdxSource(server=primary, daily_server_candidates=fallbacks, include_beijing=True, rate_limit=0.0)

    return build


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    servers = _healthy_servers()
    if len(servers) < args.workers:
        raise RuntimeError(f"benchmark needs {args.workers} healthy servers; only {len(servers)} available")
    client = ClickHouseStockDataSource()._client_instance()
    tables = BENCHMARK_V2_HISTORY_BACKFILL_TABLES if args.variant == "v2" else BENCHMARK_HISTORY_BACKFILL_TABLES
    if args.recreate_tables:
        if args.variant == "v2":
            recreate_mootdx_history_benchmark_v2_tables(client)
        else:
            recreate_mootdx_history_benchmark_tables(client)
    source = _source_factory(servers)(0)
    server_text = [f"{host}:{port}" for host, port in servers]
    started = perf_counter()
    result = run_mootdx_daily_history_backfill(
        client=client,
        source=source,
        limit=args.limit,
        server_pool=server_text,
        workers=args.workers,
        max_attempts=args.max_attempts,
        source_factory=_source_factory(servers),
        tables=tables,
    )
    elapsed = perf_counter() - started
    page_count, attempt_count = client.execute(
        f"select sum(page_count), sum(attempt_count) from {tables.progress} final where run_id = %(run_id)s",
        {"run_id": result["run_id"]},
    )[0]
    part_count, partition_count = client.execute(
        "select count(), countDistinct(partition) from system.parts "
        "where active and database=currentDatabase() and table=%(table)s",
        {"table": tables.daily_history},
    )[0]
    metrics = {
        **result,
        "variant": args.variant,
        "workers": args.workers,
        "elapsed_seconds": round(elapsed, 3),
        "page_count": int(page_count or 0),
        "attempt_count": int(attempt_count or 0),
        "retry_count": int((attempt_count or 0) - (page_count or 0)),
        "pages_per_second": round((page_count or 0) / elapsed, 3) if elapsed else 0,
        "rows_per_second": round(result["inserted_rows"] / elapsed, 3) if elapsed else 0,
        "active_part_count": int(part_count),
        "partition_count": int(partition_count),
        "tables": tables.names(),
    }
    print(json.dumps(metrics, ensure_ascii=False, default=str))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
