<script setup lang="ts">
import { invalidateWorkspace, useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import { useDictLabels } from '@/composables/useDictLabels'
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import {
  NButton,
  NCheckbox,
  NDataTable,
  NDropdown,
  NInput,
  NPagination,
  NPopover,
  NTab,
  NTabs,
  NSelect,
  NSpace,
  NTag,
  NTooltip,
  useDialog,
  useMessage,
  type DataTableColumns,
  type DropdownOption,
} from 'naive-ui'
import { ChevronDown, Copy, CircleHelp, ScanBarcode } from 'lucide-vue-next'
import { computed, h, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ManualExceptionsPanel from '@/components/shipments/ManualExceptionsPanel.vue'
import ExceptionStatusBadge from '@/components/common/ExceptionStatusBadge.vue'
import ShipmentTrackingDrawer from '@/components/shipments/ShipmentTrackingDrawer.vue'
import { listCodeTableRows } from '@/api/codeTables'
import { getShipment, getShipmentFilterOptions, syncShipmentsRouteStatusFromDps, syncTracking, type ShipmentFilterOptions } from '@/api/shipments'
import {
  followUpShipmentSlaAlert,
  batchFollowUpShipmentSlaAlerts,
  batchResolveShipmentSlaAlerts,
  ignoreShipmentSlaAlert,
  convertShipmentSlaAlert,
  evaluateShipmentSlaAlerts,
  listShipmentSlaAlerts,
  exportShipmentSlaAlerts,
  type SlaListParams,
  getShipmentSlaSummary,
  resolveShipmentSlaAlert,
  slaRelatedAlertIds,
  type ShipmentSlaAlert,
  type SlaAlertStatus,
  type SlaRiskLevel,
} from '@/api/shipmentSla'
import type { Shipment } from '@/types/shipment'
import { formatAbsoluteDateTime, formatRelativeTime } from '@/utils/formatDateTime'
import { buildChannelSelectOptions } from '@/utils/channelFilterOptions'
import { downloadBlob } from '@/utils/downloadBlob'
import { ICON_STROKE } from '@/constants/icons'
import { notifyTrackingSyncResult } from '@/utils/trackingSyncNotify'
import { usePendingShipmentSlaAlertCount } from '@/composables/usePendingShipmentSlaAlertCount'
import {
  isDisplayableRouteStatus,
  routeStatusBadgeClass,
  routeStatusLabelZh,
} from '@/constants/shipmentRouteStatus'
import {
  renderSlaTimelinessBadge,
  renderTimelinessStatusSelectLabel,
  toneForAlertType,
} from '@/utils/slaTimelinessBadge'

const route = useRoute()
const router = useRouter()
const message = useMessage()
const dialog = useDialog()
const { refreshPendingShipmentSlaAlertCount } = usePendingShipmentSlaAlertCount()

const attentionTab = ref('transport')
const loading = ref(false)
const scanning = ref(false)
const batchSubmitting = ref(false)
const syncingTracking = ref(false)
const syncingRoutes = ref(false)
const items = ref<ShipmentSlaAlert[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const checkedRowKeys = ref<string[]>([])
const manualExceptionCount = ref(0)
const manualPanel = ref<InstanceType<typeof ManualExceptionsPanel> | null>(null)
const severeOverdueCount = ref(0)
const overdueCount = ref(0)
const warningSoonCount = ref(0)

const filterRiskLevel = ref<SlaRiskLevel>('severe_overdue')
const filterTimelinessStatus = ref<string | null>(null)
const attentionTabs = computed(() => [
  { value: 'severe_overdue', label: '主要关注', count: severeOverdueCount.value },
  { value: 'overdue', label: '次要关注', count: overdueCount.value },
  { value: 'warning_soon', label: '观察中', count: warningSoonCount.value },
  { value: 'manual', label: '人工异常', count: manualExceptionCount.value },
])
const selectedAttentionTab = computed({
  get: () => attentionTab.value === 'manual' ? 'manual' : filterRiskLevel.value,
  set: (value: string) => {
    if (value === 'manual') switchAttentionView('manual')
    else if (SUMMARY_RISK_KEYS.has(value)) {
      filterRiskLevel.value = value as SlaRiskLevel
      switchAttentionView('transport')
    }
  },
})
const riskDescription = computed(() => ({
  severe_overdue: '严重超时或长时间滞留，优先处理。',
  overdue: '已超过时效或节点阈值，安排跟进。',
  warning_soon: '已进入提前预警期，尚未超时，留意后续进度。',
})[filterRiskLevel.value])
const filterStatus = ref<string | null>(null)
const filterChannels = ref<string[]>([])
const filterCountry = ref<string | null>(null)
const filterCustomer = ref<string | null>(null)
const exporting = ref(false)
const filterShowHistory = ref(false)
const search = ref('')
const trackingDrawerShow = ref(false)
const trackingDrawerShipment = ref<Shipment | null>(null)
const trackingDrawerTab = ref<'internal' | 'carrier'>('internal')
const exceptionLabelByCode = ref<Record<string, string>>({})
const filterOptions = ref<ShipmentFilterOptions>({
  customers: [],
  carriers: [],
  carrierCodes: [],
  supplierNames: [],
  channels: [],
  countryCodes: [],
  channelCodes: [],
  channelNameZhs: [],
  channelCategories: [],
  originWarehouseCodes: [],
  statusCodes: [],
  routeStatuses: [],
  exceptionCodes: [],
  exceptionTypes: [],
  groups: [],
})

const timelinessStatusOptions = [
  { label: '全程运输时效', value: 'DELIVERY_TIME' },
  { label: '内部轨迹未更新', value: 'INTERNAL_TRACKING_STALE' },
  { label: '入库未开船', value: 'WAREHOUSE_NO_DEPARTURE' },
  { label: '到港未送仓', value: 'ARRIVAL_NO_DELIVERY' },
  { label: '到仓未派送', value: 'DEST_WAREHOUSE_NO_DISPATCH' },
]

const STAGE_ALERT_TYPES = new Set([
  'DELIVERY_TIME',
  'INTERNAL_TRACKING_STALE',
  'WAREHOUSE_NO_DEPARTURE',
  'ARRIVAL_NO_DELIVERY',
  'DEST_WAREHOUSE_NO_DISPATCH',
])

function timelinessListParams(status: string | null) {
  if (!status) return {}
  if (STAGE_ALERT_TYPES.has(status)) return { alertType: status }
  return { riskLevel: status }
}

const statusOptions = [
  { label: '待处理', value: 'open' },
  { label: '已跟进', value: 'acknowledged' },
  { label: '已转异常', value: 'converted' },
  { label: '已解决', value: 'resolved' },
  { label: '已忽略', value: 'ignored' },
]

const { loadDictTypes, dictLabel } = useDictLabels()
const countryNames = ref(new Map<string, string>())
function countryLabel(raw?: string | null) {
  return countryNames.value.get(raw?.trim().toUpperCase() ?? '') || dictLabel('country_code', raw)
}
const countryOptions = computed(() => filterOptions.value.countryCodes.map(value => ({
  label: countryLabel(value), value,
})))
const customerOptions = computed(() => filterOptions.value.customers.map(value => ({ label: value, value })))
const channelCodeOptions = computed(() =>
  buildChannelSelectOptions(filterOptions.value.channels, filterOptions.value.channelCodes),
)

const routeStatusLabelByCode = computed(() => {
  const map: Record<string, string> = {}
  for (const t of filterOptions.value.routeStatuses || []) {
    if (t.code && t.nameZh) map[t.code] = t.nameZh
  }
  return map
})

function renderRouteStatusCell(row: ShipmentSlaAlert) {
  const code = (row.routeStatus || '').trim().toUpperCase()
  if (!isDisplayableRouteStatus(code)) {
    return h('span', { class: 'text-zinc-400' }, '—')
  }
  const label = routeStatusLabelZh(code, routeStatusLabelByCode.value) || code
  return h(
    'span',
    {
      class: ['shipment-status-badge', routeStatusBadgeClass(code)],
      title: code,
    },
    label,
  )
}

const selectedRows = computed(() =>
  items.value.filter((row) => checkedRowKeys.value.includes(row.id)),
)

const selectedCount = computed(() => selectedRows.value.length)

const selectedShipmentNos = computed(() =>
  [...new Set(selectedRows.value.map((row) => (row.shipmentNo || '').trim()).filter(Boolean))],
)

const actionableSelectedRows = computed(() =>
  selectedRows.value.filter((row) => ['open', 'acknowledged'].includes(row.status)),
)

function rowKey(row: ShipmentSlaAlert) {
  return row.id
}

function syncSelectionWithItems() {
  const visible = new Set(items.value.map((row) => row.id))
  checkedRowKeys.value = checkedRowKeys.value.filter((id) => visible.has(id))
}

function clearSelection() {
  checkedRowKeys.value = []
}

async function copyShipmentNos(numbers: string[]) {
  const nos = [...new Set(numbers.map(no => no?.trim()).filter(Boolean))]
  if (!nos.length) {
    message.warning('请先勾选记录')
    return
  }
  try {
    await navigator.clipboard.writeText(nos.join('\n'))
    message.success(`已复制 ${nos.length} 个运单号`)
  } catch {
    message.error('复制失败，请检查浏览器权限')
  }
}

async function updateSelectedRoutes(numbers: string[]) {
  if (syncingRoutes.value || syncingTracking.value || batchSubmitting.value) return
  // 空数组会触发全量同步，选中操作必须拦截。
  const nos = [...new Set(numbers.map(no => no?.trim()).filter(Boolean))]
  if (!nos.length || nos.length > 200) {
    message.warning('请勾选 1 至 200 票有效运单')
    return
  }
  const source = attentionTabs.value.find(tab => tab.value === selectedAttentionTab.value)?.label || '异常跟踪'
  syncingRoutes.value = true
  try {
    const result = await syncShipmentsRouteStatusFromDps(nos, `${source} · 更新内部路由`)
    const counts = [`内部路由共 ${result.total} 票`, `更新 ${result.updated}`, `无变化 ${result.unchanged}`]
    if (result.customsExceptionClosed) counts.push(`解除清关异常 ${result.customsExceptionClosed}`)
    if (result.customsExceptionOpened) counts.push(`新增清关异常 ${result.customsExceptionOpened}`)
    if (result.missingWaybillId) counts.push(`缺少 DPS 运单 ID ${result.missingWaybillId}`)
    if (result.empty) counts.push(`无轨迹 ${result.empty}`)
    if (result.failed) counts.push(`失败 ${result.failed}`)
    if (result.failed || result.empty || result.missingWaybillId) {
      message.warning(`${counts.join('，')}。请在任务中心查看明细`, { duration: 6000 })
    } else {
      message.success(counts.join('，'))
    }
  } catch (e) {
    // 中途授权失效时，前面的运单可能已经写入。成功时由 API 自动通知刷新。
    invalidateWorkspace()
    message.error(e instanceof Error ? e.message : '更新内部路由失败')
  } finally {
    syncingRoutes.value = false
  }
}

async function handleSyncSelectedInternal() {
  const nos = selectedShipmentNos.value
  if (!nos.length) {
    message.warning('请先勾选记录')
    return
  }
  syncingTracking.value = true
  try {
    const res = await syncTracking(nos)
    notifyTrackingSyncResult(message, res, '运单大状态')
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : '更新运单大状态失败')
  } finally {
    syncingTracking.value = false
  }
}

async function runBatchAction(
  label: string,
  rows: ShipmentSlaAlert[],
  action: (row: ShipmentSlaAlert) => Promise<void>,
) {
  if (!rows.length) {
    message.warning(`所选记录均不可${label}`)
    return
  }
  batchSubmitting.value = true
  try {
    const results = await Promise.allSettled(rows.map((row) => action(row)))
    const ok = results.filter((r) => r.status === 'fulfilled').length
    const fail = results.length - ok
    if (fail) message.warning(`${label}成功 ${ok} 条，失败 ${fail} 条`)
    else message.success(`已${label} ${ok} 条`)
    clearSelection()
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : `${label}失败`)
  } finally {
    batchSubmitting.value = false
  }
}

function handleBatchFollowUp() {
  void runBatchAction('跟进', actionableSelectedRows.value, async (row) => {
    const ids = slaRelatedAlertIds(row)
    if (ids.length > 1) {
      const res = await batchFollowUpShipmentSlaAlerts(ids)
      if (res.failed?.length) throw new Error(res.failed[0]?.message || '部分跟进失败')
      return
    }
    await followUpShipmentSlaAlert(row.id)
  })
}

function handleBatchResolve() {
  void runBatchAction('解决', actionableSelectedRows.value, async (row) => {
    const ids = slaRelatedAlertIds(row)
    if (ids.length > 1) {
      const res = await batchResolveShipmentSlaAlerts(ids)
      if (res.failed?.length) throw new Error(res.failed[0]?.message || '部分解决失败')
      return
    }
    await resolveShipmentSlaAlert(row.id)
  })
}

function handleBatchIgnore() {
  void runBatchAction('忽略', actionableSelectedRows.value, (row) => ignoreShipmentSlaAlert(row.id))
}

function alertTypeLabel(row: ShipmentSlaAlert): string {
  const labels = (row.alertTypeLabels || []).filter(Boolean)
  if (labels.length) return labels[0]!
  const t = (row.alertType || '').trim()
  if (t === 'WAREHOUSE_NO_DEPARTURE') return '入库未开船'
  if (t === 'ARRIVAL_NO_DELIVERY') return '到港未送仓'
  if (t === 'DEST_WAREHOUSE_NO_DISPATCH') {
    const rs = (row.routeStatus || '').trim().toUpperCase()
    if (rs === 'TRUCK_DISPATCH_APPOINTED') return '约仓未派送'
    return '到仓未派送'
  }
  if (t === 'DELIVERY_TIME') return '运输时效'
  if (t === 'INTERNAL_TRACKING_STALE') return '内部轨迹未更新'
  return t || '运输时效'
}

function overdueSignedDays(row: ShipmentSlaAlert): number | null {
  if (row.daysUntilDue == null) return null
  if (row.daysUntilDue < 0) return row.overdueDays || Math.abs(row.daysUntilDue)
  return -row.daysUntilDue
}

function overdueDaysText(days: number): string {
  if (days > 0) return `+${days} 天`
  if (days < 0) return `${days} 天`
  return '0 天'
}

function overdueDaysClass(days: number): string {
  if (days >= 21) return 'sla-overdue-days sla-overdue-days--severe'
  if (days > 0) return 'sla-overdue-days sla-overdue-days--overdue'
  if (days < 0) return 'sla-overdue-days sla-overdue-days--ahead'
  return 'sla-overdue-days sla-overdue-days--due'
}

function renderOverdueDaysHeader() {
  return h('span', { class: 'inline-flex items-center gap-1' }, [
    '超时天数 ↓',
    h(
      NTooltip,
      { trigger: 'hover' },
      {
        trigger: () =>
          h(CircleHelp, {
            class: 'h-3.5 w-3.5 shrink-0 text-zinc-400',
            strokeWidth: ICON_STROKE,
            'aria-label': '超时天数说明',
          }),
        default: () =>
          '列表按超时天数从大到小排列。正数=已超过截止日的天数；负数=距截止日还剩天数。颜色：绿=未超时，橙=已超时，红=超时较多（≥21 天）。',
      },
    ),
  ])
}

function renderOverdueDaysCell(row: ShipmentSlaAlert) {
  const days = overdueSignedDays(row)
  if (days == null) return h('span', { class: 'text-zinc-400' }, '—')
  return h('span', { class: overdueDaysClass(days) }, overdueDaysText(days))
}

function riskDueTooltip(row: ShipmentSlaAlert): string {
  const dueHint = row.dueDate ? `截止 ${formatMonthDay(row.dueDate) || row.dueDate.slice(0, 10)}` : ''
  const types = (row.alertTypeLabels || []).filter(Boolean)
  const typeHint = types.length > 1 ? `合并类型：${types.join('、')}` : ''
  return [dueHint, typeHint].filter(Boolean).join(' · ')
}

function renderRiskDueCell(row: ShipmentSlaAlert) {
  const title = riskDueTooltip(row)
  const typeLabel = alertTypeLabel(row)
  return h(
    NTooltip,
    { disabled: !title },
    {
      trigger: () =>
        renderSlaTimelinessBadge(typeLabel, toneForAlertType(row.alertType)),
      default: () => title || '—',
    },
  )
}

function carrierDisplayLabel(row: ShipmentSlaAlert): string {
  const zh = row.carrierNameZh?.trim()
  if (zh) return zh
  return row.carrierCode?.trim() || '—'
}

function statusLabel(status: SlaAlertStatus): string {
  const map: Record<SlaAlertStatus, string> = {
    open: '待处理',
    acknowledged: '已跟进',
    converted: '已转异常',
    resolved: '已解决',
    ignored: '已忽略',
  }
  return map[status] || status
}

function statusTagType(status: SlaAlertStatus): 'default' | 'info' | 'warning' | 'error' | 'success' {
  if (status === 'open') return 'warning'
  if (status === 'acknowledged') return 'info'
  if (status === 'resolved') return 'success'
  if (status === 'converted') return 'error'
  return 'default'
}

function followUpStatusLabel(row: ShipmentSlaAlert): string {
  const base = statusLabel(row.status)
  if (row.status === 'acknowledged') {
    const count = row.followUpCount ?? 0
    if (count > 0) return `${base} · ${count}次`
  }
  return base
}

function followUpTooltip(row: ShipmentSlaAlert): string | null {
  if (row.status !== 'acknowledged') return null
  const count = row.followUpCount ?? 0
  if (count <= 0 && !row.lastFollowUpTime) return null
  const rel = row.lastFollowUpTime ? formatRelativeTime(row.lastFollowUpTime) : null
  const abs = rel?.absolute || row.lastFollowUpTime || '—'
  const ago =
    rel?.relative ||
    (row.lastFollowUpDaysAgo != null && row.lastFollowUpDaysAgo > 0
      ? `${row.lastFollowUpDaysAgo}天前`
      : '刚刚')
  return `上次跟进：${abs}\n${ago} · 共跟进 ${count || 1} 次`
}

function renderStatusCell(row: ShipmentSlaAlert) {
  const tag = h(
    NTag,
    {
      size: 'small',
      type: statusTagType(row.status),
      bordered: false,
    },
    () => followUpStatusLabel(row),
  )
  if (row.status === 'acknowledged') {
    const tip = followUpTooltip(row)
    if (tip) {
      return h(
        NTooltip,
        { placement: 'top' },
        {
          trigger: () => h('span', { class: 'inline-flex cursor-default' }, [tag]),
          default: () => h('span', { class: 'whitespace-pre-line text-xs' }, tip),
        },
      )
    }
  }
  return tag
}

const SUMMARY_RISK_KEYS = new Set<string>(['warning_soon', 'overdue', 'severe_overdue'])

function switchAttentionView(view: 'transport' | 'manual') {
  attentionTab.value = view
  checkedRowKeys.value = []
  void loadSummary()
}

function applyRouteQuery() {
  const q = route.query
  if (typeof q.shipmentNo === 'string') search.value = q.shipmentNo
  const ts =
    typeof q.timelinessStatus === 'string'
      ? q.timelinessStatus
      : typeof q.riskLevel === 'string'
        ? q.riskLevel
        : 'severe_overdue'
  const risk = typeof q.riskLevel === 'string' ? q.riskLevel : ts
  filterRiskLevel.value = SUMMARY_RISK_KEYS.has(risk) ? risk as SlaRiskLevel : 'severe_overdue'
  filterTimelinessStatus.value = STAGE_ALERT_TYPES.has(ts) ? ts : null
  filterStatus.value = typeof q.status === 'string' ? q.status : null
  filterShowHistory.value = q.history === 'true'
  attentionTab.value = q.hasException === 'true' || q.view === 'manual' ? 'manual' : 'transport'
  filterCountry.value = typeof q.countryCode === 'string' ? q.countryCode : null
  filterCustomer.value = typeof q.customer === 'string' ? q.customer : null
  const channels = [q.channelCode].flat().filter((v): v is string => typeof v === 'string' && !!v)
  if (channels.length !== filterChannels.value.length || channels.some((v, i) => v !== filterChannels.value[i])) {
    filterChannels.value = channels
  }
}

async function loadSummary() {
  try {
    const summary = await getShipmentSlaSummary()
    if (attentionTab.value !== 'manual') manualExceptionCount.value = summary.currentExceptions ?? 0
    severeOverdueCount.value = summary.severeOverdue ?? 0
    overdueCount.value = summary.overdue ?? 0
    warningSoonCount.value = summary.warningSoon ?? 0
    void refreshPendingShipmentSlaAlertCount()
  } catch {
    /* 保留上次统计 */
  }
}

let listRevision = 0
function listFilters(): SlaListParams {
  return {
    scope: filterShowHistory.value ? 'all' : 'todo',
    ...timelinessListParams(filterTimelinessStatus.value),
    riskLevel: filterRiskLevel.value,
    status: filterStatus.value || undefined,
    hasException: filterShowHistory.value ? false : undefined,
    channelCode: filterChannels.value.length ? filterChannels.value : undefined,
    countryCode: filterCountry.value || undefined,
    customer: filterCustomer.value || undefined,
    search: search.value.trim() || undefined,
  }
}

async function exportAlerts() {
  exporting.value = true
  try {
    const label = attentionTabs.value.find(tab => tab.value === filterRiskLevel.value)?.label
    const file = await exportShipmentSlaAlerts(listFilters())
    downloadBlob(file, `异常跟踪_${label}.xlsx`)
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导出失败')
  } finally { exporting.value = false }
}

async function load() {
  const current = ++listRevision
  if (attentionTab.value === 'manual') return
  loading.value = true
  try {
    const res = await listShipmentSlaAlerts({
      ...listFilters(),
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    if (current !== listRevision) return
    items.value = res.items
    total.value = res.total
    syncSelectionWithItems()
  } catch (e) {
    if (current === listRevision) message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (current === listRevision) loading.value = false
  }
}

async function runScan() {
  scanning.value = true
  try {
    const res = await evaluateShipmentSlaAlerts()
    if (res.skipped) {
      message.info(res.reason || '扫描已跳过')
    } else {
      message.success(`扫描 ${res.scanned} 单，新建 ${res.created}，更新 ${res.updated}`)
    }
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : '扫描失败')
  } finally {
    scanning.value = false
  }
}

function formatTrackingTime(value: string | null | undefined): string {
  const text = (value || '').trim()
  if (!text) return '—'
  return formatAbsoluteDateTime(text) || text.slice(0, 16)
}

function shipmentStub(row: ShipmentSlaAlert): Shipment {
  return {
    id: row.shipmentId,
    shipmentNo: row.shipmentNo || '',
    customer: row.customer ?? null,
    channelCode: row.channelCode ?? null,
    channelNameZh: row.channelNameZh ?? null,
    carrierCode: row.carrierCode ?? null,
    carrierNameZh: row.carrierNameZh ?? null,
    atd: row.atd ?? null,
    expectedDeliveryTime: row.expectedDeliveryTime ?? null,
    deliveredTime: row.deliveredTime ?? null,
    exceptionCode: row.exceptionCode ?? null,
    latestTrackingTime: row.latestTrackingTime ?? null,
    latestTrackingDesc: row.latestTrackingDesc ?? null,
    trackingLogCount: 0,
    carrierLogCount: 0,
    createdTime: row.createdTime || '',
    updatedTime: row.updatedTime || '',
  } as Shipment
}

async function openManualShipment(id: string) {
  try {
    trackingDrawerShipment.value = await getShipment(id)
    trackingDrawerTab.value = 'internal'
    trackingDrawerShow.value = true
  } catch (e) { message.error(e instanceof Error ? e.message : '加载运单失败') }
}

async function openTrackingDrawer(row: ShipmentSlaAlert, tab: 'internal' | 'carrier' = 'internal') {
  const sid = row.shipmentId?.trim()
  if (!sid) {
    message.warning('缺少运单 ID')
    return
  }
  trackingDrawerTab.value = tab
  trackingDrawerShow.value = true
  trackingDrawerShipment.value = shipmentStub(row)
  try {
    trackingDrawerShipment.value = await getShipment(sid)
  } catch {
    /* 列表行数据兜底 */
  }
}

function handleTrackingDrawerShipmentUpdated(row: Shipment) {
  trackingDrawerShipment.value = row
  const idx = items.value.findIndex((it) => it.shipmentId === row.id)
  if (idx >= 0) {
    items.value[idx] = {
      ...items.value[idx],
      deliveredTime: row.deliveredTime,
      exceptionCode: row.exceptionCode,
      exceptionDurationLabel: row.exceptionDurationLabel,
    }
  }
  if (attentionTab.value === 'transport') void load()
  else invalidateWorkspace()
}

function renderTrackingCell(row: ShipmentSlaAlert) {
  const time = formatTrackingTime(row.latestTrackingTime)
  const desc = (row.latestTrackingDesc || '').trim()
  const block = row.latestTrackingTime?.trim() || desc
    ? h('div', { class: 'min-w-0 flex-1' }, [
        h('div', { class: 'sla-tracking-time text-xs tabular-nums leading-tight' }, time),
        h(
          'div',
          {
            class: 'sla-tracking-desc text-xs leading-snug truncate',
            title: desc,
          },
          desc || '—',
        ),
      ])
    : h('span', { class: 'text-xs text-zinc-500' }, '查看轨迹')

  const btn = h(
    'button',
    {
      type: 'button',
      class: 'sla-tracking-btn w-full min-w-0 cursor-pointer rounded px-1 py-0.5 text-left transition-colors',
      onClick: (e: MouseEvent) => {
        e.stopPropagation()
        void openTrackingDrawer(row, 'internal')
      },
    },
    [block],
  )
  const tip = [time, desc].filter((x) => x && x !== '—').join('\n')
  if (tip.length > 36) {
    return h(NTooltip, { trigger: 'hover' }, { trigger: () => btn, default: () => tip })
  }
  return btn
}

function goShipment(row: ShipmentSlaAlert) {
  void router.push({ name: 'shipments', query: { shipmentNo: row.shipmentNo } })
}

async function handleFollowUp(row: ShipmentSlaAlert) {
  try {
    const ids = slaRelatedAlertIds(row)
    if (ids.length > 1) {
      const res = await batchFollowUpShipmentSlaAlerts(ids)
      message.success(`已跟进 ${res.updated} 条`)
    } else {
      await followUpShipmentSlaAlert(row.id)
      message.success(row.status === 'acknowledged' ? '已记录跟进' : '已标记跟进')
    }
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : '操作失败')
  }
}

async function handleResolve(row: ShipmentSlaAlert) {
  try {
    const ids = slaRelatedAlertIds(row)
    if (ids.length > 1) {
      const res = await batchResolveShipmentSlaAlerts(ids)
      message.success(`已解决 ${res.updated} 条`)
    } else {
      await resolveShipmentSlaAlert(row.id)
      message.success('已标记解决')
    }
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : '操作失败')
  }
}

async function handleIgnore(row: ShipmentSlaAlert) {
  try {
    await ignoreShipmentSlaAlert(row.id)
    message.success('已忽略')
    await Promise.all([load(), loadSummary()])
  } catch (e) {
    message.error(e instanceof Error ? e.message : '操作失败')
  }
}

function handleConvert(row: ShipmentSlaAlert) {
  dialog.warning({
    title: '转为人工异常',
    content: `确认将运单 ${row.shipmentNo} 标记为「运输超时」？`,
    positiveText: '确认',
    negativeText: '取消',
    onPositiveClick: async () => {
      try {
        await convertShipmentSlaAlert(row.id, { exceptionCode: 'TRANSIT_TIMEOUT' })
        message.success('已转为人工异常')
        await Promise.all([load(), loadSummary()])
      } catch (e) {
        message.error(e instanceof Error ? e.message : '操作失败')
      }
    },
  })
}

function rowActionTriggerLabel(row: ShipmentSlaAlert): string {
  if (row.status === 'acknowledged') {
    const count = row.followUpCount ?? 0
    return count > 0 ? `已跟进 · ${count}次` : '已跟进'
  }
  return '已跟进'
}

function rowActionDropdownOptions(row: ShipmentSlaAlert): DropdownOption[] {
  return [
    {
      label: row.status === 'acknowledged' ? '再跟进' : '已跟进',
      key: 'follow',
    },
    { label: '已解决', key: 'resolve' },
    { label: '转异常', key: 'convert' },
    { label: '忽略', key: 'ignore' },
  ]
}

function onRowActionSelect(row: ShipmentSlaAlert, key: string) {
  if (key === 'follow') void handleFollowUp(row)
  else if (key === 'resolve') void handleResolve(row)
  else if (key === 'convert') handleConvert(row)
  else if (key === 'ignore') void handleIgnore(row)
}

function renderActionsCell(row: ShipmentSlaAlert) {
  if (!['open', 'acknowledged'].includes(row.status)) {
    return h('span', { class: 'text-zinc-500' }, '—')
  }

  const triggerBtn = h(
    NButton,
    {
      size: 'tiny',
      quaternary: row.status !== 'open',
      type: row.status === 'open' ? 'warning' : 'default',
      class: 'sla-row-action-trigger',
    },
    {
      default: () => rowActionTriggerLabel(row),
      icon: () =>
        h(ChevronDown, {
          size: 14,
          strokeWidth: ICON_STROKE,
          class: 'sla-row-action-trigger__chevron',
        }),
    },
  )

  let trigger: ReturnType<typeof h> = triggerBtn
  if (row.status === 'acknowledged') {
    const tip = followUpTooltip(row)
    if (tip) {
      trigger = h(
        NTooltip,
        { placement: 'top' },
        {
          trigger: () => triggerBtn,
          default: () => h('span', { class: 'whitespace-pre-line text-xs' }, tip),
        },
      )
    }
  }

  return h(
    NDropdown,
    {
      trigger: 'hover',
      placement: 'bottom-end',
      options: rowActionDropdownOptions(row),
      onSelect: (key: string) => onRowActionSelect(row, key),
    },
    { default: () => trigger },
  )
}

function copyRowShipmentNo(row: ShipmentSlaAlert) {
  return copyShipmentNos([row.shipmentNo || ''])
}

function renderShipmentNoCell(row: ShipmentSlaAlert) {
  const sn = row.shipmentNo || '—'
  const noCell = h('span', { class: 'sla-shipment-no-cell' }, [
    h(
      'button',
      {
        type: 'button',
        class: 'text-left text-[var(--color-accent-text)] hover:underline shrink-0',
        onClick: () => goShipment(row),
      },
      sn,
    ),
    row.shipmentNo
      ? h(
          NTooltip,
          { trigger: 'hover', showArrow: false },
          {
            trigger: () =>
              h(
                'button',
                {
                  type: 'button',
                  class: 'sla-shipment-no-copy-btn',
                  'aria-label': '复制运单号',
                  onClick: (e: MouseEvent) => {
                    e.stopPropagation()
                    void copyRowShipmentNo(row)
                  },
                },
                [
                  h(Copy, {
                    class: 'h-3.5 w-3.5',
                    strokeWidth: ICON_STROKE,
                    'aria-hidden': 'true',
                  }),
                ],
              ),
            default: () => '复制运单号',
          },
        )
      : null,
  ])
  const children = [noCell]
  if (row.exceptionCode) {
    children.push(
      h(ExceptionStatusBadge, {
        code: row.exceptionCode,
        label: row.exceptionNameZh || row.exceptionCode,
        durationLabel: row.exceptionDurationLabel,
        class: 'shrink-0',
      }),
    )
  }
  return h('span', { class: 'inline-flex flex-nowrap items-center gap-1.5' }, children)
}

/** 列表展示用 MM-DD（去掉年） */
function formatMonthDay(value: string | null | undefined): string {
  const v = (value || '').trim()
  if (!v) return ''
  const datePart = v.slice(0, 10)
  if (datePart.length >= 10 && datePart[4] === '-' && datePart[7] === '-') {
    return datePart.slice(5)
  }
  return v
}

function formatDateFull(value: string | null | undefined): string {
  const v = (value || '').trim()
  return v ? v.slice(0, 10) : ''
}

function renderTransitTimeHeader() {
  return h('div', { class: 'leading-tight text-center' }, [
    h('div', '运输时间'),
    h('div', { class: 'text-[11px] font-normal text-zinc-400 whitespace-nowrap' }, '起运 - 到港 / 截止日'),
  ])
}

function renderTransitTimeCell(row: ShipmentSlaAlert) {
  const startMd = formatMonthDay(row.atd)
  const endMd = formatMonthDay(row.ata)
  const dueMd = formatMonthDay(row.dueDate)
  const parts = [startMd, endMd]
  const hasAny = parts.some(Boolean)

  const tipParts = [
    formatDateFull(row.atd) ? `起运 ${formatDateFull(row.atd)}` : '',
    formatDateFull(row.ata) ? `到港 ${formatDateFull(row.ata)}` : '',
    formatDateFull(row.dueDate) ? `截止 ${formatDateFull(row.dueDate)}` : '',
  ].filter(Boolean)
  const tip = tipParts.join(' · ')

  const rangeChildren: ReturnType<typeof h>[] = []
  if (!hasAny) {
    rangeChildren.push(h('span', { class: 'font-semibold text-slate-500' }, '—'))
  } else {
    parts.forEach((part, index) => {
      if (index > 0) {
        rangeChildren.push(
          h('span', { class: 'mx-0.5 font-semibold text-sky-300' }, '~'),
        )
      }
      rangeChildren.push(
        h('span', { class: 'font-semibold text-sky-700' }, part || '—'),
      )
    })
  }

  const body = h('div', { class: 'leading-tight' }, [
    h('div', { class: 'tabular-nums whitespace-nowrap' }, rangeChildren),
    dueMd
      ? h(
          'div',
          { class: 'text-xs font-semibold tabular-nums text-amber-600/90 whitespace-nowrap' },
          ['截止 ', h('span', { class: 'text-amber-700' }, dueMd)],
        )
      : null,
  ])

  if (!tip) return body
  return h(
    NTooltip,
    { placement: 'top' },
    {
      trigger: () => h('span', { class: 'inline-flex cursor-default' }, [body]),
      default: () => tip,
    },
  )
}

function renderDaysInTransitCell(row: ShipmentSlaAlert) {
  const total = row.totalDaysInTransit ?? row.daysInTransit
  const net = row.netDaysInTransit ?? total
  if (net == null && total == null) return '—'

  const exc = row.exceptionDurationLabel?.trim()
  const hadPastException = !row.exceptionCode?.trim() && exc && exc !== '—'
  const displayDays = net ?? total

  const body =
    exc && exc !== '—'
      ? h('span', { class: 'tabular-nums' }, [
          `${displayDays} 天 `,
          hadPastException
            ? h(
                NTooltip,
                { trigger: 'hover', showArrow: false },
                {
                  trigger: () =>
                    h('span', { class: 'cursor-default text-xs text-zinc-400' }, `(${exc})`),
                  default: () => '曾发生异常',
                },
              )
            : h('span', { class: 'text-xs text-zinc-400' }, `(${exc})`),
        ])
      : h('span', { class: 'tabular-nums' }, `${displayDays} 天`)

  if (total != null && exc && exc !== '—') {
    return h(
      NTooltip,
      { placement: 'top' },
      {
        trigger: () => h('span', { class: 'inline-flex cursor-default' }, [body]),
        default: () => `总运输天数 ${total} 天`,
      },
    )
  }
  return body
}

const shipmentNoColWidth = computed(() => {
  let maxLen = 10
  let hasException = false
  for (const row of items.value) {
    maxLen = Math.max(maxLen, (row.shipmentNo || '').length)
    if (row.exceptionCode) hasException = true
  }
  const textW = Math.ceil(maxLen * 7.5) + 21
  const copyW = 26
  const badgeW = hasException ? 30 : 0
  return Math.min(385, Math.max(220, textW + copyW + badgeW))
})

function sumTableColumnWidths(cols: DataTableColumns<ShipmentSlaAlert>): number {
  let total = 0
  for (const col of cols) {
    if (col.type === 'selection') {
      total += typeof col.width === 'number' ? col.width : 40
      continue
    }
    const w = 'width' in col ? col.width : undefined
    const minW = 'minWidth' in col ? col.minWidth : undefined
    if (typeof w === 'number') total += w
    else if (typeof minW === 'number') total += minW
  }
  return total
}

const columns = computed<DataTableColumns<ShipmentSlaAlert>>(() => [
  { type: 'selection', fixed: 'left', width: 40 },
  {
    title: '运单号',
    key: 'shipmentNo',
    width: shipmentNoColWidth.value,
    fixed: 'left',
    cellProps: () => ({ class: 'sla-td-shipment-no' }),
    render: (row) => renderShipmentNoCell(row),
  },
  { title: '国家', key: 'countryCode', width: 92, ellipsis: { tooltip: true }, render: row => countryLabel(row.countryCode) },
  { title: '客户', key: 'customer', width: 100, ellipsis: { tooltip: true } },
  {
    title: '渠道',
    key: 'channelCode',
    width: 120,
    render: (row) => row.channelNameZh || row.channelCode || '—',
  },
  {
    title: '承运商',
    key: 'carrierCode',
    width: 96,
    ellipsis: { tooltip: true },
    render: (row) => {
      const label = carrierDisplayLabel(row)
      if (!carrierVisible.value) return h('span', '***')
      const code = row.carrierCode?.trim()
      if (!code || label === code) return label
      return h(
        NTooltip,
        { placement: 'top' },
        {
          trigger: () => h('span', { class: 'cursor-default' }, label),
          default: () => code,
        },
      )
    },
  },
  {
    title: '明细状态',
    key: 'routeStatus',
    width: 120,
    align: 'center',
    ellipsis: { tooltip: true },
    render: (row) => renderRouteStatusCell(row),
  },
  {
    title: '入库时间',
    key: 'warehouseEntryTime',
    width: 88,
    align: 'center',
    render: (row) => {
      const md = formatMonthDay(row.warehouseEntryTime)
      if (!md) return '—'
      const full = formatDateFull(row.warehouseEntryTime)
      return h(
        NTooltip,
        { placement: 'top' },
        {
          trigger: () =>
            h('span', { class: 'cursor-default font-semibold tabular-nums text-zinc-800' }, md),
          default: () => full || md,
        },
      )
    },
  },
  {
    title: () => renderTransitTimeHeader(),
    key: 'transitTime',
    width: 132,
    align: 'center',
    render: (row) => renderTransitTimeCell(row),
  },
  {
    title: '已运输天数(异常天数)',
    key: 'daysInTransit',
    width: 108,
    align: 'center',
    render: (row) => renderDaysInTransitCell(row),
  },
  {
    title: () => renderOverdueDaysHeader(),
    key: 'overdueDays',
    width: 100,
    align: 'center',
    render: (row) => renderOverdueDaysCell(row),
  },
  {
    title: '时效状态',
    key: 'riskDue',
    width: 168,
    render: (row) => renderRiskDueCell(row),
  },
  {
    title: '轨迹',
    key: 'latestTracking',
    minWidth: 168,
    ellipsis: { tooltip: false },
    render: (row) => renderTrackingCell(row),
  },
  {
    title: '跟进状态',
    key: 'status',
    width: 108,
    fixed: 'right',
    render: (row) => renderStatusCell(row),
  },
  {
    title: '操作',
    key: 'actions',
    width: 112,
    fixed: 'right',
    align: 'center',
    render: (row) => renderActionsCell(row),
  },
])

const tableScrollX = computed(() => sumTableColumnWidths(columns.value) + 96)

watch(
  [
    filterRiskLevel,
    attentionTab,
    filterTimelinessStatus,
    filterStatus,
    filterChannels,
    filterCountry,
    filterCustomer,
    filterShowHistory,
  ],
  () => {
  if (route.name !== 'shipment-exceptions') return
  page.value = 1
  void router.replace({
    query: {
      riskLevel: filterRiskLevel.value,
      ...(attentionTab.value === 'manual' ? { view: 'manual' } : {}),
      ...(filterTimelinessStatus.value ? { timelinessStatus: filterTimelinessStatus.value } : {}),
      ...(filterStatus.value ? { status: filterStatus.value } : {}),
      ...(filterShowHistory.value ? { history: 'true' } : {}),
      ...(filterChannels.value.length ? { channelCode: filterChannels.value } : {}),
      ...(filterCountry.value ? { countryCode: filterCountry.value } : {}),
      ...(filterCustomer.value ? { customer: filterCustomer.value } : {}),
    },
  })
  load()
  },
)

watch(() => route.query, () => {
  if (route.name === 'shipment-exceptions') applyRouteQuery()
})

watch([page, pageSize], load)

let searchTimer: ReturnType<typeof setTimeout> | null = null
watch(search, () => {
  page.value = 1
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(load, 300)
})

onMounted(() => {
  applyRouteQuery()
  void load()
  void loadSummary()
  void loadDictTypes('country_code').catch(() => { /* 字典不可用时保留国家码表或原值 */ })
  void listCodeTableRows('country_codes', { activeOnly: true, limit: 500 })
    .then(({ items }) => {
      countryNames.value = new Map(items.filter(row => row.nameZh?.trim())
        .map(row => [row.code.trim().toUpperCase(), row.nameZh.trim()]))
    })
    .catch(() => { /* 码表不可用时仍可用国家字典 */ })
  void getShipmentFilterOptions()
    .then((opts) => {
      filterOptions.value = opts
      const m: Record<string, string> = {}
      for (const t of opts.exceptionTypes) {
        m[t.code] = t.nameZh
      }
      exceptionLabelByCode.value = m
    })
    .catch(() => {
      /* 异常类型标签可选 */
    })
})
useWorkspaceRefresh(() => { void load(); void loadSummary() })
</script>

<template>
  <div class="flex h-full min-h-0 w-full flex-col gap-2">
    <header class="sla-exceptions-header flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1">
      <h1 class="page-h2 shrink-0 whitespace-nowrap">异常跟踪</h1>
      <NTabs
        v-model:value="selectedAttentionTab"
        type="segment"
        size="small"
        class="risk-tabs"
        aria-label="异常跟踪分类"
        :theme-overrides="{ colorSegment: 'var(--color-border-subtle)', tabColorSegment: 'var(--color-panel)', tabTextColorSegment: 'var(--color-muted)', tabTextColorActiveSegment: 'var(--color-fg-emphasis)', tabTextColorHoverSegment: 'var(--color-fg)', tabBorderRadius: '6px', tabFontWeightActive: '600' }"
      >
        <NTab v-for="tab in attentionTabs" :key="tab.value" :name="tab.value">
          <span class="risk-tab-label" :class="`risk-tab-label--${tab.value}`">
            <span class="risk-tab-dot" aria-hidden="true" />
            <span>{{ tab.label }}</span>
            <span class="risk-tab-count" :title="tab.value === 'manual' ? '当前未关闭异常运单数' : '当前待办总数，不随下面的筛选变化'">{{ tab.count }}</span>
          </span>
        </NTab>
      </NTabs>
      <div v-if="attentionTab === 'transport'" class="ml-auto flex flex-wrap items-center gap-2">
        <NButton size="small" @click="router.push('/admin/attention-rules')">时效规则</NButton>
        <NButton type="primary" size="small" :loading="scanning" @click="runScan">
          <template #icon>
            <ScanBarcode class="h-4 w-4" :stroke-width="ICON_STROKE" aria-hidden="true" />
          </template>
          立即扫描
        </NButton>
      </div>
      <div v-else-if="manualPanel" class="ml-auto flex flex-wrap items-center gap-2">
        <NButton size="small" :loading="manualPanel.loading" :disabled="manualPanel.saving || manualPanel.scanning"
          @click="manualPanel.load()">刷新</NButton>
        <NButton size="small" :loading="manualPanel.exporting"
          :disabled="manualPanel.busy || manualPanel.saving || !manualPanel.count"
          @click="manualPanel.exportManual()">导出 Excel</NButton>
        <NButton type="primary" size="small" :loading="manualPanel.scanning"
          :disabled="manualPanel.saving || manualPanel.loading || syncingRoutes"
          title="扫描全部人工异常，生成到期跟进待办" @click="manualPanel.scanFollowups()">
          <template #icon><ScanBarcode class="h-4 w-4" :stroke-width="ICON_STROKE" aria-hidden="true" /></template>
          扫描跟进待办
        </NButton>
      </div>
    </header>
    <div class="sla-exceptions-filters shrink-0">
      <div class="sla-exceptions-filters__row">
        <template v-if="attentionTab === 'transport'">
          <NSelect
            v-model:value="filterTimelinessStatus"
            :options="timelinessStatusOptions"
            :render-label="renderTimelinessStatusSelectLabel"
            clearable
            placeholder="关注原因"
            class="sla-exceptions-filter-select sla-exceptions-filter-select--wide"
            size="small"
          />
          <NSelect
            v-model:value="filterStatus"
            :options="statusOptions"
            clearable
            placeholder="跟进状态"
            class="sla-exceptions-filter-select"
            size="small"
          />
        </template>
        <div v-if="attentionTab === 'manual' && manualPanel" class="manual-scopes" role="group" aria-label="跟进范围">
          <button v-for="item in manualPanel.scopes" :key="item.key" type="button"
            :aria-pressed="manualPanel.scope === item.key" @click="manualPanel.scope = item.key">
            {{ item.label }} <span>{{ item.count }}</span>
          </button>
        </div>
        <NSelect v-model:value="filterCountry" :options="countryOptions" clearable filterable
          :filter="(term, option) => [option.label, option.value].some(v => String(v).toLowerCase().includes(term.trim().toLowerCase()))"
          placeholder="国家" class="sla-exceptions-filter-select" size="small" />
        <NSelect v-model:value="filterCustomer" :options="customerOptions" clearable filterable
          placeholder="客户" class="sla-exceptions-filter-select sla-exceptions-filter-select--wide" size="small" />
        <NSelect v-model:value="filterChannels" :options="channelCodeOptions" multiple clearable filterable
          max-tag-count="responsive" placeholder="渠道（多选）" style="width: 14rem" size="small" />
        <template v-if="attentionTab === 'manual' && manualPanel">
          <NInput v-model:value="manualPanel.search" placeholder="运单号 / 客户 / 异常" size="small" clearable
            class="manual-search" />
          <span class="ml-auto whitespace-nowrap text-sm text-[var(--color-muted)]">共 {{ manualPanel.count }} 票</span>
        </template>
        <template v-if="attentionTab === 'transport'">
          <NInput
            v-model:value="search"
            clearable
            placeholder="运单号 / 客户"
            class="sla-exceptions-filter-search"
            size="small"
          />
          <NCheckbox v-model:checked="filterShowHistory" size="small" class="shrink-0 whitespace-nowrap">
            含已签收/历史
          </NCheckbox>
          <div class="ml-auto flex items-center gap-1 whitespace-nowrap text-sm text-[var(--color-muted)]">
            <NButton size="small" :loading="exporting" :disabled="loading || !total" @click="exportAlerts">导出 Excel</NButton>
            <span>当前列表 {{ total }} 条</span>
            <NPopover trigger="click" placement="bottom-end">
              <template #trigger>
                <NButton quaternary circle size="small" aria-label="查看关注分类说明">
                  <template #icon>
                    <CircleHelp class="h-4 w-4" :stroke-width="ICON_STROKE" aria-hidden="true" />
                  </template>
                </NButton>
              </template>
              <p class="max-w-64 whitespace-normal text-sm">{{ riskDescription }}已跟进只记录处理进度，仍保留在对应风险分类中。</p>
            </NPopover>
          </div>
        </template>
      </div>
    </div>
    <ManualExceptionsPanel ref="manualPanel" v-if="attentionTab === 'manual'" class="min-h-0 flex-1 overflow-auto"
      :country-label="countryLabel"
      :syncing-routes="syncingRoutes" @sync-routes="updateSelectedRoutes"
      @loaded="manualExceptionCount = $event"
      :country="filterCountry" :customer="filterCustomer" :channels="filterChannels" @open="openManualShipment" @copy="copyShipmentNos" />
    <template v-else>

    <div class="min-h-0 flex-1 overflow-hidden rounded-lg border border-[var(--color-border)]">
      <NDataTable
        v-model:checked-row-keys="checkedRowKeys"
        :row-key="rowKey"
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        flex-height
        class="sla-exceptions-table h-full"
        size="small"
        :scroll-x="tableScrollX"
      />
    </div>

    <div
      v-if="selectedCount > 0"
      class="sla-exceptions-selection-bar shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-2"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="sla-exceptions-selection-bar__label text-sm">
          已选
          <strong class="sla-exceptions-selection-bar__count">{{ selectedCount }}</strong>
          条（本页）
        </span>
        <NButton size="small" quaternary @click="clearSelection">取消选择</NButton>
      </div>
      <NSpace size="small">
        <NButton size="small" title="复制选中运单号（换行）" @click="copyShipmentNos(selectedShipmentNos)">
          复制单号
        </NButton>
        <NButton size="small" :loading="syncingRoutes" :disabled="loading || syncingTracking || batchSubmitting"
          title="仅更新选中运单的内部路由和明细状态，最多 200 票" @click="updateSelectedRoutes(selectedShipmentNos)">
          更新内部路由
        </NButton>
        <NButton
          size="small"
          :loading="syncingTracking"
          :disabled="syncingRoutes"
          title="含已签收，只更新运单大状态，保留原有路由和明细状态"
          @click="handleSyncSelectedInternal"
        >
          更新选中大状态
        </NButton>
        <NButton
          size="small"
          type="warning"
          :loading="batchSubmitting"
          :disabled="syncingRoutes || actionableSelectedRows.length === 0"
          @click="handleBatchFollowUp"
        >
          已跟进
        </NButton>
        <NButton
          size="small"
          :loading="batchSubmitting"
          :disabled="syncingRoutes || actionableSelectedRows.length === 0"
          @click="handleBatchResolve"
        >
          已解决
        </NButton>
        <NButton
          size="small"
          :loading="batchSubmitting"
          :disabled="syncingRoutes || actionableSelectedRows.length === 0"
          @click="handleBatchIgnore"
        >
          忽略
        </NButton>
      </NSpace>
    </div>



    <div class="flex shrink-0 justify-end">
      <NPagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :item-count="total"
        :page-sizes="[20, 50, 100]"
        show-size-picker
        size="small"
      />
    </div>
    </template>
    <ShipmentTrackingDrawer
      @signed="load"
      v-model:show="trackingDrawerShow"
      :shipment="trackingDrawerShipment"
      :initial-tab="trackingDrawerTab"
      :exception-label-by-code="exceptionLabelByCode"
      :route-status-label-by-code="routeStatusLabelByCode"
      @shipment-updated="handleTrackingDrawerShipmentUpdated"
    />
  </div>
</template>

<style scoped>
.risk-tabs {
  width: min(100%, 32rem);
  min-width: 0;
}

.risk-tabs :deep(.n-tabs-rail) {
  padding: 2px;
  border: 1px solid var(--color-border);
  border-radius: 8px;
}

.risk-tabs :deep(.n-tabs-tab) {
  min-height: 28px;
}

.risk-tabs :deep(.n-tabs-tab:focus-visible) {
  outline: 2px solid var(--color-accent-text);
  outline-offset: -2px;
  border-radius: 7px;
}

.risk-tab-label {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  white-space: nowrap;
}

.risk-tab-label--severe_overdue { --risk-tone: var(--tag-rose-fg); --risk-bg: var(--tag-rose-bg); }
.risk-tab-label--overdue { --risk-tone: var(--tag-orange-fg); --risk-bg: var(--tag-orange-bg); }
.risk-tab-label--warning_soon { --risk-tone: var(--tag-indigo-fg); --risk-bg: var(--tag-indigo-bg); }
.risk-tab-label--manual { --risk-tone: var(--tag-violet-fg); --risk-bg: var(--tag-violet-bg); }

.risk-tab-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--risk-tone);
  flex-shrink: 0;
}

.risk-tab-count {
  min-width: 26px;
  padding: 0 6px;
  border-radius: 999px;
  color: var(--risk-tone);
  background: var(--risk-bg);
  font-size: 12px;
  line-height: 18px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.sla-exceptions-header {
  container-type: inline-size;
}

@container (max-width: 51rem) {
  .risk-tabs { order: 1; width: 100%; }
}

@container (max-width: 23rem) {
  .risk-tab-label { flex-direction: column; gap: 2px; font-size: 12px; }
  .risk-tab-dot { display: none; }
  .risk-tab-count { min-width: 22px; padding-inline: 5px; font-size: 11px; }
}

.sla-exceptions-table :deep(.sla-timeliness-badge),
.sla-exceptions-filters :deep(.sla-timeliness-badge) {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 0 0.375rem;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.35rem;
  font-weight: 500;
  border: 1px solid transparent;
  white-space: nowrap;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--warning-soon) {
  color: #92400e;
  background: #fffbeb;
  border-color: #fde68a;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--overdue) {
  color: #c2410c;
  background: #fff7ed;
  border-color: #fdba74;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--severe) {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fecaca;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--warehouse) {
  color: #1d4ed8;
  background: #eff6ff;
  border-color: #bfdbfe;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--arrival) {
  color: #6d28d9;
  background: #f5f3ff;
  border-color: #ddd6fe;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--dest) {
  color: #0f766e;
  background: #f0fdfa;
  border-color: #99f6e4;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--delivery) {
  color: #475569;
  background: #f8fafc;
  border-color: #e2e8f0;
}

.sla-exceptions-table :deep(.sla-timeliness-badge--muted) {
  color: var(--color-fg-secondary, #52525b);
  background: var(--color-bg-muted, #f4f4f5);
  border-color: var(--color-border, #e4e4e7);
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--warning-soon) {
  color: #92400e;
  background: #fffbeb;
  border-color: #fde68a;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--overdue) {
  color: #c2410c;
  background: #fff7ed;
  border-color: #fdba74;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--severe) {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fecaca;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--warehouse) {
  color: #1d4ed8;
  background: #eff6ff;
  border-color: #bfdbfe;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--arrival) {
  color: #6d28d9;
  background: #f5f3ff;
  border-color: #ddd6fe;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--dest) {
  color: #0f766e;
  background: #f0fdfa;
  border-color: #99f6e4;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--delivery) {
  color: #475569;
  background: #f8fafc;
  border-color: #e2e8f0;
}

.sla-exceptions-filters :deep(.sla-timeliness-badge--muted) {
  color: var(--color-fg-secondary, #52525b);
  background: var(--color-bg-muted, #f4f4f5);
  border-color: var(--color-border, #e4e4e7);
}

/* 固定列：运单号左、跟进状态+操作右，避免右侧操作列挡住跟进状态 */
.sla-exceptions-table :deep(.n-data-table-tbody .n-data-table-td--fixed-left),
.sla-exceptions-table :deep(.n-data-table-tbody .n-data-table-td--fixed-right) {
  background-color: var(--n-td-color) !important;
  z-index: 3;
}

.sla-exceptions-table :deep(.n-data-table-th--fixed-left),
.sla-exceptions-table :deep(.n-data-table-th--fixed-right) {
  background-color: var(--n-th-color) !important;
  z-index: 4;
}

.sla-exceptions-table :deep(.n-data-table-td--fixed-left) {
  box-shadow: 6px 0 10px -6px rgb(0 0 0 / 0.35);
}

.sla-exceptions-table :deep(.n-data-table-td--fixed-right) {
  box-shadow: -6px 0 10px -6px rgb(0 0 0 / 0.35);
}

.sla-exceptions-table :deep(
    .n-data-table-tbody .n-data-table-tr:not(.n-data-table-tr--summary):hover > .n-data-table-td
  ) {
  background-color: var(--n-td-color-hover) !important;
}

.sla-exceptions-table :deep(
    .n-data-table-tbody
      .n-data-table-tr:not(.n-data-table-tr--summary):hover
      > .n-data-table-td--fixed-left
  ),
.sla-exceptions-table :deep(
    .n-data-table-tbody
      .n-data-table-tr:not(.n-data-table-tr--summary):hover
      > .n-data-table-td--fixed-right
  ) {
  background-color: var(--n-td-color-hover) !important;
}

.sla-exceptions-table :deep(.sla-td-shipment-no) {
  padding-right: 10px !important;
}

.sla-exceptions-table :deep(.sla-row-action-trigger) {
  max-width: 100%;
}

.sla-exceptions-table :deep(.sla-row-action-trigger__chevron) {
  opacity: 0.65;
}

.sla-exceptions-table :deep(.shipment-status-badge) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  max-width: 100%;
  padding: 0.1rem 0.35rem;
  border-radius: 0.2rem;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.25;
  white-space: nowrap;
}

.sla-exceptions-table :deep(.shipment-status-badge--default) {
  color: var(--tag-default-fg);
  background: var(--tag-default-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--warning) {
  color: var(--tag-warning-fg);
  background: var(--tag-warning-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--success) {
  color: var(--tag-success-fg);
  background: var(--tag-success-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--error) {
  color: var(--tag-error-fg);
  background: var(--tag-error-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--sky) {
  color: var(--tag-sky-fg);
  background: var(--tag-sky-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--teal) {
  color: var(--tag-teal-fg);
  background: var(--tag-teal-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--indigo) {
  color: var(--tag-indigo-fg);
  background: var(--tag-indigo-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--violet) {
  color: var(--tag-violet-fg);
  background: var(--tag-violet-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--cyan) {
  color: var(--tag-cyan-fg);
  background: var(--tag-cyan-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--orange) {
  color: var(--tag-orange-fg);
  background: var(--tag-orange-bg);
}

.sla-exceptions-table :deep(.shipment-status-badge--rose) {
  color: var(--tag-rose-fg);
  background: var(--tag-rose-bg);
}

.sla-exceptions-table :deep(.sla-overdue-days) {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  white-space: nowrap;
}

.sla-exceptions-table :deep(.sla-overdue-days--severe) {
  color: #d0021b;
}

.sla-exceptions-table :deep(.sla-overdue-days--overdue) {
  color: #fa6400;
}

.sla-exceptions-table :deep(.sla-overdue-days--ahead) {
  color: #16a34a;
}

.sla-exceptions-table :deep(.sla-overdue-days--due) {
  color: #f7b500;
}

.sla-follow-tabs {
  flex-shrink: 0;
}

.sla-exceptions-selection-bar {
  border: 1px solid color-mix(in srgb, var(--color-accent-text) 28%, var(--color-border));
  background: color-mix(in srgb, var(--color-accent-text) 6%, transparent);
}

.sla-exceptions-selection-bar__label {
  color: var(--color-muted);
}

.sla-exceptions-selection-bar__count {
  color: var(--color-text);
}

.sla-exceptions-filters {
  min-width: 0;
}

.sla-exceptions-filters__row {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.sla-exceptions-filters__row > * {
  flex: 0 0 auto;
}

.sla-exceptions-filters__row > .manual-scopes {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
  max-width: 100%;
  padding-right: 8px;
  border-right: 1px solid var(--color-border);
}

.manual-scopes button {
  cursor: pointer;
  border-radius: 6px;
  padding: 5px 9px;
  color: var(--color-muted);
  font-size: 13px;
  line-height: 18px;
  white-space: nowrap;
}

.manual-scopes button:hover {
  background: var(--color-border-subtle);
}

.manual-scopes button[aria-pressed="true"] {
  color: var(--tag-violet-fg);
  background: var(--tag-violet-bg);
  font-weight: 600;
}

.manual-scopes span {
  font-variant-numeric: tabular-nums;
}

.sla-exceptions-filters__row > .manual-search {
  flex: 1 1 12rem;
  max-width: 21rem;
  min-width: 10rem;
}

.sla-exceptions-filter-select {
  width: 7.25rem;
  min-width: 6.5rem;
}

.sla-exceptions-filter-select--wide {
  width: 10.5rem;
  min-width: 9rem;
}

.sla-exceptions-filter-search {
  width: 11rem;
  min-width: 9rem;
}

.sla-tracking-btn:hover {
  background: color-mix(in srgb, var(--color-accent-text) 8%, transparent);
}

.sla-tracking-time {
  color: var(--color-muted);
}

.sla-tracking-desc {
  color: var(--color-text);
}

.sla-exceptions-table :deep(.sla-shipment-no-cell) {
  display: inline-flex;
  align-items: center;
  gap: 0.125rem;
  flex-shrink: 0;
  white-space: nowrap;
}

.sla-exceptions-table :deep(.sla-shipment-no-copy-btn) {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  border: none;
  border-radius: 0.375rem;
  padding: 0;
  background: transparent;
  color: var(--color-muted);
  cursor: pointer;
  opacity: 0;
  transition:
    opacity 0.15s ease,
    background-color 0.15s ease,
    color 0.15s ease;
}

.sla-exceptions-table :deep(.n-data-table-tr:hover .sla-shipment-no-copy-btn),
.sla-exceptions-table :deep(.sla-shipment-no-copy-btn:focus-visible) {
  opacity: 1;
}

.sla-exceptions-table :deep(.sla-shipment-no-copy-btn:hover) {
  background: var(--color-btn-ghost-bg);
  color: var(--color-fg);
}
</style>
