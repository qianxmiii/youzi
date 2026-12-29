<script setup lang="ts">
import {
  NButton,
  NCheckbox,
  NDataTable,
  NInput,
  NPagination,
  NPopconfirm,
  NSelect,
  NSpace,
  NSwitch,
  NTooltip,
  useDialog,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { MapPin } from 'lucide-vue-next'
import { h, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ICON_STROKE } from '@/constants/icons'
import {
  createCustomer,
  deleteCustomer,
  exportCustomersExcel,
  listCustomers,
  syncCustomersFromShipments,
  updateCustomer,
  type Customer,
  type CustomerLang,
} from '@/api/customers'
import { invalidateWorkspace } from '@/composables/useWorkspaceRefresh'
import VipStarBadge from '@/components/common/VipStarBadge.vue'
import {
  SETTLEMENT_METHOD_OPTIONS,
  settlementMethodLabel,
} from '@/constants/paymentReminders'

const message = useMessage()
const dialog = useDialog()
const route = useRoute()
const router = useRouter()
const loading = ref(false)
const syncing = ref(false)
const exporting = ref(false)
const submitting = ref(false)
const items = ref<Customer[]>([])
const total = ref(0)
const initialSearch = String(
  Array.isArray(route.query.search) ? route.query.search[0] : route.query.search || '',
).trim()
const search = ref(initialSearch)
const filterVipOnly = ref(false)
const addingCustomer = ref(false)
const newName = ref('')
const newCustomerLang = ref<CustomerLang>('zh')
const newNote = ref('')
const page = ref(1)
const pageSize = ref(50)
const nameDrafts = ref<Record<string, string>>({})

const customerLangOptions = [
  { label: '中文', value: 'zh' as const },
  { label: '英文', value: 'en' as const },
]

async function load() {
  loading.value = true
  try {
    const res = await listCustomers({
      search: search.value.trim() || undefined,
      vipOnly: filterVipOnly.value || undefined,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    items.value = res.items
    total.value = res.total
  } catch (e) {
    message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

async function handleSync() {
  syncing.value = true
  try {
    const res = await syncCustomersFromShipments()
    message.success(
      `已同步：运单中 ${res.fromShipments} 个客户，新增 ${res.added} 个，库内共 ${res.total} 个`,
      { duration: 6000 },
    )
    page.value = 1
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '同步失败')
  } finally {
    syncing.value = false
  }
}

async function handleAdd() {
  const name = newName.value.trim()
  if (!name) {
    message.warning('请输入客户名')
    return
  }
  submitting.value = true
  try {
    await createCustomer(name, {
      note: newNote.value,
      customerLang: newCustomerLang.value,
    })
    newName.value = ''
    newCustomerLang.value = 'zh'
    newNote.value = ''
    page.value = 1
    await load()
    message.success('已添加客户')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '添加失败')
  } finally {
    submitting.value = false
  }
}

function replaceRow(updated: Customer) {
  const idx = items.value.findIndex((x) => x.id === updated.id)
  if (idx >= 0) items.value[idx] = updated
}

async function handleRename(row: Customer, newName: string, updateShipments: boolean) {
  try {
    const updated = await updateCustomer(row.id, {
      customerName: newName,
      updateShipments,
    })
    replaceRow(updated)
    if (updateShipments && updated.shipmentsUpdated != null) {
      message.success(`已改名，并同步更新 ${updated.shipmentsUpdated} 条运单`)
    } else {
      message.success('客户名已更新')
    }
  } catch (e) {
    message.error(e instanceof Error ? e.message : '改名失败')
    await load()
  }
}

function clearNameDraft(id: string) {
  const next = { ...nameDrafts.value }
  delete next[id]
  nameDrafts.value = next
}

function customerNameValue(row: Customer) {
  return nameDrafts.value[row.id] ?? row.customerName
}

function onCustomerNameInput(row: Customer, value: string) {
  nameDrafts.value = { ...nameDrafts.value, [row.id]: value }
}

function onCustomerNameBlur(row: Customer) {
  const draft = (nameDrafts.value[row.id] ?? row.customerName).trim()
  if (!draft) {
    clearNameDraft(row.id)
    message.warning('客户名不能为空')
    return
  }
  if (draft === row.customerName) {
    clearNameDraft(row.id)
    return
  }

  const count = row.shipmentCount
  if (count <= 0) {
    void handleRename(row, draft, true).finally(() => clearNameDraft(row.id))
    return
  }

  dialog.warning({
    title: '同步运单客户名',
    content: `客户名将由「${row.customerName}」改为「${draft}」。是否同时更新该客户名下全部 ${count} 条运单，以及客户地址簿里的同一客户名？`,
    positiveText: '是，更新运单和地址',
    negativeText: '否，仅改客户表',
    onPositiveClick: () => handleRename(row, draft, true).finally(() => clearNameDraft(row.id)),
    onNegativeClick: () => handleRename(row, draft, false).finally(() => clearNameDraft(row.id)),
    onClose: () => clearNameDraft(row.id),
  })
}

const savingCopyPreference = ref(new Set<string>())

async function toggleCopyPreference(row: Customer, value: boolean) {
  if (savingCopyPreference.value.has(row.id)) return
  savingCopyPreference.value.add(row.id)
  try {
    replaceRow(await updateCustomer(row.id, { copyRefShipmentNo: value }))
    invalidateWorkspace()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '复制偏好保存失败')
  } finally {
    savingCopyPreference.value.delete(row.id)
  }
}

async function patchRow(row: Customer, patch: Parameters<typeof updateCustomer>[1]) {
  try {
    const updated = await updateCustomer(row.id, patch)
    replaceRow(updated)
  } catch (e) {
    message.error(e instanceof Error ? e.message : '保存失败')
    await load()
  }
}

async function toggleVip(row: Customer, isVip: boolean) {
  try {
    const updated = await updateCustomer(row.id, { isVip })
    replaceRow(updated)
    message.success(isVip ? '已设为 VIP' : '已取消 VIP')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '更新失败')
    await load()
  }
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

async function handleExport() {
  exporting.value = true
  try {
    const blob = await exportCustomersExcel({
      search: search.value.trim() || undefined,
      vipOnly: filterVipOnly.value || undefined,
    })
    const ts = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '').slice(0, 14)
    downloadBlob(blob, `客户导出_${ts}.xlsx`)
    message.success(`已导出 ${total.value} 条客户（当前筛选）`)
  } catch (e) {
    message.error(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

async function handleDelete(row: Customer) {
  try {
    await deleteCustomer(row.id)
    await load()
    message.success('已删除')
  } catch (e) {
    message.error(e instanceof Error ? e.message : '删除失败')
  }
}

const columns: DataTableColumns<Customer> = [
  {
    title: '运单用户名',
    key: 'customerName',
    minWidth: 160,
    ellipsis: { tooltip: true },
    render: (row) =>
      h('span', { class: 'inline-flex min-w-0 items-center gap-1.5' }, [
        h(NInput, {
          size: 'small',
          value: customerNameValue(row),
          placeholder: '运单用户名',
          onUpdateValue: (v: string) => onCustomerNameInput(row, v),
          onBlur: () => onCustomerNameBlur(row),
        }),
        h(
          NTooltip,
          { trigger: 'hover' },
          {
            trigger: () =>
              h(
                NButton,
                {
                  size: 'small',
                  secondary: true,
                  circle: true,
                  class: 'customer-address-link',
                  'aria-label': '客户地址',
                  onClick: () =>
                    router.push({
                      path: '/customers/addresses',
                      query: { customer: row.customerName },
                    }),
                },
                {
                  icon: () =>
                    h(MapPin, {
                      size: 16,
                      strokeWidth: ICON_STROKE,
                      'aria-hidden': 'true',
                    }),
                },
              ),
            default: () => '客户地址',
          },
        ),
        row.isVip ? h(VipStarBadge) : null,
      ]),
  },
  {
    title: '客户语言',
    key: 'customerLang',
    width: 96,
    render: (row) =>
      h(NSelect, {
        size: 'small',
        value: row.customerLang,
        options: customerLangOptions,
        onUpdateValue: (v: CustomerLang) => {
          row.customerLang = v
          void patchRow(row, { customerLang: v })
        },
      }),
  },
  {
    title: () => h('span', { title: '适用于复制明细、转单号、DW 和 POD 文件名' }, '复制带关联单号'),
    key: 'copyRefShipmentNo',
    width: 154,
    align: 'center',
    render: row => h(NSwitch, {
      size: 'small',
      'aria-label': row.customerName + ' 复制明细、转单号、DW 和 POD 文件名带关联单号',
      value: row.copyRefShipmentNo,
      loading: savingCopyPreference.value.has(row.id),
      onUpdateValue: (value: boolean) => toggleCopyPreference(row, value),
    }),
  },
  {
    title: 'VIP',
    key: 'isVip',
    width: 72,
    align: 'center',
    render: (row) =>
      h(NSwitch, {
        size: 'small',
        value: row.isVip,
        onUpdateValue: (v: boolean) => toggleVip(row, v),
      }),
  },
  {
    title: '运单数',
    key: 'shipmentCount',
    width: 72,
    align: 'center',
  },
  {
    title: '结算方式',
    key: 'settlementMethod',
    width: 148,
    render: (row) =>
      h(NSelect, {
        size: 'small',
        value: row.settlementMethod || null,
        options: [...SETTLEMENT_METHOD_OPTIONS],
        clearable: true,
        placeholder: '未设置',
        onUpdateValue: (v: string | null) => {
          const method = v || null
          row.settlementMethod = method
          if (method !== 'MONTHLY') {
            row.settlementDay = null
            void patchRow(row, { settlementMethod: method, settlementDay: null })
          } else if (row.settlementDay) {
            void patchRow(row, {
              settlementMethod: method,
              settlementDay: row.settlementDay,
            })
          }
        },
      }),
  },
  {
    title: '月结日',
    key: 'settlementDay',
    width: 88,
    align: 'center',
    render: (row) =>
      row.settlementMethod === 'MONTHLY'
        ? h(NInput, {
            size: 'small',
            value: row.settlementDay != null ? String(row.settlementDay) : '',
            placeholder: '1-31',
            onUpdateValue: (v: string) => {
              const n = parseInt(v, 10)
              row.settlementDay = Number.isFinite(n) ? n : null
            },
            onBlur: () => {
              const day = row.settlementDay
              if (!day || day < 1 || day > 31) {
                message.warning('月结日须在 1-31 之间')
                return
              }
              void patchRow(row, {
                settlementMethod: 'MONTHLY',
                settlementDay: day,
              })
            },
          })
        : settlementMethodLabel(row.settlementMethod) === '月结'
          ? '—'
          : '—',
  },
  {
    title: '备注',
    key: 'note',
    minWidth: 120,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(NInput, {
        size: 'small',
        value: row.note,
        placeholder: '—',
        onUpdateValue: (v: string) => {
          row.note = v
        },
        onBlur: () => {
          void patchRow(row, { note: row.note })
        },
      }),
  },
  {
    title: '操作',
    key: 'actions',
    width: 72,
    render: (row) =>
      h(
        NPopconfirm,
        { onPositiveClick: () => handleDelete(row) },
        {
          trigger: () =>
            h(NButton, { size: 'tiny', quaternary: true, type: 'error' }, () => '删除'),
          default: () => `确定删除客户「${row.customerName}」？`,
        },
      ),
  },
]

let searchTimer: ReturnType<typeof setTimeout> | null = null
watch(search, () => {
  page.value = 1
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(load, 300)
})

watch(
  () => route.query.search,
  (value) => {
    const text = String(Array.isArray(value) ? value[0] : value || '').trim()
    if (text === search.value) return
    search.value = text
  },
)

watch(filterVipOnly, () => {
  page.value = 1
  load()
})

watch([page, pageSize], load)

onMounted(async () => {
  await load()
  if (total.value === 0) {
    await handleSync()
  }
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col gap-2">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-3">
        <h2 class="page-h2">客户管理</h2>
        <span class="text-sm tabular-nums text-[var(--color-muted)]">共 {{ total }} 位客户</span>
      </div>
      <NSpace size="small">
        <NButton size="small" :aria-expanded="addingCustomer" @click="addingCustomer = !addingCustomer">
          {{ addingCustomer ? '收起录入' : '手动添加' }}
        </NButton>
        <NButton size="small" :loading="exporting" @click="handleExport">导出 Excel</NButton>
        <NButton size="small" type="primary" :loading="syncing" @click="handleSync">
          从运单同步客户
        </NButton>
      </NSpace>
    </div>

    <div v-if="addingCustomer" class="panel shrink-0 px-3 py-2">
      <div class="mb-2 text-xs text-[var(--color-muted)]">运单用户名用于同步，客户语言用于 UPS / FedEx 官网跳转。</div>
      <NSpace align="center" wrap>
        <NInput
          v-model:value="newName"
          placeholder="运单用户名"
          clearable
          size="small"
          class="w-40"
          @keydown.enter="handleAdd"
        />
        <NSelect
          v-model:value="newCustomerLang"
          :options="customerLangOptions"
          size="small"
          class="w-24"
        />
        <NInput
          v-model:value="newNote"
          placeholder="备注（可选）"
          clearable
          size="small"
          class="w-48"
          @keydown.enter="handleAdd"
        />
        <NButton size="small" :loading="submitting" @click="handleAdd">添加</NButton>
      </NSpace>
    </div>

    <div class="panel flex min-h-0 flex-1 flex-col gap-2 px-3 py-2">
      <div class="workspace-filter-row flex flex-wrap items-center gap-2">
        <NInput
          v-model:value="search"
          placeholder="搜索用户名 / 备注"
          clearable
          size="small"
          class="max-w-xs"
        />
        <NCheckbox v-model:checked="filterVipOnly" size="small">仅 VIP</NCheckbox>
      </div>
      <NDataTable
        :columns="columns"
        :data="items"
        :loading="loading"
        size="small"
        flex-height
        class="min-h-0 flex-1"
        :bordered="false"
        :scroll-x="910"
      />
      <div class="flex justify-end border-t border-[var(--color-border)] pt-2">
        <NPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :item-count="total"
          :page-sizes="[20, 50, 100]"
          show-size-picker
          size="small"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.customer-address-link {
  color: var(--color-accent-text);
  background: color-mix(in srgb, var(--color-accent) 16%, var(--color-elevated));
}
</style>
