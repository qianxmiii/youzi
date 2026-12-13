<script setup lang="ts">
import { onMounted } from 'vue'
import { NConfigProvider } from 'naive-ui'
import { density, densityTheme } from '@/composables/useDisplayDensity'
import AppHeader from '@/components/AppHeader.vue'
import AppPageTabs from '@/components/AppPageTabs.vue'
import AppSidebar from '@/components/AppSidebar.vue'
import { useModuleSettings } from '@/composables/useModuleSettings'

const { refreshModules } = useModuleSettings()
onMounted(() => void refreshModules().catch(() => {}))
</script>

<template>
  <div class="flex h-screen overflow-hidden bg-[var(--color-surface)]">
    <AppSidebar />
    <div class="flex min-w-0 flex-1 flex-col">
      <AppHeader />
      <AppPageTabs />
      <main class="desktop-workspace flex min-h-0 flex-1 flex-col overflow-hidden"
        :style="{ padding: density.page + 'px', '--filter-gap': density.gap + 'px' }">
        <NConfigProvider abstract :theme-overrides="densityTheme">
        <RouterView v-slot="{ Component, route }">
          <KeepAlive :max="15">
            <component :is="Component" :key="route.name === 'shipment-exceptions' || route.name === 'admin' ? route.path : route.fullPath" class="flex min-h-0 min-w-0 flex-1 flex-col" />
          </KeepAlive>
        </RouterView>
        </NConfigProvider>
      </main>
    </div>
  </div>
</template>

<style>
.desktop-workspace :is(.shipments-filter-search-row, .shipments-filter-row,
  .shipments-filters-bar > div, .sla-exceptions-filters__row, .tracking-approval-filters,
  .payment-reminders-filters__row, .quote-followup-filters__row,
  .vessel-schedules-filter__fields, .workspace-filter-row) {
  gap: var(--filter-gap);
}
</style>
