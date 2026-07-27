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
```

如果不设置 `DATA_OPS_CLICKHOUSE_*`，runner 默认复用 `STOCK_CLICKHOUSE_*`。只有当 runner 需要连接不同地址时，才单独设置 `DATA_OPS_CLICKHOUSE_HOST`、`DATA_OPS_CLICKHOUSE_USER`、`DATA_OPS_CLICKHOUSE_PASSWORD`、`DATA_OPS_CLICKHOUSE_DATABASE`。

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
- Web 后台连接同一个 ClickHouse 后，可以在数据中心看到任务状态。

## macOS launchd

本机开发环境可以使用：

```bash
scripts/install_data_ops_launchd.sh install
scripts/install_data_ops_launchd.sh status
scripts/install_data_ops_launchd.sh uninstall
```

交易时段推荐拆成三个 launchd 实例：

```bash
TASK_GROUP=realtime DATA_OPS_RUNNER_ID=server-a-realtime scripts/install_data_ops_launchd.sh install
TASK_GROUP=intraday DATA_OPS_RUNNER_ID=server-a-intraday scripts/install_data_ops_launchd.sh install
TASK_GROUP=maintenance DATA_OPS_RUNNER_ID=server-a-maintenance scripts/install_data_ops_launchd.sh install
```

任务组职责：

- `realtime`：`quote_snapshot_capture`、`quote_rollup_refresh`，用于高频快照和聚合刷新。
- `intraday`：`minute5_intraday_sync`，用于全市场 5m 分钟线同步。
- `maintenance`：`stock_master_sync`、`quality_snapshot`、`post_close_maintenance`、`minute5_quality_repair`、`data_health_repair`、`mootdx_daily_gap_repair`、`mootdx_daily_gap_verify`、`mootdx_daily_gap_review`，用于股票主数据、质量快照、日终维护和受限手工修复。

拆分后，5m 分钟线同步耗时较长时不会阻塞快照采集和聚合刷新。

安装脚本会读取当前 shell 环境。若希望 launchd 使用 `.env` 中的值，请先执行：

```bash
set -a
source .env
set +a
scripts/install_data_ops_launchd.sh install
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

启动 runner 后，打开数据中心的“更新任务状态”。如果 Web 后台和 runner 连接同一个 ClickHouse，应能看到：

- 任务启停配置。
- 最近运行结果。
- 最近错误。
- runner 心跳。
- 手动运行触发状态。

## 手动触发审计（只读）

Web 的“运行一次”只写控制面持久化记录：更新 `data_ops_task_config.manual_trigger` 镜像，并追加一条 `data_ops_manual_requests` 请求。请求记录包含不可变的 `request_id` 与经过任务参数契约校验的 `params`；Web 不执行同步、修复或监控循环。runner 从请求表顺序消费，写入 `data_ops_task_runs.manual_request_id/request_params` 与心跳，再将请求标记为 `success` 或 `failed`。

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
