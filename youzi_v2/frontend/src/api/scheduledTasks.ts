import { api } from '@/api/client'
import type { ShipmentDpsRouteStatusSyncResult } from '@/api/shipments'
import type {
  GroupAutoArchiveRunResult,
  ScheduledSyncRunResult,
  ScheduledSyncSettingsUpdate,
  ScheduledTaskConfig,
  ScheduledTaskOverview,
  TrackingSyncJobListResponse,
  ZipcodeBackfillRunResult,
  ShipmentDpsSyncRunRequest,
  ShipmentDpsSyncRunResult,
  ShipmentDpsSyncAllRunResult,
  ExceptionFollowupRunResult,
} from '@/types/scheduledTasks'

export async function getScheduledTasksOverview(): Promise<ScheduledTaskOverview> {
  return api<ScheduledTaskOverview>('/api/v1/scheduled-tasks/overview')
}

export async function updateScheduledTasksSettings(
  body: ScheduledSyncSettingsUpdate,
): Promise<ScheduledTaskConfig> {
  return api<ScheduledTaskConfig>('/api/v1/scheduled-tasks/settings', {
    method: 'PUT',
    body: JSON.stringify(body),
  })
}

export async function listScheduledTaskJobs(params?: {
  source?: string
  limit?: number
  offset?: number
}): Promise<TrackingSyncJobListResponse> {
  const q = new URLSearchParams()
  if (params?.source) q.set('source', params.source)
  if (params?.limit != null) q.set('limit', String(params.limit))
  if (params?.offset != null) q.set('offset', String(params.offset))
  const suffix = q.toString() ? `?${q}` : ''
  return api<TrackingSyncJobListResponse>(`/api/v1/scheduled-tasks/jobs${suffix}`)
}

export async function runScheduledInternalSync(): Promise<ScheduledSyncRunResult> {
  return api<ScheduledSyncRunResult>('/api/v1/scheduled-tasks/run-internal-sync', {
    method: 'POST',
  })
}

export async function runScheduledCarrierSync(): Promise<ScheduledSyncRunResult> {
  return api<ScheduledSyncRunResult>('/api/v1/scheduled-tasks/run-carrier-sync', {
    method: 'POST',
  })
}

export async function runScheduledTrackingSync(): Promise<ScheduledSyncRunResult> {
  return api<ScheduledSyncRunResult>('/api/v1/scheduled-tasks/run-tracking-sync', {
    method: 'POST',
  })
}

export async function runGroupAutoArchive(): Promise<GroupAutoArchiveRunResult> {
  return api<GroupAutoArchiveRunResult>('/api/v1/scheduled-tasks/run-group-auto-archive', {
    method: 'POST',
  })
}

export async function runZipcodeBackfill(): Promise<ZipcodeBackfillRunResult> {
  return api<ZipcodeBackfillRunResult>('/api/v1/scheduled-tasks/run-zipcode-backfill', {
    method: 'POST',
  })
}

export async function runExceptionFollowup(): Promise<ExceptionFollowupRunResult> {
  return api<ExceptionFollowupRunResult>('/api/v1/scheduled-tasks/run-exception-followup', {
    method: 'POST',
  })
}

export async function runDpsShipmentSync(
  body?: ShipmentDpsSyncRunRequest,
): Promise<ShipmentDpsSyncRunResult> {
  return api<ShipmentDpsSyncRunResult>('/api/v1/scheduled-tasks/run-dps-shipment-sync', {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
}

export async function runDpsShipmentSyncPickup(
  body?: ShipmentDpsSyncRunRequest,
): Promise<ShipmentDpsSyncRunResult> {
  return api<ShipmentDpsSyncRunResult>(
    '/api/v1/scheduled-tasks/run-dps-shipment-sync-pickup',
    {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
    },
  )
}

export async function runDpsShipmentSyncWarehoused(
  body?: ShipmentDpsSyncRunRequest,
): Promise<ShipmentDpsSyncRunResult> {
  return api<ShipmentDpsSyncRunResult>(
    '/api/v1/scheduled-tasks/run-dps-shipment-sync-warehoused',
    {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
    },
  )
}

/** 依次同步提货中、已入仓、在途 */
export async function runDpsShipmentSyncAll(
  body?: ShipmentDpsSyncRunRequest,
): Promise<ShipmentDpsSyncAllRunResult> {
  return api<ShipmentDpsSyncAllRunResult>(
    '/api/v1/scheduled-tasks/run-dps-shipment-sync-all',
    {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
      timeout: 600_000,
    },
  )
}

/** 批量更新未签收运单的明细状态 */
export async function runDpsRouteStatusSync(): Promise<ShipmentDpsRouteStatusSyncResult> {
  return api<ShipmentDpsRouteStatusSyncResult>(
    '/api/v1/scheduled-tasks/run-dps-route-status-sync',
    {
      method: 'POST',
      timeout: 600_000,
    },
  )
}
