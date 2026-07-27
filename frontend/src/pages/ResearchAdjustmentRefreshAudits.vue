<template>
  <section class="page-shell">
    <div class="page-header">
      <div><h1 class="page-title">研究复权刷新审计</h1><p class="page-subtitle">只读查看研究复权刷新决策、上游状态和关联发布版本。</p></div>
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="filter-bar">
      <el-button v-for="option in decisions" :key="option.value" :type="decision === option.value ? 'primary' : 'default'" plain @click="selectDecision(option.value)">{{ option.label }}</el-button>
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" class="load-error" />
    <el-table :data="items" v-loading="loading" height="calc(100vh - 230px)" empty-text="尚无研究复权刷新审计记录" @row-click="openAudit">
      <el-table-column label="尝试时间" min-width="170"><template #default="{ row }">{{ formatTime(row.attempted_at) }}</template></el-table-column>
      <el-table-column label="决策" width="105"><template #default="{ row }"><el-tag :type="decisionType(row.decision)" effect="plain">{{ decisionLabel(row.decision) }}</el-tag></template></el-table-column>
      <el-table-column label="阻断原因" min-width="240" show-overflow-tooltip><template #default="{ row }">{{ row.block_reason || '—' }}</template></el-table-column>
      <el-table-column label="上游状态" min-width="190" show-overflow-tooltip><template #default="{ row }">{{ jsonText(row.upstream_status) }}</template></el-table-column>
      <el-table-column prop="published_run_id" label="发布 run_id" min-width="185" show-overflow-tooltip><template #default="{ row }">{{ row.published_run_id || '—' }}</template></el-table-column>
    </el-table>

    <el-drawer v-model="drawer" :title="detail ? `刷新审计 · ${detail.refresh_id}` : '刷新审计'" size="min(760px, 92%)" @close="resetDetail">
      <div v-loading="detailLoading" class="drawer-content">
        <template v-if="detail">
          <div class="summary"><el-tag :type="decisionType(detail.decision)" effect="plain">{{ decisionLabel(detail.decision) }}</el-tag><span>尝试时间：{{ formatTime(detail.attempted_at) }}</span><span>发布 run_id：{{ detail.published_run_id || '—' }}</span></div>
          <section class="detail-section"><h2>阻断原因</h2><p>{{ detail.block_reason || '—' }}</p></section>
          <section class="detail-section"><h2>上游状态</h2><pre>{{ prettyJson(detail.upstream_status, detail.upstream_status_json) }}</pre></section>
          <section class="detail-section"><h2>构建详情</h2><pre>{{ prettyJson(detail.details, detail.details_json) }}</pre></section>
          <section v-if="detail.published_run" class="detail-section"><h2>关联发布版本</h2><dl><dt>run_id</dt><dd>{{ detail.published_run.run_id }}</dd><dt>公式版本</dt><dd>{{ detail.published_run.formula_version || '—' }}</dd><dt>发布状态</dt><dd>{{ detail.published_run.status || '—' }}</dd><dt>发布时间</dt><dd>{{ formatTime(detail.published_run.published_at) }}</dd><dt>输入序号</dt><dd>{{ detail.published_run.input_ingest_seq ?? '—' }}</dd></dl></section>
        </template>
      </div>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, type ResearchAdjustmentRefreshAudit, type ResearchAdjustmentRefreshAuditDetail, type ResearchAdjustmentRefreshDecision } from '../api/client'

const decisions: Array<{ value: ResearchAdjustmentRefreshDecision | ''; label: string }> = [
  { value: '', label: '全部' }, { value: 'published', label: '已发布' }, { value: 'noop', label: '无变化' }, { value: 'blocked', label: '已阻断' }, { value: 'failed', label: '失败' }
]
const items = ref<ResearchAdjustmentRefreshAudit[]>([])
const loading = ref(false)
const loadError = ref('')
const decision = ref<ResearchAdjustmentRefreshDecision | ''>('')
const drawer = ref(false)
const detailLoading = ref(false)
const detail = ref<ResearchAdjustmentRefreshAuditDetail | null>(null)
let detailRequestToken = 0

function formatTime(value: string | null) { if (!value) return '—'; const parsed = new Date(value); return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('zh-CN', { hour12: false }) }
function decisionLabel(value: string) { return ({ published: '已发布', noop: '无变化', blocked: '已阻断', failed: '失败' } as Record<string, string>)[value] ?? value }
function decisionType(value: string) { return value === 'published' ? 'success' : value === 'noop' ? 'info' : 'danger' }
function jsonText(value: Record<string, unknown>) { return Object.entries(value).map(([key, status]) => `${key}: ${String(status)}`).join('；') || '—' }
function prettyJson(value: Record<string, unknown>, raw: string) { return Object.keys(value).length ? JSON.stringify(value, null, 2) : (raw || '{}') }
async function load() { loading.value = true; loadError.value = ''; try { items.value = (await api.getResearchAdjustmentRefreshAudits({ limit: 30, decision: decision.value || undefined })).items } catch (error) { loadError.value = error instanceof Error ? error.message : '加载研究复权刷新审计失败'; ElMessage.error(loadError.value) } finally { loading.value = false } }
function selectDecision(value: ResearchAdjustmentRefreshDecision | '') { decision.value = value; void load() }
function resetDetail() { detailRequestToken += 1; detail.value = null; detailLoading.value = false }
async function openAudit(row: ResearchAdjustmentRefreshAudit) { const requestToken = ++detailRequestToken; drawer.value = true; detailLoading.value = true; detail.value = null; try { const response = await api.getResearchAdjustmentRefreshAudit(row.refresh_id); if (requestToken === detailRequestToken) detail.value = response.item } catch (error) { if (requestToken === detailRequestToken) { ElMessage.error(error instanceof Error ? error.message : '加载刷新审计详情失败'); drawer.value = false } } finally { if (requestToken === detailRequestToken) detailLoading.value = false } }
onMounted(load)
</script>

<style scoped>
.page-header,.filter-bar,.summary { display:flex; align-items:center; gap:12px; }.page-header { justify-content:space-between; margin-bottom:18px; }.page-title { margin:0; font-size:22px; }.page-subtitle { margin:6px 0 0; color:#667085; font-size:13px; }.filter-bar { flex-wrap:wrap; margin-bottom:16px; padding:12px; border:1px solid #d9dee7; background:#fff; }.load-error { margin-bottom:16px; }.drawer-content { min-height:200px; }.summary { flex-wrap:wrap; color:#667085; font-size:13px; }.detail-section { margin-top:20px; }.detail-section h2 { margin:0 0 8px; font-size:15px; }.detail-section p { margin:0; overflow-wrap:anywhere; }.detail-section pre { margin:0; padding:12px; overflow:auto; background:#f8fafc; border:1px solid #e4e7ed; white-space:pre-wrap; word-break:break-word; }.detail-section dl { display:grid; grid-template-columns:110px 1fr; gap:8px 12px; margin:0; }.detail-section dt { color:#667085; }.detail-section dd { margin:0; overflow-wrap:anywhere; }
</style>
