<script setup lang="ts">
import { Copy } from 'lucide-vue-next'
import { NButton, NPopover, useMessage } from 'naive-ui'
import { ICON_STROKE } from '@/constants/icons'

const props = defineProps<{ text: string }>()
const message = useMessage()

async function copy() {
  try {
    await navigator.clipboard.writeText(props.text)
    message.success('已复制')
  } catch {
    message.error('复制失败，请检查浏览器权限')
  }
}
</script>

<template>
  <NPopover trigger="hover" :duration="250" :content-style="{ padding: '4px' }">
    <template #trigger>
      <slot />
    </template>
    <NButton size="small" quaternary :aria-label="`复制 ${text}`" @click.stop="copy">
      <template #icon><Copy :size="14" :stroke-width="ICON_STROKE" aria-hidden="true" /></template>
      {{ text }}
    </NButton>
  </NPopover>
</template>
