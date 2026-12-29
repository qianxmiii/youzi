<script setup lang="ts">
import { computed, ref, watch, onUnmounted } from 'vue'
import { NButton, NEmpty, NInput, NModal, NSelect, NSpin, NTab, NTabs, useMessage } from 'naive-ui'
import { Check, Pencil, Plus, TriangleAlert } from 'lucide-vue-next'
import { useNow } from '@vueuse/core'
import { getShipmentOperations, getShipmentTrackingMilestones, updateShipment, type ShipmentOperation } from '@/api/shipments'
import { formatDateYmd } from '@/utils/formatDateTime'
import { shipmentOverview } from '@/utils/shipmentOverview'
import { routeStatusLabelZh } from '@/constants/shipmentRouteStatus'
import type { BillShipmentMilestones } from '@/constants/billMilestones'
import type { Shipment } from '@/types/shipment'
import { carrierVisible, displayCarrier } from '@/composables/useCarrierPrivacy'
import { EXPRESS_CODE_OPTIONS } from '@/constants/expressCodes'
import { normalizeLastMileTrackingNumber } from '@/utils/lastMileTracking'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import BillShipmentTimeline from './BillShipmentTimeline.vue'
import ShipmentTrackingPanel from './ShipmentTrackingPanel.vue'
import ShipmentExceptionHistory from './ShipmentExceptionHistory.vue'

const props = defineProps<{
  shipment: Shipment
  exceptionLabels?: Record<string, string>
  routeLabels?: Record<string, string>
  addressType?: string
  carrierOptions: { label: string; value: string }[]
  loadingCarriers: boolean
  busy: boolean
}>()
const emit = defineEmits<{ 'shipment-updated': [row: Shipment]; 'append-remark': [row: Shipment] }>()
const tabs = ['基本信息', '运输轨迹', '费用信息', '异常记录', '操作日志'] as const
const tab = defineModel<string>('tab', { default: '基本信息' })
const routeTab = defineModel<'internal' | 'carrier'>('routeTab', { default: 'internal' })
const milestones = ref<BillShipmentMilestones>()
const now = useNow({ interval: 60000 })
const stats = computed(() => shipmentOverview(props.shipment, milestones.value || {}, formatDateYmd(now.value)))
const message = useMessage()
const copied = ref('')
const saved = ref('')
let copyTimer: ReturnType<typeof setTimeout>
let savedTimer: ReturnType<typeof setTimeout>
onUnmounted(() => { clearTimeout(copyTimer); clearTimeout(savedTimer) })
async function copyValue(label: string, value: string | number) {
  try {
    await navigator.clipboard.writeText(String(value))
    copied.value = label
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copied.value = '' }, 1400)
  } catch { message.error('复制失败') }
}

const quickEdit = ref<{ key: keyof Shipment; label: string; original: string } | null>(null)
const input = ref('')
const saving = ref(false)
const editValue = computed(() => {
  const key = quickEdit.value?.key
  if (key === 'trackingNumber' || key === 'carrierId') return normalizeLastMileTrackingNumber(input.value) || null
  if (key === 'carrierCode' || key === 'expressCode') return input.value.trim() || null
  return input.value.trim()
})
const unchanged = computed(() => (editValue.value ?? '') === quickEdit.value?.original)
function editField(key: keyof Shipment, label: string) {
  input.value = String(props.shipment[key] ?? '')
  quickEdit.value = { key, label, original: input.value }
}
async function saveField() {
  const field = quickEdit.value
  if (!field || saving.value || unchanged.value) return
  saving.value = true
  try {
    const row = await updateShipment(props.shipment.id, { [field.key]: editValue.value })
    emit('shipment-updated', { ...props.shipment, ...row })
    quickEdit.value = null
    saved.value = field.label
    clearTimeout(savedTimer)
    savedTimer = setTimeout(() => { saved.value = '' }, 1800)
    message.success(field.label + '已更新')
  } catch (error) {
    message.error(error instanceof Error ? error.message : '修改失败')
  } finally { saving.value = false }
}
const history = ref<ShipmentOperation[]>([])
const loading = ref(false)
const failed = ref(false)
let revision = 0
async function load() {
  const request = ++revision
  const id = props.shipment.id
  failed.value = false
  loading.value = false
  if (tab.value !== '基本信息' && tab.value !== '操作日志') return
  loading.value = true
  try {
    if (tab.value === '基本信息') {
      const data = await getShipmentTrackingMilestones(id)
      if (request === revision) milestones.value = data
    } else {
      const data = await getShipmentOperations(id)
      if (request === revision) history.value = data.items
    }
  } catch {
    if (request === revision) failed.value = true
  } finally {
    if (request === revision) loading.value = false
  }
}
watch(tab, load, { immediate: true })

type Field = [string, string | number | null | undefined, (keyof Shipment)?]
const groups = computed<{title: string; fields: Field[]}[]>(() => {
  const s = props.shipment
  return [
    { title: '订单资料', fields: [
      ['客户订单号', s.customerNo, 'customerNo'], ['关联单号', s.refShipmentNo, 'refShipmentNo'], ['品名', s.productName, 'productName'],
      ['收货仓', s.originWarehouseCode, 'originWarehouseCode'], ['供应商', s.supplierName, 'supplierName'], ['入仓时间', s.warehouseEntryTime],
      ['实重 (kg)', s.actualWeight], ['计费重 (kg)', s.chargedWeight], ['体积 (m³)', s.volumeCbm],
    ] },
    { title: '派送信息', fields: [
      ['地址类型', props.addressType || s.addressType], ['派送仓库', s.addressCode, 'addressCode'], ['邮编', s.zipcode, 'zipcode'],
      ['货件号', s.customerShipmentId, 'customerShipmentId'], ['预约号', s.amazonRefId, 'amazonRefId'], ['预计送仓', s.expectedDeliveryTime],
      ['派送地址', s.deliveryAddress, 'deliveryAddress'], ['签收时间', s.deliveredTime],
    ] },
    { title: '承运与尾程', fields: [
      ['承运商', displayCarrier(s.carrierNameZh || s.carrierCode), 'carrierCode'], ['承运单号', displayCarrier(s.carrierId), 'carrierId'],
      ['转单号', displayCarrier(s.trackingNumber), 'trackingNumber'], ['尾程快递', displayCarrier(s.expressCode), 'expressCode'],
    ] },
    { title: '提单与船期', fields: [
      ['提单号', s.billOfLadingNo, 'billOfLadingNo'], ['柜号', s.containerNo, 'containerNo'],
      ['船名航次', s.vesselVoyage || [s.vesselName, s.voyageNo].filter(Boolean).join(' ')],
      ['起运港', s.originPortCode, 'originPortCode'], ['预计离港', s.etd], ['实际离港', s.atd],
      ['目的港', s.destinationPortCode, 'destinationPortCode'], ['预计到港', s.eta], ['实际到港', s.ata],
    ] },
  ]
})
const currency = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })
const fees = computed(() => {
  const s = props.shipment
  return [
    { label: '应收', value: s.receivableCny }, { label: '应付', value: s.payableCny },
    { label: '利润', value: s.profitCny }, { label: '利润率', value: s.profitRate, percent: true },
  ]
})
const fieldNames: Record<string,string> = {
  customer: '客户', customer_no: '客户订单号', ref_shipment_no: '关联单号', status_code: '运单状态',
  channel_code: '渠道', country_code: '国家', ctns: '件数', payment_status: '付款状态', product_name: '品名',
  address_code: '派送仓库', address_type: '地址类型', zipcode: '邮编', delivery_address: '派送地址',
  supplier_name: '供应商', origin_warehouse_code: '收货仓', customer_shipment_id: '货件号', amazon_ref_id: '预约号',
  carrier_code: '承运商', carrier_id: '承运单号', tracking_number: '转单号', express_code: '尾程快递',
  bill_of_lading_no: '提单号', container_no: '柜号', vessel_name: '船名', voyage_no: '航次', vessel_voyage: '船名航次',
  origin_port_code: '起运港', destination_port_code: '目的港', etd: '预计离港', eta: '预计到港',
  atd: '实际离港', ata: '实际到港', delivered_time: '签收时间', warehouse_entry_time: '入仓时间',
  expected_delivery_time: '预计送仓',
  charged_weight: '计费重', actual_weight: '实重', volume_cbm: '体积', waybill_id: '运单标识',
  route_status: '明细状态', amz_push_dest_port: '推送目的港', amz_push_origin_port: '推送起运港',
}
</script>

<template>
  <NTabs v-model:value="tab" type="line" class="detail-tabs">
    <NTab v-for="name in tabs" :key="name" :name="name">{{ name }}</NTab>
  </NTabs>
  <div :key="tab" class="detail-pane">
  <div v-if="failed" role="alert" class="my-3 text-sm">加载失败 <NButton text type="primary" @click="load">重试</NButton></div>
  <div v-if="tab === '基本信息'">
    <button v-if="shipment.exceptionCode" type="button" class="exception-strip" @click="tab = '异常记录'">
      <TriangleAlert :size="16" />
      <strong>{{ exceptionLabels?.[shipment.exceptionCode] || shipment.exceptionCode }}</strong>
      <span v-if="shipment.exceptionDurationLabel">已持续 {{ shipment.exceptionDurationLabel }}</span>
      <span class="ml-auto">查看异常 ›</span>
    </button>
    <div class="mb-2 flex items-center gap-3">
      <h3 class="font-semibold">运输进度</h3>
      <span class="text-xs text-[var(--edit-accent)]">{{ routeStatusLabelZh(shipment.routeStatus, routeLabels) }}</span>
    </div>
    <NSpin v-if="!failed" :show="loading">
      <BillShipmentTimeline :shipment-no="shipment.shipmentNo" :milestones="milestones" />
      <dl class="my-3 grid grid-cols-2 gap-y-3 rounded-md bg-[var(--edit-tint)] py-3 sm:grid-cols-3 xl:grid-cols-6" aria-label="运输概览">
        <div v-for="stat in stats" :key="stat.label" class="px-3" :title="stat.hint">
          <dt class="text-xs text-[var(--color-nav-fg)]">{{ stat.label }}</dt>
          <dd class="mt-1 text-sm font-semibold tabular-nums" :class="{ 'text-[var(--edit-accent)]': stat.accent, 'text-red-500': stat.warning }">{{ stat.value }}</dd>
        </div>
      </dl>
    </NSpin>
    <section class="rounded-md border border-[var(--color-border)] px-3 py-2 text-sm">
      <div class="flex items-center justify-between">
        <h3 class="font-semibold">内部备注</h3>
        <NButton size="tiny" secondary type="primary" :disabled="busy || !shipment.waybillId" :title="shipment.waybillId ? '追加到 DPS 最新备注' : '请先更新运单'" @click="emit('append-remark', shipment)">
          <Plus :size="13" />追加
        </NButton>
      </div>
      <button v-if="shipment.remark?.trim()" type="button" title="点击复制内部备注" class="mt-1 max-h-28 w-full cursor-pointer overflow-auto whitespace-pre-wrap break-words text-left hover:text-[var(--edit-accent)]" @click="copyValue('内部备注', shipment.remark)">{{ shipment.remark }}<Check v-if="copied === '内部备注'" class="inline text-emerald-600" :size="15" /></button>
      <p v-else class="text-xs text-[var(--color-nav-fg)]">暂无内部备注</p>
    </section>
    <section v-for="group in groups" :key="group.title" class="detail-section">
      <h3 class="flex items-center gap-2 font-semibold">
        {{ group.title }}
        <template v-if="group.title === '承运与尾程'">
          <CarrierVisibilityToggle />
          <span v-if="!carrierVisible" class="text-xs font-normal text-[var(--color-nav-fg)]">点击眼睛显示并编辑</span>
        </template>
      </h3>
      <dl class="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        <div v-for="[label, value, field] in group.fields" :key="label" class="detail-field flex gap-2" :class="{ 'sm:col-span-2': label === '派送地址', 'just-saved': saved === label }">
          <dt class="w-20 shrink-0 text-[var(--color-nav-fg)]">{{ label }}</dt>
          <dd class="flex min-w-0 items-start gap-1 font-medium">
            <span v-if="value == null || value === '' || value === '—' || value === '***'">{{ value || '—' }}</span>
            <button v-else type="button" class="min-w-0 cursor-pointer break-all text-left hover:text-[var(--edit-accent)]" :title="'复制' + label" @click="copyValue(label, value)">{{ value }}</button>
            <Check v-if="copied === label" :size="15" class="mt-0.5 shrink-0 text-emerald-600" />
            <button v-if="field && value !== '***'" type="button" class="field-pencil" :disabled="busy" :aria-label="'修改' + label" :title="'修改' + label" @click="editField(field, label)"><Pencil :size="13" /></button>
          </dd>
        </div>
      </dl>
    </section>
  </div>
  <ShipmentTrackingPanel v-else-if="tab === '运输轨迹'" mode="drawer" :shipment="shipment" :shipment-id="shipment.id"
    :initial-tab="routeTab" @tab-selected="routeTab = $event"
    @shipment-updated="$emit('shipment-updated', $event)" />
  <section v-else-if="tab === '费用信息'">
    <h3 class="mb-3 font-semibold">DPS 费用明细（人民币）</h3>
    <dl class="grid grid-cols-2 gap-4 rounded-md bg-[var(--edit-tint)] p-4 lg:grid-cols-4">
      <div v-for="fee in fees" :key="fee.label">
        <dt class="text-xs text-[var(--color-nav-fg)]">{{ fee.label }}</dt>
        <dd class="mt-1 text-lg font-semibold tabular-nums" :class="{ 'text-red-500': (fee.value ?? 0) < 0 }">
          {{ fee.value == null ? '—' : fee.percent ? fee.value + '%' : currency.format(fee.value) }}
        </dd>
      </div>
    </dl>
    <p class="mt-3 text-xs text-[var(--color-nav-fg)]">缺失数据以「—」显示。利润及利润率采用 DPS 返回值。</p>
  </section>
  <ShipmentExceptionHistory v-else-if="tab === '异常记录'" :shipment-id="shipment.id" :shipment="shipment" :label-by-code="exceptionLabels" />
  <NSpin v-else-if="!failed" :show="loading">
    <p class="mb-2 text-xs text-[var(--color-nav-fg)]">最近 100 条编辑、批量标识及货件号与预约号推送记录</p>
    <NEmpty v-if="!loading && !history.length" description="暂无操作记录" class="my-8" />
    <div v-for="(op, index) in history" :key="index" class="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-[var(--color-border)] py-3 text-sm">
      <time class="tabular-nums text-[var(--color-nav-fg)]">{{ op.recordedAt }}</time>
      <strong>{{ op.action }}</strong>
      <span class="min-w-0 flex-1">{{ op.fields?.split(',').map(k => fieldNames[k] || k).join('、') }}</span>
      <span>{{ op.result }}</span>
    </div>
  </NSpin>
  </div>
  <NModal :show="!!quickEdit" preset="card" :title="'修改' + (quickEdit?.label || '')" style="width: min(440px, 94vw)"
    :closable="!saving" :mask-closable="false" :close-on-esc="!saving" @update:show="open => { if (!open) quickEdit = null }">
    <p class="mb-2 text-xs text-[var(--color-nav-fg)]">{{ shipment.shipmentNo }} · 仅更新本地运单</p>
    <NSelect v-if="quickEdit?.key === 'carrierCode' || quickEdit?.key === 'expressCode'"
      :value="input || null" :options="quickEdit.key === 'carrierCode' ? carrierOptions : EXPRESS_CODE_OPTIONS"
      :loading="quickEdit.key === 'carrierCode' && loadingCarriers"
      :placeholder="quickEdit.key === 'carrierCode' ? '选择承运商' : '自动识别'"
      :disabled="saving" clearable filterable @update:value="input = $event ?? ''" />
    <NInput v-else v-model:value="input" :type="quickEdit?.key === 'deliveryAddress' ? 'textarea' : 'text'" :disabled="saving" autofocus clearable
      @keydown.enter="event => { if (!event.isComposing && quickEdit?.key !== 'deliveryAddress') saveField() }" />
    <template #footer>
      <div class="flex justify-end gap-2">
        <NButton :disabled="saving" @click="quickEdit = null">取消</NButton>
        <NButton type="primary" :loading="saving" :disabled="unchanged" @click="saveField">保存</NButton>
      </div>
    </template>
  </NModal>
</template>

<style scoped>
.field-pencil {
  padding: 4px;
  cursor: pointer;
  color: var(--edit-accent);
  border-radius: 4px;
}
@media (hover: hover) {
  .detail-field:not(:hover):not(:focus-within) .field-pencil { opacity: 0; }
}
.field-pencil:hover { background: var(--edit-tint); }
.exception-strip {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 12px;
  margin-bottom: 14px;
  font-size: 13px;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 6px;
  cursor: pointer;
}
[data-theme='dark'] .exception-strip { color: #fcd991; border-color: #82511f; background: #372817; }
@media (prefers-reduced-motion: no-preference) {
  .detail-pane { animation: pane-enter 160ms ease-out; }
  .just-saved { animation: saved 1.6s ease-out; }
  @keyframes pane-enter { from { opacity: .4; transform: translateY(4px); } }
  @keyframes saved { from { background: rgb(16 185 129 / 22%); } to { background: transparent; } }
}
.detail-tabs {
  position: sticky;
  top: 0;
  z-index: 3;
  margin-bottom: 18px;
  background: var(--n-color, var(--color-panel));
}
.detail-section {
  margin-top: 20px;
  font-size: 13px;
  line-height: 1.6;
}
.detail-section h3 {
  margin-bottom: 12px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--color-border);
  font-size: 14px;
}
</style>
