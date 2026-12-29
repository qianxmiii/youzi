<script setup lang="ts">
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { Check, Copy, Trash2 } from 'lucide-vue-next'
import { ICON_STROKE } from '@/constants/icons'
import { NButton, NPopconfirm, NSpin, useMessage } from 'naive-ui'
import { computed, onMounted, ref, watch } from 'vue'
import {
  deleteShipmentTrackingLog,
  getShipmentCarrierTrackingLogs,
  getShipmentTrackingLogs,
  getShipment,
  syncCarrierTracking,
  syncShipmentsRouteStatusFromDps,
} from '@/api/shipments'
import type { CarrierTrackingLog, TrackingLog } from '@/types/tracking'
import type { Shipment } from '@/types/shipment'
import { notifyTrackingSyncResult } from '@/utils/trackingSyncNotify'
import { apiErrorMessage } from '@/utils/apiError'

const props = withDefaults(
  defineProps<{
    shipmentId: string
    shipment?: Shipment | null
    mode?: 'compact' | 'drawer'
    initialTab?: 'internal' | 'carrier'
  }>(),
  {
    mode: 'compact',
    initialTab: 'internal',
  },
)

const emit = defineEmits<{
  'tab-selected': [tab: 'internal' | 'carrier']
  'shipment-updated': [shipment: Shipment]
}>()

function fullTrackingTime(value: string) {
  const parts = value.trim().match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?/)
  return parts ? parts[1] + ' ' + parts[2] + ':' + (parts[3] ?? '00') : value
}

type LogRow = Pick<TrackingLog, 'id' | 'trackingTime' | 'trackingDesc' | 'dpsNodeId' | 'dpsStatus' | 'dpsStatusName'>

const statusHue: Record<string, number> = {
  '202': 214, // 入库
  '203': 255, // 出库
  '204': 34,  // 出口报关
  '205': 169, // 出口放行
  '301': 232, // 离港
  '306': 191, // 到港
  '403': 145, // 进口放行
  '501': 24,  // 提柜
  '502': 279, // 中转仓
  '509': 321, // 卡派预约
  '510': 43,  // 快递派
  '601': 120, // 签收
}

function nodeStatusStyle(log: LogRow) {
  const hue = log.dpsStatusName?.includes('异常') ? 0 : statusHue[log.dpsStatus ?? '']
  return hue == null ? undefined : { '--status-tone': hue + ' 76%' }
}

const message = useMessage()

const activeTab = ref<'internal' | 'carrier'>(props.initialTab)
const loading = ref(false)
const syncingInternal = ref(false)
const syncingCarrier = ref(false)
const logs = ref<LogRow[]>([])
const total = ref(0)
const copiedLogId = ref<string | null>(null)
const deletingLogId = ref<string | null>(null)

const isDrawer = computed(() => props.mode === 'drawer')
const timeline = ref<HTMLElement | null>(null)
const timelineMinHeight = ref('')

// 清空旧轨迹前保留当前可见区域，避免加载中或新列表较短时浏览器收缩滚动范围。
function keepTimelinePosition() {
  const panel = timeline.value
  if (!panel) return
  timelineMinHeight.value = ''
  for (let parent = panel.parentElement; parent; parent = parent.parentElement) {
    if (parent.scrollTop <= 0 || !/^(auto|scroll)$/.test(getComputedStyle(parent).overflowY)) continue
    const bottom = parent.getBoundingClientRect().top + parent.clientTop + parent.clientHeight
    const height = Math.min(parent.clientHeight, bottom - panel.getBoundingClientRect().top)
    if (height > 0) timelineMinHeight.value = Math.ceil(height) + 'px'
    break
  }
}

let loadRevision = 0
let loadedScope = ''

async function load() {
  const revision = ++loadRevision
  const scope = `${props.shipmentId}:${activeTab.value}`
  if (scope !== loadedScope) {
    if (isDrawer.value) keepTimelinePosition()
    logs.value = []
    total.value = 0
  }
  loading.value = true
  try {
    const limit = isDrawer.value ? 200 : 3
    if (activeTab.value === 'internal') {
      const res = await getShipmentTrackingLogs(props.shipmentId, { limit, offset: 0 })
      if (revision !== loadRevision) return
      logs.value = res.items
      total.value = res.total
    } else {
      const res = await getShipmentCarrierTrackingLogs(props.shipmentId, { limit, offset: 0 })
      if (revision !== loadRevision) return
      logs.value = (res.items as CarrierTrackingLog[]).map((item) => ({
        id: item.id,
        trackingTime: item.trackingTime,
        trackingDesc: item.trackingDesc,
      }))
      total.value = res.total
    }
    loadedScope = scope
  } finally {
    if (revision === loadRevision) loading.value = false
  }
}

function resetForShipment() {
  activeTab.value = props.initialTab
}

async function selectTab(tab: 'internal' | 'carrier') {
  if (activeTab.value === tab) return
  activeTab.value = tab
  emit('tab-selected', tab)
  await load()
}

async function reloadInternalTracking() {
  activeTab.value = 'internal'
  await load()
}

defineExpose({
  reloadInternalTracking,
  updating: computed(() => syncingInternal.value || syncingCarrier.value || !!deletingLogId.value),
})

onMounted(() => {
  resetForShipment()
  load()
})
watch(() => props.shipmentId, () => {
  resetForShipment()
  load()
})
watch(() => props.initialTab, (tab) => {
  if (activeTab.value === tab) return
  activeTab.value = tab
  load()
})

async function copyLog(log: LogRow) {
  try {
    await navigator.clipboard.writeText(`${log.trackingTime}\n${log.trackingDesc}`)
    copiedLogId.value = log.id
    message.success('已复制')
    window.setTimeout(() => {
      if (copiedLogId.value === log.id) copiedLogId.value = null
    }, 1500)
  } catch {
    message.error('复制失败')
  }
}

async function refreshShipmentAfterSync() {
  const shipmentId = props.shipmentId
  try {
    const row = await getShipment(shipmentId)
    if (shipmentId === props.shipmentId) emit('shipment-updated', row)
  } catch {
    /* 列表/抽屉已有行数据兜底 */
  }
}

async function deleteLog(log: LogRow) {
  if (activeTab.value !== 'internal' || !log.dpsNodeId?.trim() || deletingLogId.value || syncingInternal.value || syncingCarrier.value) return
  const shipmentId = props.shipmentId
  deletingLogId.value = log.id
  try {
    const result = await deleteShipmentTrackingLog(shipmentId, log.id)
    if (shipmentId === props.shipmentId) {
      if (activeTab.value === 'internal') {
        logs.value = logs.value.filter(row => row.id !== log.id)
        total.value = Math.max(0, total.value - 1)
        if (result.refreshed) await load().catch(() => message.warning('路由已删除，轨迹列表刷新失败'))
      }
      if (shipmentId === props.shipmentId) await refreshShipmentAfterSync()
    }
    if (result.refreshed) message.success('路由已删除')
    else message.warning('DPS 已删除路由，刷新未完成，可点击「更新内部路由」核对')
  } catch (error) {
    message.error(apiErrorMessage(error, '删除内部路由失败'))
  } finally {
    deletingLogId.value = null
  }
}

async function handleSyncInternal() {
  if (syncingInternal.value || syncingCarrier.value || deletingLogId.value) return
  const shipment = props.shipment
  const sn = shipment?.shipmentNo?.trim()
  if (!sn) {
    message.warning('缺少运单号')
    return
  }
  if (!shipment?.waybillId?.trim()) {
    message.warning('缺少 DPS 运单 ID，请先更新运单资料')
    return
  }
  syncingInternal.value = true
  try {
    const res = await syncShipmentsRouteStatusFromDps([sn])
    if (res.missingWaybillId) {
      message.warning('缺少 DPS 运单 ID，请先更新运单资料')
      return
    }
    if (res.failed) {
      message.error(res.errors?.[0] || '更新内部路由失败')
      return
    }
    await reloadInternalTracking()
    await refreshShipmentAfterSync()
    if (res.empty) message.info('DPS 暂无轨迹节点')
    else if (res.updated) message.success('内部路由已更新')
    else message.info('内部路由无变化')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '更新内部路由失败')
  } finally {
    syncingInternal.value = false
  }
}

async function handleSyncCarrier() {
  const sn = props.shipment?.shipmentNo?.trim()
  if (!sn) {
    message.warning('缺少运单号')
    return
  }
  syncingCarrier.value = true
  try {
    const res = await syncCarrierTracking([sn])
    notifyTrackingSyncResult(message, res, '承运商轨迹')
    activeTab.value = 'carrier'
    await load()
    await refreshShipmentAfterSync()
  } catch (e) {
    message.error(carrierVisible.value && e instanceof Error ? e.message : '更新承运商轨迹失败')
  } finally {
    syncingCarrier.value = false
  }
}

</script>

<template>
  <!-- Drawer：设计稿时间轴 -->
  <div v-if="isDrawer" ref="timeline" class="tracking-timeline-section" :style="{ minHeight: timelineMinHeight }">
    <div class="tracking-tab-switch tracking-tab-switch--full mb-3 rounded-lg p-0.5">
      <button
        type="button"
        class="tracking-tab-btn"
        :class="{ 'tracking-tab-btn--active': activeTab === 'internal' }"
        @click="selectTab('internal')"
      >
        内部路由
      </button>
      <button
        type="button"
        class="tracking-tab-btn"
        :class="{ 'tracking-tab-btn--active': activeTab === 'carrier' }"
        @click="selectTab('carrier')"
      >
        承运商路由
      </button>
    </div>

    <div class="tracking-sync-actions mb-4 flex flex-wrap gap-2">
      <slot name="tracking-actions" :syncing="syncingInternal || syncingCarrier" />
      <NButton
        size="small"
        class="flex-1"
        :loading="syncingInternal"
        :disabled="syncingCarrier"
        title="同步当前运单的内部路由和明细状态"
        @click="handleSyncInternal"
      >
        更新内部路由
      </NButton>
      <NButton
        size="small"
        class="flex-1"
        :loading="syncingCarrier"
        :disabled="syncingInternal"
        @click="handleSyncCarrier"
      >
        更新承运商轨迹
      </NButton>
    </div>

    <div v-if="activeTab === 'carrier' && !carrierVisible" class="flex items-center gap-2 text-sm">
      <span>***</span>
      <CarrierVisibilityToggle />
    </div>
    <NSpin v-else :show="loading">
      <div v-if="!loading && total === 0" class="text-sm text-[var(--color-muted)]">
        暂无轨迹记录
      </div>
      <ol v-else class="tracking-timeline-list">
        <li
          v-for="(log, index) in logs"
          :key="log.id"
          class="tracking-timeline-item"
          :class="{
            'tracking-timeline-item--latest': index === 0,
            'tracking-timeline-item--past': index > 0,
          }"
        >
          <div
            class="tracking-timeline-marker"
            :class="index === 0 ? 'tracking-timeline-marker--solid' : 'tracking-timeline-marker--dot'"
            aria-hidden="true"
          />
          <div class="tracking-timeline-body tracking-timeline-body--with-copy">
            <button
              type="button"
              class="tracking-copy-btn"
              :class="{ 'tracking-copy-btn--copied': copiedLogId === log.id }"
              :aria-label="copiedLogId === log.id ? '已复制' : '复制轨迹'"
              @click="copyLog(log)"
            >
              <Check
                v-if="copiedLogId === log.id"
                class="h-3.5 w-3.5"
                :stroke-width="ICON_STROKE"
                aria-hidden="true"
              />
              <Copy
                v-else
                class="h-3.5 w-3.5"
                :stroke-width="ICON_STROKE"
                aria-hidden="true"
              />
            </button>
            <div class="flex flex-wrap items-center gap-x-2">
              <time class="timeline-time" :title="log.trackingTime">{{ fullTrackingTime(log.trackingTime) }}</time>
              <span v-if="activeTab === 'internal' && log.dpsStatusName" class="node-status" :style="nodeStatusStyle(log)">
                {{ log.dpsStatusName }}
              </span>
              <NPopconfirm
                v-if="activeTab === 'internal' && log.dpsNodeId?.trim()"
                positive-text="删除"
                negative-text="取消"
                @positive-click="deleteLog(log)"
              >
                <template #trigger>
                  <NButton
                    size="tiny" quaternary type="error"
                    title="删除内部路由" aria-label="删除内部路由"
                    :loading="deletingLogId === log.id"
                    :disabled="Boolean(deletingLogId) || syncingInternal || syncingCarrier || loading"
                  >
                    <template #icon><Trash2 :size="14" :stroke-width="ICON_STROKE" aria-hidden="true" /></template>
                  </NButton>
                </template>
                确定从 DPS 删除这条路由？
              </NPopconfirm>
              <slot
                v-if="activeTab === 'carrier' && !loading"
                name="carrier-log-action"
                :log="log"
                :syncing="syncingInternal || syncingCarrier"
              />
            </div>
            <div
              class="timeline-content"
              :class="{ 'timeline-content--emphasis': index === 0 }"
            >
              {{ log.trackingDesc }}
            </div>
          </div>
        </li>
      </ol>
    </NSpin>
  </div>

  <!-- Compact：列表页内嵌（保留原样式） -->
  <div v-else class="px-4 py-3">
    <div class="mb-3 inline-flex rounded-lg bg-[var(--color-btn-ghost-bg)] p-0.5">
      <button
        type="button"
        class="tracking-tab-btn"
        :class="{ 'tracking-tab-btn--active': activeTab === 'internal' }"
        @click="selectTab('internal')"
      >
        内部路由
      </button>
      <button
        type="button"
        class="tracking-tab-btn"
        :class="{ 'tracking-tab-btn--active': activeTab === 'carrier' }"
        @click="selectTab('carrier')"
      >
        承运商
      </button>
    </div>
    <div v-if="activeTab === 'carrier' && !carrierVisible" class="flex items-center gap-2 text-sm">
      <span>***</span>
      <CarrierVisibilityToggle />
    </div>
    <NSpin v-else :show="loading">
      <div v-if="!loading && total === 0" class="text-xs text-[var(--color-muted)]">暂无轨迹记录</div>
      <ul v-else class="space-y-2">
        <li
          v-for="log in logs"
          :key="log.id"
          class="tracking-log-item tracking-log-item--copyable border-l-2 pl-3 text-xs"
          :class="activeTab === 'carrier' ? 'tracking-log-item--carrier' : 'tracking-log-item--internal'"
          role="button"
          tabindex="0"
          title="点击复制时间与描述"
          @click="copyLog(log)"
          @keydown.enter.prevent="copyLog(log)"
        >
          <button
            type="button"
            class="tracking-copy-btn tracking-copy-btn--compact"
            :class="{ 'tracking-copy-btn--copied': copiedLogId === log.id }"
            :aria-label="copiedLogId === log.id ? '已复制' : '复制轨迹'"
            @click.stop="copyLog(log)"
          >
            <Check
              v-if="copiedLogId === log.id"
              class="h-3 w-3"
              :stroke-width="ICON_STROKE"
              aria-hidden="true"
            />
            <Copy
              v-else
              class="h-3 w-3"
              :stroke-width="ICON_STROKE"
              aria-hidden="true"
            />
          </button>
          <div class="flex flex-wrap items-center gap-x-2">
            <div class="timeline-time">{{ log.trackingTime }}</div>
            <span v-if="activeTab === 'internal' && log.dpsStatusName" class="node-status" :style="nodeStatusStyle(log)">
              {{ log.dpsStatusName }}
            </span>
          </div>
          <div class="timeline-content mt-0.5">{{ log.trackingDesc }}</div>
        </li>
      </ul>
    </NSpin>
  </div>
</template>

<style scoped>
.node-status {
  --status-tone: 215 12%;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  color: hsl(var(--status-tone) 27%);
  background: hsl(var(--status-tone) 94%);
}

[data-theme='dark'] .node-status {
  color: hsl(var(--status-tone) 80%);
  background: hsl(var(--status-tone) 45% / 20%);
}

.tracking-tab-switch {
  background: rgb(241 245 249);
}

.tracking-tab-switch--full {
  position: sticky;
  top: 0;
  z-index: 4;
  box-shadow: 0 0 0 5px var(--color-panel);
  display: flex;
  width: 100%;
}

[data-theme='dark'] .tracking-tab-switch {
  background: rgb(39 39 42);
}

.tracking-tab-btn {
  border-radius: 0.375rem;
  padding: 0.5rem 0.875rem;
  font-size: 0.8125rem;
  font-weight: 500;
  color: var(--color-muted);
  transition: background-color 0.15s, color 0.15s, box-shadow 0.15s;
}

.tracking-tab-switch--full .tracking-tab-btn {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
}

.tracking-tab-btn--active {
  background: var(--color-panel);
  color: rgb(79 70 229);
  box-shadow: 0 1px 3px rgb(24 24 27 / 0.08);
}

[data-theme='dark'] .tracking-tab-btn--active {
  color: rgb(196 181 253);
}

.tracking-timeline-list {
  position: relative;
  list-style: none;
  margin: 0;
  padding: 0;
}

.tracking-timeline-item {
  position: relative;
  display: flex;
  gap: 0.875rem;
  padding-bottom: 0.875rem;
}

.tracking-timeline-item:last-child {
  padding-bottom: 0;
}

.tracking-timeline-item:not(:last-child)::before {
  content: '';
  position: absolute;
  left: 11px;
  top: 24px;
  bottom: 0;
  width: 1px;
  background: var(--color-border);
}

.tracking-timeline-marker {
  position: relative;
  z-index: 1;
  flex-shrink: 0;
  margin-top: 2px;
}

.tracking-timeline-marker--solid,
.tracking-timeline-marker--dot {
  display: flex;
  height: 24px;
  width: 24px;
  align-items: center;
  justify-content: center;
  border-radius: 9999px;
  background: rgb(219 234 254);
}

.tracking-timeline-marker--solid::after,
.tracking-timeline-marker--dot::after {
  content: '';
  border-radius: 9999px;
  background: rgb(59 130 246);
}

.tracking-timeline-marker--solid::after {
  height: 10px;
  width: 10px;
}

.tracking-timeline-marker--dot::after {
  height: 8px;
  width: 8px;
  background: rgb(96 165 250);
}

[data-theme='dark'] .tracking-timeline-marker--solid,
[data-theme='dark'] .tracking-timeline-marker--dot {
  background: rgb(30 58 138 / 0.5);
}

[data-theme='dark'] .tracking-timeline-marker--solid::after,
[data-theme='dark'] .tracking-timeline-marker--dot::after {
  background: rgb(96 165 250);
}

.tracking-timeline-body {
  min-width: 0;
  flex: 1;
  padding-top: 1px;
}

.tracking-timeline-body--with-copy {
  position: relative;
  margin: -0.375rem -0.5rem;
  padding: 0.375rem 2rem 0.375rem 0.5rem;
  border-radius: 0.5rem;
}

.tracking-copy-btn {
  position: absolute;
  top: 0.375rem;
  right: 0.375rem;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 1.625rem;
  width: 1.625rem;
  border-radius: 0.375rem;
  color: var(--color-muted);
  opacity: 0;
  transition: opacity 0.15s, color 0.15s, background-color 0.15s;
}

.tracking-timeline-item:hover .tracking-copy-btn,
.tracking-copy-btn--copied {
  opacity: 1;
}

.tracking-copy-btn:hover {
  background: var(--color-panel);
  color: rgb(37 99 235);
}

.tracking-copy-btn--copied {
  color: rgb(22 163 74);
}

[data-theme='dark'] .tracking-copy-btn:hover {
  color: rgb(96 165 250);
}

[data-theme='dark'] .tracking-copy-btn--copied {
  color: rgb(74 222 128);
}

.timeline-content {
  font-size: 15px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--color-fg);
  margin-top: 0.25rem;
  user-select: text;
}

.timeline-content--emphasis {
  font-weight: 600;
  color: var(--color-fg-emphasis);
}

.timeline-time {
  font-size: 13px;
  color: #8c8c8c;
  line-height: 1.35;
  user-select: text;
}

.tracking-log-item--internal {
  border-color: rgb(139 92 246 / 0.45);
}

.tracking-log-item--copyable {
  position: relative;
  margin-left: -0.25rem;
  padding: 0.375rem 1.75rem 0.375rem 0.75rem;
  border-radius: 0.375rem;
  cursor: pointer;
  transition: background-color 0.15s;
}

.tracking-log-item--copyable:hover {
  background: var(--color-btn-ghost-bg);
}

.tracking-log-item--copyable:focus-visible {
  outline: 2px solid rgb(59 130 246 / 0.45);
  outline-offset: 1px;
}

.tracking-copy-btn--compact {
  top: 0.25rem;
  right: 0.125rem;
  height: 1.375rem;
  width: 1.375rem;
}

.tracking-log-item--copyable:hover .tracking-copy-btn,
.tracking-log-item--copyable:focus-within .tracking-copy-btn,
.tracking-log-item--copyable .tracking-copy-btn--copied {
  opacity: 1;
}

.tracking-log-item--carrier {
  border-color: rgb(14 165 233 / 0.45);
}
</style>
