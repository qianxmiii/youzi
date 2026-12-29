<script setup lang="ts">
import { useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import { carrierVisible, displayCarrier } from '@/composables/useCarrierPrivacy'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { Download, RefreshCw } from 'lucide-vue-next'
import { ICON_STROKE } from '@/constants/icons'
import {
  NButton,
  NDataTable,
  NDropdown,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NTabPane,
  NTabs,
  NTag,
  useDialog,
  useMessage,
  type DataTableColumns,
  type DropdownOption,
} from 'naive-ui'
import { computed, h, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import CarrierVesselSelect from '@/components/vessel-schedules/CarrierVesselSelect.vue'
import VesselScheduleActiveBanner from '@/components/vessel-schedules/VesselScheduleActiveBanner.vue'
import VoyageFormModal from '@/components/vessel-schedules/VoyageFormModal.vue'
import VoyageTimeline from '@/components/vessel-schedules/VoyageTimeline.vue'
import VoyageBillsPanel from '@/components/vessel-schedules/VoyageBillsPanel.vue'
import {
  createVesselSchedule,
  deleteVesselSchedule,
  getVesselSchedule,
  importVesselScheduleExcel,
  listMaritimeScheduleProviders,
  listVesselSchedules,
  listVoyageShipments,
  searchCarrierVessels,
  syncAllExternalVesselSchedules,
  syncExternalVesselSchedule,
  updateVesselSchedule,
  vesselScheduleTemplateUrl,
} from '@/api/vesselSchedules'
import type {
  CarrierVesselOption,
  MaritimeScheduleProviderInfo,
  MaritimeStatus,
  VesselVoyageDetail,
  VesselVoyagePayload,
  VesselVoyageSummary,
  VoyageShipment,
} from '@/types/vesselSchedule'
import { MARITIME_STATUS_OPTIONS, maritimeStatusTagType } from '@/types/vesselSchedule'
import { apiErrorMessage } from '@/utils/apiError'
import { formatPortDisplay } from '@/utils/portDisplay'
import { VESSEL_SEARCH_MIN_PREFIX_LEN } from '@/utils/carrierVesselSearchCache'
import { resolveVesselName, resolveVoyageNo } from '@/utils/vesselVoyageDisplay'

const message = useMessage()
const dialog = useDialog()
const route = useRoute()
const router = useRouter()
const syncModalShow = ref(false)
const loading = ref(false)
const detailLoading = ref(false)
const importing = ref(false)
const exporting = ref(false)
const voyages = ref<VesselVoyageSummary[]>([])
const selectedVesselName = ref<string | null>(null)
const selectedId = ref<string | null>(null)
const detail = ref<VesselVoyageDetail | null>(null)
const search = ref('')
const tableFilter = ref('')
const statusFilter = ref<MaritimeStatus | ''>('')
const shipments = ref<VoyageShipment[]>([])
const shipmentTotal = ref(0)
const relatedTab = ref<'bills' | 'shipments'>('bills')
const selectedPortCallId = ref<string | null>(null)
const relatedSection = ref<HTMLElement | null>(null)

const modalShow = ref(false)
const modalMode = ref<'create' | 'edit'>('create')
const fileInputRef = ref<HTMLInputElement | null>(null)
const scheduleProviders = ref<MaritimeScheduleProviderInfo[]>([])
const syncCompany = ref('')
const syncVesselCode = ref('')
const syncVesselName = ref('')
const syncPeriod = ref(90)
const scheduleSyncing = ref(false)
const syncAllLoading = ref(false)

const providerOptions = computed(() =>
  scheduleProviders.value.map((p) => ({
    label: p.label,
    value: p.shippingCompany,
  })),
)

const syncProvider = computed(() =>
  scheduleProviders.value.find((p) => p.shippingCompany === syncCompany.value),
)

const syncVesselSearchEnabled = computed(() => Boolean(syncProvider.value?.features?.vesselSearch))

const newVesselName = ref('')
const vesselQuery = ref('')
const vesselMenuOpen = ref(false)
const lookingUp = ref(false)
const candidates = ref<CarrierVesselOption[]>([])
const candidateShow = ref(false)

function normalizeName(name: string) {
  return name.trim().replace(/\s+/g, ' ').toUpperCase()
}

async function addFromSearch(name: string) {
  if (!name || lookingUp.value || scheduleSyncing.value) return
  if (name.length < VESSEL_SEARCH_MIN_PREFIX_LEN) {
    message.warning('请至少输入 ' + VESSEL_SEARCH_MIN_PREFIX_LEN + ' 个字符')
    return
  }
  vesselMenuOpen.value = false
  vesselQuery.value = ''
  lookingUp.value = true
  try {
    const { items } = await searchCarrierVessels('COSCO', name)
    const valid = [...new Map(items.filter(item => item.vesselCode?.trim()).map(item => [item.vesselCode, item])).values()]
    const exact = valid.filter(item => normalizeName(item.vesselName) === name)
    if (exact.length === 1) {
      await quickSync(exact[0])
    } else if (valid.length) {
      candidates.value = exact.length ? exact : valid
      candidateShow.value = true
    } else {
      message.info('未查到船舶代码，可手动补充航次')
      openCreate(name)
    }
  } catch (e) {
    message.error(carrierVisible.value ? apiErrorMessage(e, '船名查询失败') : '船名查询失败')
  } finally {
    lookingUp.value = false
  }
}

async function quickSync(item: CarrierVesselOption) {
  if (scheduleSyncing.value) return
  if (await syncSchedule('COSCO', item.vesselCode, 90)) candidateShow.value = false
}

const vesselNameOptions = computed(() => {
  const names = new Set<string>()
  for (const v of voyages.value) {
    const name = resolveVesselName(v)
    if (name) names.add(name)
  }
  return [...names].sort().map((name) => ({ label: name, value: name }))
})

const voyageNoOptions = computed(() => {
  if (!selectedVesselName.value) return []
  return voyages.value
    .filter((v) => resolveVesselName(v) === selectedVesselName.value)
    .map((v) => ({
      label: `${resolveVoyageNo(v)} (${v.portCount ?? 0} Ports)`,
      value: v.id,
    }))
})

const moreMenuOptions = computed<DropdownOption[]>(() => [
  { label: '新建航次', key: 'create' },
  { label: '编辑当前航次', key: 'edit', disabled: !detail.value },
  { label: '导入 Excel', key: 'import' },
  { label: '下载模板', key: 'template' },
  { type: 'divider', key: 'd1' },
  { label: '同步单船船期', key: 'sync-one' },
  { label: '更新全部挂靠', key: 'sync-all' },
  {
    label: '从船公司更新挂靠',
    key: 'refresh-carrier',
    disabled: !detail.value?.vesselCode || !detail.value?.shippingCompany,
  },
  { type: 'divider', key: 'd2' },
  { label: '删除当前航次', key: 'delete', disabled: !selectedId.value },
])

function syncVesselNameFromSelectedId() {
  if (!selectedId.value) return
  const v = voyages.value.find((x) => x.id === selectedId.value)
  if (v) selectedVesselName.value = resolveVesselName(v)
}

const summary = computed(() => detail.value?.shipmentSummary)

async function loadVoyages(preferred?: VesselVoyageDetail) {
  loading.value = true
  try {
    const res = await listVesselSchedules({ search: search.value.trim() || undefined, limit: 200 })
    if (preferred) {
      voyages.value = res.items.some(v => v.id === preferred.id) ? res.items : [preferred, ...res.items]
      return
    }
    const current = detail.value
    voyages.value = current && route.query.voyageId === current.id && !res.items.some(voyage => voyage.id === current.id)
      ? [current, ...res.items] : res.items
    if (selectedId.value && !res.items.some((v) => v.id === selectedId.value)
      && route.query.voyageId !== selectedId.value) {
      selectedId.value = null
      selectedVesselName.value = null
    }
    if (selectedId.value) {
      syncVesselNameFromSelectedId()
    } else if (selectedVesselName.value) {
      const under = res.items.filter((v) => resolveVesselName(v) === selectedVesselName.value)
      if (under.length === 1) {
        selectedId.value = under[0].id
      } else if (!under.some((v) => v.id === selectedId.value)) {
        selectedId.value = null
      }
    } else if (res.items.length) {
      selectedVesselName.value = resolveVesselName(res.items[0])
      selectedId.value = res.items[0].id
    }
  } catch (e) {
    message.error(e instanceof Error ? e.message : '加载航次列表失败')
  } finally {
    loading.value = false
  }
}

let detailRevision = 0
async function loadDetail() {
  const revision = ++detailRevision
  const id = selectedId.value
  if (!id) {
    detail.value = null
    shipments.value = []
    shipmentTotal.value = 0
    detailLoading.value = false
    return
  }
  detailLoading.value = true
  try {
    const result = await getVesselSchedule(id)
    if (revision !== detailRevision || id !== selectedId.value) return
    detail.value = result
    if (!voyages.value.some(voyage => voyage.id === id)) voyages.value = [result, ...voyages.value]
    syncVesselNameFromSelectedId()
    if (selectedPortCallId.value && !result.portCalls.some(port => port.id === selectedPortCallId.value)) {
      selectedPortCallId.value = null
    }
    await loadShipments()
  } catch (e) {
    if (revision === detailRevision) {
      detail.value = null
      message.error(e instanceof Error ? e.message : '加载航次详情失败')
    }
  } finally {
    if (revision === detailRevision) detailLoading.value = false
  }
}

let shipmentRevision = 0
async function loadShipments() {
  const revision = ++shipmentRevision
  const id = selectedId.value
  if (!id) return
  try {
    const res = await listVoyageShipments(id, {
      maritimeStatus: statusFilter.value || undefined,
      limit: 200,
    })
    if (revision !== shipmentRevision || id !== selectedId.value) return
    shipments.value = res.items as VoyageShipment[]
    shipmentTotal.value = res.total
  } catch (e) {
    if (revision === shipmentRevision && id === selectedId.value) message.error(e instanceof Error ? e.message : '加载关联运单失败')
  }
}

async function handleRefresh() {
  await loadVoyages()
  await loadDetail()
}

function applyRouteSelection() {
  const { voyageId, portCallId, maritimeStatus } = route.query
  if (typeof maritimeStatus === 'string' && maritimeStatus) {
    statusFilter.value = maritimeStatus as MaritimeStatus
    if (!portCallId) relatedTab.value = 'shipments'
  }
  if (typeof voyageId !== 'string' || !voyageId) return
  if (selectedId.value !== voyageId) search.value = ''
  selectedId.value = voyageId
  selectedPortCallId.value = typeof portCallId === 'string' && portCallId ? portCallId : null
  if (selectedPortCallId.value) {
    tableFilter.value = ''
    relatedTab.value = 'bills'
  }
}

function setPortCall(portCallId: string | null) {
  selectedPortCallId.value = portCallId
  void router.replace({ query: { ...route.query, voyageId: selectedId.value, portCallId: portCallId || undefined } })
}

async function showPortBills(portCallId: string) {
  relatedTab.value = 'bills'
  setPortCall(portCallId)
  await nextTick()
  relatedSection.value?.scrollIntoView({ block: 'nearest' })
}

function clearRouteSelection() {
  selectedPortCallId.value = null
  if (route.query.voyageId || route.query.portCallId) {
    void router.replace({ query: { ...route.query, voyageId: undefined, portCallId: undefined } })
  }
}

onMounted(async () => {
  applyRouteSelection()
  void loadVoyages()
  try {
    const res = await listMaritimeScheduleProviders()
    scheduleProviders.value = res.items
    if (!syncCompany.value && res.items.length) {
      syncCompany.value = res.items[0].shippingCompany
    }
  } catch {
    /* ignore */
  }
})

watch(() => [route.name, route.query.voyageId, route.query.portCallId, route.query.maritimeStatus], (_next, previous) => {
  if (route.name !== 'vessel-schedules') return
  const id = selectedId.value
  applyRouteSelection()
  if (previous[0] !== 'vessel-schedules' && id && id === selectedId.value) void loadDetail()
})

watch(selectedVesselName, (name, prev) => {
  if (name === prev) return
  if (!name) {
    selectedId.value = null
    return
  }
  const current = voyages.value.find((v) => v.id === selectedId.value)
  if (current && resolveVesselName(current) !== name) {
    selectedId.value = null
  }
  const under = voyages.value.filter((v) => resolveVesselName(v) === name)
  if (under.length === 1) {
    selectedId.value = under[0].id
  }
})

watch(selectedId, (id) => {
  if (route.query.voyageId !== id) selectedPortCallId.value = null
  shipments.value = []
  shipmentTotal.value = 0
  syncVesselNameFromSelectedId()
  loadDetail()
})

watch(statusFilter, () => {
  loadShipments()
})

function openCreate(name = '') {
  newVesselName.value = name
  modalMode.value = 'create'
  modalShow.value = true
}

function openEdit() {
  if (!detail.value) return
  modalMode.value = 'edit'
  modalShow.value = true
}

async function handleFormSubmit(payload: VesselVoyagePayload) {
  try {
    if (modalMode.value === 'create') {
      const saved = await createVesselSchedule(payload)
      message.success('航次已保存')
      selectedId.value = saved.id
      selectedVesselName.value = resolveVesselName(saved)
    } else if (selectedId.value) {
      const saved = await updateVesselSchedule(selectedId.value, payload)
      message.success('航次已保存')
      selectedVesselName.value = resolveVesselName(saved)
    }
    modalShow.value = false
    await loadVoyages()
    await loadDetail()
  } catch (e) {
    message.error(apiErrorMessage(e, '保存失败'))
  }
}

async function handleDelete() {
  if (!selectedId.value) return
  try {
    await deleteVesselSchedule(selectedId.value)
    message.success('已删除航次')
    selectedId.value = null
    selectedVesselName.value = null
    detail.value = null
    await loadVoyages()
    await loadDetail()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '删除失败')
  }
}

function triggerImport() {
  fileInputRef.value?.click()
}

async function refreshDetailFromCarrier() {
  const d = detail.value
  if (!d?.vesselCode || !d?.shippingCompany) {
    message.warning('当前航次缺少船舶代码或船公司，请编辑后填写再拉取')
    return
  }
  scheduleSyncing.value = true
  try {
    const res = await syncExternalVesselSchedule(
      d.shippingCompany,
      d.vesselCode,
      syncPeriod.value,
    )
    selectedId.value = res.voyage.id
    selectedVesselName.value = resolveVesselName(res.voyage)
    const n = res.voyage.portCalls?.length ?? 0
    message.success(`已更新 ${n} 个挂靠港`)
    await loadVoyages()
    await loadDetail()
  } catch (e) {
    message.error(carrierVisible.value && e instanceof Error ? e.message : '船期更新失败')
  } finally {
    scheduleSyncing.value = false
  }
}

async function handleScheduleSyncAll() {
  syncAllLoading.value = true
  try {
    const res = await syncAllExternalVesselSchedules(syncPeriod.value)
    const parts = [
      `共 ${res.total} 条`,
      `成功 ${res.synced}`,
      res.created ? `新建 ${res.created}` : '',
      res.updated ? `更新 ${res.updated}` : '',
      res.failed ? `失败 ${res.failed}` : '',
      res.skippedUnsupported ? `未接入 ${res.skippedUnsupported}` : '',
      res.skippedIncomplete ? `缺代码 ${res.skippedIncomplete}` : '',
    ].filter(Boolean)
    if (res.failed && res.errors.length) {
      message.warning(
        !carrierVisible.value ? parts.join('，') : `${parts.join('，')}；${res.errors
          .slice(0, 2)
          .map((e) => `${e.vesselCode}: ${e.message}`)
          .join('；')}`,
        { duration: 8000 },
      )
    } else if (res.synced === 0 && res.total === 0) {
      message.info('库内暂无已配置船公司 + 船舶代码的航次')
    } else {
      message.success(parts.join('，'))
    }
    await loadVoyages()
    await loadDetail()
  } catch (e) {
    message.error(carrierVisible.value && e instanceof Error ? e.message : '全库船期同步失败')
  } finally {
    syncAllLoading.value = false
  }
}

async function handleScheduleSync() {
  const company = syncCompany.value.trim()
  const code = syncVesselCode.value.trim().toUpperCase()
  if (!company) {
    message.warning('请选择船公司')
    return
  }
  if (!code) {
    message.warning('请输入船舶代码')
    return
  }
  if (await syncSchedule(company, code, syncPeriod.value)) {
    syncVesselCode.value = ''
    syncModalShow.value = false
  }
}

async function syncSchedule(company: string, code: string, period: number) {
  if (scheduleSyncing.value) return false
  scheduleSyncing.value = true
  try {
    const res = await syncExternalVesselSchedule(company, code, period)
    const label =
      scheduleProviders.value.find((p) => p.shippingCompany === company)?.label || company
    message.success(res.created ? `已从 ${displayCarrier(label)} 新建航次` : `已从 ${displayCarrier(label)} 更新航次`)
    clearRouteSelection()
    search.value = ''
    tableFilter.value = ''
    const same = selectedId.value === res.voyage.id
    voyages.value = [res.voyage, ...voyages.value.filter(v => v.id !== res.voyage.id)]
    selectedId.value = res.voyage.id
    selectedVesselName.value = resolveVesselName(res.voyage)
    await Promise.all([loadVoyages(res.voyage), same ? loadDetail() : undefined])
    return true
  } catch (e) {
    message.error(carrierVisible.value && e instanceof Error ? e.message : '船期同步失败')
    return false
  } finally {
    scheduleSyncing.value = false
  }
}

async function onImportFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  try {
    const res = await importVesselScheduleExcel(file)
    message.success(`导入完成：新增 ${res.created}，更新 ${res.updated}，失败 ${res.failed}`)
    if (res.errors.length) {
      message.warning(res.errors.slice(0, 3).map((x) => x.message).join('；'))
    }
    await loadVoyages()
    await loadDetail()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导入失败')
  } finally {
    importing.value = false
  }
}

function escapeCsvCell(value: string): string {
  if (/[",\n]/.test(value)) return `"${value.replace(/"/g, '""')}"`
  return value
}

function handleExport() {
  if (!detail.value) {
    message.warning('请先选择航次')
    return
  }
  exporting.value = true
  try {
    const headers = ['Sequence', 'Port', 'ETD', 'ATD', 'ETA', 'ATA', 'Status']
    const rows = [...detail.value.portCalls]
      .sort((a, b) => a.sequence - b.sequence)
      .map((pc) =>
        [
          String(pc.sequence),
          formatPortDisplay(pc),
          pc.etd ?? '',
          pc.atd ?? '',
          pc.eta ?? '',
          pc.ata ?? '',
          pc.statusLabel || pc.status || '',
        ]
          .map(escapeCsvCell)
          .join(','),
      )
    const csv = [headers.join(','), ...rows].join('\n')
    const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `port-schedule-${detail.value.vesselVoyage || 'voyage'}.csv`
    a.click()
    URL.revokeObjectURL(url)
    message.success('已导出挂靠港 CSV')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

function handleMoreMenu(key: string) {
  switch (key) {
    case 'create':
      openCreate()
      break
    case 'edit':
      openEdit()
      break
    case 'import':
      triggerImport()
      break
    case 'template':
      window.open(vesselScheduleTemplateUrl(), '_blank', 'noopener')
      break
    case 'sync-one':
      syncModalShow.value = true
      break
    case 'sync-all':
      handleScheduleSyncAll()
      break
    case 'refresh-carrier':
      refreshDetailFromCarrier()
      break
    case 'delete':
      if (!selectedId.value) return
      dialog.warning({
        title: '删除航次',
        content: '确定删除该航次及全部挂靠记录？',
        positiveText: '删除',
        negativeText: '取消',
        onPositiveClick: () => {
          handleDelete()
          return true
        },
      })
      break
    default:
      break
  }
}

const shipmentColumns: DataTableColumns<VoyageShipment> = [
  {
    title: '运单号',
    key: 'shipmentNo',
    minWidth: 140,
    ellipsis: { tooltip: true },
  },
  {
    title: '客户',
    key: 'customer',
    width: 120,
    ellipsis: { tooltip: true },
  },
  {
    title: '起运港',
    key: 'originPortCode',
    width: 100,
    render: (row) => row.originPortCode || '—',
  },
  {
    title: '目的港',
    key: 'destinationPortCode',
    width: 100,
    render: (row) => row.destinationPortCode || '—',
  },
  {
    title: 'ETD',
    key: 'etd',
    width: 130,
    render: (row) => (row.etd ? row.etd.slice(0, 16) : '—'),
  },
  {
    title: 'ETA',
    key: 'eta',
    width: 130,
    render: (row) => (row.eta ? row.eta.slice(0, 16) : '—'),
  },
  {
    title: 'ATA',
    key: 'ata',
    width: 130,
    render: (row) => (row.ata ? row.ata.slice(0, 16) : '—'),
  },
  {
    title: '海运状态',
    key: 'maritimeStatusLabel',
    width: 120,
    render: (row) =>
      h(
        NTag,
        { size: 'small', type: maritimeStatusTagType(row.maritimeStatus), bordered: false },
        { default: () => row.maritimeStatusLabel || '待更新' },
      ),
  },
]
useWorkspaceRefresh(handleRefresh)
</script>

<template>
  <div class="vessel-schedules-page scrollbar-subtle h-full min-h-0 w-full overflow-y-auto">
    <section class="vessel-schedules-filter panel">
      <div class="vessel-schedules-filter__fields">
        <label class="vessel-schedules-filter__field">
          <span class="vessel-schedules-filter__label">船名</span>
          <NSelect
            size="small"
            v-model:value="selectedVesselName"
            :options="vesselNameOptions"
            filterable
            clearable
            placeholder="选择船名"
            :loading="loading || lookingUp || scheduleSyncing"
            :disabled="lookingUp || scheduleSyncing"
            @search="value => vesselQuery = normalizeName(value)"
            :show="vesselMenuOpen"
            @update:show="show => { vesselMenuOpen = show; if (!show) vesselQuery = '' }"
            @update:value="clearRouteSelection"
          >
            <template #empty>
              <NButton v-if="vesselQuery && !loading" text type="primary" size="small"
                @mousedown.prevent @click="addFromSearch(vesselQuery)">
                ＋ 新增 {{ vesselQuery }} · {{ displayCarrier('COSCO') }} 90 天
              </NButton>
              <span v-else>{{ loading ? '加载中…' : '暂无航次' }}</span>
            </template>
          </NSelect>
        </label>
        <label class="vessel-schedules-filter__field">
          <span class="vessel-schedules-filter__label">航次</span>
          <NSelect
            size="small"
            v-model:value="selectedId"
            :options="voyageNoOptions"
            filterable
            clearable
            placeholder="选择航次"
            :disabled="!selectedVesselName"
            :loading="loading"
            @update:value="clearRouteSelection"
          />
        </label>
        <label class="vessel-schedules-filter__field vessel-schedules-filter__field--grow">
          <span class="vessel-schedules-filter__label">当前航次筛选</span>
          <NInput
            size="small"
            v-model:value="tableFilter"
            placeholder="港口、船公司或状态"
            clearable
          />
        </label>
        <label class="vessel-schedules-filter__field vessel-schedules-filter__field--grow">
          <span class="vessel-schedules-filter__label">搜索航次库</span>
          <NInput
            size="small"
            v-model:value="search"
            placeholder="船名 / 航次 / 船名航次 / 船舶代码"
            clearable
            @keyup.enter="loadVoyages()"
          />
        </label>
      </div>
      <div class="vessel-schedules-filter__actions">
        <NButton
          size="small"
          class="vessel-schedules-toolbar-btn"
          :loading="loading || detailLoading"
          @click="handleRefresh"
        >
          <RefreshCw class="vessel-schedules-toolbar-btn__icon" :stroke-width="ICON_STROKE" aria-hidden="true" />
          刷新
        </NButton>
        <NButton
          size="small"
          class="vessel-schedules-toolbar-btn"
          :loading="exporting"
          :disabled="!detail"
          @click="handleExport"
        >
          <Download class="vessel-schedules-toolbar-btn__icon" :stroke-width="ICON_STROKE" aria-hidden="true" />
          导出
        </NButton>
        <NDropdown trigger="click" :options="moreMenuOptions" @select="handleMoreMenu">
          <NButton size="small" class="vessel-schedules-toolbar-btn">更多</NButton>
        </NDropdown>
      </div>
      <input ref="fileInputRef" type="file" accept=".xlsx,.xls" class="hidden" @change="onImportFile" />
    </section>

    <div v-if="detailLoading" class="vessel-schedules-loading">加载中…</div>

    <template v-else-if="detail">
      <VesselScheduleActiveBanner
        :vessel-name="resolveVesselName(detail)"
        :voyage-no="resolveVoyageNo(detail)"
        :shipping-company="detail.shippingCompany"
        :port-calls="detail.portCalls"
      />

      <VoyageTimeline
        :vessel-voyage="detail.vesselVoyage"
        :shipping-company="detail.shippingCompany"
        :port-calls="detail.portCalls"
        :table-filter="tableFilter"
        :selected-port-call-id="selectedPortCallId"
        @refresh="loadDetail"
        @select-bills="showPortBills"
      />

      <section ref="relatedSection" class="panel px-3 pb-3">
        <NTabs v-model:value="relatedTab" type="line" size="small">
          <NTabPane name="bills" tab="提单／柜">
            <VoyageBillsPanel
              :voyage-id="detail.id"
              :port-calls="detail.portCalls"
              :port-call-id="selectedPortCallId"
              @update:port-call-id="setPortCall"
            />
          </NTabPane>
          <NTabPane :tab="`运单（${shipmentTotal} 票）`" name="shipments">
          <div v-if="summary" class="mb-3 flex flex-wrap gap-2">
            <NTag v-if="summary.arrivingSoon" type="warning" :bordered="false">
              三天内到港 {{ summary.arrivingSoon }}
            </NTag>
            <NTag v-if="summary.departingSoon" type="warning" :bordered="false">
              三天内离港 {{ summary.departingSoon }}
            </NTag>
            <NTag v-if="summary.arrived" type="success" :bordered="false">已到港 {{ summary.arrived }}</NTag>
            <NTag v-if="summary.inTransit" type="info" :bordered="false">在途 {{ summary.inTransit }}</NTag>
            <NTag v-if="summary.planned" :bordered="false">计划中 {{ summary.planned }}</NTag>
            <NTag v-if="summary.unknown" type="error" :bordered="false">待更新 {{ summary.unknown }}</NTag>
          </div>
          <div class="mb-3 flex justify-end">
            <NSelect
              v-model:value="statusFilter"
              :options="MARITIME_STATUS_OPTIONS"
              class="w-40"
              size="small"
            />
          </div>
          <NDataTable
            :columns="shipmentColumns"
            :data="shipments"
            :bordered="false"
            size="small"
            :scroll-x="900"
          />
          </NTabPane>
        </NTabs>
      </section>

    </template>

    <div v-else class="vessel-schedules-empty panel">
      暂无航次，请通过「更多」新建或导入 Excel
    </div>

    <NModal v-model:show="candidateShow" preset="card" class="max-w-lg"
      :title="'选择船舶 · ' + displayCarrier('COSCO') + ' 90 天'"
      :mask-closable="!scheduleSyncing" :closable="!scheduleSyncing" :close-on-esc="!scheduleSyncing">
      <div class="flex max-h-[55vh] flex-col gap-1 overflow-auto">
        <NButton v-for="item in candidates" :key="item.vesselCode" quaternary block
          :disabled="scheduleSyncing" @click="quickSync(item)">
          {{ item.vesselName }} · {{ item.vesselCode }}
        </NButton>
      </div>
    </NModal>

    <VoyageFormModal
      :initial-vessel-name="newVesselName"
      v-model:show="modalShow"
      :mode="modalMode"
      :initial="modalMode === 'edit' ? detail : null"
      @submit="handleFormSubmit"
    />

    <NModal
      v-model:show="syncModalShow"
      preset="card"
      title="同步船期"
      class="max-w-lg"
      :mask-closable="!scheduleSyncing"
    >
      <div class="flex flex-col gap-3">
        <div class="flex items-center gap-2">
          <span v-if="!carrierVisible">船公司 ***</span>
          <NSelect v-else v-model:value="syncCompany" :options="providerOptions" placeholder="船公司" filterable />
          <CarrierVisibilityToggle />
        </div>
        <CarrierVesselSelect
          v-if="syncVesselSearchEnabled"
          v-model:vessel-code="syncVesselCode"
          v-model:vessel-name="syncVesselName"
          :shipping-company="syncCompany"
          :enabled="syncVesselSearchEnabled"
          placeholder="输入船名检索"
        />
        <NInput v-else v-model:value="syncVesselCode" placeholder="船舶代码" @keyup.enter="handleScheduleSync" />
        <div class="flex items-center gap-2">
          <span class="text-sm text-[var(--color-muted)]">查询天数</span>
          <NInputNumber v-model:value="syncPeriod" class="w-24" :min="7" :max="90" />
        </div>
        <NButton type="primary" block :loading="scheduleSyncing" @click="handleScheduleSync">
          开始同步
        </NButton>
      </div>
    </NModal>
  </div>
</template>

<style scoped>
.vessel-schedules-page {
  display: flex;
  flex-direction: column;
  gap: 0.625rem;
  padding-bottom: 0.5rem;
}

.vessel-schedules-filter {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.5rem 0.75rem;
  flex-shrink: 0;
}

.vessel-schedules-filter__fields {
  display: flex;
  flex: 1 1 min(100%, 46rem);
  flex-wrap: wrap;
  gap: 0.75rem 1rem;
  min-width: min(100%, 20rem);
}

.vessel-schedules-filter__field {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  flex: 1 1 9rem;
  min-width: 0;
}

.vessel-schedules-filter__field--grow {
  flex: 1.4 1 12rem;
}

.vessel-schedules-filter__label {
  font-size: 0.6875rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--color-muted);
}

.vessel-schedules-filter__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.vessel-schedules-toolbar-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  background: rgb(70 72 212 / 0.06) !important;
  border: 1px solid rgb(70 72 212 / 0.14) !important;
  color: var(--color-fg-secondary) !important;
}

.vessel-schedules-toolbar-btn:hover {
  background: rgb(70 72 212 / 0.1) !important;
  color: var(--color-accent-text) !important;
}

.vessel-schedules-toolbar-btn__icon {
  width: 1rem;
  height: 1rem;
}

.vessel-schedules-loading,
.vessel-schedules-empty {
  padding: 3rem 1rem;
  text-align: center;
  font-size: 0.875rem;
  color: var(--color-muted);
}

</style>
