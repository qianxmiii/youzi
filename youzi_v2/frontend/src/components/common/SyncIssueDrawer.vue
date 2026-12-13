<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NButton, NDrawer, NDrawerContent, NSpin, useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import CarrierVisibilityToggle from './CarrierVisibilityToggle.vue'
import { groupSyncIssues, issueKinds } from '@/utils/syncIssues'

type Source = { label: string; carrier: boolean; errors: string[]; count: number; jobId?: string }
const router = useRouter()
const message = useMessage()
const source = ref<Source>()
const show = ref(false)
const loading = ref(false)
const failed = ref(false)
const selected = ref('全部')
let revision = 0
const masked = computed(() => source.value?.carrier && !carrierVisible.value)
const groups = computed(() => groupSyncIssues(source.value?.errors ?? []))
const visible = computed(() => groups.value.filter(rows => selected.value === '全部' || rows[0].kind === selected.value))
const numbers = computed(() => [...new Set(visible.value.flat().map(row => row.shipment).filter(Boolean))])
const tabs = computed(() => ['全部', ...issueKinds].map(label => ({
  label, count: groups.value.reduce((sum, rows) => sum + (label === '全部' || rows[0].kind === label ? rows.length : 0), 0),
})).filter(tab => tab.count))

async function open(input: Source) {
  const current = ++revision
  source.value = input
  selected.value = '全部'
  show.value = true
  failed.value = false
  loading.value = false
  if (!input.jobId || input.count <= input.errors.length) return
  loading.value = true
  try {
    const data = await api<{ errors: string[]; errorCount: number }>(
      '/api/v1/scheduled-tasks/jobs/' + encodeURIComponent(input.jobId) + '/errors')
    if (current === revision && data.errors.length >= input.errors.length) {
      source.value = { ...input, errors: data.errors, count: data.errorCount }
    }
  } catch {
    if (current === revision) failed.value = true
  } finally {
    if (current === revision) loading.value = false
  }
}
defineExpose({ open })

async function copyNumbers() {
  const values = numbers.value
  try {
    await navigator.clipboard.writeText(values.join('\n'))
    message.success(`已复制 ${values.length} 个运单号`)
  } catch {
    message.error('复制失败，请检查剪贴板权限')
  }
}
function configure(table: string) {
  show.value = false
  void router.push({ path: '/admin', query: { table } })
}
</script>

<template>
  <NDrawer v-model:show="show" width="min(580px, 100vw)">
    <NDrawerContent v-if="source" closable>
      <template #header>
        <div class="flex items-center gap-2">
          {{ source.label }} · {{ source.count }} 条异常
          <CarrierVisibilityToggle v-if="source.carrier" />
        </div>
      </template>
      <NSpin :show="loading">
        <div v-if="masked" class="text-sm text-[var(--color-muted)]">承运商信息已隐藏</div>
        <div v-else class="space-y-3">
          <div v-if="failed" class="flex items-center gap-2 text-sm">明细加载失败
            <NButton size="tiny" @click="open(source)">重试</NButton>
          </div>
          <p v-if="!loading && source.count > source.errors.length" class="text-xs text-[var(--color-muted)]">
            仅可查看 {{ source.errors.length }} 条明细，复制范围限于当前可见明细。
          </p>
          <div class="flex flex-wrap gap-1">
            <NButton v-for="tab in tabs" :key="tab.label" size="small" :secondary="selected === tab.label"
              :quaternary="selected !== tab.label" :type="selected === tab.label ? 'primary' : 'default'"
              @click="selected = tab.label">{{ tab.label }} {{ tab.count }}</NButton>
          </div>
          <details v-for="rows in visible" :key="rows[0].title + rows[0].reason"
            class="rounded-lg border border-[var(--color-border)] p-3 text-sm">
            <summary class="cursor-pointer font-medium">{{ rows[0].title }} · {{ rows.length }} 条</summary>
            <p v-if="rows[0].title === '其他错误'" class="mt-2 break-all text-xs text-[var(--color-muted)]">{{ rows[0].reason }}</p>
            <div v-if="rows[0].table" class="mt-2 flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs text-[var(--color-muted)]">{{ rows[0].table === 'carrier_codes' ? '核对承运商编码与轨迹接口配置' : '核对渠道编码' }}</span>
              <NButton size="tiny" secondary type="primary" @click="configure(rows[0].table)">去码表</NButton>
            </div>
            <div v-for="(row, i) in rows" :key="i" class="mt-2 border-t border-[var(--color-border)] pt-2">
              <span v-if="row.shipment" class="font-mono font-medium">{{ row.shipment }}</span>
              <details v-if="row.title !== '其他错误'" class="mt-1 text-xs text-[var(--color-muted)]">
                <summary class="cursor-pointer">错误详情</summary>
                <p class="mt-1 whitespace-pre-wrap break-all">{{ row.reason }}</p>
              </details>
            </div>
          </details>
        </div>
      </NSpin>
      <template #footer>
        <NButton v-if="!masked" type="primary" size="small" :disabled="loading || !numbers.length" @click="copyNumbers">
          复制运单号（{{ numbers.length }}）
        </NButton>
      </template>
    </NDrawerContent>
  </NDrawer>
</template>
