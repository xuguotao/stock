# Mootdx 日线 Baostock 回退解耦设计

## 目标

将 Baostock 的逐标的核验和写回从 `mootdx_daily_kline_sync` 主同步中移出，使主同步只负责 Mootdx 日线；保留现有 durable request、运行审计、质量证据和 14 列写入契约。

## 范围与非目标

- 修改日线主同步、日线缺口核验、日线定向回补的职责边界及其测试。
- 不修改 ClickHouse 表结构、不删除任何历史日线或审计、不改变 runner 部署拓扑。
- 不新增绕过 `data_ops` 的写入脚本；所有核验和回补仍由 maintenance runner 消费 durable request。
- 不在线替换正在运行的 runner；发布及重启另行受控授权。

## 现状与问题

日线主同步对每个标的依次尝试 Mootdx offset `5`、`20`、`800`。在 Mootdx 没有返回有效目标日期后，它在同一串行循环中调用 Baostock。`BaostockSource.fetch_daily_bars()` 每次调用都会 login、查询和 logout，导致全市场空结果或网络慢时将主同步和后续手工请求长时间阻塞。

## 目标设计

### 日线主同步：仅 Mootdx

`mootdx_daily_kline_sync` 与 `mootdx_daily_kline_reconcile` 保留当前目录解析、Mootdx offset 重试、合法 K 线过滤、Mootdx 行写入、符号状态和外层运行审计。它们不导入、不构造或调用 Baostock。

Mootdx 没有返回有效目标日线时，主同步记录可审计的待核验状态，而不是将该标的直接标记为已知无数据；已知无数据的跳过规则仍只使用已有的明确 `no_data` 证据。

### 独立日线缺口核验：仅 Baostock 证据

既有 `mootdx_daily_gap_verify` durable task 接收标的和日期范围，使用单个任务级 Baostock 会话处理整批 items。它只向 `mootdx_daily_gap_verifications` 写入 `available`、`no_data` 或 `error`，不写 `mootdx_stock_kline`。

会话必须在任务开始时登录一次，在全部 item 完成或出现异常时保证 logout 一次。每个标的查询错误保留为该标的的 `error` 证据，不中止其余 item。

### 独立日线回补：只消费已核验 available 项

`mootdx_daily_gap_repair` 只接受带有 `available` Baostock 证据的精确标的日期区间。它使用任务级 Baostock 会话获取并写入有效成交日线，行的 `source='baostock'`，并继续使用既有显式 14 列 Mootdx K 线写入契约和 ingestion/run 审计。

回补 handler 在调用写入前复查每个 item 的最新 `available` 证据必须覆盖请求的每个 `trade_date`；证据缺失、`no_data` 或 `error` 的 item 以可解释失败结束，不重试 Mootdx，也不写入数据。请求和 task run 的 success/failed 终态仍由 runner 负责。

## 数据与审计流

```text
日线主同步 (Mootdx only)
  └─ 缺口候选 / 状态审计
       └─ durable verify request
            └─ Baostock verification evidence
                 └─ durable repair request (available only)
                      └─ Baostock daily rows + ingestion/sync/task-run audit
```

现有 `data_ops_manual_requests`、`data_ops_task_runs`、`data_ops_task_heartbeats`、`mootdx_daily_gap_verifications`、`mootdx_sync_runs`、`mootdx_ingestion_runs` 保持原表结构。`run_id` 的终态判定继续以同一 `run_id` 是否存在 `finished_at is not null` 的追加记录为准。

## 失败处理

- 主同步的 Mootdx 空结果：待核验，不调用 Baostock。
- 核验单标的错误：写 `error` 证据，任务其余 item 继续。
- 回补证据不完整：请求 failed，并在 task run / heartbeat / manual request 中保留原因；不写该 item。
- Baostock 会话级登录失败：请求 failed，且不产生伪造 `no_data`。
- 写入契约不匹配：runner 在 handler 前失败；不调用 Baostock、不写日线。

## 验收

1. 全市场主同步的测试证明不会调用 Baostock。
2. 多 item 核验和回补分别只 login/logout 一次，并保留逐标的证据或结果。
3. 回补拒绝未被 `available` 证据完整覆盖的日期。
4. 成功回补的日线行仍使用 14 列显式写入和 `source='baostock'`。
5. runner 的 durable request、heartbeat、task run 终态和 Mootdx sync/ingestion 审计链路完整。
6. 运行相关 pytest、`git diff --check`，并在受控发布后运行生产契约检查。
