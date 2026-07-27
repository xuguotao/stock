# Mootdx 同步模块化设计

## 目标

将 `src/data/mootdx_clickhouse_sync.py` 按同步职责拆分为可独立理解、测试和复用的模块，同时保持现有 CLI、data-ops handler、任务键、ClickHouse 写入和运行审计的兼容性。

## 边界与非目标

本次只修改 Mootdx 同步门面、其新增的 `src/data/` 子模块、直接调用适配层、相关测试与必要计划文档。不会修改数据源选择、证券池、同步频率、复权公式或数据质量口径；不会修改表结构、迁移、历史数据、部署、runner 配置或 Web 路由；不会执行真实同步或数据库写入。

## 兼容性契约

- `sync_mootdx_offline_data(...)` 保持现有公开签名、默认值、结果键和异常传播方式。
- `ensure_mootdx_tables`、`verify_mootdx_daily_gaps` 及当前由测试或相邻模块引用的兼容导出继续从原门面可用。
- data-ops 继续按既有任务键调用同一同步门面；不会把 SQL 或审计逻辑复制到 handler/CLI。
- `mootdx_sync_runs`、`mootdx_ingestion_runs`、`mootdx_xdxr_event_versions`、`mootdx_xdxr_symbol_observations`、`mootdx_xdxr_symbol_runs` 等既有写入顺序、行形状和失败审计语义保持不变。

## 模块边界

`src/data/mootdx_clickhouse_sync.py` 变为薄兼容门面，保留公开导入路径并委托下列模块：

- `src/data/mootdx_sync/orchestrator.py`：同步任务编排、进度回调、公共 run/ingestion 审计和按任务的写入调度。
- `src/data/mootdx_sync/catalog.py`：股票池解析、目录行、目录生命周期和目录变化事件。
- `src/data/mootdx_sync/kline.py`：日线、分钟线、指数线、日线状态、缺口验证及 Baostock 回补。
- `src/data/mootdx_sync/xdxr.py`：XDXR 拉取、逐标的诊断/观测、事件版本和内容哈希。
- `src/data/mootdx_sync/clickhouse.py`：Mootdx 建表 SQL、视图、通用读取/批量写入、ingest sequence 和审计持久化辅助函数。
- `src/data/mootdx_sync/common.py`：无数据域归属的纯转换、日期/数值/JSON 工具及共享类型。

非核心的报价、财务、分笔、F10 与文件任务留在与其结果表对应的轻量任务函数中，由编排层调度；若没有足够复杂度，不另建万能模块或抽象层。

## 数据流与失败处理

门面构造客户端和数据源后调用编排层。编排层在需要时建表、分配一次 ingest sequence、解析股票池、按任务调用数据域函数、保留原有表名写入及优化动作，并始终写入最终 `mootdx_sync_runs` 和 `mootdx_ingestion_runs` 审计。股票池解析阶段失败继续立即写 failed ingestion 审计并向调用方抛出；单任务源端或写入失败继续记录在结果的 `failed` 中、完成最终审计并保留错误文本。XDXR 断路器仍将外层 run 标记为失败。

## 测试策略

先为兼容门面和 data-ops handler 建立契约测试，再按 catalog、K 线/缺口和 XDXR 迁移对应的成功、空结果、源端失败与写入失败断言。测试继续使用内存 ClickHouse double，不连接真实数据库。迁移每个数据域后运行对应 pytest；收口运行 Mootdx 同步、XDXR、data-ops handler/runner 测试与 `git diff --check`。

## 风险与回滚

风险主要是跨模块传递时遗漏审计字段、写入表行形状或兼容导出。通过先固化契约、保留门面和逐域测试降低风险。本任务无数据库影响；如需回滚，回退本重构提交即可恢复原文件布局，不涉及数据回退。
