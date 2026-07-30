# Mootdx Reconcile 后置 Baostock 核验设计

## 目标

当用户创建带唯一 `trade_date` 的 `mootdx_daily_kline_reconcile` 请求并进入终态后，由 maintenance runner 自动创建一次同日残余缺口的 `mootdx_daily_gap_verify` durable request；Baostock 只核验，不自动写入日线。

## 数据流

1. runner 消费用户发起的单日 Mootdx reconcile request。
2. 无论该 reconcile 的 runner 结果是成功还是失败，读取该日期的 Mootdx 质量明细。
3. 仅将该日仍缺失的标的封装为 verify items，并创建 `mootdx_daily_gap_verify` 请求。
4. 已有同日期、同标的集合的 pending/running verify request 时复用其 request ID；无残余缺口时不创建请求。
5. verify 终态会写入已有的核验审计；页面刷新后显示 `available`、`no_data`、`error`。只有用户手动点击精准回补，`available` 项才进入 Baostock 写入任务。

## 安全边界

- 只处理显式 manual reconcile 的 `trade_date`；定时 Mootdx sync 不触发。
- verify items 的 `start_date`、`end_date` 与 `trade_dates` 均为该一个交易日。
- 后置失败不得覆盖原 reconcile 终态，也不得阻断其 request/run 审计。
- 不自动创建 `mootdx_daily_gap_repair`，不使用 Baostock 处理非残余缺口。

## 验收

- reconcile 有残余缺口时创建一次可追溯的同日 verify request。
- 无残余、重复执行、非 manual reconcile 不创建重复 verify request。
- 失败 reconcile 仍可创建核验请求；后置异常只记录诊断。
- 页面将自动创建的核验请求纳入状态提示，精准回补仍需显式人工操作。
