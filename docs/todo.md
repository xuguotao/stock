# 当前待办

更新时间：2026-07-27。

## 已完成

- [x] 项目入口、文档归档、旧 XDXR 手工脚本和本地再生成物清理（见 `plan-2026-07-22-project-cleanup.md`）。
- [x] `src/web/backend/app.py` 首批路由拆分：data-ops、Mootdx 数据质量和复权刷新审计已迁入专属 router；其余 Web 路由仍保留在应用工厂中。

## 接下来

- [x] 在 Web 后台展示 `research_adjustment_refresh_audits`，让复权刷新状态、阻断原因和发布版本可见。
- [x] Mootdx 日线质量页三项正式手工操作完成收口：`mootdx_daily_gap_repair`、`mootdx_daily_gap_verify`、`mootdx_daily_gap_review` 默认 disabled/manual 并由 maintenance runner 消费；Web 仅持久化请求及按 `request_id` 查询，review-no-repair 新结论写入 `mootdx_daily_gap_reviews`。完成条件包括部署建表、重启 maintenance runner，并在下一个发布周期移除 `jobs.json` 只读回退。
- [ ] 为数据库数据字典增加可生成的结构部分，降低字段变更后的文档漂移。
- [ ] 完成主分支推送、部署与 data-ops runner 重启后的运行验收。

## 后续优化

- [ ] 继续按功能拆分 `src/web/backend/app.py` 的其余路由等超大模块。
- [x] Mootdx 同步已拆分为 `src/data/mootdx_sync/` 数据域模块（见[模块化计划](superpowers/plans/2026-07-27-mootdx-sync-modularization.md)）。
- [ ] 为前端按路由拆包，降低首屏 JavaScript 体积。
- [ ] 建立日志与报告保留周期，避免本地运行产物持续增长。
