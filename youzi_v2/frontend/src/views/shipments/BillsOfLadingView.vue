<script setup lang="ts">
import { useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import { formatPortCallTime as dateText } from '@/utils/vesselVoyageDisplay'
import { computed, h, nextTick, onActivated, ref, watch } from 'vue'
import { useStorage } from '@vueuse/core'
import { BILL_MILESTONES, type BillMilestoneKey } from '@/constants/billMilestones'
import { NRadioGroup, NRadioButton, NButton, NDataTable, NDrawer, NDrawerContent, NEllipsis, NInput, NModal, NPagination, NSelect, NSpin, NTag, useMessage, type DataTableColumns } from 'naive-ui'
import { useDebounceFn } from '@vueuse/core'
import { useRoute, useRouter } from 'vue-router'
import { bindBillContainer, bindBillOfLading, getBillOfLading, listBillsOfLading, type BillDeliveryScope, type BillDetail, type BillOfLading, type BillPortOptions, type BillState, type CustomsEvidence } from '@/api/billsOfLading'
import { getShipment } from '@/api/shipments'
import { createVesselSchedule, getVesselSchedule, listVesselSchedules } from '@/api/vesselSchedules'
import ShipmentTrackingDrawer from '@/components/shipments/ShipmentTrackingDrawer.vue'
import BillVoyageExpansion from '@/components/shipments/BillVoyageExpansion.vue'
import BillPortCallPicker from '@/components/vessel-schedules/BillPortCallPicker.vue'
import VoyageFormModal from '@/components/vessel-schedules/VoyageFormModal.vue'
import { routeStatusLabelZh } from '@/constants/shipmentRouteStatus'
import type { Shipment } from '@/types/shipment'
import type { VesselVoyagePayload, VoyagePortCall } from '@/types/vesselSchedule'
import { apiErrorMessage } from '@/utils/apiError'

const message = useMessage()
const route = useRoute()
const router = useRouter()
const items = ref<BillOfLading[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 30
const viewMode = useStorage<'list' | 'progress'>('youzi.bill.view', 'list')
const focusedNode = ref<BillMilestoneKey | null>(null)
const nodeLabel = computed(() => BILL_MILESTONES.find(node => node.key === focusedNode.value)?.label)
const search = ref('')
const keyword = ref('')
const country = ref('US')
const state = ref<BillState>('')
const deliveryScope = ref<BillDeliveryScope>('open')
const originPort = ref<string | null>(null)
const destinationPort = ref<string | null>(null)
const portOptions = ref<BillPortOptions>({ origins: [], destinations: [] })
const loading = ref(false)
const error = ref('')
const detailShow = ref(false)
const detailLoading = ref(false)
const detail = ref<BillDetail | null>(null)
const detailBody = ref<HTMLElement | null>(null)
const editingContainer = ref<BillDetail['containers'][number] | null>(null)
const containerNoInput = ref('')
const savingContainer = ref(false)
const bindingShow = ref(false)
const createVoyageShow = ref(false)
const creatingVoyage = ref(false)
const saving = ref(false)
const bindingError = ref('')
const vesselOptions = ref<{ label: string; value: string }[]>([])
const vesselsLoading = ref(false)
const portsLoading = ref(false)
const portCalls = ref<VoyagePortCall[]>([])
const voyageId = ref<string | null>(null)
const originId = ref<string | null>(null)
const destinationId = ref<string | null>(null)
const trackingShow = ref(false)
const trackingShipment = ref<Shipment | null>(null)

function editContainer(container: BillDetail['containers'][number]) {
  editingContainer.value = container
  containerNoInput.value = container.containerNo || ''
}

async function saveContainer() {
  const billNo = detail.value?.billNo
  const container = editingContainer.value
  const containerNo = containerNoInput.value.trim()
  if (!billNo || !container || !containerNo || savingContainer.value) return
  savingContainer.value = true
  try {
    const updated = await bindBillContainer(
      billNo, container.containerNo, container.shipments.map(row => row.id), containerNo,
    )
    if (detail.value?.billNo === billNo) detail.value = updated
    editingContainer.value = null
    message.success('柜号已保存')
    await load()
  } catch (e) {
    message.error(apiErrorMessage(e, '保存柜号失败'))
  } finally {
    savingContainer.value = false
  }
}

const states = [
  { label: '全部状态', value: '' }, { label: '待绑航次', value: 'unbound' },
  { label: '待核对挂靠', value: 'review' }, { label: '已排期', value: 'planned' },
  { label: '已离港', value: 'departed' }, { label: '已到港', value: 'arrived' },
  { label: '有查验', value: 'inspection' },
]
const deliveryScopes = [
  { label: '未全部签收', value: 'open' },
  { label: '已全部签收', value: 'delivered' },
  { label: '全部提单', value: 'all' },
]
const countries = [{ label: '美国', value: 'US' }, { label: '加拿大', value: 'CA' }, { label: '全部国家', value: '' }]
const phases = [
  { key: 'export', label: '出口' }, { key: 'import', label: '进口' },
] as const
const billStatusTones: Record<BillOfLading['state'], string> = {
  unbound: 'slate',
  review: 'orange',
  planned: 'violet',
  departed: 'sky',
  arrived: 'teal',
}
const rowKey = (row: BillOfLading) => row.billNo
const focusedContainer = computed(() => route.name === 'bills-of-lading' && typeof route.query.container === 'string'
  ? route.query.container : null)
const canSave = computed(() => {
  const origin = portCalls.value.find(port => port.id === originId.value)
  const destination = portCalls.value.find(port => port.id === destinationId.value)
  return Boolean(voyageId.value && origin && destination && origin.sequence < destination.sequence && !portsLoading.value)
})

function stateLabel(value: BillOfLading['state']) {
  return states.find(option => option.value === value)?.label || '—'
}

function billStatus(row: BillOfLading) {
  if (row.deliveredCount === row.shipmentCount) return '已全部签收'
  if (row.deliveredCount > 0) return `签收 ${row.deliveredCount}/${row.shipmentCount}`
  return stateLabel(row.state)
}

function renderBillStatus(row: BillOfLading) {
  const delivered = row.deliveredCount === row.shipmentCount
  const tone = row.deliveredCount > 0 ? 'indigo' : billStatusTones[row.state]
  return h(NTag, {
    size: 'small',
    bordered: false,
    type: delivered ? 'success' : 'default',
    color: delivered ? undefined : { color: `var(--tag-${tone}-bg)`, textColor: `var(--tag-${tone}-fg)` },
  }, () => billStatus(row))
}

function customsLabel(phase: string, evidence: CustomsEvidence) {
  return evidence.status === 'inspection' ? `${phase}查验` : `${phase}已放行`
}

function renderDate(value: string | null | undefined, estimated = false) {
  return h('span', {
    title: value || undefined,
    class: ['whitespace-pre-line tabular-nums text-[13px] leading-snug', estimated || !value ? 'text-[var(--color-muted)]' : 'font-semibold'],
  }, dateText(value, true))
}

function conflict(voyage: string | null) {
  const assigned = detail.value?.binding?.vesselVoyage
  return Boolean(assigned && voyage && voyage.trim().toUpperCase() !== assigned.trim().toUpperCase())
}

let listRevision = 0
async function load() {
  const revision = ++listRevision
  loading.value = true
  error.value = ''
  try {
    const result = await listBillsOfLading({
      country: country.value, search: keyword.value, state: state.value,
      delivery_scope: deliveryScope.value,
      progress: viewMode.value === 'progress' || undefined,
      origin_port: originPort.value ?? undefined, destination_port: destinationPort.value ?? undefined,
      limit: pageSize, offset: (page.value - 1) * pageSize,
    })
    if (revision === listRevision) {
      items.value = result.items
      total.value = result.total
      portOptions.value = result.portOptions
      const lastPage = Math.max(1, Math.ceil(total.value / pageSize))
      if (page.value > lastPage) page.value = lastPage
    }
  } catch (e) {
    if (revision === listRevision) error.value = e instanceof Error ? e.message : '提单加载失败'
  } finally {
    if (revision === listRevision) loading.value = false
  }
}

const updateKeyword = useDebounceFn(() => { keyword.value = search.value.trim() }, 220)
watch(search, updateKeyword)
watch(country, () => {
  originPort.value = null
  destinationPort.value = null
}, { flush: 'sync' })
watch([country, state, deliveryScope, keyword, originPort, destinationPort], () => { page.value = 1 }, { flush: 'sync' })
watch([page, country, state, deliveryScope, keyword, originPort, destinationPort, viewMode], load)

let detailRevision = 0
async function openDetail(billNo: string, node: BillMilestoneKey | null = null) {
  focusedNode.value = node
  const revision = ++detailRevision
  detail.value = null
  detailLoading.value = true
  detailShow.value = true
  try {
    const bill = await getBillOfLading(billNo)
    if (revision === detailRevision) {
      detail.value = bill
      await nextTick()
      scrollToContainer()
    }
  } catch (e) {
    if (revision === detailRevision) message.error(e instanceof Error ? e.message : '提单详情加载失败')
  } finally {
    if (revision === detailRevision) detailLoading.value = false
  }
}

function scrollToContainer() {
  if (focusedContainer.value === null || !detailBody.value || route.query.billNo !== detail.value?.billNo) return
  const sections = Array.from(detailBody.value.querySelectorAll<HTMLElement>('[data-container-no]'))
  sections.find(section => section.dataset.containerNo === focusedContainer.value)?.scrollIntoView({ block: 'nearest' })
}

watch(() => [route.name, route.query.billNo, route.query.container], ([name, billNo], previous) => {
  if (name !== 'bills-of-lading') {
    detailShow.value = false
    return
  }
  if (typeof billNo === 'string' && billNo) {
    if (!detailShow.value || detail.value?.billNo !== billNo) void openDetail(billNo)
    else void nextTick(scrollToContainer)
  } else if (previous?.[0] === 'bills-of-lading' && previous[1]) {
    detailShow.value = false
  }
}, { immediate: true })

function closeDetail(show: boolean) {
  detailShow.value = show
  if (!show && route.name === 'bills-of-lading' && route.query.billNo) {
    void router.replace({ query: { ...route.query, billNo: undefined, container: undefined } })
  }
}

function openBoundVoyage() {
  const binding = detail.value?.binding
  if (binding?.vesselVoyage) {
    void router.push({
      name: 'vessel-schedules',
      query: { voyageId: binding.voyageId, portCallId: binding.needsReview ? undefined : binding.destinationCallId },
    })
  }
}

let vesselRevision = 0
async function searchVoyages(query: string) {
  const revision = ++vesselRevision
  vesselsLoading.value = true
  try {
    const result = await listVesselSchedules({ search: query, limit: 40 })
    if (revision !== vesselRevision) return
    const options = result.items.map(vessel => ({ label: vessel.vesselVoyage, value: vessel.id }))
    const selected = vesselOptions.value.find(option => option.value === voyageId.value)
    if (selected && !options.some(option => option.value === selected.value)) options.unshift(selected)
    vesselOptions.value = options
  } catch {
    if (revision === vesselRevision) bindingError.value = '船名航次加载失败'
  } finally {
    if (revision === vesselRevision) vesselsLoading.value = false
  }
}

let portsRevision = 0
async function loadPorts(id: string | null, origin: string | null = null, destination: string | null = null) {
  const revision = ++portsRevision
  voyageId.value = id
  originId.value = null
  destinationId.value = null
  portCalls.value = []
  bindingError.value = ''
  portsLoading.value = Boolean(id)
  if (!id) return
  try {
    const voyage = await getVesselSchedule(id)
    if (revision !== portsRevision) return
    portCalls.value = voyage.portCalls
    const originCall = portCalls.value.find(port => port.id === origin)
    const destinationCall = portCalls.value.find(port => port.id === destination)
    originId.value = originCall ? origin : null
    destinationId.value = originCall && destinationCall && destinationCall.sequence > originCall.sequence ? destination : null
  } catch {
    if (revision === portsRevision) bindingError.value = '挂靠港加载失败，请重新选择航次'
  } finally {
    if (revision === portsRevision) portsLoading.value = false
  }
}

function openBinding() {
  const binding = detail.value?.binding
  vesselOptions.value = binding?.vesselVoyage ? [{ label: binding.vesselVoyage, value: binding.voyageId }] : []
  bindingShow.value = true
  void loadPorts(binding?.vesselVoyage ? binding.voyageId : null, binding?.originCallId, binding?.destinationCallId)
  void searchVoyages('')
}

async function bindFromList(billNo: string) {
  await openDetail(billNo)
  if (detailShow.value && detail.value?.billNo === billNo) openBinding()
}

async function createVoyage(payload: VesselVoyagePayload) {
  if (creatingVoyage.value) return
  creatingVoyage.value = true
  try {
    const saved = await createVesselSchedule(payload)
    ++vesselRevision
    ++portsRevision
    vesselOptions.value = [
      { label: saved.vesselVoyage, value: saved.id },
      ...vesselOptions.value.filter(option => option.value !== saved.id),
    ]
    voyageId.value = saved.id
    portCalls.value = saved.portCalls
    originId.value = null
    destinationId.value = null
    vesselsLoading.value = false
    portsLoading.value = false
    bindingError.value = ''
    createVoyageShow.value = false
    message.success('航次已新增')
  } catch (e) {
    message.error(apiErrorMessage(e, '新增航次失败'))
  } finally {
    creatingVoyage.value = false
  }
}

async function save(unbind = false) {
  const bill = detail.value
  if (!bill || saving.value || (!unbind && !canSave.value)) return
  saving.value = true
  bindingError.value = ''
  try {
    detail.value = await bindBillOfLading(bill.billNo, unbind ? null : voyageId.value, originId.value, destinationId.value)
    bindingShow.value = false
    void load()
  } catch (e) {
    bindingError.value = e instanceof Error ? e.message : '航次保存失败'
  } finally {
    saving.value = false
  }
}

let trackingRevision = 0
async function openTracking(id: string) {
  const revision = ++trackingRevision
  const billNo = detail.value?.billNo
  try {
    const shipment = await getShipment(id)
    if (revision !== trackingRevision || !detailShow.value || detail.value?.billNo !== billNo) return
    trackingShipment.value = shipment
    trackingShow.value = true
  } catch {
    if (revision === trackingRevision) message.error('运单轨迹加载失败')
  }
}

async function reloadDetail() {
  const bill = detail.value
  if (!bill) return
  try {
    const refreshed = await getBillOfLading(bill.billNo)
    if (detail.value?.billNo === bill.billNo) detail.value = refreshed
  } catch {
    message.warning('提单刷新失败')
  }
}

function refreshDetail(shipment: Shipment) {
  trackingShipment.value = shipment
  void reloadDetail()
  void load()
}

function refreshBills() {
  void load()
  if (detailShow.value && detail.value) void reloadDetail()
}
onActivated(refreshBills)

const portTones: ReadonlyMap<string, string> = new Map([
  ['shanghai', 'sky'], ['上海', 'sky'], ['cnsha', 'sky'],
  ['ningbo', 'teal'], ['宁波', 'teal'], ['cnnbo', 'teal'],
  ['yantian', 'violet'], ['盐田', 'violet'], ['cnytn', 'violet'],
  ['xiamen', 'success'], ['厦门', 'success'], ['cnxmn', 'success'],
  ['los angeles', 'orange'], ['洛杉矶', 'orange'], ['uslax', 'orange'],
  ['long beach', 'cyan'], ['长滩', 'cyan'], ['uslgb', 'cyan'],
  ['new york', 'rose'], ['纽约', 'rose'], ['usnyc', 'rose'],
  ['oakland', 'indigo'], ['奥克兰', 'indigo'], ['usoak', 'indigo'],
])

function renderPorts(boundPort?: string | null, shipmentPorts?: string[] | null) {
  const ports = boundPort ? [boundPort] : shipmentPorts
  if (!ports?.length) return '—'

  return h('div', { class: 'flex flex-wrap gap-1' }, ports.map(port => {
    const tone = portTones.get(port.trim().toLowerCase()) ?? 'slate'
    return h('span', {
      class: 'max-w-full truncate rounded px-1.5 py-0.5 text-xs font-medium',
      style: { backgroundColor: `var(--tag-${tone}-bg)`, color: `var(--tag-${tone}-fg)` },
      title: port,
    }, port)
  }))
}

function renderBillNo(row: BillOfLading) {
  const numbers = row.billNo.split(/[,，;；\n]+/).map(value => value.trim()).filter(Boolean)
  return h('button', {
    type: 'button',
    class: 'flex max-w-full cursor-pointer items-center gap-1.5 text-left font-semibold text-[var(--color-accent)] hover:underline',
    title: row.billNo,
    onClick: () => openDetail(row.billNo),
  }, [
    h('span', { class: 'min-w-0 truncate' }, numbers[0] || row.billNo),
    numbers.length > 1
      ? h('span', { class: 'shrink-0 rounded bg-[var(--tag-violet-bg)] px-1 text-xs' }, `+${numbers.length - 1}`)
      : null,
  ])
}

function renderInspectionFilter(label: string) {
  return h('button', {
    type: 'button',
    class: 'cursor-pointer rounded hover:ring-1 hover:ring-[var(--tag-orange-fg)]',
    title: '筛选有查验的提单',
    onClick: () => { state.value = 'inspection' },
  }, [h(NTag, { size: 'small', type: 'warning', bordered: false }, () => label)])
}

const columns: DataTableColumns<BillOfLading> = [
  {
    type: 'expand',
    fixed: 'left',
    width: 42,
    renderExpand: row => h(BillVoyageExpansion, {
      bill: row,
      onBind: () => bindFromList(row.billNo),
      onDetail: () => openDetail(row.billNo),
    }),
  },
  { title: '提单号', key: 'billNo', fixed: 'left', width: 180, render: renderBillNo },
  { title: '柜号', key: 'containers', width: 150, ellipsis: { tooltip: true }, render: row => row.containers.map(c => c.containerNo).filter(Boolean).join('、') || '—' },
  { title: '票数', key: 'shipmentCount', width: 70, align: 'right' },
  { title: '装载类型', key: 'hasFcl', width: 88, render: row => h(
    NTag,
    { size: 'small', type: row.hasFcl ? 'info' : 'default', bordered: false },
    () => row.hasFcl ? '整柜' : '拼箱',
  ) },
  { title: '状态', key: 'billStatus', width: 124, render: renderBillStatus },
  { title: '国家', key: 'countries', width: 90, render: row => row.countries.join('、') || '—' },
  { title: '船名航次', key: 'voyage', width: 180, ellipsis: { tooltip: true }, render: row => row.binding?.vesselVoyage || '—' },
  { title: '起运港', key: 'originPort', width: 116, render: row => renderPorts(row.binding?.originPort, row.originPorts) },
  { title: '目的港', key: 'destinationPort', width: 116, render: row => renderPorts(row.binding?.destinationPort, row.destinationPorts) },
  { title: '预计离港', key: 'etd', width: 104, render: row => renderDate(row.binding?.etd, true) },
  { title: '实际离港', key: 'atd', width: 104, render: row => renderDate(row.binding?.atd) },
  { title: '预计到港', key: 'eta', width: 104, render: row => renderDate(row.binding?.eta, true) },
  { title: '实际到港', key: 'ata', width: 104, render: row => renderDate(row.binding?.ata) },
  { title: '清关', key: 'customs', minWidth: 166, render: row => {
    const tags = phases.flatMap(phase => {
      const states = row.containers.filter(c => !c.unassigned).map(c => c.customs[phase.key]?.status).filter(Boolean)
      if (states.includes('inspection')) return [renderInspectionFilter(`${phase.label}查验`)]
      if (states.length && states.length === row.containers.length && states.every(value => value === 'released')) {
        return [h('span', { class: 'rounded bg-[var(--tag-slate-bg)] px-1.5 py-0.5 text-xs text-secondary' }, `${phase.label}已放行`)]
      }
      return []
    })
    if (row.containers.some(c => c.unassigned && Object.values(c.customs).some(event => event?.status === 'inspection'))) {
      tags.push(renderInspectionFilter('查验柜号待核对'))
    }
    return tags.length ? h('div', { class: 'flex flex-wrap gap-1' }, tags) : '—'
  } },
]
const stages = [
  { label: '港前', color: '#3985d7', nodes: BILL_MILESTONES.slice(0, 3) },
  { label: '海运', color: '#0e9a9a', nodes: BILL_MILESTONES.slice(3, 5) },
  { label: '目的港', color: '#9271d9', nodes: BILL_MILESTONES.slice(5, 7) },
  { label: '派送', color: '#399b69', nodes: BILL_MILESTONES.slice(7) },
]

function renderStage(row: BillOfLading, stage: typeof stages[number]) {
  if (!row.progress) return '—'
  return h('div', { class: 'bill-stage' }, stage.nodes.map(({ key, label }) => {
    const { count, latest, missing } = row.progress![key]
    const phase = key === 'exportRelease' ? 'export' : key === 'importRelease' ? 'import' : null
    const inspection = phase && row.containers.some(c => c.customs[phase]?.status === 'inspection')
    const state = inspection ? 'inspection' : count === row.shipmentCount ? 'done' : count ? 'partial' : missing === row.shipmentCount ? 'missing' : 'empty'
    const title = [label, inspection ? '查验中' : '', `${count}/${row.shipmentCount} 票有记录`, missing ? `${missing} 票缺记录` : '', latest].filter(Boolean).join(' · ')
    return h('button', {
      class: ['bill-step', 'bill-step--' + state], type: 'button', title, 'aria-label': title,
      onClick: () => openDetail(row.billNo, key),
    }, [h('span', { class: 'bill-dot' }, inspection ? '!' : state === 'done' ? '✓' : ''),
        state === 'partial' ? h('small', `${count}/${row.shipmentCount}`) : null])
  }))
}

const progressColumns: DataTableColumns<BillOfLading> = [
  columns[0],
  { title: '提单号 / 柜号', key: 'billNo', width: 194, fixed: 'left', render: row => {
    const boxes = row.containers.map(c => c.containerNo).filter(Boolean).join('、')
    return h('div', { class: 'min-w-0' }, [renderBillNo(row),
      h('div', { class: 'truncate text-xs text-secondary', title: boxes }, boxes || '柜号未录入')])
  } },
  { title: '装载', key: 'load', width: 95, render: row => h('div', { class: 'text-xs' },
    [h('span', { class: row.hasFcl ? 'text-sky-600' : 'text-secondary' }, row.hasFcl ? '整柜' : '拼箱'), ` · ${row.shipmentCount}票`]) },
  { title: '船名航次', key: 'voyage', width: 154, ellipsis: { tooltip: true }, render: row => row.binding?.vesselVoyage || '—' },
  ...stages.map(stage => ({
    key: stage.label, width: 79 * stage.nodes.length,
    title: () => h('div', { class: 'bill-stage-heading', style: { '--stage': stage.color } }, [
      h('strong', stage.label), h('div', { class: 'bill-stage' }, stage.nodes.map(node =>
        h('span', { title: 'title' in node ? node.title : node.label }, node.label))),
    ]),
    render: (row: BillOfLading) => renderStage(row, stage),
  })),
  { title: '签收进度', key: 'signedProgress', width: 125, render: row => {
    if (!row.progress) return '—'
    const signed = row.deliveredCount
    return h('button', { class: 'w-full text-left text-xs tabular-nums', onClick: () => openDetail(row.billNo, 'signed') },
      [`${signed} / ${row.shipmentCount} 票`, h('div', { class: 'bill-meter' },
        [h('div', { style: { width: signed / row.shipmentCount * 100 + '%', background: signed === row.shipmentCount ? '#16a875' : 'var(--color-accent)' } })])])
  } },
]
useWorkspaceRefresh(refreshBills, false)
</script>

<template>
  <div class="flex h-full min-h-0 flex-col gap-2">
    <header class="workspace-filter-row flex min-w-0 shrink-0 items-center gap-2 overflow-x-auto pb-1">
      <h1 class="page-h2 mr-2 shrink-0 whitespace-nowrap">提单管理</h1>
      <span class="shrink-0 whitespace-nowrap text-sm tabular-nums text-[var(--color-muted)]">{{ total }} 个提单</span>
      <NRadioGroup v-model:value="viewMode" size="small" class="shrink-0 whitespace-nowrap">
        <NRadioButton value="list">列表</NRadioButton>
        <NRadioButton value="progress">节点进度</NRadioButton>
      </NRadioGroup>
      <div class="min-w-48 flex-1">
        <NInput v-model:value="search" size="small" clearable placeholder="提单号／柜号／船名航次" aria-label="搜索提单" />
      </div>
      <div class="w-28 shrink-0">
        <NSelect v-model:value="country" :options="countries" size="small" aria-label="国家" />
      </div>
      <div class="w-32 shrink-0">
        <NSelect v-model:value="deliveryScope" :options="deliveryScopes" size="small" aria-label="签收情况" />
      </div>
      <div class="w-32 shrink-0">
        <NSelect v-model:value="state" :options="states" size="small" aria-label="提单状态" />
      </div>
      <div class="w-36 shrink-0">
        <NSelect v-model:value="originPort" :options="portOptions.origins" size="small" filterable clearable placeholder="起运港" aria-label="起运港筛选" />
      </div>
      <div class="w-36 shrink-0">
        <NSelect v-model:value="destinationPort" :options="portOptions.destinations" size="small" filterable clearable placeholder="目的港" aria-label="目的港筛选" />
      </div>
    </header>
    <p v-if="error" role="alert" class="text-sm text-red-600">{{ error }} <NButton text @click="load">重试</NButton></p>
    <div class="panel min-h-0 flex-1 overflow-hidden p-0">
      <NDataTable
        :columns="viewMode === 'progress' ? progressColumns : columns"
        :data="items"
        :row-key="rowKey"
        :loading="loading"
        :scroll-x="viewMode === 'progress' ? 1321 : 1738"
        :bordered="false"
        size="small"
        sticky-expanded-rows
        flex-height
        class="h-full"
      />
    </div>
    <footer v-if="viewMode === 'progress' || total > pageSize" class="flex flex-wrap items-center gap-2">
      <div v-if="viewMode === 'progress'" class="flex items-center gap-4 text-xs text-secondary">
        <span><b class="text-emerald-600">●</b> 全部有记录</span>
        <span><b class="text-amber-500">●</b> 部分有记录</span>
        <span><b class="text-rose-500">●</b> 查验中</span>
        <span><b class="text-slate-400">●</b> 缺记录</span>
        <span><b class="text-slate-400">○</b> 待更新</span>
      </div>
      <NPagination v-if="total > pageSize" v-model:page="page" :page-size="pageSize" :item-count="total" class="ml-auto" />
    </footer>
  </div>

  <NDrawer :show="detailShow" :width="'min(980px, 100vw)'" :mask-closable="!bindingShow && !trackingShow" :close-on-esc="!bindingShow && !trackingShow" @update:show="closeDetail" @after-enter="scrollToContainer">
    <NDrawerContent :title="detail?.billNo || '提单详情'" closable>
      <NSpin :show="detailLoading">
        <div v-if="detail" ref="detailBody" class="bill-detail space-y-3">
          <section class="panel space-y-2 p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <NButton v-if="detail.binding?.vesselVoyage" text type="primary" title="在船期监控查看此航次" @click="openBoundVoyage">{{ detail.binding.vesselVoyage }}</NButton>
                <strong v-else>船名航次</strong>
                <NTag size="small" :type="detail.binding?.needsReview ? 'warning' : 'default'">{{ stateLabel(detail.state) }}</NTag>
              </div>
              <NButton size="small" secondary @click="openBinding">{{ detail.binding ? '修改绑定' : '绑定航次' }}</NButton>
            </div>
            <div v-if="detail.binding" class="grid gap-2 text-sm sm:grid-cols-2">
              <div><strong>{{ detail.binding.originPort || '起运港' }}</strong><p>实际离港 {{ dateText(detail.binding.atd) }} · 预计 {{ dateText(detail.binding.etd) }}</p></div>
              <div><strong>{{ detail.binding.destinationPort || '目的港' }}</strong><p>实际到港 {{ dateText(detail.binding.ata) }} · 预计 {{ dateText(detail.binding.eta) }}</p></div>
            </div>
          </section>
          <section v-for="container in detail.containers" :key="container.containerNo || ''" class="panel space-y-3 p-3"
            :data-container-no="container.containerNo ?? ''"
            :class="{ 'ring-1 ring-[var(--color-accent-text)]': focusedContainer === (container.containerNo ?? '') }">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="font-semibold">{{ container.containerNo || (container.unassigned ? '柜号待核对' : '柜号未录入') }}</h3>
              <span class="text-sm text-[var(--color-muted)]">{{ container.shipmentCount }} 票</span>
              <template v-for="phase in phases" :key="phase.key">
                <NTag v-if="container.customs[phase.key]" size="small" :type="container.customs[phase.key]?.status === 'inspection' ? 'warning' : 'success'">
                  {{ customsLabel(phase.label, container.customs[phase.key]!) }}
                </NTag>
              </template>
              <NButton style="margin-left: auto" size="small" secondary @click="editContainer(container)">
                {{ container.containerNo ? '修改柜号' : '补填柜号' }}
              </NButton>
            </div>
            <dl v-if="Object.values(container.customs).some(Boolean)" class="bill-evidence">
              <template v-for="phase in phases" :key="phase.key">
                <div v-if="container.customs[phase.key]" :class="{ inspection: container.customs[phase.key]?.status === 'inspection' }">
                  <dt>
                    <strong>{{ phase.label }}来源 · {{ container.customs[phase.key]?.shipmentNo }}</strong>
                    <time>{{ container.customs[phase.key]?.time }}</time>
                  </dt>
                  <dd v-if="container.customs[phase.key]?.description">{{ container.customs[phase.key]?.description }}</dd>
                </div>
              </template>
            </dl>
            <table class="bill-waybills" :class="{ 'has-node': focusedNode }">
              <thead>
                <tr>
                  <th class="bill-number">运单号 / 客户</th>
                  <th class="bill-channel">派送仓 / 渠道</th>
                  <th class="bill-status">明细状态</th>
                  <th v-if="focusedNode" class="bill-node">
                    <NTag closable size="small" @close="focusedNode = null">{{ nodeLabel }}</NTag>
                  </th>
                  <th>最新内部轨迹</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in container.shipments" :key="row.id">
                  <td>
                    <NButton text type="primary" @click="openTracking(row.id)">{{ row.shipmentNo }}</NButton>
                    <div class="bill-secondary" :title="row.customer || ''">{{ row.customer || '—' }}</div>
                  </td>
                  <td>
                    <strong>{{ row.addressCode || '—' }}</strong>
                    <div class="bill-secondary" :title="row.channelNameZh || row.channelCode || ''">
                      {{ row.channelNameZh || row.channelCode?.trim() || '—' }}
                    </div>
                  </td>
                  <td>
                    <NEllipsis>{{ routeStatusLabelZh(row.routeStatus) || '—' }}</NEllipsis>
                    <NTag v-if="conflict(row.vesselVoyage)" size="small" type="warning" :title="row.vesselVoyage || ''">航次不一致</NTag>
                  </td>
                  <td v-if="focusedNode">
                    <time v-if="row.milestones?.[focusedNode]" class="text-emerald-600">
                      {{ row.milestones[focusedNode]?.time || '已记录' }}
                    </time>
                    <span v-else class="text-amber-600">暂无记录</span>
                  </td>
                  <td class="bill-latest">
                    <time v-if="row.latestTrackingTime">{{ row.latestTrackingTime }}</time>
                    <NEllipsis :line-clamp="2" expand-trigger="click" :tooltip="false">{{ row.latestTrackingDesc || '—' }}</NEllipsis>
                  </td>
                </tr>
              </tbody>
            </table>
          </section>
        </div>
      </NSpin>
    </NDrawerContent>
  </NDrawer>

  <NModal
    :show="editingContainer !== null"
    preset="card"
    :title="editingContainer?.containerNo ? '修改柜号' : '补填柜号'"
    :style="{ width: 'min(420px, calc(100vw - 2rem))' }"
    :mask-closable="!savingContainer"
    :close-on-esc="!savingContainer"
    :closable="!savingContainer"
    @update:show="show => { if (!show && !savingContainer) editingContainer = null }"
  >
    <form class="space-y-3" @submit.prevent="saveContainer">
      <label class="block space-y-1">
        <span class="text-sm">柜号</span>
        <NInput v-model:value="containerNoInput" placeholder="输入集装箱号" :disabled="savingContainer" autofocus />
      </label>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-sm text-[var(--color-muted)]">应用到本组 {{ editingContainer?.shipmentCount }} 票运单</span>
        <div class="flex gap-2">
          <NButton :disabled="savingContainer" @click="editingContainer = null">取消</NButton>
          <NButton type="primary" attr-type="submit" :loading="savingContainer" :disabled="!containerNoInput.trim()">保存</NButton>
        </div>
      </div>
    </form>
  </NModal>

  <NModal :show="bindingShow && !createVoyageShow" preset="card" title="绑定船名航次" :style="{ width: 'min(640px, calc(100vw - 2rem))' }" :mask-closable="!saving" :close-on-esc="!saving" :closable="!saving" @update:show="bindingShow = $event">
    <div class="space-y-3">
      <div class="flex items-end gap-2">
        <label class="block min-w-0 flex-1 text-sm">船名航次
          <NSelect :value="voyageId" :options="vesselOptions" :loading="vesselsLoading" :disabled="saving" filterable remote placeholder="搜索现有航次" aria-label="船名航次" @search="searchVoyages" @update:value="id => loadPorts(id)" />
        </label>
        <NButton secondary :disabled="saving" @click="createVoyageShow = true">新增航次</NButton>
      </div>
      <NSpin v-if="voyageId && (portsLoading || portCalls.length)" :show="portsLoading">
        <BillPortCallPicker v-if="portCalls.length" :key="voyageId"
          v-model:origin-id="originId" v-model:destination-id="destinationId"
          :ports="portCalls" :disabled="saving || portsLoading" />
        <div v-else class="min-h-16" />
      </NSpin>
      <p v-else-if="voyageId && !bindingError" class="text-sm text-[var(--color-muted)]">该航次暂无挂靠港。</p>
      <p v-if="bindingError" role="alert" class="text-sm text-red-600">{{ bindingError }}</p>
      <div class="flex items-center gap-2">
        <NButton v-if="detail?.binding" quaternary :disabled="saving" @click="save(true)">解除绑定</NButton>
        <div class="ml-auto flex gap-2">
          <NButton :disabled="saving" @click="bindingShow = false">取消</NButton>
          <NButton type="primary" :loading="saving" :disabled="!canSave" @click="save()">保存</NButton>
        </div>
      </div>
    </div>
  </NModal>
  <VoyageFormModal v-if="bindingShow" v-model:show="createVoyageShow" mode="create" :initial="null" :submitting="creatingVoyage" require-port-pair @submit="createVoyage" />
  <ShipmentTrackingDrawer v-model:show="trackingShow" :shipment="trackingShipment" @shipment-updated="refreshDetail" />
</template>

<style scoped>
.bill-detail { container-type: inline-size; }
.bill-evidence {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 8px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.bill-evidence > div {
  padding: 8px 10px;
  border-radius: 6px;
  border-left: 3px solid #16a875;
  background: var(--color-btn-ghost-bg);
}
.bill-evidence .inspection { border-color: #e99820; }
.bill-evidence dt {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 2px 8px;
  margin-bottom: 3px;
}
.bill-waybills {
  table-layout: fixed;
  width: 100%;
  text-align: left;
  font-size: 13px;
  line-height: 1.5;
}
.bill-waybills th {
  white-space: nowrap;
  background: var(--color-btn-ghost-bg);
  color: var(--color-fg-secondary);
  padding: 7px 8px;
}
.bill-number { width: 168px; }
.bill-channel { width: 148px; }
.bill-status { width: 116px; }
.bill-node { width: 108px; }
.bill-waybills td {
  vertical-align: top;
  padding: 10px 8px;
  border-bottom: 1px solid var(--color-border);
  overflow-wrap: anywhere;
}
.bill-waybills tr:last-child td { border-bottom: none; }
.bill-waybills tbody tr:hover { background: var(--color-btn-ghost-bg); }
.bill-waybills :deep(.n-button) { max-width: 100%; white-space: normal; line-height: 1.5; }
.bill-secondary, .bill-detail time {
  display: block;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.bill-secondary, .bill-evidence time, .bill-latest time { color: var(--color-muted); }
.bill-secondary { margin-top: 3px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.bill-latest :deep(.n-ellipsis) { white-space: pre-wrap; overflow-wrap: anywhere; }
@container (max-width: 760px) {
  .bill-waybills, .bill-waybills thead, .bill-waybills tbody { display: block; }
  .bill-waybills tr { display: grid; grid-template-columns: 168px 1fr 116px 108px; }
  .bill-waybills:not(.has-node) tr { grid-template-columns: 168px 1fr 116px; }
  .bill-waybills th { width: auto; }
  .bill-waybills th:last-child { display: none; }
  .bill-waybills td { border: none; min-width: 0; padding-bottom: 4px; }
  .bill-waybills .bill-latest { grid-column: 1 / -1; padding: 4px 8px 10px; }
  .bill-waybills tbody tr { border-bottom: 1px solid var(--color-border); }
}
@container (max-width: 540px) {
  .bill-waybills tr, .bill-waybills:not(.has-node) tr {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .bill-waybills th:nth-child(-n+2), .bill-waybills th:nth-child(3):nth-last-child(2) { display: none; }
}
</style>

<style>
.bill-stage-heading { text-align: center; font-size: 12px; }
.bill-stage-heading strong {
  display: block; border-top: 2px solid var(--stage); padding: 3px 0; margin-bottom: 4px;
  background: color-mix(in srgb, var(--stage) 9%, transparent);
}
.bill-stage { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; text-align: center; }
.bill-step { position: relative; display: grid; place-items: center; height: 36px; cursor: pointer; }
.bill-step:not(:first-child)::before, .bill-step:not(:last-child)::after {
  content: ''; position: absolute; top: 50%; width: 50%; border-top: 2px dashed var(--color-border);
}
.bill-step::before { left: 0; }
.bill-step::after { right: 0; }
.bill-step--done:has(+ .bill-step--done)::after, .bill-step--done + .bill-step--done::before {
  border-top: 2px solid #74cbb0;
}
.bill-dot {
  z-index: 1; display: grid; place-items: center; width: 15px; height: 15px; border-radius: 50%;
  color: white; background: var(--color-elevated); border: 2px solid #abb5c3; font: bold 10px/1 sans-serif;
}
.bill-step--missing .bill-dot { background: #94a3b8; border-color: #94a3b8; }
.bill-step--done .bill-dot { background: #16a875; border-color: #16a875; }
.bill-step--partial .bill-dot { background: #f59e0b; border-color: #f59e0b; }
.bill-step--inspection .bill-dot { background: #e14458; border-color: #e14458; }
.bill-step:hover .bill-dot { box-shadow: 0 0 0 4px #8883; }
.bill-step small { position: absolute; top: 26px; font: 10px/1.2 sans-serif; }
.bill-meter { border-radius: 4px; background: var(--color-border); overflow: hidden; margin-top: 5px; }
.bill-meter div { height: 5px; }
</style>
