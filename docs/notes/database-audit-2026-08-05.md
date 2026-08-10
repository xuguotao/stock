# ClickHouse 数据库审计记录（2026-08-05）

## 范围与方法

本记录来自对 `stock` ClickHouse 数据库的只读审计；未执行 `DROP`、`TRUNCATE`、`ALTER ... DELETE`、`OPTIMIZE` 或任何写入操作。

- 审计时对象总数：69（67 张表、2 个视图）。
- 核对内容：`system.tables`、活动 `system.parts`、表 DDL/TTL、项目运行时代码和视图依赖、核心行情表主键与 OHLCV 基础约束。
- `system.parts.rows` 是物理行数；对 `ReplacingMergeTree`，业务读取应使用 `FINAL` 或对应的正式读模型。

## 对象体量概览

当前最大对象如下：

| 表 | 物理行数 | 磁盘占用 | 说明 |
| --- | ---: | ---: | --- |
| `stock_quote_snapshots` | 202,813,854 | 10.62 GiB | 原始报价快照；已有 120 天 TTL，不列为手工清理对象。 |
| `stock_quote_snapshots_1m` | 38,520,654 | 2.58 GiB | 1 分钟聚合快照；已有 1095 天 TTL。 |
| `minute5_kline` | 32,812,477 | 612 MiB | 正式 5 分钟行情。 |
| `mootdx_stock_daily_history` | 16,474,487 | 546 MiB | 本次 Mootdx 最大历史日线回填结果，不可按“无效表”删除。 |
| 三张 `minute5_kline_backup_*` | 76,838,587 | 1.34 GiB | 修复前历史备份，见下文候选清理项。 |
| `daily_kline_backup_20260623_fix` | 7,288,857 | 332 MiB | 修复前历史备份，见下文候选清理项。 |

## 第一批候选清理对象

以下对象均为明确命名的历史备份；项目运行时代码没有引用，数据字典也将其标注为备份。删除后不可假定可恢复，执行前必须再次确认没有外部读者、没有保留或快照要求。

| 表 | 占用 | 建议 |
| --- | ---: | --- |
| `minute5_kline_backup_20260708_codex` | 506 MiB | 候选删除 |
| `minute5_kline_backup_20260621_fix` | 433 MiB | 候选删除 |
| `minute5_kline_backup_20260617_manual` | 430 MiB | 候选删除 |
| `daily_kline_backup_20260623_fix` | 332 MiB | 候选删除 |
| `data_ops_manual_requests_backup_20260727_095000` | 小于 1 MiB | 候选删除 |
| `data_ops_task_config_backup_20260727_095000` | 小于 1 MiB | 候选删除 |

预计释放空间约 **1.70 GiB**。

## 条件候选与保留对象

### 条件候选：`mootdx_xdxr`

`mootdx_xdxr`（约 16 MiB）已在数据字典中标为旧表、待清理，当前两个正式视图均不读取它。删除前仍需清理残留的测试和文档引用，并验证没有数据库外部消费者。

### 必须保留：`xdxr_info`

`xdxr_info` 仍被 `adjustment_service`、数据状态页和旧 XDXR 同步代码使用，不能删除。

### 不应以“空表”理由删除的对象

`mootdx_f10_catalog`、`mootdx_f10_detail`、`mootdx_minutes`、`mootdx_transactions`、`mootdx_affair_files`、`mootdx_daily_gap_reviews` 等当前虽为空或接近为空，但它们是已部署功能的预建表，体量近零，应保留。

### 不应手工清理的高体量对象

- `stock_quote_snapshots`、`stock_quote_snapshots_1m`、`stock_quote_snapshots_5m`：已有 TTL，先观察 TTL 是否按预期释放分区；不能依据近似去重统计直接删除。
- `mootdx_stock_daily_history`：承载历史回填证据。其成交量单位问题应隔离或修复，不能通过删除整表解决。
- 研究复权的 `research_adjustment_runs`、`research_adjustment_raw_bars`、`research_daily_adjustment_factors`、`research_adjustment_events`：当前存在三个已发布 run，应保留用于回溯，除非另行制定快照保留策略。

## 核心行情数据质量

### 日线与 5 分钟线 OHLC 异常

| 表 | 唯一主键行 | OHLC 非正 | OHLC 关系异常 | 日期范围 |
| --- | ---: | ---: | ---: | --- |
| `daily_kline` | 7,381,397 | 0 | 15 | 2020-01-02 至 2026-08-04 |
| `minute5_kline FINAL` | 32,812,453 | 0 | 34 | 2026-01-08 至 2026-08-05 |
| `mootdx_stock_kline FINAL` | 3,530,727 | 0 | 0 | 2023-08-07 至 2026-08-04 |

异常判定为 `high < greatest(open, close, low)` 或 `low > least(open, close, high)`。其中 `daily_kline` 的 15 条可拆为 11 条 `high < open` 和 4 条 `low > open`；`high < close`、`low > close` 与 `high < low` 均为 0。若查询只检查 `low > open OR low > close`，结果正好是 4 条。日线的 15 条与 `minute5_kline` 的 34 条主要集中在 2026-06-10 至 2026-07-13，且很多是同一标的的 09:35 首根分钟线及其聚合日线，建议作为同一来源问题受控处理。

处理原则：不得直接裸删。应先为精确主键清单建立可追溯的修复批次，再以可信来源定向重拉；若无法重拉，才在记录原值、修复依据和影响范围后做最小 OHLC 边界校正。

### Mootdx 历史日线的成交量限制

本次历史回填 run `9317b6f02a724637baa3f9592c1ece12` 有 16,474,487 行，OHLC 与成交额的基础校验通过，但 `volume` 量纲不可直接用于研究：

- 16,466,865 条非零量价记录表现为“手”单位；
- 1,593 条表现为“股”单位；
- 5,969 条无法可靠分类；
- 落库 `raw_json` 为 `{}`，不能仅凭已落库字段精确还原所有源端单位。

因此，在完成单位治理前，`mootdx_stock_daily_history.volume` 禁止进入换手、量比、流动性、VWAP 近似及量价因子。

## 建议执行顺序

1. 单独批准第一批 6 张备份表的删除，执行前再次做表存在性、行数和外部依赖检查。
2. 对 15 条日线和 34 条分钟线异常建立精确修复清单，先验证再定向修复。
3. 清理 `mootdx_xdxr` 的代码/文档残留并完成运行时依赖核验后，再决定是否删除旧表。
4. 为历史回填日线制定正式读取、成交量单位、版本保留与导入主日线的方案；在此之前不把它当作完整量价数据源。
5. 保持快照与审计表的 TTL 策略，按月复查大表体量和 TTL 分区清理效果，而非手工删除实时行情数据。

## 非结论

- 原始报价快照表的“重复键”早期估算使用了近似去重函数，不能作为删除依据；需使用精确主键规则和业务采样频率另行审计。
- 本记录不授权删除、迁移、重建或压缩任何表，也不替代外部消费者的依赖确认。
