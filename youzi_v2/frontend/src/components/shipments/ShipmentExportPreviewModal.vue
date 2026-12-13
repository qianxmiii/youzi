<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NButton, NCheckbox, NModal, NSpin } from 'naive-ui'
import type { ShipmentExportPreview } from '@/api/shipments'

const props = defineProps<{
  show: boolean
  data: ShipmentExportPreview | null
  loading: boolean
  downloading: boolean
  error: string
}>()
const emit = defineEmits<{
  close: []
  retry: []
  editMappings: []
  download: [allowUnmapped: boolean]
}>()
const allowUnmapped = ref(false)
watch(() => [props.show, props.data], () => { allowUnmapped.value = false })
const affected = computed(() => props.data?.unmappedChannels.reduce((sum, channel) => sum + channel.count, 0) ?? 0)
const canDownload = computed(() => props.data && props.data.total > 0 && !props.data.blockReason
  && !props.loading && (!affected.value || allowUnmapped.value))
</script>

<template>
  <NModal
    :show="show" preset="card" title="客户导出预览"
    :style="{ width: 'min(1040px, calc(100vw - 2rem))' }"
    :mask-closable="false" :closable="!downloading" :close-on-esc="!downloading"
    @update:show="value => { if (!value) emit('close') }"
  >
    <NSpin :show="loading">
      <NAlert v-if="error" type="error">
        {{ error }}
        <NButton size="tiny" text @click="emit('retry')">重试</NButton>
      </NAlert>
      <div v-else-if="data" class="flex flex-col gap-3">
        <div class="flex flex-wrap gap-x-5 gap-y-1 text-sm">
          <span>模板 <strong>{{ data.templateName }}</strong></span>
          <span>客户 <strong>{{ data.customer || '当前筛选' }}</strong></span>
          <span>共 <strong>{{ data.total }}</strong> 票</span>
        </div>
        <NAlert v-if="data.blockReason" type="warning">{{ data.blockReason }}</NAlert>
        <div v-if="affected" class="max-h-40 overflow-auto rounded-md bg-[var(--tag-warning-bg)] p-3 text-sm">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <strong>{{ data.unmappedChannels.length }} 个渠道未映射，涉及 {{ affected }} 票</strong>
            <NButton size="tiny" :disabled="downloading" @click="emit('editMappings')">补齐映射</NButton>
          </div>
          <ul class="mt-1 flex flex-wrap gap-x-4 gap-y-1">
            <li v-for="channel in data.unmappedChannels" :key="channel.code">
              {{ channel.name === channel.code ? channel.code : `${channel.name} (${channel.code})` }} · {{ channel.count }} 票
            </li>
          </ul>
        </div>
        <div v-if="data.rows.length" class="max-h-[min(42vh,24rem)] overflow-auto rounded-md border border-[var(--color-border)]">
          <table class="w-full text-left text-xs">
            <thead class="sticky top-0 bg-[var(--color-panel)]">
              <tr>
                <th v-for="(header, index) in data.headers" :key="index" scope="col" class="whitespace-nowrap px-2.5 py-2">{{ header }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIndex) in data.rows" :key="rowIndex" class="border-t border-[var(--color-border)]">
                <td v-for="(value, index) in row" :key="index" class="max-w-64 whitespace-pre-wrap break-words px-2.5 py-2 align-top">{{ value ?? '' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="py-4 text-center text-sm text-[var(--color-muted)]">当前筛选没有运单</div>
        <span v-if="data.total > data.rows.length && data.rows.length" class="text-xs text-[var(--color-muted)]">预览前 {{ data.rows.length }} 票</span>
      </div>
      <div v-else class="min-h-16" />
    </NSpin>
    <template #footer>
      <div class="flex flex-wrap items-center justify-end gap-2">
        <NCheckbox v-if="affected && !error && !data?.blockReason" v-model:checked="allowUnmapped" class="mr-auto" :disabled="downloading">
          未映射渠道保留原值
        </NCheckbox>
        <NButton :disabled="downloading" @click="emit('close')">关闭</NButton>
        <NButton type="primary" :loading="downloading" :disabled="!canDownload || Boolean(error)" @click="emit('download', allowUnmapped)">下载 Excel</NButton>
      </div>
    </template>
  </NModal>
</template>
