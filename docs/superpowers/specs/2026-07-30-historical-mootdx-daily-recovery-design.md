# 历史 Mootdx 日线缺口盘点与受控回补设计

## 目标

对截至 2026-07-29 的保留期内全部交易日（约近三年）进行只读日线覆盖盘点。经人工确认后，按单个交易日创建可追溯的 Mootdx 缺口核对请求；仅在 Mootdx 仍有缺口且 Baostock 已核验为 `available` 时，才以 Baostock 定向补齐对应的单股票、单交易日。

## 非目标

- 不创建“全历史一键同步”或跨日期自动写入任务。
- 不改变表结构、TTL、日常调度时间或既有默认数据源。
- 不让 Baostock 替代 Mootdx 主同步或缺口核对。
- 不在 Web 请求进程中执行同步、核验或直接写 ClickHouse。

## 当前问题

现有 `mootdx_daily_kline_reconcile` 已具备按 `trade_date` 查找当日缺失标的并向 Mootdx 请求的执行能力，但 Web 手工请求校验拒绝该任务的任何 override。页面“创建精准回补”属于 `mootdx_daily_gap_repair`：它只消费已有 Baostock `available` 证据，且当前构造请求时会读取所选股票的整段缺失日期，无法保证仅处理当前页面选择的交易日。

现有日线质量 API 将窗口限制为 180 个交易日、缺口明细限制为 1,000 条，不能作为完整历史盘点的交互接口。

## 统一口径

- 时间范围：从保留期内最早可核验交易日到 2026-07-29；不包含 2026-07-30。
- 预期池：沿用日线质量服务的当前口径，即当前有效、非 ST、沪深市场且 `list_date <= trade_date` 的 Mootdx 股票。报告必须标注这是“当前可维护股票池的历史覆盖”，不把已不在当前池的标的列为回补对象。
- 覆盖：同一交易日中，`mootdx_stock_kline` 的 daily 行与预期池的交集；输出 expected、actual、missing、completeness_rate。
- 数据源策略：Mootdx 优先；仅在该日 Mootdx 操作终态后仍缺失时，才允许对残余的同一股票、同一交易日执行 Baostock 核验和定向回补。

## 设计

### 1. 历史盘点接口与页面

保留现有近 10/30/60 日质量页面行为不变。新增历史盘点读模型：

- 按日期范围分段读取覆盖汇总，不加载全量缺口明细。
- 单日缺口明细使用日期、分类和分页参数读取，避免一次传输或渲染大量股票。
- 盘点页显示每个日期的覆盖率、缺口数、建议处理阶段，并允许导出/复制日期清单供人工确认。
- 所有盘点请求都是只读；不创建 `data_ops_manual_requests`，不写任何业务表。

实现可通过扩展日线质量 API 的日期范围与明细分页能力完成；查询必须按有限日期块执行，避免对近三年日线数据使用无限制的 group array。

### 2. 受限的 Mootdx 手工 reconcile 请求

为 `mootdx_daily_kline_reconcile` 定义专用手工 override 契约：

```json
{"trade_date": "2026-07-29"}
```

规则：

- `trade_date` 必填，严格 ISO 日期。
- 只接受该字段；`symbols`、`limit`、开始/结束日期、数据源、速率与服务器参数均返回 422。
- 创建前检查同一任务、同一日期是否存在 pending 或 running durable request；存在时返回既有 `request_id`，不得重复排队。
- runner 继续复用现有 durable request、任务运行、Mootdx sync run 与 ingestion run 审计链路。
- runner 开始前仍检查 maintenance runner 存活，且不存在运行中的日线主同步或 reconcile；不通过则不创建请求。

`run_mootdx_sync` 已将 `trade_date` 传入 Mootdx 编排器，且任务定义的 `daily_reconcile=True` 会将目标标的限制为该日实际缺失的标的；本次不改变该同步算法。

### 3. 单日受控恢复流程

经人工确认的日期按从旧到新的顺序逐日处理：

1. 读取并记录当日覆盖快照与缺口名单。
2. 创建一次受限的 `mootdx_daily_kline_reconcile` request。
3. 按该 request_id 轮询到 success 或 failed；记录 runner run、sync run、ingest_seq、写入数、开始结束时间与错误。
4. 刷新同日覆盖。
5. 覆盖完整时，该日结束。
6. 若仍有缺口，形成“残余缺口”报告；不得自动发起 Baostock 写入。
7. 经人工确认后，对残余项创建 Baostock 核验 request；只有 `available` 的完全相同股票和日期才允许生成精准回补 request。
8. Baostock 回补后再次刷新同日覆盖并保留来源、核验和写入审计。

任一日期出现失败、意外扩大范围或审计不完整时停止后续日期，不自动重试或跳过。

### 4. 精准回补页面修正

`createDailyGapPreciseRepairPayload` 必须接收并使用当前选择的 `trade_date`。它只能生成 `verification_by_date[trade_date] === 'available'` 的请求项，不能读取同一股票的其他历史缺失日期。页面应明确显示：数据源为 Baostock、仅处理已核验可用的 N 个“股票×日期”项。

### 5. 审计与可观测性

每一个写入日都必须能关联：

- `data_ops_manual_requests.request_id`；
- `data_ops_task_runs.run_id`；
- `mootdx_sync_runs.run_id` 与 `mootdx_ingestion_runs.ingest_seq`（Mootdx 或 Baostock 写入）；
- 执行前后同日覆盖；
- 写入行数、来源、终态、时长和错误。

历史盘点报告则记录查询窗口、生成时间、覆盖汇总和当前口径，但保持只读。

## 风险与控制

| 风险 | 控制 |
| --- | --- |
| 手工请求扩大为多日或全量同步 | reconcile override 只接受单一必填 trade_date；其他字段拒绝。 |
| 重复点击导致重复执行 | 创建前按 task_key + trade_date 检查 pending/running request。 |
| 与日常同步竞争 | 创建前与 runner 消费前均检查日线 sync/reconcile 运行状态。 |
| Baostock 悄然替换 Mootdx | Mootdx 阶段与 Baostock 阶段分离；后者需要残余缺口和 `available` 证据。 |
| 精准回补写到错误日期 | payload 强制交集为当前选择的单日，前端与后端测试覆盖。 |
| 历史查询过大 | 日期汇总分块、缺口详情分页、限制请求区间到数据保留期。 |
| 常驻 runner 未加载更新 | 发布窗口中更新 Web 与 maintenance runner，并按既有流程重启 maintenance runner。 |

## 验收

1. 全历史只读盘点覆盖截至 2026-07-29 的保留期，输出按日汇总且不产生写入。
2. reconcile 手工请求只接受 `{trade_date}`，拒绝所有扩大范围的参数。
3. 同日期 pending/running request 不会重复创建。
4. 单日 Mootdx reconcile 仅访问并写入该日缺失标的；完整审计可按 request_id/run_id 查询。
5. Baostock 仅能处理同日、同股票的已核验 `available` 残余项。
6. 精准回补不会再跨当前选择日期生成 payload。
7. 相关 API、handler/runner、质量服务与前端测试通过；发布前执行 `git diff --check`。

## 部署与数据影响

本次功能实现不迁移数据库结构、不调整计划任务、不进行自动历史回补。发布会更新 Web 与 maintenance runner 的代码；实际回补只在后续经人工确认后，通过单日期 durable request 执行。回滚通过回退代码和停止创建新的请求实现；不删除已写入日线，若发现数据问题，以后续受控修复覆盖并保留审计。
