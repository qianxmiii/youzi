<script setup lang="ts">
import ReferenceShipments from '@/components/common/ReferenceShipments.vue'
import { useCodeTableTools, statusOptions, actionButton, codeRowProps, updatedDate, useReferences, deletePrompt } from '@/composables/useCodeTableTools'
import {
  NButton,
  NDataTable,
  NInput,
  NPagination,
  NPopconfirm,
  NSelect,
  NSpace,
  NTag,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { computed, h, onMounted, ref, watch } from 'vue'
import ChannelFormModal from '@/components/channels/ChannelFormModal.vue'
import ChannelSlaModal from '@/components/channels/ChannelSlaModal.vue'
import {
  createChannel,
  deleteChannel,
  deliveryMethodOptions,
  type DeliveryMethod,
  getChannelMeta,
  listChannels,
  seedDefaultChannels,
  updateChannel,
  type Channel,
  type ChannelPayload,
} from '@/api/channels'
import { listChannelSlaRules, upsertChannelSlaRule } from '@/api/shipmentSla'

withDefaults(
  defineProps<{
    /** 嵌入后台码表时隐藏页面大标题，避免与「后台管理 · 码表」重复 */
    embedded?: boolean
  }>(),
  { embedded: false },
)

const message = useMessage()
const loading = ref(false)
const seeding = ref(false)
const items = ref<Channel[]>([])
const total = ref(0)
const { selection, referenceColumn } = useReferences(() => 'channel_codes')
const { renderSwitch, copyCell, statusFilter } = useCodeTableTools(() => 'channel_codes', load)
const search = ref('')
const filterCountry = ref<string | null>(null)
const filterDeliveryMethod = ref<DeliveryMethod | null>(null)
const filterCategory = ref<string | null>(null)
const page = ref(1)
const pageSize = ref(50)
const categories = ref<string[]>(['快船', '普船', '卡航', '铁路', '空运'])
const COMMON_COUNTRIES = ['美国', '加拿大', '英国', '欧洲', '澳大利亚', '墨西哥']

const modalShow = ref(false)
const modalMode = ref<'create' | 'edit' | 'copy'>('create')
const editingRow = ref<Channel | null>(null)
const copySourceCode = ref<string | null>(null)
const slaModalShow = ref(false)
const slaChannel = ref<Channel | null>(null)

const countryOptions = computed(() => {
  const set = new Set([...COMMON_COUNTRIES, ...items.value.map((x) => x.country).filter(Boolean)])
  return [...set].sort().map((c) => ({ label: c, value: c }))
})

const categoryTagType = (cat: string): 'default' | 'info' | 'success' | 'warning' | 'error' => {
  if (cat === '空运') return 'info'
  if (cat === '快船') return 'success'
  if (cat === '普船') return 'default'
  if (cat === '卡航') return 'warning'
  if (cat === '铁路') return 'error'
  return 'default'
}

async function loadMeta() {
  try {
    const res = await getChannelMeta()
    if (res.categories.length) categories.value = res.categories
  } catch {
    /* 使用本地默认 */
  }
}

let revision = 0
async function load() {
  const current = ++revision
  loading.value = true
  try {
    const res = await listChannels({
      includeReferences: true,
      activeOnly: statusFilter.value === null ? undefined : Boolean(statusFilter.value),
      search: search.value.trim() || undefined,
      country: filterCountry.value || undefined,
      deliveryMethod: filterDeliveryMethod.value || undefined,
      category: filterCategory.value || undefined,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    if (current !== revision) return
    if (page.value > 1 && !res.items.length) {
      page.value = Math.max(1, Math.ceil(res.total / pageSize.value))
      return
    }
    items.value = res.items
    total.value = res.total
  } catch (e) {
    if (current === revision) message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (current === revision) loading.value = false
  }
}

async function handleSeed() {
  seeding.value = true
  try {
    const res = await seedDefaultChannels()
    const deleted = res.deleted ?? 0
    message.success(
      `已全量导入渠道清单：删除 ${deleted}，写入 ${res.inserted}，共 ${res.total} 条`,
    )
    page.value = 1
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导入失败')
  } finally {
    seeding.value = false
  }
}

function openCreate() {
  modalMode.value = 'create'
  editingRow.value = null
  copySourceCode.value = null
  modalShow.value = true
}

function openEdit(row: Channel) {
  modalMode.value = 'edit'
  editingRow.value = row
  copySourceCode.value = null
  modalShow.value = true
}

function openCopy(row: Channel) {
  modalMode.value = 'copy'
  editingRow.value = row
  copySourceCode.value = row.code
  modalShow.value = true
}

async function copySlaRules(fromCode: string, toCode: string) {
  const res = await listChannelSlaRules(fromCode)
  const rule =
    res.items.find((r) => !r.carrierCode && r.startField === 'ATD') || res.items[0]
  if (!rule?.estimatedDays) return
  await upsertChannelSlaRule(toCode, {
    estimatedDaysMin: rule.estimatedDaysMin ?? rule.estimatedDays,
    estimatedDaysMax: rule.estimatedDaysMax ?? rule.estimatedDays,
    postArrivalDaysMin: rule.postArrivalDaysMin ?? 7,
    postArrivalDaysMax: rule.postArrivalDaysMax ?? 15,
    warningDays: rule.warningDays,
    severeOverdueDays: rule.severeOverdueDays,
    enabled: rule.enabled,
    note: rule.note,
    startField: rule.startField || 'ATD',
    carrierCode: rule.carrierCode || '',
  })
}

function openSla(row: Channel) {
  slaChannel.value = row
  slaModalShow.value = true
}

async function handleFormSubmit(payload: ChannelPayload) {
  try {
    if (modalMode.value === 'create' || modalMode.value === 'copy') {
      await createChannel(payload)
      if (modalMode.value === 'copy' && copySourceCode.value) {
        await copySlaRules(copySourceCode.value, payload.code)
      }
      message.success(modalMode.value === 'copy' ? '已复制渠道' : '已新增渠道')
    } else {
      await updateChannel(editingRow.value!.code, payload)
      message.success('已更新')
    }
    modalShow.value = false
    copySourceCode.value = null
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '保存失败')
  }
}

async function handleDelete(row: Channel) {
  try {
    await deleteChannel(row.code)
    await load()
    message.success('已删除')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '删除失败')
  }
}

const columns: DataTableColumns<Channel> = [
  {
    title: '渠道代码',
    key: 'code',
    render: row => copyCell(row.code),
    minWidth: 160,
    ellipsis: { tooltip: true },
  },
  {
    title: '英文',
    key: 'nameEn',
    minWidth: 180,
    ellipsis: { tooltip: true },
    render: (row) => copyCell(row.nameEn || row.code),
  },
  {
    title: '中文',
    key: 'nameZh',
    render: row => copyCell(row.nameZh),
    width: 120,
    ellipsis: { tooltip: true },
  },
  {
    title: 'DPS渠道名',
    key: 'dpsChannelName',
    minWidth: 140,
    ellipsis: { tooltip: true },
    render: (row) => copyCell(row.dpsChannelName),
  },
  {
    title: '国家',
    key: 'country',
    width: 88,
  },
  {
    title: '大类',
    key: 'category',
    width: 72,
    render: (row) =>
      row.category
        ? h(NTag, { size: 'small', bordered: false, type: categoryTagType(row.category) }, () => row.category)
        : h('span', { class: 'text-zinc-500' }, '—'),
  },
  {
    title: '尾端派送方式',
    key: 'deliveryMethod',
    width: 120,
    render: row => h(NTag, {
      size: 'small', bordered: false,
      type: row.deliveryMethod === '卡派' ? 'info' : row.deliveryMethod === '快递派' ? 'success' : 'default',
    }, () => row.deliveryMethod),
  },
  referenceColumn,
  {
    title: '时效',
    key: 'slaEstimatedDays',
    width: 125,
    align: 'center',
    render: (row) => {
      if (row.slaEstimatedDays == null || row.slaEstimatedDays <= 0) {
        return h(
          NButton,
          { size: 'tiny', quaternary: true, class: 'text-zinc-500', onClick: () => openSla(row) },
          () => '—',
        )
      }
      const range = `${row.slaEstimatedDaysMin ?? row.slaEstimatedDays}—${row.slaEstimatedDaysMax ?? row.slaEstimatedDays} 天`
      const label = row.slaEnabled === false ? `${range}(停)` : range
      return h(
        NButton,
        { size: 'tiny', quaternary: true, onClick: () => openSla(row) },
        () => label,
      )
    },
  },
  {
    title: '备注',
    key: 'note',
    minWidth: 100,
    ellipsis: { tooltip: true },
    render: (row) => row.note || '—',
  },
  {
    title: '排序',
    key: 'sortOrder',
    width: 64,
    align: 'center',
  },
  {
    title: '状态',
    key: 'isActive',
    width: 72,
    align: 'center',
    render: renderSwitch,
  },
  { title: '更新时间', key: 'updatedTime', width: 116, render: updatedDate },
  {
    title: '操作',
    key: 'actions',
    width: 148,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 4 }, () => [
        actionButton('编辑', () => openEdit(row)),
        actionButton('复制新增', () => openCopy(row)),
        h(NButton, { size: 'tiny', quaternary: true, onClick: () => openSla(row) }, () => '时效'),
        h(
          NPopconfirm,
          { onPositiveClick: () => handleDelete(row) },
          {
            trigger: () =>
              actionButton('删除'),
            default: () => deletePrompt(row),
          },
        ),
      ]),
  },
]

let searchTimer: ReturnType<typeof setTimeout> | null = null
watch(search, () => {
  page.value = 1
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(load, 300)
})
watch([filterCountry, filterCategory, filterDeliveryMethod, statusFilter], () => {
  if (page.value !== 1) page.value = 1
  else void load()
})
watch([page, pageSize], load)

onMounted(async () => {
  await loadMeta()
  await load()
})
</script>

<template>
  <div class="flex h-full min-h-0 w-full flex-col gap-2">
    <h1 v-if="!embedded" class="page-h2">渠道管理</h1>
    <div class="workspace-filter-row panel flex shrink-0 flex-wrap items-center gap-2 px-3 py-2">
      <NInput
        v-model:value="search"
        title="DPS 渠道名用于同步映射"
        clearable
        placeholder="搜索代码、名称、国家、大类、备注"
        style="flex: 1 1 15rem; min-width: 0; max-width: 24rem"
        size="small"
      />
      <NSelect v-model:value="statusFilter" :options="statusOptions" clearable
          placeholder="全部状态" size="small" style="width: 7rem" />
      <NSelect
        v-model:value="filterCategory"
        :options="categories.map((c) => ({ label: c, value: c }))"
        clearable
        placeholder="大类"
        size="small"
        style="width: 7.5rem"
      />
      <NSelect
        v-model:value="filterDeliveryMethod"
        :options="deliveryMethodOptions"
        clearable
        placeholder="尾端派送方式"
        size="small"
        style="width: 9rem"
      />
      <NSelect
        v-model:value="filterCountry"
        :options="countryOptions"
        clearable
        placeholder="国家"
        size="small"
        style="width: 7.5rem"
      />
      <span class="text-xs tabular-nums text-[var(--color-muted)]">共 {{ total }} 个渠道</span>
      <div class="ml-auto flex gap-2">
        <NPopconfirm positive-text="确认覆盖" negative-text="取消" @positive-click="handleSeed">
          <template #trigger>
            <NButton size="small" :loading="seeding">全量导入渠道清单</NButton>
          </template>
          将清空全部现有渠道并写入内置清单，自定义渠道和修改会丢失。确认覆盖？
        </NPopconfirm>
        <NButton size="small" type="primary" @click="openCreate">新增渠道</NButton>
      </div>
    </div>

    <div class="panel min-h-0 flex-1 overflow-hidden p-0">
      <NDataTable
        :columns="columns"
        :row-props="codeRowProps"
        :data="items"
        :loading="loading"
        :bordered="false"
        size="small"
        flex-height
        class="h-full"
        :scroll-x="1500"
      />
    </div>

    <div class="flex shrink-0 justify-end">
      <NPagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :item-count="total"
        :page-sizes="[20, 50, 100]"
        show-size-picker
        size="small"
      />
    </div>

    <ReferenceShipments v-if="selection" v-bind="selection" @close="selection = null" />
    <ChannelFormModal
      :show="modalShow"
      :mode="modalMode"
      :row="editingRow"
      :categories="categories"
      :countries="countryOptions.map((o) => o.value)"
      @close="modalShow = false"
      @submit="handleFormSubmit"
    />
    <ChannelSlaModal v-model:show="slaModalShow" :channel="slaChannel" @saved="load" />
  </div>
</template>
