<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown } from 'lucide-vue-next'
import { NButton, NSpin } from 'naive-ui'
import { getBillOfLading, type BillDetail, type BillOfLading } from '@/api/billsOfLading'
import BillShipmentTimeline from '@/components/shipments/BillShipmentTimeline.vue'
import { BILL_MILESTONES } from '@/constants/billMilestones'
import { routeStatusLabelZh } from '@/constants/shipmentRouteStatus'
import { apiErrorMessage } from '@/utils/apiError'

const props = defineProps<{ bill: BillOfLading }>()
const emit = defineEmits<{ bind: []; detail: [] }>()
const detail = ref<BillDetail | null>(null)
const loading = ref(false)
const error = ref('')
const retry = ref(0)
const expandedShipmentId = ref<string | null>(null)
const binding = computed(() => props.bill.binding)
const counts = computed(() => {
  const shipments = detail.value?.containers.flatMap(container => container.shipments) ?? []
  return BILL_MILESTONES.map(({ key, label }) => ({
    key,
    label,
    completed: shipments.filter(shipment => shipment.milestones?.[key]).length,
    total: shipments.length,
  }))
})

function toggleShipment(id: string) {
  expandedShipmentId.value = expandedShipmentId.value === id ? null : id
}

watch([() => props.bill, retry], async ([bill], _, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  loading.value = true
  error.value = ''
  try {
    const result = await getBillOfLading(bill.billNo)
    if (current) detail.value = result
  } catch (cause) {
    if (current) error.value = apiErrorMessage(cause, '关联运单加载失败')
  } finally {
    if (current) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="bill-expansion">
    <div class="w-full min-w-0 space-y-3 py-2">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0">
          <h2 class="whitespace-normal break-all text-sm font-semibold">{{ bill.billNo }}</h2>
          <p v-if="binding?.vesselVoyage" class="text-xs text-secondary">{{ binding.vesselVoyage }}</p>
        </div>
        <div class="flex gap-2">
          <NButton v-if="!binding || binding.needsReview" size="small" secondary @click="emit('bind')">
            {{ binding ? '核对挂靠' : '绑定航次' }}
          </NButton>
          <NButton size="small" quaternary @click="emit('detail')">提单详情</NButton>
        </div>
      </div>

      <NSpin :show="loading">
        <p v-if="error" role="alert" class="text-sm">
          {{ error }} <NButton size="tiny" text @click="retry += 1">重试</NButton>
        </p>
        <template v-else-if="detail">
          <ul class="flex flex-wrap gap-1.5 pb-3 text-xs" aria-label="提单节点汇总">
            <li
              v-for="node in counts"
              :key="node.key"
              class="rounded px-2 py-1 tabular-nums"
              :class="node.total && node.completed === node.total
                ? 'bg-[var(--tag-teal-bg)] text-[var(--tag-teal-fg)]'
                : 'bg-[var(--tag-slate-bg)] text-secondary'"
            >
              {{ node.label }} <strong>{{ node.completed }}/{{ node.total }}</strong>
            </li>
          </ul>
          <div class="max-h-[28rem] overflow-auto">
            <table class="w-full text-left text-xs">
              <thead class="text-secondary">
                <tr>
                  <th scope="col" class="p-1.5">运单号</th>
                  <th scope="col" class="p-1.5">客户</th>
                  <th scope="col" class="p-1.5">柜号</th>
                  <th scope="col" class="p-1.5">明细状态</th>
                </tr>
              </thead>
              <tbody v-for="container in detail.containers" :key="container.containerNo ?? ''">
                <template v-for="shipment in container.shipments" :key="shipment.id">
                  <tr class="border-t border-[var(--color-border)]">
                    <td class="p-1.5">
                      <button
                        type="button"
                        class="inline-flex cursor-pointer items-center gap-1 whitespace-nowrap text-[var(--color-accent)] hover:underline"
                        :aria-expanded="expandedShipmentId === shipment.id"
                        @click="toggleShipment(shipment.id)"
                      >
                        <ChevronDown :size="14" :class="{ '-rotate-90': expandedShipmentId !== shipment.id }" aria-hidden="true" />
                        {{ shipment.shipmentNo }}
                      </button>
                    </td>
                    <td class="p-1.5">{{ shipment.customer || '—' }}</td>
                    <td class="p-1.5">{{ container.containerNo || (container.unassigned ? '柜号待核对' : '—') }}</td>
                    <td class="p-1.5">{{ routeStatusLabelZh(shipment.routeStatus) || '—' }}</td>
                  </tr>
                  <tr v-if="expandedShipmentId === shipment.id">
                    <td colspan="4" class="pb-2">
                      <BillShipmentTimeline :shipment-no="shipment.shipmentNo" :milestones="shipment.milestones" />
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
          </div>
        </template>
        <div v-else class="min-h-10" />
      </NSpin>
    </div>
  </div>
</template>

<style scoped>
.bill-expansion {
  animation: bill-expand 180ms ease-out;
}

@keyframes bill-expand {
  from { opacity: 0; transform: translateY(-4px); }
}

@media (prefers-reduced-motion: reduce) {
  .bill-expansion {
    animation: none;
  }
}
</style>
