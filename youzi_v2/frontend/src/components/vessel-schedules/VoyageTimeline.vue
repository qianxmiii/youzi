<script setup lang="ts">
import { Layers, SquareArrowOutUpRight } from 'lucide-vue-next'
import { ICON_STROKE } from '@/constants/icons'
import { useMessage } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import TableActionIcon from '@/components/common/TableActionIcon.vue'
import { subscribePortCall, unsubscribePortCall } from '@/api/vesselSchedules'
import type { MaritimeStatus, VoyagePortCall } from '@/types/vesselSchedule'
import { formatPortCallTime } from '@/utils/vesselVoyageDisplay'
import { formatPortDisplay } from '@/utils/portDisplay'

const props = defineProps<{
  vesselVoyage: string
  shippingCompany?: string | null
  portCalls: VoyagePortCall[]
  tableFilter?: string
  selectedPortCallId?: string | null
}>()

const emit = defineEmits<{
  refresh: []
  'select-bills': [portCallId: string]
}>()

const message = useMessage()
const router = useRouter()
const togglingId = ref<string | null>(null)
const tableWrap = ref<HTMLElement | null>(null)

type TimeField = 'eta' | 'ata' | 'etd' | 'atd'

const STATUS_ZH: Partial<Record<MaritimeStatus, string>> = {
  departed: '已离港',
  arrived: '已到港',
  arriving_soon: '即将到港',
  departing_soon: '即将离港',
  in_transit: '航行中',
  planned: '计划中',
  unknown: '待确认',
}

const filteredPortCalls = computed(() => {
  const q = (props.tableFilter ?? '').trim().toLowerCase()
  const sorted = [...props.portCalls].sort((a, b) => a.sequence - b.sequence)
  if (!q) return sorted
  const carrier = (props.shippingCompany ?? '').trim().toLowerCase()
  if (carrier && carrier.includes(q)) return sorted
  return sorted.filter((pc) => {
    const port = formatPortDisplay(pc).toLowerCase()
    const status = (pc.statusLabel || pc.status || '').toLowerCase()
    const code = (pc.portCode || '').toLowerCase()
    return port.includes(q) || status.includes(q) || statusLabel(pc).includes(q) || code.includes(q)
  })
})

const totalPorts = computed(() => filteredPortCalls.value.length)

watch([() => props.selectedPortCallId, filteredPortCalls, tableWrap], () => {
  const wrap = tableWrap.value
  if (!wrap || !props.selectedPortCallId) return
  const row = Array.from(wrap.querySelectorAll<HTMLElement>('[data-port-call-id]'))
    .find(element => element.dataset.portCallId === props.selectedPortCallId)
  if (!row) return
  const bounds = wrap.getBoundingClientRect()
  const selected = row.getBoundingClientRect()
  const top = bounds.top + (wrap.querySelector('thead')?.offsetHeight ?? 0)
  if (selected.bottom > bounds.bottom) wrap.scrollTop += selected.bottom - bounds.bottom
  else if (selected.top < top) wrap.scrollTop += selected.top - top
}, { flush: 'post' })

function timeFieldValue(pc: VoyagePortCall, field: TimeField): string | null | undefined {
  return pc[field]
}

function isTimeFieldUpdated(pc: VoyagePortCall, field: TimeField): boolean {
  return (pc.timeFieldsUpdated ?? []).includes(field)
}

function shouldHighlightTimeField(pc: VoyagePortCall, field: TimeField): boolean {
  return isTimeFieldUpdated(pc, field) && !!timeFieldValue(pc, field)
}

function displayTime(value: string | null | undefined): string {
  return formatPortCallTime(value, true)
}

function previousTimeText(pc: VoyagePortCall, field: TimeField): string | null {
  if (!shouldHighlightTimeField(pc, field)) return null
  let prev: string | null | undefined
  if (field === 'ata') {
    prev = pc.timePreviousValues?.ata ?? pc.eta
  } else if (field === 'atd') {
    prev = pc.timePreviousValues?.atd ?? pc.etd
  } else {
    prev = pc.timePreviousValues?.[field]
  }
  if (!prev) return null
  return displayTime(prev)
}

function statusLabel(pc: VoyagePortCall): string {
  if (pc.status && STATUS_ZH[pc.status]) return STATUS_ZH[pc.status]!
  return pc.statusLabel || '—'
}

function statusClass(status?: MaritimeStatus): string {
  const base = 'voyage-status'
  switch (status) {
    case 'arriving_soon':
    case 'departing_soon':
      return `${base} voyage-status--warning`
    case 'arrived':
    case 'departed':
      return `${base} voyage-status--success`
    case 'planned':
      return `${base} voyage-status--planned`
    default:
      return `${base} voyage-status--muted`
  }
}

function isPortCompleted(pc: VoyagePortCall): boolean {
  return pc.status === 'departed' || pc.status === 'arrived' || !!pc.atd || !!pc.ata
}

function portPrimaryName(pc: VoyagePortCall): string {
  const en = (pc.portNameEn || '').trim()
  const cn = (pc.portCnname || '').trim()
  return en || cn || (pc.portName || '').trim() || '—'
}

async function toggleSubscribe(pc: VoyagePortCall) {
  const id = pc.id
  if (!id) {
    message.warning('请先保存航次后再订阅')
    return
  }
  togglingId.value = id
  try {
    if (pc.subscribed) {
      await unsubscribePortCall(id)
      message.success('已取消订阅')
    } else {
      await subscribePortCall(id)
      message.success('已订阅到港通知')
    }
    emit('refresh')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '操作失败')
  } finally {
    togglingId.value = null
  }
}

function openRelatedShipments() {
  router.push({
    path: '/shipments',
    query: { shipmentNo: props.vesselVoyage },
  })
}
</script>

<template>
  <article class="voyage-timeline panel">
    <div ref="tableWrap" class="voyage-timeline__table-wrap scrollbar-visible">
      <table class="voyage-timeline__table">
        <thead>
          <tr>
            <th>挂靠港 <span class="port-count">{{ totalPorts }}</span></th>
            <th>ETA <span class="voyage-timeline__th-sub">预计到港</span></th>
            <th>ATA <span class="voyage-timeline__th-sub">实际到港</span></th>
            <th>ETD <span class="voyage-timeline__th-sub">预计离港</span></th>
            <th>ATD <span class="voyage-timeline__th-sub">实际离港</span></th>
            <th>状态</th>
            <th class="voyage-timeline__th-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="pc in filteredPortCalls"
            :key="pc.id || `${pc.sequence}-${pc.portName}`"
            class="voyage-timeline__row"
            :class="{ 'voyage-timeline__row--selected': pc.id && pc.id === selectedPortCallId }"
            :data-port-call-id="pc.id"
          >
            <td class="voyage-timeline__port">
              <div class="voyage-timeline__port-inner">
                <span class="port-index" :class="{ done: isPortCompleted(pc) }">{{ pc.sequence }}</span>
                <span class="port-name" :title="formatPortDisplay(pc)">{{ portPrimaryName(pc) }}</span>
                <span v-if="pc.portCode" class="port-code">{{ pc.portCode }}</span>
              </div>
            </td>
            <td>
              <div
                class="voyage-time"
                :class="{ 'voyage-time--updated': shouldHighlightTimeField(pc, 'eta') }"
              >
                <span class="voyage-time__current">{{ displayTime(pc.eta) }}</span>
                <span v-if="previousTimeText(pc, 'eta')" class="voyage-time__prev">
                  {{ previousTimeText(pc, 'eta') }}
                </span>
              </div>
            </td>
            <td>
              <div
                class="voyage-time"
                :class="{ 'voyage-time--updated': shouldHighlightTimeField(pc, 'ata') }"
              >
                <span class="voyage-time__current">{{ displayTime(pc.ata) }}</span>
                <span v-if="previousTimeText(pc, 'ata')" class="voyage-time__prev">
                  {{ previousTimeText(pc, 'ata') }}
                </span>
              </div>
            </td>
            <td>
              <div
                class="voyage-time"
                :class="{ 'voyage-time--updated': shouldHighlightTimeField(pc, 'etd') }"
              >
                <span class="voyage-time__current">{{ displayTime(pc.etd) }}</span>
                <span v-if="previousTimeText(pc, 'etd')" class="voyage-time__prev">
                  {{ previousTimeText(pc, 'etd') }}
                </span>
              </div>
            </td>
            <td>
              <div
                class="voyage-time"
                :class="{ 'voyage-time--updated': shouldHighlightTimeField(pc, 'atd') }"
              >
                <span class="voyage-time__current">{{ displayTime(pc.atd) }}</span>
                <span v-if="previousTimeText(pc, 'atd')" class="voyage-time__prev">
                  {{ previousTimeText(pc, 'atd') }}
                </span>
              </div>
            </td>
            <td>
              <span v-if="pc.status || pc.statusLabel" :class="statusClass(pc.status)">
                {{ statusLabel(pc) }}
              </span>
              <span v-else class="voyage-time__current text-[var(--color-muted)]">—</span>
            </td>
            <td>
              <div class="voyage-timeline__actions">
                <TableActionIcon
                  kind="subscribe"
                  :title="pc.subscribed ? '已订阅，点击取消' : '订阅到港通知'"
                  :active="!!pc.subscribed"
                  :loading="togglingId === pc.id"
                  @click="toggleSubscribe(pc)"
                />
                <button
                  v-if="pc.id"
                  type="button"
                  class="voyage-timeline__link-btn"
                  title="查看该挂靠的提单／柜"
                  :aria-label="`查看 ${portPrimaryName(pc)} 挂靠的提单和柜`"
                  :aria-pressed="pc.id === selectedPortCallId"
                  @click="emit('select-bills', pc.id)"
                >
                  <Layers class="voyage-timeline__link-icon" :stroke-width="ICON_STROKE" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  class="voyage-timeline__link-btn"
                  title="查看关联运单"
                  @click="openRelatedShipments"
                >
                  <SquareArrowOutUpRight
                    class="voyage-timeline__link-icon"
                    :stroke-width="ICON_STROKE"
                    aria-hidden="true"
                  />
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="!filteredPortCalls.length">
            <td colspan="7" class="voyage-timeline__empty">
              {{ portCalls.length ? '无匹配挂靠港' : '暂无挂靠港口，请编辑航次或从船公司同步船期' }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

  </article>
</template>

<style scoped>
.voyage-timeline {
  flex: none;
  padding: 0;
  overflow: hidden;
}
.port-count {
  margin-left: .25rem;
  color: var(--color-accent-text);
  font-variant-numeric: tabular-nums;
}
.voyage-timeline__table-wrap {
  max-height: clamp(13rem, 48vh, 34rem);
  overflow: auto;
  scrollbar-gutter: stable;
}

.voyage-timeline__table {
  width: 100%;
  min-width: 52rem;
  border-collapse: collapse;
  font-size: 0.8125rem;
}

.voyage-timeline__table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: .5rem .75rem;
  text-align: left;
  font-size: .75rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--color-muted);
  background: var(--color-panel);
  border-bottom: 1px solid var(--color-list-divider);
  box-shadow: 0 1px 0 var(--color-list-divider);
  white-space: nowrap;
}

.voyage-timeline__th-sub {
  font-weight: 500;
  letter-spacing: 0;
  opacity: 0.85;
}

.voyage-timeline__table thead .voyage-timeline__th-actions {
  text-align: right;
}

.voyage-timeline__row {
  border-bottom: 1px solid var(--color-list-divider);
}

.voyage-timeline__row:not(.voyage-timeline__row--selected):hover {
  background: var(--color-btn-ghost-bg);
}
.voyage-timeline__row--selected {
  background: color-mix(in srgb, var(--color-accent-text) 10%, var(--color-panel));
}

.voyage-timeline__row:last-child {
  border-bottom: none;
}

.voyage-timeline__table tbody td {
  padding: .375rem .75rem;
  vertical-align: middle;
  color: var(--color-fg);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.voyage-timeline__port { position: relative; }
.voyage-timeline__port-inner {
  display: flex;
  align-items: center;
  gap: .55rem;
}
.voyage-timeline__port::before {
  content: '';
  position: absolute;
  top: 0;
  bottom: -1px;
  left: 1.4375rem;
  width: 1px;
  background: var(--color-list-divider);
}
tr:first-child .voyage-timeline__port::before { top: 50%; }
tr:last-child .voyage-timeline__port::before { bottom: 50%; }
.port-index {
  position: relative;
  display: grid;
  place-items: center;
  width: 1.375rem;
  height: 1.375rem;
  border-radius: 50%;
  border: 1px solid var(--color-border);
  background: var(--color-panel);
  color: var(--color-fg-secondary);
  font-size: .6875rem;
}
.port-index.done {
  color: var(--color-accent-text);
  border-color: transparent;
  background: color-mix(in srgb, var(--color-accent-text) 12%, var(--color-panel));
  font-weight: 600;
}
.port-name {
  max-width: clamp(10rem, 20vw, 24rem);
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 600;
}
.port-code { color: var(--color-muted); font-size: .6875rem; }
.voyage-status { white-space: nowrap; }

.voyage-time {
  white-space: pre-line;
  font-variant-numeric: tabular-nums;
  line-height: 1.35;
}

.voyage-time__current {
  display: block;
  color: var(--color-fg);
}

.voyage-time--updated .voyage-time__current {
  display: inline-block;
  border-radius: 0.375rem;
  background: rgb(251 146 60 / 0.14);
  padding: 0.125rem 0.375rem;
  font-weight: 600;
  color: rgb(194 65 12);
}

.voyage-time__prev {
  display: block;
  margin-top: 0.125rem;
  font-size: .75rem;
  color: rgb(234 88 12 / 0.85);
  text-decoration: line-through;
}

.voyage-time:not(.voyage-time--updated) .voyage-time__current:only-child {
  color: var(--color-fg-secondary);
}

.voyage-status {
  display: inline-flex;
  border-radius: 9999px;
  padding: 0.125rem 0.5rem;
  font-size: 0.6875rem;
  font-weight: 600;
}

.voyage-status--success {
  background: rgb(16 185 129 / 0.12);
  color: rgb(21 128 61);
}

.voyage-status--planned {
  background: rgb(59 130 246 / 0.12);
  color: rgb(29 78 216);
}

.voyage-status--warning {
  background: rgb(251 146 60 / 0.14);
  color: rgb(194 65 12);
}

.voyage-status--muted {
  background: var(--color-btn-ghost-bg);
  color: var(--color-fg-secondary);
}

.voyage-timeline__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.25rem;
}

.voyage-timeline__link-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.75rem;
  height: 1.75rem;
  border: none;
  border-radius: 0.375rem;
  background: transparent;
  color: var(--color-muted);
  cursor: pointer;
  transition:
    background-color 0.15s ease,
    color 0.15s ease;
}

.voyage-timeline__link-btn:hover {
  background: var(--color-btn-ghost-hover);
  color: var(--color-accent-text);
}

.voyage-timeline__link-icon {
  width: 1.125rem;
  height: 1.125rem;
}

.voyage-timeline :deep(.table-action-icon--subscribe-active) {
  color: var(--color-accent-text);
}

.voyage-timeline :deep(.table-action-icon--subscribe-active:hover:not(:disabled)) {
  background: rgb(70 72 212 / 0.1);
  color: var(--color-accent-text);
}

.voyage-timeline__empty {
  padding: 2.5rem 1rem;
  text-align: center;
  color: var(--color-muted);
}

[data-theme='dark'] .voyage-status--success {
  color: rgb(110 231 183);
}

[data-theme='dark'] .voyage-status--planned {
  color: rgb(147 197 253);
}

[data-theme='dark'] .voyage-time--updated .voyage-time__current {
  color: rgb(253 186 116);
}
</style>
