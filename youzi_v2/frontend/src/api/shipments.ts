import { trackTask } from '@/composables/useRunningTasks'
import { api } from '@/api/client'
import type {
  Shipment,
  ShipmentBatchResult,
  ShipmentExceptionBatchResult,
  ShipmentExceptionEvent,
  ShipmentImportResult,
  ShipmentListResponse,
  ShipmentDpsSyncByOrderResult,
  ShipmentPayload,
} from '@/types/shipment'
import type {
  TrackingTimeCandidate,
  TrackingTimeRecalculateResult,
} from '@/types/trackingTimeWriteback'
import type {
  TrackingLogListResponse,
  TrackingSyncDailyStats,
  TrackingSyncResult,
} from '@/types/tracking'
import type {
  TrackingFreshnessBucket,
  TrackingFreshnessStats,
} from '@/utils/trackingFreshness'

import type { ShipmentGroupFilterOption } from '@/types/shipmentGroup'
import type {
  ShipmentDpsSyncAllRunResult,
  ShipmentDpsSyncRunResult,
} from '@/types/scheduledTasks'

export interface ShipmentCarrierFilterOption {
  code: string
  nameZh: string
}

export interface ShipmentChannelFilterOption {
  code: string
  nameZh: string
}

export interface SignedRoute {
  waybillId: string
  nodeTime: string
  nodeDesc: string
}

export function signDpsOrders(ids: string[], signedRoute?: SignedRoute) {
  return api<{ count: number; routesRefreshed: number; autoRouteCleanup?: 'deleted' | 'unverified' }>('/api/v1/shipments/sign', {
    method: 'POST', body: { ids, signedRoute }, retry: 0, timeout: 600_000,
  })
}

export interface ShipmentRouteStatusOption {
  code: string
  nameZh: string
  dpsStatus?: string
}

export interface ShipmentFilterOptions {
  customers: string[]
  carriers: ShipmentCarrierFilterOption[]
  carrierCodes: string[]
  supplierNames: string[]
  channels: ShipmentChannelFilterOption[]
  countryCodes: string[]
  channelCodes: string[]
  channelNameZhs: string[]
  channelCategories: string[]
  originWarehouseCodes: string[]
  statusCodes: string[]
  routeStatuses: ShipmentRouteStatusOption[]
  exceptionCodes: string[]
  exceptionTypes: { code: string; nameZh: string; phaseCategory?: string }[]
  groups: ShipmentGroupFilterOption[]
}

/** 仅发送有值的查询参数，避免 ofetch 序列化异常 */
export function buildShipmentListQuery(params: ListShipmentsParams): Record<string, string | string[]> {
  const q: Record<string, string | string[]> = {}
  if (params.commerceMarkIds?.length) q.commerceMarkIds = params.commerceMarkIds
  if (params.search?.trim()) q.search = params.search.trim()
  if (params.trackingSearch?.trim()) q.trackingSearch = params.trackingSearch.trim()
  if (params.shipmentNos?.length) q.shipmentNos = params.shipmentNos
  if (params.exactShipmentNos?.length) q.exactShipmentNos = params.exactShipmentNos
  if (params.containerNos?.length) q.containerNos = params.containerNos
  if (params.billNos?.length) q.billNos = params.billNos
  if (params.customerShipmentIds?.length) q.customerShipmentIds = params.customerShipmentIds
  if (params.customerNos?.length) q.customerNos = params.customerNos
  if (params.statusCode?.trim()) q.statusCode = params.statusCode.trim()
  if (params.routeStatus?.trim()) q.routeStatus = params.routeStatus.trim()
  if (params.paymentStatus?.trim()) q.paymentStatus = params.paymentStatus.trim()
  if (params.exceptionCode?.trim()) q.exceptionCode = params.exceptionCode.trim()
  if (params.hasException === true) q.hasException = 'true'
  if (params.hasException === false) q.hasException = 'false'
  if (params.customer?.trim()) q.customer = params.customer.trim()
  if (params.vipOnly === true) q.vipOnly = 'true'
  if (params.vipOnly === false) q.vipOnly = 'false'
  if (params.fclOnly === true) q.fclOnly = 'true'
  if (params.fclOnly === false) q.fclOnly = 'false'
  if (params.carrierCode?.trim()) q.carrierCode = params.carrierCode.trim()
  if (params.supplierName?.trim()) q.supplierName = params.supplierName.trim()
  if (params.countryCode?.trim()) q.countryCode = params.countryCode.trim()
  if (params.channelCode?.trim()) q.channelCode = params.channelCode.trim()
  if (params.channelNameZh?.trim()) q.channelNameZh = params.channelNameZh.trim()
  if (params.channelCategory?.trim()) q.channelCategory = params.channelCategory.trim()
  if (params.vesselVoyage?.trim()) q.vesselVoyage = params.vesselVoyage.trim()
  if (params.customerNo?.trim()) q.customerNo = params.customerNo.trim()
  if (params.destinationPortCode?.trim()) q.destinationPortCode = params.destinationPortCode.trim()
  if (params.originWarehouseCode?.trim()) q.originWarehouseCode = params.originWarehouseCode.trim()
  if (params.addressKeyword?.trim()) q.addressKeyword = params.addressKeyword.trim()
  if (params.timeField?.trim()) q.timeField = params.timeField.trim()
  if (params.timeFrom?.trim()) q.timeFrom = params.timeFrom.trim()
  if (params.timeTo?.trim()) q.timeTo = params.timeTo.trim()
  const dateKeys = [
    ['etdFrom', 'etdTo'],
    ['atdFrom', 'atdTo'],
    ['etaFrom', 'etaTo'],
    ['ataFrom', 'ataTo'],
    ['expectedDeliveryFrom', 'expectedDeliveryTo'],
    ['deliveredFrom', 'deliveredTo'],
    ['createdFrom', 'createdTo'],
    ['updatedFrom', 'updatedTo'],
  ] as const
  for (const [fromKey, toKey] of dateKeys) {
    const from = params[fromKey]?.trim()
    const to = params[toKey]?.trim()
    if (from) q[fromKey] = from
    if (to) q[toKey] = to
  }
  if (params.missingEtd) q.missingEtd = 'true'
  if (params.missingAtd) q.missingAtd = 'true'
  if (params.missingEta) q.missingEta = 'true'
  if (params.missingAta) q.missingAta = 'true'
  if (params.missingExpectedDelivery) q.missingExpectedDelivery = 'true'
  if (params.missingDelivered) q.missingDelivered = 'true'
  if (params.missingRouteStatus) q.missingRouteStatus = 'true'
  if (params.notDelivered) q.notDelivered = 'true'
  if (params.hasAta) q.hasAta = 'true'
  if (params.deliveryRisk?.trim()) q.deliveryRisk = params.deliveryRisk.trim()
  if (params.internalFreshness) q.internalFreshness = params.internalFreshness
  if (params.carrierFreshness) q.carrierFreshness = params.carrierFreshness
  if (params.carrierAheadOfInternal) q.carrierAheadOfInternal = 'true'
  if (params.pendingTrackingTimeReview) q.pendingTrackingTimeReview = 'true'
  if (params.minStaleDays != null && params.minStaleDays > 0) {
    q.minStaleDays = String(params.minStaleDays)
  }
  if (params.noTracking) q.noTracking = 'true'
  if (params.podStatus) q.podStatus = params.podStatus
  if (params.noZipcode) q.noZipcode = 'true'
  if (params.missingAmazonRefs) q.missingAmazonRefs = 'true'
  if (params.missingExpressNumber) q.missingExpressNumber = 'true'
  if (params.pendingTrackingRoute) q.pendingTrackingRoute = 'true'
  if (params.hasTrackingNumber) q.hasTrackingNumber = 'true'
  if (params.groupId?.trim()) q.groupId = params.groupId.trim()
  if (params.groupNo?.trim()) q.groupNo = params.groupNo.trim()
  if (params.ruleType?.trim()) q.ruleType = params.ruleType.trim()
  if (params.hasRule === true) q.hasRule = 'true'
  if (params.hasRule === false) q.hasRule = 'false'
  if (params.hasGroup === true) q.hasGroup = 'true'
  if (params.hasGroup === false) q.hasGroup = 'false'
  if (params.sortBy?.trim()) q.sortBy = params.sortBy.trim()
  if (params.sortOrder === 'asc' || params.sortOrder === 'desc') {
    q.sortOrder = params.sortOrder
  }
  if (params.limit != null) q.limit = String(params.limit)
  if (params.offset != null) q.offset = String(params.offset)
  if (params.workspace === 'preport' || params.workspace === 'transit') {
    q.workspace = params.workspace
  }
  return q
}

export interface ListShipmentsParams {
  commerceMarkIds?: string[]
  search?: string
  /** 在全部内部/承运商轨迹节点描述中模糊匹配 */
  trackingSearch?: string
  /** 批量精确查询（顶部多号搜索：运单/柜/提单/货件/客户编号等） */
  shipmentNos?: string[]
  /** 高级筛选：仅运单号精确 IN */
  exactShipmentNos?: string[]
  containerNos?: string[]
  billNos?: string[]
  customerShipmentIds?: string[]
  /** 高级筛选：客户编号批量精确 */
  customerNos?: string[]
  statusCode?: string
  routeStatus?: string
  paymentStatus?: string
  exceptionCode?: string
  hasException?: boolean
  customer?: string
  vipOnly?: boolean
  /** true=仅整柜（FC-整柜渠道或承运商整柜）；false=排除整柜 */
  fclOnly?: boolean
  carrierCode?: string
  /** 供应商精确匹配 */
  supplierName?: string
  countryCode?: string
  channelCode?: string
  channelNameZh?: string
  channelCategory?: string
  vesselVoyage?: string
  customerNo?: string
  destinationPortCode?: string
  originWarehouseCode?: string
  addressKeyword?: string
  timeField?: string
  timeFrom?: string
  timeTo?: string
  etdFrom?: string
  etdTo?: string
  atdFrom?: string
  atdTo?: string
  etaFrom?: string
  etaTo?: string
  ataFrom?: string
  ataTo?: string
  expectedDeliveryFrom?: string
  expectedDeliveryTo?: string
  deliveredFrom?: string
  deliveredTo?: string
  createdFrom?: string
  createdTo?: string
  updatedFrom?: string
  updatedTo?: string
  missingEtd?: boolean
  missingAtd?: boolean
  missingEta?: boolean
  missingAta?: boolean
  missingExpectedDelivery?: boolean
  missingDelivered?: boolean
  missingRouteStatus?: boolean
  notDelivered?: boolean
  hasAta?: boolean
  deliveryRisk?: string
  internalFreshness?: TrackingFreshnessBucket
  carrierFreshness?: TrackingFreshnessBucket
  carrierAheadOfInternal?: boolean
  pendingTrackingTimeReview?: boolean
  minStaleDays?: number
  noTracking?: boolean
  podStatus?: string
  noZipcode?: boolean
  missingAmazonRefs?: boolean
  missingExpressNumber?: boolean
  pendingTrackingRoute?: boolean
  hasTrackingNumber?: boolean
  groupId?: string
  groupNo?: string
  ruleType?: string
  hasRule?: boolean
  hasGroup?: boolean
  sortBy?: 'shipmentNo'
  sortOrder?: 'asc' | 'desc'
  limit?: number
  offset?: number
  /** 港前 preport / 在途 transit；与 DPS Status 工作台划分一致 */
  workspace?: 'preport' | 'transit'
}

export async function listShipments(params: ListShipmentsParams): Promise<ShipmentListResponse> {
  return api<ShipmentListResponse>('/api/v1/shipments', { query: buildShipmentListQuery(params) })
}

export async function getShipmentFilterOptions(): Promise<ShipmentFilterOptions> {
  return api<ShipmentFilterOptions>('/api/v1/shipments/filter-options')
}

export async function getTrackingFreshnessStats(): Promise<TrackingFreshnessStats> {
  return api<TrackingFreshnessStats>('/api/v1/shipments/tracking-freshness-stats')
}

export async function getShipmentTrackingLogs(
  shipmentId: string,
  params?: { limit?: number; offset?: number },
): Promise<TrackingLogListResponse> {
  return api<TrackingLogListResponse>(`/api/v1/shipments/${shipmentId}/tracking-logs`, {
    query: params,
  })
}

export interface ShipmentOperation {
  recordedAt: string
  action: string
  result: string
  fields: string | null
}

export function getShipmentOperations(id: string) {
  return api<{items: ShipmentOperation[]}>(`/api/v1/shipments/${encodeURIComponent(id)}/operations`)
}

export function checkShipmentPod(id: string) {
  return api<{ podStatus: NonNullable<Shipment['podStatus']> }>(`/api/v1/shipments/${encodeURIComponent(id)}/pod/check`, {
    method: 'POST', retry: 0, timeout: 90000,
  })
}

export async function downloadShipmentPod(id: string): Promise<Blob> {
  try {
    return await api<Blob, 'blob'>(`/api/v1/shipments/${encodeURIComponent(id)}/pod`, {
      responseType: 'blob', retry: 0, timeout: 90000,
    })
  } catch (e) {
    return readBlobApiError(e, 'POD 下载失败，请稍后重试')
  }
}

export function getShipmentTrackingMilestones(shipmentId: string) {
  return api<BillShipmentMilestones>(`/api/v1/shipments/${encodeURIComponent(shipmentId)}/tracking-milestones`)
}

export function deleteShipmentTrackingLog(shipmentId: string, logId: string) {
  return api<{ refreshed: boolean }>(
    `/api/v1/shipments/${encodeURIComponent(shipmentId)}/tracking-logs/${encodeURIComponent(logId)}`,
    { method: 'DELETE', retry: 0, timeout: 120_000 },
  )
}

export async function getShipmentCarrierTrackingLogs(
  shipmentId: string,
  params?: { limit?: number; offset?: number },
): Promise<TrackingLogListResponse> {
  return api<TrackingLogListResponse>(`/api/v1/shipments/${shipmentId}/carrier-tracking-logs`, {
    query: params,
  })
}

export async function getTrackingSyncDailyStats(
  source: 'internal' | 'carrier',
): Promise<TrackingSyncDailyStats> {
  return api<TrackingSyncDailyStats>('/api/v1/shipments/tracking-sync/daily-stats', {
    query: { source },
  })
}

export async function getShipment(id: string): Promise<Shipment> {
  return api<Shipment>(`/api/v1/shipments/${id}`)
}

export interface ShipmentOrderProduct {
  cnName: string
  enName: string
  ctns: number | null
}

/** 按运单 DPS waybillId 拉取产品（中文品名、英文品名、箱数） */
export async function getShipmentOrderProducts(id: string): Promise<ShipmentOrderProduct[]> {
  return api<ShipmentOrderProduct[]>(`/api/v1/shipments/${encodeURIComponent(id)}/order-products`)
}

export interface ProductCtnsCheckIssue {
  id: string
  shipmentNo: string
  shipmentCtns: number | null
  productCtns: number | null
  diff: number | null
  kind: 'mismatch' | 'error'
  message: string
}

export interface ProductCtnsCheckResult {
  matched: number
  checked: number
  issues: ProductCtnsCheckIssue[]
}

/** 核对勾选运单的产品箱数合计与运单件数，最多 50 票 */
async function checkShipmentProductCtnsRequest(ids: string[], taskId?: string): Promise<ProductCtnsCheckResult> {
  return api<ProductCtnsCheckResult>('/api/v1/shipments/check-order-product-ctns', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    body: { ids },
    timeout: 180_000,
  })
}

export async function createShipment(payload: ShipmentPayload): Promise<Shipment> {
  return api<Shipment>('/api/v1/shipments', { method: 'POST', body: payload })
}

export interface AmzPushResult {
  attempted: boolean
  ok: boolean
  skipped: boolean
  reason?: string | null
  message: string
  originPort?: string | null
  destinationPort?: string | null
  retryAfterSec?: number | null
  transportMode?: string | null
}

export type ShipmentUpdateResult = Shipment & { amzPush?: AmzPushResult }

export async function previewShipmentAmzPush(
  id: string,
  destPort?: string,
): Promise<AmzPushResult> {
  return api<AmzPushResult>(`/api/v1/shipments/${id}/amz-push-preview`, {
    query: destPort ? { destPort } : undefined,
  })
}

export function fillExpressNumber(id: string, trackingNumber: string, shipmentNo?: string) {
  return api('/api/v1/shipments/' + encodeURIComponent(id) + '/fill-express-number', {
    method: 'POST', body: { trackingNumber, shipmentNo }, retry: 0,
  })
}

export async function updateShipment(
  id: string,
  payload: Partial<ShipmentPayload> & {
    amzPushOriginPort?: string | null
    amzPushDestPort?: string | null
    pushAmzUpdate?: boolean
  },
): Promise<ShipmentUpdateResult> {
  const { shipmentNo: _sn, ...body } = payload
  return api<ShipmentUpdateResult>(`/api/v1/shipments/${id}`, { method: 'PUT', body })
}

export async function deleteShipment(id: string): Promise<void> {
  await api(`/api/v1/shipments/${id}`, { method: 'DELETE' })
}

export async function batchDeleteShipments(ids: string[]): Promise<ShipmentBatchResult> {
  return api<ShipmentBatchResult>('/api/v1/shipments/batch-delete', {
    method: 'POST',
    body: { ids },
  })
}

export async function batchUpdateShipments(
  ids: string[],
  updates: Partial<Omit<ShipmentPayload, 'shipmentNo'>>,
): Promise<ShipmentBatchResult> {
  return api<ShipmentBatchResult>('/api/v1/shipments/batch-update', {
    method: 'PATCH',
    body: { ids, updates },
  })
}

export type ShipmentRemarkMode = 'replace' | 'append'

export interface ShipmentRemarkResult {
  id: string
  shipmentNo: string
  status: 'success' | 'failed' | 'unknown'
  message: string
}

export async function updateShipmentRemarks(
  ids: string[],
  remark: string,
  taskId?: string,
  mode: ShipmentRemarkMode = 'replace',
): Promise<{ total: number; updated: number; failed: number; unknown?: number; remarkResults?: ShipmentRemarkResult[] }> {
  return api('/api/v1/shipment-remarks', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    body: { ids, remark, mode },
    timeout: mode === 'replace' ? 60_000 : undefined,
    retry: 0,
  })
}

export async function openShipmentExceptions(
  shipmentNos: string[],
  exceptionCode: string,
  options?: { note?: string; openedTime?: string },
): Promise<ShipmentExceptionBatchResult> {
  return api<ShipmentExceptionBatchResult>('/api/v1/shipments/exceptions/open', {
    method: 'POST',
    body: {
      shipmentNos,
      exceptionCode,
      note: options?.note,
      openedTime: options?.openedTime,
    },
  })
}

export async function closeShipmentExceptions(
  shipmentNos: string[],
  options?: { note?: string; closedTime?: string },
): Promise<ShipmentExceptionBatchResult> {
  return api<ShipmentExceptionBatchResult>('/api/v1/shipments/exceptions/close', {
    method: 'POST',
    body: {
      shipmentNos,
      note: options?.note,
      closedTime: options?.closedTime,
    },
  })
}

export async function getShipmentExceptionEvents(
  shipmentId: string,
  params?: { limit?: number; offset?: number },
): Promise<{ items: ShipmentExceptionEvent[]; total: number; limit: number; offset: number }> {
  return api(`/api/v1/shipments/${shipmentId}/exception-events`, { query: params })
}

const SHIPMENT_EXPORT_MAX = 10_000

export interface ShipmentExportColumn {
  field: string
  label: string
  locked?: boolean
  linkedTo?: string | null
  format?: ShipmentExportFormat | null
}

export type ShipmentExportFormat = 'country_name' | 'country_code' | 'date_long' | 'date_short' | 'product_zh' | 'product_en'

export interface ShipmentExportField {
  field: string
  label: string
  formats: ShipmentExportFormat[]
}

export interface ShipmentExportTemplate {
  id: string
  name: string
  columns: ShipmentExportColumn[]
  channelMappings?: ShipmentExportChannelMapping[]
}

export interface ShipmentExportChannelMapping {
  channelCode: string
  value: string
}

export interface ShipmentExportChannelOption {
  code: string
  name: string
}

export class UnmappedExportChannelsError extends Error {
  constructor(readonly channels: (ShipmentExportChannelOption & { count: number })[]) {
    super('有渠道未映射')
  }
}

export interface ShipmentExportPreview {
  templateName: string
  total: number
  customer: string | null
  headers: string[]
  rows: (string | number | boolean | null)[][]
  unmappedChannels: (ShipmentExportChannelOption & { count: number })[]
  blockReason: string | null
}

export function previewShipmentsExcel(params: ListShipmentsParams, templateId: string) {
  return api<ShipmentExportPreview>('/api/v1/shipments/export', {
    query: { ...buildShipmentListQuery(params), templateId, preview: 'true' },
  })
}

export function listShipmentExportTemplates() {
  return api<{
    fields: ShipmentExportField[]
    templates: ShipmentExportTemplate[]
    channels: ShipmentExportChannelOption[]
  }>('/api/v1/shipments/export-templates')
}

export function saveShipmentExportTemplate(template: Omit<ShipmentExportTemplate, 'id'> & { id?: string }) {
  return api<ShipmentExportTemplate>('/api/v1/shipments/export-templates', { method: 'POST', body: template })
}

export async function exportShipmentsExcel(
  params: ListShipmentsParams, templateId?: string, allowUnmappedChannels = false,
): Promise<Blob> {
  const q = buildShipmentListQuery({
    ...params,
    limit: Math.min(params.limit ?? SHIPMENT_EXPORT_MAX, SHIPMENT_EXPORT_MAX),
    offset: 0,
  })
  if (templateId) q.templateId = templateId
  if (allowUnmappedChannels) q.allowUnmappedChannels = 'true'
  try {
    return await api<Blob, 'blob'>('/api/v1/shipments/export', { query: q, responseType: 'blob' })
  } catch (error) {
    const response = error as { status?: number; data?: Blob }
    if (response.status === 409 && response.data instanceof Blob) {
      const body = await response.data.text().then((text) => JSON.parse(text)).catch(() => null)
      if (body?.detail?.code === 'unmapped_export_channels' && Array.isArray(body.detail.channels)) {
        throw new UnmappedExportChannelsError(body.detail.channels)
      }
    }
    return readBlobApiError(error, '导出运单失败')
  }
}

export async function importShipmentsExcel(file: File): Promise<ShipmentImportResult> {
  const form = new FormData()
  form.append('file', file)
  return api<ShipmentImportResult>('/api/v1/shipments/import', {
    method: 'POST',
    body: form,
  })
}

/** 同步内部路由轨迹 */
async function syncTrackingRequest(shipmentNos?: string[], taskId?: string, afterRouteAdd = false): Promise<TrackingSyncResult> {
  const body = afterRouteAdd ? { shipmentNos, afterRouteAdd } : shipmentNos?.length ? { shipmentNos } : undefined
  return api<TrackingSyncResult>('/api/v1/shipments/sync-tracking', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    body,
    timeout: 600_000,
  })
}

/** 同步承运商轨迹（全库仅转运中；指定单号可含已签收） */
async function syncCarrierTrackingRequest(shipmentNos?: string[], taskId?: string): Promise<TrackingSyncResult> {
  const body = shipmentNos?.length ? { shipmentNos } : undefined
  return api<TrackingSyncResult>('/api/v1/shipments/sync-carrier-tracking', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    body,
    timeout: 600_000,
  })
}

/** 从 DPS shipment_queryByOrder 按运单号更新选中运单 */
async function syncShipmentsFromDpsRequest(
  shipmentNos: string[],
  taskId?: string,
): Promise<ShipmentDpsSyncByOrderResult> {
  return api<ShipmentDpsSyncByOrderResult>('/api/v1/shipments/sync-from-dps', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    body: { shipmentNos },
    timeout: 600_000,
  })
}

/** 港前：按运单号更新全部已下单、提货中、已入仓 */
async function syncPreportShipmentsFromDpsRequest(taskId?: string): Promise<ShipmentDpsSyncByOrderResult> {
  return api<ShipmentDpsSyncByOrderResult>('/api/v1/shipments/sync-preport-from-dps', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    timeout: 600_000,
  })
}

/** 港前「同步今天」：当天范围内依次同步提货中、已入仓 */
async function syncTodayShipmentsFromDpsRequest(taskId?: string): Promise<ShipmentDpsSyncAllRunResult> {
  return api<ShipmentDpsSyncAllRunResult>('/api/v1/shipments/sync-today-from-dps', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    timeout: 600_000,
  })
}

/** 在途/港后「同步今天」：当天 transitTimeDateRange，仅 queryByPerson 在途 */
async function syncTodayTransitShipmentsFromDpsRequest(taskId?: string): Promise<ShipmentDpsSyncRunResult> {
  return api<ShipmentDpsSyncRunResult>('/api/v1/shipments/sync-today-transit-from-dps', {
    method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
    timeout: 600_000,
  })
}

export interface ShipmentDpsRouteStatusSyncResult {
  total: number
  updated: number
  unchanged: number
  empty: number
  failed: number
  notLocal?: number
  missingWaybillId: number
  missingWaybillIdNos?: string[]
  routeIssues?: { shipmentNo: string; message: string }[]
  customsExceptionOpened?: number
  customsExceptionClosed?: number
  errors?: string[]
}

/** 按 waybillId 拉取 DPS 明细，未指定时仅同步有 waybillId 的未签收运单。 */
export function parseDownloadFilename(disposition: string | null): string {
  if (!disposition) return '货箱数据.zip'
  const star = disposition.match(/filename\*=UTF-8''([^;]+)/i)
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1])
    } catch {
      return star[1]
    }
  }
  const plain = disposition.match(/filename="?([^";]+)"?/i)
  return plain?.[1] || '货箱数据.zip'
}

export async function readBlobApiError(e: unknown, fallback = '下载失败'): Promise<never> {
  const err = e as {
    data?: Blob
    response?: { _data?: Blob }
    message?: string
  }
  const blob =
    err?.data instanceof Blob
      ? err.data
      : err?.response?._data instanceof Blob
        ? err.response._data
        : null
  if (blob) {
    const text = await blob.text().catch(() => '')
    try {
      const parsed = JSON.parse(text) as { detail?: unknown }
      if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
        throw new Error(parsed.detail)
      }
    } catch (inner) {
      if (!(inner instanceof SyntaxError)) throw inner
    }
    if (text.trim()) {
      throw new Error(text.slice(0, 500))
    }
  }
  throw new Error(err?.message?.trim() || fallback)
}

async function downloadShipmentsDpsBlob(
  path: string,
  shipmentIds: string[],
  fallbackError: string,
): Promise<{ blob: Blob; filename: string }> {
  try {
    const response = await api.raw<Blob, 'blob'>(path, {
      method: 'POST',
      body: { ids: shipmentIds },
      responseType: 'blob',
      timeout: 600_000,
    })
    const blob = response._data as Blob
    const filename = parseDownloadFilename(response.headers.get('content-disposition'))
    return { blob, filename }
  } catch (e) {
    return readBlobApiError(e, fallbackError)
  }
}

/** DPS 货箱（dps_data_download）；单票 {单号}_data.ext，多票 zip */
export async function downloadShipmentsDpsCargoData(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-cargo-data',
    shipmentIds,
    '下载货箱数据失败',
  )
}

/** DPS 唛头（单票 dps_mark_download，多票 dps_batchmark_download） */
export async function downloadShipmentsDpsMarkData(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-mark-data',
    shipmentIds,
    '下载唛头失败',
  )
}

/** 单票唛头拆分；splitSpec 如「1 2 2」→ zip {运单号}_{总件数}ctns.zip */
export async function downloadShipmentsDpsMarkSplit(
  shipmentId: string,
  splitSpec: string,
): Promise<{ blob: Blob; filename: string }> {
  try {
    const response = await api.raw<Blob, 'blob'>(
      '/api/v1/shipments/download-dps-mark-data-split',
      {
        method: 'POST',
        body: { ids: [shipmentId], splitSpec: splitSpec.trim() },
        responseType: 'blob',
        timeout: 600_000,
      },
    )
    const blob = response._data as Blob
    const filename = parseDownloadFilename(response.headers.get('content-disposition'))
    return { blob, filename }
  } catch (e) {
    return readBlobApiError(e, '下载拆分唛头失败')
  }
}

/** DPS 箱单发票（dps_packinglist_download）；单票重命名为 {运单号}_箱单发票 */
export async function downloadShipmentsDpsPackinglist(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-packinglist',
    shipmentIds,
    '下载箱单发票失败',
  )
}

/** DPS 排仓单（dps_warehouseform_download）；?ids= 逗号拼接，后端超 50 自动分批 */
export async function downloadShipmentsDpsWarehouseform(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-warehouseform',
    shipmentIds,
    '下载排仓单失败',
  )
}

export interface ReceiveWarehouseEntryPreview {
  warehouseKey: string
  warehouseLabel: string
  address: string
  addressBlock: string
  shipmentCount: number
}

/** 进仓单下载前预览收货地址（config.dps_warehouse） */
export async function previewReceiveWarehouseEntry(
  shipmentIds: string[],
): Promise<ReceiveWarehouseEntryPreview> {
  return api<ReceiveWarehouseEntryPreview>(
    '/api/v1/shipments/receive-warehouse-entry-preview',
    {
      method: 'POST',
      body: { ids: shipmentIds },
    },
  )
}

/** DPS 进仓单；文件名 {N}票进仓单_{YYYYMMDD}，表头含收货地址 */
export async function downloadShipmentsDpsWarehouseEntry(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-warehouse-entry',
    shipmentIds,
    '下载进仓单失败',
  )
}

/** 进仓单 PDF；文件名 {N}票进仓单_{YYYYMMDD}.pdf */
export async function downloadShipmentsDpsWarehouseEntryPdf(
  shipmentIds: string[],
): Promise<{ blob: Blob; filename: string }> {
  return downloadShipmentsDpsBlob(
    '/api/v1/shipments/download-dps-warehouse-entry-pdf',
    shipmentIds,
    '下载进仓单 PDF 失败',
  )
}

async function syncShipmentsRouteStatusFromDpsRequest(
  shipmentNos?: string[],
  taskId?: string,
): Promise<ShipmentDpsRouteStatusSyncResult> {
  return api<ShipmentDpsRouteStatusSyncResult>(
    '/api/v1/shipments/sync-route-status-from-dps',
    {
      method: 'POST',
    headers: taskId ? { 'X-Youzi-Task-Id': taskId } : undefined,
      body: shipmentNos?.length ? { shipmentNos } : {},
      timeout: 600_000,
    },
  )
}

/** @deprecated 使用 syncTracking() */
export async function syncAllTracking(): Promise<TrackingSyncResult> {
  return syncTracking()
}

export interface ShipmentSubscribeBatchResult {
  total: number
  subscribed: number
  failed: number
  errors: Array<{ shipmentId: string; message: string }>
}

export interface ShipmentUnsubscribeBatchResult {
  total: number
  unsubscribed: number
}

export async function subscribeShipment(shipmentId: string): Promise<{ subscribed: boolean }> {
  return api(`/api/v1/shipments/${encodeURIComponent(shipmentId)}/subscribe`, {
    method: 'POST',
  })
}

export async function unsubscribeShipment(shipmentId: string): Promise<{ subscribed: boolean }> {
  return api(`/api/v1/shipments/${encodeURIComponent(shipmentId)}/subscribe`, {
    method: 'DELETE',
  })
}

export async function batchSubscribeShipments(
  ids: string[],
): Promise<ShipmentSubscribeBatchResult> {
  return api<ShipmentSubscribeBatchResult>('/api/v1/shipments/batch-subscribe', {
    method: 'POST',
    body: { ids },
  })
}

export async function batchUnsubscribeShipments(
  ids: string[],
): Promise<ShipmentUnsubscribeBatchResult> {
  return api<ShipmentUnsubscribeBatchResult>('/api/v1/shipments/batch-unsubscribe', {
    method: 'POST',
    body: { ids },
  })
}

export async function getShipmentTrackingTimeCandidates(
  shipmentId: string,
): Promise<{ items: TrackingTimeCandidate[] }> {
  return api(`/api/v1/shipments/${encodeURIComponent(shipmentId)}/tracking-time-candidates`)
}

export async function recalculateShipmentTrackingTimes(
  shipmentId: string,
): Promise<TrackingTimeRecalculateResult> {
  return api(`/api/v1/shipments/${encodeURIComponent(shipmentId)}/recalculate-tracking-times`, {
    method: 'POST',
  })
}

export function recalculatePendingCarrierDeliveries(): Promise<{
  checked: number
  filled: number
  matched: number
  conflicts: number
}> {
  return api('/api/v1/shipment-tracking-time-candidates/recalculate-carrier-deliveries', {
    method: 'POST',
  })
}

export async function listPendingTrackingTimeReviews(
  params?: {
    shipmentNo?: string
    limit?: number
    offset?: number
    carrierCode?: string
    dateDirection?: import('@/types/trackingTimeWriteback').TrackingTimeDateDirection
    minDifferenceDays?: number
    maxDifferenceDays?: number
  },
): Promise<{
  items: TrackingTimeCandidate[]
  total: number
  limit: number
  offset: number
}> {
  const q: Record<string, string> = {}
  if (params?.limit != null) q.limit = String(params.limit)
  if (params?.offset != null) q.offset = String(params.offset)
  if (params?.carrierCode?.trim()) q.carrierCode = params.carrierCode.trim()
  if (params?.shipmentNo) q.shipmentNo = params.shipmentNo
  if (params?.dateDirection) q.dateDirection = params.dateDirection
  if (params?.minDifferenceDays != null) q.minDifferenceDays = String(params.minDifferenceDays)
  if (params?.maxDifferenceDays != null) q.maxDifferenceDays = String(params.maxDifferenceDays)
  return api('/api/v1/shipment-tracking-time-candidates/pending', { query: q })
}

export async function reviewTrackingTimeCandidate(
  candidateId: string,
  body: {
    action: import('@/types/trackingTimeWriteback').TrackingTimeReviewAction
    manualValue?: string
  },
): Promise<{ action: string; deliveredTime?: string }> {
  return api(`/api/v1/shipment-tracking-time-candidates/${encodeURIComponent(candidateId)}/review`, {
    method: 'POST',
    body,
  })
}

export async function batchReviewTrackingTimeCandidates(body: {
  ids: string[]
  action: 'use_expected_delivery' | 'approve' | 'use_signed_track' | 'reject'
}): Promise<{ ok: number; failed: number; errors: string[] }> {
  return api('/api/v1/shipment-tracking-time-candidates/batch-review', {
    method: 'POST',
    body,
  })
}

export function checkShipmentProductCtns(ids: string[]) { return trackTask('核对件数', (taskId) => checkShipmentProductCtnsRequest(ids, taskId)) }

export function syncTracking(shipmentNos?: string[]) { return trackTask('更新运单大状态', (taskId) => syncTrackingRequest(shipmentNos, taskId)) }

export function syncTrackingAfterRouteAdd(shipmentNos: string[]) {
  return trackTask('新增路由 · 更新运单大状态', taskId => syncTrackingRequest(shipmentNos, taskId, true))
}

export function syncCarrierTracking(shipmentNos?: string[]) { return trackTask('同步承运商轨迹', (taskId) => syncCarrierTrackingRequest(shipmentNos, taskId)) }

export function syncPreportShipmentsFromDps() { return trackTask('港前运单 · 更新全部运单', (taskId) => syncPreportShipmentsFromDpsRequest(taskId)) }

export function syncTodayShipmentsFromDps() { return trackTask('港前运单 · 同步今天', (taskId) => syncTodayShipmentsFromDpsRequest(taskId)) }

export function syncTodayTransitShipmentsFromDps() { return trackTask('在途运单 · 同步今天', (taskId) => syncTodayTransitShipmentsFromDpsRequest(taskId)) }

export function syncShipmentsFromDps(shipmentNos: string[]) { return trackTask('运单 · 更新选中运单', (taskId) => syncShipmentsFromDpsRequest(shipmentNos, taskId)) }

export function syncShipmentsRouteStatusFromDps(shipmentNos?: string[], taskTitle = '运单 · 更新明细状态') {
  return trackTask(taskTitle, (taskId) => syncShipmentsRouteStatusFromDpsRequest(shipmentNos, taskId))
}
import type { BillShipmentMilestones } from '@/constants/billMilestones'
