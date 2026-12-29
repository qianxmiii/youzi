<script setup lang="ts">
import { displayCarrier } from '@/composables/useCarrierPrivacy'
import { Ship } from 'lucide-vue-next'
import { ICON_STROKE } from '@/constants/icons'
import { computed } from 'vue'
import type { VoyagePortCall } from '@/types/vesselSchedule'
import { formatPortCallTime } from '@/utils/vesselVoyageDisplay'
import { formatPortDisplay } from '@/utils/portDisplay'

const props = defineProps<{
  vesselName: string
  voyageNo: string
  shippingCompany: string | null
  portCalls: VoyagePortCall[]
}>()

const nextPort = computed(() => {
  const calls = [...props.portCalls].sort((a, b) => a.sequence - b.sequence)
  let last = -1
  calls.forEach((pc, index) => {
    if (pc.ata || pc.atd || pc.status === 'arrived' || pc.status === 'departed') last = index
  })
  return calls[last + 1]
})
</script>

<template>
  <section class="vessel-banner panel" aria-label="当前船舶">
    <div class="ship">
      <Ship :size="19" :stroke-width="ICON_STROKE" aria-hidden="true" />
      <strong :title="vesselName">{{ vesselName || '—' }}</strong>
      <span class="voyage" :title="voyageNo">{{ voyageNo || '—' }}</span>
    </div>
    <div><span>船公司</span><b :title="displayCarrier(shippingCompany)">{{ displayCarrier(shippingCompany) }}</b></div>
    <div>
      <span>下一港</span>
      <b :title="nextPort && formatPortDisplay(nextPort)">{{ nextPort ? formatPortDisplay(nextPort) : '—' }}</b>
    </div>
    <div><span>预计到港</span><b class="eta">{{ formatPortCallTime(nextPort?.eta) }}</b></div>
  </section>
</template>

<style scoped>
.vessel-banner {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, .85fr) minmax(0, 1.2fr) auto;
  align-items: center;
  gap: .5rem 1rem;
  padding: .65rem 1rem;
  flex: none;
  font-size: .8125rem;
  color: var(--color-muted);
}
.vessel-banner > div {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: .5rem;
  white-space: nowrap;
}
.vessel-banner b, strong, .voyage {
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--color-fg-emphasis);
  font-weight: 600;
}
.ship svg, .vessel-banner .eta, .vessel-banner .voyage { color: var(--color-accent-text); }
.ship svg { flex: none; }
strong { font-size: .9375rem; }
.voyage {
  background: color-mix(in srgb, var(--color-accent-text) 9%, transparent);
  border-radius: .375rem;
  padding: .125rem .45rem;
  font-size: .75rem;
  flex-shrink: 0;
  max-width: 44%;
}
@media (max-width: 1050px) {
  .vessel-banner { grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); }
}
@media (max-width: 600px) {
  .vessel-banner { grid-template-columns: minmax(0, 1fr); }
}
</style>
