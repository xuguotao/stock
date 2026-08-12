<template>
  <section class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">任务调度</h1>
        <p class="section-subtitle">按数据源和数据类型定位异常；手动运行只提交持久化请求，由 Runner 消费。</p>
      </div>
      <el-button :loading="loading" @click="loadTasks">刷新</el-button>
    </div>

    <div class="summary-grid">
      <div class="summary-card danger"><span>待处置告警</span><strong>{{ alerts.length }}</strong></div>
      <div class="summary-card primary"><span>运行中 / 排队中</span><strong>{{ runningTasks.length }} / {{ queuedTasks.length }}</strong></div>
      <div class="summary-card"><span>活跃 Runner</span><strong>{{ runnerStatusLabel }}</strong></div>
      <div class="summary-card"><span>今日任务健康</span><strong>{{ todaySuccessCount }} / {{ todayFailedCount }}</strong></div>
    </div>

    <div class="panel">
      <div class="section-header no-top-margin">
        <div><h2 class="page-title">待处置告警</h2><p class="section-subtitle">失败、超时和需要人工确认的任务优先展示。</p></div>
      </div>
      <el-table :data="alerts" row-key="task_key" empty-text="当前没有待处置告警">
        <el-table-column label="任务" min-width="190"><template #default="{ row }"><strong>{{ row.label }}</strong><small class="mono-text block">{{ row.task_key }}</small></template></el-table-column>
        <el-table-column label="数据源 / 数据类型" min-width="190"><template #default="{ row }"><el-tag size="small" effect="plain">{{ row.source.name }}</el-tag><div class="tag-list"><el-tag v-for="type in row.data_types" :key="type" size="small" type="info">{{ type }}</el-tag></div></template></el-table-column>
        <el-table-column label="影响范围" min-width="180" show-overflow-tooltip><template #default="{ row }">{{ row.impact_scope || '-' }}</template></el-table-column>
        <el-table-column label="最近异常" min-width="240"><template #default="{ row }"><div>{{ row.last_finished_at ?? row.last_started_at ?? '-' }}</div><small>{{ row.last_error || row.progress_message || '等待诊断' }}</small></template></el-table-column>
        <el-table-column label="操作" width="190" fixed="right"><template #default="{ row }"><el-button size="small" @click="openDetail(row)">查看详情</el-button><el-button size="small" type="primary" plain :loading="changingTask === row.task_key" @click="confirmRunOnce(row)">运行一次</el-button></template></el-table-column>
      </el-table>
    </div>

    <div class="panel">
      <div class="section-header no-top-margin">
        <div><h2 class="page-title">任务清单</h2><p class="section-subtitle">可组合筛选数据源、多个数据类型、状态与关键词。</p></div>
      </div>
      <div class="toolbar filters">
        <el-select v-model="sourceFilter" clearable placeholder="数据源" style="width: 160px"><el-option v-for="source in sources" :key="source.key" :label="source.name" :value="source.key" /></el-select>
        <el-select v-model="dataTypeFilters" multiple collapse-tags clearable placeholder="数据类型" style="width: 250px"><el-option v-for="type in dataTypes" :key="type" :label="type" :value="type" /></el-select>
        <el-select v-model="runnerFilter" clearable placeholder="Runner" style="width: 190px"><el-option v-for="runner in runners" :key="runner" :label="runner" :value="runner" /></el-select>
        <el-select v-model="statusFilter" clearable placeholder="状态" style="width: 130px"><el-option v-for="status in statuses" :key="status" :label="status" :value="status" /></el-select>
        <el-input v-model="keyword" clearable placeholder="搜索任务、影响范围或 Runner" style="width: 260px" />
      </div>
      <el-table :data="filteredTasks" row-key="task_key" v-loading="loading" @row-click="openDetail">
        <el-table-column label="任务 / 分类" min-width="210"><template #default="{ row }"><strong>{{ row.label }}</strong><small class="block">{{ row.operation_kind }} · 主：{{ row.primary_data_type }}</small></template></el-table-column>
        <el-table-column label="数据源" min-width="120"><template #default="{ row }">{{ row.source.name }}</template></el-table-column>
        <el-table-column label="数据类型" min-width="180"><template #default="{ row }"><div class="tag-list"><el-tag v-for="type in row.data_types" :key="type" size="small" type="info">{{ type }}</el-tag></div></template></el-table-column>
        <el-table-column label="状态" width="110"><template #default="{ row }"><el-tag :type="statusTagType(row.status)" effect="plain">{{ row.status }}</el-tag></template></el-table-column>
        <el-table-column label="同步周期" min-width="130"><template #default="{ row }">{{ schedulePeriod(row) }}</template></el-table-column>
        <el-table-column label="最近 / 下次运行" min-width="200" sortable :sort-method="sortByRunTime"><template #default="{ row }"><div>{{ row.last_finished_at ?? row.last_started_at ?? '-' }}</div><small>下次：{{ row.next_run_at ?? '-' }}</small></template></el-table-column>
        <el-table-column label="Runner" min-width="160"><template #default="{ row }"><div>{{ row.runner_id ?? '-' }}</div><small>心跳：{{ row.heartbeat_at ?? '-' }}</small></template></el-table-column>
        <el-table-column label="操作" width="110" fixed="right"><template #default="{ row }"><el-button size="small" @click.stop="openDetail(row)">详情</el-button></template></el-table-column>
      </el-table>
    </div>

    <el-drawer v-model="drawerOpen" :title="selectedTask ? `${selectedTask.label} · 任务详情` : '任务详情'" size="620px">
      <template v-if="selectedTask">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="描述">{{ selectedTask.description }}</el-descriptions-item>
          <el-descriptions-item label="影响范围">{{ selectedTask.impact_scope || '-' }}</el-descriptions-item>
          <el-descriptions-item label="分类">{{ selectedTask.source.name }} / {{ selectedTask.data_types.join('、') }} / {{ selectedTask.operation_kind }}</el-descriptions-item>
          <el-descriptions-item label="Runner">{{ selectedTask.runner_id ?? '-' }}；心跳 {{ selectedTask.heartbeat_at ?? '-' }}</el-descriptions-item>
        </el-descriptions>
        <div class="drawer-section"><h3>调度配置</h3><div class="config-row"><span>启用</span><el-switch :model-value="selectedTask.enabled" :loading="changingTask === selectedTask.task_key" @change="saveEnabled" /></div><div class="config-row"><span>{{ selectedTask.schedule_kind === 'daily_time' ? '执行时间' : '间隔秒数' }}</span><el-time-picker v-if="selectedTask.schedule_kind === 'daily_time'" v-model="scheduleValue" format="HH:mm" value-format="HH:mm" @change="saveSchedule" /><el-input-number v-else v-model="scheduleInterval" :min="5" :max="86400" :step="5" @change="saveSchedule" /></div><el-button type="primary" plain :loading="changingTask === selectedTask.task_key" @click="confirmRunOnce(selectedTask)">手动运行一次</el-button></div>
        <div class="drawer-section"><h3>最近执行记录</h3><el-table :data="runs" v-loading="runsLoading" max-height="320" empty-text="暂无执行记录"><el-table-column prop="started_at" label="开始" min-width="150" /><el-table-column prop="status" label="状态" width="100"><template #default="{ row }"><el-tag :type="statusTagType(row.status)" size="small">{{ row.status }}</el-tag></template></el-table-column><el-table-column label="结果 / 错误" min-width="210"><template #default="{ row }">{{ row.error || resultText(row.result) }}</template></el-table-column></el-table></div>
      </template>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, type DataOpsTaskRun, type DataOpsTaskStatus } from '../api/client'

const tasks = ref<DataOpsTaskStatus[]>([])
const loading = ref(false)
const drawerOpen = ref(false)
const selectedTask = ref<DataOpsTaskStatus | null>(null)
const runs = ref<DataOpsTaskRun[]>([])
const runsLoading = ref(false)
const changingTask = ref<string | null>(null)
const sourceFilter = ref('')
const dataTypeFilters = ref<string[]>([])
const runnerFilter = ref('')
const statusFilter = ref('')
const keyword = ref('')
const scheduleValue = ref('')
const scheduleInterval = ref(60)
let taskRefreshTimer: number | null = null

const alerts = computed(() => tasks.value.filter((task) => ['failed', 'stale'].includes(task.status)))
const runningTasks = computed(() => tasks.value.filter((task) => task.status === 'running'))
const queuedTasks = computed(() => tasks.value.filter((task) => task.status === 'queued'))
const knownRunnerIds = computed(() => [...new Set(tasks.value.map((task) => task.runner_id).filter((runnerId): runnerId is string => Boolean(runnerId)))])
const onlineRunnerCount = computed(() => knownRunnerIds.value.filter((runnerId) => tasks.value.some((task) => task.runner_id === runnerId && isRunnerOnline(task.heartbeat_at))).length)
const runnerStatusLabel = computed(() => `${onlineRunnerCount.value} / ${knownRunnerIds.value.length}`)
const sources = computed(() => uniqueBy(tasks.value.map((task) => task.source), (source) => source.key))
const dataTypes = computed(() => [...new Set(tasks.value.flatMap((task) => task.data_types))].sort())
const runners = computed(() => [...new Set(tasks.value.map((task) => task.runner_id).filter((runner): runner is string => Boolean(runner)))].sort())
const statuses = computed(() => [...new Set(tasks.value.map((task) => task.status))].sort())
const filteredTasks = computed(() => tasks.value.filter((task) => {
  const haystack = [task.label, task.task_key, task.operation_kind, task.runner_id, task.impact_scope].filter(Boolean).join(' ').toLowerCase()
  return (!sourceFilter.value || task.source.key === sourceFilter.value)
    && (!dataTypeFilters.value.length || dataTypeFilters.value.every((type) => task.data_types.includes(type)))
    && (!runnerFilter.value || task.runner_id === runnerFilter.value)
    && (!statusFilter.value || task.status === statusFilter.value)
    && (!keyword.value || haystack.includes(keyword.value.toLowerCase()))
}))
const todaySuccessCount = computed(() => countToday('success'))
const todayFailedCount = computed(() => countToday('failed'))

function uniqueBy<T>(items: T[], key: (item: T) => string): T[] { return [...new Map(items.map((item) => [key(item), item])).values()] }
function countToday(status: string) { const today = new Date().toLocaleDateString('en-CA'); return tasks.value.filter((task) => task.status === status && (task.last_finished_at ?? '').startsWith(today)).length }
function resultText(result: Record<string, unknown> | null) { return result ? Object.entries(result).slice(0, 3).map(([key, value]) => `${key}: ${String(value)}`).join('，') : '-' }
function statusTagType(status: string) { if (status === 'success' || status === 'idle') return 'success'; if (status === 'failed' || status === 'stale') return 'danger'; if (status === 'running') return 'primary'; return 'info' }
function isRunnerOnline(heartbeatAt: string | null) { const timestamp = heartbeatAt ? Date.parse(heartbeatAt) : NaN; return !Number.isNaN(timestamp) && Date.now() - timestamp < 5 * 60 * 1000 }
function sortByRunTime(left: DataOpsTaskStatus, right: DataOpsTaskStatus) { return runTimeValue(left) - runTimeValue(right) }
function runTimeValue(task: DataOpsTaskStatus) { const value = task.last_finished_at ?? task.last_started_at ?? task.next_run_at; const timestamp = value ? Date.parse(value) : 0; return Number.isNaN(timestamp) ? 0 : timestamp }
function scheduleConfig(task: DataOpsTaskStatus) { return task.schedule_kind === 'daily_time' ? { ...task.schedule_config, time: scheduleValue.value } : { ...task.schedule_config, interval_seconds: scheduleInterval.value } }
function schedulePeriod(task: DataOpsTaskStatus) { if (task.schedule_kind === 'daily_time') return `每日 ${task.schedule_config.time ?? '-'}`; if (task.schedule_kind === 'manual') return '仅手动'; const seconds = Number(task.schedule_config.interval_seconds ?? 60); return task.schedule_kind === 'market_interval' ? `交易时段每 ${seconds} 秒` : `每 ${seconds} 秒` }
function manualOverrideFor(task: DataOpsTaskStatus) { return task.task_key === 'mootdx_daily_kline_reconcile' ? { trade_date: new Date().toLocaleDateString('en-CA') } : {} }

const activeRefreshTaskKeys = computed(() => [...new Set([
  ...tasks.value.filter((task) => ['running', 'queued'].includes(task.status)).map((task) => task.task_key),
  ...(drawerOpen.value && selectedTask.value ? [selectedTask.value.task_key] : []),
])])

function mergeTask(incoming: DataOpsTaskStatus) {
  const current = tasks.value.find((task) => task.task_key === incoming.task_key)
  if (current) {
    Object.assign(current, incoming)
    if (selectedTask.value?.task_key === incoming.task_key) selectedTask.value = current
    return
  }
  tasks.value.push(incoming)
  if (selectedTask.value?.task_key === incoming.task_key) selectedTask.value = incoming
}

function mergeTasks(incoming: DataOpsTaskStatus[]) { incoming.forEach(mergeTask) }

async function loadTasks() { if (loading.value) return; loading.value = true; try { const response = await api.getDataOpsTasks(); mergeTasks(response.items) } catch (error) { ElMessage.error(error instanceof Error ? error.message : '加载任务调度失败') } finally { loading.value = false } }
async function refreshActiveTasks() { await Promise.all(activeRefreshTaskKeys.value.map(async (taskKey) => { try { mergeTask((await api.getDataOpsTask(taskKey)).item) } catch { /* Background polling must not interrupt the operator. */ } })) }
async function openDetail(task: DataOpsTaskStatus) { const taskKey = task.task_key; selectedTask.value = task; scheduleValue.value = typeof task.schedule_config.time === 'string' ? task.schedule_config.time : '15:10'; scheduleInterval.value = Number(task.schedule_config.interval_seconds ?? 60); drawerOpen.value = true; runs.value = []; runsLoading.value = true; try { const response = await api.getDataOpsTaskRuns(taskKey); if (selectedTask.value?.task_key === taskKey) runs.value = response.items } catch (error) { if (selectedTask.value?.task_key === taskKey) { runs.value = []; ElMessage.error(error instanceof Error ? error.message : '加载运行记录失败') } } finally { if (selectedTask.value?.task_key === taskKey) runsLoading.value = false } }
async function refreshSelectedTask(response: { item: DataOpsTaskStatus }) { mergeTask(response.item) }
async function saveEnabled(enabled: boolean) { if (!selectedTask.value) return; changingTask.value = selectedTask.value.task_key; try { await refreshSelectedTask(await api.updateDataOpsTaskConfig(selectedTask.value.task_key, { enabled, schedule_kind: selectedTask.value.schedule_kind, schedule_config: selectedTask.value.schedule_config, max_runtime_seconds: selectedTask.value.max_runtime_seconds, stale_after_seconds: selectedTask.value.stale_after_seconds })); ElMessage.success(enabled ? '任务已启用' : '任务已停用') } catch (error) { ElMessage.error(error instanceof Error ? error.message : '更新任务失败') } finally { changingTask.value = null } }
async function saveSchedule() { if (!selectedTask.value) return; changingTask.value = selectedTask.value.task_key; try { await refreshSelectedTask(await api.updateDataOpsTaskConfig(selectedTask.value.task_key, { enabled: selectedTask.value.enabled, schedule_kind: selectedTask.value.schedule_kind, schedule_config: scheduleConfig(selectedTask.value), max_runtime_seconds: selectedTask.value.max_runtime_seconds, stale_after_seconds: selectedTask.value.stale_after_seconds })); ElMessage.success('调度配置已保存') } catch (error) { ElMessage.error(error instanceof Error ? error.message : '保存调度配置失败') } finally { changingTask.value = null } }
async function confirmRunOnce(task: DataOpsTaskStatus) { try { await ElMessageBox.confirm(`将为“${task.label}”创建一次持久化运行请求，Web 不直接执行任务。`, '确认手动运行', { type: 'warning', confirmButtonText: '提交请求', cancelButtonText: '取消' }) } catch { return }; changingTask.value = task.task_key; try { await api.runDataOpsTaskOnce(task.task_key, manualOverrideFor(task)); ElMessage.success('已提交 Runner 手动运行请求'); await loadTasks(); if (selectedTask.value?.task_key === task.task_key) await openDetail(tasks.value.find((item) => item.task_key === task.task_key) ?? task) } catch (error) { ElMessage.error(error instanceof Error ? error.message : '提交任务失败') } finally { changingTask.value = null } }

onMounted(() => { void loadTasks(); taskRefreshTimer = window.setInterval(refreshActiveTasks, 5000) })
onBeforeUnmount(() => { if (taskRefreshTimer !== null) window.clearInterval(taskRefreshTimer) })
</script>

<style scoped>
.summary-grid { display: grid; gap: 12px; grid-template-columns: repeat(4, minmax(0, 1fr)); margin-bottom: 16px; }
.summary-card { background: var(--el-bg-color); border: 1px solid var(--el-border-color); border-radius: 8px; display: grid; gap: 8px; padding: 16px; }
.summary-card span, small { color: var(--el-text-color-secondary); font-size: 12px; }.summary-card strong { color: var(--el-text-color-primary); font-size: 24px; }.summary-card.danger strong { color: var(--el-color-danger); }.summary-card.primary strong { color: var(--el-color-primary); }.summary-card .summary-time { font-size: 16px; }
.filters { flex-wrap: wrap; margin-bottom: 14px; }.tag-list { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }.block { display: block; margin-top: 4px; }.mono-text { font-family: var(--el-font-family-mono); }.drawer-section { margin-top: 22px; }.drawer-section h3 { font-size: 15px; margin: 0 0 12px; }.config-row { align-items: center; display: flex; justify-content: space-between; margin: 12px 0; }
@media (max-width: 900px) { .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 560px) { .summary-grid { grid-template-columns: 1fr; } }
</style>
