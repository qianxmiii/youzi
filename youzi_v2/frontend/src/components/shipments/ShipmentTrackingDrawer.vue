<script setup lang="ts">
import { displayCarrier } from '@/composables/useCarrierPrivacy'
import { useShipmentSign } from '@/composables/useShipmentSign'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { Copy, Download, ExternalLink, RefreshCw, Signpost, UserRound } from 'lucide-vue-next'
import { ICON_STROKE } from '@/constants/icons'
import { NButton, NDrawer, NDrawerContent, NModal, useMessage } from 'naive-ui'
import { computed, onUnmounted, ref, watch } from 'vue'
import { downloadBlob } from '@/utils/downloadBlob'
import { formatShipmentDetailSummaryLine, podFilename } from '@/utils/shipmentCopyFormat'
import { checkShipmentPod, downloadShipmentPod, type SignedRoute, getShipment, getShipmentTrackingMilestones, syncShipmentsRouteStatusFromDps } from '@/api/shipments'
import BillShipmentTimeline from '@/components/shipments/BillShipmentTimeline.vue'
import ShipmentExceptionHistory from '@/components/shipments/ShipmentExceptionHistory.vue'
import ShipmentRouteAddModal from '@/components/shipments/ShipmentRouteAddModal.vue'
import ShipmentTrackingPanel from '@/components/shipments/ShipmentTrackingPanel.vue'
import ShipmentTransferCopyPopover from '@/components/shipments/ShipmentTransferCopyPopover.vue'
import ShipmentTrackingTimeReview from '@/components/shipments/ShipmentTrackingTimeReview.vue'
import VipStarBadge from '@/components/common/VipStarBadge.vue'
import type { BillShipmentMilestones } from '@/constants/billMilestones'
import {
  isPodRouteEligible,
  resolveShipmentListStatusDisplay,
  routeStatusLabelZh,
} from '@/constants/shipmentRouteStatus'
import {
  SHIPMENT_STATUS_LABEL_ZH,
  dpsPreportStatusBadgeClass,
  shipmentStatusLabel,
} from '@/constants/shipmentWorkspace'
import type { Shipment } from '@/types/shipment'
import type { CarrierTrackingLog } from '@/types/tracking'
import { formatLastMileTooltip, resolveLastMileTracking } from '@/utils/lastMileTracking'

const props = defineProps<{
  show: boolean
  shipment: Shipment | null
  initialTab?: 'internal' | 'carrier'
  exceptionLabelByCode?: Record<string, string>
  /** 码表中文名覆盖（如运单列表筛选项） */
  routeStatusLabelByCode?: Record<string, string>
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  'shipment-updated': [shipment: Shipment]
  signed: []
  'pod-checked': []
  'tracking-link-opened': [shipmentId: string]
}>()

const message = useMessage()
const { signing, confirmSign } = useShipmentSign()
const syncingRouteStatus = ref(false)
const trackingPanel = ref<InstanceType<typeof ShipmentTrackingPanel> | null>(null)
const routeAddShow = ref(false)
const routeAddShipments = ref<Shipment[]>([])
const routeAddSource = ref<Pick<CarrierTrackingLog, 'trackingTime' | 'trackingDesc'> | null>(null)
const milestones = ref<BillShipmentMilestones | null>(null)
const milestonesLoading = ref(false)
const milestonesError = ref(false)
let milestonesRevision = 0

async function loadMilestones() {
  const revision = ++milestonesRevision
  const shipmentId = props.shipment?.id
  if (!props.show || !shipmentId) return
  milestonesLoading.value = true
  milestonesError.value = false
  try {
    const result = await getShipmentTrackingMilestones(shipmentId)
    if (revision === milestonesRevision) milestones.value = result
  } catch {
    if (revision === milestonesRevision) milestonesError.value = true
  } finally {
    if (revision === milestonesRevision) milestonesLoading.value = false
  }
}

watch([() => props.show, () => props.shipment?.id], () => {
  milestones.value = null
  milestonesLoading.value = false
  milestonesError.value = false
  void loadMilestones()
}, { immediate: true })

function shipmentUpdated(row: Shipment) {
  if (props.shipment?.id === row.id && row.podStatus !== props.shipment.podStatus && row.podSupported
      && !['unknown', 'checking'].includes(podState.value) && row.podStatus) {
    podState.value = row.podStatus
  }
  emit('shipment-updated', row)
  if (props.shipment?.id === row.id) void loadMilestones()
}

const showModel = computed({
  get: () => props.show,
  set: (v: boolean) => emit('update:show', v),
})

const coarseStatusLabel: Record<string, string> = { ...SHIPMENT_STATUS_LABEL_ZH }

const transferNumber = computed(() => {
  const s = props.shipment
  if (!s) return null
  const lastMile = resolveLastMileTracking(s)
  if (lastMile) return { number: lastMile.number, url: lastMile.url, tooltip: formatLastMileTooltip(lastMile) }
  const tn = s.trackingNumber?.trim()
  if (tn) return { number: tn, url: null, tooltip: tn }
  return null
})

const packageCountText = computed(() => {
  const n = props.shipment?.ctns
  if (n == null) return '—'
  return String(n)
})

const carrierText = computed(() => {
  const s = props.shipment
  if (!s) return '—'
  const zh = s.carrierNameZh?.trim()
  if (zh) return zh
  return s.carrierCode?.trim() || '—'
})

/** 与运单列表状态列一致：粗状态已签收时不被「轨迹签收」顶替 */
const headerStatusDisplay = computed(() => {
  const s = props.shipment
  if (!s) return null
  return resolveShipmentListStatusDisplay({
    statusCode: s.statusCode,
    routeStatus: s.routeStatus,
    routeStatusLabelByCode: props.routeStatusLabelByCode,
    coarseStatusLabel,
  })
})

const headerStatusTitle = computed(() => {
  const s = props.shipment
  if (!s) return ''
  const tip = headerStatusDisplay.value?.tipExtra || ''
  const waybillHint = s.waybillId?.trim()
    ? `${tip}点击更新明细状态`
    : `${tip}无 DPS 运单 ID，需先更新运单`
  return syncingRouteStatus.value ? '正在更新明细状态…' : waybillHint
})

function openTrackUrl() {
  const url = transferNumber.value?.url
  if (!url || !props.shipment) return
  emit('tracking-link-opened', props.shipment.id)
  window.open(url, '_blank', 'noopener,noreferrer')
}

async function copyShipmentInfo(detail: boolean) {
  const row = props.shipment
  if (!row?.shipmentNo?.trim()) return
  const text = detail
    ? formatShipmentDetailSummaryLine(row, { useCustomerPreference: true })
    : row.shipmentNo.trim()
  try {
    await navigator.clipboard.writeText(text)
    message.success(detail ? '已复制运单明细' : '已复制运单号')
  } catch {
    message.error('复制失败，请检查浏览器权限')
  }
}

async function syncRouteStatus() {
  const s = props.shipment
  if (!s?.shipmentNo || syncingRouteStatus.value) return
  if (!s.waybillId?.trim()) {
    message.warning('缺少 DPS 运单 ID，请在运单列表勾选本票，点击更新按钮旁的箭头，选择「更新运单」')
    return
  }
  syncingRouteStatus.value = true
  try {
    const res = await syncShipmentsRouteStatusFromDps([s.shipmentNo])
    const next = await getShipment(s.id)
    shipmentUpdated(next)
    if (res.failed) {
      message.warning(res.errors?.[0] || '明细状态更新失败')
    } else if (res.missingWaybillId) {
      message.warning('无 DPS 运单 ID，请先更新运单')
    } else if (res.empty) {
      message.info('接口无轨迹节点')
    } else if (res.updated) {
      message.success(`明细状态已更新：${routeStatusLabelZh(next.routeStatus, props.routeStatusLabelByCode) || '—'}`)
    } else {
      message.success('明细状态无变化')
    }
  } catch (e) {
    message.error(e instanceof Error ? e.message : '明细状态更新失败')
  } finally {
    syncingRouteStatus.value = false
  }
}

function openRouteAdd(source: Pick<CarrierTrackingLog, 'trackingTime' | 'trackingDesc'> | null = null) {
  if (!props.shipment?.waybillId?.trim()) return
  routeAddShipments.value = [{ ...props.shipment }]
  routeAddSource.value = source
  routeAddShow.value = true
}

const downloadingPods = ref(new Set<string>())
const podRouteEligible = computed(() => isPodRouteEligible(props.shipment?.routeStatus))
type PodState = NonNullable<Shipment['podStatus']> | 'checking' | 'notReady'
const podState = ref<PodState>('unknown')
const podLabels: Record<PodState, string> = {
  notReady: '暂不可查', unknown: '未查询', checking: '查询中', available: '', missing: '未上传',
  failed: '查询失败', unsupported: '暂不支持',
}
let podRevision = 0

async function refreshPod() {
  const revision = ++podRevision
  const row = props.shipment
  podState.value = 'unknown'
  if (!props.show || !row) return
  if (!podRouteEligible.value) {
    podState.value = 'notReady'
    return
  }
  if (row.podSupported === false) {
    podState.value = 'unsupported'
    return
  }
  if (row.podSupported === undefined) return
  podState.value = 'checking'
  let status: PodState
  try {
    status = (await checkShipmentPod(row.id)).podStatus
  } catch {
    status = 'failed'
  }
  if (revision !== podRevision || row.id !== props.shipment?.id || !props.show) return
  podState.value = status
  if (status !== row.podStatus) emit('pod-checked')
}

watch([() => props.show, () => props.shipment?.id, () => props.shipment?.carrierCode,
  () => props.shipment?.routeStatus, () => props.shipment?.podSupported], refreshPod, { immediate: true })
onUnmounted(() => { podRevision++ })

const previewUrl = ref('')
const previewName = ref('')
let previewVersion = 0
function closePreview() {
  previewVersion++
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
}
watch([() => props.show, () => props.shipment?.id], closePreview)
onUnmounted(closePreview)

async function downloadPod(preview = false) {
  const version = previewVersion
  const row = props.shipment
  if (!podRouteEligible.value || !row?.podSupported || podState.value !== 'available' || downloadingPods.value.has(row.id)) return
  downloadingPods.value.add(row.id)
  try {
    const file = await downloadShipmentPod(row.id)
    if (!preview) {
      downloadBlob(file, podFilename(row))
    } else if (version === previewVersion && props.show && row.id === props.shipment?.id) {
      previewName.value = podFilename(row)
      previewUrl.value = URL.createObjectURL(file)
    }
  } catch (e) {
    if (version === previewVersion && props.shipment?.id === row.id) {
      podState.value = 'failed'
      message.warning(e instanceof Error ? e.message : 'POD 下载失败，请稍后重试')
    }
  } finally {
    downloadingPods.value.delete(row.id)
    emit('pod-checked')
  }
}

function signCurrentShipment(row = props.shipment, signedRoute?: SignedRoute) {
  if (!row || !props.show || row.id !== props.shipment?.id) return
  confirmSign([row], async () => {
    emit('signed')
    const [current, tracking] = await Promise.allSettled([
      getShipment(row.id),
      props.show && props.shipment?.id === row.id ? trackingPanel.value?.reloadInternalTracking() : undefined,
    ])
    if (props.shipment?.id !== row.id) return
    shipmentUpdated(current.status === 'fulfilled' ? current.value : { ...row, statusCode: '3' })
    if (current.status === 'rejected' || tracking.status === 'rejected') {
      message.warning('已签收，部分轨迹信息未刷新，请重新打开抽屉')
    }
  }, undefined, signedRoute)
}

async function refreshAfterRouteAdd(signedRoute?: SignedRoute) {
  const shipmentId = routeAddShipments.value[0]?.id
  if (!shipmentId || !props.show || props.shipment?.id !== shipmentId) return
  const [shipmentResult, trackingResult] = await Promise.allSettled([
    getShipment(shipmentId),
    trackingPanel.value?.reloadInternalTracking(),
  ])
  if (!props.show || props.shipment?.id !== shipmentId) return
  if (shipmentResult.status === 'fulfilled') {
    const row = shipmentResult.value
    shipmentUpdated(row)
    if (signedRoute && routeAddShow.value && row.waybillId?.trim() === signedRoute.waybillId
        && ['2', 'IN_TRANSIT'].includes(row.statusCode ?? '')) {
      routeAddShow.value = false
      signCurrentShipment(row, signedRoute)
    }
  } else void loadMilestones()
  if (shipmentResult.status === 'rejected' || trackingResult.status === 'rejected') {
    message.warning('轨迹抽屉刷新失败，可在新增路由弹窗重新回读')
  }
}
</script>

<template>
  <NDrawer
    v-model:show="showModel"
    width="min(760px, 100vw)"
    placement="right"
    :auto-focus="false"
    :mask-closable="!routeAddShow"
    :close-on-esc="!routeAddShow"
    class="shipment-tracking-drawer"
  >
    <NDrawerContent closable :native-scrollbar="false" class="shipment-tracking-drawer-content">
      <template #header>
        <div v-if="shipment" class="drawer-header min-w-0">
          <div class="header-title-row">
            <button
              type="button"
              class="shipment-no shipment-no-copy-btn"
              :disabled="!shipment.shipmentNo?.trim()"
              title="点击复制运单号"
              :aria-label="`运单号 ${shipment.shipmentNo}，点击复制`"
              @click="copyShipmentInfo(false)"
            >
              {{ shipment.shipmentNo }}
            </button>
            <button
              v-if="headerStatusDisplay"
              type="button"
              class="route-status-btn"
              :class="[
                headerStatusDisplay.label !== '无明细状态'
                  ? ['shipment-status-badge', headerStatusDisplay.toneClass]
                  : 'route-status-btn--empty',
                { 'route-status-btn--loading': syncingRouteStatus },
              ]"
              :disabled="syncingRouteStatus"
              :title="headerStatusTitle"
              :aria-label="`状态 ${headerStatusDisplay.label}，点击更新明细`"
              @click="syncRouteStatus"
            >
              <RefreshCw
                v-if="syncingRouteStatus"
                class="route-status-btn__icon route-status-btn__icon--spin"
                :stroke-width="ICON_STROKE"
                aria-hidden="true"
              />
              {{ headerStatusDisplay.label }}
            </button>
            <VipStarBadge v-if="shipment.isVip" size="md" />
            <NButton size="tiny" secondary class="ml-auto" :disabled="!shipment.shipmentNo?.trim()"
              @click="copyShipmentInfo(true)">
              <template #icon><Copy :size="14" :stroke-width="ICON_STROKE" aria-hidden="true" /></template>
              复制明细
            </NButton>
          </div>

          <div class="status-row">
            <div class="customer-status">
              <span class="customer-badge" :title="shipment.customer?.trim() || '未填写客户'">
                <UserRound class="customer-icon" :size="14" :stroke-width="ICON_STROKE" aria-hidden="true" />
                <span class="sr-only">客户</span>
                <span class="drawer-customer">{{ shipment.customer?.trim() || '—' }}</span>
              </span>
              <span
                v-if="shipment.statusCode?.trim()"
                class="status-badge"
                :class="dpsPreportStatusBadgeClass(shipment.statusCode)"
              >
                {{ shipmentStatusLabel(shipment.statusCode) }}
              </span>
            </div>
            <div class="status-actions">
              <NButton
                v-if="['2', 'IN_TRANSIT'].includes(shipment.statusCode ?? '')"
                size="tiny"
                secondary
                type="primary"
                :disabled="signing || syncingRouteStatus || trackingPanel?.updating || !shipment.waybillId?.trim()"
                :title="shipment.waybillId?.trim() ? '在 DPS 签收当前运单' : '缺少 DPS 运单 ID，请先更新运单'"
                @click="signCurrentShipment()"
              >签收订单</NButton>
              <NButton size="tiny" secondary :type="podState === 'available' ? 'primary' : 'default'"
                :disabled="podState !== 'available'"
                :loading="downloadingPods.has(shipment.id)" title="下载签收回单" aria-label="下载 POD" @click="downloadPod()">
                <template #icon><Download :size="14" :stroke-width="ICON_STROKE" /></template>
                POD
              </NButton>
              <NButton v-if="podState === 'available'" size="tiny" quaternary
                :disabled="downloadingPods.has(shipment.id)" @click="downloadPod(true)">预览 POD</NButton>
              <span v-else class="text-xs text-muted">{{ podLabels[podState] }}</span>
              <NButton v-if="podState === 'failed' || podState === 'missing'" size="tiny" quaternary
                title="重新查询 POD" aria-label="重新查询 POD" @click="refreshPod">
                <template #icon><RefreshCw :size="13" :stroke-width="ICON_STROKE" /></template>
              </NButton>
            </div>
          </div>

          <div v-if="transferNumber" class="transfer-row">
            <span class="transfer-label">转单号:</span>
            <ShipmentTransferCopyPopover :text="transferNumber.tooltip">
              <button
                v-if="transferNumber.url"
                type="button"
                class="tracking-link tracking-link--clickable inline-flex items-center gap-1"
                @click="openTrackUrl"
              >
                {{ transferNumber.number }}
                <ExternalLink class="link-icon" :stroke-width="ICON_STROKE" aria-hidden="true" />
              </button>
              <span v-else class="transfer-value">{{ transferNumber.number }}</span>
            </ShipmentTransferCopyPopover>
          </div>
        </div>
      </template>

      <div v-if="shipment" class="drawer-body">
        <section class="drawer-section min-w-0" aria-label="运单进度">
          <h3 class="mb-2 text-sm font-semibold">运单进度</h3>
          <BillShipmentTimeline
            v-if="milestones"
            :key="shipment.id"
            :shipment-no="shipment.shipmentNo"
            :milestones="milestones"
          />
          <div v-if="milestonesError" role="alert" class="mt-1 flex items-center gap-2 text-xs text-secondary">
            运单进度加载失败
            <NButton size="tiny" text @click="loadMilestones">重试</NButton>
          </div>
          <p v-else-if="milestonesLoading && !milestones" role="status" class="text-xs text-secondary">正在加载运单进度…</p>
        </section>

        <section class="drawer-section meta-section">
          <dl class="meta-list">
            <div class="meta-item meta-item--split">
              <div class="meta-split-cell">
                <dt class="section-label">件数</dt>
                <dd class="section-value">{{ packageCountText }}</dd>
              </div>
              <div class="meta-split-cell meta-channel">
                <dt class="section-label">渠道</dt>
                <dd class="section-value">{{ shipment.channelNameZh?.trim() || shipment.channelCode?.trim() || '—' }}</dd>
              </div>
              <div class="meta-split-cell">
                <dt class="section-label">承运商</dt>
                <dd class="section-value meta-carrier flex items-center gap-2">
                  {{ displayCarrier(carrierText) }}
                  <CarrierVisibilityToggle />
                </dd>
              </div>
            </div>
            <div class="meta-item meta-item--split">
              <div class="meta-split-cell">
                <dt class="section-label">派送仓库</dt>
                <dd class="section-value">{{ shipment.addressCode?.trim() || '—' }}</dd>
              </div>
              <div class="meta-split-cell">
                <dt class="section-label">邮编</dt>
                <dd class="section-value drawer-yahei-bold">{{ shipment.zipcode?.trim() || '—' }}</dd>
              </div>
            </div>
          </dl>
        </section>

        <ShipmentExceptionHistory
          :shipment-id="shipment.id"
          :shipment="shipment"
          :label-by-code="exceptionLabelByCode"
          mode="drawer"
        />

        <section class="drawer-section timeline-section">
          <ShipmentTrackingTimeReview
            :key="shipment.id + '-' + shipment.updatedTime"
            :shipment="shipment"
            @updated="shipmentUpdated"
          />
          <ShipmentTrackingPanel
            ref="trackingPanel"
            :key="shipment.id + '-' + (initialTab || 'internal')"
            :shipment-id="shipment.id"
            :shipment="shipment"
            mode="drawer"
            :initial-tab="initialTab || 'internal'"
            @shipment-updated="shipmentUpdated"
          >
            <template #tracking-actions="{ syncing }">
              <NButton
                secondary
                size="small"
                :disabled="syncing || syncingRouteStatus || !shipment.waybillId?.trim()"
                :title="shipment.waybillId?.trim() ? '给当前运单新增 DPS 路由' : '无 DPS 运单 ID，请先更新运单'"
                @click="openRouteAdd()"
              >
                <template #icon><Signpost :size="16" :stroke-width="ICON_STROKE" aria-hidden="true" /></template>
                新增路由
              </NButton>
            </template>
            <template #carrier-log-action="{ log, syncing }">
              <NButton
                v-if="shipment.waybillId?.trim()"
                size="tiny"
                secondary
                :disabled="syncing || syncingRouteStatus"
                :aria-label="`同步此路由 ${log.trackingTime || ''}`"
                @click="openRouteAdd(log)"
              >
                同步此路由
              </NButton>
            </template>
          </ShipmentTrackingPanel>
        </section>
      </div>
    </NDrawerContent>
  </NDrawer>
  <NModal :show="!!previewUrl" preset="card" title="POD 预览" style="width: min(960px, 94vw)"
    @update:show="closePreview">
    <template #header-extra>
      <a :href="previewUrl" :download="previewName" class="mr-4 text-primary">下载 PDF</a>
    </template>
    <iframe v-if="previewUrl" :src="previewUrl" title="签收回单" style="width:100%;height:74vh;border:0" />
  </NModal>
  <ShipmentRouteAddModal
    :show="routeAddShow"
    :shipments="routeAddShipments"
    :carrier-source="routeAddSource"
    @close="routeAddShow = false"
    @updated="refreshAfterRouteAdd"
  />
</template>

<style scoped>
.shipment-tracking-drawer :deep(.n-drawer-content) {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.shipment-tracking-drawer :deep(.n-drawer-header) {
  padding: 1.25rem 1.25rem 1rem;
  border-bottom: 1px solid var(--color-border);
}

.shipment-tracking-drawer :deep(.n-drawer-body-content-wrapper),
.shipment-tracking-drawer :deep(.n-drawer-body) {
  padding: 0;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.shipment-tracking-drawer-content :deep(.n-drawer-header__main) {
  min-width: 0;
}

.drawer-header {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.header-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.customer-status,
.status-actions {
  display: flex;
  align-items: center;
  gap: 0.375rem;
  min-width: 0;
}

.customer-status {
  flex: 1 1 10rem;
}

.customer-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  padding: 2px 9px;
  border-radius: 9999px;
  color: var(--tag-sky-fg);
  background: var(--tag-sky-bg);
}

.customer-icon,
.customer-status .status-badge {
  flex-shrink: 0;
}

.status-actions {
  margin-left: auto;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.drawer-customer {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.8125rem;
  font-weight: 600;
  line-height: 1.4;
}

.shipment-no {
  overflow-wrap: anywhere;
  font-family: "Microsoft YaHei UI Bold", "MicrosoftYaHeiUI-Bold", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
  font-size: 1.375rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
  color: var(--color-fg-emphasis);
}

.shipment-no-copy-btn {
  margin: 0;
  padding: 0;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: var(--color-accent-text, var(--color-fg-emphasis));
  max-width: 100%;
}

.shipment-no-copy-btn:hover:not(:disabled) {
  text-decoration: underline;
}

.shipment-no-copy-btn:disabled {
  cursor: default;
  color: var(--color-muted);
}

.transfer-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.875rem;
  line-height: 1.4;
}

.transfer-label {
  color: var(--color-muted);
}

.transfer-value {
  font-weight: 500;
  color: var(--color-fg);
}

.transfer-row .tracking-link,
.transfer-row .transfer-value {
  max-width: 100%;
  overflow-wrap: anywhere;
}

.status-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding-top: 0.125rem;
}

.route-status-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  flex-shrink: 0;
  border: none;
  cursor: pointer;
  transition: opacity 0.15s ease, transform 0.12s ease;
}

.route-status-btn:hover:not(:disabled) {
  opacity: 0.88;
  transform: translateY(-1px);
}

.route-status-btn:disabled {
  cursor: wait;
  opacity: 0.75;
}

.route-status-btn--empty {
  border-radius: 0.25rem;
  padding: 0.2rem 0.5rem;
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25;
  color: var(--tag-slate-fg);
  background: var(--tag-slate-bg);
}

.route-status-btn__icon {
  height: 0.75rem;
  width: 0.75rem;
  flex-shrink: 0;
}

.route-status-btn__icon--spin {
  animation: route-status-spin 0.8s linear infinite;
}

@keyframes route-status-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .route-status-btn {
    transition: none;
  }
  .route-status-btn:hover:not(:disabled) {
    transform: none;
  }
  .route-status-btn__icon--spin {
    animation: none;
  }
}

.shipment-status-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0.2rem 0.5rem;
  border-radius: 0.25rem;
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25;
  white-space: nowrap;
}

.shipment-status-badge--default {
  color: var(--tag-default-fg);
  background: var(--tag-default-bg);
}
.shipment-status-badge--warning {
  color: var(--tag-warning-fg);
  background: var(--tag-warning-bg);
}
.shipment-status-badge--success {
  color: var(--tag-success-fg);
  background: var(--tag-success-bg);
}
.shipment-status-badge--error {
  color: var(--tag-error-fg);
  background: var(--tag-error-bg);
}
.shipment-status-badge--slate {
  color: var(--tag-slate-fg);
  background: var(--tag-slate-bg);
}
.shipment-status-badge--sky {
  color: var(--tag-sky-fg);
  background: var(--tag-sky-bg);
}
.shipment-status-badge--teal {
  color: var(--tag-teal-fg);
  background: var(--tag-teal-bg);
}
.shipment-status-badge--indigo {
  color: var(--tag-indigo-fg);
  background: var(--tag-indigo-bg);
}
.shipment-status-badge--violet {
  color: var(--tag-violet-fg);
  background: var(--tag-violet-bg);
}
.shipment-status-badge--cyan {
  color: var(--tag-cyan-fg);
  background: var(--tag-cyan-bg);
}
.shipment-status-badge--orange {
  color: var(--tag-orange-fg);
  background: var(--tag-orange-bg);
}
.shipment-status-badge--rose {
  color: var(--tag-rose-fg);
  background: var(--tag-rose-bg);
}

.link-icon {
  height: 0.875rem;
  width: 0.875rem;
  flex-shrink: 0;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  border-radius: 9999px;
  padding: 0.1875rem 0.625rem;
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25;
}

.status-badge--transit {
  background: rgb(219 234 254);
  color: rgb(29 78 216);
}

.status-badge--delivered {
  background: rgb(220 252 231);
  color: rgb(21 128 61);
}

.status-badge--inspection {
  background: rgb(254 243 199);
  color: rgb(180 83 9);
}

.status-badge--unknown {
  background: var(--color-btn-ghost-bg);
  color: var(--color-muted);
}

[data-theme='dark'] .status-badge--transit {
  background: rgb(30 58 138 / 0.45);
  color: rgb(147 197 253);
}

[data-theme='dark'] .status-badge--delivered {
  background: rgb(20 83 45 / 0.4);
  color: rgb(134 239 172);
}

[data-theme='dark'] .status-badge--inspection {
  background: rgb(120 53 15 / 0.4);
  color: rgb(253 230 138);
}

.tracking-link {
  font-weight: 500;
  color: rgb(37 99 235);
}

[data-theme='dark'] .tracking-link {
  color: rgb(96 165 250);
}

.tracking-link--clickable {
  cursor: pointer;
}

.tracking-link--clickable:hover {
  text-decoration: underline;
}

.tracking-link:disabled {
  cursor: default;
  opacity: 0.85;
}

.drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 0 1.25rem 1.5rem;
}

.drawer-section {
  border-bottom: 1px solid var(--color-border);
  padding: 0.75rem 0;
}

.section-label {
  font-size: 0.6875rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--color-muted);
}

.meta-section {
  container-type: inline-size;
}

.meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.meta-item {
  margin: 0;
}

.meta-item dd {
  margin: 0;
}

.meta-item--split {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1rem 1.5rem;
}

.meta-split-cell {
  min-width: 0;
  overflow-wrap: anywhere;
}

@container (width < 33rem) {
  .meta-channel {
    order: -1;
    grid-column: 1 / -1;
  }
}

@container (min-width: 33rem) {
  .meta-list {
    display: grid;
    grid-template-columns: 0.65fr 1.8fr 1.3fr 1fr 1fr;
    gap: 0.75rem;
  }
  .meta-item--split { display: contents; }
}

.meta-carrier {
  word-break: break-word;
}

.section-value {
  margin-top: 0.375rem;
  font-size: 0.9375rem;
  font-weight: 600;
  color: var(--color-fg-emphasis);
}

.drawer-yahei-bold {
  font-family: "Microsoft YaHei UI Bold", "MicrosoftYaHeiUI-Bold", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
  font-weight: 700;
  letter-spacing: 0;
}

.timeline-section {
  padding-bottom: 1rem;
  border-bottom: none;
}
</style>
