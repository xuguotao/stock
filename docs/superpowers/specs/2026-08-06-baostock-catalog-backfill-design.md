# Baostock 证券目录手动回填设计

## 目标

提供一个手动、可恢复且可幂等的 Baostock 证券目录回填脚本。操作者指定 `--start-date` 和可选的 `--end-date`；结束日期默认最近一个已完成交易日。每个交易日、每个标的仅保留最新成功观察。

## 范围与边界

- 仅处理 `baostock_stock_catalog` 及其回填审计对象。
- 不启用自动调度、不创建 data_ops 任务、不自动执行实际历史回填。
- 不改变现有日线核验或 Mootdx 数据域。
- 迁移前保留当前目录表为带时间戳的备份表；不删除历史证据。

## 数据模型

`baostock_stock_catalog` 迁移为 `ReplacingMergeTree(snapshot_version)`：

- 新增 `snapshot_version UInt64`，由每次回填运行生成的单调版本值填充。
- 排序键为 `(as_of_date, symbol)`；同一交易日、同一标的在 `FINAL` 读取时仅保留版本最高的行。源端若在重抓中不再返回某标的，旧行不会自动删除；“整日全量替换”是独立的快照清单/墓碑设计，不在本脚本范围内。
- 原始字段、`run_id`、`observed_at`、`ingested_at` 与 `raw_json` 继续保留。

新增两个追加型审计表：

- `baostock_catalog_backfill_runs`：记录运行 ID、日期范围、版本、状态、开始/结束时间、返回/写入行数和错误摘要。
- `baostock_catalog_backfill_progress`：记录每个交易日的状态、尝试次数、返回/写入行数、该次写入的 `snapshot_version`、错误和更新时间；按 `(run_id, as_of_date)` 取最新版本。

## 执行流程

1. 校验日期范围、表结构及没有冲突的运行。
2. 从 `baostock_trade_dates FINAL` 取得范围内交易日；缺失交易日历时失败，不自行推算。
3. 默认用 `baostock_stock_catalog FINAL` 排除已有完整快照日期；`--refresh-existing` 则重新请求这些日期。
4. 单次 Baostock 登录复用至整次运行；逐日调用 `query_all_stock(day=...)`。
5. 每批日期将原始目录行批量写入目录表，并写入对应进度。空成功响应记为 `no_data`，源端或写入异常记为 `failed`。
6. `--resume RUN_ID` 仅重试该运行尚未完成、`failed` 或未写入进度的日期；已成功日期不再请求。
7. 所有目标日期终态成功或无数据后，运行审计记为 `success`；否则为 `failed`。

## CLI

`scripts/backfill_baostock_stock_catalog.py` 支持：

- `--start-date YYYY-MM-DD`（必填）
- `--end-date YYYY-MM-DD`（可选）
- `--resume RUN_ID`（与新建运行互斥）
- `--refresh-existing`
- `--batch-size`（默认小批量写入）
- `--max-attempts`（有限重试）
- `--dry-run`

## 验收

- 相同范围重复执行默认不产生新的可见目录行，也不请求已完成日期。
- `--refresh-existing` 后，同一业务键的 `FINAL` 读取只返回新版本。
- 中断或失败后 `--resume` 仅处理未完成/失败日期。
- 单次完整运行仅登录和登出各一次。
- 每日返回数、写入数和失败原因可以按运行 ID 查询。
