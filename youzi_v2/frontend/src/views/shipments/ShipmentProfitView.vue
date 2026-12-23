<script setup lang="ts">
import { computed, h, ref, watch } from 'vue'
import {
  NButton, NDataTable, NDatePicker, NInput, NInputNumber, NModal, NSelect, NSwitch, NTag, useMessage, type DataTableColumns,
} from 'naive-ui'
import { History, RefreshCw, Download, Search, Copy, ChartNoAxesColumn, Calculator, ListChecks } from 'lucide-vue-next'
import Decimal from 'decimal.js'
import { useLocalStorage, useElementSize } from '@vueuse/core'
import ProfitColumns, { type ColumnChoice } from '@/components/shipments/ProfitColumns.vue'
import ProfitDiscountRules from '@/components/shipments/ProfitDiscountRules.vue'
import { api } from '@/api/client'
import { runDpsShipmentSync } from '@/api/scheduledTasks'
import { startTask, finishTask, trackTask } from '@/composables/useRunningTasks'
import { downloadBlob } from '@/utils/downloadBlob'

interface Finance {
  income: number | null
  cost: number | null
  profit: number | null
  rate: number | null
}
interface Shipment extends Finance {
  id: string
  shipmentNo: string
  historyCount: number
  weight: number | null
  detailTotal: number | null
  payableDifference: number | null
  customer: string
  channel: string
  country: string
  transitTime: string
  dpsRate: number | null
  dpsProfit: number | null
  freightComparison: {
    price: number
    band: string
    samples: number
    median: number | null
    change: number | null
    alert: boolean
  } | null
  freight: number | null
  actualWeight: number | null
  volumeCbm: number | null
  density: number | null
  densitySource: string | null
  densityWarning: boolean
  discountRule: string
  discountLabel: string
  discountRate: number | null
  discountPrices: (number | null)[]
  otherCost: number | null
  perKg: number | null
  warningRule: string | null
  minRate: number | null
  minPerKg: number | null
  lowRate: boolean
  lowPerKg: boolean
  expenseVersion: string
  costComplete: boolean
  duplicateExpenses: boolean
  expenseState: string
  expenseTime: string | null
  expenseError: string | null
  hasWaybill: boolean
  category: string
  issues: string[]
  note: string
  reviewedAt: string | null
}
interface Summary extends Finance {
  count: number
  pending: number
  costDone: number
  costPending: number
  estimated: number
  estimatedFreight: number | null
  completedFreight: number | null
  completedProfit: number | null
  freightPerKg: number | null
  freightPerCbm: number | null
  feeBreakdown: {name: string; amount: number}[]
  incomplete: number
  perKg: number | null
}
interface Group extends Summary { periodDelta?: number; yearDelta?: number; name: string; shipmentIds: string[] }
interface FreightConfig {
  enabled: boolean
  days: number
  minimum: number
  rise: number
  breaks: number[]
}
interface Report {
  freightConfig: FreightConfig
  items: Shipment[]
  groups: Group[]
  expenseCounts: Record<string, number>
  counts: Record<string, number>
  overview: Summary & {
    confirmedProfit: number | null
    pendingProfit: number | null
    confirmedCount: number
    duplicates: number
    missingDiscount: number
  }
  summary: Summary
  threshold: number
}

const endpoint = '/api/v1/shipment-profit'
const message = useMessage()
const scopes = { all: '全部运单', pending: '待核查', missing: '应付金额异常', abnormal: '利润异常', lowProfit: '低利润', income: '应收待更新', normal: '正常', reviewed: '已核查', changed: '核查后变动' }
const expenseLabels: Record<string, string> = {
  all: '全部', payableMismatch: '应付合计不符', unchecked: '未核对', empty: '未录应付', missing: '缺少运费', estimate: '运费待确认',
  failed: '查询失败', ok: '已录运费', loss: '负利润', high: '利润率过高', density: '比重减待核对',
  freightRise: '运费单价上涨', history: '有财务变动记录', expenseChanges: '有费用变更记录', duplicate: '疑似重复费用', discountMissing: '漏录比重减', discountWrong: '比重减单价不符',
}
const expense = ref('all')
const scopeOptions = computed(() => [
  ...Object.entries(scopes).map(([value, label]) => ({
    value, label: (value === 'all' ? '全部状态' : label) + ' · ' + (report.value?.counts[value] ?? 0),
  })),
  ...Object.entries({ hasIncome: '应收已录', hasCost: '应付已录', confirmed: '正常及已核查', weighed: '有效计费重' })
    .map(([value, label]) => ({ value, label })),
])
const expenseOptions = computed(() => Object.entries(expenseLabels).map(([value, label]) => ({
  value, label: (value === 'all' ? '全部费用' : label) + ' · ' + (report.value?.expenseCounts[value] ?? 0),
})))
const dimensions = [
  { label: '客户', value: 'customer' }, { label: '渠道', value: 'channel' },
  { label: '国家', value: 'country' }, { label: '周（周一起）', value: 'week' }, { label: '月份', value: 'month' },
]
const periods = ['本周', '上周', '上上周', '本月', '上月', '自定义']
const period = ref('上周')
function rangeFor(label: string): [string, string] {
  const today = new Date(Date.now() + 8 * 3600000)
  const start = new Date(today)
  const end = new Date(today)
  if (label.endsWith('月')) {
    start.setUTCMonth(today.getUTCMonth() - (label === '上月' ? 1 : 0), 1)
    end.setUTCFullYear(start.getUTCFullYear(), start.getUTCMonth() + 1, 0)
  } else {
    start.setUTCDate(today.getUTCDate() - (today.getUTCDay() + 6) % 7 - periods.indexOf(label) * 7)
    end.setTime(start.getTime() + 6 * 86400000)
  }
  return [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)]
}
const dates = ref(rangeFor(period.value))
const tab = ref('review')
const dimension = ref('customer')
const scope = ref('all')
const analysisScope = ref('all')
const search = ref('')
const report = ref<Report>()
const summary = computed(() => report.value?.summary)
const checked = ref<string[]>([])
const rows = computed(() => report.value?.items ?? [])
const checkedIds = computed(() => new Set(checked.value))
const selected = computed(() => rows.value.filter(row => checkedIds.value.has(row.id)))
const selectedMetrics = computed(() => {
  const items = selected.value
  const complete = items.filter(r => r.income != null && r.cost != null)
  function sum(list: Shipment[], key: 'weight' | 'income' | 'cost' | 'profit') {
    const known = list.filter(r => r[key] != null)
    return known.length ? known.reduce((total, r) => total.plus(r[key]!), new Decimal(0)) : null
  }
  const profit = sum(complete, 'profit')
  const base = sum(complete, 'income')
  const rate = profit && base?.gt(0) ? profit.times(100).div(base).toDecimalPlaces(2).toNumber() : null
  const weight = sum(items.filter(r => (r.weight ?? 0) > 0), 'weight')
  return [
    ['已选运单', items.length + ' 票'], ['计费重 (kg)', weight ? measurement.format(weight.toNumber()) : '—'],
    ['应收合计', number(sum(items, 'income')?.toNumber())], ['应付合计', number(sum(items, 'cost')?.toNumber())],
    ['计算利润', number(profit?.toNumber())], ['综合利润率', percent(rate)],
    ['金额不全', (items.length - complete.length) + ' 票'],
    ['应付合计不符', items.filter(r => r.payableDifference).length + ' 票'],
  ]
})
function difference(value: number) {
  return (value > 0 ? '+' : '') + number(value)
}
function reviewRowClass(row: Shipment) {
  return checkedIds.value.has(row.id) ? 'profit-checked' : ''
}
const exceptions = computed(() => rows.value.filter(row => !row.reviewedAt && row.issues.length))
const loading = ref(false)
const working = ref(false)
const busy = computed(() => loading.value || working.value)
const modal = ref<'note' | 'threshold' | null>(null)
const note = ref('')
const high = ref(50)
const freightRule = ref<FreightConfig>()
const breakText = ref('')
function openThreshold() {
  if (!report.value?.freightConfig) return
  high.value = report.value.threshold
  freightRule.value = { ...report.value.freightConfig }
  breakText.value = freightRule.value.breaks.join(', ')
  modal.value = 'threshold'
}
const query = computed(() => ({
  start: dates.value[0], end: dates.value[1], dimension: dimension.value, search: search.value.trim(),
  expense: tab.value === 'review' ? expense.value : 'all',
  scope: tab.value === 'review' ? scope.value : 'all', verified: tab.value !== 'review' && analysisScope.value === 'verified',
}))
const measurement = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 })
const numberFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function number(value?: number | null) {
  return value == null ? '—' : numberFormat.format(value)
}
function percent(value?: number | null) {
  return value == null ? '—' : number(value) + '%'
}
const metrics = computed(() => {
  const data = report.value?.overview
  if (!data) return []
  return [
    { label: '全部运单', value: data.count + ' 票', scope: 'all' },
    { label: '应收合计', value: number(data.income), scope: 'hasIncome' },
    { label: '应付合计', value: number(data.cost), scope: 'hasCost' },
    { label: '正常及已核查利润', value: number(data.confirmedProfit), scope: 'confirmed', count: data.confirmedCount },
    { label: '待核查利润', value: number(data.pendingProfit), scope: 'pending', count: data.pending },
    { label: '利润 / kg', value: number(data.perKg), scope: 'weighed' },
    { label: '疑似重复费用', value: data.duplicates + ' 票', expense: 'duplicate' },
    { label: '漏录比重减', value: data.missingDiscount + ' 票', expense: 'discountMissing' },
  ].map(item => ({
    ...item, active: scope.value === (item.scope ?? 'all') && expense.value === (item.expense ?? 'all'),
  }))
})

function filterMetric(item: { scope?: string; expense?: string; active: boolean }) {
  scope.value = item.active ? 'all' : item.scope ?? 'all'
  expense.value = item.active ? 'all' : item.expense ?? 'all'
}

function showError(e: unknown) {
  message.error(e instanceof Error ? e.message : '操作失败，请重试')
}
let version = 0
async function load() {
  const current = ++version
  checked.value = []
  loading.value = true
  try {
    const result = await api<Report>(endpoint, { query: query.value })
    if (current === version) report.value = result
  } catch (e) {
    if (current === version) {
      report.value = undefined
      showError(e)
    }
  } finally {
    if (current === version) loading.value = false
  }
}
watch(query, load, { immediate: true })

async function save(reviewed?: boolean) {
  if (busy.value) return
  working.value = true
  try {
    if (modal.value === 'threshold') {
      const config = freightRule.value
      if (!config) return
      const breaks = breakText.value.trim().split(/[\s,，、]+/).map(Number)
      if (breaks.length > 30 || breaks.some(v => !Number.isSafeInteger(v) || v <= 0) ||
          new Set(breaks).size !== breaks.length) return message.warning('请填写不重复的正整数分界点，最多 30 个')
      if (!config.days || !config.minimum || !config.rise) return message.warning('请补全运费对比条件')
      await api(endpoint + '/threshold', { method: 'PUT', body: {
        high: high.value, freightConfig: { ...config, breaks },
      } })
    } else {
      const items = selected.value.map(({ id, income, cost, dpsProfit, dpsRate, expenseVersion }) =>
        ({ id, income, cost, dpsProfit, dpsRate, expenseVersion }))
      await api(endpoint + '/review', {
        method: 'PUT', body: { items, reviewed, note: modal.value === 'note' ? note.value : undefined },
      })
    }
    modal.value = null
    message.success('已保存')
    await load()
  } catch (e) { showError(e) }
  finally { working.value = false }
}
async function sync(range = false) {
  if (busy.value) return
  working.value = true
  try {
    if (range) {
      const result = await trackTask('利润管理 · 同步转运日期范围', () => runDpsShipmentSync({
        transitTimeStart: dates.value[0] + ' 00:00:00', transitTimeEnd: dates.value[1] + ' 23:59:59',
      }))
      if (result.error || result.skipped) throw new Error(result.error || result.reason || '同步已跳过')
      const detail = `DPS 返回 ${result.total} 票，新增 ${result.created} 票，更新 ${result.updated} 票，失败 ${result.failed} 票`
      if (result.failed) message.warning(detail)
      else message.success(detail)
    } else {
      const nos = (selected.value.length ? selected.value : rows.value).map(row => row.shipmentNo)
      const result = await trackTask('利润管理 · 更新财务数据', () =>
        api<{ updated: number; failed: number; errors: string[] }>(endpoint + '/refresh', {
          method: 'POST', body: { shipmentNos: nos }, timeout: 600000, retry: 0,
        }))
      if (result.failed) message.warning(`已更新 ${result.updated} 票，失败 ${result.failed} 票。${result.errors[0] || ''}`)
      else message.success(`已更新 ${result.updated} 票财务数据`)
    }
  } catch (e) { showError(e) }
  finally {
    await load()
    working.value = false
  }
}
const historyLabels = {
  income: '应收', cost: '应付', profit: '计算利润', rate: '计算利润率',
  dpsProfit: 'DPS 利润', dpsRate: 'DPS 利润率',
}
interface FinanceEvent {
  id: number
  recordedAt: string
  changes: {
    field: keyof typeof historyLabels
    before: number | null
    after: number | null
    delta: number | null
  }[]
}
const historyRow = ref<Shipment>()
const historyEvents = ref<FinanceEvent[]>([])
const historyLoading = ref(false)

function historyAmount(field: keyof typeof historyLabels, amount: number | null, delta = false) {
  if (amount == null) return '—'
  const suffix = field === 'rate' || field === 'dpsRate' ? (delta ? ' 个百分点' : '%') : ''
  const value = Number.isInteger(amount * 100) ? number(amount) : measurement.format(amount)
  return (delta && amount > 0 ? '+' : '') + value + suffix
}

async function showHistory(row: Shipment) {
  historyEvents.value = []
  historyRow.value = row
  historyLoading.value = true
  try {
    const result = await api<{ items: FinanceEvent[] }>(endpoint + '/history/' + encodeURIComponent(row.id))
    if (historyRow.value === row) historyEvents.value = result.items
  } catch (e) {
    if (historyRow.value === row) {
      historyRow.value = undefined
      showError(e)
    }
  } finally {
    if (historyRow.value === row) historyLoading.value = false
  }
}

interface ExpenseLine {
  duplicate: boolean
  expenseNameCh: string
  price: string
  quantity: string
  currency: string
  totalPrice: string
  remark: string
  createTime: string
  updateTime: string
}
type ExpenseSnapshot = Omit<ExpenseLine, 'duplicate'> & { exchangeRate: string }
interface ExpenseChange {
  id: number
  recordedAt: string
  before: ExpenseSnapshot | null
  after: ExpenseSnapshot | null
}
function changedValue(key: keyof ExpenseSnapshot) {
  return (event: ExpenseChange) => {
    const format = (value?: string) => key === 'currency' && value === '1' ? 'CNY' : value || '—'
    const old = format(event.before?.[key])
    const current = format(event.after?.[key])
    if (!event.after) return old
    return event.before && old !== current ? old + ' → ' + current : current
  }
}
const changeColumns: DataTableColumns<ExpenseChange> = [
  { title: '发现时间', key: 'recordedAt', width: 170 },
  { title: '变更', key: 'action', width: 66, render: e =>
    h(NTag, { size: 'small', type: !e.before ? 'success' : !e.after ? 'error' : 'warning' },
      () => !e.before ? '新增' : !e.after ? '删除' : '修改') },
  { title: '费用类型', key: 'expenseNameCh', width: 150, render: changedValue('expenseNameCh') },
  { title: '单价', key: 'price', width: 115, render: changedValue('price') },
  { title: '数量', key: 'quantity', width: 100, render: changedValue('quantity') },
  { title: '金额', key: 'totalPrice', width: 130, render: changedValue('totalPrice') },
  { title: '币种', key: 'currency', width: 85, render: changedValue('currency') },
  { title: '汇率', key: 'exchangeRate', width: 100, render: changedValue('exchangeRate') },
  { title: '备注', key: 'remark', render: changedValue('remark') },
]
interface ExpenseDetail { changes: ExpenseChange[]; cost: number | null; detailTotal: number | null; payableDifference: number | null; items: ExpenseLine[]; error: string | null; syncedAt: string | null }
const detailRow = ref<Shipment>()
const detail = ref<ExpenseDetail>()
const detailColumns: DataTableColumns<ExpenseLine> = [
  { title: '费用类型', key: 'expenseNameCh', width: 170, render: line =>
    line.duplicate ? h('div', { class: 'flex flex-wrap items-center gap-1' }, [
      line.expenseNameCh, h(NTag, { size: 'tiny', type: 'warning' }, () => '疑似重复'),
    ]) : line.expenseNameCh },
  { title: '单价', key: 'price', align: 'right', width: 95 },
  { title: '数量', key: 'quantity', align: 'right', width: 85 },
  { title: '金额', key: 'totalPrice', align: 'right', width: 105 },
  { title: '币种', key: 'currency', width: 75, render: r => r.currency === '1' ? 'CNY' : r.currency || '—' },
  { title: '备注', key: 'remark', render: r => r.remark || '—' },
  { title: '录入 / 更新时间', key: 'updateTime', width: 174, render: r =>
    h('div', [h('div', r.createTime), h('div', { class: 'text-xs text-[var(--color-muted)]' }, r.updateTime)]) },
]
async function showDetail(row: Shipment) {
  detailRow.value = row
  detail.value = undefined
  try {
    const data = await api<ExpenseDetail>(endpoint + '/expenses/' + encodeURIComponent(row.id))
    if (detailRow.value?.id === row.id) detail.value = data
  } catch (e) {
    if (detailRow.value?.id === row.id) { detailRow.value = undefined; showError(e) }
  }
}
const updatingExpenses = ref(false)
async function updateExpenses(single?: Shipment) {
  if (busy.value) return
  const target = single ? [single] : selected.value.length ? selected.value : rows.value
  if (!target.length) return
  const task = startTask('利润管理 · 更新应付明细')
  task.progress = 0
  const errors: string[] = []
  working.value = updatingExpenses.value = true
  let updated = 0
  try {
    for (let i = 0; i < target.length; i += 5) {
      const ids = target.slice(i, i + 5).map(row => row.id)
      task.message = `正在核对 ${i + 1}–${i + ids.length} / ${target.length} 票`
      const result = await api<{ updated: number; errors: string[] }>(endpoint + '/expenses', {
        method: 'POST', body: { ids }, timeout: 180000, retry: 0,
      })
      errors.push(...result.errors)
      updated += result.updated
      task.progress = Math.round((i + ids.length) * 100 / target.length)
    }
    task.message = `已更新 ${updated} 票，失败 ${errors.length} 票`
    task.details = errors.join('\n')
    finishTask(task, errors.length > 0)
    if (errors.length) message.warning(task.message + '。' + errors[0])
    else message.success(task.message)
  } catch (e) {
    task.message = e instanceof Error ? e.message : '更新中断'
    task.details = [`已更新 ${updated} / ${target.length} 票`, ...errors].join('\n')
    finishTask(task, true)
    showError(e)
  } finally {
    await load()
    if (single && detailRow.value?.id === single.id) {
      const refreshed = rows.value.find(r => r.id === single.id)
      if (refreshed) await showDetail(refreshed)
      else detailRow.value = undefined
    }
    working.value = updatingExpenses.value = false
  }
}
async function copyShipmentNumbers() {
  const hasSelection = selected.value.length > 0
  const source = hasSelection ? selected.value : exceptions.value
  const numbers = [...new Set(source.map(row => row.shipmentNo.trim()).filter(Boolean))]
  if (!numbers.length) return message.warning('没有可复制的运单号')
  try {
    await navigator.clipboard.writeText(numbers.join('\n'))
    message.success(`已复制 ${numbers.length} 个${hasSelection ? '选中' : '待核查'}单号`)
  } catch { message.error('复制失败') }
}
async function exportExcel() {
  try {
    const file = await api<Blob, 'blob'>(endpoint, { query: { ...query.value, export: true }, responseType: 'blob' })
    downloadBlob(file, `拼箱利润_${dates.value.join('_')}.xlsx`)
  } catch (e) { showError(e) }
}

function financeColumns<T extends Finance>(): DataTableColumns<T> {
  return [
    { title: '应收', key: 'income', width: 106, align: 'right', sorter: 'default', render: r => number(r.income) },
    { title: '应付', key: 'cost', width: 106, align: 'right', sorter: 'default', render: r => number(r.cost) },
    { title: '计算利润', key: 'profit', width: 110, align: 'right', sorter: 'default', render: r =>
      h('strong', { class: r.profit != null && r.profit < 0 ? 'profit-loss' : '' }, number(r.profit)) },
    { title: '利润率', key: 'rate', width: 100, align: 'right', sorter: 'default', render: r => percent(r.rate) },
  ]
}
const columns: DataTableColumns<Shipment> = [
  { type: 'selection', fixed: 'left', width: 38, disabled: () => busy.value },
  { title: '运单号', key: 'shipmentNo', width: 190, fixed: 'left', render: row =>
    h('div', { class: 'flex items-center gap-1' }, [
      h('span', { class: 'truncate', title: row.shipmentNo }, row.shipmentNo),
      row.historyCount > 0 && h(NButton, {
        text: true, type: 'primary', title: '利润变动 · ' + row.historyCount + ' 次',
        'aria-label': '查看利润变动', onClick: () => showHistory(row),
      }, () => [h(History, { size: 15 }), h('span', { class: 'ml-1 text-xs' }, row.historyCount)]),
    ]) },
  { title: '客户', key: 'customer', width: 112, ellipsis: { tooltip: true } },
  { title: '渠道', key: 'channel', width: 128, ellipsis: { tooltip: true } },
  { title: '核查状态', key: 'category', width: 156, render: r => {
    const label = r.reviewedAt ? '已核查' : r.issues[0] || '正常'
    const type = r.reviewedAt ? 'info' : !r.issues.length ? 'success' : r.issues.includes('负利润') || r.category === 'missing' ? 'error' : 'warning'
    return h('span', { title: [r.reviewedAt, ...r.issues].filter(Boolean).join(' · ') },
      [h(NTag, { size: 'small', bordered: false, type }, () => label),
       !r.reviewedAt && r.issues.length > 1 ? h('small', { class: 'ml-1' }, '+' + (r.issues.length - 1)) : null])
  } },
  ...financeColumns<Shipment>().slice(0, 1),
  { title: '应付合计', key: 'cost', width: 106, align: 'right', sorter: 'default', render: r =>
    h(NButton, { text: true, type: r.payableDifference ? 'warning' : 'primary',
      title: r.payableDifference ? '明细减应付 ' + difference(r.payableDifference) : '查看应付明细',
      onClick: () => showDetail(r) }, () => number(r.cost) + (r.payableDifference ? ' !' : '')) },
  ...financeColumns<Shipment>().slice(2, 3),
  { title: '利润率', key: 'rate', width: 100, align: 'right', sorter: 'default', render: r =>
    h('span', { class: r.lowRate ? 'font-semibold text-amber-600' : '',
      title: r.minRate == null ? undefined : r.warningRule + ' · 最低 ' + percent(r.minRate) }, percent(r.rate)) },
  { title: '利润 / kg', key: 'perKg', width: 108, align: 'right', sorter: 'default', render: r =>
    h('span', { class: r.lowPerKg ? 'font-semibold text-amber-600' : '',
      title: r.minPerKg == null ? undefined : r.warningRule + ' · 最低 ' + number(r.minPerKg) + ' 元/kg' }, number(r.perKg)) },
  { title: '转运日期', key: 'transitTime', width: 116, sorter: 'default', render: r => h('span', { title: r.transitTime }, r.transitTime.slice(0, 10)) },
  { title: '计费重 (kg)', key: 'weight', width: 118, align: 'right', sorter: 'default',
    render: r => r.weight == null ? '—' : measurement.format(r.weight) },
  { title: '实重 (kg)', key: 'actualWeight', width: 105, align: 'right', sorter: 'default',
    render: r => r.actualWeight == null ? '—' : measurement.format(r.actualWeight) },
  { title: '方数 (m³)', key: 'volumeCbm', width: 108, align: 'right', sorter: 'default',
    render: r => r.volumeCbm == null ? '—' : measurement.format(r.volumeCbm) },
  { title: '比重 (kg/m³)', key: 'density', width: 143, align: 'right', sorter: 'default', render: r => {
    if (r.density == null) return h('span', { title: '缺少有效实重或方数' }, '—')
    const source = r.densitySource === 'DPS' ? 'DPS 运单比重' : '本地计算 · 实重 ÷ 方数'
    const value = r.densitySource === 'DPS' ? measurement.format(r.density) : number(r.density)
    return h('span', { title: source }, value)
  } },
  { title: '比重减 (元/kg)', key: 'discountLabel', width: 188, render: r => {
    const expected = r.discountRate == null ? '未达档位' : '应录 ' + number(r.discountRate)
    const recorded = r.discountPrices.map(v => v == null ? '缺失' : String(v)).join('、')
    const title = [r.discountRule, r.discountLabel, r.density == null || r.discountLabel === '不核查' ? '' : expected, recorded && '实录 ' + recorded, '点击查看应付明细'].filter(Boolean).join(' · ')
    if (!r.densityWarning) return h('span', { title, class: 'text-[var(--color-muted)]' },
      recorded ? '✓ ' + number(r.discountRate) : r.discountLabel)
    return h(NButton, { text: true, title, onClick: () => showDetail(r) },
      () => h(NTag, { size: 'small', type: 'warning', bordered: false }, () =>
        recorded ? `${expected} · 实录 ${recorded.length > 10 ? recorded.slice(0, 8) + '…' : recorded}`
          : `${r.discountLabel} ${r.discountRate == null ? '' : number(r.discountRate)}`))
  } },
  { title: '费用核对', key: 'expenseState', width: 124, render: r => {
    const state = r.expenseState
    const type = state === 'ok' ? 'success' : state === 'estimate' ? 'warning' : state === 'unchecked' ? 'default' : 'error'
    return h(NButton, { text: true, title: r.expenseError ? r.expenseError + (r.expenseTime ? ' · 金额沿用 ' + r.expenseTime : '') : r.expenseTime || '查看应付明细', onClick: () => showDetail(r) },
      () => h('span', { class: 'flex flex-col items-start gap-1' }, [
        h(NTag, { size: 'small', type, bordered: false }, () => expenseLabels[state]),
        r.duplicateExpenses && h(NTag, { type: 'warning', size: 'small' }, () => '疑似重复费用'),
      ]))
  } },
  { title: '运费', key: 'freight', width: 100, align: 'right', render: r => number(r.freight) },
  { title: '运费单价 / kg', key: 'freightComparison', width: 145, align: 'right', render: r => {
    const info = r.freightComparison
    if (!info) return '—'
    const hint = info.median == null ? '样本不足' : '中位数 ' + measurement.format(info.median)
    return h(NButton, {
      text: true, type: info.alert ? 'warning' : 'default', onClick: () => showDetail(r),
      title: info.band + ' · ' + info.samples + ' 票 · ' + hint,
    }, () => measurement.format(info.price) + (info.alert ? ' ↑' + percent(info.change) : ''))
  } },
  { title: '明细合计', key: 'detailTotal', width: 108, align: 'right', sorter: 'default', render: r => number(r.detailTotal) },
  { title: '应付差额', key: 'payableDifference', width: 108, align: 'right', sorter: 'default', render: r =>
    r.payableDifference ? h(NButton, { text: true, type: 'warning', title: '明细合计减运单应付', onClick: () => showDetail(r) },
      () => difference(r.payableDifference!)) : number(r.payableDifference) },
  { title: '其他应付', key: 'otherCost', width: 102, align: 'right', render: r => number(r.otherCost) },
  { title: 'DPS 利润', key: 'dpsProfit', width: 100, align: 'right', render: r => number(r.dpsProfit) },
  { title: 'DPS 利润率', key: 'dpsRate', width: 108, align: 'right', render: r => percent(r.dpsRate) },
  { title: '核查备注', key: 'note', width: 180, ellipsis: { tooltip: true } },
]
const tableHost = ref<HTMLElement>()
const { width: pageWidth } = useElementSize(tableHost)
const fields = new Map(columns.slice(2).flatMap(c => 'key' in c ? [[String(c.key), c] as const] : []))
const defaults: ColumnChoice[] = Array.from(fields, ([key, c]) => ({
  key, label: String(c.title), pinned: false, visible: true,
}))
const preferences = useLocalStorage<Omit<ColumnChoice, 'label'>[]>('youzi.profit.columns.v1', [])
const choices = computed(() => {
  const available = new Map(defaults.map(c => [c.key, c]))
  const items: ColumnChoice[] = []
  for (const pref of preferences.value) {
    const col = available.get(pref.key)
    if (!col) continue
    items.push({ ...col, visible: pref.visible, pinned: pref.pinned })
    available.delete(pref.key)
  }
  return items.concat([...available.values()])
})
const reviewColumns = computed<DataTableColumns<Shipment>>(() => {
  const result = columns.slice(0, 2)
  let pinnedWidth = 228
  for (const item of choices.value) {
    if (!item.visible) continue
    const col = fields.get(item.key)!
    if (item.pinned) pinnedWidth += Number(col.width)
    result.push({ ...col, fixed: item.pinned && pinnedWidth < pageWidth.value - 160 ? 'left' : undefined })
  }
  return result
})
const reviewWidth = computed(() => reviewColumns.value.reduce((w, c) => w + Number(c.width), 0))
type GroupFilter = 'costDone' | 'costPending' | 'estimated' | 'count' | 'pending' | 'incomplete'
const activeGroup = ref<string | null>(null)
const groupFilter = ref<GroupFilter>('count')
const group = computed(() => report.value?.groups.find(g => g.name === activeGroup.value))
const groupFilters = computed(() => tab.value === 'cost' ? [
  { key: 'count', label: '全部' },
  { key: 'costDone', label: '已录完' },
  { key: 'costPending', label: '未录完' },
  { key: 'estimated', label: '运费待确认' },
] as const : [
  { key: 'count', label: '全部' },
  { key: 'pending', label: '待核查' },
  { key: 'incomplete', label: '金额不全' },
] as const)
const groupRows = computed(() => {
  if (!group.value) return []
  const ids = new Set(group.value.shipmentIds)
  return rows.value.filter(row => {
    if (!ids.has(row.id)) return false
    if (groupFilter.value === 'costDone') return row.costComplete
    if (groupFilter.value === 'costPending') return !row.costComplete
    if (groupFilter.value === 'estimated') return row.expenseState === 'estimate'
    if (groupFilter.value === 'pending') return row.category !== 'normal' && row.category !== 'reviewed'
    if (groupFilter.value === 'incomplete') return row.income == null || row.cost == null
    return true
  })
})
const groupColumns = columns.filter(column => 'key' in column && [
  'shipmentNo', 'customer', 'channel', 'transitTime', 'income', 'cost', 'profit', 'rate', 'perKg', 'category',
].includes(String(column.key)))

function groupLink(row: Group, filter: GroupFilter, label = String(row[filter])) {
  if (!row[filter]) return label
  return h(NButton, {
    text: true, type: 'primary', disabled: busy.value || !row.shipmentIds,
    title: row.name + ' · ' + row[filter] + ' 票',
    onClick: () => {
      groupFilter.value = filter
      activeGroup.value = row.name
    },
  }, () => label)
}

watch(query, () => { activeGroup.value = null })
watch(report, () => {
  if (activeGroup.value !== null && !group.value) activeGroup.value = null
})

const analysisMetrics = computed(() => {
  const data = summary.value
  if (!data) return []
  if (tab.value === 'cost') return [
    ['已录完', data.costDone + ' 票'], ['已录完利润', number(data.completedProfit)],
    ['已录完运费', number(data.completedFreight)], ['运费 / 计费kg', number(data.freightPerKg)],
    ['运费 / 实际m³', number(data.freightPerCbm)], ['待确认运费', number(data.estimatedFreight)],
    ['未录完', data.costPending + ' 票'], ['运费待确认', data.estimated + ' 票'],
  ]
  return [
    ['运单票数', data.count + ' 票'], ['应收合计', number(data.income)], ['应付合计', number(data.cost)],
    ['计算利润', number(data.profit)], ['综合利润率', percent(data.rate)], ['利润 / kg', number(data.perKg)],
    ['待核查', data.pending + ' 票'], ['金额不全', data.incomplete + ' 票'],
  ]
})
const analysisColumns = computed<DataTableColumns<Group>>(() => [
  { title: dimensions.find(d => d.value === dimension.value)?.label, key: 'name', width: 180, ellipsis: true, render: r => groupLink(r, 'count', r.name) },
  { title: '票数', key: 'count', width: 88, sorter: 'default', render: r => groupLink(r, 'count') },
  ...(tab.value === 'cost' ? costColumns : profitColumns),
  ...(tab.value === 'analysis' && ['week', 'month'].includes(dimension.value) ? trendColumns : []),

])
const trendColumns: DataTableColumns<Group> = [
  { title: '已录完利润', key: 'completedProfit', width: 125, align: 'right', render: r => number(r.completedProfit) },
  { title: '环比差额', key: 'periodDelta', width: 118, align: 'right', render: r => r.periodDelta == null ? '—' : difference(r.periodDelta) },
  { title: '同比差额', key: 'yearDelta', width: 118, align: 'right', render: r => r.yearDelta == null ? '—' : difference(r.yearDelta) },
]
const costColumns: DataTableColumns<Group> = [
  { title: '已录完', key: 'costDone', width: 90, sorter: 'default', render: r => groupLink(r, 'costDone') },
  { title: '未录完', key: 'costPending', width: 90, sorter: 'default', render: r => groupLink(r, 'costPending') },
  { title: '运费待确认', key: 'estimated', width: 110, sorter: 'default', render: r => groupLink(r, 'estimated') },
  { title: '待确认运费', key: 'estimatedFreight', width: 132, align: 'right', sorter: 'default', render: r => number(r.estimatedFreight) },
  { title: '已录完利润', key: 'completedProfit', width: 125, align: 'right', sorter: 'default', render: r => number(r.completedProfit) },
  { title: '已录完运费', key: 'completedFreight', width: 125, align: 'right', sorter: 'default', render: r => number(r.completedFreight) },
  { title: '运费 / 计费kg', key: 'freightPerKg', width: 135, align: 'right', sorter: 'default', render: r => number(r.freightPerKg) },
  { title: '运费 / 实际m³', key: 'freightPerCbm', width: 135, align: 'right', sorter: 'default', render: r => number(r.freightPerCbm) },
]
const profitColumns: DataTableColumns<Group> = [
  ...financeColumns<Group>(),
  { title: '利润 / kg', key: 'perKg', width: 110, align: 'right', sorter: 'default', render: r => number(r.perKg) },
  { title: '待核查', key: 'pending', width: 98, sorter: 'default', render: r => groupLink(r, 'pending') },
  { title: '金额不全', key: 'incomplete', width: 100, render: r => groupLink(r, 'incomplete') },
]
</script>

<template>
  <div ref="tableHost" class="profit-page flex min-h-0 min-w-0 flex-1 flex-col overflow-auto">
    <header class="profit-row">
      <h1 class="page-h2">利润管理</h1>
      <div class="profit-switch" role="group" aria-label="利润视图">
        <button :aria-pressed="tab === 'review'" @click="tab = 'review'"><ListChecks :size="15" />利润核查</button>
        <button :aria-pressed="tab === 'analysis'" @click="tab = 'analysis'"><ChartNoAxesColumn :size="15" />利润分析</button>
        <button :aria-pressed="tab === 'cost'" @click="tab = 'cost'"><Calculator :size="15" />成本分析</button>
      </div>
      <span class="profit-unit">拼箱 · 人民币</span>
      <div class="profit-row ml-auto">
        <ProfitDiscountRules warning :disabled="busy" @saved="load" />
        <ProfitDiscountRules :disabled="busy" @saved="load" />
        <NButton size="small" :disabled="busy || !report?.freightConfig" @click="openThreshold">核查规则</NButton>
        <span class="profit-divider" />
        <NButton size="small" :disabled="busy || !rows.length" @click="exportExcel">
          <template #icon><Download :size="15" /></template>导出 Excel
        </NButton>
        <NButton size="small" type="primary" :loading="working && !updatingExpenses" :disabled="busy"
          title="按转运日期从 DPS 同步运单" @click="sync(true)">同步日期范围</NButton>
      </div>
    </header>

    <section class="profit-panel">
      <div class="profit-row profit-filter">
        <span class="text-sm profit-date-label">转运时间</span>
        <NSelect :value="period" size="small" aria-label="转运周期" :options="periods.map(value => ({ value, label: value }))"
          :disabled="working" @update:value="label => { period = label; if (label !== '自定义') dates = rangeFor(label) }" />
        <NDatePicker :formatted-value="dates" size="small" type="daterange" value-format="yyyy-MM-dd" :disabled="working"
          :clearable="false" class="profit-range"
          @update:formatted-value="value => { if (Array.isArray(value)) { dates = value; period = '自定义' } }" />
        <NInput v-model:value="search" size="small" clearable :disabled="working" placeholder="运单号、客户、渠道等" title="搜索运单号、客户、渠道、国家或备注"
          class="profit-search">
          <template #prefix><Search class="opacity-60" :size="14" /></template>
        </NInput>
        <template v-if="tab === 'review'">
          <NSelect v-model:value="expense" aria-label="应付核对" :options="expenseOptions" size="small"
            class="profit-first-filter" :disabled="working" @update:value="scope = 'all'" />
          <NSelect v-model:value="scope" aria-label="核查状态" :options="scopeOptions" size="small" class="profit-second-filter" :disabled="working" />
        </template>
        <template v-else>
          <NSelect v-model:value="dimension" :options="dimensions" size="small" class="profit-first-filter" aria-label="分析维度" />
          <NSelect v-model:value="analysisScope" :options="[{ label: '全部数据', value: 'all' }, { label: '正常及已核查', value: 'verified' }]" size="small" class="profit-second-filter" aria-label="分析范围" />
        </template>
        <NButton size="small" aria-label="刷新" title="刷新" :loading="loading" :disabled="working" @click="load">
          <template #icon><RefreshCw :size="14" /></template>
        </NButton>
      </div>
      <div v-if="tab === 'review' && selected.length" class="profit-metrics" aria-live="polite">
        <div v-for="([label, value], i) in selectedMetrics" :key="label" :title="label + ' · ' + value">
          <span>{{ label }}</span>
          <strong :class="{ 'profit-attention': i >= 6 && value !== '0 票' }">{{ value }}</strong>
        </div>
      </div>
      <div v-else-if="tab === 'review' && metrics.length" class="profit-metrics">
        <button v-for="item in metrics" :key="item.label" type="button" :disabled="working"
          :aria-pressed="item.active" :title="item.label + ' · ' + item.value + (item.count != null ? ' · ' + item.count + ' 票' : '')"
          @click="filterMetric(item)">
          <span>{{ item.label }}<small v-if="item.count != null" class="profit-count">{{ item.count }}票</small></span>
          <strong :class="{ 'profit-attention': (item.expense && item.value !== '0 票') || (item.scope === 'pending' && item.count) }">{{ item.value }}</strong>
        </button>
      </div>
      <div v-else-if="summary" class="profit-metrics">
        <div v-for="([label, value], i) in analysisMetrics" :key="label" :title="label + ' · ' + value">
          <span>{{ label }}</span>
          <strong :class="{ 'profit-attention': i >= 6 && value !== '0 票' }">{{ value }}</strong>
        </div>
      </div>
    </section>

    <template v-if="tab === 'review'">
      <div class="profit-row profit-toolbar" :class="{ 'is-selected': selected.length }">
        <template v-if="selected.length">
          <strong>已选 {{ selected.length }} 票</strong>
          <NButton size="small" type="primary" :disabled="busy" @click="save(true)">标记已核查</NButton>
          <NButton size="small" :disabled="busy" @click="save(false)">撤销核查</NButton>
          <NButton size="small" :disabled="busy" @click="note = selected.length === 1 ? selected[0]?.note || '' : ''; modal = 'note'">编辑备注</NButton>
          <NButton size="small" text :disabled="busy" @click="checked = []">取消选择</NButton>
        </template>
        <div v-else-if="summary" class="profit-row profit-subtotal">
          <strong>当前 {{ summary.count }} 票</strong>
          <span v-if="scope !== 'all' || expense !== 'all'">应收 {{ number(summary.income) }} · 应付 {{ number(summary.cost) }}</span>
          <span>利润 <b :class="{ 'profit-loss': (summary.profit ?? 0) < 0 }">{{ number(summary.profit) }}</b></span>
          <span>综合利润率 <b>{{ percent(summary.rate) }}</b></span>
          <span v-if="summary.incomplete" class="profit-attention" title="金额不全的运单未计入利润">金额不全 {{ summary.incomplete }} 票</span>
        </div>
        <div class="profit-row ml-auto">
          <ProfitColumns :choices="choices" :defaults="defaults"
            @save="items => preferences = items.map(({ key, visible, pinned }) => ({ key, visible, pinned }))" />
          <NButton size="small" text :disabled="busy || (!selected.length && !exceptions.length)" @click="copyShipmentNumbers">
            <template #icon><Copy :size="14" /></template>{{ selected.length ? '复制选中单号' : '复制待核查单号' }}
          </NButton>
          <span class="profit-divider" />
          <NButton size="small" :disabled="busy || !rows.length" @click="sync()">{{ selected.length ? '更新选中财务' : '更新筛选财务' }}</NButton>
          <NButton size="small" secondary type="primary" :loading="updatingExpenses" :disabled="busy || !rows.length"
            @click="updateExpenses()">{{ selected.length ? '更新选中应付明细' : '更新筛选应付明细' }}</NButton>
        </div>
      </div>
      <NDataTable v-model:checked-row-keys="checked" :row-class-name="reviewRowClass" flex-height class="profit-table" size="small" :columns="reviewColumns"
        :data="rows" :loading="loading" :row-key="row => row.id" :scroll-x="reviewWidth" :pagination="{ pageSize: 50 }">
        <template #empty>当前范围暂无运单</template>
      </NDataTable>
    </template>
    <NDataTable v-else flex-height class="profit-table" size="small" :columns="analysisColumns" :data="report?.groups || []"
      :row-key="row => row.name" :loading="loading" :scroll-x="tab === 'cost' ? 1240 : ['week', 'month'].includes(dimension) ? 1420 : 1050" :pagination="{ pageSize: 50 }" />
    <NModal :show="!!group" preset="card" style="width: min(1240px, 96vw)"
      :title="(dimensions.find(d => d.value === dimension)?.label || '') + ' · ' + group?.name"
      @update:show="show => { if (!show) activeGroup = null }">
      <template v-if="group">
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <NButton v-for="item in groupFilters" :key="item.key" size="small"
            :type="groupFilter === item.key ? 'primary' : 'default'" :secondary="groupFilter === item.key"
            @click="groupFilter = item.key">{{ item.label }} {{ group[item.key] }}</NButton>
          <span v-if="tab === 'cost'" class="ml-auto text-sm tabular-nums">已录完利润 {{ number(group.completedProfit) }}</span>
          <span v-else class="ml-auto text-sm tabular-nums">全组利润 {{ number(group.profit) }} · 利润率 {{ percent(group.rate) }}</span>
        </div>
        <div v-if="tab === 'cost' && group.feeBreakdown.length" class="mb-3 flex flex-wrap gap-3 text-sm tabular-nums">
          <strong>全组已录完费用</strong>
          <span v-for="fee in group.feeBreakdown" :key="fee.name">{{ fee.name }} {{ number(fee.amount) }}</span>
        </div>
        <NDataTable :key="groupFilter" size="small" :columns="groupColumns" :data="groupRows"
          :row-key="row => row.id" :scroll-x="1322" :max-height="'55vh'" :pagination="{ pageSize: 30 }" />
      </template>
    </NModal>
    <NModal :show="!!historyRow" preset="card" style="width: min(640px, 95vw)"
      :title="'利润变动 · ' + historyRow?.shipmentNo" @update:show="show => { if (!show) historyRow = undefined }">
      <div v-if="historyLoading" class="text-sm text-[var(--color-muted)]">加载中…</div>
      <div v-else-if="!historyEvents.length" class="text-sm text-[var(--color-muted)]">暂无变动记录</div>
      <div v-else class="max-h-[65vh] space-y-4 overflow-auto text-sm tabular-nums">
        <div v-for="event in historyEvents" :key="event.id">
          <div class="grid grid-cols-4 rounded bg-gray-500/10 px-2 py-1.5 text-right text-xs text-[var(--color-muted)]">
            <time class="text-left">{{ event.recordedAt }}</time>
            <span>变动前</span><span>变动后</span><span>变化</span>
          </div>
          <div v-for="item in event.changes" :key="item.field" class="grid grid-cols-4 gap-y-1 px-2 py-1.5 text-right">
            <span class="text-left">{{ historyLabels[item.field] }}</span>
            <span>{{ historyAmount(item.field, item.before) }}</span>
            <strong>{{ historyAmount(item.field, item.after) }}</strong>
            <span v-if="item.delta == null" class="text-[var(--color-muted)]">{{ item.after == null ? '清空' : '补录' }}</span>
            <span v-else :class="(item.field === 'cost' ? item.delta < 0 : item.delta > 0) ? 'text-emerald-600' : 'text-red-500'">
              {{ historyAmount(item.field, item.delta, true) }}
            </span>
          </div>
        </div>
      </div>
    </NModal>
    <NModal :show="!!detailRow" preset="card" style="width: min(1040px, 94vw); max-height: 92vh; overflow-y: auto"
      :title="'应付明细 · ' + detailRow?.shipmentNo" @update:show="show => { if (!show) detailRow = undefined }">
      <div class="mb-3 flex flex-wrap items-center gap-3 text-sm">
        <span>{{ detail?.syncedAt ? '上次成功 ' + detail.syncedAt : '暂无成功记录' }}</span>
        <span v-if="detail?.error" class="text-red-500">{{ detail.error }} · 仅保留上次成功数据</span>
        <span v-if="!detailRow?.hasWaybill">请先同步运单获取 DPS 运单 ID</span>
        <NButton class="ml-auto" size="small" type="primary" :loading="updatingExpenses"
          :disabled="busy || !detailRow?.hasWaybill" @click="updateExpenses(detailRow)">更新本票明细</NButton>
      </div>
      <div v-if="detail" class="mb-3 flex flex-wrap items-center gap-4 text-sm tabular-nums">
        <span>运单应付 {{ number(detail.cost) }}</span><span>明细合计 {{ number(detail.detailTotal) }}</span>
        <NTag size="small" v-if="detail.payableDifference != null" :type="detail.payableDifference ? 'warning' : 'success'">
          {{ detail.payableDifference ? '明细减应付 ' + difference(detail.payableDifference) : '金额一致' }}
        </NTag>
        <span v-else class="text-[var(--color-muted)]">暂无法核对</span>
      </div>
      <div v-if="detailRow?.freightComparison" class="mb-3 flex flex-wrap items-center gap-3 text-sm tabular-nums">
        <span>{{ detailRow.freightComparison.band }}</span>
        <span>本票 {{ measurement.format(detailRow.freightComparison.price) }} 元/kg</span>
        <span>前 {{ report?.freightConfig.days }} 天 · {{ detailRow.freightComparison.samples }} 票</span>
        <template v-if="detailRow.freightComparison.median != null">
          <span>中位数 {{ measurement.format(detailRow.freightComparison.median) }} 元/kg</span>
          <strong :class="{ 'text-amber-600': detailRow.freightComparison.alert }">
            {{ (detailRow.freightComparison.change ?? 0) > 0 ? '+' : '' }}{{ percent(detailRow.freightComparison.change) }}
          </strong>
        </template>
        <span v-else class="text-[var(--color-muted)]">样本不足</span>
      </div>
      <p v-if="detailRow?.discountRate != null" class="mb-3 text-sm tabular-nums">
        {{ detailRow.discountRule }} · 比重 {{ detailRow.density }} kg/m³ · 比重减应录单价 <strong>{{ number(detailRow.discountRate) }} 元/kg</strong>
      </p>
      <NDataTable :data="detail?.items || []" :columns="detailColumns" :loading="!detail" :scroll-x="900" :max-height="480" size="small">
        <template #empty>{{ detail?.syncedAt ? '上次查询没有应付记录' : '暂无明细，请先更新' }}</template>
      </NDataTable>
      <details v-if="detail?.changes?.length" :open="expense === 'expenseChanges'" class="mt-3 text-sm">
        <summary class="cursor-pointer font-medium">费用变更 · {{ detail.changes.length }} 条</summary>
        <NDataTable class="mt-2" :data="detail.changes" :columns="changeColumns" size="small"
          :scroll-x="1120" :max-height="280" />
      </details>
      <p class="mt-3 text-xs text-[var(--color-muted)]">应付合计取自运单财务数据，单独更新明细不会改写合计。包含其他币种时不汇总运费和其他应付。</p>
    </NModal>
    <NModal :show="!!modal" preset="card" style="width: min(450px, 92vw)" :title="modal === 'note' ? '编辑核查备注 · ' + selected.length + ' 票' : '利润核查规则'"
      :mask-closable="!working" :closable="!working" @update:show="show => { if (!show) modal = null }">
      <NInput v-if="modal === 'note'" v-model:value="note" type="textarea" maxlength="500" placeholder="保存后覆盖选中运单的原备注" />
      <div v-else-if="freightRule" class="space-y-4 text-sm">
        <label class="flex items-center justify-between gap-3">疑似漏录 · 利润率高于
          <NInputNumber v-model:value="high" class="max-w-36" :min="1" :max="100" :precision="0">
            <template #suffix>%</template>
          </NInputNumber>
        </label>
        <div class="flex items-center justify-between border-t border-[var(--color-border)] pt-3">
          <strong>同渠道、同国家运费单价上涨</strong>
          <NSwitch v-model:value="freightRule.enabled" aria-label="启用运费单价上涨预警" />
        </div>
        <template v-if="freightRule.enabled">
          <div class="grid grid-cols-3 gap-2">
            <label>回看天数<NInputNumber v-model:value="freightRule.days" :show-button="false" :min="1" :max="365" :precision="0" /></label>
            <label>最少票数<NInputNumber v-model:value="freightRule.minimum" :show-button="false" :min="1" :max="10000" :precision="0" /></label>
            <label>涨幅 ≥ (%)<NInputNumber v-model:value="freightRule.rise" :show-button="false" :min="0.01" :max="1000" :precision="2" /></label>
          </div>
          <label class="block">计费重分界点（kg）
            <NInput v-model:value="breakText" placeholder="用逗号分隔" />
          </label>
        </template>
      </div>
      <template #footer><div class="flex justify-end gap-2">
        <NButton :disabled="working" @click="modal = null">取消</NButton>
        <NButton type="primary" :loading="working" :disabled="modal === 'threshold' && !high" @click="save()">保存</NButton>
      </div></template>
    </NModal>
  </div>
</template>

<style scoped>
.profit-page {
  container-type: inline-size;
  gap: var(--filter-gap, 8px);
  font-variant-numeric: tabular-nums;
}
.profit-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--filter-gap, 8px); }
.profit-page > :not(.profit-table) { flex-shrink: 0; }
.profit-page > header { gap: 12px; }
.profit-switch {
  display: inline-flex; padding: 3px; gap: 2px; border-radius: 9px;
  background: var(--color-btn-ghost-bg); border: 1px solid var(--color-border);
}
.profit-switch button {
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer;
  padding: 4px 11px; border-radius: 6px; font-weight: 500; font-size: 13px;
  color: var(--color-fg-secondary);
}
.profit-switch button:hover { background: var(--color-btn-ghost-hover); }
.profit-switch button[aria-pressed=true] {
  background: var(--color-elevated); color: var(--color-accent); font-weight: 650;
  box-shadow: 0 1px 3px rgb(0 0 0 / 12%);
}
.profit-unit, .profit-subtotal { font-size: 12px; color: var(--color-fg-secondary); }
.profit-divider { height: 16px; width: 1px; background: var(--color-border); margin: 0 4px; }
.profit-panel {
  border: 1px solid var(--color-border); background: var(--color-panel);
  border-radius: 10px; padding: 8px 10px 6px;
}
.profit-filter {
  display: grid; grid-template-columns: auto 94px 260px minmax(0, 1fr) 188px 168px 32px;
  padding-bottom: 2px;
}
.profit-filter > * { min-width: 0; }
.profit-filter .profit-range { width: 100%; }
.profit-count { margin-left: 6px; font-size: 11px; color: var(--color-muted); }
.profit-metrics {
  display: grid; grid-template-columns: .85fr 1.1fr 1.1fr 1.24fr 1.14fr .9fr 1fr 1fr;
  border-top: 1px solid var(--color-border-subtle); margin-top: 6px; padding-top: 5px; gap: 3px;
}
.profit-metrics > * {
  position: relative; min-width: 0; border-radius: 6px; text-align: left; padding: 5px 9px;
}
.profit-metrics > * + *::before {
  content: ''; position: absolute; left: -2px; top: 20%; height: 60%;
  border-left: 1px solid var(--color-border-subtle);
}
.profit-metrics button:enabled { cursor: pointer; }
.profit-metrics button:hover { background: var(--color-btn-ghost-bg); }
.profit-metrics button[aria-pressed=true], .profit-toolbar.is-selected {
  background: color-mix(in srgb, var(--color-accent) 10%, var(--color-panel));
}
.profit-metrics button[aria-pressed=true] { box-shadow: inset 3px 0 var(--color-accent); }
.profit-metrics :is(span,strong) { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.profit-metrics span { font-size: 12px; color: var(--color-fg-secondary); }
.profit-metrics strong { font-size: clamp(15px, 1.28cqw, 19px); line-height: 1.4; margin-top: 1px; }
.profit-toolbar { min-height: 36px; padding: 3px 5px; font-size: 13px; border-radius: 8px; }
.profit-toolbar.is-selected { padding-inline: 9px; }
.profit-subtotal { gap: 12px; }
.profit-subtotal :is(b,strong) { font-size: 13px; color: var(--color-fg); }
.profit-table { flex: 1 1 0; min-height: 240px; }
.profit-table :deep(.profit-checked) {
  --n-merged-td-color: color-mix(in srgb, var(--color-accent) 18%, var(--color-panel));
  --n-merged-td-color-hover: color-mix(in srgb, var(--color-accent) 25%, var(--color-panel));
  --n-merged-td-color-sorting: var(--n-merged-td-color);
}
.profit-table :deep(.profit-checked > td:first-child) {
  box-shadow: inset 4px 0 var(--color-accent);
}
.profit-page :deep(.profit-loss), .profit-page .profit-subtotal .profit-loss { color: #e24652; }
.profit-attention { color: #fbbf24; }
:global([data-theme='light'] .profit-attention) { color: #b45309; }
@container (max-width: 1230px) {
  .profit-count { display: none; }
}
@container (min-width: 961px) and (max-width: 1040px) {
  .profit-date-label { display: none; }
  .profit-filter { grid-template-columns: 90px 246px minmax(0, 1fr) 180px 158px 32px; }
}
@container (max-width: 960px) {
  .profit-date-label { display: none; }
  .profit-filter { grid-template-columns: 92px 1fr 1fr 32px; }
  .profit-range { grid-column: 2 / 5; }
  .profit-search { grid-column: 1 / 5; grid-row: 2; }
  .profit-first-filter { grid-column: 1 / 3; }
  .profit-second-filter { grid-column: 3; }
}
@container (min-width: 720px) and (max-width: 960px) {
  .profit-filter { grid-template-columns: 92px 256px 1fr 32px; }
  .profit-range { grid-column: 2; }
  .profit-search { grid-column: 3 / 5; grid-row: 1; }
}
@container (max-width: 980px) {
  .profit-metrics { grid-template-columns: repeat(4, minmax(0,1fr)); }
  .profit-unit { display: none; }
}
@container (max-width: 560px) {
  .profit-metrics { grid-template-columns: repeat(8, 128px); overflow-x: auto; }
  .profit-filter { grid-template-columns: 86px minmax(0, 1fr) minmax(0, 1fr) 32px; }
  .profit-divider { display: none; }
  .profit-page .ml-auto { margin-left: 0; }
}
</style>
