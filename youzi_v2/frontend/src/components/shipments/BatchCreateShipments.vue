<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NButton, NInput, NTag } from 'naive-ui'
import { api } from '@/api/client'
import { batchCreating, parseBatchNos } from '@/composables/batchCreateShipments'

const emit = defineEmits<{ close: []; submit: [nos: string[], existing: Set<string>] }>()
const text = ref('')
const parsed = computed(() => parseBatchNos(text.value))
const existing = ref(new Set<string>())
const checking = ref(false)
const error = ref('')
const retry = ref(0)
const count = computed(() => parsed.value.nos.length - existing.value.size)
watch([parsed, retry], ([{ nos, invalid }], _, cleanup) => {
  existing.value = new Set()
  checking.value = false
  error.value = nos.length > 200 ? '每次最多 200 票，请分批粘贴' : invalid.length ? '请修正标红的运单号' : ''
  if (!nos.length || error.value) return
  checking.value = true
  const controller = new AbortController()
  const timer = setTimeout(async () => {
    try {
      const found = await api<string[]>('/api/v1/shipments/batch-create-preview', {
        method: 'POST', body: { shipmentNos: nos }, signal: controller.signal, retry: 0,
      })
      if (!controller.signal.aborted) existing.value = new Set(found)
    } catch {
      if (!controller.signal.aborted) error.value = '本地单号核对失败'
    } finally {
      if (!controller.signal.aborted) checking.value = false
    }
  }, 300)
  cleanup(() => { clearTimeout(timer); controller.abort() })
})
</script>

<template>
  <div class="space-y-3 text-sm">
    <p>每次最多 200 票，支持换行、空格或逗号分隔。已存在的运单将跳过，DPS 未查到的单号不会创建。</p>
    <NInput v-model:value="text" type="textarea" :rows="5" placeholder="粘贴运单号，每行一票或从 Excel 直接复制" />
    <div class="flex flex-wrap items-center gap-3">
      <strong>解析 {{ parsed.nos.length }} 票</strong>
      <span>已去重 {{ parsed.duplicates }} 条</span>
      <span v-if="checking">正在核对本地运单…</span>
      <template v-else-if="error">
        <span class="text-red-500">{{ error }}</span>
        <NButton v-if="!parsed.invalid.length && parsed.nos.length <= 200" text type="primary" @click="retry++">重试</NButton>
      </template>
      <template v-else><span>已存在 {{ existing.size }} 票</span><strong>待新增 {{ count }} 票</strong></template>
    </div>
    <div v-if="parsed.nos.length <= 200 && parsed.nos.length" class="flex max-h-[23vh] flex-wrap gap-2 overflow-y-auto">
      <NTag v-for="no in parsed.nos" :key="no" size="small"
        :type="parsed.invalid.includes(no) ? 'error' : checking || error || existing.has(no) ? 'default' : 'info'">
        {{ no }}{{ existing.has(no) ? ' · 已存在' : '' }}
      </NTag>
    </div>
    <div class="flex items-center justify-end gap-3 pt-2">
      <NButton @click="emit('close')">取消</NButton>
      <NButton type="primary" :disabled="!!error || checking || !count || batchCreating" @click="emit('submit', parsed.nos, existing)">
        {{ batchCreating ? '已有批次运行中' : '批量新增并同步' }}
      </NButton>
    </div>
  </div>
</template>
