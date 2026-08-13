# Mootdx 日线历史范围质量普查：只读样本报告

日期：2026-08-12（Asia/Shanghai）
状态：设计前只读核对；未写入 ClickHouse。

## 已核对事实

| 项目 | 只读结果 |
| --- | --- |
| 权威 history source run | `9317b6f02a724637baa3f9592c1ece12`，`succeeded`，2026-08-04 16:05:00 至 16:59:29 |
| 冻结标的 / completed / no_data / failed | 5,210 / 5,203 / 7 / 0 |
| history daily | 16,474,487 行、5,203 标的、1990-12-19 至 2026-08-04，源内无重复 `(symbol, trade_date)` |
| history no_data 标的 | `301655.SZ`、`301707.SZ`、`301717.SZ`、`603468.SH`、`688826.SH`、`688828.SH`、`688836.SH` |
| `trade_calendar` 实际覆盖 | 2020-01-02 至 2026-08-04；该区间 1,596 个 `is_open=1` 日期 |
| `stocks` 生命周期可用性 | 5,554 行，其中 347 行 `list_date` 为空；最早 1990-12-01，最晚 2026-06-09 |
| 既有日线 gap 核验 | `available` 34,098、`error` 109、`no_data` 1,454（现有范围为 2026-05-28 至 2026-08-12） |
| Baostock 辅助证据 | `baostock_stock_basic`、`baostock_trade_dates` 表存在，可补 IPO/退市与交易日证据 |

## 发现与影响

1. history 基线迁移已经产生许多 `mootdx_history_baseline` 的 `succeeded` ingestion
   runs；普查必须按 ingestion 成功契约读取 online，而不是根据 `source` 文本或物理行存在
   判断覆盖。
2. `trade_calendar` 没有覆盖 2020 年前的历史范围。因此全历史普查需要把日历覆盖外日期
   明确记为“不可判定/不计应有键”，或在后续由 Baostock 受控补充日历；不能把工作日推算
   当作交易事实。
3. 当前 catalog 是当前快照，不能安全地证明历史每一天的活跃/退市状态；`list_date` 缺失
   的 347 个标的尤其不能被静默纳入或排除。设计因此采用保守的生命周期证据和
   `needs_review`。
4. 7 个 history `no_data` 是明确来源结论，适合 `source_confirmed_no_data`；其余没有
   history 行的键只能为 `source_missing` 或（存在冲突/正向核验时）`needs_review`。

## 建议的首个验收范围

以 `2026-07-01` 至 `2026-08-04` 做 dry-run：此范围处于日历覆盖内，且已有 gap
核验可交叉验证 `available`、`error`、`no_data` 的优先级。随后再以单月 2020 年内范围
验证 history/online、上市前和 no-data；早于日历覆盖的范围只验证“不会误报”，不对
完整性作肯定结论。

## 实现后 dry-run 结果

2026-08-12 已以新 CLI 在 `2026-07-01` 至 `2026-08-04`、每类最多 5 个样例的口径
完成只读 dry-run。报告写在临时目录
`/tmp/mootdx-quality-census-20260812-v2/78d9b2f016264d98ba339e8f45358d78.{json,md}`，
不属于仓库交付物；`data_ops_task_runs` 中该 task key 的记录数仍为 0，确认 dry-run
没有写运行审计或业务数据。

| 指标 | 结果 |
| --- | ---: |
| 应有键 | 129,990 |
| covered | 65,198 |
| source_confirmed_no_data | 107 |
| needs_review | 64,648 |
| source_missing | 37 |
| 基础字段异常 / 重复有效键 | 均为 0 |
| calendar_unavailable_days | 0 |

最优先核验项是 2026-07 的 64,648 个 `needs_review`：它们有 history 权威行、但没有
成功 ingestion 的 online 日线，首个稳定样例是 `000001.SZ` 于 2026-07-01。其次是
`000008.SZ`（2026-07-09）等 36 个 7 月 `source_missing`，以及
`000838.SZ`（2026-08-03）的 1 个 8 月 `source_missing`。已有正式 gap 核验的
`no_data` 会保留其 `gap_verification_no_data` 依据，不会冒充 history progress 结论。
