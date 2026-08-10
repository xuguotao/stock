# akshare 退役重构设计

日期:2026-08-10
状态:已与用户确认(范围 / 替代源策略 / 分期结构)

## 背景与目标

akshare 当前在项目内有 5 类触点,但股票日线/分钟线的数据主路径早已是 ClickHouse + 新浪/腾讯,akshare 只剩兜底和若干专用接口。目标:**完全卸载 akshare 依赖包**,全库 `import akshare` 清零(文档提及除外),功能不回退。

## 现状触点清单

| # | 触点 | 位置 | 用途 | 退役方式 |
|---|------|------|------|----------|
| 1 | `AKShareSource` 类 | `src/data/akshare_source.py` | 日线/股票列表/实时行情/分钟线兜底 | 纯删除 |
| 2 | minute5 同步兜底 | `src/data/clickhouse_minute5_sync.py:311,405` | 历史回填第三兜底 | 纯删除 |
| 3 | 指数日线入库 | `src/data/clickhouse_daily_sync.py:244` `ak.stock_zh_index_daily` | `index_daily` 表每日写入 | 换 baostock |
| 4 | 基金代理指数/美股 | `src/research/fund_tail_advice.py:170`(`index_hist_cni` / `stock_zh_index_hist_csindex` / `stock_us_daily`);`src/data/sina_source.py:232`(股票列表兜底,一期纯删除) | 基金尾盘策略代理数据 | baostock 优先 + 裸抓补缺口 |
| 5 | 基金元数据 | `src/web/backend/fund_tail.py:188`、`scripts/fund/build_fund_tail_candidates.py:164` `ak.fund_name_em` | 基金名称/类型查询 | 裸抓东财 `fundcode_search.js` |

已确认的事实:

- `DataAggregator` 默认链为 ClickHouse → 腾讯 → (新浪 → AKShare);AKShare 是最后一环,删除后主路径不受影响。
- `index_daily` 表现存 10 个 code(`000001/000300/000905/399001/399006` 及带 sh/sz 前缀变体)全部为 baostock 覆盖的宽基指数,二期无需兜底。
- `index_daily` 存在同一指数两种 code 格式并存的存量重复(如 `000001` 与 `sh000001`)。**本设计只换写入源,不清洗存量**;清洗另立任务。
- `fetch_financials` 全项目无调用方,AKShareSource 的实现是死路径;`base.py` 的接口定义保留(其他 source 仍在实现)。
- 基金代理 17 项分三类:csindex(000300/000905/000827/399989/399976)、cni(399396/399330/399006/980017)、us_sina(QQQ)。baostock 指数覆盖为有限官方列表,980017 等国证行业指数与 QQQ 确认拿不到,必须裸抓。

## 总体策略

- 范围:**完全卸载 akshare 包**(用户确认)。
- 替代源:**baostock 优先 + 裸抓公开接口补缺口**(用户确认)。裸抓目标是 akshare 底层本身的接口——东财 push2his 指数 K 线、东财 `fundcode_search.js`、新浪美股日线——用 urllib 复刻,不引入新依赖,风格对齐现有 `_download_fund_nav_from_eastmoney_js`。
- 实施结构:**分三期,每期独立验证、独立提交**(用户确认)。

## 一期:纯删除(零替代)

改动:

1. 删除 `src/data/akshare_source.py` 整个文件(`AKShareSource`、`_fetch_bars_sina`、`_parse_akshare_intraday_bars`、`_intraday_period`)。
2. `src/data/aggregator.py`:默认链移除 AKShareSource 项,链变为 ClickHouse → 腾讯 → 新浪;原 `try/except ImportError` 结构随之简化删除。
3. `src/data/clickhouse_minute5_sync.py`:两处兜底列表移除 `AKShareSource` 及其 import。
4. `src/data/sina_source.py:229-244`:`fetch_stock_list` 的 akshare 兜底分支删除,sina 失败返回空列表,由 aggregator 层继续降级(链上有 ClickHouse)。保持一期"纯删除"性质,不在此引入 baostock。
5. 同步删除/改造 tests 中引用 `akshare_source` 的用例。

验收:

- `pytest` 全绿。
- 全库 `import akshare` 只剩二期/三期触点(触点 #3/#4/#5)与 `pyproject.toml`。
- 手工冒烟:Web 三页面(watchlist_monitor / tail_live / stock_trend)与尾盘回测各跑一次。

## 二期:指数日线换 baostock

改动:

1. `src/data/clickhouse_daily_sync.py`:`_fetch_akshare_index_daily` 替换为 `_fetch_baostock_index_daily`,使用 `query_history_k_data_plus`(frequency="d",fields 含 date/open/high/low/close/volume/amount)。
2. code 映射:`_index_source_symbol` 输出加 `.`(`sh000001` → `sh.000001`)以匹配 baostock 格式。
3. 返回 DataFrame 列对齐到 `_index_daily_rows` 现有期望(`date/open/high/low/close/volume/amount`),`_index_daily_rows` 本体不改。
4. baostock 连接的 login/logout 复用 `src/data/baostock/client.py` 的现有封装。

验收:

- 同一历史窗口(近 30 个交易日)分别跑新旧 fetcher 对比:行数一致、close 完全相等;若出现口径差异,记录差异并人工确认后放行。
- 用新 fetcher 实际入库一个增量窗口,确认 `index_daily` 增量写入正常。

## 三期:基金链路(baostock 优先 + 裸抓补缺口)

改动:

1. `src/research/fund_tail_advice.py` 的 `download_proxy_index` 重写:
   - csindex/cni 的 000xxx/399xxx 指数先试 baostock。
   - baostock 拿不到的(预计 980017 国证芯片及部分国证行业指数,实现时先探测确认)落东财 push2his 指数 K 线裸抓。
   - us_sina(QQQ)用新浪美股日线接口裸抓。
   - 三个 normalize 函数(`normalize_akshare_cni_index` 等,来自 `src/research/fund_tail_backtest`)按新数据源输出重写或删除,保持下游 CSV 列不变(`date/close` 等现有口径)。
2. 裸抓代码若超过约 100 行,拆到 `src/research/fund_data_sources.py`;否则留在 `fund_tail_advice.py` 内。
3. `fund_name_em` 替代:裸抓东财 `fundcode_search.js`(全量基金代码/名称/类型,即 akshare 该接口的数据源)。抓取逻辑放 `src/research/fund_tail_advice.py`,`src/web/backend/fund_tail.py` 与 `scripts/fund/build_fund_tail_candidates.py` 改为 import 该函数。
4. `src/data/sina_source.py` 在一期已处理,本期无遗留。

收口:

5. `pyproject.toml` 删除 `akshare>=1.14` 依赖。
6. 全库 `grep akshare` 清零(文档提及除外)。

验收:

- 17 只基金代理 CSV 全部下载成功;宽基代理(000300/000905 等)与 akshare 版本做窗口对比(行数一致、close 相等或差异在数据口径可解释范围内)。
- `scripts/fund/daily_fund_tail_advice.py` 端到端跑通,产出新一期报告。
- 全量 `pytest` 绿。

## 明确不做的(YAGNI)

- 不为裸抓接口建正式 `DataSource` 抽象(消费方只有基金链路两处)。
- 不清洗 `index_daily` 的存量重复 code(只换写入源,清洗另立任务)。
- 不动 `src/data/base.py` 的 `fetch_financials` 接口定义。
- 不改变基金代理口径(不换代理指数、不移除 QQQ 基金)。

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| 裸抓接口(东财/新浪)无官方保障,未来可能变动 | akshare 本质也是爬这些接口;自封装后变动面更可控,失败时有日志与降级返回空 |
| baostock 对部分国证 399xxx 行业指数覆盖不确定 | 三期实现时先探测,拿不到统一落东财裸抓兜底 |
| 一期删除后兜底链变短,极端情况下新浪/腾讯同时故障时无第三兜底 | ClickHouse 是主路径且数据已在库内;接受该风险 |
| 网络环境对国际接口的限制 | QQQ 走新浪美股(国内可达),不引入国际站依赖 |
