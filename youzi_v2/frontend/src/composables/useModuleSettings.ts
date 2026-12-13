import { ref } from 'vue'
import { api } from '@/api/client'

export const ORDER_FLOW_MODULE = 'order-flow'

interface ModuleSetting {
  id: string
  name: string
  enabled: boolean
}

const modules = ref<ModuleSetting[] | null>(null)
let pending: Promise<void> | null = null

function isModuleEnabled(id: string) {
  return modules.value?.some((module) => module.id === id && module.enabled) ?? false
}

async function refreshModules() {
  if (!pending) {
    pending = api<{ items: ModuleSetting[] }>('/api/v1/settings/modules')
      .then(({ items }) => { modules.value = items })
      .finally(() => { pending = null })
  }
  await pending
}

async function updateModule(id: string, enabled: boolean) {
  if (pending) await pending
  const saved = await api<ModuleSetting>(`/api/v1/settings/modules/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: { enabled },
  })
  modules.value = [...(modules.value ?? []).filter((module) => module.id !== id), saved]
}

export function useModuleSettings() {
  return { modules, isModuleEnabled, refreshModules, updateModule }
}
