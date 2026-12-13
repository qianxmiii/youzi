import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { getDailySync, startDailySync, closeDailySync, type DailySyncRun } from '@/api/dailySync'
import { observeServerRun } from '@/composables/useWorkspaceRefresh'
import { loadTaskHistory } from '@/composables/useRunningTasks'

const dailyConfigured = ref(false)
const dailyRun = ref<DailySyncRun | null>(null)
const nextSteps = ref<Pick<DailySyncRun['steps'][number], 'key' | 'label'>[]>([])
const dailyStarting = ref(false)
const dailyStatusError = ref('')
const dailyLoaded = ref(false)
const dailyActive = computed(() => ['queued', 'running'].includes(dailyRun.value?.status || ''))
const dailyResume = computed(() => !!dailyRun.value && !dailyActive.value && !['done', 'closed'].includes(dailyRun.value.status))
const finishedSteps = computed(() => dailyRun.value?.steps.filter(step => step.status === 'done').length ?? 0)
let timer: ReturnType<typeof setTimeout> | undefined
let revision = 0
let viewers = 0

function schedule() {
  clearTimeout(timer)
  if (viewers || dailyActive.value) {
    timer = setTimeout(refresh, dailyActive.value || dailyStatusError.value ? 3000 : 15000)
  }
}

async function refresh() {
  if (dailyStarting.value) return
  const token = ++revision
  try {
    const data = await getDailySync()
    if (token !== revision) return
    const wasActive = dailyActive.value
    dailyRun.value = data.run
    if (data.run && (wasActive || dailyActive.value)) observeServerRun(data.run.id, dailyActive.value)
    nextSteps.value = data.nextSteps ?? []
    dailyConfigured.value = data.configured
    dailyLoaded.value = true
    dailyStatusError.value = ''
  } catch {
    if (token === revision) dailyStatusError.value = '每日同步状态读取失败，请重试'
  } finally {
    if (token === revision) schedule()
  }
}

export function useDailySync() {
  const message = useMessage()
  let visible = false
  function enter() {
    if (visible) return
    visible = true
    if (++viewers === 1) void refresh()
  }
  function leave() {
    if (!visible) return
    visible = false
    if (--viewers === 0 && !dailyActive.value) clearTimeout(timer)
  }
  onMounted(enter)
  onActivated(enter)
  onDeactivated(leave)
  onUnmounted(leave)

  async function submit(options: { authorization?: string; start?: string | null; end?: string | null } = {}) {
    if (dailyStarting.value || dailyActive.value || !dailyLoaded.value || dailyStatusError.value) return false
    const resuming = dailyResume.value
    dailyStarting.value = true
    ++revision
    try {
      dailyRun.value = await startDailySync({
        ...options, authorization: options.authorization || '',
        resumeId: resuming ? dailyRun.value!.id : undefined,
      })
      observeServerRun(dailyRun.value.id, dailyActive.value)
      dailyConfigured.value = true
      message.success(resuming ? '已继续未完成同步' : '每日同步已启动')
      void loadTaskHistory()
      return true
    } catch (e) {
      const detail = (e as {data?: {detail?: string}}).data?.detail
      message.error(typeof detail === 'string' ? detail : '启动结果未确认，请查看任务状态')
      return false
    } finally {
      dailyStarting.value = false
      void refresh()
    }
  }

  async function onCloseDailySync() {
    if (!dailyRun.value || dailyStarting.value) return
    dailyStarting.value = true
    ++revision
    try {
      dailyRun.value = await closeDailySync(dailyRun.value.id)
      message.info('本轮已结束，未完成结果保留在任务历史中')
      void loadTaskHistory()
    } catch {
      message.error('结束本轮失败，请刷新状态后核对')
    } finally {
      dailyStarting.value = false
      void refresh()
    }
  }

  return {
    dailyRun, dailyConfigured, dailyStarting, dailyStatusError, dailyLoaded, dailyActive,
    dailyResume, finishedSteps, nextSteps, submit, onCloseDailySync, refresh,
  }
}
