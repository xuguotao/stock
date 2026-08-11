# 数据获取 Runner 独立部署说明

## 目标

`src.data_ops.runner` 可以部署到没有 Web 后台、没有前端页面的服务器上。runner 只负责执行数据获取任务；后台管理页面通过同一个 ClickHouse 读取配置、状态、运行记录和心跳。

## 最小部署内容

- Python 运行环境。
- 项目中 `src/`、`config/`、`scripts/` 以及依赖声明文件。
- 能访问行情数据源的网络环境。
- 能访问与 Web 后台相同的 ClickHouse。

不需要部署：

- 前端构建产物。
- FastAPI Web 后台进程。
- legacy local DB `data/web/jobs.legacy_local_db3`。

## 配置

runner 本地配置只用于连接 ClickHouse 和写日志，不保存业务任务启停状态。业务任务配置保存在 ClickHouse 的 `data_ops_task_config` 表。

可以写在项目根目录 `.env` 中，也可以由 shell、launchd 或 systemd 注入。runner 会先加载项目 `.env`，再读取环境变量。

`.env` 示例：

```dotenv
STOCK_CLICKHOUSE_HOST=127.0.0.1
STOCK_CLICKHOUSE_USER=default
STOCK_CLICKHOUSE_PASSWORD=
STOCK_CLICKHOUSE_DATABASE=stock

DATA_OPS_LOG_DIR=/var/log/stock-data-ops
DATA_OPS_RUNNER_ID=server-a
DATA_OPS_RUNTIME_DIR=/var/lib/stock-data-ops/runtime
```

如果不设置 `DATA_OPS_CLICKHOUSE_*`，runner 默认复用 `STOCK_CLICKHOUSE_*`。只有当 runner 需要连接不同地址时，才单独设置 `DATA_OPS_CLICKHOUSE_HOST`、`DATA_OPS_CLICKHOUSE_USER`、`DATA_OPS_CLICKHOUSE_PASSWORD`、`DATA_OPS_CLICKHOUSE_DATABASE`。

## Mootdx 日线写入契约与发布顺序

`mootdx_stock_kline` 的日线写入契约固定为 14 列，顺序为：`datetime, trade_date, frequency, symbol, open, high, low, close, volume, amount, source, ingested_at, raw_json, ingest_seq`。写入端始终使用这些显式列名；13 列旧记录会在发送 SQL 前失败，并指出缺少 `ingest_seq`。

维护 runner 在消费 `mootdx_daily_kline_sync`、`mootdx_daily_kline_reconcile` 或 `mootdx_daily_gap_repair` 前，会读取 `system.columns` 验证上述完整契约。检查在 `data_ops_task_runs` 已创建后、handler 尚未调用前执行：不兼容会留下 failed task run、failed heartbeat 和可操作错误，而不会伪装为成功。同步内层写入失败仍分别写入 `mootdx_sync_runs` 和 `mootdx_ingestion_runs` 的失败审计。

此检查不能改变一个已经驻留在内存中的旧 Python 进程。因此每次发布改变 Mootdx 日线写入代码或表列时，都必须在发布窗口内使用**停止 runner 的生命周期闸门**，并协调重启全部 maintenance runner；不可只更新工作目录。`enabled=false` 可以暂停计划任务，但不能阻止已排队的 manual request，因此它不能单独隔离 `mootdx_daily_gap_repair`。旧 runner 不会自行获得新版本检查，唯一可靠的发布边界是先停止其进程、排空在途运行并冻结新的手工请求。建议顺序如下，命令仅供已获生产变更授权的运维人员执行：

1. 开始维护窗口，暂停从 Web 创建新的 `mootdx_daily_gap_repair`、核验或日线手工请求；可额外将两个计划任务 `mootdx_daily_kline_sync` 和 `mootdx_daily_kline_reconcile` 设为 disabled，避免停机前开始新运行。
2. 停止每个 maintenance runner，并确认唯一消费者已经退出：macOS launchd 可使用 `launchctl bootout gui/$(id -u)/com.xuguotao.stock.data-ops-runner.maintenance`；systemd 可使用 `systemctl stop stock-data-ops@maintenance.service`。这一步必须在表迁移前完成。
3. 等待当前运行结束，并只读确认没有日线 task 的 `data_ops_task_runs.status='running'`；保留 pending manual request，待新 runner 与新表兼容后再审计消费。
4. 在生命周期闸门已生效后，部署包含表演进和 14 列写入代码的同一版本；不让旧 runner 与新表长期并存。
5. 启动同一版本的 maintenance runner。macOS launchd 可使用 `launchctl kickstart -k gui/$(id -u)/com.xuguotao.stock.data-ops-runner.maintenance`；systemd 可使用 `systemctl start stock-data-ops@maintenance.service`。
6. 在恢复计划任务开关前做只读契约检查（使用 runner 的实际 ClickHouse 环境变量）：

```bash
python -c "from src.data_ops.repository import ClickHouseDataOpsRepository as R; from src.data_ops.config import load_data_ops_config; c=load_data_ops_config(); R(host=c.clickhouse_host, user=c.clickhouse_user, password=c.clickhouse_password, database=c.clickhouse_database).assert_mootdx_kline_write_contract(); print('mootdx kline contract OK')"
```

7. 仅在检查成功后恢复原计划任务启用状态。在下一个受控日线运行后核对失败审计；若契约检查失败，保持 runner 停止，恢复与表契约匹配的代码并重新启动。不要通过删列、补默认值或把 failed run 改写为 success 规避检查。

只读 SQL 核验：

```sql
select position, name, type
from system.columns
where database = currentDatabase() and table = 'mootdx_stock_kline'
order by position;
```

在步骤 3 等待期间可使用以下只读 SQL 观察闸门是否已排空：

```sql
select
    run_id,
    any(task_key) as grouped_task_key,
    min(started_at) as run_started_at,
    max(finished_at) as terminal_finished_at,
    argMax(status, (isNotNull(finished_at), finished_at, started_at)) as latest_status,
    argMax(error, (isNotNull(finished_at), finished_at, started_at)) as error
from data_ops_task_runs
where task_key in ('mootdx_daily_kline_sync', 'mootdx_daily_kline_reconcile', 'mootdx_daily_gap_repair')
group by run_id
having countIf(finished_at is not null) = 0
order by run_started_at desc;
```

`data_ops_task_runs` is an append-only `MergeTree`: a started row and its terminal row share the same `run_id`. Do not use `FINAL where status = 'running'` to decide whether work is still in flight; a terminal record for the same `run_id` is the authoritative closure signal.

## 冒烟测试

迁移后先执行单轮验证：

```bash
python -m src.data_ops.runner --once
```

也可以按任务组验证，避免重任务阻塞高频任务：

```bash
python -m src.data_ops.runner --once --task-group realtime
python -m src.data_ops.runner --once --task-group intraday
python -m src.data_ops.runner --once --task-group maintenance
```

预期：

- 不需要启动 Web 后台。
- 不需要存在 `data/web/jobs.legacy_local_db3`。
- ClickHouse 中出现 `data_ops_task_config`、`data_ops_manual_requests`、`data_ops_task_runs`、`data_ops_task_heartbeats`。
- Web 后台连接同一个 ClickHouse 后，可以在任务调度页面看到任务状态。

## macOS launchd

本机开发环境可以使用：

```bash
scripts/ops/install_data_ops_launchd.sh install
scripts/ops/install_data_ops_launchd.sh status
scripts/ops/install_data_ops_launchd.sh uninstall
```

交易时段推荐拆成三个 launchd 实例：

```bash
TASK_GROUP=realtime DATA_OPS_RUNNER_ID=server-a-realtime scripts/ops/install_data_ops_launchd.sh install
TASK_GROUP=intraday DATA_OPS_RUNNER_ID=server-a-intraday scripts/ops/install_data_ops_launchd.sh install
TASK_GROUP=maintenance DATA_OPS_RUNNER_ID=server-a-maintenance scripts/ops/install_data_ops_launchd.sh install
```

任务组职责：

- `realtime`：`quote_snapshot_capture`、`quote_rollup_refresh`，用于高频快照和聚合刷新。
- `intraday`：`minute5_intraday_sync`，用于全市场 5m 分钟线同步。
- `maintenance`：`stock_master_sync`、`quality_snapshot`、`post_close_maintenance`、`minute5_quality_repair`、`data_health_repair`、`mootdx_daily_gap_repair`、`mootdx_daily_gap_verify`、`mootdx_daily_gap_review`、`baostock_stock_catalog_daily_sync`，用于股票主数据、质量快照、日终维护和受限手工修复。
- `mootdx_daily_server_health` 同属 `maintenance`：每 15 分钟从 mootdx 内置 HQ 列表刷新日线服务器健康池。它只把 `output_path`、可用状态和计数写入既有 data_ops 审计；完整服务器池与逐端点诊断写入 `${DATA_OPS_RUNTIME_DIR}/mootdx_daily_servers.json`，不写行情表或服务器池数据库表。
- `baostock_stock_catalog_daily_sync` 同属 `maintenance`：交易日 17:30 从 `baostock_trade_dates` 解析最近完成交易日；已有成功快照时跳过，否则单会话写入 `baostock_stock_catalog`。它只依赖 runner、Baostock SDK 和 ClickHouse，不需要 Web 或本地回填脚本。运行结果同时保存于 `data_ops_task_runs`/心跳和 `baostock_ingestion_runs`。

拆分后，5m 分钟线同步耗时较长时不会阻塞快照采集和聚合刷新。

安装脚本会读取当前 shell 环境。若希望 launchd 使用 `.env` 中的值，请先执行：

```bash
set -a
source .env
set +a
scripts/ops/install_data_ops_launchd.sh install
```

## Linux systemd 示例

第一版只提供示例，不生成自动安装脚本。

```ini
[Unit]
Description=Stock Data Ops Runner (%i)
After=network-online.target

[Service]
WorkingDirectory=/opt/stock
Environment=DATA_OPS_CLICKHOUSE_HOST=127.0.0.1
Environment=DATA_OPS_CLICKHOUSE_USER=default
Environment=DATA_OPS_CLICKHOUSE_PASSWORD=
Environment=DATA_OPS_CLICKHOUSE_DATABASE=stock
Environment=DATA_OPS_LOG_DIR=/var/log/stock-data-ops
Environment=DATA_OPS_RUNNER_ID=linux-runner-%i
ExecStart=/opt/stock/.venv/bin/python -m src.data_ops.runner --task-group %i
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

保存为 `/etc/systemd/system/stock-data-ops@.service` 后启动：

```bash
systemctl enable --now stock-data-ops@realtime.service
systemctl enable --now stock-data-ops@intraday.service
systemctl enable --now stock-data-ops@maintenance.service
```

## 后台确认

启动 runner 后，打开“任务调度”页面。如果 Web 后台和 runner 连接同一个 ClickHouse，应能看到：

- 任务启停配置。
- 最近运行结果。
- 最近错误。
- runner 心跳。
- 手动运行触发状态。

数据中心只显示数据健康、质量与修复入口，不承担调度任务管理。任务调度页按静态目录中的数据源、主数据类型和多数据类型标签筛选任务；这些标签不是 runner 配置，也不需要部署到 runner 本地。

## 手动触发审计（只读）

Web 的“运行一次”只写控制面持久化记录：更新 `data_ops_task_config.manual_trigger` 镜像，并追加一条 `data_ops_manual_requests` 请求。请求记录包含不可变的 `request_id` 与经过任务参数契约校验的 `params`；告警和详情页必须先确认，Web 不直接在 Web 进程执行同步、修复或监控循环。runner 从请求表顺序消费，写入 `data_ops_task_runs.manual_request_id/request_params` 与心跳，再将请求标记为 `success` 或 `failed`。

任务详情的只读运行历史接口为 `GET /api/data/ops-tasks/{task_key}/runs?limit=1..100`（默认 20，服务端限制 1–100）。该接口按 `started_at` 倒序返回，并按 `run_id` 去重：对于同一运行的 started 与 completed 追加记录，`finished_at` 非空的终态记录优先，不能将历史 running 记录误判为仍在执行。

同一个 `task_key` 当前必须只有一个 runner 消费者。`realtime`、`intraday`、`maintenance` 可以并行，但不得部署两个 runner 抢占同一任务；若以后需要竞争消费，应迁移到提供原子 claim/lease 的队列或事务性存储。

`request_version` 是请求及配置镜像的严格递增替换版本。首次部署时 `ensure_tables` 会创建采用该版本的新表；已有表仅新增列不能改变 `ReplacingMergeTree` 的引擎版本表达式，必须在独立的发布/数据库迁移中完成引擎迁移后再启用 durable request 消费。本任务不执行该迁移、部署或 runner 重启。

可用以下只读 SQL 按请求 ID 验证配置镜像、请求、运行和最近心跳链路：

```sql
select
    config.task_key,
    config.manual_trigger,
    config.manual_triggered_at,
    config.manual_request_id as mirrored_request_id,
    request.request_id,
    request.params as requested_params,
    request.status as request_status,
    request.claimed_by,
    request.claimed_at,
    request.consumed_at,
    run.status as run_status,
    run.manual_request_id as run_request_id,
    run.request_params as run_params,
    run.started_at,
    run.finished_at,
    run.error,
    heartbeat.runner_id,
    heartbeat.status as heartbeat_status,
    heartbeat.heartbeat_at,
    heartbeat.message
from data_ops_task_config final as config
left join data_ops_manual_requests final as request
    on request.task_key = config.task_key
left join (
    select task_key, manual_request_id,
           argMax(status, (isNotNull(finished_at), finished_at, status != 'running')) as status,
           argMax(request_params, (isNotNull(finished_at), finished_at, status != 'running')) as request_params,
           min(started_at) as started_at,
           max(finished_at) as finished_at,
           argMax(error, (isNotNull(finished_at), finished_at, status != 'running')) as error
    from data_ops_task_runs
    group by task_key, manual_request_id
) as run on run.manual_request_id = request.request_id
left join (
    select task_key, argMax(runner_id, heartbeat_at) as runner_id,
           argMax(status, heartbeat_at) as status,
           max(heartbeat_at) as heartbeat_at,
           argMax(message, heartbeat_at) as message
    from data_ops_task_heartbeats
    group by task_key
) as heartbeat using (task_key)
where request.request_id = '<manual_request_id>';
```

日线“无需回补”结论只从 ClickHouse 追加审计表读取；可用以下只读 SQL 核查最新结论：

```sql
select symbol, start_date, end_date,
       argMax(decision, decided_at) as decision,
       argMax(reason, decided_at) as reason,
       max(decided_at) as decided_at,
       argMax(request_id, decided_at) as request_id,
       argMax(runner_run_id, decided_at) as runner_run_id
from mootdx_daily_gap_reviews
group by symbol, start_date, end_date
order by decided_at desc;
```

质量页可在一个发布周期内只读回退本地 `jobs.json` 的旧 review-no-repair 结论；下一发布周期移除该回退及本地 JobStore 读取。

现有表的引擎迁移由独立发布任务执行，不属于本次代码变更：先停止对应 task 的唯一 runner，按保留历史审计的方式将 `data_ops_task_config` 和可能已存在的 `data_ops_manual_requests` 重建为 `ReplacingMergeTree(request_version)`，校验 `system.tables.engine_full` 后再启动 runner。不得用 `ALTER ... ADD COLUMN` 代替这一步，也不得删除历史 `data_ops_task_runs` 或发布记录。

The deprecated monitor and scheduler endpoints return HTTP 410 with a task API migration target. `/api/data/daily-maintenance` also always returns HTTP 410; callers must use `/api/data/ops-tasks/post_close_maintenance/run-once`. Remove these adapters after the frontend and documented callers have used `/api/data/ops-tasks` exclusively for one release.
