# 数据获取任务清单

这份清单用于日常审计：知道哪些数据会自动更新、什么时候更新、失败后会不会通知。

## 先看结论

- 后台定时任务由 `src.data_ops.runner` 统一执行。
- 下表中的“已接入飞书”表示：任务报错，或超过允许时间仍未结束时，会向配置的飞书群发消息。
- 正常完成不发消息；飞书发送失败也不会中断数据任务。
- 手工脚本不在本轮通知范围内，仍需人工查看终端输出和 ClickHouse 审计。

## 后台定时任务（已接入飞书异常通知）

| 任务 | 什么时候运行 | 做什么 | 主要数据去向 | 飞书通知 |
|---|---|---|---|---|
| 股票主数据同步（`stock_master_sync`） | 每日 08:30 | 更新股票名称、代码和基础股票池 | `stocks` | 已接入 |
| Mootdx 股票目录同步（`mootdx_stock_catalog_sync`） | 每日 08:30 | 从 Mootdx 获取当前股票目录和 ST 状态 | `mootdx_stock_catalog` | 已接入 |
| 实时行情快照采集（`quote_snapshot_capture`） | 交易时段每 10 秒 | 抓取全市场最新报价 | `stock_quote_snapshots` | 已接入 |
| 5 分钟行情同步（`minute5_intraday_sync`） | 交易时段每 60 秒 | 更新 5 分钟 K 线 | `minute5_kline` | 已接入 |
| 行情快照聚合刷新（`quote_rollup_refresh`） | 交易时段每 60 秒 | 将秒级快照整理成 1 分钟、5 分钟数据 | `stock_quote_snapshots_1m`、`stock_quote_snapshots_5m` | 已接入 |
| 数据质量快照（`quality_snapshot`） | 每 5 分钟 | 检查日线、分钟线、快照是否齐全和新鲜 | `data_source_health` | 已接入 |
| 盘后维护（`post_close_maintenance`） | 每日 15:10 | 执行盘后数据维护流程 | 多个日线和质量对象 | 已接入 |
| Mootdx 日线主同步（`mootdx_daily_kline_sync`） | 每日 15:35 | 获取当日股票日线 | `mootdx_stock_kline`（`frequency='daily'`） | 已接入 |
| 股票数据就绪检查（`stock_readiness_snapshot`） | 每日 15:40 | 检查股票的日线和分钟线是否可用于研究 | `stock_data_readiness`、`stock_data_readiness_gaps` | 已接入 |
| Mootdx 日线缺口核对（`mootdx_daily_kline_reconcile`） | 每日 16:05 | 只补查当天缺少日线的股票 | `mootdx_stock_kline` 和缺口审计 | 已接入 |
| 股票池标签刷新（`stock_universe_profile_refresh`） | 每日 16:15 | 根据目录、日线和流动性生成可用股票池 | `stock_universe_profiles`、`stock_research_status` | 已接入 |
| Mootdx 除权除息同步（`mootdx_xdxr_sync`） | 每日 17:10 | 获取除权除息信息 | `mootdx_xdxr_event_versions` | 已接入 |
| 研究复权数据刷新（`research_adjustment_refresh`） | 每日 17:25 | 用已确认的日线和除权数据生成研究/回测用复权版本 | `research_adjustment_*` | 已接入 |
| Baostock 每日证券目录同步（`baostock_stock_catalog_daily_sync`） | 每日 17:30 | 按交易日同步 Baostock 证券目录快照 | `baostock_stock_catalog` | 已接入 |
| Mootdx 日线服务器健康检查（`mootdx_daily_server_health`） | 每 15 分钟 | 探测可用的 Mootdx 日线服务器 | 本地运行配置和运行审计 | 已接入 |

### “异常”具体是什么意思

只有两种情况会发消息：

1. 任务运行时抛出错误，最终状态是失败；
2. 任务超过自己的允许时间还没有结束，Runner 将它标记为中断。

例如，日线主同步允许最长运行 1 小时；超过 10 分钟没有心跳时，Runner 会判定它异常并发消息。

## 手工数据脚本（本轮未接入飞书通知）

这些脚本通常用于专项回填、导入或排查，不会由后台按时自动运行：

| 脚本 | 用途 |
|---|---|
| `scripts/data/sync_mootdx_clickhouse.py` | 手工同步 Mootdx 数据到 `mootdx_*` 表 |
| `scripts/data/sync_clickhouse_minute5_kline.py` | 手工同步或回补 5 分钟 K 线 |
| `scripts/data/backfill_mootdx_daily_history.py` | 回填最大历史日线 |
| `scripts/data/backfill_baostock_stock_catalog.py` | 回填 Baostock 历史证券目录 |
| `scripts/data/import_fund_tail_clickhouse.py` | 导入基金尾盘 CSV 数据 |
| `scripts/data/refresh_mootdx_daily_servers.py` | 手工刷新 Mootdx 日线服务器列表 |
| `scripts/data/probe_mootdx_source.py` | 探测 Mootdx 数据源是否可用 |
| `scripts/data/benchmark_mootdx_xdxr.py` | 测量 Mootdx 除权除息同步表现 |

## 飞书配置

Runner 环境变量中设置以下两项后，重启后台数据 Runner 生效：

```text
DATA_OPS_LARK_CHAT_ID=你的飞书群 ID
DATA_OPS_LARK_CLI_COMMAND=lark-cli
```

当前通知使用飞书机器人发送；消息会包含任务名称、任务键、异常时间和原因。
