<script setup lang="ts">
import { onActivated, ref } from 'vue'
import { NAlert, NButton, NSpin, NSwitch, useMessage } from 'naive-ui'
import { useRoute } from 'vue-router'
import { ORDER_FLOW_MODULE, useModuleSettings } from '@/composables/useModuleSettings'
import { apiErrorMessage } from '@/utils/apiError'

const route = useRoute()
const message = useMessage()
const { modules, refreshModules, updateModule } = useModuleSettings()
const loading = ref(false)
const failed = ref(false)
const saving = ref<string | null>(null)

async function load() {
  loading.value = true
  failed.value = false
  try {
    await refreshModules()
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function changeModule(id: string, name: string, enabled: boolean) {
  if (saving.value) return
  saving.value = id
  try {
    await updateModule(id, enabled)
    message.success(`${name}已${enabled ? '启用' : '停用'}`)
  } catch (error) {
    message.error(apiErrorMessage(error, '保存模块状态失败'))
  } finally {
    saving.value = null
  }
}

onActivated(() => void load())
</script>

<template>
  <section class="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
    <h1 class="page-h2">模块管理</h1>
    <NAlert v-if="route.query.module === ORDER_FLOW_MODULE && modules?.some(module => module.id === ORDER_FLOW_MODULE && !module.enabled)" type="info">
      订单流转模块已停用，可在这里重新启用。
    </NAlert>
    <NAlert v-if="failed" type="error">
      无法加载模块状态。
      <NButton size="tiny" text @click="load">重试</NButton>
    </NAlert>
    <NSpin :show="loading">
      <ul v-if="modules" class="panel max-w-2xl divide-y divide-[var(--color-border)]">
        <li v-for="module in modules" :key="module.id" class="flex items-center justify-between gap-3 px-4 py-3">
          <span class="font-medium">{{ module.name }}</span>
          <div class="flex items-center gap-2 text-sm text-[var(--color-muted)]">
            <span class="flex items-center gap-1.5">
              <span class="size-1.5 rounded-full" :class="module.enabled ? 'bg-emerald-500' : 'bg-zinc-400'"></span>
              {{ module.enabled ? '已启用' : '已停用' }}
            </span>
            <NSwitch
              :value="module.enabled"
              :disabled="loading || failed || saving !== null"
              :loading="saving === module.id"
              :aria-label="`启用${module.name}`"
              @update:value="enabled => changeModule(module.id, module.name, enabled)"
            />
          </div>
        </li>
      </ul>
    </NSpin>
  </section>
</template>
