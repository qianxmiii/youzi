<script setup lang="ts">
import { useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import {
  NButton,
  NCheckbox,
  NDataTable,
  NDatePicker,
  NDrawer,
  NDrawerContent,
  NInput,
  NInputNumber,
  NPagination,
  NPopover,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSpace,
  NTag,
  NTooltip,
  useDialog,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { buildChannelSelectOptions } from '@/utils/channelFilterOptions'
import { Copy } from 'lucide-vue-next'
import { computed, defineComponent, h, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import ShipmentTrackingDrawer from '@/components/shipments/ShipmentTrackingDrawer.vue'
import {
  batchCreatePaymentReminderFollowups,
  createPaymentReminderFollowup,
  exportPaymentRemindersExcel,
  listPaymentReminderFollowups,
  listPaymentReminders,
  setPaymentCollectionTerm,
  type FollowupPlan,
  type PaymentCustomerGroup,
  type PaymentReminderFollowup,
  type PaymentReminderItem,
  type PaymentReminderScope,
} from '@/api/paymentReminders'
import { batchUpdateShipments, getShipment, getShipmentFilterOptions, syncShipmentsFromDps } from '@/api/shipments'
import {
  PAYMENT_FOLLOWUP_STATUS_OPTIONS,
  PAYMENT_REMINDER_TYPE_OPTIONS,
  SETTLEMENT_METHOD_FILTER_OPTIONS,
  paymentReminderDueHint,
  paymentReminderTypeLabel,
  settlementMethodLabel,
} from '@/constants/paymentReminders'
import { ICON_STROKE } from '@/constants/icons'
import { resolveShipmentListStatusDisplay } from '@/constants/shipmentRouteStatus'
import { SHIPMENT_STATUS_LABEL_ZH, shipmentListPathForStatus } from '@/constants/shipmentWorkspace'
import { usePendingPaymentReminderCount } from '@/composables/usePendingPaymentReminderCount'
import { formatAbsoluteDateTime, formatRelativeTime } from '@/utils/formatDateTime'
import { hasEffectiveInternalTracking } from '@/utils/internalTracking'
import type { Shipment } from '@/types/shipment'

const message = useMessage()
const dialog = useDialog()
const router = useRouter()
const route = router.currentRoute.value
const { refreshPendingPaymentReminderCount } = usePendingPaymentReminderCount()

const SCOPE_VALUES: PaymentReminderScope[] = [
  'followup_due',
  'monthly',
  'todo',
  'all_unpaid',
  'upcoming_7_days',
  'today',
  'overdue',
  'missing_rule',
  'missing_date',
]

function applyRouteScope() {
  const q = route.query.scope
  const raw = Array.isArray(q) ? q[0] : q
  const text = String(raw || '').trim() as PaymentReminderScope
  if (SCOPE_VALUES.includes(text)) {
    scope.value = text
  }
}

const loading = ref(false)
const exporting = ref(false)
const batchSubmitting = ref(false)
const syncingDps = ref(false)
const items = ref<PaymentReminderItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const checkedRowKeys = ref<string[]>([])
const scopeCounts = ref<Record<string, number>>({})
const overdueTotal = ref(0)
const scopeTabs = [
  { key: 'todo', label: '待催' }, { key: 'followup_due', label: '跟进到期' }, { key: 'overdue', label: '已逾期' },
  { key: 'monthly', label: '月结' }, { key: 'all_unpaid', label: '全部未付' },
]
const byCustomer = ref(false)
const groups = ref<PaymentCustomerGroup[]>([])
const groupPage = ref(1)
const detailCustomer = ref<string | null>(null)
const groupSize = 30
const groupRows = computed(() => groups.value.slice((groupPage.value - 1) * groupSize, groupPage.value * groupSize))
const receivablePendingCount = ref(0)
const rankTotal = ref<number | null>(null)


const scope = ref<PaymentReminderScope>('todo')
const filterCustomer = ref<string | null>(null)
const filterChannel = ref<string | null>(null)
const channelOptions = ref<ReturnType<typeof buildChannelSelectOptions>>([])
const filterChannelCategory = ref<string | null>(null)
const filterSettlementMethod = ref<string | null>(null)
const filterReminderType = ref<string | null>(null)
const filterFollowupStatus = ref<'unfollowed' | 'followed' | null>(null)
const entryFrom = ref<string | null>(null)
const entryTo = ref<string | null>(null)
const entryQuery = computed(() => ({
  entryFrom: entryFrom.value || undefined,
  entryTo: entryTo.value || undefined,
}))
const loadType = ref('lcl')
const loadOptions = [
  { label: '全部装载', value: 'all' }, { label: '拼箱', value: 'lcl' }, { label: '整柜', value: 'fcl' },
]
const extraFields = [
  { key: 'customerNo', label: '客户单号' }, { key: 'refShipmentNo', label: '关联单号' },
  { key: 'channelCode', label: '渠道' }, { key: 'statusCode', label: '运单状态' },
  { key: 'baseDate', label: '关键日期' },
]
const shown = ref(localStorage.getItem('payment.extraColumns')?.split(',').filter(Boolean) ?? ['channelCode'])
watch(shown, value => localStorage.setItem('payment.extraColumns', value.join(',')))
const filterLargeAmount = ref(false)
const filterReceivablePending = ref(false)
const sortByReceivable = ref(false)
const moreCount = computed(() => [filterChannelCategory.value, filterReminderType.value,
  filterLargeAmount.value, filterReceivablePending.value].filter(Boolean).length)
const search = ref(typeof route.query.shipmentNo === 'string' ? route.query.shipmentNo : '')
const LARGE_RECEIVABLE = 10000

const customerOptions = ref<{ label: string; value: string }[]>([])
const channelCategoryOptions = ref<{ label: string; value: string }[]>([])

const followupDrawerShow = ref(false)
const followupLoading = ref(false)
const followupShipment = ref<PaymentReminderItem | null>(null)
const followupItems = ref<PaymentReminderFollowup[]>([])

const trackingDrawerShow = ref(false)
const trackingDrawerShipment = ref<Shipment | null>(null)
const trackingDrawerTab = ref<'internal' | 'carrier'>('internal')

const selectedRows = computed(() =>
  items.value.filter((row) => checkedRowKeys.value.includes(row.shipmentId)),
)
const selectedCount = computed(() => selectedRows.value.length)
const selectedReceivableTotal = computed(() =>
  selectedRows.value.reduce((sum, row) => sum + (row.receivableCny ?? 0), 0),
)
const selectedMissingReceivable = computed(
  () => selectedRows.value.filter((row) => row.receivableCny == null).length,
)
const selectedWithReceivable = computed(
  () => selectedCount.value - selectedMissingReceivable.value,
)
const selectedShipmentNos = computed(() =>
  selectedRows.value.map((r) => displayShipmentNo(r)).filter(Boolean),
)

/** DPS 更新必须用真实运单号（非整柜展示用的提单号） */
const selectedRealShipmentNos = computed(() =>
  selectedRows.value.map((r) => (r.shipmentNo || '').trim()).filter(Boolean),
)

function rowKey(row: PaymentReminderItem) {
  return row.shipmentId
}

function isFclRow(row: PaymentReminderItem) {
  return Boolean(row.isFcl)
}

/** 整柜：运单号列展示提单号；否则运单号 */
function displayShipmentNo(row: PaymentReminderItem) {
  if (isFclRow(row)) {
    return (row.billOfLadingNo || '').trim() || (row.shipmentNo || '').trim()
  }
  return (row.shipmentNo || '').trim()
}

/** 整柜：客户单号列展示柜号；否则客户单号 */
function displayCustomerNo(row: PaymentReminderItem) {
  if (isFclRow(row)) {
    return (row.containerNo || '').trim()
  }
  return (row.customerNo || '').trim()
}

function syncSelectionWithItems() {
  const visible = new Set(items.value.map((row) => row.shipmentId))
  checkedRowKeys.value = checkedRowKeys.value.filter((id) => visible.has(id))
}

function clearSelection() {
  checkedRowKeys.value = []
}

function reminderQuery(extra?: { limit?: number; offset?: number }) {
  return {
    scope: scope.value,
    customer: (detailCustomer.value ?? filterCustomer.value) || undefined,
    customerMissing: detailCustomer.value === '',
    channelCode: filterChannel.value || undefined,
    channelCategory: filterChannelCategory.value || undefined,
    settlementMethod: filterSettlementMethod.value || undefined,
    reminderType: filterReminderType.value || undefined,
    followupStatus: filterFollowupStatus.value || undefined,
    search: search.value.trim() || undefined,
    ...entryQuery.value,
    includeFcl: loadType.value === 'all',
    fclOnly: loadType.value === 'fcl',
    minReceivable: filterLargeAmount.value ? LARGE_RECEIVABLE : undefined,
    receivablePending: filterReceivablePending.value || undefined,
    sortBy: sortByReceivable.value ? ('receivable' as const) : undefined,
    ...extra,
  }
}

function openCustomer(name: string) {
  if (loading.value) return
  detailCustomer.value = name
  byCustomer.value = false
}

function switchView(grouped: boolean) {
  detailCustomer.value = null
  byCustomer.value = grouped
}

let listRevision = 0
async function load() {
  const revision = ++listRevision
  loading.value = true
  try {
    const res = await listPaymentReminders(
      {
        ...reminderQuery({ limit: byCustomer.value ? 1 : pageSize.value, offset: (page.value - 1) * pageSize.value }),
        includeGroups: byCustomer.value,
      },
    )
    if (revision !== listRevision) return
    if (page.value > 1 && !res.items.length) {
      page.value = Math.max(1, Math.ceil(res.total / pageSize.value))
      return
    }
    scopeCounts.value = res.scopeCounts
    receivablePendingCount.value = res.ranking.pendingCount
    rankTotal.value = res.ranking.totalReceivable
    overdueTotal.value = res.ranking.overdueReceivable
    if (byCustomer.value) {
      groups.value = res.ranking.groups ?? []
      groupPage.value = Math.min(groupPage.value, Math.max(1, Math.ceil(groups.value.length / groupSize)))
    }
    items.value = byCustomer.value ? [] : res.items
    total.value = res.total
    syncSelectionWithItems()
  } catch (e) {
    if (revision !== listRevision) return
    groups.value = []
    items.value = []
    total.value = 0
    scopeCounts.value = {}
    rankTotal.value = null
    overdueTotal.value = receivablePendingCount.value = 0
    clearSelection()
    message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (revision === listRevision) loading.value = false
  }
}

async function reloadAfterMutation() {
  await Promise.all([load(), refreshPendingPaymentReminderCount()])
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

async function handleExport() {
  exporting.value = true
  try {
    const blob = await exportPaymentRemindersExcel(
      reminderQuery({
        limit: Math.min(total.value || 10_000, 10_000),
        offset: 0,
      }),
    )
    const ts = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '').slice(0, 14)
    downloadBlob(blob, `催款列表导出_${ts}.xlsx`)
    message.success(`已导出 ${total.value} 条（当前筛选）`)
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

async function loadFilterOptions() {
  try {
    const opts = await getShipmentFilterOptions()
    customerOptions.value = (opts.customers || []).map((c) => ({ label: c, value: c }))
    channelOptions.value = buildChannelSelectOptions(opts.channels, opts.channelCodes)
    channelCategoryOptions.value = (opts.channelCategories || []).map((c) => ({ label: c, value: c }))
  } catch {
    customerOptions.value = []
  }
}

function onScopeTabChange(value: string) {
  scope.value = (value || 'todo') as PaymentReminderScope
}

function promptNote(title: string, rows: PaymentReminderItem[], onConfirm: (note: string, plan: FollowupPlan) => Promise<void>) {
  const note = ref('')
  const commonDate = (key: keyof FollowupPlan) => {
    const first = rows[0]?.[key]
    return first && rows.every(row => row[key] === first) ? tsFromYmd(first) : null
  }
  const next = ref<number | null>(commonDate('nextFollowupDate'))
  const promise = ref<number | null>(commonDate('promisedPaymentDate'))
  const mixed = new Set(rows.map(row => row.nextFollowupDate)).size > 1 ||
    new Set(rows.map(row => row.promisedPaymentDate)).size > 1
  const picker = (label: string, field: typeof next) => h('div', { class: 'flex flex-col gap-1' }, [
    h('span', { class: 'text-xs text-[var(--color-muted)]' }, label),
    h(NDatePicker, {
      type: 'date', clearable: true, size: 'small', placeholder: '选择日期', value: field.value,
      onUpdateValue: (v: number | null) => { field.value = v },
    }),
  ])
  let saving = false
  dialog.create({
    title,
    content: () => h('div', { class: 'flex flex-col gap-3' }, [
      h(NInput, {
        type: 'textarea', placeholder: '催款备注', autosize: { minRows: 2, maxRows: 5 },
        value: note.value, onUpdateValue: (v: string) => { note.value = v },
      }),
      mixed && h('span', { class: 'text-xs text-amber-600' }, '原计划不同，本次日期统一应用，留空会清除对应提醒。'),
      h('div', { class: 'grid grid-cols-2 gap-2' }, [
        picker('下次跟进', next), picker('承诺付款日', promise),
      ]),
      h('div', { class: 'flex gap-2' }, [1, 3, 7].map(days =>
        h(NButton, { size: 'tiny', onClick: () => {
          next.value = tsFromYmd(addDaysYmd(ymdFromTs(Date.now()), days))
        } }, () => days === 1 ? '明天跟进' : days + ' 天后跟进'),
      )),
    ]),
    positiveText: '确认', negativeText: '取消',
    onPositiveClick: async () => {
      if (saving) return false
      saving = true
      try {
        await onConfirm(note.value.trim(), {
          nextFollowupDate: next.value == null ? null : ymdFromTs(next.value),
          promisedPaymentDate: promise.value == null ? null : ymdFromTs(promise.value),
        })
      } catch (e) {
        message.error(e instanceof Error ? e.message : '跟进失败')
        return false
      } finally {
        saving = false
      }
    },
  })
}

async function handleFollowup(row: PaymentReminderItem) {
  promptNote(`记录跟进 · ${row.shipmentNo}`, [row], async (note, plan) => {
    await createPaymentReminderFollowup(row.shipmentId, note, plan)
    message.success('已记录跟进')
    await reloadAfterMutation()
  })
}

async function handleBatchFollowup() {
  const rows = selectedRows.value
  if (!rows.length) {
    message.warning('请先勾选运单')
    return
  }
  promptNote(`批量跟进（${rows.length} 票）`, rows, async (note, plan) => {
    batchSubmitting.value = true
    try {
      const res = await batchCreatePaymentReminderFollowups(
        rows.map((r) => r.shipmentId),
        note, plan,
      )
      message.success(`已跟进 ${res.created} 条${res.failed ? `，失败 ${res.failed} 条` : ''}`)
      clearSelection()
      await reloadAfterMutation()
    } finally {
      batchSubmitting.value = false
    }
  })
}

async function markPaid(ids: string[]) {
  if (!ids.length) return
  batchSubmitting.value = true
  try {
    const res = await batchUpdateShipments(ids, { paymentStatus: 'PAID' })
    const failCount = res.skipped.length + res.errors.length
    message.success(`已标记付款 ${res.updated ?? 0} 条${failCount ? `，失败 ${failCount} 条` : ''}`)
    clearSelection()
    await reloadAfterMutation()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '标记已付款失败')
  } finally {
    batchSubmitting.value = false
  }
}

function handleMarkPaid(row: PaymentReminderItem) {
  dialog.warning({
    title: '标记已付款',
    content: `确认将运单 ${row.shipmentNo} 标记为已付款？`,
    positiveText: '确认',
    negativeText: '取消',
    onPositiveClick: () => markPaid([row.shipmentId]),
  })
}

const entryPresets = [
  { label: '今天', value: 'today' }, { label: '本月', value: 'month' },
  { label: '上月', value: 'previous' }, { label: '三个月前及以前', value: 'older' },
  { label: '不限日期', value: 'clear' },
]
function applyEntryPreset(key: string) {
  const now = new Date()
  const monthDay = (offset: number, day: number) =>
    ymdFromTs(new Date(now.getFullYear(), now.getMonth() + offset, day).getTime())
  const today = ymdFromTs(now.getTime())
  const ranges: Record<string, [string | null, string | null]> = {
    today: [today, today], month: [monthDay(0, 1), monthDay(1, 0)],
    previous: [monthDay(-1, 1), monthDay(0, 0)], older: [null, monthDay(-2, 0)], clear: [null, null],
  }
  const [start, end] = ranges[key]
  entryFrom.value = start
  entryTo.value = end
}

function ymdFromTs(ts: number) {
  const d = new Date(ts)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function addDaysYmd(ymd: string, days: number) {
  const [year, month, day] = ymd.split('-').map(Number)
  const date = new Date(year, month - 1, day)
  date.setDate(date.getDate() + days)
  return ymdFromTs(date.getTime())
}

function tsFromYmd(ymd: string) {
  const [year, month, day] = ymd.split('-').map(Number)
  return new Date(year, month - 1, day).getTime()
}

function diffDays(fromYmd: string, toYmd: string) {
  return Math.round((tsFromYmd(toYmd) - tsFromYmd(fromYmd)) / 86400000)
}

function openCollectionTermDialog() {
  const rows = selectedRows.value
  if (!rows.length) {
    message.warning('请先勾选运单')
    return
  }
  const startTs = ref<number | null>(Date.now())
  const termDays = ref(21)
  const dueTs = ref<number | null>(tsFromYmd(addDaysYmd(ymdFromTs(Date.now()), 21)))
  const advanceDays = ref(7)

  function syncDueFromDays() {
    if (startTs.value == null) return
    const days = Math.trunc(Number(termDays.value))
    if (!Number.isFinite(days)) return
    dueTs.value = tsFromYmd(addDaysYmd(ymdFromTs(startTs.value), days))
  }

  function syncDaysFromDue() {
    if (startTs.value == null || dueTs.value == null) return
    termDays.value = diffDays(ymdFromTs(startTs.value), ymdFromTs(dueTs.value))
  }

  const Picker = defineComponent({
    setup() {
      return () => {
        const advance = Math.max(0, Math.trunc(Number(advanceDays.value)) || 0)
        const start = startTs.value == null ? '' : ymdFromTs(startTs.value)
        const due = dueTs.value == null ? '' : ymdFromTs(dueTs.value)
        const remind = due ? addDaysYmd(due, -advance) : ''
        return h('div', { class: 'flex flex-col gap-3 text-sm' }, [
          h('p', `选中 ${rows.length} 票。账期天数和收款截止日会互相换算。`),
          h('label', { class: 'flex flex-col gap-1' }, [
            '收款起算日',
            h(NDatePicker, {
              type: 'date',
              value: startTs.value,
              'onUpdate:value': (value: number | null) => {
                startTs.value = value
                syncDueFromDays()
              },
            }),
          ]),
          h('label', { class: 'flex flex-col gap-1' }, [
            '账期天数',
            h(NInputNumber, {
              value: termDays.value,
              min: 1,
              max: 3650,
              'onUpdate:value': (value: number | null) => {
                termDays.value = value ?? 1
                syncDueFromDays()
              },
            }),
          ]),
          h('label', { class: 'flex flex-col gap-1' }, [
            '收款截止日',
            h(NDatePicker, {
              type: 'date',
              value: dueTs.value,
              'onUpdate:value': (value: number | null) => {
                dueTs.value = value
                syncDaysFromDue()
              },
            }),
          ]),
          h('label', { class: 'flex flex-col gap-1' }, [
            '提前几天进入待催',
            h(NInputNumber, {
              value: advanceDays.value,
              min: 0,
              max: 365,
              'onUpdate:value': (value: number | null) => {
                advanceDays.value = value ?? 0
              },
            }),
          ]),
          h('p', due && start ? `应付款日 ${due}，${remind} 起进入待催` : '请选择收款起算日和截止日'),
        ])
      }
    },
  })
  dialog.create({
    title: '设置收款日',
    content: () => h(Picker),
    positiveText: '确认',
    negativeText: '取消',
    onPositiveClick: async () => {
      if (startTs.value == null || dueTs.value == null) {
        message.warning('请选择收款起算日和截止日')
        return false
      }
      const term = diffDays(ymdFromTs(startTs.value), ymdFromTs(dueTs.value))
      const advance = Math.trunc(Number(advanceDays.value))
      if (!Number.isFinite(term) || term < 1 || term > 3650) {
        message.warning('截止日须晚于起算日，且不超过 3650 天')
        return false
      }
      if (!Number.isFinite(advance) || advance < 0 || advance > 365) {
        message.warning('提前提醒天数须在 0 到 365 天')
        return false
      }
      try {
        const res = await setPaymentCollectionTerm(
          rows.map((row) => row.shipmentId),
          ymdFromTs(startTs.value),
          term,
          advance,
        )
        message.success(`已设置 ${res.updated} 票收款日`)
        clearSelection()
        await reloadAfterMutation()
      } catch (e) {
        message.error(e instanceof Error ? e.message : '设置收款日失败')
        return false
      }
    },
  })
}

function handleBatchMarkPaid() {
  const rows = selectedRows.value
  if (!rows.length) {
    message.warning('请先勾选运单')
    return
  }
  dialog.warning({
    title: '批量标记已付款',
    content: `${detailCustomer.value === null ? '' : (detailCustomer.value || '未填客户') + ' · '}确认将选中的 ${rows.length} 票标记为已付款？已知应收 ¥${formatReceivable(selectedReceivableTotal.value)}${selectedMissingReceivable.value ? '，另有 ' + selectedMissingReceivable.value + ' 票未记应收' : ''}`,
    positiveText: '确认',
    negativeText: '取消',
    onPositiveClick: () => markPaid(rows.map((r) => r.shipmentId)),
  })
}

async function openFollowupHistory(row: PaymentReminderItem) {
  followupShipment.value = row
  followupDrawerShow.value = true
  followupLoading.value = true
  try {
    const res = await listPaymentReminderFollowups(row.shipmentId)
    followupItems.value = res.items
  } catch (e) {
    message.error(e instanceof Error ? e.message : '加载跟进记录失败')
    followupItems.value = []
  } finally {
    followupLoading.value = false
  }
}

async function copySelectedShipmentNos() {
  const nos = selectedShipmentNos.value
  if (!nos.length) {
    message.warning('请先勾选运单')
    return
  }
  try {
    await navigator.clipboard.writeText(nos.join('\n'))
    message.success(`已复制 ${nos.length} 个号码`)
  } catch {
    message.error('复制失败，请检查浏览器权限')
  }
}

async function handleSyncSelectedFromDps() {
  if (!selectedRows.value.length) {
    message.warning('请先勾选运单')
    return
  }
  const nos = selectedRealShipmentNos.value
  if (!nos.length) {
    message.warning('所选运单无有效运单号')
    return
  }
  syncingDps.value = true
  try {
    const res = await syncShipmentsFromDps(nos)
    if (res.skipped) {
      message.warning(res.reason || 'DPS 更新已跳过')
      return
    }
    if (res.error) {
      message.error(res.error)
      return
    }
    let text = `DPS 更新：新增 ${res.created}，更新 ${res.updated}`
    if (res.unchanged) text += `，无变化 ${res.unchanged}`
    if (res.failed) text += `，失败 ${res.failed}`
    if (res.notFound) text += `，DPS 未返回 ${res.notFound}`
    message.success(text)
    clearSelection()
    await reloadAfterMutation()
  } catch (e) {
    message.error(e instanceof Error ? e.message : 'DPS 更新失败')
  } finally {
    syncingDps.value = false
  }
}

async function copyRowShipmentNo(row: PaymentReminderItem) {
  const sn = displayShipmentNo(row)
  if (!sn) return
  try {
    await navigator.clipboard.writeText(sn)
    message.success(isFclRow(row) ? '已复制提单号' : '已复制运单号')
  } catch {
    message.error('复制失败')
  }
}

function goShipmentList(row: PaymentReminderItem) {
  const shipmentNo = (row.shipmentNo || '').trim()
  if (!shipmentNo) return
  void router.push({
    path: shipmentListPathForStatus(row.statusCode),
    query: { shipmentNo },
  })
}

function formatTrackingTime(value: string | null | undefined): string {
  const text = (value || '').trim()
  if (!text) return '—'
  return formatAbsoluteDateTime(text) || text.slice(0, 16)
}

function shipmentStub(row: PaymentReminderItem): Shipment {
  return {
    id: row.shipmentId,
    shipmentNo: row.shipmentNo || '',
    customer: row.customer ?? null,
    channelCode: row.channelCode ?? null,
    channelNameZh: row.channelNameZh ?? null,
    statusCode: row.statusCode ?? null,
    latestTrackingTime: row.latestTrackingTime ?? null,
    latestTrackingDesc: row.latestTrackingDesc ?? null,
    trackingLogCount: 0,
    carrierLogCount: 0,
    createdTime: '',
    updatedTime: '',
  } as Shipment
}

async function openTrackingDrawer(row: PaymentReminderItem, tab: 'internal' | 'carrier' = 'internal') {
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
      latestTrackingTime: row.latestTrackingTime ?? null,
      latestTrackingDesc: row.latestTrackingDesc ?? '',
    }
  }
}

function renderTrackingCell(row: PaymentReminderItem) {
  const has = hasEffectiveInternalTracking(row)
  const time = formatTrackingTime(row.latestTrackingTime)
  const desc = (row.latestTrackingDesc || '').trim()
  const block = has
    ? h('div', { class: 'min-w-0 flex-1' }, [
        h('div', { class: 'payment-reminders-tracking-time text-xs tabular-nums leading-tight' }, time),
        h(
          'div',
          {
            class: 'payment-reminders-tracking-desc text-xs leading-snug truncate',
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
      class:
        'payment-reminders-tracking-btn w-full min-w-0 cursor-pointer rounded px-1 py-0.5 text-left transition-colors',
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

function renderStatusCell(row: PaymentReminderItem) {
  const { label, toneClass } = resolveShipmentListStatusDisplay({
    statusCode: row.statusCode,
    routeStatus: null,
    coarseStatusLabel: SHIPMENT_STATUS_LABEL_ZH,
  })
  return h('span', { class: ['shipment-status-badge', toneClass] }, label)
}

function formatReceivable(value: number | null | undefined) {
  if (value == null || Number.isNaN(value)) return '—'
  return value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function renderReceivable(value: number | null | undefined) {
  if (value == null || Number.isNaN(value)) {
    return h('span', { class: 'payment-receivable payment-receivable--empty' }, '—')
  }
  return h(
    'span',
    {
      class: [
        'payment-receivable',
        value >= LARGE_RECEIVABLE ? 'payment-receivable--large' : '',
      ],
    },
    formatReceivable(value),
  )
}

function renderSettlementBadge(row: PaymentReminderItem) {
  const key = (row.settlementMethod || '').trim().toUpperCase() || 'UNSET'
  const label = (row.settlementMethodLabel || '').trim() || settlementMethodLabel(row.settlementMethod)
  return h(
    'span',
    { class: ['settlement-badge', `settlement-badge--${key.toLowerCase()}`] },
    label,
  )
}

function reminderTagType(type: string): 'default' | 'info' | 'warning' | 'error' | 'success' {
  if (type === 'overdue') return 'error'
  if (type === 'today' || type === 'monthly') return 'warning'
  if (type === 'upcoming_7_days') return 'info'
  if (type === 'missing_rule' || type === 'missing_date') return 'default'
  return 'default'
}

function reminderDueSuffix(row: PaymentReminderItem): string {
  const hint = paymentReminderDueHint(row)
  return hint === '—' ? '' : hint
}

function renderReminderDueCell(row: PaymentReminderItem) {
  const rt = (row.reminderType || '').trim()
  if (!rt) return '—'
  const suffix = reminderDueSuffix(row)
  const dueHint = row.dueDate ? `应付 ${row.dueDate.slice(0, 10)}` : ''
  const title = [dueHint, suffix].filter(Boolean).join(' · ')
  return h(
    NTooltip,
    { disabled: !title },
    {
      trigger: () =>
        h('span', { class: 'inline-flex flex-wrap items-center gap-1' }, [
          h(
            NTag,
            { size: 'small', type: reminderTagType(rt), bordered: false },
            () => paymentReminderTypeLabel(rt),
          ),
          suffix
            ? h('span', { class: 'text-xs tabular-nums text-zinc-500 whitespace-nowrap' }, suffix)
            : null,
        ]),
      default: () => title || '—',
    },
  )
}

function followUpStatusLabel(row: PaymentReminderItem): string {
  const count = row.followupCount ?? 0
  if (count <= 0) return '未跟进'
  return `已跟进 · ${count}次`
}

function followUpTooltip(row: PaymentReminderItem): string | null {
  const count = row.followupCount ?? 0
  if (count <= 0 && !row.lastFollowupTime) return null
  const rel = row.lastFollowupTime ? formatRelativeTime(row.lastFollowupTime) : null
  const abs = rel?.absolute || row.lastFollowupTime || '—'
  const ago = rel?.relative || '刚刚'
  const note = (row.lastFollowupNote || '').trim()
  const lines = [`上次跟进：${abs}`, `${ago} · 共跟进 ${count || 1} 次`]
  if (note) lines.push(note)
  return lines.join('\n')
}

function renderFollowUpStatusCell(row: PaymentReminderItem) {
  const count = row.followupCount ?? 0
  const tag = h(
    NTag,
    {
      size: 'small',
      type: count > 0 ? 'info' : 'warning',
      bordered: false,
      class: count > 0 ? 'cursor-pointer' : undefined,
      onClick: count > 0 ? () => openFollowupHistory(row) : undefined,
    },
    () => followUpStatusLabel(row),
  )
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
  return tag
}

function renderShipmentNoCell(row: PaymentReminderItem) {
  const sn = displayShipmentNo(row) || '—'
  const copyLabel = isFclRow(row) ? '复制提单号' : '复制运单号'
  return h('span', { class: 'payment-reminders-shipment-no-cell' }, [
    h(
      'button',
      {
        type: 'button',
        class: 'text-left text-[var(--color-accent-text)] hover:underline shrink-0',
        onClick: () => goShipmentList(row),
      },
      sn,
    ),
    displayShipmentNo(row)
      ? h(
          NTooltip,
          { trigger: 'hover', showArrow: false },
          {
            trigger: () =>
              h(
                'button',
                {
                  type: 'button',
                  class: 'payment-reminders-shipment-no-copy-btn',
                  'aria-label': copyLabel,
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
            default: () => copyLabel,
          },
        )
      : null,
  ])
}

function renderCustomerCell(row: PaymentReminderItem) {
  const name = (row.customer || '').trim()
  if (!name) return '—'
  return h(
    'button',
    {
      type: 'button',
      class: 'payment-reminders-customer-link',
      title: '打开客户',
      onClick: () => {
        void router.push({ path: '/customers', query: { search: name } })
      },
    },
    name,
  )
}

const shipmentNoColWidth = computed(() => {
  let maxLen = 10
  for (const row of items.value) {
    maxLen = Math.max(maxLen, displayShipmentNo(row).length)
  }
  const textW = Math.ceil(maxLen * 7.5) + 21
  return Math.min(280, Math.max(148, textW + 26))
})

const allColumns = computed<DataTableColumns<PaymentReminderItem>>(() => [
  { type: 'selection', fixed: 'left', width: 40 },
  {
    title: '运单号',
    key: 'shipmentNo',
    width: shipmentNoColWidth.value,
    render: (row) => renderShipmentNoCell(row),
  },
  {
    title: '客户单号',
    key: 'customerNo',
    width: 120,
    ellipsis: { tooltip: true },
    render: (row) => displayCustomerNo(row) || '—',
  },
  {
    title: '关联单号',
    key: 'refShipmentNo',
    width: 140,
    ellipsis: { tooltip: true },
    render: (row) => (row.refShipmentNo || '').trim() || '—',
  },
  { title: '客户', key: 'customer', width: 104, ellipsis: { tooltip: true }, render: (row) => renderCustomerCell(row) },
  {
    title: '渠道',
    key: 'channelCode',
    width: 120,
    ellipsis: { tooltip: true },
    render: (row) => row.channelNameZh || row.channelCode || '—',
  },
  {
    title: '状态',
    key: 'statusCode',
    width: 88,
    align: 'center',
    render: (row) => renderStatusCell(row),
  },
  {
    title: '轨迹',
    key: 'latestTracking',
    minWidth: 140,
    ellipsis: { tooltip: false },
    render: (row) => renderTrackingCell(row),
  },
  {
    title: () => h(NButton, {
      text: true, size: 'small', type: sortByReceivable.value ? 'primary' : 'default',
      title: '按应收从高到低排序，再次点击恢复默认',
      onClick: () => { sortByReceivable.value = !sortByReceivable.value },
    }, () => sortByReceivable.value ? '应收 ↓' : '应收 ↕'),
    key: 'receivableCny',
    width: 100,
    align: 'right',
    render: (row) => renderReceivable(row.receivableCny),
  },
  {
    title: '结算方式',
    key: 'settlementMethod',
    width: 96,
    render: (row) => renderSettlementBadge(row),
  },
  {
    title: '关键日期',
    key: 'baseDate',
    width: 108,
    render: (row) => (row.baseDate ? row.baseDate.slice(0, 10) : '—'),
  },
  {
    title: '收款期限', key: 'reminderDue', width: 142,
    render: row => h('div', { class: 'flex flex-col gap-0.5' }, [
      renderReminderDueCell(row),
      row.promisedPaymentDate && h('span', {
        class: row.promiseOverdue ? 'text-xs text-red-600 font-semibold' : 'text-xs text-amber-600',
        title: row.promisedPaymentDate,
      }, (row.promiseOverdue ? '承诺未付 ' : '承诺付款 ') + row.promisedPaymentDate.slice(5)),
      row.dueDate && h('span', { class: 'text-xs text-[var(--color-muted)] tabular-nums' }, row.dueDate.slice(0, 10)),
    ]),
  },
  {
    title: '跟进', key: 'followupStatus', width: 148, fixed: 'right',
    render: row => h('div', { class: 'flex items-center gap-2' }, [
      h('div', { class: 'flex flex-col gap-0.5' }, [
        row.followupCount > 0 ? renderFollowUpStatusCell(row) : null,
        row.nextFollowupDate && h('span', { class: 'text-xs', title: row.nextFollowupDate },
          '跟进 ' + row.nextFollowupDate.slice(5)),
      ]),
      h(NButton, { size: 'tiny', type: row.followupCount ? 'default' : 'warning',
        quaternary: !!row.followupCount, onClick: () => handleFollowup(row) },
      () => row.followupCount ? '再跟进' : '记录跟进'),
    ]),
  },
  {
    title: '操作', key: 'actions', width: 84, fixed: 'right',
    render: row => h(NButton, { size: 'tiny', secondary: true, type: 'primary',
      onClick: () => handleMarkPaid(row) }, () => '确认收款'),
  },
])

const columns = computed(() => allColumns.value.filter(col =>
  !('key' in col) || !extraFields.some(f => f.key === col.key && !shown.value.includes(f.key)),
))
const tableWidth = computed(() => columns.value.reduce((sum, col) => sum + Number(col.width ?? 140), 0))

const groupColumns: DataTableColumns<PaymentCustomerGroup> = [
  {
    title: '客户', key: 'customer', minWidth: 155, ellipsis: { tooltip: true },
    render: row => h('button', {
      type: 'button', class: 'cursor-pointer font-semibold text-[var(--color-accent-text)] hover:underline',
      onClick: () => openCustomer(row.customer),
    }, row.customer || '未填客户'),
  },
  { title: '未付票数', key: 'shipmentCount', width: 88, align: 'right' },
  { title: '应收合计', key: 'total', width: 126, align: 'right',
    render: row => h('div', { class: 'flex flex-col gap-1' }, [
      renderReceivable(row.total || null),
      row.total > 0 && h('div', {
        class: 'flex h-1 overflow-hidden rounded-full bg-sky-400',
        title: '占应收 ' + (100 * row.total / (rankTotal.value || 1)).toFixed(1) + '% · 红色为逾期',
        style: { width: 100 * row.total / (rankTotal.value || 1) + '%', minWidth: '2px', marginLeft: 'auto' },
      }, [h('span', { class: 'bg-red-500', style: { width: 100 * row.overdue / row.total + '%' } })]),
    ]) },
  { title: '逾期金额', key: 'overdue', width: 126, align: 'right',
    render: row => row.overdue ? h('strong', { class: 'text-red-600' }, formatReceivable(row.overdue)) : '—' },
  { title: '最长逾期', key: 'maxOverdueDays', width: 94, align: 'right',
    render: row => row.maxOverdueDays ? row.maxOverdueDays + ' 天' : '—' },
  { title: '待更新', key: 'pendingCount', width: 90, align: 'center',
    render: row => row.pendingCount ? h(NTag, { size: 'small', type: 'warning', bordered: false }, () => row.pendingCount + ' 票') : '—' },
  { title: '最近跟进', key: 'lastFollowupTime', width: 118,
    render: row => h('div', { class: 'flex flex-col' }, [
      row.lastFollowupTime ? h('time', { title: row.lastFollowupTime }, row.lastFollowupTime.slice(0, 10)) : '未跟进',
      row.dueCount > 0 && h('span', { class: 'text-xs text-amber-600' }, '到期 ' + row.dueCount + ' 票'),
      row.brokenCount > 0 && h('span', { class: 'text-xs text-red-600' }, '承诺未付 ' + row.brokenCount + ' 票'),
    ]) },
  { title: '操作', key: 'detail', width: 92, fixed: 'right',
    render: row => h(NButton, { size: 'tiny', secondary: true, type: 'primary',
      onClick: () => openCustomer(row.customer) }, () => '查看明细') },
]

function resetFilters() {
  detailCustomer.value = null
  groupPage.value = 1
  search.value = ''
  filterCustomer.value = filterChannel.value = filterChannelCategory.value = filterSettlementMethod.value = null
  filterReminderType.value = filterFollowupStatus.value = null
  entryFrom.value = entryTo.value = null
  filterLargeAmount.value = filterReceivablePending.value = sortByReceivable.value = false
  loadType.value = 'lcl'
  scope.value = 'todo'
}

applyRouteScope()

const filters = [scope, entryFrom, entryTo, filterCustomer, filterChannel, filterChannelCategory, filterSettlementMethod,
  filterReminderType, filterFollowupStatus, loadType, filterLargeAmount, filterReceivablePending, sortByReceivable, search, pageSize]
watch(filters, () => { groupPage.value = 1 }, { flush: 'sync' })
const listFilters = [...filters, byCustomer, detailCustomer]
watch(listFilters, () => { page.value = 1 }, { flush: 'sync' })
watch([...listFilters, page], (_, previous, onCleanup) => {
  clearSelection()
  listRevision++
  loading.value = true
  const changedSearch = previous.length && previous[filters.indexOf(search)] !== search.value
  if (changedSearch && search.value) {
    const timer = setTimeout(load, 300)
    onCleanup(() => clearTimeout(timer))
  } else void load()
}, { immediate: true })

onMounted(loadFilterOptions)
useWorkspaceRefresh(load)
</script>

<template>
  <div class="flex h-full min-h-0 w-full flex-col gap-2">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <h1 class="page-h2">催款管理</h1>
        <NRadioGroup :value="scope" size="small" @update:value="onScopeTabChange">
          <NRadioButton v-for="tab in scopeTabs" :key="tab.key" :value="tab.key"
            :title="tab.key === 'todo' ? '日常待催，不含月结' : undefined">
            {{ tab.label }} <span class="tabular-nums">{{ scopeCounts[tab.key] ?? '—' }}</span>
          </NRadioButton>
          <NRadioButton v-if="!scopeTabs.some(t => t.key === scope)" :value="scope">
            {{ paymentReminderTypeLabel(scope) }} {{ total }}
          </NRadioButton>
        </NRadioGroup>
      </div>
      <div class="flex shrink-0 items-center gap-2">
        <NPopover v-if="!byCustomer" trigger="click" placement="bottom-end">
          <template #trigger><NButton size="small">列设置</NButton></template>
          <div class="flex flex-col gap-2">
            <NCheckbox v-for="field in extraFields" :key="field.key" :checked="shown.includes(field.key)"
              @update:checked="v => shown = v ? [...shown, field.key] : shown.filter(k => k !== field.key)">
              {{ field.label }}
            </NCheckbox>
          </div>
        </NPopover>
        <NButton size="small" :loading="loading" @click="reloadAfterMutation">刷新</NButton>
        <NButton size="small" :loading="exporting" :disabled="loading || total <= 0" @click="handleExport">
          导出运单
        </NButton>
      </div>
    </div>

    <div class="payment-reminders-filters panel shrink-0 px-3 py-2">
      <div class="payment-reminders-filters__row scrollbar-subtle">
        <div class="flex items-center gap-1">
          <NSelect :value="null" :options="entryPresets" placeholder="入库快捷"
            size="small" style="width: 108px" :consistent-menu-width="false" @update:value="applyEntryPreset" />
          <NDatePicker v-model:formatted-value="entryFrom" type="date" size="small" clearable
            value-format="yyyy-MM-dd" placeholder="入库起始" style="width: 132px"
            :is-date-disabled="(ts: number) => !!entryTo && ymdFromTs(ts) > entryTo" />
          <span class="text-xs text-[var(--color-muted)]">至</span>
          <NDatePicker v-model:formatted-value="entryTo" type="date" size="small" clearable
            value-format="yyyy-MM-dd" placeholder="入库截止" style="width: 132px"
            :is-date-disabled="(ts: number) => !!entryFrom && ymdFromTs(ts) < entryFrom" />
        </div>
        <NTag v-if="detailCustomer !== null" closable type="info" @close="detailCustomer = null">
          {{ detailCustomer || '未填客户' }}
        </NTag>
        <NSelect v-else
          v-model:value="filterCustomer"
          :options="customerOptions"
          clearable
          filterable
          placeholder="客户"
          class="payment-reminders-filter-select"
          size="small"
        />
        <NSelect
          v-model:value="filterChannel"
          :options="channelOptions"
          :filter="(term, option) => [option.label, option.value].some(v => String(v).toLowerCase().includes(term.toLowerCase().trim()))"
          clearable filterable placeholder="渠道" size="small" style="width: 150px"
        />
        <NSelect
          v-model:value="filterSettlementMethod"
          :options="[...SETTLEMENT_METHOD_FILTER_OPTIONS]"
          clearable
          placeholder="结算方式"
          class="payment-reminders-filter-select payment-reminders-filter-select--wide"
          size="small"
        />
        <NSelect
          v-model:value="filterFollowupStatus"
          :options="[...PAYMENT_FOLLOWUP_STATUS_OPTIONS]"
          clearable
          placeholder="跟进状态"
          class="payment-reminders-filter-select"
          size="small"
        />
        <NInput
          v-model:value="search"
          clearable
          type="textarea"
          :autosize="{ minRows: 1, maxRows: 3 }"
          placeholder="运单号 / 关联单号 / 客户订单号 / 货件号"
          title="支持部分匹配，可用逗号、分号、换行或 Excel 多列粘贴多个单号"
          class="payment-reminders-filter-search"
          size="small"
        />
        <NSelect v-model:value="loadType" size="small" :options="loadOptions" style="width: 108px" />
        <NPopover trigger="click" placement="bottom-end">
          <template #trigger>
            <NButton size="small" :type="moreCount ? 'primary' : 'default'" secondary>
              更多筛选{{ moreCount ? ' · ' + moreCount : '' }}
            </NButton>
          </template>
          <div class="grid w-48 gap-3 py-1">
            <NSelect
              v-model:value="filterChannelCategory"
              :options="channelCategoryOptions"
              clearable
              filterable
              placeholder="渠道大类"
              style="width: 100%"
              size="small"
            />
            <NSelect
              v-model:value="filterReminderType"
              :options="[...PAYMENT_REMINDER_TYPE_OPTIONS]"
              clearable
              placeholder="提醒类型"
              style="width: 100%"
              size="small"
            />
            <NCheckbox v-model:checked="filterLargeAmount" @update:checked="v => { if (v) filterReceivablePending = false }" size="small" class="shrink-0">
              1万以上
            </NCheckbox>
            <NCheckbox v-model:checked="filterReceivablePending" @update:checked="v => { if (v) filterLargeAmount = false }" size="small" class="shrink-0">
              应收待更新
            </NCheckbox>
          </div>
        </NPopover>
        <NButton size="small" quaternary @click="resetFilters">重置</NButton>
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-x-5 gap-y-1 px-1 text-sm tabular-nums">
      <NRadioGroup size="small" :value="byCustomer ? 'customers' : 'shipments'"
        @update:value="value => switchView(value === 'customers')">
        <NRadioButton value="shipments">按运单</NRadioButton>
        <NRadioButton value="customers">按客户</NRadioButton>
      </NRadioGroup>
      <NButton v-if="detailCustomer !== null" size="small" text type="primary" @click="switchView(true)">返回客户汇总</NButton>
      <span v-if="byCustomer">{{ groups.length }} 组</span>
      <span>当前 {{ total }} 票</span>
      <span>应收合计 <strong>¥{{ formatReceivable(rankTotal) }}</strong></span>
      <span>逾期金额 <strong class="text-red-600">¥{{ formatReceivable(overdueTotal) }}</strong></span>
      <span v-if="receivablePendingCount" class="text-amber-600">应收待更新 {{ receivablePendingCount }} 票</span>
    </div>
    <div class="min-h-0 flex-1 overflow-hidden rounded-lg border border-[var(--color-border)]">
      <NDataTable v-if="byCustomer" :columns="groupColumns" :data="groupRows" :loading="loading"
        :row-key="(row: PaymentCustomerGroup) => row.customer" :bordered="false" flex-height
        class="payment-customer-table h-full" size="small" :scroll-x="900" />
      <NDataTable v-else
        v-model:checked-row-keys="checkedRowKeys"
        :row-key="rowKey"
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        flex-height
        class="payment-reminders-table h-full"
        size="small"
        :scroll-x="tableWidth"
      />
    </div>

    <div
      v-if="selectedCount > 0"
      class="payment-reminders-selection-bar shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-2"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="payment-reminders-selection-bar__label text-sm">
          已选
          <strong class="payment-reminders-selection-bar__count">{{ selectedCount }}</strong>
          条（本页）
          <template v-if="selectedWithReceivable">
            ，应收合计
            <strong class="payment-reminders-selection-bar__money">{{ formatReceivable(selectedReceivableTotal) }}</strong>
          </template>
          <template v-if="selectedMissingReceivable">
            ，{{ selectedMissingReceivable }} 票未记应收
          </template>
        </span>
        <NButton size="small" quaternary @click="clearSelection">取消选择</NButton>
      </div>
      <NSpace size="small">
        <NButton size="small" @click="openCollectionTermDialog">设置收款日</NButton>
        <NButton size="small" title="复制选中运单号（换行）" @click="copySelectedShipmentNos">
          复制运单号
        </NButton>
        <NButton
          size="small"
          :loading="syncingDps"
          title="从 DPS shipment_queryByOrder 拉取并更新选中运单"
          @click="handleSyncSelectedFromDps"
        >
          更新选中运单
        </NButton>
        <NButton
          size="small"
          type="warning"
          :loading="batchSubmitting"
          @click="handleBatchFollowup"
        >
          已跟进
        </NButton>
        <NButton size="small" type="primary" :loading="batchSubmitting" @click="handleBatchMarkPaid">
          标记已付款
        </NButton>
      </NSpace>
    </div>

    <ShipmentTrackingDrawer
      @signed="load"
      v-model:show="trackingDrawerShow"
      :shipment="trackingDrawerShipment"
      :initial-tab="trackingDrawerTab"
      @shipment-updated="handleTrackingDrawerShipmentUpdated"
    />

    <NDrawer v-model:show="followupDrawerShow" :width="420" placement="right">
      <NDrawerContent
        :title="followupShipment ? `跟进记录 · ${followupShipment.shipmentNo}` : '跟进记录'"
        closable
      >
        <div v-if="followupLoading" class="text-sm text-zinc-500">加载中…</div>
        <div v-else-if="!followupItems.length" class="text-sm text-zinc-500">暂无跟进记录</div>
        <ul v-else class="space-y-4">
          <li
            v-for="item in followupItems"
            :key="item.id"
            class="rounded-md border border-[var(--color-border)] p-3 text-sm"
          >
            <p class="text-xs text-zinc-500">
              {{ formatAbsoluteDateTime(item.followupTime) }}
              <span v-if="item.nextFollowupDate"> · 下次跟进 {{ item.nextFollowupDate }}</span>
              <span v-if="item.promisedPaymentDate"> · 承诺付款 {{ item.promisedPaymentDate }}</span>
              <span v-if="item.reminderType"> · {{ paymentReminderTypeLabel(item.reminderType) }}</span>
            </p>
            <p v-if="item.note" class="mt-2 whitespace-pre-wrap">{{ item.note }}</p>
            <p v-else class="mt-2 text-zinc-500">（无备注）</p>
          </li>
        </ul>
      </NDrawerContent>
    </NDrawer>

    <div class="flex shrink-0 justify-end">
      <NPagination v-if="byCustomer" v-model:page="groupPage" :item-count="groups.length" :page-size="groupSize" size="small" />
      <NPagination v-else
        v-model:page="page"
        v-model:page-size="pageSize"
        :item-count="total"
        :page-sizes="[20, 50, 100]"
        show-size-picker
        size="small"
      />
    </div>
  </div>
</template>

<style scoped>
.payment-reminders-selection-bar {
  border: 1px solid color-mix(in srgb, var(--color-accent-text) 28%, var(--color-border));
  background: color-mix(in srgb, var(--color-accent-text) 6%, transparent);
}

.payment-reminders-selection-bar__label {
  color: var(--color-muted);
}

.payment-reminders-selection-bar__count {
  color: var(--color-text);
}

.payment-reminders-selection-bar__money {
  color: rgb(180 83 9);
  font-variant-numeric: tabular-nums;
}

.payment-reminders-table :deep(.payment-receivable) {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--color-fg-emphasis);
}

.payment-reminders-table :deep(.payment-receivable--large) {
  color: rgb(180 83 9);
}

.payment-reminders-table :deep(.payment-receivable--empty) {
  font-weight: 400;
  color: var(--color-muted);
}

[data-theme='dark'] .payment-reminders-selection-bar__money,
[data-theme='dark'] .payment-reminders-table :deep(.payment-receivable--large) {
  color: rgb(253 230 138);
}

.payment-reminders-table :deep(.payment-reminders-customer-link) {
  max-width: 100%;
  overflow: hidden;
  border: none;
  background: transparent;
  padding: 0;
  color: var(--color-accent-text);
  font: inherit;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.payment-reminders-table :deep(.payment-reminders-customer-link:hover) {
  text-decoration: underline;
}

.payment-reminders-table :deep(.settlement-badge) {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 650;
  line-height: 20px;
  white-space: nowrap;
}

.payment-reminders-table :deep(.settlement-badge--before_shipment) {
  background: rgb(245 158 11 / 0.18);
  color: rgb(146 64 14);
}

.payment-reminders-table :deep(.settlement-badge--before_arrival) {
  background: rgb(14 165 233 / 0.16);
  color: rgb(3 105 161);
}

.payment-reminders-table :deep(.settlement-badge--after_arrival) {
  background: rgb(139 92 246 / 0.16);
  color: rgb(91 33 182);
}

.payment-reminders-table :deep(.settlement-badge--monthly) {
  background: rgb(113 113 122 / 0.16);
  color: rgb(63 63 70);
}

.payment-reminders-table :deep(.settlement-badge--after_delivery) {
  background: rgb(34 197 94 / 0.16);
  color: rgb(21 128 61);
}

.payment-reminders-table :deep(.settlement-badge--within_days) {
  background: rgb(244 63 94 / 0.16);
  color: rgb(190 18 60);
}

.payment-reminders-table :deep(.settlement-badge--unset) {
  background: transparent;
  color: var(--color-muted);
  box-shadow: inset 0 0 0 1px var(--color-border);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--before_shipment) {
  color: rgb(253 230 138);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--before_arrival) {
  color: rgb(125 211 252);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--after_arrival) {
  color: rgb(196 181 253);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--monthly) {
  color: rgb(212 212 216);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--within_days) {
  color: rgb(253 164 175);
}

[data-theme='dark'] .payment-reminders-table :deep(.settlement-badge--after_delivery) {
  color: rgb(134 239 172);
}

.payment-reminders-filters {
  min-width: 0;
}

.payment-reminders-filters__row {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.payment-reminders-filters__row > * {
  flex: 0 0 auto;
}

.payment-reminders-filter-select {
  width: 7.25rem;
  min-width: 6.5rem;
}

.payment-reminders-filter-select--wide {
  width: 10.5rem;
  min-width: 9rem;
}

.payment-reminders-filter-search {
  width: min(100%, 20rem);
}

.payment-reminders-tracking-btn:hover {
  background: color-mix(in srgb, var(--color-accent-text) 8%, transparent);
}

.payment-reminders-tracking-time {
  color: var(--color-muted);
}

.payment-reminders-tracking-desc {
  color: var(--color-text);
}

.payment-reminders-table :deep(.shipment-status-badge) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 2.5rem;
  padding: 0.125rem 0.375rem;
  border-radius: 0.25rem;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.25;
  white-space: nowrap;
}

.payment-reminders-table :deep(.shipment-status-badge--default) {
  color: var(--tag-default-fg);
  background: var(--tag-default-bg);
}

.payment-reminders-table :deep(.shipment-status-badge--warning) {
  color: var(--tag-warning-fg);
  background: var(--tag-warning-bg);
}

.payment-reminders-table :deep(.shipment-status-badge--success) {
  color: var(--tag-success-fg);
  background: var(--tag-success-bg);
}

.payment-reminders-table :deep(.shipment-status-badge--indigo) {
  color: var(--tag-indigo-fg);
  background: var(--tag-indigo-bg);
}

.payment-reminders-table :deep(.payment-reminders-shipment-no-cell) {
  display: inline-flex;
  align-items: center;
  gap: 0.125rem;
  flex-shrink: 0;
  white-space: nowrap;
}

.payment-reminders-table :deep(.payment-reminders-shipment-no-copy-btn) {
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

.payment-reminders-table :deep(.n-data-table-tr:hover .payment-reminders-shipment-no-copy-btn),
.payment-reminders-table :deep(.payment-reminders-shipment-no-copy-btn:focus-visible) {
  opacity: 1;
}

.payment-reminders-table :deep(.payment-reminders-shipment-no-copy-btn:hover) {
  background: var(--color-btn-ghost-bg);
  color: var(--color-fg);
}
</style>
