<script setup lang="ts">
import { ref } from 'vue'
import { NButton, NInput, NPopover, useDialog, useMessage } from 'naive-ui'
import { Bookmark, Trash2 } from 'lucide-vue-next'

type Scheme = { name: string; state: Record<string, unknown> }
const props = defineProps<{ workspace: string; state: Scheme['state'] }>()
const emit = defineEmits<{ apply: [state: Scheme['state']] }>()
const dialog = useDialog()
const message = useMessage()
const show = ref(false)
const name = ref('')
const schemes = ref<Scheme[]>([])
const storageKey = 'youzi.shipment-schemes.v1.' + props.workspace

function open(visible: boolean) {
  show.value = visible
  if (!visible) return
  name.value = ''
  try {
    const rows = JSON.parse(localStorage.getItem(storageKey) || '[]')
    if (!Array.isArray(rows) || rows.some(row => typeof row?.name !== 'string' || !row.state)) throw new Error()
    schemes.value = rows
  } catch {
    show.value = false
    message.error('无法读取本机方案')
  }
}

function persist(rows: Scheme[]) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(rows))
    schemes.value = rows
    name.value = ''
  } catch {
    message.error('保存失败，请检查浏览器存储空间')
  }
}

function save() {
  const label = name.value.trim()
  if (!label) return
  const entry = { name: label, state: JSON.parse(JSON.stringify(props.state)) }
  const others = schemes.value.filter(row => row.name !== label)
  const write = () => persist([entry, ...others])
  if (others.length === schemes.value.length) write()
  else dialog.warning({ title: '覆盖「' + label + '」？', positiveText: '覆盖', negativeText: '取消', onPositiveClick: write })
}

function remove(row: Scheme) {
  dialog.warning({
    title: '删除「' + row.name + '」？', positiveText: '删除', negativeText: '取消',
    onPositiveClick: () => persist(schemes.value.filter(item => item !== row)),
  })
}

function apply(row: Scheme) {
  show.value = false
  emit('apply', JSON.parse(JSON.stringify(row.state)))
}
</script>

<template>
  <NPopover trigger="click" placement="bottom-end" :show="show" @update:show="open">
    <template #trigger>
      <NButton size="small" quaternary class="shrink-0">
        <template #icon><Bookmark :size="15" /></template>常用方案
      </NButton>
    </template>
    <div class="flex w-64 flex-col gap-2">
      <div v-if="schemes.length" class="max-h-64 overflow-y-auto">
        <div v-for="row in schemes" :key="row.name" class="flex items-center gap-1">
          <button class="min-w-0 flex-1 truncate rounded px-2 py-1.5 text-left hover:bg-violet-500/10"
            :title="row.name" @click="apply(row)">{{ row.name }}</button>
          <NButton size="small" quaternary :aria-label="'删除' + row.name" @click="remove(row)">
            <Trash2 :size="14" />
          </NButton>
        </div>
      </div>
      <div class="flex gap-2">
        <NInput v-model:value="name" size="small" placeholder="当前方案名称" :maxlength="32" @keyup.enter="save" />
        <NButton size="small" type="primary" :disabled="!name.trim()" @click="save">保存</NButton>
      </div>
    </div>
  </NPopover>
</template>
