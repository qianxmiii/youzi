<script setup lang="ts">
import { computed, h, onMounted, ref, watch } from 'vue'
import { Copy } from 'lucide-vue-next'
import { NAlert, NButton, NDataTable, NDatePicker, NFormItem, NInput, NModal, NSelect, NTag, useMessage, type DataTableColumns } from 'naive-ui'
import { api } from '@/api/client'
import { runExceptionFollowup } from '@/api/scheduledTasks'
import { useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import { downloadBlob } from '@/utils/downloadBlob'

const props = defineProps<{
  country: string | null
  countryLabel: (code: string | null) => string
  syncingRoutes: boolean
  customer: string | null
  channels: string[]
}>()
const exporting = ref(false)

type FollowupStatus = 'processing' | 'needs_action' | 'waiting_customer'
interface Row {
  country_code: string | null; channel_code: string | null; channel_name_zh: string | null
  id: string; shipment_no: string; customer: string; exception_name_zh: string
  exception_opened_time: string; daysOpen: number; nextFollowup: string | null; followupDue: boolean
  transportDays: number | null; trackingDays: number | null
  followupStatus: FollowupStatus; waitingFor: string
}
const endpoint = '/api/v1/shipment-sla-alerts/manual-exceptions'
const statusLabels: Record<FollowupStatus, string> = {
  processing: '处理中', needs_action: '待我处理', waiting_customer: '待客户回复',
}
const statusOptions = Object.entries(statusLabels).map(([value, label]) => ({ value, label }))
const emit = defineEmits<{
  open: [shipmentId: string]
  copy: [numbers: string[]]
  loaded: [count: number]
  'sync-routes': [numbers: string[]]
}>()
const message = useMessage()
const items = ref<Row[]>([])
const loading = ref(false)
const scanning = ref(false)
const busy = computed(() => loading.value || scanning.value)
const search = ref('')
const checked = ref<string[]>([])
const failed = ref<string[]>([])
const progress = ref({ done: 0, total: 0 })
const scope = ref('due')
const editing = ref<Row[]>([])
const form = ref<{ status: FollowupStatus; waitingFor: string; nextFollowup: string | null }>({
  status: 'waiting_customer', waitingFor: '', nextFollowup: null,
})
const saving = ref(false)
const matching = computed(() => items.value.filter(row =>
  (!props.country || row.country_code?.trim().toUpperCase() === props.country.toUpperCase()) &&
  (!props.customer || row.customer?.trim().toLowerCase() === props.customer.toLowerCase()) &&
  (!props.channels.length || props.channels.includes(row.channel_code || '')),
))
const dueCount = computed(() => matching.value.filter(row => row.followupDue).length)
const waitingCount = computed(() => matching.value.filter(row => row.followupStatus === 'waiting_customer').length)
const filtered = computed(() => matching.value.filter(row => {
  if (scope.value === 'due' && !row.followupDue) return false
  if (scope.value === 'waiting' && row.followupStatus !== 'waiting_customer') return false
  return `${row.shipment_no} ${row.customer || ''} ${row.exception_name_zh} ${row.waitingFor || ''}`
    .toLowerCase().includes(search.value.trim().toLowerCase())
}))
const selected = computed(() => {
  const ids = new Set(checked.value)
  return filtered.value.filter(row => ids.has(row.id))
})
const selectedWaiting = computed(() => selected.value.filter(row => row.followupStatus === 'waiting_customer').length)
watch([search, scope, () => props.country, () => props.customer, () => props.channels], () => { checked.value = [] })

async function exportManual() {
  exporting.value = true
  try {
    const file = await api<Blob, 'blob'>(endpoint + '/export', {
      method: 'POST', body: filtered.value.map(row => row.id), responseType: 'blob', timeout: 120000,
    })
    downloadBlob(file, '异常跟踪_人工异常.xlsx')
  } catch (e) { message.error(e instanceof Error ? e.message : '导出失败') }
  finally { exporting.value = false }
}

let loadRevision = 0
async function load() {
  const revision = ++loadRevision
  loading.value = true
  try {
    const result = await api<{ items: Row[] }>(endpoint)
    if (revision !== loadRevision) return
    items.value = result.items
    emit('loaded', items.value.length)
    const visible = new Set(filtered.value.map(row => row.id))
    checked.value = checked.value.filter(id => visible.has(id))
  } catch (e) {
    if (revision === loadRevision) message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (revision === loadRevision) loading.value = false
  }
}

async function scanFollowups() {
  if (busy.value || saving.value) return
  scanning.value = true
  try {
    const result = await runExceptionFollowup()
    if (result.skipped) message.info(result.reason || '跟进扫描已跳过')
    else message.success(`已扫描 ${result.scanned} 票人工异常，新增 ${result.created} 条跟进待办`)
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '跟进扫描失败')
  } finally {
    scanning.value = false
  }
}

function edit(rows: Row[]) {
  editing.value = [...rows]
  const single = rows.length === 1 ? rows[0] : undefined
  form.value = {
    status: single?.followupStatus === 'needs_action' ? 'needs_action' : 'waiting_customer',
    waitingFor: single?.waitingFor || '',
    nextFollowup: single?.followupStatus === 'waiting_customer' ? single.nextFollowup : null,
  }
}

async function submit(rows: Row[], action: 'plan' | 'follow') {
  if (saving.value || busy.value || !rows.length) return
  const targets = [...rows]
  const plan = { ...form.value }
  const completed = new Set<string>()
  failed.value = []
  saving.value = true
  progress.value = { done: 0, total: targets.length }
  try {
    for (const row of targets) {
      const url = `${endpoint}/${encodeURIComponent(row.id)}/follow-up`
      try {
        if (action === 'plan') {
          const waitingFor = targets.length > 1 && !plan.waitingFor.trim() ? row.waitingFor : plan.waitingFor
          await api(url, { method: 'PUT', body: { ...plan, waitingFor }, retry: 0 })
        } else {
          await api(url, { method: 'POST', retry: 0 })
        }
        completed.add(row.id)
      } catch (error) {
        const detail = (error as { data?: { detail?: unknown } })?.data?.detail
        failed.value.push(`${row.shipment_no}（${typeof detail === 'string' ? detail : '请刷新核对结果'}）`)
      }
      progress.value.done++
    }
    checked.value = checked.value.filter(id => !completed.has(id))
    if (failed.value.length) {
      message.warning(`成功 ${completed.size} 票，${failed.value.length} 票需核对`)
    } else if (targets.length > 1) {
      message.success(`已${action === 'plan' ? '设置' : '记录'} ${completed.size} 票跟进`)
    } else if (action === 'plan') {
      message.success('跟进安排已保存')
    } else {
      message.success(targets[0]?.followupStatus === 'waiting_customer' ? '已记录催办，3 个自然日后跟进' : '已记录跟进，7 个自然日后跟进')
    }
    if (action === 'plan') editing.value = []
    await load()
  } finally {
    saving.value = false
  }
}

const columns: DataTableColumns<Row> = [
  { type: 'selection', fixed: 'left', width: 40, disabled: () => saving.value || busy.value },
  { title: '运单号', key: 'shipment_no', width: 190, render: row => h('div', { class: 'flex items-center gap-2' }, [
    h(NButton, { text: true, type: 'primary', onClick: () => emit('open', row.id) }, () => row.shipment_no),
    h(NButton, { text: true, title: '复制单号', 'aria-label': '复制单号', onClick: () => emit('copy', [row.shipment_no]) }, () => h(Copy, { size: 14 })),
  ]) },
  { title: '国家', key: 'country_code', width: 92, ellipsis: { tooltip: true }, render: row => props.countryLabel(row.country_code) },
  { title: '客户', key: 'customer' },
  { title: '渠道', key: 'channel_code', width: 145, ellipsis: { tooltip: true },
    render: row => row.channel_name_zh || row.channel_code || '—' },
  { title: '人工异常', key: 'exception_name_zh' },
  { title: '异常开始时间', key: 'exception_opened_time' },
  { title: '已持续', key: 'daysOpen', render: row => `${row.daysOpen} 天` },
  { title: '运输天数', key: 'transportDays', render: row => row.transportDays == null ? '—' : `${row.transportDays} 天` },
  { title: '内部轨迹未更新', key: 'trackingDays', render: row => row.trackingDays == null ? '无内部轨迹' : `${row.trackingDays} 天` },
  { title: '下次跟进', key: 'nextFollowup', width: 105, render: row => row.nextFollowup || '—' },
  { title: '跟进状态', key: 'followupStatus', width: 185, render: row => h('div', [
    h(NTag, { size: 'small', type: row.followupDue ? 'warning' : row.followupStatus === 'waiting_customer' ? 'info' : 'default', bordered: false },
      () => statusLabels[row.followupStatus] || '处理中'),
    row.waitingFor ? h('div', { class: 'mt-1 truncate text-xs text-secondary', title: row.waitingFor }, row.waitingFor) : null,
  ]) },
  { title: '操作', key: 'actions', width: 194, render: row => h('div', { class: 'flex gap-2' }, [
    h(NButton, { size: 'small', onClick: () => edit([row]), disabled: saving.value || busy.value }, () => '设置跟进'),
    h(NButton, { size: 'small', disabled: saving.value || busy.value, onClick: () => submit([row], 'follow') },
      () => row.followupStatus === 'waiting_customer' ? '已催客户' : '已跟进'),
  ]) },
]
onMounted(load)
useWorkspaceRefresh(() => {
  // 批量跟进和扫描会在结束时统一刷新，避免逐票重读列表。
  if (!saving.value && !scanning.value) void load()
})
const scopes = computed(() => [
  { key: 'due', label: '今日需跟进', count: dueCount.value },
  { key: 'waiting', label: '待客户回复', count: waitingCount.value },
  { key: 'all', label: '全部', count: matching.value.length },
])
defineExpose({
  scope, scopes, search, count: computed(() => filtered.value.length),
  loading, scanning, saving, busy, exporting, load, exportManual, scanFollowups,
})
</script>

<template>
  <div class="space-y-2">
    <NAlert v-if="failed.length && !saving" type="warning" closable @close="failed = []">
      <div class="max-h-28 overflow-auto break-words">需核对 {{ failed.length }} 票 · {{ failed.join('、') }}</div>
    </NAlert>
    <div v-if="selected.length || (saving && progress.total > 1)"
      class="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm">
      <span v-if="saving">正在处理 {{ progress.done }} / {{ progress.total }} 票</span>
      <template v-else>
        <strong>已选 {{ selected.length }} 票</strong>
        <NButton size="small" :disabled="busy" @click="emit('copy', selected.map(row => row.shipment_no))">复制单号</NButton>
        <NButton size="small" :loading="syncingRoutes" :disabled="busy"
          title="仅更新选中运单的内部路由和明细状态，最多 200 票" @click="emit('sync-routes', selected.map(row => row.shipment_no))">
          更新内部路由
        </NButton>
        <NButton size="small" :disabled="busy || syncingRoutes" @click="edit(selected)">批量设置跟进</NButton>
        <NButton size="small" type="primary" :disabled="busy || syncingRoutes" @click="submit(selected, 'follow')">
          {{ selectedWaiting === selected.length ? '批量已催客户' : '批量已跟进' }}
        </NButton>
        <span class="text-xs text-secondary">
          <template v-if="selectedWaiting">待客户回复 {{ selectedWaiting }} 票 · 3 天后跟进</template>
          <template v-if="selectedWaiting && selectedWaiting < selected.length">，</template>
          <template v-if="selectedWaiting < selected.length">常规跟进 {{ selected.length - selectedWaiting }} 票 · 7 天后跟进</template>
        </span>
        <NButton class="ml-auto" size="small" text @click="checked = []">取消选择</NButton>
      </template>
    </div>
    <NDataTable v-model:checked-row-keys="checked" :columns="columns" :data="filtered" :loading="busy" :row-key="row => row.id" :pagination="{ pageSize: 30 }" :scroll-x="1495">
      <template #empty>
        <div class="flex flex-col items-center gap-2 text-sm text-[var(--color-muted)]">
          {{ scope === 'due' && !search ? '今天没有到期的跟进' : '没有符合条件的异常' }}
          <NButton v-if="scope !== 'all' && !search && matching.length" text type="primary" size="small"
            @click="scope = 'all'">查看全部 {{ matching.length }} 票</NButton>
        </div>
      </template>
    </NDataTable>
    <NModal :show="editing.length > 0" preset="card"
      :title="editing.length > 1 ? `批量设置跟进 · ${editing.length} 票` : `设置跟进 · ${editing[0]?.shipment_no || ''}`"
      style="width: min(460px, 92vw)" :mask-closable="!saving" :closable="!saving"
      @update:show="show => { if (!show && !saving) editing = [] }">
      <NFormItem label="跟进状态"><NSelect v-model:value="form.status" :options="statusOptions" /></NFormItem>
      <template v-if="form.status === 'waiting_customer'">
        <NFormItem label="等待客户提供什么">
          <NInput v-model:value="form.waitingFor" :placeholder="editing.length > 1 ? '留空保留各票原有内容' : '例如 SKU 清单或出货计划'" maxlength="500" />
        </NFormItem>
        <NFormItem label="下次跟进日">
          <NDatePicker v-model:formatted-value="form.nextFollowup" class="w-full" type="date"
            value-format="yyyy-MM-dd" placeholder="留空默认 3 个自然日后" clearable />
        </NFormItem>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2">
          <NButton :disabled="saving" @click="editing = []">取消</NButton>
          <NButton type="primary" :loading="saving" @click="submit(editing, 'plan')">
            {{ saving ? `处理中 ${progress.done}/${progress.total}` : '保存' }}
          </NButton>
        </div>
      </template>
    </NModal>
  </div>
</template>
