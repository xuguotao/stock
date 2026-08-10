# mootdx 数据源说明

最后验证日期：2026-07-09

本项目将 `mootdx` 作为可选行情数据源使用。它适合评估通达信行情服务器和补充数据可用性，但目前还没有加入 `DataAggregator()` 的默认 fallback 链路。

## 安装

`mootdx` 放在 `market` 可选依赖组中：

```bash
uv sync --extra market
```

当前固定版本为 `mootdx==0.11.7`。该包声明支持 Python `>=3.8,<4.0`；本项目已在 Python 3.13.5 环境中安装并验证。

## 日线服务器健康池（data_ops）

日线请求前可单独运行以下健康检查；它只探测网络与行情服务，不写行情、数据库、`~/.mootdx/config.json`，也不会触发现有日线同步或核对任务：

```bash
DATA_OPS_RUNTIME_DIR=/srv/data-ops/runtime \
  uv run python scripts/refresh_mootdx_daily_servers.py
```

脚本的代码位于 `src/data_ops/mootdx_daily_server_health.py`。候选直接读取 mootdx 内置的 `mootdx.server.hosts["HQ"]` 全量 HQ 列表，并按 `host:port` 去重；不会使用项目固定静态候选池或调用 mootdx 的 `bestip`。未设置 `DATA_OPS_RUNTIME_DIR` 时，本仓库开发环境默认输出到 `<项目根>/runtime/mootdx_daily_servers.json`；独立 data_ops 部署必须将该变量指向部署单元内的可写 `runtime/` 目录。读取方应使用同模块的 `runtime_config_path()` 和 `read_runtime_config()`，而不是自行硬编码路径。

输出文件名固定为 `mootdx_daily_servers.json`，并以同目录临时文件、`fsync`、`os.replace()` 写入，读取方不会看到半截 JSON。顶层字段包括：

- `schema_version`、`checked_at`、`expires_at`；
- `healthy_servers`：本轮通过业务校验的全部可用服务器，按评分和延迟排序；每项有 `host`、`port`、`server`、`score`、`latency_ms`、`checked_at`；
- `previous_healthy_servers`：本轮开始前仍有效的池；
- `all_results`：所有候选的 TCP、报价、每只哨兵日线、失败类别及耗时；
- `summary`：统计、`available`、`unavailable_reason` 和是否保留旧池。

健康检查先做 TCP；通过后批量验证 `000001.SZ`、`600519.SH`、`300750.SZ`、`688277.SH` 的报价，再按股票串行读取最近五根日线。单请求最多 3 秒、单服务器最多 12 秒、最多并发检查 3 台；任一请求超时或异常即停止该服务器的后续请求。报价至少覆盖 3/4，日线至少三只各返回五根完整、合法的 OHLCV（价格为有限正数且满足 `low ≤ open/close ≤ high`），并覆盖沪深市场才会进入健康池。健康服务器按日线通过样本数降序、延迟升序排序，保留前五。

健康池有效期为 20 分钟。空文件、损坏文件或过期文件由 `read_runtime_config()` 显式标为不可用（例如 `config_missing`、`config_invalid`、`config_expired`）。本轮没有健康服务器时，脚本仍写完整诊断且返回非零；若上次池尚未过期，会保留在 `healthy_servers`，但本轮的 `summary.available` 为 `false`、`unavailable_reason` 为 `no_healthy_servers`，避免把旧池误报为本轮检查成功。连续失败不会覆盖仍未过期的旧池，也不会延长它原有的有效期。

健康检查已注册为 maintenance runner 的独立 data_ops 任务 `mootdx_daily_server_health`：默认每 900 秒运行一次，最大运行时 720 秒，陈旧阈值 780 秒。它与日线同步和核对任务独立，不作为它们的隐式前置步骤。data_ops 审计表只保存输出路径、检查/过期时间、可用状态、健康数和候选数；完整 `all_results` 与健康池仍只保存于本地 JSON。本轮无健康服务器时，handler 在写完 JSON 后使 data_ops 运行审计标记为失败。此变更不安装、启动或重启 runner；部署后由既有 maintenance runner 自动消费该默认任务配置。

## 可获取的数据类型

根据官方文档和当前小样本实测，`mootdx` 可获取的数据分为线上行情、线上扩展信息、财务数据和本地通达信文件读取四类。

### 线上标准行情

通过 `Quotes.factory(market="std")` 获取，当前项目优先评估这一类：

| 数据类型 | mootdx 接口 | 当前项目状态 | 说明 |
| --- | --- | --- | --- |
| 股票实时行情 | `quotes(symbol=[...])` | 已适配 | 支持多股票批量请求，输出价格、开盘、昨收、最高、最低、成交量、成交额等字段 |
| 股票列表/数量 | `stocks(market=...)`, `stock_count(market=...)` | 已适配 | 支持深市、沪市、北交所市场代码；项目返回前会过滤普通 A 股代码前缀 |
| 股票 K 线 | `bars(symbol, frequency, start, offset)` | 已适配 | 支持 1m、5m、15m、30m、60m、日线、周线、月线等；项目当前统一适配日线和分钟 OHLCV |
| 指数 K 线 | `index(symbol, frequency, start, offset)` | 已适配离线落库 | 可取上证指数等指数 K 线；当前不接入项目统一行情接口 |
| 历史分时 | `minutes(symbol, date=...)` | 已适配扩展探测 | 官方建议优先使用该接口替代 `minute()` |
| 实时分时 | `minute(symbol)` | 已适配扩展探测 | 官方文档提到该接口曾有数据异常反馈，不作为项目主路径 |
| 分笔成交 | `transaction(symbol, start, offset)` | 已适配扩展探测 | 当前分笔，接口最多返回一定数量记录 |
| 历史分笔成交 | `transactions(symbol, date, start, offset)` | 已适配扩展探测 | 指定日期分笔数据 |
| 除权除息 | `xdxr(symbol)` | 已适配离线落库 | 返回分红、配股、送转、股本变化等信息 |
| 公司资料目录 | `F10C(symbol)` | 已适配扩展探测 | 可获取 F10 资料标题目录 |
| 公司资料详情 | `F10(symbol, name)` | 已适配扩展探测 | 根据 `F10C` 的标题读取详情正文 |
| 区间 OHLC | `k(symbol, begin, end, adjust)`, `ohlc(...)` | 未适配 | 支持不复权、前复权 `qfq`、后复权 `hfq` |

### 财务数据

`mootdx` 有两类财务相关能力：

| 数据类型 | mootdx 接口 | 当前项目状态 | 说明 |
| --- | --- | --- | --- |
| 个股财务摘要 | `Quotes.finance(symbol)` | 已适配离线落库 | 返回股本、资产、收入、利润、每股净资产等字段 |
| 历史专业财务文件列表 | `Affair.files()` | 已适配扩展探测 | 返回 `gpcw*.zip` 文件名、哈希、大小 |
| 历史专业财务文件下载 | `Affair.fetch(downdir, filename)` | 未适配 | 下载通达信专业财务数据文件 |
| 本地专业财务文件解析 | `Affair.parse(downdir, filename)` | 未适配 | 解析 `.zip` 或 `.dat` 财务文件为 DataFrame |

### 本地通达信数据读取

通过 `Reader.factory(market="std", tdxdir="...")` 读取本机通达信目录，适合已有本地 `vipdoc` 数据的场景：

| 数据类型 | mootdx 接口 | 当前项目状态 | 说明 |
| --- | --- | --- | --- |
| 本地日线 | `Reader.daily(symbol)` | 未适配 | 读取 `vipdoc/{sz,sh}/lday/*.day` |
| 本地 1 分钟/5 分钟线 | `Reader.minute(symbol, suffix="1" 或 "5")` | 未适配 | 读取通达信本地分钟文件，支持 `.1/.5` 和 `.lc1/.lc5` 格式 |
| 本地 5 分钟时间线 | `Reader.fzline(symbol)` | 未适配 | 读取本地 5 分钟数据 |
| 板块信息 | `Reader.block(symbol, group=...)` | 未适配 | 读取通达信板块文件 |
| 自定义板块 | `Reader.block_new(...)` | 未适配 | 读取或写入自定义板块 |

### 暂不建议使用的能力

- 扩展市场 `Quotes.factory(market="ext")`：官方文档标注“扩展市场目前已经失效无法使用”，第一版不接入。
- `minute(symbol)`：官方文档提到该接口曾有异常反馈；项目只在 probe 中与 `minutes()` 对比，不作为主路径。
- `stocks()` 原始返回：通达信股票目录包含指数、分类和其他非普通股票条目；项目使用前必须过滤。

## 项目适配器

直接使用 `MootdxSource`：

```python
from datetime import date

from src.data.mootdx_source import MootdxSource

source = MootdxSource(bestip=False, timeout=15)
quotes = source.fetch_realtime_quotes(["000001.SZ", "600519.SH"])
bars = source.fetch_intraday_bars("000001.SZ", date(2026, 7, 9), "5m")
daily = source.fetch_bars("000001.SZ", date(2026, 7, 1), date(2026, 7, 9))
```

适配器会统一输出项目现有字段：

- 实时行情：`symbol, price, open, prev_close, high, low, volume, amount, change_pct, timestamp`
- 日线：`date, open, high, low, close, volume, amount, adjusted_close, symbol`
- 分钟线：`datetime, time, symbol, open, high, low, close, volume, amount`

为了便于评估数据源，还额外暴露以下 probe 专用方法：

- `fetch_minutes(symbol, trade_date)`：调用 `client.minutes(...)`
- `fetch_realtime_minute(symbol)`：调用 `client.minute(...)`
- `fetch_transactions(symbol, trade_date=None)`
- `fetch_xdxr(symbol)`
- `fetch_finance_frame(symbol)`
- `fetch_index_bars(symbol="000001", frequency="daily")`
- `fetch_f10_catalog(symbol)`
- `fetch_f10_detail(symbol, title)`
- `fetch_affair_files()`

## ClickHouse 离线同步

当前项目已经增加独立离线同步入口，只写 `mootdx_*` 表，不写入现有生产表，也不修改 `DataAggregator()` 默认数据源顺序。

脚本入口：

```bash
python scripts/sync_mootdx_clickhouse.py \
  --symbols 000001.SZ,600519.SH \
  --trade-date 2026-07-09 \
  --tasks stock_catalog,quote_snapshot,stock_kline_daily,stock_kline_intraday,index_kline,xdxr,finance_snapshot \
  --frequencies 5m,daily \
  --limit 2
```

默认采集任务：

| 任务 key | 数据内容 | 目标表 |
| --- | --- | --- |
| `stock_catalog` | 股票目录，按解析后的股票池过滤 | `mootdx_stock_catalog` |
| `quote_snapshot` | 实时行情快照 | `mootdx_quote_snapshots` |
| `stock_kline_daily` | 股票日 K | `mootdx_stock_kline` |
| `stock_kline_intraday` | 股票分钟 K，默认 `5m` | `mootdx_stock_kline` |
| `index_kline` | 指数 K 线，默认上证指数、深证成指、创业板指 | `mootdx_index_kline` |
| `xdxr` | 除权除息事件 | `mootdx_xdxr` |
| `finance_snapshot` | 个股财务摘要 | `mootdx_finance_snapshot` |
| 每次运行 | 同步参数、结果、失败信息 | `mootdx_sync_runs` |

### catalog 与日线自动运行

`stock_catalog` 和 `stock_kline_daily` 已接入独立 `data_ops` runner。默认配置如下：

| data_ops task | 交易日时间 | 行为 |
| --- | --- | --- |
| `mootdx_stock_catalog_sync` | 08:30 | 从 mootdx 全量股票目录建立权威快照，记录新增、移除、名称/ST 变化。 |
| `mootdx_daily_kline_sync` | 15:35 | 以最新 catalog 有效池同步当日日线；单标的依次尝试 offset `5`、`20`、`800`。 |
| `mootdx_daily_kline_reconcile` | 16:05 | 仅查询并重试当天缺少日线的标的，不重跑已成功标的。 |
| `stock_universe_profile_refresh` | 16:15 | 读取目录与所有来源日线，重算全项目统一的可用股票池标签。 |

运行状态由 `data_ops_task_runs` 和 `data_ops_task_heartbeats` 保存；源端参数、插入量、失败样本和质量结果由 `mootdx_sync_runs` 保存。日线标的状态保存在 `mootdx_symbol_data_status`：

三个 Mootdx 任务的“调度参数”除 `time` 外，还包含连接配置。独立 runner 会在**每一轮任务开始时**创建一个 `MootdxSource`，并在该轮全量标的请求中复用同一客户端；手工脚本与 runner 的默认值保持一致：

```json
{
  "time": "15:35",
  "rate_limit": 0.02,
  "timeout": 15,
  "bestip": false
}
```

| 参数 | 含义 | 默认值 | 使用建议 |
| --- | --- | ---: | --- |
| `rate_limit` | 同一任务内两次 Mootdx 请求的最小间隔，单位秒 | `0.02` | 源端不稳时增加到 `0.05`；不要改回旧实现的隐式 `0.2`。 |
| `timeout` | 单次 Mootdx socket 超时，单位秒 | `15` | 临时网络问题可提高到 `30`。 |
| `bestip` | 每次任务启动时是否重新测速选择服务器 | `false` | 日常关闭，排障或服务器失效时临时开启。 |
| `server` | 可选固定服务器，格式 `host:port` | 未设置 | 用于可复现基准或已确认的稳定服务器；格式错误会使任务明确失败。 |

旧任务配置会在 runner 下一个循环自动补齐上述缺失项，同时保留已保存的执行时间、限额与启停状态。

### 统一可用股票池标签

`stock_universe_profile_refresh` 是唯一的标签刷新任务。它以最新开市日为基准，使用最近 20 个交易日的合法日线计算流动性；日线可来自 mootdx 或按需核验后写回的 Baostock。默认规则为近 20 日至少 15 个成交日、日均成交额至少 1,000 万元、排除 ST 和北交所。

规则保存在 data-ops 任务的 `schedule_config`：`lookback_days`、`min_trading_days`、`min_average_amount`、`min_listing_age_days`、`include_beijing`。通过后台保存任一业务阈值时会自动递增 `rule_version`；随后点击“运行一次”即可立刻使用新规则全量重算。结果写入 `stock_universe_profiles`，任务审计会记录基准日、规则版本、目录有效数、日线有效数、流动性达标数和最终可用数。

排障时可由 runner 手工传入 `symbols`，仅刷新指定标的，例如：

```python
from src.data.stock_universe_profile import StockUniverseProfileRules, refresh_stock_universe_profiles
from src.data.clickhouse_source import ClickHouseStockDataSource

refresh_stock_universe_profiles(
    client=ClickHouseStockDataSource()._client_instance(),
    rules=StockUniverseProfileRules(),
    symbols=["000001.SZ"],
)
```

- `active`：最近请求成功，连续失败数清零。
- `temporary_failed`：源端请求异常，保留首次发现时间并累加连续失败数。
- `no_data`：已由独立状态工作流显式确认目标日无有效成交日线；默认跳过，但满 30 天后会自动复查。日线缺口的 Baostock `no_data` 证据保存在 `mootdx_daily_gap_verifications`，主同步不会据 Mootdx 空结果或无效行直接推断该状态。
- `disabled`：仅供人工明确停用，自动任务不请求。

每次 catalog 和日线同步都会返回 `diagnostics.*.audit`：

- `healthy`：目录和日线覆盖、质量检查均符合目标。
- `degraded`：目录总量相对上一快照变化超过 2%，或日线覆盖低于 99.5%、存在单标的请求失败、存在被过滤的无效行。
- `failed`：目录源端为空，或日线覆盖低于 98%。`data_ops` 会将该运行标记为失败；详细原因仍保留在 mootdx 运行记录中。

日线主同步只请求 Mootdx。Mootdx 未返回目标日有效数据时保留为待核验缺口，不在主同步中调用 Baostock。`mootdx_daily_gap_verify` durable task 使用一个任务级 Baostock 会话写入 `available`、`no_data` 或 `error` 证据；`mootdx_daily_gap_repair` 只消费完整 `available` 证据，以 `source='baostock'` 写入 `mootdx_stock_kline`。两类任务均由 maintenance runner 审计消费。

### 历史日线缺口的受控恢复

先在“日线质量”页运行只读历史盘点。页面按 90 天窗口读取当前可维护股票池（当前有效、非 ST、且上市日不晚于目标日）的覆盖汇总；盘点不会创建手工请求或写入数据。

经人工确认后，单个交易日的恢复顺序固定如下：记录执行前覆盖；创建一次 `mootdx_daily_kline_reconcile`，且手工参数只能为 `trade_date`；按返回的 `request_id` 轮询终态并记录 runner、sync、ingest 审计；刷新同日覆盖。该任务只请求该日缺失标的，数据源为 Mootdx。

只有 Mootdx 终态后仍存在残余缺口，且经过单独人工确认时，才可对残余的同一股票、同一交易日创建 Baostock 核验与精准回补。精准回补只使用当前选中日期的 `available` 证据，不能携带同一股票的其他历史日期。任何日期失败、出现意外范围或审计缺失时，停止后续日期，不自动重试。

该功能不需要表迁移或调度变更；发布时必须同时更新 Web 与 maintenance runner，并按既有维护流程重启 maintenance runner 后再创建日期定向请求。

### 研究复权的历史日线基线

`mootdx_stock_kline.ingest_seq=0` 表示全局入库序号启用前已经存在的历史日线。它不属于后续增量消费范围：增量研究复权只读取关联 `mootdx_ingestion_runs` 且状态为 `succeeded` 的非零序号。

首次研究复权发布必须显式执行 `scripts/build_research_adjustment_data.py --full`。该唯一路径会把零序号历史日线作为一次性基线读入，并将完整 OHLCV 副本写入 `research_adjustment_raw_bars`；随后发布的 `research_adjustment_runs` 和后续增量均由 `input_ingest_seq` 固定边界。原始日线不会因研究复权基线而被改写。

人工执行日线缺口核对：

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_kline_daily \
  --trade-date 2026-07-09 \
  --daily-reconcile
```

### 手工运行指南

脚本入口为 `scripts/sync_mootdx_clickhouse.py`。手工执行前请确认已安装 `market` 可选依赖，并已配置 `STOCK_CLICKHOUSE_*`：

```bash
uv sync --extra market
uv run --no-sync python scripts/sync_mootdx_clickhouse.py --help
```

常用参数如下。未列出的 probe、分钟线和扩展信息任务不属于 catalog 与日线的日常维护路径。

| 参数 | 含义 | 日常建议 |
| --- | --- | --- |
| `--tasks` | 要运行的 mootdx 任务，逗号分隔。 | `stock_catalog` 或 `stock_kline_daily`，不要在日常维护中混入其他离线探测任务。 |
| `--trade-date` | 日线目标交易日，格式 `YYYY-MM-DD`。 | 指定收盘日；省略时为当天。 |
| `--symbols` | 仅处理指定的 `000001.SZ` 格式标的。 | 排障或抽样时使用；省略后日线从最新 catalog 有效池读取。 |
| `--limit` | 仅处理解析后股票池的前 N 只，`0` 表示全量。 | 正常使用 `0`；网络或逻辑验证时使用小值。 |
| `--daily-mode` | 日线模式：`incremental` 或 `backfill`。 | 每日用 `incremental`；历史补齐用 `backfill`。 |
| `--daily-offset` | `backfill` 单标的请求的最大日线根数。 | 当前源端有效上限为 `800`。 |
| `--start-date` / `--end-date` | `backfill` 写入的日期边界。 | 只限制写入范围，不会突破源端约 800 根日线的返回上限。 |
| `--daily-reconcile` | 先查库，再只请求目标日缺失的标的。 | 日终补缺和异常恢复使用。 |
| `--recheck-no-data` | 强制将已标为 `no_data` 的标的重新请求。 | 人工确认源端恢复、代码状态变化时使用；正常任务会在 30 天后自动复查。 |
| `--rate-limit` | 两次 mootdx 请求之间的最小间隔（秒）。 | `0.02` 为当前全量实测值；源端不稳时提高到 `0.05`。 |
| `--timeout` | mootdx socket 超时秒数。 | 默认 `15`；临时网络问题可增至 `30`。 |
| `--bestip` / `--server` | 自动挑选或固定通达信行情服务器。 | 排障时使用 `--bestip`；已验证稳定地址时使用 `--server host:port`。 |
| `--include-beijing` | 将北交所纳入股票池。 | 默认关闭，需明确覆盖北交所时才开启。 |
| `--no-ensure-tables` | 不执行表 DDL。 | 表已就绪的批量任务可用；首次运行不要使用。 |

#### 每日目录同步

目录同步始终读取源端全量列表，不会被旧 catalog 限制，因此可发现新增股票。若目录结果为空，审计会标为 `failed`，不会覆盖现有目录。

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_catalog \
  --rate-limit 0.02
```

#### 每日日线主同步

主同步使用最新 catalog 中的非 ST 沪深有效池。每只股票先请求 `offset=5`；无结果或异常时依次降级为 `20`、`800`。单标的错误不会中断整批任务，结果会写入 `mootdx_symbol_data_status` 和 `mootdx_sync_runs`。

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_kline_daily \
  --trade-date 2026-07-09 \
  --rate-limit 0.02
```

#### 日终缺口核对

该命令不会重写已成功的日线，只查询并请求目标交易日缺失的标的。适合主同步后运行，也适合修复部分网络失败。

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_kline_daily \
  --trade-date 2026-07-09 \
  --daily-reconcile \
  --rate-limit 0.05
```

#### 指定标的排障与无数据复查

先对单标的执行，输出 JSON 中的 `diagnostics.stock_kline_daily` 会给出各 offset 的尝试结果、过滤行数和最终审计等级。

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_kline_daily \
  --symbols 301583.SZ \
  --trade-date 2026-07-09 \
  --recheck-no-data \
  --rate-limit 0.05
```

#### 历史回补

`backfill` 按源端返回的 800 根日线写入指定日期窗口；它适合首次建库或修复历史缺口。运行时间较长，且会优化实际写入的日分区，不应在盘中执行。

```bash
uv run --no-sync python scripts/sync_mootdx_clickhouse.py \
  --tasks stock_kline_daily \
  --daily-mode backfill \
  --daily-offset 800 \
  --start-date 2023-07-01 \
  --end-date 2026-07-09 \
  --trade-date 2026-07-09 \
  --rate-limit 0.02
```

### 后台管理与 runner

后台导航中的 `Mootdx 数据源` 页面读取同一套 ClickHouse 状态：可编辑启停、调度类型、`schedule_config` JSON、运行上限和失联阈值；也可请求下一轮 runner 手工运行。页面的“运行审计”读取 `mootdx_sync_runs`，健康摘要读取当前 catalog、日线和标的状态表。

页面提交“运行一次”只创建带不可变 `request_id` 的持久化手工请求；实际执行仍由独立 runner 完成。日线质量页的定向回补、Baostock 核验和“确认无需回补”分别使用 `mootdx_daily_gap_repair`、`mootdx_daily_gap_verify`、`mootdx_daily_gap_review`，均由 maintenance runner 消费。Web 仅校验参数、保存请求并按 `request_id` 查询状态，绝不在请求进程内同步或核验。部署方式见 `docs/data_ops_runner_deployment.md`。

### 日线写入契约与失败补偿

### 日线服务器业务健康与切换

`mootdx_daily_kline_sync` 与 `mootdx_daily_kline_reconcile` 固定优先使用
`117.34.114.27:7709`，候选池依次为 `117.34.114.27:7709`、
`220.178.55.71:7709`。日线任务不会读取用户目录的 `~/.mootdx/config.json`
或用 `bestip` 的 TCP 延迟结果决定业务可用性。

在解析股票池之前，任务会对每个候选端点建立独立客户端，请求少量代表股票
报价，并请求 `000001` 最近 5 根日线。报价必须非空，且日线必须含有至少一行
有效 OHLCV；报价空记为 `empty_response`，日线空或无有效 OHLCV 记为
`business_unavailable`，都不是股票的 `no_data`。每个请求与整轮探测都有时限。

运行审计的 `params_json.server_selection` 与
`result_json.diagnostics.stock_kline_daily.server_selection` 保存
`requested_server`、`selected_server`、每个候选的分类/耗时、是否切换和最终失败原因。
所有候选失败时任务在股票池解析前失败，不产生逐证券请求或 `no_data` 状态。

受控重跑应先在运行审计确认已选择健康端点和失败原因，再由授权操作员仅创建指定
交易日的日线任务或缺口回补请求；不要以失败运行为依据自行发起全量同步或历史回补。

`mootdx_stock_kline` 的写入协议为显式 14 列，最后一列必须是本次 `mootdx_ingestion_runs` 批次的 `ingest_seq`。日线 runner 在消费任务前校验线上表列；写入层也逐行校验列数。因此表已升级、runner 仍持有 13 列旧代码时，会产生明确 failed 审计，而不是部分成功：内层记录在 `mootdx_sync_runs` 与 `mootdx_ingestion_runs`，外层记录在 `data_ops_task_runs` 和心跳。

该保护从部署了此检查并完成重启的 runner 起生效；旧常驻 Python 进程不会自行加载新代码。表或写入协议发布前，必须先停止所有 maintenance runner、等待运行审计排空并冻结新的手工请求，才允许升级表。仅将任务设为 disabled 不足以隔离 `mootdx_daily_gap_repair`，因为已排队的手工请求仍可被旧 runner 消费。具体发布顺序和只读检查见 `docs/data_ops_runner_deployment.md`。

日线任务失败不会自动重放 2026-07-20 至 2026-07-24 或任何其他历史日期。自动回放可能跨越大量标的、触发分区优化并改变运行负载，必须由单独授权的运行任务决定。质量页会继续把这些交易日显示为缺口；经人工确认后，按日期和标的创建 `mootdx_daily_gap_repair` 请求，由 maintenance runner 审计消费。例如，已获授权的操作员可通过质量页选择缺口，或调用现有 API 创建定向请求：

```bash
curl -X POST "$STOCK_WEB_URL/api/data/mootdx/daily-quality/repair" \
  -H 'Content-Type: application/json' \
  -d '{"items":[{"symbol":"000001.SZ","start_date":"2026-07-20","end_date":"2026-07-24","evidence":"已核实为 runner 写入契约失败造成的缺口"}]}'
```

该请求只进入持久化控制面，不在 Web 进程中写行情数据；应随后按 `request_id` 查询其 `data_ops_task_runs`、心跳和最终状态。不得以“缺口补偿”名义直接执行未审计的全量历史写入。

```bash
TASK_GROUP=maintenance \
DATA_OPS_RUNNER_ID=mootdx-maintenance \
scripts/install_data_ops_launchd.sh install
```

扩展探测任务：

| 任务 key | 数据内容 | 目标表 |
| --- | --- | --- |
| `minutes_probe` | 指定交易日历史分时 | `mootdx_minutes` |
| `realtime_minute_probe` | 实时分时 | `mootdx_minutes` |
| `transaction_probe` | 当前分笔成交 | `mootdx_transactions` |
| `historical_transaction_probe` | 指定交易日历史分笔成交 | `mootdx_transactions` |
| `f10_catalog_probe` | F10 资料目录 | `mootdx_f10_catalog` |
| `f10_detail_probe` | F10 资料详情，默认每只股票取前 3 个目录标题 | `mootdx_f10_detail` |
| `affair_file_list_probe` | 通达信专业财务文件列表，只记文件名、哈希和大小 | `mootdx_affair_files` |

隔离边界：

- 不写 `stocks`、`daily_kline`、`minute5_kline`、`stock_quote_snapshots`、`stock_quote_snapshots_1m`、`stock_quote_snapshots_5m`。
- 不进入今日尾盘选股、数据中心质量矩阵或生产维护任务。
- 不默认下载 `Affair.fetch()` 财务压缩包。
- 不使用官方标注失效的 `market="ext"`。

### ClickHouse 小样本实跑结果

实跑命令：

```bash
python scripts/sync_mootdx_clickhouse.py \
  --symbols 000001.SZ \
  --trade-date 2026-07-09 \
  --tasks stock_catalog,quote_snapshot,stock_kline_daily,stock_kline_intraday,index_kline,xdxr,finance_snapshot \
  --frequencies 5m,daily \
  --limit 1
```

实跑结果：`failed={}`，耗时约 65 秒，写入统计如下：

| 表 | 本次写入行数 |
| --- | ---: |
| `mootdx_stock_catalog` | 1 |
| `mootdx_quote_snapshots` | 1 |
| `mootdx_stock_kline` | 49 |
| `mootdx_index_kline` | 4800 |
| `mootdx_xdxr` | 79 |
| `mootdx_finance_snapshot` | 1 |

注意：`mootdx_index_kline` 会返回较长跨度指数历史数据。ClickHouse 对单次 INSERT 跨分区数量有限制，因此同步模块对股票和指数 K 线按 `(trade_date, frequency)` 分批写入。

## 频率映射

官方文档和 `mootdx==0.11.7` 都支持数字和字符串两种 K 线频率。项目适配器使用字符串别名：

| 项目频率 | mootdx 参数 | 含义 |
| --- | --- | --- |
| `1m` | `1m` | 1 分钟 K 线 |
| `5m` | `5m` | 5 分钟 K 线 |
| `15m` | `15m` | 15 分钟 K 线 |
| `30m` | `30m` | 30 分钟 K 线 |
| `60m` | `1h` | 60 分钟 K 线 |
| `daily` | `day` | 日 K 线 |

官方文档提到 `minute()` 曾有数据异常反馈，并建议使用 `minutes()` 替代。因此项目适配器用 `bars(..., frequency=...)` 获取 OHLC 分钟 K 线；`minutes()` 和 `minute()` 仅保留给离线探测脚本做对比。

## 离线探测脚本

运行小样本可用性和延迟探测：

```bash
python scripts/probe_mootdx_source.py \
  --symbols 000001.SZ,600519.SH,300750.SZ \
  --frequencies 1m,5m,15m,30m,60m,daily \
  --rounds 2 \
  --sleep-grid 0,0.2,0.5 \
  --trade-date 2026-07-09 \
  --output-dir reports/mootdx_probe
```

输出文件：

- `reports/mootdx_probe/latest.json`
- `reports/mootdx_probe/latest.csv`

每条结果会记录数据类型、股票代码、频率、请求前 sleep 间隔、是否成功、行数、字段列表、首尾时间、延迟和错误信息。

可用 `--bestip` 让 `mootdx` 重新测试最快行情服务器。测试后也可以用 `--server host:port` 固定指定服务器。

## 当前小样本实测结果

命令：

```bash
python scripts/probe_mootdx_source.py \
  --symbols 000001.SZ \
  --frequencies 1m,5m,15m,30m,60m,daily \
  --rounds 1 \
  --sleep-grid 0 \
  --trade-date 2026-07-09 \
  --output-dir reports/mootdx_probe \
  --timeout 10
```

实测时间：2026-07-09 14:43-14:45 左右，中国时区。

| 数据类型 | 结果 |
| --- | --- |
| `realtime_quotes` | 1 行，最新时间约 `14:43`，延迟约 47 ms |
| `minutes` | 224 行，延迟约 199 ms |
| `realtime_minute` | 224 行，延迟约 202 ms |
| `transaction` | 80 行，延迟约 203 ms |
| `xdxr` | 79 行，延迟约 204 ms |
| `daily_bars` | 当前交易日 1 行，延迟约 219 ms |
| `1m` K 线 | 224 行，最新约 `14:44`，延迟约 215 ms |
| `5m` K 线 | 45 行，最新约 `14:45`，延迟约 199 ms |
| `15m` K 线 | 15 行，最新 `14:45`，延迟约 208 ms |
| `30m` K 线 | 8 行，最新 `15:00`，延迟约 202 ms |
| `60m` K 线 | 4 行，最新 `15:00`，延迟约 202 ms |
| `index_bars` | 测试频率均返回 800 行 |
| `stock_list` | 过滤后 SZ/SH A 股 5,204 行，延迟约 4.3 s |

结论：

- 单只股票的在线 K 线请求速度足够用于定向 fallback 评估。
- 通达信原始股票目录包含大量非普通股票条目；`MootdxSource` 返回 `StockInfo` 前会先按已知 A 股代码前缀过滤。
- 目前证据支持将 `mootdx` 作为显式研究源和备选 fallback 候选，不建议直接作为默认生产数据源。

## 后台质量页

后台 `Mootdx 数据源` 页面提供任务配置、最近运行审计和概览健康状态，并可进入两个详情页：

- `Mootdx 目录质量`：显示当前同步池的市场分布、ST 数量，以及目录的新增、移除、名称/ST/市场变更事件。变更事件只追加保存，首次部署前没有历史事件属于正常情况。
- `Mootdx 日线质量`：以当前目录的沪深非 ST 标的为预期池，按交易日统计预期数、实际数、缺失数和完整度。上市起始日优先使用 `stocks.list_date`，缺失时回退到该代码在 `mootdx_stock_kline` 的首次日线日期，避免上市前日期被误判为缺失。

日线页面不会直接同步。日常缺口核对由 `mootdx_daily_kline_reconcile` 调度；人工定向回补、Baostock 核验和无需回补结论会创建各自的 manual request，等待 maintenance runner 执行。可选择 10、30 或 60 个交易日窗口定位历史缺口。

日线缺口以连续交易日区间归因：

- `建议回补`：缺口前后交易日都已有该代码日线，是同步漏数的直接证据。
- `待核验`：缺口位于所选窗口边界，或前后数据不足；没有停复牌历史时，不得视为合理缺失。
- `已知无数据`：日线数据源状态已标记为 `no_data`，默认无需重复回补。

该分类用于排列回补优先级，不能替代交易所停复牌公告。若需要把“待核验”进一步确认为合理停牌，需另行接入可追溯的停复牌历史源。

## 使用过的官方文档

- Gitee 文档目录：`https://gitee.com/ibopo/mootdx/tree/master/docs`
- 标准行情接口：`docs/api/quote1.md`
- 离线 Reader 接口：`docs/api/reader.md`
- 快速上手：`docs/quick.md`
- 最优服务器 CLI：`docs/cli/bestip.md`
- 财务数据接口：`docs/api/affair.md`
