<script setup lang="ts">
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import {
  NButton,
  NDatePicker,
  NDrawer,
  NDrawerContent,
  NDropdown,
  NForm,
  NFormItem,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSpace,
  NTab,
  NTabs,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { createReusableTemplate } from '@vueuse/core'
import { Bell, BellRing, ChevronLeft, ChevronRight, Copy, FileText, Maximize2, Minimize2, Pencil } from 'lucide-vue-next'
import ShipmentDetailTabs from './ShipmentDetailTabs.vue'
import BatchCreateShipments from './BatchCreateShipments.vue'
import { listCodeTableRows } from '@/api/codeTables'
import { useDictLabels } from '@/composables/useDictLabels'
import type { CodeTableRow } from '@/types/codeTable'
import type { Shipment, ShipmentPayload } from '@/types/shipment'
import { emptyShipmentForm } from '@/types/shipment'
import { PAYMENT_STATUS_EDIT_OPTIONS } from '@/constants/shipmentFilters'
import { buildChannelSelectOptions } from '@/utils/channelFilterOptions'
import {
  buildCarrierFormSelectOptionsWithCurrent,
  resolveCarrierFormSelectValue,
} from '@/utils/carrierFilterOptions'
import {
  dateOnlyToTimestamp,
  formatDateOnlyForApi,
  formatDateYmd,
  formatTimestampForApi,
  parseDateTimeInput,
} from '@/utils/formatDateTime'
import { EXPRESS_CODE_OPTIONS } from '@/constants/expressCodes'
import { normalizeLastMileTrackingNumber } from '@/utils/lastMileTracking'

const { loadDictTypes, dictOptions } = useDictLabels()
const [DefineFields, ShipmentFields] = createReusableTemplate()
const [DefineActions, ShipmentActions] = createReusableTemplate()

const props = defineProps<{
  show: boolean
  mode: 'create' | 'edit'
  initial?: Shipment | null
  exceptionLabels?: Record<string, string>
  routeLabels?: Record<string, string>
  position: number
  count: number
  switching: boolean
  syncing: boolean
  subscribing: boolean
  detailRevision: number
}>()

const emit = defineEmits<{
  'batch-create': [nos: string[], existing: Set<string>]
  close: []
  navigate: [step: -1 | 1]
  'copy-number': [row: Shipment]
  subscribe: [row: Shipment]
  remark: [row: Shipment]
  'append-remark': [row: Shipment]
  route: [row: Shipment]
  sync: [row: Shipment]
  delete: [row: Shipment]
  'shipment-updated': [row: Shipment]
  submit: [payload: Partial<ShipmentPayload> & { shipmentNo: string }]
}>()

const message = useMessage()
const createTab = ref<'single' | 'batch'>('single')
const form = ref<ShipmentPayload>(emptyShipmentForm())
const submitting = ref(false)
const carrierCodeRows = ref<CodeTableRow[]>([])
const channelCodeRows = ref<CodeTableRow[]>([])
const loadingCarriers = ref(false)
const loadingChannels = ref(false)
const initialCarrierNameZh = ref<string | null>(null)
const etd = ref<number | null>(null)
const eta = ref<number | null>(null)
const atd = ref<number | null>(null)
const ata = ref<number | null>(null)
const expectedDeliveryAt = ref<number | null>(null)
const warehouseEntryAt = ref<number | null>(null)
const deliveredAt = ref<number | null>(null)

function syncVoyageDatesFromForm() {
  etd.value = dateOnlyToTimestamp(form.value.etd)
  eta.value = dateOnlyToTimestamp(form.value.eta)
  atd.value = dateOnlyToTimestamp(form.value.atd)
  ata.value = dateOnlyToTimestamp(form.value.ata)
  expectedDeliveryAt.value = dateOnlyToTimestamp(form.value.expectedDeliveryTime)
}

function applyVoyageDatesToForm() {
  form.value.etd = etd.value != null ? formatDateOnlyForApi(etd.value) : null
  form.value.eta = eta.value != null ? formatDateOnlyForApi(eta.value) : null
  form.value.atd = atd.value != null ? formatDateOnlyForApi(atd.value) : null
  form.value.ata = ata.value != null ? formatDateOnlyForApi(ata.value) : null
  form.value.expectedDeliveryTime =
    expectedDeliveryAt.value != null ? formatDateOnlyForApi(expectedDeliveryAt.value) : null
}

function syncDeliveredTimeFromForm() {
  const parsed = parseDateTimeInput(form.value.deliveredTime)
  deliveredAt.value = parsed ? parsed.getTime() : null
}

function syncWarehouseEntryTimeFromForm() {
  const parsed = parseDateTimeInput(form.value.warehouseEntryTime)
  warehouseEntryAt.value = parsed ? parsed.getTime() : null
}

function applyDeliveredTimeToForm() {
  form.value.deliveredTime =
    deliveredAt.value != null ? formatTimestampForApi(deliveredAt.value) : null
}

function applyWarehouseEntryTimeToForm() {
  form.value.warehouseEntryTime =
    warehouseEntryAt.value != null ? formatTimestampForApi(warehouseEntryAt.value) : null
}

const title = computed(() => (props.mode === 'create' ? '新增运单' : '编辑运单'))
const editTabs = ['基本信息', '承运与尾程', '收货与派送', '提单与船期']
const activeTab = ref(0)
const editing = ref(false)
const expanded = ref(false)
const navigationMotion = ref('')
watch(() => props.position, (position, previous) => {
  navigationMotion.value = position > previous ? 'next-shipment' : 'previous-shipment'
})
const detailTab = ref('基本信息')
const routeTab = ref<'internal' | 'carrier'>('internal')
const busy = computed(() => props.switching || props.subscribing || props.syncing)
watch(() => props.show, visible => {
  createTab.value = 'single'
  editing.value = false
  if (visible) {
    expanded.value = false
    detailTab.value = '基本信息'
    routeTab.value = 'internal'
  }
})
const detailHeader = ref<HTMLElement | null>(null)
watch(() => props.show && props.mode === 'edit', (open, _, cleanup) => {
  if (!open) return
  window.addEventListener('keydown', navigate)
  cleanup(() => window.removeEventListener('keydown', navigate))
})
function navigate(event: KeyboardEvent) {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  if (editing.value || busy.value || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  const drawer = detailHeader.value?.closest('[role="dialog"]')
  if (!drawer || document.querySelector('[role="alertdialog"], .n-modal, .n-dropdown-menu, .n-popconfirm')) return
  if (event.target === document.body) {
    if (document.querySelectorAll('[role="dialog"]').length !== 1) return
  } else if (!(event.target instanceof Node) || !drawer.contains(event.target)) return
  if (!(event.target instanceof HTMLElement) || event.target.closest('input,textarea,select,[contenteditable=true],[role=tab],[role=menu],.n-tabs,[tabindex="0"].overflow-x-auto')) return
  event.preventDefault()
  if (event.key === 'ArrowLeft' && props.position > 1) emit('navigate', -1)
  if (event.key === 'ArrowRight' && props.position < props.count) emit('navigate', 1)
}
const showGroup = (index: number) => props.mode === 'create' || activeTab.value === index

const addressTypeOptions = dictOptions('address_type')
const countryOptions = dictOptions('country_code')
const flagUrls = import.meta.glob<string>('/node_modules/flag-icons/flags/4x3/*.svg', {
  eager: true, query: '?url&no-inline', import: 'default',
})
const country = computed(() => {
  const raw = form.value.countryCode?.trim()
  if (!raw) return null
  const match = countryOptions.value.find(item => item.label === raw || item.value === raw.toUpperCase())
  const code = match?.value || raw.toUpperCase()
  const iso = code === 'UK' ? 'GB' : code
  const flag = /^[A-Z]{2}$/.test(iso) ? flagUrls[`/node_modules/flag-icons/flags/4x3/${iso.toLowerCase()}.svg`] : undefined
  return { flag, text: flag ? iso : raw, title: match?.label || raw }
})

const channelSelectOptions = computed(() => {
  const options = buildChannelSelectOptions(channelCodeRows.value.filter((row) => row.isActive))
  const current = props.initial?.channelCode?.trim()
  if (current && !options.some((option) => option.value === current)) {
    options.unshift({ label: props.initial?.channelNameZh?.trim() || current, value: current })
  }
  return options
})

const overview = computed(() => [
  { label: '客户', value: form.value.customer },
  { label: '渠道', value: channelSelectOptions.value.find(o => o.value === form.value.channelCode)?.label },
  { label: '件数', value: form.value.ctns == null ? null : form.value.ctns + ' 箱' },
  { label: '派送仓库 / 邮编', value: form.value.addressCode?.trim() || form.value.zipcode },
  { label: '实重', value: props.initial?.actualWeight == null ? null : props.initial.actualWeight + ' kg' },
  { label: '计费重', value: props.initial?.chargedWeight == null ? null : props.initial.chargedWeight + ' kg' },
  { label: '体积', value: props.initial?.volumeCbm == null ? null : props.initial.volumeCbm + ' m³' },
  { label: '预计到港', value: eta.value == null ? null : formatDateYmd(eta.value) },
])

const carrierSelectOptions = computed(() => {
  const initial = props.initial?.carrierCode?.trim()
  const canonical = resolveCarrierFormSelectValue(initial, carrierCodeRows.value)
  const options = buildCarrierFormSelectOptionsWithCurrent(
    carrierCodeRows.value,
    canonical,
    initialCarrierNameZh.value,
  )
  return options.map((option) =>
    initial && option.value === canonical ? { ...option, value: initial } : option,
  )
})

async function loadCarrierOptions() {
  if (loadingCarriers.value) return
  loadingCarriers.value = true
  try {
    const res = await listCodeTableRows('carrier_codes', { limit: 500 })
    carrierCodeRows.value = res.items
  } catch (error) {
    message.error(error instanceof Error ? error.message : '加载承运商选项失败')
  } finally {
    loadingCarriers.value = false
  }
}

async function loadChannelOptions() {
  if (loadingChannels.value) return
  loadingChannels.value = true
  try {
    const res = await listCodeTableRows('channel_codes', { limit: 500 })
    channelCodeRows.value = res.items
  } catch (error) {
    message.error(error instanceof Error ? error.message : '加载渠道选项失败')
  } finally {
    loadingChannels.value = false
  }
}

const statusOptions = [
  { label: '已下单', value: '0' },
  { label: '提货中', value: '01' },
  { label: '已入仓', value: '1' },
  { label: '转运中', value: '2' },
  { label: '已签收', value: '3' },
  { label: '已取消', value: '4' },
]

watch(
  () => [props.show, props.mode] as const,
  ([visible, mode]) => {
    if (visible) {
      void loadDictTypes('address_type', 'country_code')
      void loadCarrierOptions()
      if (mode === 'edit') void loadChannelOptions()
    }
  },
)

watch(
  () => [props.show, props.mode, props.initial, editing.value] as const,
  ([visible, mode, row, isEditing], previous) => {
    if (!visible) return
    if (isEditing && previous?.[3] && mode === 'edit' && previous[2]?.id === row?.id) return
    activeTab.value = 0
    if (props.mode === 'edit' && props.initial) {
      initialCarrierNameZh.value = props.initial.carrierNameZh ?? null
      form.value = {
        shipmentNo: props.initial.shipmentNo,
        customer: props.initial.customer,
        customerNo: props.initial.customerNo,
        refShipmentNo: props.initial.refShipmentNo ?? null,
        channelCode: props.initial.channelCode?.trim() || null,
        countryCode: props.initial.countryCode,
        addressType: props.initial.addressType,
        addressCode: props.initial.addressCode,
        deliveryAddress: props.initial.deliveryAddress,
        ctns: props.initial.ctns,
        zipcode: props.initial.zipcode,
        productName: props.initial.productName,
        originWarehouseCode: props.initial.originWarehouseCode,
        supplierName: props.initial.supplierName,
        carrierCode: props.initial.carrierCode?.trim() || null,
        carrierId: props.initial.carrierId,
        trackingNumber: props.initial.trackingNumber,
        expressCode: props.initial.expressCode ?? null,
        customerShipmentId: props.initial.customerShipmentId,
        amazonRefId: props.initial.amazonRefId,
        billOfLadingNo: props.initial.billOfLadingNo,
        containerNo: props.initial.containerNo,
        vesselName: props.initial.vesselName,
        voyageNo: props.initial.voyageNo,
        vesselVoyage: props.initial.vesselVoyage,
        etd: props.initial.etd,
        eta: props.initial.eta,
        atd: props.initial.atd,
        ata: props.initial.ata,
        originPortCode: props.initial.originPortCode,
        destinationPortCode: props.initial.destinationPortCode,
        expectedDeliveryTime: props.initial.expectedDeliveryTime,
        warehouseEntryTime: props.initial.warehouseEntryTime,
        deliveredTime: props.initial.deliveredTime,
        statusCode: props.initial.statusCode || '0',
        paymentStatus: props.initial.paymentStatus ?? null,
      }
      syncVoyageDatesFromForm()
      syncWarehouseEntryTimeFromForm()
      syncDeliveredTimeFromForm()
    } else {
      initialCarrierNameZh.value = null
      form.value = emptyShipmentForm()
      etd.value = null
      eta.value = null
      atd.value = null
      ata.value = null
      expectedDeliveryAt.value = null
      warehouseEntryAt.value = null
      deliveredAt.value = null
    }
  },
)

function handleSubmit() {
  const no = (form.value.shipmentNo || '').trim()
  if (!no) {
    message.warning('请填写运单号')
    return
  }
  applyVoyageDatesToForm()
  applyWarehouseEntryTimeToForm()
  applyDeliveredTimeToForm()
  submitting.value = true
  const carrierId = normalizeLastMileTrackingNumber(form.value.carrierId) || null
  const trackingNumber = normalizeLastMileTrackingNumber(form.value.trackingNumber) || null
  const expressCode = (form.value.expressCode || '').trim() || null
  const carrierCode = (form.value.carrierCode || '').trim() || null
  const billOfLadingNo = (form.value.billOfLadingNo || '').trim() || null
  const containerNo = (form.value.containerNo || '').trim() || null
  emit('submit', {
    ...form.value,
    shipmentNo: no,
    carrierCode,
    carrierId,
    trackingNumber,
    expressCode,
    billOfLadingNo,
    containerNo,
  })
  submitting.value = false
}
</script>

<template>
  <DefineFields>
    <NForm label-placement="top" size="small" :class="mode === 'create' ? 'max-h-[65vh] overflow-y-auto pr-1' : 'shipment-edit-form'">
      <div class="grid grid-cols-1 gap-x-4 sm:grid-cols-2">
        <template v-if="showGroup(0)">
          <h3 v-if="mode === 'edit'" class="edit-section">订单资料</h3>
          <NFormItem label="运单号" required>
            <NInput
              v-model:value="form.shipmentNo"
              placeholder="DPSECO..."
              :disabled="mode === 'edit'"
            />
          </NFormItem>
          <NFormItem label="状态">
            <NSelect
              v-model:value="form.statusCode"
              :options="statusOptions"
            />
          </NFormItem>
          <NFormItem label="付款状态">
            <NSelect
              v-model:value="form.paymentStatus"
              :options="[...PAYMENT_STATUS_EDIT_OPTIONS]"
              clearable
              placeholder="未设置"
            />
          </NFormItem>
          <NFormItem label="客户">
            <NInput
              v-model:value="form.customer"
              placeholder="用户名/客户名"
            />
          </NFormItem>
          <NFormItem label="客户订单号">
            <NInput v-model:value="form.customerNo" />
          </NFormItem>
          <NFormItem label="关联单号">
            <NInput v-model:value="form.refShipmentNo" />
          </NFormItem>
          <h3 v-if="mode === 'edit'" class="edit-section">货物与渠道</h3>
          <NFormItem label="国家">
            <NInput
              v-model:value="form.countryCode"
              placeholder="US / 美国"
            />
          </NFormItem>
          <NFormItem label="件数">
            <NInputNumber
              v-model:value="form.ctns"
              :min="0"
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="品名">
            <NInput v-model:value="form.productName" />
          </NFormItem>
          <NFormItem label="渠道">
            <NSelect
              v-if="mode === 'edit'"
              v-model:value="form.channelCode"
              :options="channelSelectOptions"
              :loading="loadingChannels"
              filterable
              clearable
              placeholder="选择渠道"
            />
            <NInput v-else v-model:value="form.channelCode" />
          </NFormItem>
        </template>
        <template v-if="showGroup(1)">
          <h3 v-if="mode === 'edit'" class="edit-section">承运与转单</h3>
          <NFormItem label="承运商">
            <div class="flex w-full items-center gap-2">
              <NButton v-if="!carrierVisible" size="small" quaternary @click="carrierVisible = true">
                显示承运商
              </NButton>
              <NSelect
                v-else
                v-model:value="form.carrierCode"
                :options="carrierSelectOptions"
                :loading="loadingCarriers"
                clearable
                filterable
                placeholder="选择承运商"
              />
              <CarrierVisibilityToggle v-if="carrierVisible" />
            </div>
          </NFormItem>
          <NFormItem label="承运单号">
            <span v-if="!carrierVisible">***</span>
            <NInput
              v-else
              v-model:value="form.carrierId"
              placeholder="承运商侧主单号（同步可自动填入）"
              clearable
            />
          </NFormItem>
          <NFormItem label="转单号">
            <span v-if="!carrierVisible">***</span>
            <NInput
              v-else
              v-model:value="form.trackingNumber"
              placeholder="尾程 UPS/FedEx 等"
              clearable
            />
          </NFormItem>
          <NFormItem label="尾程快递">
            <span v-if="!carrierVisible">***</span>
            <NSelect
              v-else
              v-model:value="form.expressCode"
              :options="EXPRESS_CODE_OPTIONS"
              clearable
              placeholder="自动识别"
            />
          </NFormItem>
        </template>
        <template v-if="showGroup(2)">
          <h3 v-if="mode === 'edit'" class="edit-section">派送信息</h3>
          <NFormItem label="地址类型">
            <NSelect
              v-model:value="form.addressType"
              clearable
              :options="addressTypeOptions"
            />
          </NFormItem>
          <NFormItem label="派送仓库/代码">
            <NInput v-model:value="form.addressCode" />
          </NFormItem>
          <NFormItem label="派送地址" class="sm:col-span-2">
            <NInput
              v-model:value="form.deliveryAddress"
              type="textarea"
              :rows="2"
            />
          </NFormItem>
          <NFormItem label="邮编">
            <NInput v-model:value="form.zipcode" />
          </NFormItem>
          <NFormItem label="收货仓">
            <NInput v-model:value="form.originWarehouseCode" />
          </NFormItem>
          <h3 v-if="mode === 'edit'" class="edit-section">货件与预约</h3>
          <NFormItem label="供应商">
            <NInput v-model:value="form.supplierName" />
          </NFormItem>
          <NFormItem label="货件号">
            <NInput v-model:value="form.customerShipmentId" />
          </NFormItem>
          <NFormItem label="亚马逊预约号">
            <NInput v-model:value="form.amazonRefId" />
          </NFormItem>
        </template>
        <template v-if="showGroup(3)">
          <h3 v-if="mode === 'edit'" class="edit-section">提单信息</h3>
          <NFormItem label="提单号">
            <NInput
              v-model:value="form.billOfLadingNo"
              placeholder="海运提单号"
              clearable
            />
          </NFormItem>
          <NFormItem label="柜号">
            <NInput
              v-model:value="form.containerNo"
              placeholder="集装箱号"
              clearable
            />
          </NFormItem>
          <NFormItem label="船名">
            <NInput v-model:value="form.vesselName" />
          </NFormItem>
          <NFormItem label="航次">
            <NInput v-model:value="form.voyageNo" />
          </NFormItem>
          <NFormItem label="船名航次" :class="{ 'sm:col-span-2': mode === 'edit' }">
            <NInput v-model:value="form.vesselVoyage" />
          </NFormItem>
          <h3 v-if="mode === 'edit'" class="edit-section">运输时间与港口</h3>
          <NFormItem label="ETD">
            <NDatePicker
              v-model:value="etd"
              type="date"
              clearable
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="ETA">
            <NDatePicker
              v-model:value="eta"
              type="date"
              clearable
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="ATD">
            <NDatePicker
              v-model:value="atd"
              type="date"
              clearable
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="ATA">
            <NDatePicker
              v-model:value="ata"
              type="date"
              clearable
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="入仓时间">
            <NDatePicker
              v-model:value="warehouseEntryAt"
              type="datetime"
              clearable
              class="w-full"
              format="yyyy-MM-dd HH:mm:ss"
            />
          </NFormItem>
          <NFormItem label="预计送仓">
            <NDatePicker
              v-model:value="expectedDeliveryAt"
              type="date"
              clearable
              class="w-full"
            />
          </NFormItem>
          <NFormItem label="出发港口">
            <NInput v-model:value="form.originPortCode" />
          </NFormItem>
          <NFormItem label="到达港口">
            <NInput v-model:value="form.destinationPortCode" />
          </NFormItem>
          <NFormItem label="签收时间">
            <NDatePicker
              v-model:value="deliveredAt"
              type="datetime"
              clearable
              class="w-full"
              format="yyyy-MM-dd HH:mm:ss"
            />
          </NFormItem>
        </template>
      </div>
    </NForm>

  </DefineFields>

  <DefineActions>
      <NSpace justify="end">
        <NButton v-if="editing" @click="editing = false">取消修改</NButton>
        <NButton v-else @click="emit('close')">取消</NButton>
        <NButton type="primary" :loading="submitting" @click="handleSubmit">
          {{ mode === 'create' ? '创建' : '保存' }}
        </NButton>
      </NSpace>
  </DefineActions>

  <NDrawer
    v-if="mode === 'edit'"
    :show="show"
    placement="right"
    :width="expanded ? '100vw' : 'min(100vw, clamp(880px, 70vw, 1280px))'"
    :mask-closable="false"
    @update:show="(v: boolean) => !v && emit('close')"
  >
    <NDrawerContent closable :native-scrollbar="false" class="edit-drawer" :body-content-style="{ paddingTop: '0' }">
      <template #header>
        <div ref="detailHeader" class="flex flex-wrap items-center gap-3">
          <div class="document-icon hidden sm:block"><FileText :size="21" aria-hidden="true" /></div>
          <div class="min-w-0 flex-1 basis-64">
            <div class="flex items-center gap-1">
              <h2 class="break-all text-lg font-semibold leading-6">{{ form.shipmentNo }}</h2>
              <template v-if="initial && !editing">
                <NButton size="small" quaternary circle title="复制运单号" aria-label="复制运单号" @click="emit('copy-number', initial)">
                  <Copy :size="15" />
                </NButton>
                <NButton size="small" quaternary circle :type="initial.subscribed ? 'primary' : 'default'"
                  :loading="subscribing" :disabled="busy" :aria-pressed="!!initial.subscribed"
                  :title="initial.subscribed ? '取消订阅' : '订阅轨迹更新与到港提醒'" aria-label="订阅轨迹"
                  @click="emit('subscribe', initial)">
                  <BellRing v-if="initial.subscribed" :size="16" /><Bell v-else :size="16" />
                </NButton>
              </template>
            </div>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-xs font-normal">
              <span class="text-[var(--color-nav-fg)]">{{ editing ? title : '运单详情' }}</span>
              <NTag size="small" :bordered="false" :type="form.statusCode === '3' ? 'success' : 'info'">
                {{ statusOptions.find(o => o.value === form.statusCode)?.label || '状态未设置' }}
              </NTag>
              <NTag v-if="form.paymentStatus" size="small" :bordered="false" :type="form.paymentStatus === 'PAID' ? 'success' : 'warning'">
                {{ PAYMENT_STATUS_EDIT_OPTIONS.find(o => o.value === form.paymentStatus)?.label || form.paymentStatus }}
              </NTag>
              <span v-if="country" class="inline-flex items-center gap-1.5 font-medium" :title="country.title">
                <img v-if="country.flag" :src="country.flag" alt="" width="20" height="15" class="rounded-[2px] ring-1 ring-black/10" />
                {{ country.text }}
              </span>
              <NTag v-if="initial?.exceptionCode" type="error" size="small" :bordered="false">
                {{ exceptionLabels?.[initial.exceptionCode] || initial.exceptionCode }}
              </NTag>
            </div>
          </div>
          <div class="flex items-center gap-1">
            <template v-if="!editing">
              <NButton size="small" quaternary :disabled="busy || position <= 1" title="上一票（←）" @click="emit('navigate', -1)">
                <ChevronLeft :size="15" />上一票
              </NButton>
              <span class="text-xs font-normal tabular-nums text-[var(--color-nav-fg)]" aria-live="polite">{{ position }} / {{ count }}</span>
              <NButton size="small" quaternary :disabled="busy || position >= count" title="下一票（→）" @click="emit('navigate', 1)">
                下一票<ChevronRight :size="15" />
              </NButton>
            </template>
            <NButton size="small" quaternary circle :aria-label="expanded ? '退出全屏' : '全屏'" :title="expanded ? '退出全屏' : '全屏'" @click="expanded = !expanded">
              <Minimize2 v-if="expanded" :size="16" /><Maximize2 v-else :size="16" />
            </NButton>
          </div>
        </div>
      </template>
      <dl class="edit-overview grid grid-cols-2 sm:grid-cols-4">
        <div v-for="item in overview" :key="item.label" class="min-w-0 px-4 py-2">
          <dt class="text-xs text-[var(--color-nav-fg)]">{{ item.label }}</dt>
          <dd class="mt-1 truncate text-sm font-semibold" :title="item.value || undefined">
            <Transition name="summary-change">
              <span :key="initial?.id + ':' + item.value">{{ item.value || '—' }}</span>
            </Transition>
          </dd>
        </div>
      </dl>
      <div v-if="!editing && initial" :key="initial.id" :class="navigationMotion">
      <ShipmentDetailTabs
        :key="detailRevision" :shipment="initial" :busy="busy"
        :carrier-options="carrierSelectOptions" :loading-carriers="loadingCarriers"
        v-model:tab="detailTab" v-model:route-tab="routeTab"
        @append-remark="emit('append-remark', $event)"
        :exception-labels="exceptionLabels" :route-labels="routeLabels"
        :address-type="addressTypeOptions.find(o => o.value === initial?.addressType)?.label"
        @shipment-updated="emit('shipment-updated', $event)"
      />
      </div>
      <NTabs v-if="editing" v-model:value="activeTab" type="line" class="edit-tabs mb-5">
        <NTab v-for="(label, i) in editTabs" :key="label" :name="i">{{ label }}</NTab>
      </NTabs>
      <ShipmentFields v-if="editing" />
      <template #footer>
        <ShipmentActions v-if="editing" />
        <div v-else-if="initial" class="flex w-full flex-wrap items-center gap-2">
          <NButton size="small" :disabled="busy" @click="emit('remark', initial)">内部备注</NButton>
          <NButton size="small" :disabled="busy || !initial.waybillId" :title="initial.waybillId ? '新增路由' : '请先更新运单获取 DPS 运单 ID'" @click="emit('route', initial)">新增路由</NButton>
          <NButton size="small" :disabled="busy" :loading="syncing" @click="emit('sync', initial)">更新运单</NButton>
          <div class="ml-auto"></div>
          <NDropdown trigger="click" :options="[{ label: '删除运单', key: 'delete' }]" @select="key => key === 'delete' && initial && emit('delete', initial)">
            <NButton size="small" quaternary :disabled="busy">更多操作 ▾</NButton>
          </NDropdown>
          <NButton size="small" type="primary" :disabled="busy" @click="editing = true">
            <template #icon><Pencil :size="14" /></template>修改
          </NButton>
        </div>
      </template>
    </NDrawerContent>
  </NDrawer>
  <NModal
    v-else
    :show="show"
    preset="card"
    :title="title"
    class="shipment-form-modal"
    style="width: min(720px, 96vw); max-height: 90vh"
    :mask-closable="false"
    @update:show="(v: boolean) => !v && emit('close')"
  >
    <NTabs v-model:value="createTab" type="line" class="mb-4">
      <NTab name="single">单票新增</NTab>
      <NTab name="batch">批量新增</NTab>
    </NTabs>
    <ShipmentFields v-if="createTab === 'single'" />
    <BatchCreateShipments v-else @close="emit('close')" @submit="(nos, existing) => emit('batch-create', nos, existing)" />
    <template v-if="createTab === 'single'" #footer><ShipmentActions /></template>
  </NModal>
</template>

<style scoped>
@media (prefers-reduced-motion: no-preference) {
  .summary-change-enter-active { transition: background-color 1.2s ease-out; }
  .summary-change-enter-from { background-color: rgb(16 185 129 / 22%); }
  .next-shipment { --shift: 14px; animation: switch-shipment 180ms ease-out; }
  .previous-shipment { --shift: -14px; animation: switch-shipment 180ms ease-out; }
  @keyframes switch-shipment { from { opacity: .55; transform: translateX(var(--shift)); } }
}
.edit-drawer {
  --edit-accent: #375db5;
  --edit-tint: #f4f7fe;
}
[data-theme='dark'] .edit-drawer {
  --edit-accent: #a7bfff;
  --edit-tint: #1a2235;
}
.edit-drawer :deep(.n-drawer-header) {
  background: linear-gradient(115deg, var(--edit-tint), transparent 85%);
}
.edit-tabs {
  position: sticky;
  top: 0;
  z-index: 3;
  background: var(--n-color, var(--color-panel));
}
.document-icon {
  padding: 10px;
  color: var(--edit-accent);
  background: color-mix(in srgb, var(--edit-accent) 10%, transparent);
  border-radius: 8px;
}
.edit-overview {
  margin: 0 -24px;
  padding: 0 8px;
  border-bottom: 1px solid var(--color-border);
}
.edit-overview > div:not(:nth-child(4n + 1)) {
  border-left: 1px solid var(--color-border);
}
@media (max-width: 639px) {
  .edit-overview > div:nth-child(odd) {
    border-left: 0;
  }
  .edit-overview > div:nth-child(n + 5) { display: none; }
}
.edit-overview > div:nth-child(2) {
  color: var(--edit-accent);
  background: var(--edit-tint);
}
.edit-section {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 16px;
  font-size: 14px;
  font-weight: 600;
}
.edit-section:not(:first-child) {
  border-top: 1px solid var(--color-border);
  padding-top: 18px;
}
.edit-section::before {
  content: '';
  width: 3px;
  height: 14px;
  border-radius: 2px;
  background: var(--edit-accent);
}
.shipment-edit-form :deep(.n-form-item) {
  min-width: 0;
}
</style>
