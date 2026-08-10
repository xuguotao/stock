# 安全代码清理审计报告（第一轮）

> 审计日期：2026-08-10
> 审计性质：只读；本报告不删除代码、不改配置、不写入数据库。

## 结论摘要

本轮发现两个可独立实施、低风险的清理批次：

| 批次 | 建议 | 影响范围 | 风险 |
| --- | --- | --- | --- |
| 1 | 删除未接入任何运行链路的策略筛选器模块及其专属测试 | 2 个 Python 文件 | 低 |
| 2 | 移除未被受跟踪源码、脚本、测试或当前文档使用的 Python 直接依赖 | `pyproject.toml`、`uv.lock` | 低 |

不建议在本轮删除旧 XDXR 同步模块、研究复权读取器或无文档脚本。它们虽存在静态零引用线索，但仍有兼容表、研究链路或仓库外人工调用的可能，未达到安全删除门槛。

## 执行复核（2026-08-10）

经审核后，已执行上述两个低风险批次：

- 删除 `src/strategy/filters.py` 与 `tests/test_strategy/test_filters.py`；全仓不再存在这些模块或三个筛选器类的非审计引用。
- 从 `pyproject.toml` 移除 `scipy`、`statsmodels`、`tqdm` 的直接声明，并以 `uv lock --offline` 刷新 `uv.lock`。`statsmodels` 与 `patsy` 已从锁文件移除；`scipy` 和 `tqdm` 仍由保留的 `cvxpy`、`mootdx`/`huggingface-hub` 传递依赖保留。
- `uv lock --check` 成功；全量 Python 测试进程成功完成；`frontend` 的 `npm run build` 成功完成；`git diff --check` 通过。

本次复查没有发现额外达到“建议删除”证据阈值的候选。旧 XDXR、研究复权读取器和人工 CLI 仍保留在“待确认”范围，未对数据库、部署或运行任务造成改动。

## 审计方法与边界

- 基线：受跟踪 Python 文件 332 个、测试文件 149 个、前端源文件 38 个。
- 正式入口：检查 FastAPI 路由注册、`data_ops.runner` 任务注册、`scripts/` CLI、`config/launchd/` 模板和前端路由。
- 引用核验：用 Python AST 枚举 `src` 模块的导入者，再以 `rg` 复核源码、脚本、测试、配置和当前文档中的符号与字符串引用。
- 测试核验：`python -m pytest --collect-only -q` 成功收集 1,058 项测试。
- 依赖核验：检查 `pyproject.toml` 的每项直接依赖在受跟踪 Python 源码、脚本、测试、配置和非归档文档中的使用点；前端直接依赖均有源码或构建配置使用点。

限制：未安装 `vulture` 或 `ruff`，因此未以它们的启发式未使用符号结果作为证据。Python 动态导入、仓库外 cron/launchd 调用和未跟踪文件均不适合仅凭静态扫描作删除结论。

## 建议删除

### 1. 未接入的策略筛选器模块

- 分类：建议删除
- 位置：`src/strategy/filters.py`；`tests/test_strategy/test_filters.py`
- 当前职责：提供日突破、日趋势和股票池筛选器；测试文件只验证该模块。
- 证据：
  - 静态引用：全仓仅 `tests/test_strategy/test_filters.py` 导入 `DailyBreakoutFilter`、`DailyTrendFilter` 与 `StockPoolFilter`；没有 `src/`、`scripts/` 或 `frontend/` 调用者。
  - 正式入口：没有包导出、CLI、FastAPI 路由、runner 任务注册、配置键或动态导入字符串引用。
  - 测试：7 项专属测试只覆盖这三个未接入的筛选器；删除测试不会降低任何已接入公共接口的覆盖。
  - 配置/文档：当前 README、架构文档、运维文档和非归档文档均未将这些筛选器列为支持能力。
- 建议：在一个独立提交中同时删除这两个文件，不改动因子、评分引擎、尾盘扫描或策略参数。
- 影响：数据库无；部署无；运行任务无。
- 验证：`python -m pytest -q`；`git diff --check`。

### 2. 无使用点的 Python 直接依赖

- 分类：建议删除
- 位置：`pyproject.toml` 的 `scipy>=1.14`、`statsmodels>=0.14`、`tqdm>=4.66`，以及由依赖解析更新的 `uv.lock`。
- 当前职责：三者都被声明为生产直接依赖，但在受跟踪仓库中没有有效使用点。
- 证据：
  - 静态引用：`rg -n --glob '!*.lock' 'scipy|statsmodels|tqdm' .` 的非归档结果仅为这三个 `pyproject.toml` 声明；仓库没有受跟踪 Jupyter notebook。
  - 正式入口：没有 CLI、Web 路由、runner 任务或构建配置导入它们。
  - 测试：1,058 项可收集测试中没有引用；源码与脚本也没有导入。
  - 配置/文档：当前文档没有把三者作为运行前提。归档的历史计划提到 `scipy`，不构成当前支持证据。
- 建议：从主依赖移除这三项，并使用项目现有的 uv 工作流刷新 `uv.lock`；不要同时调整仍有延迟导入使用点的 `matplotlib` 和 `cvxpy`。
- 影响：数据库无；部署无；运行任务无。锁文件重算后，`statsmodels` 及其 `patsy` 依赖会移除；`scipy` 仍由 `cvxpy` 的求解器依赖，`tqdm` 仍由 `mootdx` 和 `huggingface-hub` 依赖，因此二者只是不再作为项目直接依赖，不会从安装集合消失。
- 验证：在干净环境执行 `uv sync --all-extras`（或项目确认的等价安装命令）、`python -m pytest -q`、`git diff --check`。

## 待确认：不纳入本轮删除

### 3. 旧 TDXRS XDXR 写入代码

- 分类：待确认
- 位置：`src/data/tdxrs_sync.py`、`src/data/clickhouse_xdxr_sync.py` 及其专属测试。
- 当前职责：从 TDXRS 获取除权除息信息并写入历史兼容表 `xdxr_info`。
- 证据：
  - 静态引用：两个模块只有专属测试导入，没有当前 Python 调用者。
  - 正式入口：当前 `data_ops` 已使用 `mootdx_xdxr_sync`；但 `adjustment_service`、数据状态页和 `stock_data_readiness` 仍读取或展示 `xdxr_info`。
  - 测试：模块的专属测试可与代码一起移除，但其他测试仍验证 `xdxr_info` 的复权读取和数据状态。
  - 配置/文档：`docs/tdxrs-data-source-guide.md` 仍为当前文档索引项，数据字典把 `xdxr_info` 标为“旧表，历史兼容”。
- 建议：先确认 `xdxr_info` 今后是否仍由仓库外任务填充，以及复权功能迁移到 Mootdx 表的计划。确认弃用并完成迁移后，再单独删除 TDXRS 代码、指南、状态展示和旧表依赖；本轮不动。
- 影响：若误删会影响复权读取与数据健康展示，因此不能按低风险处理。

### 4. 研究复权读取器

- 分类：待确认
- 位置：`src/data/research_adjustment_reader.py` 及 `tests/test_data/test_research_adjustment_reader.py`。
- 当前职责：按已发布的研究复权 run 读取原始、前复权和后复权日线。
- 证据：
  - 静态引用：当前只有专属测试导入该读取器。
  - 正式入口：没有 Web 路由、CLI 或 runner 直接调用；但 runner 仍注册 `research_adjustment_refresh`，持续生产其读取的数据契约。
  - 测试：3 项专属测试验证“已发布 run”和“缺失因子时失败关闭”的数据安全边界。
  - 配置/文档：代码本身明确声明为独立研究路径，当前系统架构也保留“日线复权研究层先独立验证”的边界。
- 建议：确认是否计划让研究/回测消费该读取器。若答案是否定，应在后续专项中连同研究复权刷新任务、表结构和文档做完整退役评估；仅删除读取器会留下孤立的数据生产链。
- 影响：数据库与研究数据口径可能受影响，本轮不动。

### 5. 未被仓库引用的人工 CLI 脚本

- 分类：待确认
- 位置：`scripts/data/import_fund_tail_clickhouse.py`、`scripts/data/sync_clickhouse_minute5_kline.py`、`scripts/ops/check_data_sources.py`、`scripts/ops/maintain_clickhouse_tables.py`、`scripts/ops/run_daily_maintenance.py`、`scripts/research/build_clickhouse_research_dataset.py`、`scripts/research/validate_research_adjustment_snapshot.py`、`scripts/tail/daily_review_snapshot.py`、`scripts/tail/diagnose_tail_factors_walkforward.py`、`scripts/tail/verify_tail_signal_outcomes.py`。
- 当前职责：人工数据导入、运维诊断、研究构建或复盘；其中部分可执行写库、维护或本地任务。
- 证据：
  - 静态引用：文件名没有被当前源码、测试、配置或非归档文档引用。
  - 正式入口：它们本身就是 CLI 入口，文本零引用不能证明未被用户的 shell 历史、cron 或仓库外 launchd 调用。
  - 测试：多数没有专属测试；这意味着不能以测试缺失作为删除证据。
  - 配置/文档：部分脚本无文档入口，部分相关能力仍在架构边界内。
- 建议：先由维护者确认每个脚本近 30 天是否实际运行。确认后应优先把保留脚本写入运行文档并补最小 `--help`/参数测试；确认弃用的脚本才能单独删除。特别是 `run_daily_maintenance.py` 声明为 cron/launchd 用途，需先排除仓库外调度。
- 影响：可能影响数据同步、维护或人工研究流程，本轮不动。

## 已核验保留

- 前端所有直接依赖均有使用点：`vue`、`vue-router`、`element-plus`、`echarts` 被页面或入口导入；`vite`、`@vitejs/plugin-vue`、`typescript`、`vue-tsc` 被构建配置或脚本使用。
- Python 直接依赖 `pandas`、`pyarrow`、`numpy`、`pydantic`、`pyyaml`、`python-dotenv`、`fastapi`、`clickhouse-driver` 均有源码使用点。
- `matplotlib` 与 `cvxpy` 虽为延迟导入，分别仍由回测/因子图表和组合优化模块使用；不能移除。
- `uvicorn[standard]` 仍由 README 与 `scripts/ops/restart_web.sh` 的服务启动命令使用。

## 建议实施顺序

1. **批次 1：策略筛选器删除。** 删除 `src/strategy/filters.py` 与 `tests/test_strategy/test_filters.py`，运行全量 Python 测试。
2. **批次 2：依赖精简。** 移除 `scipy`、`statsmodels`、`tqdm` 并刷新 `uv.lock`，在干净环境安装后运行全量 Python 测试。
3. **不进入本轮：** 对三个待确认组先确认实际运行与数据口径，再建立独立退役任务；不得与上述低风险删除混合。

每个批次均应在独立、可回滚提交中完成；执行前后运行 `git diff --check`。本报告不授权数据库迁移、表删除、部署、服务重启、数据同步或推送。
