<script setup lang="ts">
import { computed } from 'vue'
import { Boxes, Container, Ship, Truck, Warehouse } from 'lucide-vue-next'
import { BILL_MILESTONES, type BillMilestoneKey, type BillShipmentMilestones } from '@/constants/billMilestones'
import { routeStatusLabelZh } from '@/constants/shipmentRouteStatus'
import { formatDateYmd } from '@/utils/formatDateTime'

const props = defineProps<{ shipmentNo: string; milestones?: BillShipmentMilestones }>()
const segmentIcons: Partial<Record<BillMilestoneKey, { icon: typeof Ship; end: BillMilestoneKey }>> = {
  warehouseIn: { icon: Boxes, end: 'warehouseOut' },
  warehouseOut: { icon: Container, end: 'departed' },
  departed: { icon: Ship, end: 'arrived' },
  arrived: { icon: Container, end: 'pickedUp' },
  pickedUp: { icon: Warehouse, end: 'deliveryArranged' },
  deliveryArranged: { icon: Truck, end: 'signed' },
}

function calendarDaysBetween(from: string | null, to: string | null | undefined): number | null {
  if (!from || !to) return null
  // Date-only values use UTC, so crossing a daylight-saving boundary still counts calendar days.
  const days = (Date.parse(to) - Date.parse(from)) / 86_400_000
  return Number.isInteger(days) && days >= 0 ? Math.max(1, days) : null
}

const nodes = computed(() => {
  const lastRecorded = BILL_MILESTONES.reduce((last, { key }, index) => props.milestones?.[key] ? index : last, -1)
  const dates = BILL_MILESTONES.map(({ key }) => {
    const time = props.milestones?.[key]?.time
    return time ? formatDateYmd(time) : null
  })
  return BILL_MILESTONES.map((node, index) => {
    const event = props.milestones?.[node.key]
    const date = dates[index]
    const caption = date && date !== '—' ? date.slice(5) : event ? '日期缺失' : index < lastRecorded ? '缺记录' : '待更新'
    const title = ('title' in node ? node.title : node.label)
    const segment = segmentIcons[node.key]
    const segmentCompleted = Boolean(segment && props.milestones?.[segment.end])
    const segmentActive = Boolean(event) || segmentCompleted
    return {
      ...node,
      completed: Boolean(event),
      missing: !event && index < lastRecorded,
      inProgress: index === lastRecorded && index < BILL_MILESTONES.length - 1,
      caption,
      daysToNext: calendarDaysBetween(date, dates[index + 1]),
      tooltip: event ? [routeStatusLabelZh(event.status) || title, event.time || caption].join(' · ') : `${title} · ${caption}`,
      segment: segment && {
        icon: segment.icon,
        span: BILL_MILESTONES.findIndex(item => item.key === segment.end) - index,
        position: node.key === 'departed' && segmentCompleted ? '100%' : '50%',
        active: segmentActive,
        animate: node.key === 'departed' && segmentActive,
      },
    }
  })
})
const hasSegmentLabels = computed(() => nodes.value.some(node => node.inProgress || node.daysToNext !== null))
</script>

<template>
  <div class="overflow-x-auto rounded-md border border-[var(--color-border)] px-2 pb-2" tabindex="0" :aria-label="`${shipmentNo} 运单时间轴`">
    <ol class="flex min-w-[540px] pt-10 text-center text-xs" :class="{ 'has-segment-labels': hasSegmentLabels }" :aria-label="`${shipmentNo} 运单节点`">
      <li
        v-for="(node, index) in nodes"
        :key="node.key"
        class="milestone relative min-w-0 flex-1"
        :class="{
          'milestone--complete': node.completed,
          'milestone--missing': node.missing,
          'milestone--joined': node.completed && nodes[index + 1]?.completed,
          'milestone--in-progress': node.inProgress,
        }"
        :title="node.tooltip"
      >
        <span
          v-if="node.segment"
          class="segment"
          :class="{ 'segment--active': node.segment.active, 'segment--sea': node.segment.animate }"
          :style="{ '--segment-width': `${node.segment.span * 100}%`, '--icon-position': node.segment.position }"
          aria-hidden="true"
        >
          <component :is="node.segment.icon" class="segment-icon" :size="18" />
        </span>
        <span class="milestone-dot mx-auto mb-1.5 block rounded-full" aria-hidden="true" />
        <span
          v-if="node.inProgress"
          class="milestone-segment-label rounded bg-[var(--tag-sky-bg)] px-1.5 font-semibold whitespace-nowrap text-[var(--tag-sky-fg)]"
          :title="`${node.label} → ${nodes[index + 1]?.label} · 进行中`"
        >进行中</span>
        <span
          v-else-if="node.daysToNext !== null"
          class="milestone-segment-label whitespace-nowrap text-secondary tabular-nums"
          :title="`${node.label} → ${nodes[index + 1]?.label} · ${node.daysToNext} 天`"
        >{{ node.daysToNext }} 天</span>
        <span class="block whitespace-nowrap font-medium">{{ node.label }}</span>
        <span class="block whitespace-nowrap text-secondary tabular-nums">{{ node.caption }}</span>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.milestone {
  --node-color: var(--color-border);
}

.milestone:not(:last-child)::before {
  position: absolute;
  top: 4px;
  left: 50%;
  width: 100%;
  border-top: 2px solid var(--color-border);
  content: '';
}

.milestone--complete {
  --node-color: var(--tag-teal-fg);
}

.milestone.milestone--joined::before {
  border-color: var(--node-color);
}

.milestone.milestone--in-progress::before {
  border-top: 2px dashed var(--tag-sky-fg);
}

.milestone-dot {
  position: relative;
  width: 10px;
  height: 10px;
  background: var(--node-color);
}

.milestone--missing .milestone-dot {
  background: #94a3b8;
}

.milestone:not(.milestone--complete, .milestone--missing) .milestone-dot {
  border: 2px solid #abb5c3;
  background: var(--color-elevated);
}

.milestone--in-progress .milestone-dot {
  background: var(--tag-sky-fg);
  box-shadow: 0 0 0 3px var(--tag-sky-bg);
}

.has-segment-labels .milestone-dot {
  margin-bottom: 20px;
}

.milestone-segment-label {
  position: absolute;
  top: 11px;
  left: 100%;
  font-size: 11px;
  line-height: 16px;
  transform: translateX(-50%);
}

.segment {
  position: absolute;
  top: -28px;
  left: 50%;
  width: var(--segment-width);
  height: 22px;
  color: var(--color-muted);
  pointer-events: none;
}

.segment--active {
  color: var(--tag-teal-fg);
}

.segment--sea {
  color: var(--tag-sky-fg);
}

.segment-icon {
  position: absolute;
  top: 0;
  left: var(--icon-position);
  transform: translateX(-50%);
}

.segment--sea .segment-icon {
  animation: sea-ship-in 550ms ease-out;
  transition: left 550ms ease-out;
}

@keyframes sea-ship-in {
  from { left: 0; }
}

@media (prefers-reduced-motion: reduce) {
  .segment--sea .segment-icon {
    animation: none;
    transition: none;
  }
}
</style>
