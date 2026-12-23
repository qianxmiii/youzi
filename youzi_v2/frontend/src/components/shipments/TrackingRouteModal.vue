<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { NButton, NCheckbox, NDatePicker, NInput, NModal, NTag, useMessage } from 'naive-ui'
import { fillExpressNumber } from '@/api/shipments'
import { api } from '@/api/client'
import { startTask, finishTask } from '@/composables/useRunningTasks'

type Entry = { id: string; shipmentNo: string; number: string | null; text: string; draft: string; status: string; selected: boolean; result?: string; raw?: string; original?: string; localOnly?: boolean; saved?: boolean }
const props = defineProps<{ ids: string[]; fill?: boolean }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const rows = ref<Entry[]>([])
const loading = ref(false)
const running = ref(false)
const finished = ref(false)
const nodeTime = ref<string | null>(null)
const message = useMessage()
const selected = computed(() => rows.value.filter(r => r.selected && r.status === 'ready'))
const available = computed(() => rows.value.filter(r => r.status === 'ready'))
const conflicts = computed(() => rows.value.filter(r => r.status === 'conflict').length)
const failed = computed(() => rows.value.filter(r => r.status === 'failed'))
const progress = ref('')
const error = ref('')
function customerError(r: Entry) {
  if (r.localOnly || r.status !== 'ready' || r.draft === r.text) return ''
  if (!r.draft.trim()) return '请填写客户可见内容'
  const numbers = r.text.split('\n').map(line => line.trim().split(/\s+/).pop()!)
  const tokens: string[] = r.draft.toUpperCase().match(/[A-Z0-9-]+/g) ?? []
  if (numbers.some(n => !tokens.includes(n))) return '请保留完整转单号'
  if (tokens.some(n => n.length >= 8 && n.length <= 50 && !/^\d{4}-\d{1,2}-\d{1,2}$/.test(n) && /\d/.test(n) && !numbers.includes(n))) return '含其他疑似转单号'
  return ''
}
const invalidText = computed(() => selected.value.some(customerError))

async function preview(ids: string[]) {
  loading.value = true
  error.value = ''
  try {
    const data = await api<Entry[]>('/api/v1/shipment-routes/tracking-preview', { method: 'POST', body: { ids } })
    const previous = new Map(rows.value.map(row => [row.id, row]))
    rows.value = data.map(r => {
      const old = previous.get(r.id)
      return { ...r, draft: old?.text === r.text ? old.draft : r.text, selected: r.status === 'ready' }
    })
    finished.value = false
    progress.value = ''
  } catch (e) { error.value = e instanceof Error ? e.message : '预览失败' }
  finally { loading.value = false }
}
const input = ref('')
const mode = ref<'save' | 'publish'>('save')
onMounted(() => { if (!props.fill) void preview(props.ids) })
watch(input, (text, _, cleanup) => {
  if (!props.fill) return
  rows.value = []
  error.value = ''
  loading.value = !!text.trim()
  if (!loading.value) return
  let current = true
  const timer = setTimeout(async () => {
    try {
      const data = await api<Entry[]>('/api/v1/shipment-routes/express-fill-preview', {
        method: 'POST', body: { text },
      })
      if (current) rows.value = data.map(r => ({ ...r, draft: r.text, selected: r.status === 'ready' }))
    } catch (e) {
      if (current) error.value = e instanceof Error ? e.message : '解析失败'
    } finally { if (current) loading.value = false }
  }, 300)
  cleanup(() => { current = false; clearTimeout(timer) })
})

function resetInput() {
  input.value = ''
  progress.value = ''
  nodeTime.value = null
  finished.value = false
}

async function submit(publish = true) {
  if (running.value || finished.value || !selected.value.length || (publish && invalidText.value)) return
  const list = [...selected.value]
  running.value = true
  mode.value = publish ? 'publish' : 'save'
  const task = startTask(props.fill ? (publish ? '保存并补录转单号' : '批量填写转单号') : '补录转单号')
  let done = 0
  try {
    for (const r of list) {
      task.message = progress.value = '正在核对 ' + (done + 1) + ' / ' + list.length
      try {
        if (props.fill) {
          await fillExpressNumber(r.id, r.raw!, r.shipmentNo)
          r.saved = true
        }
        if (!publish || r.localOnly) {
          r.status = 'success'
          r.result = r.localOnly ? '已保存，仅本地 · ' + r.text : '已保存到本地'
        } else {
          const res = await api<{status: string; message: string}>('/api/v1/shipment-routes/tracking-publish', {
            method: 'POST', retry: 0, timeout: 180000,
            body: { id: r.id, shipmentNo: r.shipmentNo, text: r.draft.trim(), previewText: r.text, nodeTime: nodeTime.value },
          })
          r.status = res.status
          r.result = (r.saved ? '已保存 · ' : '') + res.message
        }
      } catch (e) {
        r.status = 'failed'
        r.result = (r.saved ? '已保存，路由待核对 · ' : '') + (e instanceof Error ? e.message : '请求失败，请核对远端')
      }
      task.progress = Math.round(++done * 100 / list.length)
    }
    const count = (status: string) => list.filter(r => r.status === status).length
    const saved = list.filter(r => r.saved).length
    const published = list.filter(r => r.status === 'success' && !r.localOnly).length
    const stats = props.fill ? ['本地保存 ' + saved] : []
    if (publish) stats.push('路由成功 ' + published, '路由跳过 ' + count('skipped'))
    stats.push('失败 ' + count('failed'), '待核对 ' + count('unknown'), '未提交 ' + (rows.value.length - list.length))
    task.message = progress.value = stats.join(' · ')
    task.rows = rows.value.map(r => ({ shipmentNo: r.shipmentNo, message: r.result || (r.status === 'ready' ? '未勾选' : r.text) }))
    task.details = task.rows.map(r => r.shipmentNo + '  ' + r.message).join('\n')
  } finally {
    finishTask(task, list.some(r => ['failed','unknown'].includes(r.status)))
    running.value = false
    finished.value = true
    emit('updated')
  }
}
async function copyIssues() {
  try {
    await navigator.clipboard.writeText(rows.value.filter(r => ['conflict','failed','unknown','invalid'].includes(r.status)).map(r => r.shipmentNo).join('\n'))
    message.success('已复制待处理单号')
  } catch { message.error('复制失败，请检查剪贴板权限') }
}
</script>

<template>
  <NModal show preset="card" :title="fill ? '批量填写转单号' : '补录转单号'" style="width:min(900px,95vw)" :mask-closable="false"
    @close="emit('close')" @update:show="v => !v && emit('close')">
    <div v-if="fill && !finished" class="mb-3">
      <p class="mb-2 text-xs">每行一票，支持等号、空格或 Excel 两列，最多 50 票。仅填写快递派渠道缺少的转单号。</p>
      <NInput v-model:value="input" type="textarea" :rows="4" :disabled="running"
        placeholder="运单号 = UPS 1ZXXXXXXXXXXXX&#10;运单号 转单号" />
    </div>
    <div class="flex flex-wrap items-center gap-3 mb-3">
      <NTag type="info" size="small">100 · 信息传递</NTag>
      <span>路由时间</span>
      <NDatePicker v-model:formatted-value="nodeTime" type="datetime" value-format="yyyy-MM-dd HH:mm:ss"
        placeholder="提交时的当前时间" clearable :disabled="running || finished" />
    </div>
    <p class="text-xs mb-3">{{ fill ? '仅保存不会通知客户。选择保存并补录时，先保存到本地，再写入客户可见路由。' : '勾选的内容将写入客户可见路由。' }}提交前逐票核对 DPS，已存在或号码冲突时跳过。</p>
    <p v-if="error" class="text-red-500">{{ error }}</p>
    <p v-if="loading">正在检查内部路由…</p>
    <div v-else-if="rows.length" :class="fill ? 'max-h-[36vh]' : 'max-h-[50vh]'" class="overflow-auto">
      <table class="w-full text-left text-sm">
        <thead><tr>
          <th><NCheckbox :checked="!!available.length && selected.length === available.length"
            :indeterminate="!!selected.length && selected.length < available.length"
            :disabled="running || finished || !available.length" @update:checked="v => available.forEach(r => r.selected = v)" /></th>
          <th>运单号</th><th v-if="fill">原转单号</th><th>转单号</th><th>客户可见内容</th><th>检查 / 提交结果</th>
        </tr></thead>
        <tbody><tr v-for="(r, index) in rows" :key="index">
          <td><NCheckbox v-model:checked="r.selected" :disabled="running || finished || r.status !== 'ready'" /></td>
          <td class="whitespace-nowrap">{{ r.shipmentNo }}</td>
          <td v-if="fill">{{ r.original || "—" }}</td>
          <td class="whitespace-pre-line">{{ r.number || '—' }}</td>
          <td class="min-w-60">
            <template v-if="!r.localOnly && r.status === 'ready' && !finished">
              <NInput v-model:value="r.draft" type="textarea" size="small" :autosize="{ minRows: 1, maxRows: 5 }"
                :maxlength="2000" :disabled="running" :status="customerError(r) ? 'error' : undefined"
                :aria-label="r.shipmentNo + ' 客户可见内容'" />
              <div v-if="r.draft !== r.text && !running" class="flex items-center gap-2 pt-1">
                <span class="text-xs text-red-500">{{ customerError(r) }}</span>
                <NButton class="ml-auto" text size="tiny" @click="r.draft = r.text">恢复默认</NButton>
              </div>
            </template>
            <span v-else class="whitespace-pre-line">{{ r.localOnly || ['skip','conflict','invalid'].includes(r.status) ? '—' : r.draft }}</span>
          </td>
          <td :class="r.status === 'success' ? 'text-emerald-600' : ['conflict','failed','unknown','invalid'].includes(r.status) ? 'text-orange-600' : ''">
            {{ r.result || (r.status === 'ready' ? (finished ? '未勾选' : r.localOnly ? '仅本地 · ' + r.text : fill ? '可填写' : '可补录') : r.text) }}
          </td>
        </tr></tbody>
      </table>
    </div>
    <template #footer>
      <div class="flex items-center flex-wrap gap-2">
        <span class="mr-auto">{{ progress || ('已选 ' + selected.length + ' / ' + rows.length) }} · 冲突 {{ conflicts }}</span>
        <NButton v-if="!running && rows.some(r => ['conflict','failed','unknown','invalid'].includes(r.status))" @click="copyIssues">复制待处理单号</NButton>
        <NButton v-if="!fill && finished && failed.length" :loading="loading" @click="preview(failed.map(r => r.id))">重新核对失败票</NButton>
        <NButton @click="emit('close')">{{ running ? '后台运行' : '关闭' }}</NButton>
        <NButton v-if="fill && finished" @click="resetInput">下一批</NButton>
        <NButton v-if="fill && !finished" :loading="running && mode === 'save'"
          :disabled="running || loading || !selected.length" @click="submit(false)">仅保存到本地</NButton>
        <NButton v-if="!finished" type="primary" :loading="running && mode === 'publish'"
          :disabled="running || loading || !selected.length || invalidText || selected.every(r => r.localOnly)"
          @click="submit(true)">{{ fill ? '保存并补录路由' : '确认补录' }}</NButton>
      </div>
    </template>
  </NModal>
</template>

<style scoped>
td, th { padding: 10px 8px; border-bottom: 1px solid var(--color-border); overflow-wrap: anywhere; }
th { position: sticky; top: 0; background: var(--color-panel); z-index: 1; }
</style>
