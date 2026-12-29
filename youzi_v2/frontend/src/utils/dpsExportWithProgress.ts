import { startTask, finishTask } from '@/composables/useRunningTasks'
import { api } from '@/api/client'
import { parseDownloadFilename, readBlobApiError } from '@/api/shipments'

export type DpsExportJobType =
  | 'cargo'
  | 'mark'
  | 'markSplit'
  | 'markRename'
  | 'markSelf'
  | 'markSelfNoBarcode'
  | 'packinglist'
  | 'warehouseform'
  | 'warehouseEntry'
  | 'warehouseEntryPdf'

export interface DpsExportJobStatus {
  id: string
  status: string
  progress: number
  message: string
  filename?: string | null
  done: boolean
  failed: boolean
  error?: string | null
}

const POLL_MS = 450

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export async function runDpsExportJob(
  exportType: DpsExportJobType,
  shipmentIds: string[],
  options: {
    splitSpec?: string
    renameFields?: string[]
    renameSeparator?: string
    renameFolder?: string
    renameCountryLang?: 'en' | 'zh'
    save: (blob: Blob, filename: string) => Promise<string>
    onProgress: (status: DpsExportJobStatus) => void
  },
): Promise<void> {
  const task = startTask(`导出 ${DPS_EXPORT_TITLES[exportType]}`)
  try {
    const { jobId } = await api<{ jobId: string }>('/api/v1/shipments/dps-export-jobs', {
      method: 'POST',
      body: {
        exportType,
        ids: shipmentIds,
        ...(options.splitSpec?.trim() ? { splitSpec: options.splitSpec.trim() } : {}),
        ...(options.renameFields?.length ? { renameFields: options.renameFields } : {}),
        ...(options.renameSeparator ? { renameSeparator: options.renameSeparator } : {}),
        ...(options.renameFolder ? { renameFolder: options.renameFolder } : {}),
        ...(options.renameCountryLang ? { renameCountryLang: options.renameCountryLang } : {}),
      },
    })

    for (;;) {
      const status = await api<DpsExportJobStatus>(
        `/api/v1/shipments/dps-export-jobs/${encodeURIComponent(jobId)}`,
      )
      task.progress = status.progress
      task.message = status.message
      options.onProgress(status)
      if (status.failed) {
        throw new Error(status.error?.trim() || status.message || '导出失败')
      }
      if (status.done) {
        const response = await api.raw<Blob, 'blob'>(
          `/api/v1/shipments/dps-export-jobs/${encodeURIComponent(jobId)}/download`,
          {
            method: 'GET',
            responseType: 'blob',
            timeout: 600_000,
          },
        ).catch(e => readBlobApiError(e, '下载导出文件失败'))
        const blob = response._data as Blob
        const filename =
          parseDownloadFilename(response.headers.get('content-disposition')) ||
          status.filename ||
          'download.bin'
        task.message = await options.save(blob, filename)
        finishTask(task)
        return
      }
      await sleep(POLL_MS)
    }
  } catch (error) {
    task.message = error instanceof Error ? error.message : '导出失败'
    finishTask(task, true)
    throw error
  }
}

export const DPS_EXPORT_TITLES: Record<DpsExportJobType, string> = {
  cargo: '货箱数据',
  mark: '唛头',
  markSplit: '唛头（拆分）',
  markRename: '唛头（重命名）',
  markSelf: '唛头（自生成）',
  markSelfNoBarcode: '唛头（自生成·无条形码）',
  packinglist: '箱单发票',
  warehouseform: '排仓单',
  warehouseEntry: '进仓单',
  warehouseEntryPdf: '进仓单（PDF）',
}
