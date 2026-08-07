# Baostock 独立原始数据源接入设计

## 目标

将 Baostock 建设为可由 `data_ops` 独立部署和运行的原始数据源。Baostock 的全部采集结果写入保留源端口径的 `baostock_*` ClickHouse 表，并具有可查询的运行、请求和写入审计。

本设计只定义 Baostock 原始数据域；不将数据融合到统一业务表，不读取、修改或覆盖任何 `mootdx_*` 表。

## 已确认边界

- 所有支持的数据类别均落入 Baostock 专属表，保留原始口径。
- Baostock 与 Mootdx 在物理表、任务、运行审计和采集批次上完全隔离。
- 现有 `src/data/baostock_source.py` 的日线缺口核验兼容路径保留；新的原始数据采集不改变其语义。
- 首次投产以受控手工回填为主；每种任务在数据质量经验证后，再单独配置低频定时增量。
- 本设计不授权建表、历史全量同步、部署、重启 runner 或数据删除。

## 架构

```text
独立 data_ops runner
  -> baostock_<domain>_sync task
  -> Baostock SDK 单次登录 / 批量查询 / finally 登出
  -> baostock_<domain> 原始表
  -> baostock_ingestion_runs

data_ops_task_config / data_ops_manual_requests
  -> data_ops_task_runs / data_ops_task_heartbeats
```

建议模块边界：

```text
src/data/baostock/
  client.py             # SDK 会话、公开接口调用、ResultData 游标和错误转换
  trade_dates.py        # 交易日历采集与字段转换
  stock_catalog.py      # 证券目录快照采集与字段转换
  stock_basic.py        # 证券基础信息采集与字段转换
  clickhouse.py         # baostock_* DDL、显式写入、schema 契约和采集审计
src/data_ops/baostock_tasks.py
```

每个采集器的接口必须只暴露领域所需的参数和返回结果；handler 只做参数验证、进度转发和调用。不得建立通用的巨型任务分发器。

## 数据保存与审计规则

1. 原始表采用追加型 `MergeTree`，不使用以 `ingested_at` 替换旧行的 `ReplacingMergeTree`；同一源记录在不同时点的观察结果必须可共存。
2. 每条原始记录至少保存 `run_id`、`observed_at`、`ingested_at`、源端主字段和 `raw_json`。
3. 每次采集写入独立的 `baostock_ingestion_runs`，记录任务键、开始/结束时间、状态、规范化请求参数、SDK 版本、返回行数、写入行数及错误摘要。
4. 复用 `data_ops_task_runs` 和 `data_ops_task_heartbeats` 记录 runner 生命周期，但不复用 `mootdx_sync_runs`、`mootdx_ingestion_runs` 或 Mootdx 的 `ingest_seq`。
5. 写入函数必须指定列名；任务在访问源端前校验目标表的必需列。契约不匹配时，运行以失败审计结束且不得查询源端。
6. 默认不设置 TTL。任何保留期或清理策略必须在后续独立设计中定义，并获得明确的数据删除授权。

## 会话、错误与进度

- 每一个 `data_ops` 任务运行仅创建一个 Baostock SDK 会话；在 `finally` 中退出。
- 登录失败属于会话级错误，终止该任务且写入失败审计。
- 单标的、单日期窗口或单指标族查询失败时，记录失败样本后继续处理剩余独立项。
- 成功但无结果与源端请求失败必须分开记录，不能用空结果掩盖错误。
- 长任务按已处理标的、日期窗口或指标族向 data_ops 心跳报告进度。

## 任务接入 TODO

### Phase 0：基础运行框架

- [x] **B0：完善数据字典与部署边界**
  - 为每张表确定字段、类型、主排序键、分区键、血缘、唯一性和原始字段策略。
  - 详见 `docs/baostock-data-dictionary.md`；所有表为追加型 `MergeTree` 且不设置 TTL，数据删除策略留待后续取得明确授权的独立设计。
  - 验收：无跨源融合或覆盖路径；文档无未决字段和保留策略歧义。

- [x] **B1：建立 Baostock SDK 客户端边界**
  - 新建独立 client，封装登录、登出、公开 API 调用、`ResultData` 游标转换和错误翻译。
  - 已在 `src/data/baostock/client.py` 实现；原有 `src/data/baostock_source.py` 日线缺口核验路径未修改。
  - 验收：覆盖登录失败、查询失败、空结果、始终登出和字段原样保留的单元测试。

- [x] **B2：建立 Baostock ClickHouse 基础设施**
  - 新建 `ensure_baostock_tables()`、`baostock_ingestion_runs`、显式写入辅助函数和 schema 契约检查。
  - 已在 `src/data/baostock/clickhouse.py` 实现；DDL 不在导入时执行。
  - 验收：DDL 幂等、写入契约与缺列前置失败测试均通过。

- [x] **B3：注册独立 data_ops 任务框架**
  - 新建 `BAOSTOCK_TASK_DEFINITIONS`、handler 注册和任务参数契约。
- 手工任务保持 `manual`、默认禁用；每日目录任务单独采用交易日 `17:30` 定时配置。
- 已注册运行框架、三个受控手工任务与每日证券目录任务；每日目录任务由独立 maintenance runner 访问源端。
  - 验收：任务可由无 Web 的独立 runner 消费，完整运行审计可按请求 ID 和 run ID 查询。

### Phase 1：基础元数据

- [ ] **B4：交易日历（实现已提交，受控运行验收待执行）**
  - 表：`baostock_trade_dates`；任务：`baostock_trade_dates_sync`。
  - 参数：必填 `start_date`、`end_date`，不允许无边界回填。
  - 验收：交易日标记、查询范围、原始响应和运行审计均可按 `run_id` 查询。

- [ ] **B5：证券目录快照（实现已提交，受控运行验收待执行）**
  - 表：`baostock_stock_catalog`；任务：`baostock_stock_catalog_sync`。
  - 参数：必填 `as_of_date`；每次保存完整源端快照，不跨源去重或修正状态。
  - 验收：同一标的不同日期快照可并存；空结果与请求失败清晰区分。

- [x] **B5a：每日证券目录同步**
  - 任务：`baostock_stock_catalog_daily_sync`，由独立 `maintenance` runner 在交易日 `17:30` 运行。
  - 先从 `baostock_trade_dates` 解析不晚于当日的最近交易日；若手工同步、历史回填或此前每日任务已有该日成功快照则跳过，否则单会话拉取并写入目录和双层运行审计。
  - 空响应视为失败，避免以空目录覆盖或伪造成功快照。

- [ ] **B6：证券基础信息（实现已提交，受控运行验收待执行）**
  - 表：`baostock_stock_basic`；任务：`baostock_stock_basic_sync`。
  - 参数：显式 `symbols`，或显式指定已落库 Baostock 目录的快照日期；不得读取 Mootdx 标的池。
  - 验收：上市/退市、类型、状态与源字段完整保存；逐标的失败不影响成功项。

### Phase 2：行情与公司行动

- [ ] **B7：日、周、月 K 线**
  - 表：`baostock_stock_kline`；任务：`baostock_stock_kline_sync`。
  - 参数：标的、日期范围、频率、复权标记；不同复权口径可共存。
  - 验收：OHLCV、换手、涨跌、交易状态、ST 与原始行完整保存；停牌占位行保留源端状态。

- [ ] **B8：分钟 K 线**
  - 表：`baostock_stock_kline_intraday`；任务：`baostock_stock_kline_intraday_sync`。
  - 参数：标的、日期范围、5/15/30/60 分钟频率、复权标记。
  - 验收：时间字段解析、跨日分区、分钟字段差异及范围回填均有测试覆盖。

- [ ] **B9：复权因子**
  - 表：`baostock_adjust_factors`；任务：`baostock_adjust_factors_sync`。
  - 验收：前/后复权因子与生效日期作为原始事件追加保存，不计算复权价。

- [ ] **B10：分红送配数据**
  - 表：`baostock_dividend_events`；任务：`baostock_dividend_events_sync`。
  - 验收：公告、股东会、方案、登记、除权、派息、上市等源日期和金额字段均保留。

### Phase 3：基本面与宏观

- [ ] **B11：季度财务指标**
  - 表：`baostock_financial_metrics`；以 `metric_family` 区分盈利、营运、成长、偿债、现金流和杜邦指标。
  - 任务：`baostock_financial_metrics_sync`。
  - 验收：报告期与公告期独立保存；每个指标族的字段和空值语义可追溯。

- [ ] **B12：业绩快报与预告**
  - 表：`baostock_performance_express`、`baostock_performance_forecasts`。
  - 任务：分别以公告日期范围同步。
  - 验收：同一报告期的不同公告或修订版本可并存。

- [ ] **B13：宏观指标**
  - 表：`baostock_deposit_rates`、`baostock_loan_rates`、`baostock_reserve_ratios`、`baostock_money_supply_monthly`、`baostock_money_supply_yearly`。
  - 任务：`baostock_macro_sync`；每种指标独立表及结果计数。
  - 验收：发布日期和生效日期不混淆；月度、年度记录不转换为日线。

### Phase 4：运行治理与投产

- [ ] **B14：健康检查、限流与可恢复回填**
  - 在 B4 至 B6 的真实访问结果基础上，确定超时、退避、单会话最大请求数和断点参数。
  - 验收：可注入网络失败并查询失败审计；恢复任务不会覆盖既有原始行。

- [ ] **B15：逐任务部署与运行手册**
  - 每个数据域补充默认调度建议、首次手工回填命令、只读核验 SQL 和发布生命周期闸门。
  - 验收：无 Web 服务的独立 runner 能执行单任务，ClickHouse 中可完整追溯该运行。

## Phase 0/1 审计整改 TODO

以下项目来自 2026-08-07 对 B0 至 B6 的代码、数据字典和 data_ops 契约审计。它们是 B4、B5、B6 首次受控运行的前置条件；在全部关闭前，不得将 Phase 0 或 Phase 1 标记为已验收完成。

- [ ] **A1（P1）：恢复原始观察的追加保存语义**
  - 问题：`baostock_trade_dates` 和 `baostock_stock_catalog` 当前使用 `ReplacingMergeTree`，会按业务键替换历史观察，与“所有原始数据可追溯”的设计冲突。
  - 处理：两张原始表改为追加型 `MergeTree`；如需“当前日历”或“某日最新目录”，新建只读视图或独立派生表，不替换原始记录。
  - 验收：同一 `calendar_date` 或 `(as_of_date, symbol)` 的两个不同 `run_id` 均可被原始表查询到；当前状态视图只返回最新观察。
  - 影响：若线上已建旧表，必须在维护窗口执行保留备份的受控迁移，不能直接修改 DDL。

- [ ] **A2（P1）：明确并实现首次部署建表边界**
  - 问题：runner 在 handler 前检查 `baostock_ingestion_runs` 表契约，而 `ensure_baostock_tables()` 位于 handler 内；空库首次运行时无法到达建表逻辑。
  - 处理：确定唯一的 bootstrap 方案：由受控发布迁移预先建表，或建立不访问 Baostock 的独立 bootstrap 任务。常规采集任务不应同时承担建表和运行前契约检查。
  - 验收：针对空 ClickHouse schema 的 runner 集成测试证明表创建路径可达；随后普通任务在调用 SDK 前完成全部目标表契约检查。
  - 影响：此项需要更新部署手册和发布生命周期闸门，但不授权自动部署或执行 DDL。

- [ ] **A3（P1）：统一证券基础信息的数据字典、DDL 与写入契约**
  - 问题：数据字典声明 `snapshot_date`、`name` 并按 `snapshot_date` 分区，现有 `baostock_stock_basic` DDL 与插入均未包含这些字段，实际按 `observed_at` 分区。
  - 处理：先定义 `query_stock_basic` 的快照日期和名称字段语义，再同步更新数据字典、DDL、显式写入列、schema 契约和测试。
  - 验收：字典、`system.columns`、显式 insert 列表和采集结果完全一致；单次基础信息任务可按快照日期与 `run_id` 追溯。

- [ ] **A4（P1）：修复目录空响应的完成判定**
  - 问题：手工目录同步可将空结果写入 `success`；每日任务仅检查成功审计，因此可能跳过实际没有目录行的日期。
  - 处理：将“目录快照完成”定义为成功审计且满足最小有效行数；空结果明确写为 `no_data` 或失败，且不得阻止同日后续重试。
  - 验收：模拟空手工目录响应后，每日任务仍会发起查询；真实有效快照才会触发跳过逻辑。

- [ ] **A5（P2）：按任务覆盖全部读写表的 schema 契约**
  - 问题：当前 runner 仅检查 `baostock_ingestion_runs`；交易日历、目录和基础信息表缺列时可能在调用源端后才失败。
  - 处理：每个任务定义明确的读表、写表契约；在建立 SDK 会话前逐表校验必需列，错误信息包含任务键、表名和缺失列。
  - 验收：为 B4、B5、B6 分别模拟目标表缺列，确认 handler 与 SDK 查询均未被调用。

- [ ] **A6（P2）：记录实际加载的 Baostock SDK 版本**
  - 问题：`baostock_ingestion_runs.sdk_version` 当前固定写入 `baostock-0.9.3`，可能与实际加载的包版本不一致。
  - 处理：从运行时加载的 SDK 包读取版本；无法读取时明确记录 `unknown` 及诊断信息，不得伪造锁定版本。
  - 验收：测试注入不同版本号，审计记录与实际加载版本一致。

- [ ] **A7（P2）：将目录历史回填从 B0–B6 最小范围中隔离**
  - 问题：当前实现额外引入 `baostock_catalog_backfill_*` 表、CLI、断点状态和每日目录任务，超出 B0–B6 的原始最小范围。
  - 处理：将目录历史回填作为独立的后续专题，单独审计其表、断点、重试和部署方案；在基础元数据契约稳定前，不将其作为 Phase 0/1 的验收依据。
  - 验收：基础 B0–B6 测试、DDL 和运行文档不依赖回填表或脚本；独立专题另有设计和验收记录。

## 建议执行顺序

先关闭 A1 至 A4 并重新审计 B0 至 B3；获得数据库设计批准后，再实施 B4。A5 至 A7 须在对应任务进入受控运行前关闭。B4 至 B13 必须逐项完成测试、运行审计验证和人工审计后，才进入下一项。B14 与 B15 在至少一个基础元数据任务的真实受控运行后实施。

## 验收与发布边界

每项实施前须说明修改范围、数据库对象和验证命令。每项完成后须运行范围对应的测试和 `git diff --check`，并报告实际结果、数据库影响与 Git 状态。

涉及 Baostock 表结构或写入契约的发布，必须先停止对应任务消费者、只读确认在途运行排空、部署同一版本的代码与 DDL、进行 schema 契约检查，再恢复 runner。不得以 `enabled=false` 作为唯一的发布隔离手段，因为已排队的手工请求仍可能被旧 runner 消费。
