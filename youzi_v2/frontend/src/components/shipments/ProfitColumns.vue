<script setup lang="ts">
import { ref } from 'vue'
import { NButton, NCheckbox, NDrawer, NDrawerContent } from 'naive-ui'
import { ArrowDown, ArrowUp, Pin, PinOff, Columns3 } from 'lucide-vue-next'

export interface ColumnChoice {
  key: string
  label: string
  visible: boolean
  pinned: boolean
}
defineProps<{ choices: ColumnChoice[]; defaults: ColumnChoice[] }>()
const emit = defineEmits<{ save: [ColumnChoice[]] }>()
const open = ref(false)
const draft = ref<ColumnChoice[]>([])
function reset(items: ColumnChoice[]) {
  draft.value = items.map(item => ({ ...item }))
}
function move(index: number, delta: number) {
  const [item] = draft.value.splice(index, 1)
  if (item) draft.value.splice(index + delta, 0, item)
}
function pin(item: ColumnChoice) {
  item.pinned = !item.pinned
  draft.value.sort((a, b) => Number(b.pinned) - Number(a.pinned))
}
</script>

<template>
  <NButton size="small" @click="reset(choices); open = true">
    <template #icon><Columns3 :size="15" /></template>列设置
  </NButton>
  <NDrawer v-model:show="open" width="min(380px, 96vw)" placement="right">
    <NDrawerContent title="利润核查列设置" closable>
      <div class="mb-2 flex justify-between text-xs text-[var(--color-muted)]">
        <span>运单号 · 始终固定</span><span>已显示 {{ draft.filter(i => i.visible).length + 1 }} 列</span>
      </div>
      <div v-for="(item, i) in draft" :key="item.key" class="flex items-center gap-1 rounded-md px-2 py-1"
        :class="{ 'bg-violet-500/10': item.pinned }">
        <NCheckbox class="flex-1" :checked="item.visible"
          @update:checked="value => { item.visible = value; if (!value && item.pinned) pin(item) }">
          {{ item.label }}
        </NCheckbox>
        <NButton size="small" quaternary circle :disabled="!item.visible" :type="item.pinned ? 'primary' : 'default'"
          :title="item.pinned ? '取消固定' : '固定在左侧'" :aria-label="(item.pinned ? '取消固定' : '固定') + item.label" @click="pin(item)">
          <template #icon><component :is="item.pinned ? PinOff : Pin" :size="15" /></template>
        </NButton>
        <NButton size="small" quaternary circle :disabled="draft[i-1]?.pinned !== item.pinned"
          :aria-label="'上移' + item.label" title="上移" @click="move(i, -1)">
          <template #icon><ArrowUp :size="15" /></template>
        </NButton>
        <NButton size="small" quaternary circle :disabled="draft[i+1]?.pinned !== item.pinned"
          :aria-label="'下移' + item.label" title="下移" @click="move(i, 1)">
          <template #icon><ArrowDown :size="15" /></template>
        </NButton>
      </div>
      <template #footer>
        <div class="flex w-full gap-2">
          <NButton class="mr-auto" quaternary @click="reset(defaults)">恢复默认</NButton>
          <NButton @click="open = false">取消</NButton>
          <NButton type="primary" @click="emit('save', draft); open = false">保存</NButton>
        </div>
      </template>
    </NDrawerContent>
  </NDrawer>
</template>
