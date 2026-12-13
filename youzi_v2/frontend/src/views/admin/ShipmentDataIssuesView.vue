<script setup lang="ts">
import { useWorkspaceRefresh } from '@/composables/useWorkspaceRefresh'
import { computed, h, onActivated, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NAlert, NButton, NCheckbox, NDataTable, NDrawer, NDrawerContent, NPagination, NTabPane, NTabs, useMessage, type DataTableColumns } from 'naive-ui'
import { api } from '@/api/client'
import { createChannel, getChannelMeta, type ChannelPayload } from '@/api/channels'
import { createCodeTableRow } from '@/api/codeTables'
import CodeTableFormModal from '@/components/admin/CodeTableFormModal.vue'
import ChannelFormModal from '@/components/channels/ChannelFormModal.vue'
import CarrierVisibilityToggle from '@/components/common/CarrierVisibilityToggle.vue'
import { carrierVisible } from '@/composables/useCarrierPrivacy'
import type { CodeTablePayload } from '@/types/codeTable'
import { apiErrorMessage } from '@/utils/apiError'

type IssueKind = 'channel' | 'carrier'
type IssueReason = 'empty' | 'missing_code' | 'missing_name' | 'missing_vendor'
interface DataIssue { code: string; name: string | null; issue: IssueReason; count: number }
interface ShipmentItem { shipmentNo: string; customer?: string }

const endpoint = '/api/v1/admin/shipment-data-issues'
const router = useRouter()
const message = useMessage()
const kind = ref<IssueKind>('channel')
const items = ref<DataIssue[]>([])
const loading = ref(false)
const loadFailed = ref(false)
const vendorAvailable = ref(true)
const showEmptyCarrier = ref(false)
const currentIssue = ref<DataIssue | null>(null)
const drawerOpen = ref(false)
const detailLoading = ref(false)
const page = ref(1)
const details = ref<ShipmentItem[]>([])
const detailTotal = ref(0)
const codeToCreate = ref<{ kind: IssueKind; code: string } | null>(null)
const saving = ref(false)
const categories = ref<string[]>([])
const countries = ['美国', '加拿大', '英国', '欧洲', '澳大利亚', '墨西哥']
const pageSize = 30
let listRevision = 0
let detailRevision = 0

const masked = computed(() => kind.value === 'carrier' && !carrierVisible.value)
const visibleItems = computed(() => kind.value === 'carrier' && !showEmptyCarrier.value
  ? items.value.filter(({ issue }) => issue !== 'empty') : items.value)
const reasons = computed<Record<IssueReason, string>>(() => ({
  empty: kind.value === 'channel' ? '未填写渠道' : '未填写承运商',
  missing_code: kind.value === 'channel' ? '缺少渠道码表' : '缺少承运商码表',
  missing_name: '码表缺少中文名称',
  missing_vendor: '未配置轨迹接口',
}))

async function load() {
  const revision = ++listRevision
  loading.value = true
  loadFailed.value = false
  try {
    const result = await api<{ items: DataIssue[]; vendorConfigAvailable: boolean }>(endpoint, { query: { kind: kind.value } })
    if (revision === listRevision) {
      items.value = result.items
      vendorAvailable.value = result.vendorConfigAvailable
    }
  } catch (error) {
    if (revision === listRevision) {
      loadFailed.value = true
      message.error(apiErrorMessage(error, '加载数据待处理失败'))
    }
  } finally {
    if (revision === listRevision) loading.value = false
  }
}

async function loadDetails() {
  const row = currentIssue.value
  if (!row || !drawerOpen.value) return
  const revision = ++detailRevision
  detailLoading.value = true
  try {
    const result = await api<{ items: ShipmentItem[]; total: number }>(endpoint, {
      query: { kind: kind.value, issue: row.issue, code: row.code, offset: (page.value - 1) * pageSize, limit: pageSize },
    })
    if (revision === detailRevision) {
      details.value = result.items
      detailTotal.value = result.total
    }
  } catch (error) {
    if (revision === detailRevision) message.error(apiErrorMessage(error, '加载受影响运单失败'))
  } finally {
    if (revision === detailRevision) detailLoading.value = false
  }
}

function openIssue(row: DataIssue) {
  currentIssue.value = row
  details.value = []
  detailTotal.value = row.count
  page.value = 1
  drawerOpen.value = true
  void loadDetails()
}

function changeDetailPage(value: number) {
  page.value = value
  void loadDetails()
}

function openShipment(shipmentNo: string) {
  drawerOpen.value = false
  void router.push({ path: '/shipments', query: { shipmentNo, statusCode: '2' } })
}

function maintain(row: DataIssue) {
  if (row.issue === 'missing_code') {
    codeToCreate.value = { kind: kind.value, code: row.code }
    if (kind.value === 'channel' && !categories.value.length) {
      void getChannelMeta().then((result) => { categories.value = result.categories }).catch(() => {})
    }
    return
  }
  void router.push({ path: '/admin', query: { table: kind.value === 'channel' ? 'channel_codes' : 'carrier_codes' } })
}

async function saveCode(payload: ChannelPayload | CodeTablePayload) {
  if (saving.value || !codeToCreate.value) return
  if (!payload.nameZh?.trim()) {
    message.warning('请填写中文名称')
    return
  }
  saving.value = true
  try {
    if (codeToCreate.value.kind === 'channel') {
      await createChannel(payload as ChannelPayload)
    } else {
      await createCodeTableRow('carrier_codes', payload as CodeTablePayload)
    }
    codeToCreate.value = null
    message.success('码表已保存')
    await load()
  } catch (error) {
    message.error(apiErrorMessage(error, '保存码表失败'))
  } finally {
    saving.value = false
  }
}

const columns: DataTableColumns<DataIssue> = [
  { title: '编码', key: 'code', ellipsis: { tooltip: true }, render: row => row.code ? (masked.value ? '***' : row.code) : '—' },
  { title: '名称', key: 'name', ellipsis: { tooltip: true }, render: row => row.name ? (masked.value ? '***' : row.name) : '—' },
  { title: '待处理原因', key: 'issue', render: row => reasons.value[row.issue] },
  { title: '在途票数', key: 'count', width: 110, align: 'center', sorter: (a, b) => a.count - b.count, defaultSortOrder: 'descend', render: row =>
    h(NButton, { strong: true, secondary: true, size: 'tiny', type: 'primary', onClick: () => openIssue(row) }, () => String(row.count)) },
  { title: '操作', key: 'actions', width: 120, render: row =>
    row.issue === 'empty' || row.issue === 'missing_vendor' || masked.value ? '—' :
      h(NButton, { size: 'small', quaternary: true, onClick: () => maintain(row) }, () => '维护码表') },
]
const shipmentColumns: DataTableColumns<ShipmentItem> = [
  { title: '运单号', key: 'shipmentNo', render: row =>
    h(NButton, { text: true, type: 'primary', onClick: () => openShipment(row.shipmentNo) }, () => row.shipmentNo) },
  { title: '客户', key: 'customer' },
]

watch(kind, () => {
  items.value = []
  vendorAvailable.value = true
  drawerOpen.value = false
  detailRevision += 1
  void load()
})
onActivated(() => void load())
useWorkspaceRefresh(load, false)
</script>

<template>
  <section class="flex min-h-0 flex-1 flex-col gap-2">
    <div class="flex shrink-0 flex-wrap items-center gap-3">
      <h1 class="page-h2">数据待处理</h1>
      <NTabs v-model:value="kind" type="segment" size="small" class="max-w-52">
        <NTabPane name="channel" tab="渠道" />
        <NTabPane name="carrier" tab="承运商" />
      </NTabs>
      <span v-if="!loading && !loadFailed" class="text-sm tabular-nums text-[var(--color-muted)]">{{ visibleItems.length }} 项待处理</span>
      <div v-if="kind === 'carrier'" class="flex items-center gap-2">
        <NCheckbox v-model:checked="showEmptyCarrier" size="small">显示未填写</NCheckbox>
        <CarrierVisibilityToggle />
      </div>
      <NButton class="ml-auto" size="small" :loading="loading" @click="load">刷新</NButton>
    </div>
    <NAlert v-if="kind === 'carrier' && !vendorAvailable" type="warning">承运商轨迹配置暂时无法读取，仅显示码表缺项。</NAlert>
    <div class="panel min-h-0 flex-1 overflow-hidden p-0">
      <NDataTable :columns="columns" :data="visibleItems" :loading="loading" :bordered="false" size="small" flex-height class="h-full">
        <template #empty>{{ loadFailed ? '加载失败，请刷新重试' : '暂无待处理项' }}</template>
      </NDataTable>
    </div>
    <NDrawer v-model:show="drawerOpen" :width="'min(560px, 100vw)'">
      <NDrawerContent title="受影响的在途运单" closable>
        <NDataTable :columns="shipmentColumns" :data="details" :loading="detailLoading" size="small" />
        <template #footer>
          <NPagination :page="page" :page-size="pageSize" :item-count="detailTotal" @update:page="changeDetailPage" />
        </template>
      </NDrawerContent>
    </NDrawer>
    <ChannelFormModal
      :show="codeToCreate?.kind === 'channel'" mode="create" :row="null"
      :initial-code="codeToCreate?.code" :categories="categories" :countries="countries"
      @close="!saving && (codeToCreate = null)" @submit="saveCode"
    />
    <CodeTableFormModal
      :show="codeToCreate?.kind === 'carrier'" mode="create" :initial="null" :initial-code="codeToCreate?.code"
      :has-port-type="false" :has-channel-fields="false" :has-carrier-fields="true"
      @close="!saving && (codeToCreate = null)" @submit="saveCode"
    />
  </section>
</template>
