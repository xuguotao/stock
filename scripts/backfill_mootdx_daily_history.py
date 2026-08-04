#!/usr/bin/env python3
"""Manually backfill maximum Mootdx daily history for current A shares."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_history_backfill import run_mootdx_daily_history_backfill
from src.data.mootdx_source import MootdxSource
from src.data_ops.mootdx_daily_server_health import read_runtime_config

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Backfill maximum Mootdx daily history for the current full A-share universe.")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--page-size", type=int, default=800, choices=range(1, 801), metavar="1..800")
    parser.add_argument("--workers", type=int, default=12, choices=range(1, 22), help="Maximum concurrent source workers.")
    parser.add_argument("--max-attempts", type=int, default=3, choices=range(1, 6), help="Attempts per page before recording failure.")
    parser.add_argument("--resume", metavar="RUN_ID", help="Resume a previously created backfill run.")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)

def source_from_healthy_pool():
    config = read_runtime_config()
    if not config.get("summary", {}).get("available"):
        raise RuntimeError(f"mootdx daily server pool unavailable: {config.get('summary', {}).get('unavailable_reason', 'unknown')}")
    servers = [(str(item["host"]), int(item["port"])) for item in config.get("healthy_servers", [])]
    if not servers: raise RuntimeError("mootdx daily server pool has no servers")
    return MootdxSource(server=servers[0], daily_server_candidates=tuple(servers[1:]), include_beijing=True, rate_limit=0.02), [f"{host}:{port}" for host, port in servers]


def source_factory_from_pool(servers):
    def build(index):
        primary = servers[index % len(servers)]
        fallbacks = tuple(server for server in servers if server != primary)
        return MootdxSource(server=primary, daily_server_candidates=fallbacks, include_beijing=True, rate_limit=0.02)
    return build

def main(argv=None):
    args = parse_args(argv); source, servers = source_from_healthy_pool()
    if args.dry_run:
        print(json.dumps({"servers": servers, "include_beijing": True, "include_st": True, "limit": args.limit}, ensure_ascii=False)); return 0
    source.select_daily_server()
    raw_servers = [tuple(item.split(":")) for item in servers]
    source_factory = source_factory_from_pool([(host, int(port)) for host, port in raw_servers])
    result = run_mootdx_daily_history_backfill(client=ClickHouseStockDataSource()._client_instance(), source=source, run_id=args.resume, resume=bool(args.resume), page_size=args.page_size, limit=args.limit, server_pool=servers, workers=args.workers, max_attempts=args.max_attempts, source_factory=source_factory)
    print(json.dumps(result, ensure_ascii=False, default=str)); return 0 if result["status"] == "succeeded" else 1
if __name__ == "__main__": raise SystemExit(main())
