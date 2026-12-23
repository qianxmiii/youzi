<script setup lang="ts">
import type { FunctionalComponent } from 'vue'
import { computed } from 'vue'
import {
  Anchor,
  BarChart3,
  BookOpen,
  Calculator,
  CalendarClock,
  CircleDollarSign,
  ClipboardCheck,
  Clock,
  createLucideIcon,
  Download,
  FileText,
  Globe,
  Layers,
  LayoutGrid,
  Library,
  MapPin,
  Package,
  PiggyBank,
  Settings,
  Ship,
  Star,
  Truck,
  TriangleAlert,
  Users,
  Workflow,
  Wrench,
} from 'lucide-vue-next'
import type { LucideProps } from 'lucide-vue-next'
import { ICON_STROKE_NAV } from '@/constants/icons'

const props = defineProps<{ name: string }>()

const SquareKanbanPlus = createLucideIcon('square-kanban-plus', [
  ['rect', { x: '3', y: '3', width: '18', height: '18', rx: '2' }],
  ['path', { d: 'M8 7v9M12 7v4M16 7v2' }],
  ['path', { d: 'M13 15h6m-3-3v6' }],
])

const ICONS: Record<string, FunctionalComponent<LucideProps>> = {
  'group-workbench': LayoutGrid,
  'group-quote': CircleDollarSign,
  'group-library': Library,
  'group-shipment': Package,
  'group-customer': Users,
  'group-data': BarChart3,
  'group-approval': ClipboardCheck,
  'group-tools': Wrench,
  'group-system': Settings,
  grid: LayoutGrid,
  box: Package,
  quote: FileText,
  layers: Layers,
  'square-kanban-plus': SquareKanbanPlus,
  calc: Calculator,
  book: BookOpen,
  pin: MapPin,
  truck: Truck,
  alert: TriangleAlert,
  ship: Ship,
  anchor: Anchor,
  chart: BarChart3,
  'piggy-bank': PiggyBank,
  users: Users,
  approval: ClipboardCheck,
  clock: Clock,
  'calendar-clock': CalendarClock,
  globe: Globe,
  settings: Settings,
  star: Star,
  wallet: CircleDollarSign,
  download: Download,
  wrench: Wrench,
  workflow: Workflow,
}

const Icon = computed(() => ICONS[props.name] ?? Star)

const NAV_ICON_SIZE = 18
</script>

<template>
  <component
    :is="Icon"
    class="shrink-0 opacity-90"
    :size="NAV_ICON_SIZE"
    :stroke-width="ICON_STROKE_NAV"
    aria-hidden="true"
  />
</template>
