# Mootdx 日线服务器健康检查设计

**目标：** 以独立、只读的健康检查从 mootdx 内置 HQ 全量服务器清单中选出最多五台可用日线服务器，并原子写入 data_ops 部署单元的本地运行时配置。

## 范围与边界

- 新模块位于 `src/data_ops/mootdx_daily_server_health.py`，因为它是数据获取前的运行运维能力，而不是行情数据源适配器。
- `scripts/refresh_mootdx_daily_servers.py` 提供人工 CLI；健康检查另注册为现有 data-ops runner 的独立任务 `mootdx_daily_server_health`，不作为日线同步或核对任务的隐式前置步骤。
- 不读取或写入 `~/.mootdx/config.json`，不写行情数据，不连接数据库。
- mootdx 候选直接来自 `mootdx.server.hosts["HQ"]`；候选中的 `addr`、`port`、`site` 会转成项目内部服务器记录并按 `host:port` 去重。
- 模块唯一公开的路径解析函数使用 `DATA_OPS_RUNTIME_DIR`。独立部署时该变量应指定 data_ops 部署单元的可写 `runtime/` 目录；本仓库本地开发未设置时，默认解析为仓库根目录的 `runtime/`。未来消费者复用该函数，不能自行硬编码路径。

## 探测与判定

每台服务器在一个串行探测流程中执行，服务器间用最多三个工作线程并发：

1. 在三秒上限内执行 TCP 连接。失败即记录 `tcp` 失败并淘汰。
2. 使用固定服务器和三秒 socket 超时创建 `Quotes.factory(market="std", bestip=False, ...)` 客户端；对四只哨兵股票一次批量请求报价：`000001.SZ`、`600519.SH`、`300750.SZ`、`688277.SH`。返回覆盖至少三只才继续，否则淘汰。
3. 对报价成功的每只哨兵股票串行请求最近五根 `frequency="day"` 日线。每个调用都有三秒硬上限；五根均返回合法 OHLCV 的样本记为通过。合法行要求 `open/high/low/close/volume` 均为有限数字、OHLC 为正、`low <= open/close <= high`、成交量非负。任一超时或异常立即停止该服务器的后续请求。
4. 日线通过至少三只，且通过样本包含至少一只 `.SZ` 和一只 `.SH`，服务器才健康。单只日线空结果只记录为该样本失败；两只及以上失败、报价整体空、请求超时、异常或 OHLCV 非法均不健康。

单台服务器从 TCP 开始有十二秒总时限；一旦余量不足则记录 `server_timeout`。每台结果保存 TCP、报价、各股票日线、失败分类、错误摘要、总耗时和延迟。健康服务器的 score 是通过日线样本数，排序键为 `(-score, latency_ms, host, port)`，截取前五。

## 配置契约

配置文件为 `${DATA_OPS_RUNTIME_DIR}/mootdx_daily_servers.json`，有效期二十分钟；该目录未设置时为 `<项目根>/runtime/mootdx_daily_servers.json`。`checked_at` 和有效期从整轮探测完成时计算。写入先落到同目录临时文件、`fsync` 后用 `os.replace()` 原子替换到最终的 `mootdx_daily_servers.json`，读取方不会看到半截 JSON。该运行状态不放入 `src/` 或受版本控制的 `config/`，从而既能随 data_ops 独立部署，也不会污染源码或版本化配置。

顶层字段：

- `schema_version`：固定版本号；
- `checked_at`、`expires_at`：UTC ISO-8601 时间；
- `healthy_servers`：本轮健康池；每项有 `host`、`port`、`server`、`score`、`latency_ms`、`checked_at`；
- `previous_healthy_servers`：检查开始前配置中的健康池；
- `all_results`：每个候选的完整探测记录；
- `summary`：候选数、TCP/报价/日线统计、健康数，以及 `available` 和 `unavailable_reason`。

当本轮无健康服务器时，脚本仍写完整诊断。若上次配置的健康池仍未过期，则保留它为 `healthy_servers`；`summary.available` 仍为 `false`，`unavailable_reason` 为 `no_healthy_servers`，使读取方不会误把旧池当成本轮成功。连续失败继续保留该池，但不刷新其原始 `expires_at`。不存在有效旧池时，`healthy_servers` 为空。空池或过期配置均通过 `summary.available: false` 和相应原因（`no_healthy_servers`、`config_expired`）明确不可用。CLI 在本轮无健康服务器或写后配置不可用时以非零退出。

## 可测试性与验收

模块将网络连接、mootdx 客户端创建、当前时间和原子替换作为可注入边界，测试不访问网络也不使用真实 mootdx 服务器。测试覆盖：一个日线空仍健康、两个空淘汰、报价空、请求超时、OHLCV 非法、排序、保留上次有效池、原子写入和过期配置。实现遵循测试先行；验收运行目标 pytest、CLI 的 `--help` 只读检查和 `git diff --check`。

## 后续调度（不属于本任务）

如需定时执行，可由运维在既有调度机制中为 data_ops 部署单元指定可写目录，并按小于二十分钟的间隔运行：

```bash
DATA_OPS_RUNTIME_DIR=/srv/data-ops/runtime \
  uv run python scripts/refresh_mootdx_daily_servers.py
```

本任务不提供安装、注册、部署或重启动作。

## DataOps 任务接入

正式接入后，现有 runner 的 `maintenance` 组拥有独立任务 `mootdx_daily_server_health`：`schedule_kind="interval"`、`interval_seconds=900`、最大运行时 720 秒、陈旧阈值 780 秒。Mootdx 内置 HQ 列表当前有约 141 个去重端点；按三台并发和每台十二秒上限估算，一轮最坏约 564 秒，因此十五分钟间隔避免重叠且保持在二十分钟有效期内。

任务 handler 只调用健康检查模块并将 `output_path`、检查/过期时间、可用状态、健康数和候选数作为轻量结果交给 data_ops 运行审计；`all_results` 不复制到数据库。无健康服务器时，JSON 仍会原子写入并保留未过期旧池；handler 以含摘要的异常结束，使 data_ops 审计与心跳标为失败。允许写入既有的 `data_ops_task_*` 审计表，但不创建新表、不写行情表，也不将健康服务器池存入数据库。
