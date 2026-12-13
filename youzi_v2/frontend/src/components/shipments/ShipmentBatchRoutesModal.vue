<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { NAlert, NButton, NCheckbox, NDatePicker, NInput, NModal, NPagination, NSelect, NSpin, NTag } from 'naive-ui'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { api } from '@/api/client'
import {
  deleteShipmentTrackingLog, getShipmentCarrierTrackingLogs, getShipmentTrackingLogs, syncShipmentsRouteStatusFromDps,
} from '@/api/shipments'
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import { normalizeRouteStatusLocalCode, routeStatusLabelZh } from '@/constants/shipmentRouteStatus'
import type { Shipment } from '@/types/shipment'
import type { TrackingLog } from '@/types/tracking'
import { apiErrorMessage } from '@/utils/apiError'
import { formatDateYmd } from '@/utils/formatDateTime'

const props = defineProps<{ shipments: Shipment[] }>()
const emit = defineEmits<{ close: []; add: [shipments: Shipment[]]; updated: [] }>()

type Mode = 'delete' | 'map'
type ResultStatus = 'success' | 'skipped' | 'failed' | 'unknown'
type Candidate = { shipment: Shipment; log: TrackingLog; key: string }
type Selection = Candidate & { targetStatus: string | null; time: string; description: string }
type Result = { row: Selection; status: ResultStatus; message: string }
type StatusOption = { label: string; value: string }

const mode = ref<Mode>('delete')
const stage = ref<'pick' | 'review' | 'result'>('pick')
const busy = ref(false)
const activeId = ref(props.shipments[0]?.id ?? '')
const crossShipment = ref(false)
const shipmentSearch = ref('')
const keyword = ref('')
const sourceStatus = ref<string | null>(null)
const targets = ref<StatusOption[]>([])
const targetError = ref('')
const batchStatus = ref<string | null>(null)
const dateRange = ref<[number, number] | null>(null)
const page = ref(1)
const pageSize = 30
const error = ref('')
const refreshWarning = ref('')
const results = ref<Result[]>([])
const internalCache = reactive(new Map<string, TrackingLog[]>())
const carrierCache = reactive(new Map<string, TrackingLog[]>())
const pending = reactive(new Set<string>())
const failures = reactive(new Map<string, string>())
const selections = {
  delete: reactive(new Map<string, Selection>()),
  map: reactive(new Map<string, Selection>()),
}

const modeOptions = [{ label: '删除内部路由', value: 'delete' }, { label: '映射承运商轨迹', value: 'map' }]
const resultLabels = { success: '成功', skipped: '跳过', failed: '失败', unknown: '待核对' }
const resultTypes = { success: 'success', skipped: 'default', failed: 'error', unknown: 'warning' } as const
const cache = computed(() => mode.value === 'delete' ? internalCache : carrierCache)
const selected = computed(() => [...selections[mode.value].values()])
const selectedCounts = computed(() => {
  const counts = new Map<string, number>()
  for (const row of selected.value) counts.set(row.shipment.id, (counts.get(row.shipment.id) ?? 0) + 1)
  return counts
})
const matchingShipments = computed(() => {
  const search = shipmentSearch.value.trim().toLowerCase()
  return props.shipments.filter(shipment => shipment.shipmentNo.toLowerCase().includes(search))
})
const sourceShipments = computed(() => crossShipment.value
  ? matchingShipments.value
  : props.shipments.filter(shipment => shipment.id === activeId.value))
const readingCarrier = computed(() => mode.value === 'map' && !carrierVisible.value)
const statusLabels = computed(() => new Map(targets.value.map(option => [option.value, option.label])))
const candidateKey = (shipment: Shipment, log: TrackingLog) => JSON.stringify([shipment.id, log.id])
const candidates = computed<Candidate[]>(() => {
  if (readingCarrier.value) return []
  const search = keyword.value.trim().toLowerCase()
  const dates = dateRange.value?.map(formatDateYmd)
  return sourceShipments.value.flatMap(shipment =>
    (cache.value.get(shipment.id) ?? []).filter(log => {
      const day = log.trackingTime.slice(0, 10)
      return (!search || log.trackingDesc.toLowerCase().includes(search))
        && (mode.value !== 'delete' || !sourceStatus.value || log.dpsStatus === sourceStatus.value)
        && (!dates || (day >= dates[0] && day <= dates[1]))
    }).map(log => ({ shipment, log, key: candidateKey(shipment, log) })),
  )
})
const visibleCandidates = computed(() => candidates.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const sourceFailures = computed(() => sourceShipments.value.filter(row => failures.has(`${mode.value}:${row.id}`)))
const loadedCount = computed(() => sourceShipments.value.filter(row => cache.value.has(row.id)).length)
const isLoading = computed(() => sourceShipments.value.some(row => pending.has(`${mode.value}:${row.id}`)))
const canSelect = (row: Candidate) => mode.value === 'delete' ? Boolean(row.log.dpsNodeId?.trim()) : Boolean(row.shipment.waybillId?.trim())
const selectablePage = computed(() => visibleCandidates.value.filter(canSelect))
const pageSelected = computed(() => selectablePage.value.length > 0
  && selectablePage.value.every(row => selections[mode.value].has(row.key)))

const requests = new Map<string, Promise<TrackingLog[]>>()
async function loadLogs(kind: Mode, shipmentId: string): Promise<TrackingLog[]> {
  const storage = kind === 'delete' ? internalCache : carrierCache
  const found = storage.get(shipmentId)
  if (found) return found
  const key = `${kind}:${shipmentId}`
  const existing = requests.get(key)
  if (existing) return existing
  const fetchLogs = kind === 'delete' ? getShipmentTrackingLogs : getShipmentCarrierTrackingLogs
  pending.add(key)
  failures.delete(key)
  const request = (async () => {
    const logs: TrackingLog[] = []
    const limit = 200
    for (let offset = 0; ; offset += limit) {
      const response = await fetchLogs(shipmentId, { limit, offset })
      logs.push(...response.items)
      if (!response.items.length || offset + response.items.length >= response.total) break
    }
    storage.set(shipmentId, logs)
    return logs
  })()
  requests.set(key, request)
  try {
    return await request
  } catch (cause) {
    failures.set(key, apiErrorMessage(cause, '轨迹加载失败'))
    throw cause
  } finally {
    pending.delete(key)
    requests.delete(key)
  }
}

let loadRevision = 0
async function loadSource() {
  const revision = ++loadRevision
  if (readingCarrier.value || stage.value !== 'pick') return
  const kind = mode.value
  const ids = sourceShipments.value.map(shipment => shipment.id)
  let cursor = 0
  await Promise.all(Array.from({ length: Math.min(ids.length, 4) }, async () => {
    while (revision === loadRevision && cursor < ids.length) {
      await loadLogs(kind, ids[cursor++]).catch(() => undefined)
    }
  }))
}

async function loadTargets() {
  targetError.value = ''
  try {
    const response = await api<{ statuses: StatusOption[] }>('/api/v1/shipment-routes/options')
    targets.value = response.statuses.map(option => ({ ...option, label: `${option.value} ${option.label}` }))
  } catch (cause) {
    targetError.value = apiErrorMessage(cause, '明细状态加载失败')
  }
}

watch([mode, sourceShipments, readingCarrier, stage], () => { void loadSource() }, { immediate: true })
onBeforeUnmount(() => { loadRevision += 1 })
watch([mode, crossShipment, activeId, keyword, shipmentSearch, dateRange, sourceStatus], () => { page.value = 1 })
watch(() => candidates.value.length, count => { page.value = Math.min(page.value, Math.max(1, Math.ceil(count / pageSize))) })
void loadTargets()

function toggle(row: Candidate, checked: boolean) {
  const selection = selections[mode.value]
  if (!checked) {
    selection.delete(row.key)
  } else if (canSelect(row) && !selection.has(row.key)) {
    selection.set(row.key, {
      ...row, targetStatus: batchStatus.value, time: row.log.trackingTime, description: row.log.trackingDesc,
    })
  }
}

function applyMapping() {
  if (!batchStatus.value) return
  for (const row of selected.value) row.targetStatus = batchStatus.value
}

function validMapping(row: Selection) {
  const value = row.time.trim()
  if (!/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value)) return false
  const time = new Date(value.replace(' ', 'T') + 'Z')
  const descriptionLength = row.description.trim().length
  return Number.isFinite(time.getTime()) && time.toISOString().slice(0, 19).replace('T', ' ') === value
    && Boolean(row.targetStatus && statusLabels.value.has(row.targetStatus) && descriptionLength && descriptionLength <= 2000)
}

function matchingRoute(row: Selection, time: string, status: string | null | undefined, description: string) {
  if (time !== row.time.trim()) return false
  if (description.trim() === row.description.trim()) return true
  const target = normalizeRouteStatusLocalCode(row.targetStatus)
  return Boolean(target && normalizeRouteStatusLocalCode(status) === target)
}

const duplicates = computed(() => {
  const found = new Map<string, string>()
  if (mode.value !== 'map') return found
  const queued = new Map<string, Selection[]>()
  for (const row of selected.value) {
    const previous = queued.get(row.shipment.id) ?? []
    if ((internalCache.get(row.shipment.id) ?? []).some(log => matchingRoute(row, log.trackingTime, log.dpsStatus, log.trackingDesc))) {
      found.set(row.key, '已有相同路由')
    } else if (previous.some(entry => matchingRoute(row, entry.time.trim(), entry.targetStatus, entry.description))) {
      found.set(row.key, '与本批其他路由重复')
    } else {
      previous.push(row)
      queued.set(row.shipment.id, previous)
    }
  }
  return found
})
const ready = computed(() => selected.value.length > 0 && !readingCarrier.value && !error.value
  && (mode.value === 'delete' || selected.value.every(row => duplicates.value.has(row.key) || validMapping(row))))

async function checkExisting(rows: Selection[], refresh: boolean) {
  error.value = ''
  try {
    const ids = [...new Set(rows.map(row => row.shipment.id))]
    let cursor = 0
    await Promise.all(Array.from({ length: Math.min(ids.length, 4) }, async () => {
      while (cursor < ids.length) {
        const id = ids[cursor++]
        if (refresh) internalCache.delete(id)
        await loadLogs('delete', id)
      }
    }))
    return true
  } catch (cause) {
    error.value = apiErrorMessage(cause, '已有内部路由核对失败，请重试')
    return false
  }
}

async function review() {
  if (busy.value || !selected.value.length || readingCarrier.value) return
  error.value = ''
  stage.value = 'review'
  if (mode.value !== 'map') return
  if (batchStatus.value) {
    for (const row of selected.value) row.targetStatus ??= batchStatus.value
  }
  busy.value = true
  try { await checkExisting(selected.value, false) }
  finally { busy.value = false }
}

async function mapRoute(row: Selection): Promise<Result> {
  const response = await api<{ items: Array<{ status: 'success' | 'failed' | 'unknown'; message: string }> }>('/api/v1/shipment-routes', {
    method: 'POST',
    retry: 0,
    timeout: 120_000,
    body: { ids: [row.shipment.id], nodeTime: row.time.trim(), nodeDesc: row.description.trim(), status: row.targetStatus },
  })
  const result = response.items[0]
  return result ? { row, ...result } : { row, status: 'unknown', message: 'DPS 未返回逐票结果' }
}

async function submit() {
  if (!ready.value || busy.value || stage.value !== 'review') return
  const action = mode.value
  const rows = selected.value
  busy.value = true
  error.value = ''
  if (action === 'map' && (!await checkExisting(rows, true) || !ready.value)) {
    busy.value = false
    return
  }
  const skipped = new Map(duplicates.value)
  results.value = []
  stage.value = 'result'
  const updated = new Set<string>()
  try {
    for (const row of rows) {
      let result: Result
      const skipReason = skipped.get(row.key)
      try {
        if (action === 'delete') {
          const deleted = await deleteShipmentTrackingLog(row.shipment.id, row.log.id)
          result = { row, status: 'success', message: deleted.refreshed ? '已删除' : '已删除，内部路由需回读' }
        } else if (skipReason) {
          result = { row, status: 'skipped', message: skipReason }
        } else {
          result = await mapRoute(row)
        }
      } catch (cause) {
        const code = (cause as { status?: number; statusCode?: number } | null)?.status
          ?? (cause as { statusCode?: number } | null)?.statusCode
        result = {
          row,
          status: code && code < 500 ? 'failed' : 'unknown',
          message: apiErrorMessage(cause, '请求结果未确认，请核对 DPS'),
        }
      }
      results.value.push(result)
      if (result.status === 'success') updated.add(row.shipment.shipmentNo)
    }
    if (action === 'map' && updated.size) {
      const nos = [...updated]
      for (let i = 0; i < nos.length; i += 200) {
        try {
          const sync = await syncShipmentsRouteStatusFromDps(nos.slice(i, i + 200))
          if (sync.failed || sync.empty || sync.missingWaybillId) refreshWarning.value = '部分运单的内部路由需要重新回读。'
        } catch {
          refreshWarning.value = '部分运单的内部路由需要重新回读。'
        }
      }
    }
    if (updated.size) emit('updated')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <NModal
    :show="true" preset="card" title="批量路由" :style="{ width: 'min(1120px, calc(100vw - 2rem))' }"
    :mask-closable="false" :closable="!busy" :close-on-esc="!busy"
    @update:show="value => { if (!value && !busy) emit('close') }"
  >
    <div v-if="stage === 'pick'" class="space-y-3">
      <div class="flex flex-wrap items-center gap-2">
        <NButton size="small" @click="emit('add', shipments)">批量新增</NButton>
        <NSelect v-model:value="mode" :options="modeOptions" size="small" class="w-44" aria-label="路由操作" />
        <CarrierVisibilityToggle v-if="mode === 'map'" />
        <NCheckbox v-model:checked="crossShipment">跨运单筛选</NCheckbox>
      </div>
      <div class="grid min-w-0 gap-3 sm:grid-cols-[15rem_minmax(0,1fr)]">
        <aside class="min-w-0 rounded border border-[var(--color-border)] p-2">
          <NInput v-model:value="shipmentSearch" placeholder="搜索运单号" size="small" clearable aria-label="搜索运单号" />
          <div class="mt-2 max-h-[48vh] overflow-auto">
            <button
              v-for="shipment in matchingShipments" :key="shipment.id" type="button"
              class="flex w-full cursor-pointer items-center justify-between gap-1 rounded px-2 py-2 text-left text-xs hover:bg-[var(--tag-slate-bg)]"
              :class="{ 'bg-[var(--tag-violet-bg)]': activeId === shipment.id && !crossShipment }"
              @click="activeId = shipment.id; crossShipment = false"
            >
              <span>{{ shipment.shipmentNo }}</span>
              <span class="shrink-0 text-secondary">{{ selectedCounts.get(shipment.id) || 0 }} / {{ cache.get(shipment.id)?.length ?? '—' }}</span>
            </button>
            <p v-if="!matchingShipments.length" class="p-2 text-xs text-secondary">没有匹配的运单</p>
          </div>
        </aside>
        <section v-if="readingCarrier" class="p-4 text-sm text-secondary">点击眼睛图标显示承运商轨迹。</section>
        <section v-else class="min-w-0 space-y-2">
          <div class="flex flex-wrap gap-2">
            <NInput v-model:value="keyword" class="w-44" size="small" clearable placeholder="轨迹关键词" aria-label="轨迹关键词" />
            <NDatePicker v-model:value="dateRange" type="daterange" size="small" clearable />
            <NSelect v-if="mode === 'delete'" v-model:value="sourceStatus" :options="targets" class="w-44" size="small" clearable filterable placeholder="明细状态" aria-label="明细状态" />
          </div>
          <p v-if="targetError" class="text-xs text-secondary">{{ targetError }} <NButton size="tiny" text @click="loadTargets()">重试</NButton></p>
          <p v-if="sourceFailures.length" role="alert" class="text-xs text-red-600">
            {{ sourceFailures.length }} 票轨迹加载失败。{{ failures.get(`${mode}:${sourceFailures[0].id}`) }}
            <NButton size="tiny" text @click="loadSource()">重试</NButton>
          </p>
          <div class="flex items-center justify-between gap-2 text-xs text-secondary">
            <NCheckbox :checked="pageSelected" :disabled="!selectablePage.length" @update:checked="checked => selectablePage.forEach(row => toggle(row, checked))">勾选本页</NCheckbox>
            <span>{{ isLoading ? `已加载 ${loadedCount}/${sourceShipments.length} 票 · ` : '' }}{{ candidates.length }} 条轨迹</span>
          </div>
          <div class="max-h-[42vh] space-y-1 overflow-auto">
            <div v-for="row in visibleCandidates" :key="row.key" class="flex items-start gap-2 rounded border border-[var(--color-border)] p-2">
              <NCheckbox :checked="selections[mode].has(row.key)" :disabled="!canSelect(row)" :aria-label="`选择 ${row.shipment.shipmentNo} ${row.log.trackingTime}`" @update:checked="checked => toggle(row, checked)" />
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap gap-x-2 text-xs text-secondary">
                  <strong>{{ row.shipment.shipmentNo }}</strong><span>{{ row.log.trackingTime }}</span>
                  <span v-if="row.log.dpsStatus">{{ routeStatusLabelZh(row.log.dpsStatus) }}</span>
                  <span v-if="!canSelect(row)">{{ mode === 'delete' ? '缺 DPS 路由 ID' : '缺 DPS 运单 ID' }}</span>
                </div>
                <p class="whitespace-pre-wrap break-words text-sm">{{ row.log.trackingDesc }}</p>
              </div>
            </div>
            <p v-if="!visibleCandidates.length" class="p-4 text-center text-sm text-secondary">{{ isLoading ? '正在加载轨迹…' : '没有匹配的轨迹' }}</p>
          </div>
          <NPagination v-if="candidates.length > pageSize" v-model:page="page" :page-size="pageSize" :item-count="candidates.length" size="small" />
        </section>
      </div>
    </div>

    <div v-else-if="stage === 'review'" class="space-y-3">
      <NAlert v-if="error" type="error">
        {{ error }} <NButton size="tiny" text :disabled="busy" @click="review">重试核对</NButton>
      </NAlert>
      <template v-if="!readingCarrier">
        <div v-if="mode === 'map'" class="flex flex-wrap items-center gap-2">
          <NSelect v-model:value="batchStatus" :options="targets" class="w-60" size="small" filterable placeholder="统一映射的明细状态" aria-label="统一映射的明细状态" :disabled="busy" />
          <NButton size="small" :disabled="!batchStatus || busy" @click="applyMapping">应用到已选</NButton>
        </div>
        <p v-else class="text-sm text-secondary">确认后会从 DPS 删除以下内部路由。</p>
        <div class="max-h-[56vh] space-y-2 overflow-auto">
          <section v-for="row in selected" :key="row.key" class="space-y-2 rounded border border-[var(--color-border)] p-2.5">
            <div class="flex flex-wrap items-center gap-2 text-xs">
              <strong>{{ row.shipment.shipmentNo }}</strong><span class="text-secondary">{{ row.log.trackingTime }}</span>
              <NTag v-if="duplicates.has(row.key)" size="small">{{ duplicates.get(row.key) }}，跳过</NTag>
              <NButton class="ml-auto" size="tiny" text :disabled="busy" @click="toggle(row, false)">移除</NButton>
            </div>
            <div :class="mode === 'map' ? 'grid gap-2 md:grid-cols-2' : ''">
              <p class="whitespace-pre-wrap break-words text-sm">{{ row.log.trackingDesc }}</p>
              <div v-if="mode === 'map'" class="space-y-1.5">
                <div class="grid gap-1.5 sm:grid-cols-2">
                  <NSelect v-model:value="row.targetStatus" :options="targets" size="small" filterable placeholder="内部明细状态" aria-label="内部明细状态" :disabled="busy" />
                  <NInput v-model:value="row.time" size="small" placeholder="YYYY-MM-DD HH:mm:ss" aria-label="节点时间" :disabled="busy" />
                </div>
                <NInput v-model:value="row.description" type="textarea" size="small" :maxlength="2000" :autosize="{ minRows: 2, maxRows: 4 }" aria-label="内部路由文案" :disabled="busy" />
              </div>
            </div>
          </section>
        </div>
        <p v-if="mode === 'map' && selected.length && !ready" class="text-xs text-secondary">请为每条待写入路由选择明细状态，并核对时间和文案。</p>
      </template>
      <div v-else class="flex items-center gap-2 text-sm text-secondary"><CarrierVisibilityToggle />显示承运商轨迹后继续核对。</div>
    </div>

    <div v-else class="space-y-2">
      <NSpin :show="busy" :description="`已处理 ${results.length} / ${selected.length} 条`">
        <p class="mb-2 text-sm" aria-live="polite">
          {{ Object.entries(resultLabels).map(([status, label]) => `${label} ${results.filter(row => row.status === status).length}`).join(' · ') }}
        </p>
        <NAlert v-if="refreshWarning" type="warning" class="mb-2">{{ refreshWarning }}</NAlert>
        <div class="max-h-[50vh] space-y-1 overflow-auto">
          <div v-for="result in results" :key="result.row.key" class="flex flex-wrap items-center gap-2 rounded border border-[var(--color-border)] p-2 text-sm">
            <NTag :type="resultTypes[result.status]" size="small">{{ resultLabels[result.status] }}</NTag>
            <strong>{{ result.row.shipment.shipmentNo }}</strong><span class="text-xs text-secondary">{{ result.row.time }}</span><span>{{ result.message }}</span>
          </div>
        </div>
      </NSpin>
    </div>

    <template #footer>
      <div class="flex flex-wrap items-center justify-end gap-2">
        <span class="mr-auto text-sm text-secondary" aria-live="polite">
          已选 {{ selectedCounts.size }} 票、{{ selected.length }} 条
          <template v-if="busy && stage === 'result'"> · 已处理 {{ results.length }}/{{ selected.length }} 条</template>
        </span>
        <NButton size="small" :disabled="busy" @click="stage === 'review' ? stage = 'pick' : emit('close')">
          {{ stage === 'review' ? '返回选择' : '关闭' }}
        </NButton>
        <NButton v-if="stage === 'pick'" size="small" type="primary" :disabled="!selected.length || readingCarrier" @click="review">核对已选</NButton>
        <NButton v-if="stage === 'review'" size="small" :type="mode === 'delete' ? 'error' : 'primary'" :loading="busy" :disabled="!ready" @click="submit">
          {{ mode === 'delete' ? '确认删除' : '新增内部路由' }}
        </NButton>
      </div>
    </template>
  </NModal>
</template>
