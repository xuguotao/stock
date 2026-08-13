# Mootdx 日线指定历史范围质量普查：设计

日期：2026-08-12（Asia/Shanghai）
状态：执行前设计，待确认；本设计不授权任何日线事实数据写入。

## 目标与边界

新增可重复、只读的历史范围质量普查入口，检查 `mootdx_stock_kline` 中
`frequency='daily'` 的可读覆盖、来源状态及基础字段质量。它只产生运行审计和
JSON/Markdown 报告；绝不对 `mootdx_stock_kline` 执行 `INSERT`、`UPDATE`、
`DELETE`、`ALTER` 或 `OPTIMIZE`，不改变 TTL、日常同步、XDXR、研究公式、部署和服务。

固定 history 权威源为 `9317b6f02a724637baa3f9592c1ece12`；调用者可显式传入该
run，但默认值为此 run。参数为：

- `--start-date YYYY-MM-DD`、`--end-date YYYY-MM-DD`（闭区间，必填成对）；
- `--symbols-file`（UTF-8、每行一个规范 `symbol`，空行和 `#` 注释忽略）；
- `--sample-limit`（每类每月的确定性样例上限，默认 20）；
- `--dry-run`（只生成输出，不写任何审计或业务表）；
- `--output-dir`（保存 `<run-id>.json` 与 `<run-id>.md`）。

非 dry-run 由受控 Data Ops 手工任务执行，task key 建议为
`mootdx_daily_history_quality_census`。它只向现有 `data_ops_task_runs` 写入
running 与最终 `succeeded`/`failed` 审计；`params_json`/`result_json` 记录范围、
权威 source run、symbols 文件 SHA-256、按月计数、样例摘要及输出文件校验值。
中断或异常必须写 `failed`（含已完成月份和错误），绝不产生成功结论。dry-run 不创建
`data_ops_task_runs` 记录。

## 预期交易日口径

普查的键空间不是“当前目录 × 自然日”，也不是“无 history 行即缺失”。每个自然月
单独读取和计算，禁止跨全历史的大 JOIN。

1. 日期首先必须存在于 `trade_calendar` 且 `is_open=1`。周末、节假日和日历覆盖外的
   日期不产生“应有键”。若请求范围超出日历覆盖，报告明确给出
   `calendar_unavailable`，不把这些日子计为缺口。
2. 对每个日历交易日，仅将生命周期可证明已上市的标的纳入“应检查标的”：
   优先 `stocks.list_date`，其次 history 成功行的最早日期仅作为**保守下界**。
   当前活跃目录不能反推过去的活跃状态；它只用于限定可审查 universe，不用于把退市
   标的剔除或追溯上市。
3. 有 `baostock_stock_basic` 时，`ipo_date` 和 `out_date` 是补充生命周期证据：
   `trade_date < ipo_date` 或 `trade_date > out_date` 的组合不计为应有键。
   若 lifecycle 元数据不存在、冲突或只具当前目录状态，则不扩大“应有键”；对应
   观察项以 `needs_review` 样例输出，并标识 `lifecycle_evidence_insufficient`。
4. `history_backfill_members`（冻结 5,210 标的）是此次 history 审计的标的基准。
   `--symbols-file` 时取交集，并在报告中列出文件内未知标的。没有文件时，不因当前
   catalog 的 `is_active`、ST 状态或后续消失而改变历史预期。

这使“应有键”成为有日历和生命周期证据的保守集合：不会误报上市前、停牌外的非交易日、
周末或节假日；停牌日不能由股票日历单独确定，因此日历交易日但 history/online 都缺且
无正式 no-data 证据时必须进入 `needs_review` 或 `source_missing`，而非伪装为无数据。

## 分类规则与优先级

每个已纳入预期键空间的 `(symbol, trade_date)` 按下列顺序唯一分类。分类依据会随样例
一并保留。

1. `covered`：online 存在 daily 行，且该行的 `ingest_seq` 对应
   `mootdx_ingestion_runs FINAL` 中 `status='succeeded'`。合法 legacy 基线行仅在可明确
   证明为已完成的 `mootdx_history_baseline` ingestion 时纳入；失败、running、缺失
   ingestion 审计的物理行一律不可读、不可计 covered。
2. `source_confirmed_no_data`：history 权威 run 的 progress 对该 symbol 为 `no_data`，
   或 `mootdx_daily_gap_verifications FINAL` 对该键的最新正式 verdict 为 `no_data`
   （若后续有相反的正式核验，最新核验优先）。范围型 `mootdx_daily_gap_reviews` 仅在
   明确 no-data/无交易来源理由时作为补充证据；`no_repair` 本身不能等同 no-data。
3. `needs_review`：online 缺失但 history 权威 run 在该键有行（迁移遗漏或来源冲突）；
   或已有 gap verdict `available`/`error`；或生命周期、停牌、Baostock 证据需人工判定。
   此类样例必须带 history 行数、online 物理/可读行数、gap verdict 和生命周期证据。
4. `source_missing`：history 权威 run 对该 symbol 没有 source 行，且没有上述明确
   no-data 证据，也没有足以升级为 needs-review 的正向 history/核验证据。它表达“来源
   缺失或未覆盖”，绝不表达“该标的无数据”。

基本字段异常独立于覆盖分类：仅检查可读 online daily 行，分别计
`close <= 0`、`high < low`、`open/close` 不在 `[low, high]`、`volume < 0`、
`amount < 0`。重复有效键为成功 ingestion 过滤后物理行数减
`uniqExact(symbol, trade_date)`；该计数和字段异常不得改变 coverage 分类。

## 执行模型与输出

任务把范围切为自然月；每个月按下列小查询加载有限集合，再在 Python 中对该月键集分类：

1. 读该月开放交易日、冻结 members 和可用 lifecycle 证据；
2. 读该月 history 权威 run 的 `(symbol, trade_date)` 存在性；
3. 读该月 online daily 物理行及其成功 ingestion 可读性；
4. 读相关 history progress、gap verification/review 和可选 Baostock 元数据；
5. 计算分类、基础质量与稳定排序样例（`symbol, trade_date, reason`）。

不执行历史全范围 JOIN，也不要求 `mootdx_stock_kline FINAL` 覆盖全表；每月查询必须有
`frequency='daily'` 与该月日期谓词。输出包含全局摘要和每月：应检查标的数、应有键数、
actual covered 数、缺失数、四类数、五种字段异常数、重复有效键数，以及每类最多 N 个
样例（symbol、日期、分类依据、online ingestion/source、history source run、gap
核验信息）。JSON 是机器可读的规范结果；Markdown 和 CLI 仅是它的确定性渲染。

相同输入、相同 source run、同一数据库快照下结果可逐字段比较；报告记录 source run、
calendar/lifecycle 覆盖边界、输入文件哈希和查询契约版本，避免把时点差异误判为逻辑变化。

## 方案比较与选择

| 方案 | 优点 | 风险 | 结论 |
| --- | --- | --- | --- |
| 复用 Data Ops 运行审计 + 文件报告 | 无新表，现有后台可追踪，dry-run 易做到零写入 | 月度详情保留在 result JSON/文件 | 采用 |
| 新建月度结果明细表 | 可 SQL 比较细节 | 新 schema/TTL/迁移面，且会扩大本专项 | 不采用 |
| 复用 daily gap 表写普查结果 | 表相近 | 混淆“核验结论”和“普查快照”，覆盖语义不足 | 不采用 |

## 验证计划

单元/集成测试将至少覆盖：history 覆盖、明确 no_data、history 缺失、online 缺失而
history 有行、failed ingestion 物理行不可读、五种字段异常、上市前/非交易日不形成缺口、
按月切分、dry-run 零审计写入、失败终态与 JSON/Markdown 一致。实现完成后运行相关
pytest、`git diff --check`，并以 fake ClickHouse 断言 SQL 从未包含对
`mootdx_stock_kline` 的写入或维护语句。
