<script setup lang="ts">
import ReferenceShipments from '@/components/common/ReferenceShipments.vue'
import { useCodeTableTools, statusOptions, actionButton, codeRowProps, updatedDate, useReferences, deletePrompt } from '@/composables/useCodeTableTools'
import { Download, Plus, Search, Upload } from 'lucide-vue-next'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import {
  NButton,
  NDataTable,
  NInput,
  NSelect,
  NPagination,
  NPopconfirm,
  NSpace,
  NTag,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { computed, h, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import { trackTask } from '@/composables/useRunningTasks'
import { useRoute, useRouter } from 'vue-router'
import {
  codeTableTemplateUrl,
  createCodeTableRow,
  deleteCodeTableRow,
  importCodeTableExcel,
  listCodeTableRows,
  listCodeTableTypes,
  updateCodeTableRow,
} from '@/api/codeTables'
import CodeTableFormModal from '@/components/admin/CodeTableFormModal.vue'
import ChannelsView from '@/views/channels/ChannelsView.vue'
import { shipmentExceptionPhaseLabel } from '@/constants/shipmentExceptionPhase'
import type { CodeTableMeta, CodeTablePayload, CodeTableRow } from '@/types/codeTable'

const CHANNEL_CODES_TABLE = 'channel_codes'

const message = useMessage()
const route = useRoute()
const router = useRouter()
const tables = ref<CodeTableMeta[]>([])
const tableOrder = ['channel_codes', 'carrier_codes', 'shipment_route_status_codes', 'shipment_status_codes', 'shipment_exception_codes', 'commerce_mark_codes', 'expense_type_codes', 'country_codes', 'port_codes','amz_update_port_rules']
const orderedTables = computed(() => tables.value.filter(t => t.table !== 'address_codes').sort((a,b) => {
  const rank = (name: string) => { const index=tableOrder.indexOf(name); return index<0 ? tableOrder.length : index }
  return rank(a.table)-rank(b.table)
}))
const activeTable = ref('')
const loading = ref(false)
const importing = ref(false)
const isExpenseTable = computed(() => activeTable.value === 'expense_type_codes')
const lastSyncTime = ref<string | null>(null)
const syncingExpenses = ref(false)
async function syncExpenses() {
  if (syncingExpenses.value) return
  syncingExpenses.value = true
  try {
    const result = await trackTask('同步费用类型', taskId =>
      api<{ count: number }>('/api/v1/admin/code-tables/expense_type_codes/sync', {
        method: 'POST', headers: { 'X-Youzi-Task-Id': taskId }, timeout: 60000, retry: 0,
      }),
    )
    message.success(`已同步 ${result.count} 个费用类型`)
    if (isExpenseTable.value) await loadRows()
  } catch (error) {
    message.error((error as {data?: {detail?: string}})?.data?.detail || '费用类型同步失败，请检查配置和网络')
  } finally {
    syncingExpenses.value = false
  }
}

const syncingMarks = ref(false)
async function syncMarks() {
  if (syncingMarks.value) return
  syncingMarks.value=true
  try {
    const result=await trackTask('同步标识',taskId => api<{created:number;updated:number;unchanged:number}>('/api/v1/commerce-marks/sync',{method:'POST',headers:{'X-Youzi-Task-Id':taskId},timeout:60000,retry:0}))
    message.success(`标识同步完成：新增 ${result.created}，更新 ${result.updated}，未变化 ${result.unchanged}`)
    if (activeTable.value === 'commerce_mark_codes') { page.value=1; await loadRows() }
  } catch(error) { message.error((error as {data?:{detail?:string}})?.data?.detail || '同步标识失败，请检查配置和网络') }
  finally { syncingMarks.value=false }
}
const items = ref<CodeTableRow[]>([])
const total = ref(0)
const { selection, referenceColumn } = useReferences(() => activeTable.value)
const { renderSwitch, copyCell, statusFilter } = useCodeTableTools(() => activeTable.value, loadRows)
const search = ref('')
const page = ref(1)
const pageSize = ref(50)

const modalShow = ref(false)
const modalMode = ref<'create' | 'edit'>('create')
const editingRow = ref<CodeTableRow | null>(null)
const fileInputRef = ref<HTMLInputElement | null>(null)

const activeMeta = computed(() => tables.value.find((t) => t.table === activeTable.value))
const carrierTableMasked = computed(() => activeTable.value === 'carrier_codes' && !carrierVisible.value)
const isChannelTable = computed(() => activeTable.value === CHANNEL_CODES_TABLE)
const hasMarkFields = computed(() => activeMeta.value?.hasMarkFields ?? false)
const hasPortType = computed(() => activeMeta.value?.hasPortType ?? false)
const hasChannelFields = computed(() => activeMeta.value?.hasChannelFields ?? false)
const hasCarrierFields = computed(() => activeMeta.value?.hasCarrierFields ?? false)
const hasRouteStatusFields = computed(() => activeMeta.value?.hasRouteStatusFields ?? false)
const hasExceptionPhaseFields = computed(
  () => activeMeta.value?.hasExceptionPhaseFields ?? false,
)
const hasAmzPortRuleFields = computed(() => activeMeta.value?.hasAmzPortRuleFields ?? false)

const searchHint = computed(() => {
  if (hasCarrierFields.value) return '搜索编码、名称、承运商 ID'
  if (isExpenseTable.value) return '搜索费用类型 ID、名称、备注'
  if (hasMarkFields.value) return '搜索标识 ID、名称'
  if (hasRouteStatusFields.value) return '搜索编码、名称、DPS 状态'
  if (hasPortType.value) return '搜索编码、名称、港口类型'
  if (hasAmzPortRuleFields.value) return '搜索编码、名称、国家、港口、匹配词'
  return '搜索编码、名称'
})

// KeepAlive 中的码表仅响应自己的路由，避免切换其他页面时重置选择。
watch([() => route.name, () => route.query.table, orderedTables], ([name, query, options]) => {
  if (name !== 'admin' || !options.length) return
  const last = sessionStorage.getItem('youzi.codeTable')
  activeTable.value = options.find(t => t.table === (query ?? last))?.table ?? options[0].table
  sessionStorage.setItem('youzi.codeTable', activeTable.value)
  if (query !== activeTable.value) syncTableQuery(activeTable.value)
})

let rowsRevision = 0
async function loadRows() {
  const revision = ++rowsRevision
  if (!activeTable.value || isChannelTable.value) return
  loading.value = true
  try {
    const res = await listCodeTableRows(activeTable.value, {
      includeReferences: hasCarrierFields.value,
      activeOnly: statusFilter.value === null ? undefined : Boolean(statusFilter.value),
      search: search.value.trim() || undefined,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    if (revision !== rowsRevision) return
    if (page.value > 1 && !res.items.length) {
      page.value = Math.max(1, Math.ceil(res.total / pageSize.value))
      return
    }
    lastSyncTime.value = res.lastSyncTime ?? null
    items.value = res.items
    total.value = res.total
  } catch (e) {
    if (revision !== rowsRevision) return
    message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (revision === rowsRevision) loading.value = false
  }
}

function syncTableQuery(table: string) {
  const current = typeof route.query.table === 'string' ? route.query.table : ''
  if (current === table) return
  void router.replace({
    path: route.path,
    query: { ...route.query, table },
  })
}

watch(activeTable, () => {
  rowsRevision++
  loading.value = false
  items.value = []
  total.value = 0
  modalShow.value = false
  page.value = 1
  statusFilter.value = null
  search.value = ''
}, { flush: 'sync' })

watch([search, statusFilter], () => { page.value = 1 }, { flush: 'sync' })
watch([activeTable, page, pageSize, search, statusFilter], ([table, , , term], [previous, , , oldTerm], onCleanup) => {
  if (isChannelTable.value) return
  if (table === previous && term !== oldTerm) {
    rowsRevision++
    const timer = setTimeout(loadRows, 300)
    onCleanup(() => clearTimeout(timer))
  } else {
    void loadRows()
  }
})

onMounted(async () => {
  tables.value = (await listCodeTableTypes()).tables
})

function openCreate() {
  modalMode.value = 'create'
  editingRow.value = null
  modalShow.value = true
}

function openEdit(row: CodeTableRow) {
  modalMode.value = 'edit'
  editingRow.value = row
  modalShow.value = true
}

async function handleFormSubmit(payload: CodeTablePayload) {
  try {
    if (modalMode.value === 'create') {
      await createCodeTableRow(activeTable.value, payload)
      message.success('已新增')
    } else if (editingRow.value) {
      const { code: _c, ...body } = payload
      await updateCodeTableRow(activeTable.value, editingRow.value.code, body)
      message.success('已更新')
    }
    modalShow.value = false
    await loadRows()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '保存失败')
  }
}

async function handleDelete(row: CodeTableRow) {
  try {
    await deleteCodeTableRow(activeTable.value, row.code)
    message.success('已删除')
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await loadRows()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '删除失败')
  }
}

function triggerImport() {
  fileInputRef.value?.click()
}

async function onFileSelected(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !activeTable.value || isChannelTable.value) return
  importing.value = true
  try {
    const res = await importCodeTableExcel(activeTable.value, file)
    message.success(`导入完成：新增 ${res.created}，更新 ${res.updated}，失败 ${res.failed}`)
    if (res.errors.length) console.warn('code table import errors', res.errors)
    page.value = 1
    await loadRows()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导入失败')
  } finally {
    importing.value = false
  }
}

function downloadTemplate() {
  if (!activeTable.value || isChannelTable.value) return
  window.open(codeTableTemplateUrl(activeTable.value), '_blank')
}

const columns = computed<DataTableColumns<CodeTableRow>>(() => {
  const cols: DataTableColumns<CodeTableRow> = [
    {
      title: isExpenseTable.value ? '费用类型 ID' : hasMarkFields.value ? '标识 ID' : '编码',
      key: 'code',
      width: isExpenseTable.value ? 190 : 140,
      fixed: 'left',
      render: (row) =>
        copyCell(row.code),
    },
    { title: hasMarkFields.value ? '标识名称' : '中文名', key: 'nameZh', render: row => copyCell(row.nameZh), width: 160, ellipsis: { tooltip: true } },
    ...(!hasMarkFields.value ? [{ title: '英文名', key: 'nameEn', render: (row: CodeTableRow) => copyCell(row.nameEn), width: 160, ellipsis: { tooltip: true } }] : []),
  ]
  if (isExpenseTable.value) {
    cols.push(
      { title: '备注', key: 'note', ellipsis: { tooltip: true }, render: row => row.note || '—' },
      { title: '状态', key: 'isActive', width: 88, render: row => row.isActive ? '启用' : '停用' },
    )
    return cols
  }
  if (hasPortType.value) {
    cols.push({
      title: '港口类型',
      key: 'portType',
      width: 100,
      render: (row) => row.portType || '—',
    })
  }
  if (hasMarkFields.value) {
    cols.push({title:'徽章',key:'color',width:150,render:row => h('span',{style:{color:row.color,backgroundColor:(row.color || '#7c3aed')+'18',border:'1px solid '+row.color+'40',borderRadius:'4px',padding:'2px 8px'}},row.nameZh)})
  }
  if (hasCarrierFields.value) {
    cols.push(referenceColumn, {
      title: '承运商ID',
      key: 'carrierId',
      minWidth: 160,
      ellipsis: { tooltip: true },
      render: (row) => copyCell(row.carrierId),
    }, {
      title: '轨迹接口',
      key: 'vendorStatus',
      width: 108,
      render: row => {
        const status = row.vendorStatus ?? 'unknown'
        const label = { matched: '已匹配', missing: '未配置', skipped: '整柜跳过', unknown: '无法读取' }
        return h(NTag, { size: 'small', bordered: false,
          type: status === 'matched' ? 'success' : status === 'missing' ? 'warning' : 'default',
        }, () => label[status])
      },
    })
  }
  if (hasRouteStatusFields.value) {
    cols.push({
      title: 'DPS status',
      key: 'dpsStatus',
      width: 110,
      render: (row) => copyCell(row.dpsStatus),
    })
  }
  if (hasAmzPortRuleFields.value) {
    cols.push(
      { title: '运输', key: 'transportMode', width: 72 },
      { title: '国家', key: 'countryCode', width: 64 },
      { title: '港口', key: 'portCode', width: 88 },
      { title: '规则', key: 'ruleKind', width: 120 },
      {
        title: '匹配',
        key: 'matchText',
        width: 100,
        render: (row) => row.matchText || '—',
      },
    )
  }
  if (hasExceptionPhaseFields.value) {
    cols.push({
      title: '异常大类',
      key: 'phaseCategory',
      width: 88,
      render: (row) => shipmentExceptionPhaseLabel(row.phaseCategory),
    })
  }
  if (hasChannelFields.value) {
    cols.push(
      { title: '国家', key: 'country', width: 88, render: (row) => row.country || '—' },
      {
        title: '大类',
        key: 'category',
        width: 72,
        render: (row) =>
          row.category
            ? h(NTag, { size: 'small', bordered: false }, () => row.category)
            : h('span', { class: 'text-zinc-500' }, '—'),
      },
      {
        title: 'DPS渠道名',
        key: 'dpsChannelName',
        minWidth: 140,
        ellipsis: { tooltip: true },
        render: (row) => row.dpsChannelName || '—',
      },
      {
        title: '备注',
        key: 'note',
        minWidth: 100,
        ellipsis: { tooltip: true },
        render: (row) => row.note || '—',
      },
    )
  }
  cols.push(
    { title: '排序', key: 'sortOrder', width: 72, align: 'center' },
    {
      title: '状态',
      key: 'isActive',
      width: 88,
      align: 'center',
      render: renderSwitch,
    },
    { title: '更新时间', key: 'updatedTime', width: 116, render: updatedDate },
    {
      title: '操作',
      key: 'actions',
      width: 88,
      fixed: 'right',
      render: (row) =>
        h(NSpace, { size: 4 }, () => [
          actionButton('编辑', () => openEdit(row)),
          h(
            NPopconfirm,
            { onPositiveClick: () => handleDelete(row) },
            {
              trigger: () =>
                actionButton('删除'),
              default: () => deletePrompt(row),
            },
          ),
        ]),
    },
  )
  return cols
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col gap-2">
    <header class="code-header">
      <h2 class="page-h2 shrink-0">码表</h2>
      <nav class="code-navigation" aria-label="码表分类">
        <button v-for="t in orderedTables" :key="t.table" type="button"
          :aria-current="t.table === activeTable ? 'page' : undefined"
          :data-name="t.table" @click="syncTableQuery(t.table)">
          {{ t.label }}
        </button>
      </nav>
    </header>

    <input
      ref="fileInputRef"
      type="file"
      accept=".xlsx,.xls"
      class="hidden"
      @change="onFileSelected"
    />

    <div v-if="isChannelTable" class="min-h-0 flex-1 overflow-hidden">
      <ChannelsView embedded />
    </div>
    <div v-else-if="carrierTableMasked" class="panel flex items-center gap-2 p-3 text-sm">
      承运商信息已隐藏 <CarrierVisibilityToggle />
    </div>

    <template v-else>
      <div class="panel workspace-filter-row flex shrink-0 flex-wrap items-center gap-2 px-3 py-2">
        <NInput v-model:value="search" :placeholder="searchHint"
          clearable size="small" class="code-table-search">
          <template #prefix><Search :size="15" class="text-[var(--color-muted)]" /></template>
        </NInput>
        <NSelect v-model:value="statusFilter" :options="statusOptions" clearable
          placeholder="全部状态" size="small" style="width: 7rem" />
        <span class="text-xs tabular-nums text-[var(--color-muted)]">{{ loading ? '加载中…' : `共 ${total} 项` }}</span>
        <CarrierVisibilityToggle v-if="hasCarrierFields" />
        <div v-if="isExpenseTable" class="ml-auto flex flex-wrap items-center gap-2">
          <span class="text-xs tabular-nums text-[var(--color-muted)]">
            每月自动同步 · {{ lastSyncTime ? '上次成功 ' + lastSyncTime : '暂无同步记录' }}
          </span>
          <NButton size="small" type="primary" :loading="syncingExpenses" @click="syncExpenses">
            同步费用类型
          </NButton>
        </div>
        <div v-else class="ml-auto flex flex-wrap items-center gap-2">
          <NButton size="small" quaternary @click="downloadTemplate">
            <template #icon><Download :size="15" /></template>下载模板
          </NButton>
          <NButton size="small" :loading="importing" @click="triggerImport">
            <template #icon><Upload :size="15" /></template>导入 Excel
          </NButton>
          <NButton v-if="hasMarkFields" size="small" secondary type="primary" :loading="syncingMarks" :disabled="syncingMarks || importing" title="从 DPS 同步名称和颜色，保留本地启用状态及排序" @click="syncMarks">同步标识</NButton>
          <NButton size="small" type="primary" :disabled="!activeTable" @click="openCreate">
            <template #icon><Plus :size="16" /></template>新增{{ activeMeta?.label }}
          </NButton>
        </div>
      </div>

      <div class="panel min-h-0 flex-1 overflow-hidden p-0">
        <NDataTable
          :columns="columns"
          :row-props="codeRowProps"
          :data="items"
          :loading="loading"
          :scroll-x="hasPortType ? 980 : hasChannelFields ? 1220 : hasCarrierFields ? 1280 : hasRouteStatusFields ? 980 : 880"
          size="small"
          flex-height
          class="code-tables-data-table h-full"
          :bordered="false"
        />
      </div>

      <div class="shrink-0 flex justify-end">
        <NPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :item-count="total"
          :page-sizes="[20, 50, 100, 200]"
          show-size-picker
          size="small"
        />
      </div>

      <ReferenceShipments v-if="selection" v-bind="selection" @close="selection = null" />
      <CodeTableFormModal
        :show="modalShow"
        :mode="modalMode"
        :has-port-type="hasPortType"
        :has-channel-fields="hasChannelFields"
        :has-mark-fields="hasMarkFields"
        :has-carrier-fields="hasCarrierFields"
        :has-route-status-fields="hasRouteStatusFields"
        :has-exception-phase-fields="hasExceptionPhaseFields"
        :has-amz-port-rule-fields="hasAmzPortRuleFields"
        :initial="editingRow"
        @close="modalShow = false"
        @submit="handleFormSubmit"
      />
    </template>
  </div>
</template>

<style scoped>
.code-header {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  column-gap: 1.25rem;
  flex-shrink: 0;
  border-bottom: 1px solid var(--color-border);
}
.code-navigation {
  display: flex;
  flex: 1 1 0;
  min-width: 0;
  flex-wrap: wrap;
  gap: 2px clamp(8px, 1.2vw, 24px);
}
.code-navigation button {
  padding: 8px 2px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-fg-secondary);
  border-bottom: 2px solid transparent;
  cursor: pointer;
}
.code-navigation button:hover,
.code-navigation button[aria-current] { color: var(--color-accent-text); }
.code-navigation button[aria-current] { border-color: currentColor; font-weight: 600; }
.code-table-search { width: min(19rem, 100%); }

.code-tables-data-table :deep(.code-table-code) {
  color: var(--color-fg-emphasis);
}

.code-tables-data-table :deep(th.n-data-table-th--fixed-left),
.code-tables-data-table :deep(td.n-data-table-td--fixed-left) {
  background-color: var(--n-th-color, var(--color-elevated)) !important;
}

.code-tables-data-table :deep(td.n-data-table-td--fixed-left) {
  background-color: var(--n-td-color, var(--color-elevated)) !important;
}
</style>
