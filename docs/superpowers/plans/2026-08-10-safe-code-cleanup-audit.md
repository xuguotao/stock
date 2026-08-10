# 安全代码清理审计 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 生成一份基于可复现仓库证据的代码清理候选报告，不改变任何业务行为或运行状态。

**Architecture:** 审计将先建立受支持入口图，再用静态导入、测试、配置和文档反向验证候选项。结果按“建议删除、待确认、保留、非代码问题”分级；只有四类证据都支持废弃的对象才能进入建议删除清单。

**Tech Stack:** Python 3.12 AST、ripgrep、pytest 收集模式、npm/Vite 路由与依赖清单、Git。

---

### Task 1: 建立审计基线与入口清单

**Files:**
- Create: `docs/reviews/2026-08-10-safe-code-cleanup-audit.md`
- Read: `pyproject.toml`, `frontend/package.json`, `src/web/backend/app.py`, `src/data_ops/runner.py`, `scripts/`, `config/launchd/`

- [x] **Step 1: 记录工作区与审计边界**

Run: `git status --short --branch && git ls-files | wc -l`

Expected: 记录当前分支、既有未跟踪文件和受跟踪文件总数；报告不把未跟踪文件作为候选。

- [x] **Step 2: 枚举正式入口**

Run: `rg -n 'include_router|APIRouter|if __name__|parser.add_argument|TASK_GROUPS|launchd' src scripts config pyproject.toml frontend/src`

Expected: 找到 Web 路由、data-ops runner 任务注册、CLI 脚本和 launchd 模板，作为候选可达性检查的基线。

- [x] **Step 3: 写入入口审计结论**

在报告的“审计方法与入口清单”中逐类列出入口，说明动态导入与仓库外调度的残余风险。

- [x] **Step 4: 验证报告格式**

Run: `rg -n '^## |^### |建议删除|待确认|保留|非代码问题' docs/reviews/2026-08-10-safe-code-cleanup-audit.md`

Expected: 报告具备分类、证据和结论章节。

### Task 2: 扫描 Python 与脚本候选并做交叉验证

**Files:**
- Modify: `docs/reviews/2026-08-10-safe-code-cleanup-audit.md`
- Read: `src/**/*.py`, `scripts/**/*.py`, `scripts/**/*.sh`, `tests/**/*.py`, `config/**/*`, `docs/*.md`

- [x] **Step 1: 生成 Python 导入可达性线索**

Run:

```bash
python - <<'PY'
import ast
from collections import defaultdict
from pathlib import Path

files = list(Path('.').glob('src/**/*.py')) + list(Path('.').glob('scripts/**/*.py')) + list(Path('.').glob('tests/**/*.py'))
modules = {'.'.join(path.with_suffix('').parts): path for path in Path('src').glob('**/*.py') if path.name != '__init__.py'}
uses = defaultdict(list)
for path in files:
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''] if isinstance(node, ast.ImportFrom) else []
        for name in names:
            for module in modules:
                if name == module or name.startswith(module + '.'):
                    uses[module].append(f'{path}:{node.lineno}')
for module, path in sorted(modules.items()):
    if not uses[module]:
        print(f'{module}\t{path}')
PY
```

Expected: 输出无静态导入的模块线索；这不是删除结论。

- [x] **Step 2: 对每个线索核验名称、入口、测试和配置**

Run: `rg -n --glob '!docs/archive/**' --glob '!docs/superpowers/plans/2026-08-10-safe-code-cleanup-audit.md' 'src\.data\.|src\.strategy\.|src\.research\.|src\.ml\.|src\.trading\.|src\.monitoring\.' src scripts tests config frontend docs README.md pyproject.toml`

Expected: 对模块线索记录引用位置；若出现 runner、路由、脚本、配置或文档的当前关联，则分类为保留或待确认。

- [x] **Step 3: 检查脚本包装层是否有独立业务逻辑**

Run: `for f in scripts/data/*.py scripts/fund/*.py scripts/ops/*.py scripts/research/*.py scripts/tail/*.py; do printf '\n### %s\n' "$f"; sed -n '1,260p' "$f"; done`

Expected: 仅当脚本没有支持性入口、没有文档/模板调用且其业务逻辑已被其他当前模块替代时，才列为建议删除。

- [x] **Step 4: 写入逐项证据**

每一项使用设计文档规定的字段：位置、职责、四类证据、建议、影响和验证命令；不以“搜不到引用”单独定论。

### Task 3: 扫描前端与直接依赖候选

**Files:**
- Modify: `docs/reviews/2026-08-10-safe-code-cleanup-audit.md`
- Read: `frontend/src/**/*`, `frontend/package.json`, `frontend/package-lock.json`, `pyproject.toml`

- [x] **Step 1: 建立前端页面与路由引用图**

Run: `rg -n 'createRouter|routes:|component:|import\(' frontend/src`

Expected: 所有页面候选都可关联到路由或被标为需要进一步确认的动态组件。


- [x] **Step 2: 检查依赖使用点**

Run: `rg -n "from ['\"](vue|vue-router|element-plus|echarts)['\"]|import .* from ['\"](vue|vue-router|element-plus|echarts)['\"]" frontend/src && rg -n 'vite|@vitejs/plugin-vue|typescript|vue-tsc' frontend/vite.config.* frontend/tsconfig*.json frontend/package.json`

Expected: 只把没有源码使用点、构建配置使用点和脚本使用点的依赖作为线索；锁文件存在不构成使用证据。

- [x] **Step 3: 记录前端与依赖结论**

每项明确是否需要前端构建验证；不修改 `package.json` 或锁文件。

### Task 4: 输出审核结论与实施建议

**Files:**
- Modify: `docs/reviews/2026-08-10-safe-code-cleanup-audit.md`
- Read: `docs/superpowers/specs/2026-08-10-safe-code-cleanup-audit-design.md`

- [x] **Step 1: 按风险排序汇总候选**

将“建议删除”按文件删除、入口配套清理、依赖精简分批；每一批限定为可独立回滚的一组文件。

- [x] **Step 2: 标记待确认与保留理由**

动态入口、外部任务调用、策略语义或测试不足的项进入“待确认”，不得纳入实施批次。

- [x] **Step 3: 给出验证矩阵**

对每个建议批次列出 `python -m pytest` 的精确测试路径、必要时的 `npm run build`、以及最终 `git diff --check`；数据库、部署和运行任务影响显式写为“无”。

- [x] **Step 4: 验证报告可审查性**

Run: `git diff --check && git status --short`

Expected: 仅新增审计报告与计划文档；不改业务代码、配置、数据库或部署文件。
