<script setup lang="ts">
import { h, ref, watch } from 'vue'
import { NButton, NDataTable, NDrawer, NDrawerContent, NPagination, useMessage, type DataTableColumns } from 'naive-ui'
import { api } from '@/api/client'
import { shipmentStatusLabel } from '@/constants/shipmentWorkspace'

const props = defineProps<{ table: string; code: string; name: string; ambiguous: boolean }>()
defineEmits<{ close: [] }>()
interface Shipment {
  shipmentNo: string
  customer: string | null
  statusCode: string | null
  matchedValue: string
  createdTime: string
}
const message = useMessage()
const page = ref(1)
const total = ref(0)
const rows = ref<Shipment[]>([])
const loading = ref(false)
const error = ref('')
const limit = 20
const columns: DataTableColumns<Shipment> = [
  {
    title: '运单号', key: 'shipmentNo', width: 178,
    render: row => h(NButton, {
      text: true, type: 'primary', title: '复制运单号',
      async onClick() {
        try {
          await navigator.clipboard.writeText(row.shipmentNo)
          message.success('已复制')
        } catch {
          message.error('无法访问剪贴板，请手动复制')
        }
      },
    }, () => row.shipmentNo),
  },
  { title: '客户', key: 'customer', width: 120, ellipsis: { tooltip: true } },
  { title: '状态', key: 'statusCode', width: 90, render: row => shipmentStatusLabel(row.statusCode) },
  { title: '匹配值', key: 'matchedValue', ellipsis: { tooltip: true } },
  { title: '创建日期', key: 'createdTime', width: 112, render: row => row.createdTime.slice(0, 10) },
]

let revision = 0
async function load() {
  const current = ++revision
  loading.value = true
  error.value = ''
  rows.value = []
  try {
    const data = await api<{ items: Shipment[]; total: number }>(
      `/api/v1/admin/code-tables/${props.table}/references/shipments`,
      { query: { code: props.code, ambiguous: props.ambiguous, limit, offset: (page.value - 1) * limit } },
    )
    if (current !== revision) return
    total.value = data.total
    rows.value = data.items
    if (page.value > 1 && !rows.value.length) page.value = Math.max(1, Math.ceil(total.value / limit))
  } catch (e) {
    if (current === revision) error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    if (current === revision) loading.value = false
  }
}
watch(page, load, { immediate: true })
</script>

<template>
  <NDrawer show width="min(760px, 96vw)" @update:show="show => !show && $emit('close')">
    <NDrawerContent closable :native-scrollbar="false">
      <template #header>
        {{ ambiguous ? '待核运单' : '引用运单' }} · {{ name || code }}
        <span v-if="!loading && !error" class="text-sm font-normal text-[var(--color-muted)]">{{ total }} 票</span>
      </template>
      <div v-if="error">{{ error }} <NButton size="small" @click="load">重试</NButton></div>
      <NDataTable v-else size="small" :columns="columns" :data="rows" :loading="loading" :scroll-x="660" />
      <template v-if="total > limit" #footer>
        <NPagination v-model:page="page" :page-size="limit" :item-count="total" :page-slot="5" />
      </template>
    </NDrawerContent>
  </NDrawer>
</template>
