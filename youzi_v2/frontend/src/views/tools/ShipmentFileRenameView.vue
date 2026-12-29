<script setup lang="ts">
import { NButton, NCheckbox, NDataTable, NSelect, NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import { ArrowLeft, FolderOpen, Upload } from 'lucide-vue-next'
import { computed, h, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { parseShipmentFileRenameExcel, type ShipmentFileRenameParseResult } from '@/api/tools'
import { listShipments } from '@/api/shipments'
import type { Shipment } from '@/types/shipment'
import { buildPodPlans, podCandidates, unmatchedPodNos, type PodGrouping } from '@/utils/podRename'
import { ICON_STROKE } from '@/constants/icons'
import { apiErrorMessage } from '@/utils/apiError'
import {
  applyRenamePlans,
  buildRenamePlans,
  listDirectoryFiles,
  matchedShipmentNos,
  supportsDirectoryPicker,
  type ListedFile,
  type RenamePlanItem,
} from '@/utils/shipmentFileRename'

const message = useMessage()
const dialog = useDialog()
const router = useRouter()

const excelInputRef = ref<HTMLInputElement | null>(null)
const excelFile = ref<File | null>(null)
const parseResult = ref<ShipmentFileRenameParseResult | null>(null)
const mode = ref<'pod' | 'excel'>('pod')
const grouping = ref<PodGrouping>('original')
const modes = [{ label: 'POD', value: 'pod' }, { label: 'Excel 映射（原版）', value: 'excel' }]
const groups = [
  { label: '不拆分，保留原目录', value: 'original' },
  { label: '按关联单号', value: 'reference' },
  { label: '按客户', value: 'customer' },
]
const scanning = ref(false)
const includeSubfolders = ref(true)
const dirHandle = shallowRef<FileSystemDirectoryHandle | null>(null)
const dirLabel = ref('')
const plans = shallowRef<RenamePlanItem[]>([])
let podScan: { files: ListedFile[]; rows: Shipment[] } | null = null
const unmatchedExcel = ref<string[]>([])
const parsing = ref(false)
const renaming = ref(false)
const lastSummary = shallowRef<Awaited<ReturnType<typeof applyRenamePlans>> | null>(null)

async function copyResultNos(numbers: string[]) {
  if (!numbers.length) return
  try {
    await navigator.clipboard.writeText(numbers.join('\n'))
    message.success(`已复制 ${numbers.length} 个运单号`)
  } catch {
    message.error('复制失败，请检查浏览器剪贴板权限')
  }
}

const fsSupported = supportsDirectoryPicker()

const readyPlans = computed(() => plans.value.filter(p => p.status === 'ready'))
const readyCount = computed(() => readyPlans.value.length)
const matchedNos = computed(() => matchedShipmentNos(plans.value))
const readyNos = computed(() => [...new Set(readyPlans.value.map(p => p.shipmentNo).filter(Boolean))])
const unmatchedNos = computed(() => unmatchedPodNos(plans.value))

const statusLabel: Record<RenamePlanItem['status'], string> = {
  ready: '将处理',
  'skip-same': '已是目标名',
  conflict: '目标名冲突',
  'missing-excel': 'Excel 无此单',
  ambiguous: '匹配多票',
  unmatched: '未匹配',
}

const columns: DataTableColumns<RenamePlanItem> = [
  { title: '运单号', key: 'shipmentNo', width: 170, ellipsis: { tooltip: true }, render: row => row.shipmentNo || '—' },
  { title: '当前路径', key: 'sourcePath', ellipsis: { tooltip: true } },
  {
    title: '目标目录',
    key: 'folderName',
    width: 120,
    ellipsis: { tooltip: true },
    render: (row) => row.folderName || '（根目录）',
  },
  { title: '目标路径', key: 'targetPath', ellipsis: { tooltip: true } },
  {
    title: '状态',
    key: 'status',
    width: 184,
    render: (row) => h(NTag, {
      size: 'small', bordered: false,
      type: row.status === 'conflict' ? 'error' : row.warning || ['missing-excel', 'ambiguous', 'unmatched'].includes(row.status) ? 'warning' : row.status === 'ready' ? 'success' : 'default',
    }, () => {
      if (row.status === 'unmatched' && !row.shipmentNo) return '未识别运单号'
      return row.status === 'ready' && row.warning ? row.warning : statusLabel[row.status]
    }),
  },
]

function pickExcel() {
  excelInputRef.value?.click()
}

async function onExcelSelected(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0] || null
  input.value = ''
  excelFile.value = file
  parseResult.value = null
  plans.value = []
  unmatchedExcel.value = []
  lastSummary.value = null
  if (!file) return
  parsing.value = true
  try {
    parseResult.value = await parseShipmentFileRenameExcel(file)
    if (parseResult.value.errors?.length) {
      message.warning(`已解析 ${parseResult.value.total} 条，有 ${parseResult.value.errors.length} 条提示`)
    } else {
      message.success(`已解析 ${parseResult.value.total} 条运单`)
    }
    await rebuildPlans()
  } catch (err) {
    message.error(apiErrorMessage(err, '解析 Excel 失败'))
  } finally {
    parsing.value = false
  }
}

async function pickFolder() {
  if (!fsSupported) {
    message.error('当前浏览器不支持选择文件夹，请使用 Chrome / Edge')
    return
  }
  try {
    const picker = (
      window as unknown as Window & {
        showDirectoryPicker: (opts?: { mode?: 'read' | 'readwrite' }) => Promise<FileSystemDirectoryHandle>
      }
    ).showDirectoryPicker
    const handle = await picker.call(window, { mode: 'readwrite' })
    dirHandle.value = handle
    dirLabel.value = handle.name
    lastSummary.value = null
    await rebuildPlans()
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') return
    message.error(err instanceof Error ? err.message : '选择文件夹失败')
  }
}

async function rebuildPlans() {
  podScan = null
  plans.value = []
  unmatchedExcel.value = []
  if (!dirHandle.value || (mode.value === 'excel' && !parseResult.value)) return
  scanning.value = true
  try {
    const files = await listDirectoryFiles(dirHandle.value, '', includeSubfolders.value)
    if (!files.length) {
      message.info(includeSubfolders.value ? '文件夹内没有文件' : '当前文件夹没有文件，可勾选「包含子文件夹」扩大扫描范围')
      return
    }
    if (mode.value === 'pod') {
      const numbers = [...new Set(files.flatMap(podCandidates))]
      const rows: Shipment[] = []
      for (let i = 0; i < numbers.length; i += 50) {
        const result = await listShipments({ exactShipmentNos: numbers.slice(i, i + 50), limit: 50 })
        rows.push(...result.items)
      }
      podScan = { files, rows }
      plans.value = buildPodPlans(files, rows, grouping.value)
    } else if (parseResult.value) {
      const built = buildRenamePlans(files, parseResult.value.items)
      plans.value = built.plans
      unmatchedExcel.value = built.unmatchedExcel
    }
  } catch (err) {
    message.error(apiErrorMessage(err, '扫描文件夹失败'))
  } finally {
    scanning.value = false
  }
}

watch(grouping, () => {
  if (podScan) plans.value = buildPodPlans(podScan.files, podScan.rows, grouping.value)
})

watch([mode, includeSubfolders], () => {
  lastSummary.value = null
  void rebuildPlans()
})

function confirmRename() {
  if (!dirHandle.value) {
    message.warning('请先选择文件夹')
    return
  }
  if (!readyCount.value) {
    message.warning('没有可重命名的文件')
    return
  }
  dialog.warning({
    title: '确认重命名',
    content: `将按预览重命名或移动“${dirLabel.value}”${includeSubfolders.value ? '及子文件夹' : '当前层级'}中的 ${readyCount.value} 个文件。原路径会改变，无法自动撤销。是否继续？`,
    positiveText: '确认',
    negativeText: '取消',
    onPositiveClick: () => {
      void doRename()
    },
  })
}

async function doRename() {
  if (!dirHandle.value) return
  renaming.value = true
  try {
    const result = await applyRenamePlans(dirHandle.value, plans.value)
    lastSummary.value = result
    if (result.failed.length) {
      message.warning(`成功 ${result.ok}，失败 ${result.failed.length}`)
    } else {
      message.success(`已重命名 ${result.ok} 个文件`)
    }
    await rebuildPlans()
  } catch (err) {
    message.error(err instanceof Error ? err.message : '重命名失败')
  } finally {
    renaming.value = false
  }
}
</script>

<template>
  <div class="flex h-full min-h-0 w-full flex-col gap-2 overflow-y-auto scrollbar-subtle">
    <div class="flex shrink-0 items-center justify-between gap-3">
      <h1 class="page-h2">运单文件重命名</h1>
      <button
        type="button"
        class="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-xs text-[var(--color-accent-text)] hover:underline"
        @click="router.push('/tools')"
      >
        <ArrowLeft class="h-3.5 w-3.5" :stroke-width="ICON_STROKE" aria-hidden="true" />
        返回工具中心
      </button>
    </div>
      <p v-if="mode === 'pod'" class="page-subtitle mt-1">
        按文件名中的运单号匹配本地运单，生成「运单明细 POD」。同票多份自动编号，保留原扩展名。
      </p>
      <p v-else class="page-subtitle mt-1">
        导入含运单号/国家/仓库代码（无则邮编）/件数的 Excel，按所选范围扫描文件，
        将以运单号命名的文件改为「运单号-国家-仓库代码或邮编-件数」
      </p>


    <section class="panel max-w-3xl shrink-0 space-y-3 p-3">
      <div>
        <div class="mb-3 flex flex-wrap gap-3">
          <label class="flex items-center gap-2 text-sm">文件类型
            <NSelect v-model:value="mode" :options="modes" :disabled="parsing || scanning || renaming" size="small" style="width: 165px" />
          </label>
          <label v-if="mode === 'pod'" class="flex items-center gap-2 text-sm">拆分文件夹
            <NSelect v-model:value="grouping" :options="groups" :disabled="scanning || renaming" size="small" style="width: 200px" />
          </label>
        </div>
        <div class="space-y-3">
          <div v-if="mode === 'excel'">
            <div class="mb-1.5 text-sm text-[var(--color-fg-secondary)]">Excel 文件</div>
            <div class="flex flex-wrap items-center gap-2">
              <NButton size="small" class="cursor-pointer" :disabled="parsing || scanning || renaming" @click="pickExcel">
                <template #icon>
                  <Upload class="h-3.5 w-3.5" :stroke-width="ICON_STROKE" />
                </template>
                选择 Excel
              </NButton>
              <span class="text-sm text-[var(--color-fg-secondary)]">
                {{ excelFile?.name || '未选择（需含：运单号、国家、仓库代码或邮编、件数；可选文件夹名）' }}
              </span>
            </div>
            <input
              ref="excelInputRef"
              type="file"
              class="hidden"
              accept=".xls,.xlsx,.xlsm"
              @change="onExcelSelected"
            />
          </div>
          <div>
            <div class="mb-1.5 text-sm text-[var(--color-fg-secondary)]">待重命名文件夹</div>
            <div class="flex flex-wrap items-center gap-2">
              <NButton
                size="small"
                class="cursor-pointer"
                :disabled="!fsSupported || parsing || scanning || renaming"
                @click="pickFolder"
              >
                <template #icon>
                  <FolderOpen class="h-3.5 w-3.5" :stroke-width="ICON_STROKE" />
                </template>
                选择文件夹
              </NButton>
              <NButton v-if="dirHandle" size="small" :disabled="parsing || renaming" :loading="scanning" @click="rebuildPlans">重新扫描</NButton>
              <NCheckbox v-model:checked="includeSubfolders" :disabled="parsing || scanning || renaming">包含子文件夹</NCheckbox>
              <span class="text-sm text-[var(--color-fg-secondary)]">
                {{ dirLabel || (fsSupported ? '未选择' : '当前浏览器不支持（请用 Chrome / Edge）') }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-3">
        <NButton
          type="primary"
          size="small"
          class="cursor-pointer"
          :loading="renaming"
          :disabled="!readyCount || scanning || parsing || renaming"
          @click="confirmRename"
        >
          开始处理（{{ readyCount }}）
        </NButton>
        <span v-if="mode === 'excel' && parseResult" class="text-sm text-[var(--color-fg-secondary)]">
          Excel {{ parseResult.total }} 条
          <template v-if="unmatchedExcel.length"> · 文件夹缺 {{ unmatchedExcel.length }} 单</template>
        </span>
      </div>
    </section>

    <section v-if="lastSummary && !renaming" class="panel shrink-0 space-y-2 p-3 text-sm">
      <div class="flex flex-wrap items-center gap-2">
        <strong>上次处理结果</strong>
        <span class="mr-auto">成功 {{ lastSummary.ok }} 个文件 · 失败 {{ lastSummary.failed.length }} 个文件</span>
        <NButton size="small" secondary type="success" :disabled="!lastSummary.successfulNos.length"
          @click="copyResultNos(lastSummary.successfulNos)">复制成功单号（{{ lastSummary.successfulNos.length }} 票）</NButton>
        <NButton size="small" secondary type="error" :disabled="!lastSummary.failedNos.length"
          @click="copyResultNos(lastSummary.failedNos)">复制失败单号（{{ lastSummary.failedNos.length }} 票）</NButton>
      </div>
      <p class="text-xs text-[var(--color-muted)]">仅统计实际处理的文件。同票有文件失败时，单号只列入失败名单。</p>
      <div v-if="lastSummary.failed.length" class="max-h-40 overflow-auto text-red-500">
        <div v-for="error in lastSummary.failed" :key="error.oldName">{{ error.oldName }} · {{ error.message }}</div>
      </div>
    </section>
    <section v-if="plans.length" class="panel shrink-0 p-3">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 class="text-sm font-semibold text-[var(--color-fg-emphasis)]">预览 · {{ readyCount }} 个待处理，{{ plans.length - readyCount }} 个跳过</h2>
        <div class="flex flex-wrap gap-2">
          <NButton size="small" secondary type="primary"
            :disabled="!matchedNos.length || scanning || renaming"
            @click="copyResultNos(matchedNos)">复制全部匹配单号（{{ matchedNos.length }} 票）</NButton>
          <NButton size="small" secondary
            :disabled="!readyNos.length || scanning || renaming"
            @click="copyResultNos(readyNos)">复制待处理单号（{{ readyNos.length }} 票）</NButton>
          <NButton v-if="mode === 'pod'" size="small" secondary type="warning"
            :disabled="!unmatchedNos.length || scanning || renaming"
            @click="copyResultNos(unmatchedNos)">复制未匹配单号（{{ unmatchedNos.length }} 票）</NButton>
        </div>
      </div>
      <NDataTable
        :columns="columns"
        :data="plans"
        :scroll-x="960"
        size="small"
        :bordered="false"
        :max-height="420"
        :row-key="(row: RenamePlanItem) => row.sourcePath"
      />
      <ul
        v-if="mode === 'excel' && parseResult?.errors?.length"
        class="mt-3 list-disc space-y-1 pl-5 text-xs text-[var(--color-fg-secondary)]"
      >
        <li v-for="(err, i) in parseResult.errors.slice(0, 8)" :key="i">{{ err }}</li>
      </ul>
    </section>

    <section class="panel max-w-3xl space-y-2 p-4 text-sm text-[var(--color-fg-secondary)]">
      <h2 class="text-sm font-semibold text-[var(--color-fg-emphasis)]">说明</h2>
      <ul v-if="mode === 'pod'" class="list-disc space-y-1 pl-5">
        <li>取消勾选「包含子文件夹」后，只扫描所选文件夹的第一层，仍可按关联单号或客户分目录。文件留在本机。</li>
        <li>文件名中用空格、下划线或短横线分隔运单号和序号。单票多份按路径自然排序，命名为 POD-1、POD-2 等。</li>
        <li>明细沿用客户的关联单号复制偏好。按关联单号或客户拆分时，在所选目录下建文件夹，缺少对应信息则原地改名。</li>
        <li>未匹配、匹配多票、目标冲突或已是目标名的文件会跳过。请核对预览后再开始处理。</li>
      </ul>
      <ul v-else class="list-disc space-y-1 pl-5">
        <li>可勾选「包含子文件夹」递归扫描。原文件名（去掉扩展名）须等于 Excel「运单号」</li>
        <li>新文件名格式：<code>运单号-国家-仓库代码-件数.pdf</code>（无仓库代码时用邮编）</li>
        <li>可选列「文件夹名」：有值时归入该子目录；无则在原目录原地改名</li>
        <li>需在 Chrome / Edge 中授权文件夹读写；操作在浏览器本地完成，不上传 PDF</li>
        <li>处理前请先预览；冲突或 Excel 无匹配的文件会跳过</li>
      </ul>
    </section>
  </div>
</template>
