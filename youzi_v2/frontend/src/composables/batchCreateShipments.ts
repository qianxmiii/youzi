import { ref } from 'vue'
import { api } from '@/api/client'
import { startTask, finishTask, type TaskRow } from './useRunningTasks'

export const batchCreating = ref(false)
export const batchKinds = [
  { kind: 'created', label: '新增成功', tone: 'success' },
  { kind: 'existing', label: '已存在', tone: undefined },
  { kind: 'failed', label: '同步失败', tone: 'warning' },
] as const

export function parseBatchNos(text: string) {
  const tokens = text.split(/[\s,，;；、]+/).filter(Boolean).map(no => no.toUpperCase())
  const nos = [...new Set(tokens)]
  return { nos, duplicates: tokens.length - nos.length, invalid: nos.filter(no => !/^[A-Z0-9][A-Z0-9_-]{0,63}$/.test(no)) }
}

export async function batchCreateShipments(nos: string[], existing: Set<string>) {
  const task = startTask('批量新增并同步运单')
  batchCreating.value = true
  task.resultKind = 'batch-create'
  const results = new Map<string, TaskRow>()
  for (const shipmentNo of existing) {
    results.set(shipmentNo, { shipmentNo, kind: 'existing', message: '已存在，跳过' })
  }
  const pending = nos.filter(no => !existing.has(no))
  try {
    for (let i = 0; i < pending.length; i += 50) {
      task.progress = results.size / nos.length * 100
      task.message = `正在同步 DPS · 已处理 ${results.size}/${nos.length}`
      const shipmentNos = pending.slice(i, i + 50)
      const rows = await api<TaskRow[]>('/api/v1/shipments/batch-create', {
        method: 'POST', body: { shipmentNos }, retry: 0,
      })
      for (const row of rows) results.set(row.shipmentNo, row)
    }
  } catch (error) {
    const reason = error instanceof Error ? error.message : '请求未完成'
    for (const shipmentNo of pending) {
      if (!results.has(shipmentNo)) results.set(shipmentNo, { shipmentNo, kind: 'failed', message: `未确认或未执行，可重试 · ${reason}` })
    }
  } finally {
    batchCreating.value = false
    const rows = nos.map(shipmentNo => results.get(shipmentNo) ?? { shipmentNo, kind: 'failed', message: '未返回结果' })
    task.rows = rows
    task.stats = batchKinds.map(({ kind, label, tone }) => ({ label, tone, value: rows.filter(r => r.kind === kind).length }))
    task.message = task.stats.map(s => `${s.label} ${s.value}`).join(' · ')
    task.details = [task.message, ...rows.map(r => `${r.shipmentNo} · ${r.message}`)].join('\n')
    task.progress = 100
    finishTask(task, rows.some(row => row.kind === 'failed'))
  }
  return task
}
