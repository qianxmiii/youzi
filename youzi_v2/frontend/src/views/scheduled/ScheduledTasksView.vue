<script setup lang="ts">
import { Activity, CalendarClock, ChevronDown, History, Info, RefreshCw } from 'lucide-vue-next'
import { carrierVisible, displayCarrier } from '@/composables/useCarrierPrivacy'
import SyncIssueDrawer from '@/components/common/SyncIssueDrawer.vue'
import { parseSyncIssue } from '@/utils/syncIssues'
import type { DailySyncStep } from '@/api/dailySync'
import {
  NButton,
  NDataTable,
  NDatePicker,
  NForm,
  NFormItem,
  NInputNumber,
  NInput,
  NPopconfirm,
  NPagination,
  NSelect,
  NSpace,
  NSpin,
  NSwitch,
  NTag,
  useMessage,
} from 'naive-ui'
import type { DataTableColumns } from 'naive-ui'
import { computed, h, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useDailySync } from '@/composables/useDailySync'
import { useRouter } from 'vue-router'
import OrderFlowSyncControl from '@/components/OrderFlowSyncControl.vue'
import { ORDER_FLOW_MODULE, useModuleSettings } from '@/composables/useModuleSettings'

const { isModuleEnabled } = useModuleSettings()
import {
  getScheduledTasksOverview,
  listScheduledTaskJobs,
  runGroupAutoArchive,
  runScheduledCarrierSync,
  runScheduledInternalSync,
  runZipcodeBackfill,
  runExceptionFollowup,
  runDpsShipmentSync,
  runDpsShipmentSyncPickup,
  runDpsShipmentSyncWarehoused,
  runDpsShipmentSyncAll,
  runDpsRouteStatusSync,
  updateScheduledTasksSettings,
} from '@/api/scheduledTasks'
import type {
  ScheduledSyncSettingsUpdate,
  ScheduledTaskOverview,
  TrackingSyncJobRecord,
} from '@/types/scheduledTasks'
import {
  dateOnlyToTimestamp,
  formatDateEndOfDayForApi,
  formatDateOnlyForApi,
} from '@/utils/formatDateTime'

const message = useMessage()
const loading = ref(false)
const saving = ref(false)
const runningInternal = ref(false)
const runningCarrier = ref(false)
const runningGroupArchive = ref(false)
const runningZipcodeBackfill = ref(false)
const runningExceptionFollowup = ref(false)
const runningDpsShipmentSync = ref(false)
const runningDpsShipmentSyncPickup = ref(false)
const runningDpsShipmentSyncWarehoused = ref(false)
const runningDpsShipmentSyncAll = ref(false)
const runningDpsRouteStatusSync = ref(false)
const overview = ref<ScheduledTaskOverview | null>(null)
const jobs = ref<TrackingSyncJobRecord[]>([])
const jobsTotal = ref(0)
const page = ref(1)
const pageSize = ref(20)
const jobSourceFilter = ref<string | null>(null)
const error = ref('')
const dailyAuthorization = ref('')
const {
  dailyRun, dailyConfigured, dailyStarting, dailyStatusError, dailyLoaded, dailyActive,
  dailyResume, finishedSteps, nextSteps, submit, onCloseDailySync,
} = useDailySync()
const showNextSteps = computed(() => !dailyActive.value && nextSteps.value.length > 0 &&
  (!dailyResume.value || nextSteps.value.some(step => !dailyRun.value?.steps.some(old => old.key === step.key))))
const showDaily = useRouter().currentRoute.value.hash === '#daily-sync'
const scheduleDateColumns = [
  { key: 'etd', label: '预计离港' }, { key: 'atd', label: '实际离港' },
  { key: 'eta', label: '预计到港' }, { key: 'ata', label: '实际到港' },
] as const
const dailyLabels: Record<string, string> = {
  queued: '等待开始', pending: '待执行', running: '正在执行', done: '已完成',
  partial: '未完成', waiting_authorization: '等待更新授权', interrupted: '已中断',
}
async function onStartDailySync() {
  const started = await submit({
    authorization: dailyAuthorization.value,
    start: dpsTransitTimeStartForApi(), end: dpsTransitTimeEndForApi(),
  })
  if (started) dailyAuthorization.value = ''
}
onUnmounted(() => { dailyAuthorization.value = '' })

const form = reactive<ScheduledSyncSettingsUpdate>({
  internalEnabled: true,
  internalIntervalHours: 2,
  carrierEnabled: true,
  carrierIntervalHours: 2,
  initialDelaySec: 60,
  groupAutoArchiveEnabled: false,
  zipcodeBackfillEnabled: false,
  dpsShipmentSyncEnabled: false,
  dpsShipmentSyncPickupEnabled: false,
  dpsShipmentSyncWarehousedEnabled: false,
  dpsShipmentSyncTransitTimeStart: '',
  dpsShipmentSyncTransitTimeEnd: '',
  exceptionFollowupEnabled: false,
})

/** DPS 发运时间范围（日期控件，提交时转为 API 时间串） */
const dpsTransitTimeStartTs = ref<number | null>(null)
const dpsTransitTimeEndTs = ref<number | null>(null)

function dpsTransitTimeStartForApi(): string | null {
  if (dpsTransitTimeStartTs.value == null) return null
  return formatDateOnlyForApi(dpsTransitTimeStartTs.value)
}

function dpsTransitTimeEndForApi(): string | null {
  if (dpsTransitTimeEndTs.value == null) return null
  return formatDateEndOfDayForApi(dpsTransitTimeEndTs.value)
}

function applyDpsTransitTimePickers(c: ScheduledTaskOverview['config']) {
  dpsTransitTimeStartTs.value = dateOnlyToTimestamp(
    c.dpsShipmentSyncTransitTimeStart || c.dpsShipmentSyncTransitTimeStartDefault,
  )
  dpsTransitTimeEndTs.value = dateOnlyToTimestamp(
    c.dpsShipmentSyncTransitTimeEnd || c.dpsShipmentSyncTransitTimeEndDefault,
  )
}

const SOURCE_LABEL: Record<string, string> = {
  carrier: '承运商轨迹',
  internal: '运单大状态',
}

const TRIGGER_LABEL: Record<string, string> = {
  scheduled: '定时',
  manual: '手动',
}

const jobSourceOptions = [
  { label: '全部', value: '' },
  { label: '运单大状态', value: 'internal' },
  { label: '承运商轨迹', value: 'carrier' },
]

function statusTagType(
  status: string,
): 'default' | 'info' | 'success' | 'warning' | 'error' {
  if (status === 'success') return 'success'
  if (status === 'partial') return 'warning'
  if (status === 'failed') return 'error'
  if (status === 'running') return 'info'
  return 'default'
}

const issueDrawer = ref<InstanceType<typeof SyncIssueDrawer> | null>(null)
function issueCount(step: DailySyncStep) {
  return Math.max(step.errors?.length ?? 0, step.stats?.errorCount ?? 0, step.stats?.failed ?? 0)
}
function openStepIssues(step: DailySyncStep) {
  issueDrawer.value?.open({
    label: step.label, carrier: step.key === 'carrier', errors: step.errors ?? [],
    count: issueCount(step), jobId: step.jobId,
  })
}
const jobStatusLabels: Record<string, string> = {
  success: '成功', partial: '部分失败', running: '执行中', failed: '失败', skipped: '已跳过',
}
const columns: DataTableColumns<TrackingSyncJobRecord> = [
  { title: '开始时间', key: 'startedTime', width: 160, ellipsis: { tooltip: true } },
  { title: '结束时间', key: 'finishedTime', width: 160, ellipsis: { tooltip: true } },
  {
    title: '类型',
    key: 'source',
    width: 108,
    render: (row) => SOURCE_LABEL[row.source] || row.source,
  },
  {
    title: '触发',
    key: 'triggerType',
    width: 72,
    render: (row) => TRIGGER_LABEL[row.triggerType] || row.triggerType,
  },
  {
    title: '状态',
    key: 'status',
    width: 88,
    render: (row) =>
      h(NTag, { size: 'small', bordered: false, type: statusTagType(row.status) }, () => jobStatusLabels[row.status] || row.status),
  },
  { title: '运单数', key: 'totalShipments', width: 72, align: 'right' },
  { title: '更新', key: 'updatedShipments', width: 72, align: 'right' },
  { title: '新轨迹', key: 'newLogCount', width: 72, align: 'right' },
  { title: '异常数', key: 'errorCount', width: 72, align: 'right' },
  {
    title: '错误摘要',
    key: 'errors',
    minWidth: 200,
    render: (row) => {
      if (!row.errorCount && !row.errors?.length) return '—'
      const carrier = row.source === 'carrier'
      const first = row.errors?.[0]
      const label = first && (!carrier || carrierVisible.value)
        ? parseSyncIssue(first).title.split(' · ')[0] : '查看异常'
      return h(NButton, {
        size: 'tiny', secondary: true, type: row.status === 'failed' ? 'error' : 'warning',
        onClick: () => issueDrawer.value?.open({
          label: SOURCE_LABEL[row.source] || row.source, carrier, jobId: row.id,
          count: Math.max(row.errorCount, row.errors?.length ?? 0), errors: row.errors ?? [],
        }),
      }, () => label + ' ›')
    },
  },
]

function applyConfigFromOverview(data: ScheduledTaskOverview) {
  const c = data.config
  form.internalEnabled = c.internalEnabled
  form.internalIntervalHours = c.internalIntervalHours
  form.carrierEnabled = c.carrierEnabled
  form.carrierIntervalHours = c.carrierIntervalHours
  form.initialDelaySec = c.initialDelaySec
  form.groupAutoArchiveEnabled = c.groupAutoArchiveEnabled ?? false
  form.zipcodeBackfillEnabled = c.zipcodeBackfillEnabled ?? false
  form.dpsShipmentSyncEnabled = c.dpsShipmentSyncEnabled ?? false
  form.dpsShipmentSyncPickupEnabled = c.dpsShipmentSyncPickupEnabled ?? false
  form.dpsShipmentSyncWarehousedEnabled = c.dpsShipmentSyncWarehousedEnabled ?? false
  form.dpsShipmentSyncTransitTimeStart = c.dpsShipmentSyncTransitTimeStart ?? ''
  form.dpsShipmentSyncTransitTimeEnd = c.dpsShipmentSyncTransitTimeEnd ?? ''
  form.exceptionFollowupEnabled = c.exceptionFollowupEnabled ?? false
  applyDpsTransitTimePickers(c)
}

function syncResultMessage(res: { skipped?: boolean; reason?: string | null; internal?: unknown; carrier?: unknown }) {
  if (res.skipped) {
    return { type: 'warning' as const, text: res.reason || '已跳过' }
  }
  const payload = (res.internal || res.carrier) as Record<string, unknown> | undefined
  const inner = (payload?.internal || payload) as { updated?: number } | undefined
  const updated = inner?.updated ?? (payload as { updated?: number })?.updated ?? 0
  return { type: 'success' as const, text: `完成，更新 ${updated} 单` }
}

async function loadJobs() {
  const res = await listScheduledTaskJobs({
    source: jobSourceFilter.value || undefined,
    limit: pageSize.value,
    offset: (page.value - 1) * pageSize.value,
  })
  jobs.value = res.items
  jobsTotal.value = res.total
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    overview.value = await getScheduledTasksOverview()
    applyConfigFromOverview(overview.value)
    await loadJobs()
  } catch (e) {
    overview.value = null
    jobs.value = []
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function onSave() {
  saving.value = true
  try {
    await updateScheduledTasksSettings({
      ...form,
      dpsShipmentSyncTransitTimeStart: dpsTransitTimeStartForApi(),
      dpsShipmentSyncTransitTimeEnd: dpsTransitTimeEndForApi(),
    })
    message.success('配置已保存，后台轮询将按新间隔执行（无需重启）')
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onRunInternal() {
  runningInternal.value = true
  try {
    const res = await runScheduledInternalSync()
    const msg = syncResultMessage(res)
    if (msg.type === 'warning') message.warning(msg.text)
    else message.success(`运单大状态：${msg.text}`)
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningInternal.value = false
  }
}

async function onRunCarrier() {
  runningCarrier.value = true
  try {
    const res = await runScheduledCarrierSync()
    const msg = syncResultMessage(res)
    if (msg.type === 'warning') message.warning(displayCarrier(msg.text))
    else message.success(`承运商轨迹：${msg.text}`)
    await load()
  } catch (e) {
    message.error(carrierVisible.value && e instanceof Error ? e.message : '承运商轨迹执行失败')
  } finally {
    runningCarrier.value = false
  }
}

async function onRunGroupArchive() {
  runningGroupArchive.value = true
  try {
    const res = await runGroupAutoArchive()
    if (res.skipped) {
      message.warning(res.reason || '已跳过')
    } else if (res.archived > 0) {
      message.success(`已自动归档 ${res.archived} 个分组（候选 ${res.total} 个）`)
    } else {
      message.info('暂无符合自动归档条件的分组')
    }
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningGroupArchive.value = false
  }
}

async function onRunZipcodeBackfill() {
  runningZipcodeBackfill.value = true
  try {
    const res = await runZipcodeBackfill()
    if (res.skipped) {
      message.warning(res.reason || '已跳过')
    } else if (res.updated > 0) {
      message.success(`已回写 ${res.updated} 单邮编（候选 ${res.total} 单，未匹配 ${res.unmatched}）`)
    } else if (res.total > 0) {
      message.info(`共 ${res.total} 单缺邮编，地址库未匹配到可回写数据`)
    } else {
      message.info('暂无需要回写邮编的运单')
    }
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningZipcodeBackfill.value = false
  }
}

async function onRunExceptionFollowup() {
  runningExceptionFollowup.value = true
  try {
    const res = await runExceptionFollowup()
    if (res.skipped) {
      message.warning(res.reason || '已跳过')
    } else if (res.created > 0) {
      message.success(`已生成 ${res.created} 条异常跟进待办（扫描 ${res.scanned} 单）`)
    } else {
      message.info(`已扫描 ${res.scanned} 单，暂无到期需跟进的异常`)
    }
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningExceptionFollowup.value = false
  }
}

function dpsSyncResultMessage(res: Awaited<ReturnType<typeof runDpsShipmentSync>>, label: string) {
  if (res.skipped) {
    message.warning(res.reason || '已跳过')
  } else if (res.error) {
    message.error(res.error)
  } else {
    message.success(
      `${label}：新增 ${res.created}、更新 ${res.updated}（远程 ${res.remoteTotal ?? res.total} 单）`,
    )
  }
}

async function onRunDpsShipmentSync() {
  runningDpsShipmentSync.value = true
  try {
    const res = await runDpsShipmentSync({
      transitTimeStart: dpsTransitTimeStartForApi(),
      transitTimeEnd: dpsTransitTimeEndForApi(),
    })
    dpsSyncResultMessage(res, 'DPS 运单同步完成')
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningDpsShipmentSync.value = false
  }
}

async function onRunDpsShipmentSyncPickup() {
  runningDpsShipmentSyncPickup.value = true
  try {
    const res = await runDpsShipmentSyncPickup({
      transitTimeStart: dpsTransitTimeStartForApi(),
      transitTimeEnd: dpsTransitTimeEndForApi(),
    })
    dpsSyncResultMessage(res, 'DPS 提货中同步完成')
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningDpsShipmentSyncPickup.value = false
  }
}

async function onRunDpsShipmentSyncWarehoused() {
  runningDpsShipmentSyncWarehoused.value = true
  try {
    const res = await runDpsShipmentSyncWarehoused({
      transitTimeStart: dpsTransitTimeStartForApi(),
      transitTimeEnd: dpsTransitTimeEndForApi(),
    })
    dpsSyncResultMessage(res, 'DPS 已入仓同步完成')
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningDpsShipmentSyncWarehoused.value = false
  }
}

function dpsSyncAllStepText(step: Awaited<ReturnType<typeof runDpsShipmentSyncAll>>['steps'][number]) {
  if (step.skipped) return `${step.label}：${step.reason || '已跳过'}`
  if (step.error) return `${step.label}：${step.error}`
  const remote = step.remoteTotal ?? step.total
  return `${step.label}：新增 ${step.created}、更新 ${step.updated}（远程 ${remote} 单）`
}

async function onRunDpsShipmentSyncAll() {
  runningDpsShipmentSyncAll.value = true
  try {
    const res = await runDpsShipmentSyncAll({
      transitTimeStart: dpsTransitTimeStartForApi(),
      transitTimeEnd: dpsTransitTimeEndForApi(),
    })
    if (res.skipped) {
      message.warning(res.reason || '已跳过')
    } else {
      const text = res.steps.map(dpsSyncAllStepText).join('；')
      const failed = res.steps.some((step) => step.error || step.skipped)
      if (failed) message.warning(text || '依次同步未完成')
      else message.success(text || '依次同步完成')
    }
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningDpsShipmentSyncAll.value = false
  }
}

async function onRunDpsRouteStatusSync() {
  runningDpsRouteStatusSync.value = true
  try {
    const res = await runDpsRouteStatusSync()
    let text = `明细状态：更新 ${res.updated} / 共 ${res.total}`
    if (res.unchanged) text += `，无变化 ${res.unchanged}`
    if (res.missingWaybillId) text += `，无 waybillId ${res.missingWaybillId}`
    if (res.empty) text += `，无轨迹 ${res.empty}`
    if (res.failed) text += `，失败 ${res.failed}`
    if (res.failed || (res.errors && res.errors.length)) {
      message.warning(text)
    } else {
      message.success(text)
    }
    await load()
  } catch (e) {
    message.error(e instanceof Error ? e.message : '执行失败')
  } finally {
    runningDpsRouteStatusSync.value = false
  }
}

function onPageChange(p: number) {
  page.value = p
  void loadJobs()
}

function onJobSourceChange() {
  page.value = 1
  void loadJobs()
}

const panels = [
  { id: 'records', label: '执行记录', icon: History },
  { id: 'settings', label: '定时配置与手动执行', icon: CalendarClock },
  { id: 'help', label: '任务说明', icon: Info },
] as const
const panel = ref<(typeof panels)[number]['id']>('records')

const statusCards = computed(() => {
  if (!overview.value) return []
  const c = overview.value.config
  const it = overview.value.internalToday
  const ct = overview.value.carrierToday
  return [
    {
      label: '运单大状态 · 全库', enabled: c.internalEnabled,
      value: c.lastInternalFinished || '尚无',
      hint: `今日 ${it.jobCount} 次 · 更新 ${it.updatedShipments} 单`,
    },
    {
      label: '承运商轨迹 · 全库', enabled: c.carrierEnabled,
      value: c.lastCarrierFinished || '尚无',
      hint: `今日 ${ct.jobCount} 次 · 更新 ${ct.updatedShipments} 单`,
    },
    {
      label: '分组归档', enabled: c.groupAutoArchiveEnabled,
      value: c.groupAutoArchiveLastFinished || '尚无',
      hint: c.groupAutoArchiveEnabled ? '每日批处理已启用' : '定时已关闭',
    },
    {
      label: '邮编回写', enabled: c.zipcodeBackfillEnabled,
      value: c.zipcodeBackfillLastFinished || '尚无',
      hint: c.zipcodeBackfillEnabled ? '每日批处理已启用' : '定时已关闭',
    },
    {
      label: 'DPS 运单同步', enabled: c.dpsShipmentSyncEnabled,
      value: c.dpsShipmentSyncLastFinished || '尚无',
      hint: c.dpsShipmentSyncEnabled
        ? `已启用 · ${c.dpsShipmentSyncTransitTimeStartEffective ?? ''} ~ ${c.dpsShipmentSyncTransitTimeEndEffective ?? ''}`
        : '定时已关闭',
    },
    {
      label: '异常跟进扫描', enabled: c.exceptionFollowupEnabled,
      value: c.exceptionFollowupLastFinished || '尚无',
      hint: c.exceptionFollowupEnabled ? '每日批处理已启用' : '定时已关闭',
    },
  ]
})

onMounted(load)
</script>

<template>
  <div class="schedule-page scrollbar-subtle flex h-full min-h-0 w-full flex-col gap-2 overflow-y-auto">
    <div class="flex shrink-0 items-center justify-between gap-2">
      <h2 class="page-h2">计划任务</h2>
      <NTag v-if="overview" size="small" :bordered="false" :type="overview.config.schedulerActive ? 'success' : 'default'"
        :title="`启动后 ${overview.config.initialDelaySec} 秒首次检查，每 ${overview.config.pollIntervalSec ?? 60} 秒轮询`">
        {{ overview.config.schedulerActive ? '调度已启用' : '调度已关闭' }}
      </NTag>
      <NButton class="ml-auto" size="small" :loading="loading" @click="load">
        <template #icon><RefreshCw :size="14" /></template>刷新
      </NButton>
    </div>

    <NSpin :show="loading">
      <div v-if="error" class="panel px-4 py-6 text-sm text-red-400">{{ error }}</div>
      <template v-else-if="overview">
        <div class="task-cards grid grid-cols-2 gap-2">
          <article v-for="card in statusCards" :key="card.label" class="panel min-w-0 px-3 py-2.5">
            <div class="flex items-center gap-1.5 text-xs text-[var(--color-muted)]">
              <span class="size-1.5 shrink-0 rounded-full" :class="card.enabled ? 'bg-emerald-500' : 'bg-zinc-400'"
                :title="card.enabled ? '定时已启用' : '定时已关闭'"></span>
              {{ card.label }}
            </div>
            <p class="my-1 text-sm font-semibold tabular-nums" :title="'上次完成：' + card.value">
              {{ card.value === '尚无' ? '暂无记录' : card.value.replace(/^[0-9]{4}-/, '').replace(/:(\d{2}):(\d{2})$/, ':$1') }}
            </p>
            <p class="truncate text-xs text-[var(--color-muted)]" :title="card.hint">{{ card.hint }}</p>
          </article>
        </div>

        <section class="panel mt-2 space-y-2 px-3 py-2">
          <details id="daily-sync" :open="showDaily || dailyActive || dailyResume || !!dailyStatusError">
            <summary class="daily-head flex cursor-pointer flex-wrap items-center gap-2 text-sm font-semibold">
              <Activity :size="16" class="text-[var(--color-accent-text)]" />每日同步
              <span class="ml-2 font-normal text-[var(--color-muted)]">{{ dailyConfigured ? '授权已配置' : '尚未配置授权' }}</span>
              <NTag v-if="showNextSteps" size="small" type="info" :bordered="false">
                {{ dailyResume ? '续跑' : '下一轮' }} · {{ nextSteps.length }} 步
              </NTag>
              <NTag v-if="dailyRun" class="ml-2" size="small" :bordered="false" :type="dailyActive ? 'info' : dailyResume ? 'warning' : dailyRun.status === 'done' ? 'success' : 'default'">
                {{ !dailyActive && !dailyResume ? '上轮' : '' }}{{ dailyLabels[dailyRun.status] || (dailyRun.status === 'closed' ? '已结束' : dailyRun.status) }}
              </NTag>
              <span v-if="dailyRun?.steps.length" class="ml-auto flex items-center gap-2 text-xs font-normal tabular-nums text-[var(--color-muted)]">
                <span v-if="!dailyActive && !dailyResume">上轮完成</span>
                <progress v-else class="h-1.5 w-24 accent-violet-500" :max="dailyRun.steps.length" :value="finishedSteps" aria-label="每日同步完成进度"></progress>
                {{ finishedSteps }}/{{ dailyRun.steps.length }}
              </span>
              <ChevronDown :size="16" class="daily-chevron" :class="{ 'ml-auto': !dailyRun?.steps.length }" />
            </summary>
            <div class="mt-3 space-y-2">
              <NInput size="small" v-model:value="dailyAuthorization" type="password" show-password-on="click"
                :disabled="dailyActive || dailyStarting" :maxlength="16384" autocomplete="off"
                :placeholder="dailyConfigured ? '粘贴新 Authorization；留空沿用已保存授权' : '粘贴 DPS Authorization'"
                aria-label="DPS Authorization" />
              <NSpace align="center" wrap>
                <NButton size="small" type="primary" :loading="dailyStarting" :disabled="!dailyLoaded || !!dailyStatusError || dailyActive || (!dailyConfigured && !dailyAuthorization.trim())"
                  @click="onStartDailySync">
                  {{ dailyActive ? '每日同步进行中' : dailyResume ? '保存并继续未完成同步' : '保存并开始每日同步' }}
                </NButton>
                <span class="text-xs text-[var(--color-muted)]">后台执行，离开页面不影响任务</span>
                <NPopconfirm v-if="dailyResume" @positive-click="onCloseDailySync">
                  <template #trigger><NButton size="small" :disabled="dailyStarting || !!dailyStatusError">结束本轮并保留结果</NButton></template>
                  结束后仍保留未完成及失败结果，不会标记为全部成功。确认后可以开始新一轮同步。
                </NPopconfirm>
              </NSpace>
              <p v-if="dailyStatusError" role="alert" class="text-xs text-red-500">{{ dailyStatusError }}</p>

              <ol v-if="showNextSteps" class="flex flex-wrap gap-2 text-xs" aria-label="下一轮同步步骤">
                <li v-for="(step, index) in nextSteps" :key="step.key" class="rounded-md px-2 py-1"
                  :class="dailyRun && !dailyRun.steps.some(old => old.key === step.key)
                    ? 'bg-violet-500/10 font-medium text-[var(--color-accent-text)]'
                    : 'bg-zinc-500/5 text-[var(--color-fg-secondary)]'">
                  {{ index + 1 }}. {{ step.label }}
                </li>
              </ol>
              <template v-if="dailyRun">
                <p role="status" aria-live="polite" class="text-xs">{{ dailyRun.message }}</p>
                <p class="text-xs text-[var(--color-muted)]">{{ dailyActive || dailyResume ? '本轮' : '上轮' }}前三步运单日期范围：{{ dailyRun.start }} 至 {{ dailyRun.end }}（续跑沿用本轮范围）</p>
                <details v-if="dailyRun.steps.length" :open="showDaily" class="text-xs">
                  <summary class="cursor-pointer text-[var(--color-accent-text)]">
                    {{ dailyActive || dailyResume ? '本轮步骤' : '上轮结果' }} · 已完成 {{ finishedSteps }}/{{ dailyRun.steps.length }}
                  </summary>
                <ol class="step-list mt-2 grid gap-2">
                  <li v-for="(step, index) in dailyRun.steps" :key="step.key" class="min-w-0 rounded-lg border border-[var(--color-border)] px-3 py-2"
                    :class="{ 'col-span-full': step.scheduleChanges?.length, 'bg-violet-500/5': step.status === 'running' }">
                    <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span>{{ index + 1 }}. {{ step.label }}</span>
                      <NTag size="small" :bordered="false" :type="step.status === 'done' ? 'success' : step.status === 'partial' ? 'warning' : step.status === 'running' ? 'info' : 'default'">{{ dailyLabels[step.status] }}</NTag>
                    </div>
                    <p v-if="step.message" class="mt-1 text-xs break-all text-[var(--color-muted)]">{{ step.key === 'carrier' ? displayCarrier(step.message) : step.message }}</p>
                    <p v-if="step.candidateCount != null" class="mt-1 text-xs text-[var(--color-muted)]">本阶段候选 {{ step.candidateCount }}，已处理 {{ step.completedCount }}，待处理 {{ step.pendingCount }}</p>
                    <div v-if="step.scheduleChanges?.length" class="mt-2 max-h-72 overflow-auto">
                      <table class="w-full text-left text-xs">
                        <thead class="sticky top-0 bg-[var(--color-panel)] text-secondary">
                          <tr>
                            <th scope="col" class="p-2">航次 / 挂靠</th>
                            <th v-for="column in scheduleDateColumns" :key="column.key" scope="col" class="whitespace-nowrap p-2">{{ column.label }}</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr v-for="change in step.scheduleChanges" :key="change.key.join('/')" class="border-t border-[var(--color-border)]">
                            <td class="min-w-40 p-2 align-top">
                              <div class="font-medium">{{ change.voyage }}</div>
                              <div class="text-secondary">{{ change.origin }} → {{ change.destination }}</div>
                            </td>
                            <td v-for="column in scheduleDateColumns" :key="column.key" class="whitespace-nowrap p-2 align-top tabular-nums">
                              <div class="text-secondary">旧 {{ change.before[column.key] || '—' }}</div>
                              <div :class="{ 'font-semibold text-[var(--tag-teal-fg)]': change.after[column.key] !== change.before[column.key] }">
                                新 {{ change.after[column.key] || '—' }}
                              </div>
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </li>
                </ol>
                </details>
              </template>
            </div>
          </details>
          <div v-if="dailyRun?.steps.some(issueCount)" class="flex flex-wrap gap-2">
            <NButton v-for="step in dailyRun.steps.filter(issueCount)" :key="step.key"
              size="small" type="warning" secondary @click="openStepIssues(step)">
              {{ step.label }} · {{ issueCount(step) }} 条异常 ›
            </NButton>
          </div>
          <div class="flex flex-wrap items-center gap-2 border-t border-[var(--color-border)] pt-2 text-xs">
            <strong>新一轮同步范围</strong>
            <NSpace align="center" wrap>
              <span class="text-xs text-[var(--color-fg-secondary)]">开始日期</span>
              <NDatePicker
                v-model:value="dpsTransitTimeStartTs"
                type="date"
                size="small"
                clearable
                class="w-40"
                placeholder="默认当月首日"
              />
              <span class="text-xs text-[var(--color-fg-secondary)]">结束日期</span>
              <NDatePicker
                v-model:value="dpsTransitTimeEndTs"
                type="date"
                size="small"
                clearable
                class="w-40"
                placeholder="默认当月末日"
              />

            </NSpace>
            <span class="text-[var(--color-muted)]">在途按发运时间，提货中和已入仓按下单时间。续跑沿用原范围。</span>
          </div>
        </section>

        <div class="panel mt-2 px-3 pb-3">
          <nav class="flex gap-4 overflow-x-auto border-b border-[var(--color-border)]" aria-label="计划任务视图">
            <button v-for="item in panels" :key="item.id" type="button" class="panel-choice"
              :aria-pressed="panel === item.id" @click="panel = item.id">
              <component :is="item.icon" :size="15" />{{ item.label }}
              <span v-if="item.id === 'records'" class="text-xs tabular-nums">{{ jobsTotal }}</span>
            </button>
          </nav>
        <section v-show="panel === 'settings'">
          <div class="my-3 flex items-center justify-between gap-2">
            <span class="text-xs text-[var(--color-muted)]">保存后立即生效，后台每 60 秒检查一次。</span>
            <NButton size="small" type="primary" :loading="saving" @click="onSave">保存配置</NButton>
          </div>
          <NForm label-placement="left" label-width="120" size="small">
            <NFormItem label="运单大状态">
              <NSpace align="center">
                <NSwitch v-model:value="form.internalEnabled" />
                <span class="text-xs text-[var(--color-muted)]">启用定时</span>
                <span class="text-xs text-[var(--color-fg-secondary)]">间隔（小时）</span>
                <NInputNumber
                  v-model:value="form.internalIntervalHours"
                  :min="0.25"
                  :max="168"
                  :step="0.5"
                  :disabled="!form.internalEnabled"
                  class="w-28"
                />
                <NButton size="tiny" :loading="runningInternal" @click="onRunInternal">
                  立即执行
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="承运商轨迹">
              <NSpace align="center">
                <NSwitch v-model:value="form.carrierEnabled" />
                <span class="text-xs text-[var(--color-muted)]">启用定时</span>
                <span class="text-xs text-[var(--color-fg-secondary)]">间隔（小时）</span>
                <NInputNumber
                  v-model:value="form.carrierIntervalHours"
                  :min="0.25"
                  :max="168"
                  :step="0.5"
                  :disabled="!form.carrierEnabled"
                  class="w-28"
                />
                <NButton size="tiny" :loading="runningCarrier" @click="onRunCarrier">
                  立即执行
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="分组自动归档">
              <NSpace align="center">
                <NSwitch v-model:value="form.groupAutoArchiveEnabled" />
                <span class="text-xs text-[var(--color-muted)]">每日批处理（约 24 小时）</span>
                <NButton size="tiny" :loading="runningGroupArchive" @click="onRunGroupArchive">
                  立即执行
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="邮编回写">
              <NSpace align="center">
                <NSwitch v-model:value="form.zipcodeBackfillEnabled" />
                <span class="text-xs text-[var(--color-muted)]">每日批处理（约 24 小时）</span>
                <NButton size="tiny" :loading="runningZipcodeBackfill" @click="onRunZipcodeBackfill">
                  立即执行
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="异常跟进提醒">
              <NSpace align="center">
                <NSwitch v-model:value="form.exceptionFollowupEnabled" />
                <span class="text-xs text-[var(--color-muted)]">每日批处理（约 24 小时，默认关闭）</span>
                <NButton size="tiny" :loading="runningExceptionFollowup" @click="onRunExceptionFollowup">
                  立即执行
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="明细状态同步">
              <NSpace align="center">
                <span class="text-xs text-[var(--color-muted)]">
                  更新有 DPS 运单 ID 的运单，跳过已签收和已取消
                </span>
                <NButton
                  size="tiny"
                  :loading="runningDpsRouteStatusSync"
                  @click="onRunDpsRouteStatusSync"
                >
                  更新未签收明细
                </NButton>
              </NSpace>
            </NFormItem>
            <NFormItem label="DPS 运单同步">
              <NSpace vertical :size="8" class="w-full max-w-3xl">

                <NSpace align="center" wrap>
                  <NButton
                    size="small"
                    type="primary"
                    :loading="runningDpsShipmentSyncAll"
                    :disabled="
                      runningDpsShipmentSync ||
                      runningDpsShipmentSyncPickup ||
                      runningDpsShipmentSyncWarehoused
                    "
                    title="依次执行提货中、已入仓、在途"
                    @click="onRunDpsShipmentSyncAll"
                  >
                    依次同步全部
                  </NButton>
                  <span class="text-xs text-[var(--color-muted)]">
                    提货中 → 已入仓 → 在途
                  </span>
                </NSpace>
                <NSpace align="center" wrap>
                  <NSwitch v-model:value="form.dpsShipmentSyncEnabled" />
                  <span class="text-xs text-[var(--color-muted)]">在途 queryByPerson</span>
                  <NButton
                    size="tiny"
                    :loading="runningDpsShipmentSync"
                    :disabled="runningDpsShipmentSyncAll"
                    @click="onRunDpsShipmentSync"
                  >
                    立即执行
                  </NButton>
                </NSpace>
                <NSpace align="center" wrap>
                  <NSwitch v-model:value="form.dpsShipmentSyncPickupEnabled" />
                  <span class="text-xs text-[var(--color-muted)]">提货中 queryByPerson_pickup</span>
                  <NButton
                    size="tiny"
                    :loading="runningDpsShipmentSyncPickup"
                    :disabled="runningDpsShipmentSyncAll"
                    @click="onRunDpsShipmentSyncPickup"
                  >
                    立即执行
                  </NButton>
                </NSpace>
                <NSpace align="center" wrap>
                  <NSwitch v-model:value="form.dpsShipmentSyncWarehousedEnabled" />
                  <span class="text-xs text-[var(--color-muted)]">已入仓 queryByPerson_warehoused</span>
                  <NButton
                    size="tiny"
                    :loading="runningDpsShipmentSyncWarehoused"
                    :disabled="runningDpsShipmentSyncAll"
                    @click="onRunDpsShipmentSyncWarehoused"
                  >
                    立即执行
                  </NButton>
                </NSpace>
                <p class="text-[10px] text-[var(--color-muted)]">
                  三项均为每日批处理（约 24 小时，默认关闭）。在途用发运时间 transitTimeDateRange；提货中/已入仓用下单时间
                  orderTime（日期控件共用）。
                </p>

              </NSpace>
            </NFormItem>
            <NFormItem v-if="isModuleEnabled(ORDER_FLOW_MODULE)" label="订单流转">
              <OrderFlowSyncControl />
            </NFormItem>
            <NFormItem label="启动延迟">
              <NSpace align="center">
                <NInputNumber
                  v-model:value="form.initialDelaySec"
                  :min="0"
                  :max="86400"
                  :step="10"
                  class="w-28"
                />
                <span class="text-xs text-[var(--color-muted)]">秒（仅后端进程启动后首次检查）</span>
              </NSpace>
            </NFormItem>
          </NForm>
        </section>

        <section v-show="panel === 'help'">
          <div class="mt-3 space-y-3">
            <article
              v-for="task in overview.tasks"
              :key="task.id"
              class="rounded-lg border border-[var(--color-border)] bg-[var(--color-btn-ghost-bg)] px-4 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium text-[var(--color-fg-emphasis)]">{{ task.name }}</span>
                <NTag size="small" :bordered="false" type="info">{{ task.schedule }}</NTag>
              </div>
              <p class="mt-2 text-xs leading-relaxed text-[var(--color-fg-secondary)]">{{ task.description }}</p>
            </article>
          </div>
          <p
            v-if="overview.config.scriptPath"
            class="mt-3 font-mono text-[10px] text-[var(--color-fg-secondary)] break-all"
          >
            外部计划任务脚本：{{ overview.config.scriptPath }}
          </p>
        </section>

        <section v-show="panel === 'records'">
          <div class="my-2 flex items-center gap-2">
            <span class="text-xs text-[var(--color-muted)]">任务类型</span>
            <NSelect
              v-model:value="jobSourceFilter"
              :options="jobSourceOptions"
              size="small"
              style="width: 10rem"
              placeholder="全部类型"
              clearable
              @update:value="onJobSourceChange"
            />
          </div>
          <NDataTable
            :columns="columns"
            :data="jobs"
            :bordered="false"
            size="small"
            :scroll-x="960"
            class="min-h-[200px]"
          />
          <div class="mt-3 flex justify-end">
            <NPagination
              v-model:page="page"
              :page-size="pageSize"
              :item-count="jobsTotal"
              size="small"
              @update:page="onPageChange"
            />
          </div>
        </section>
        </div>
      </template>
    </NSpin>
    <SyncIssueDrawer ref="issueDrawer" />
  </div>
</template>

<style scoped>
.schedule-page { container-type: inline-size; }
.daily-head::-webkit-details-marker { display: none; }
details[open] .daily-chevron { transform: rotate(180deg); }
.panel-choice {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 2px;
  white-space: nowrap;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-muted);
  border-bottom: 2px solid transparent;
  cursor: pointer;
}
.panel-choice:hover, .panel-choice[aria-pressed="true"] { color: var(--color-accent-text); }
.panel-choice[aria-pressed="true"] { border-color: currentColor; font-weight: 600; }
@container (min-width: 36rem) {
  .task-cards { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .step-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container (min-width: 60rem) {
  .task-cards { grid-template-columns: repeat(6, minmax(0, 1fr)); }
  .step-list { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
</style>
