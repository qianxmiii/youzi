import type { ShipmentGroupSummary } from '@/types/shipmentGroup'

export interface Shipment {
  missingExpressNumber?: 'pending' | 'overdue' | null
  trackingRouteState?: 'ready' | 'conflict' | 'skip'
  commerceMarkIds?: string[]
  commerceMarks?: {id:string; name:string; color:string}[]
  id: string
  shipmentNo: string
  podSupported?: boolean
  podStatus?: 'unknown' | 'available' | 'missing' | 'failed' | 'unsupported'
  customer: string | null
  /** 客户名在 VIP 客户表中 */
  isVip?: boolean
  /** 客户语言（zh/en），用于 UPS/FedEx 等官网跳转 */
  copyRefShipmentNo?: boolean
  customerLang?: 'zh' | 'en'
  customerNo: string | null
  /** 关联单号（DPS assOrderNumber） */
  refShipmentNo?: string | null
  channelCode: string | null
  channelNameZh?: string | null
  channelCategory?: string | null
  countryCode: string | null
  addressType: 'AMZ' | 'WFS' | '3PL' | string | null
  addressCode: string | null
  deliveryAddress: string | null
  ctns: number | null
  /** 计费重 kg（DPS 同步） */
  chargedWeight?: number | null
  /** 实重 kg：params.roughWeightTotal */
  actualWeight?: number | null
  /** 体积 m³：params.volumeTotal */
  volumeCbm?: number | null
  /** 应收，人民币 */
  receivableCny?: number | null
  /** 应付，人民币 */
  payableCny?: number | null
  /** 利润，人民币 */
  profitCny?: number | null
  /** 利润率，按 DPS 原值 */
  profitRate?: number | null
  zipcode: string | null
  productName: string | null
  originWarehouseCode: string | null
  supplierName: string | null
  carrierCode: string | null
  carrierNameZh?: string | null
  carrierId: string | null
  /** DPS 运单主键 id（更新选中运单从 shipment_queryByOrder 回写） */
  waybillId: string | null
  /** DPS 内部备注；更新接口为覆盖而非追加 */
  remark?: string | null
  trackingNumber: string | null
  /** 尾程快递：UPS/FEDEX/DPD/CWE 等，优先于单号自动识别跳转 */
  expressCode?: string | null
  customerShipmentId: string | null
  amazonRefId: string | null
  /** 补货件号窗口确认过的起运港，空则用规则默认 */
  amzPushOriginPort?: string | null
  /** 补货件号窗口确认过的目的港，空则用规则默认 */
  amzPushDestPort?: string | null
  /** 最近一次亚马逊推送时间，用于 60 秒冷却 */
  amzPushResult?: string | null
  amzPushSuccessPayload?: string | null
  amzPushAt?: string | null
  /** 海运提单号（DPS params.ladingBillNum） */
  billOfLadingNo: string | null
  /** 柜号 */
  containerNo: string | null
  vesselName: string | null
  voyageNo: string | null
  vesselVoyage: string | null
  etd: string | null
  eta: string | null
  atd: string | null
  ata: string | null
  originPortCode: string | null
  destinationPortCode: string | null
  expectedDeliveryTime: string | null
  warehouseEntryTime: string | null
  deliveredTime: string | null
  statusCode: string | null
  /** DPS 轨迹明细状态（commerceWaybillRouteInfo.status 映射） */
  routeStatus?: string | null
  /** 明细状态 202 入库节点时间（异常跟踪起算） */
  routeWarehouseInTime?: string | null
  /** 明细状态 306 到港节点时间 */
  routeArrivedPodTime?: string | null
  /** 明细状态 502 到中转仓节点时间 */
  routeDestTransitWarehouseTime?: string | null
  /** 明细状态 510 快递交仓节点时间 */
  routeLastMileHandoverTime?: string | null
  /** 明细状态 601 轨迹签收节点时间 */
  routeTrackSignedTime?: string | null
  /** DPS clientVerifyStatus：UNPAID=未付款，PAID=已付款 */
  paymentStatus?: 'UNPAID' | 'PAID' | null
  exceptionCode: string | null
  exceptionOpenedTime: string | null
  exceptionDurationSeconds: number | null
  exceptionDurationLabel: string | null
  latestTrackingTime: string | null
  latestTrackingDesc: string | null
  trackingLogCount: number
  latestCarrierTime: string | null
  latestCarrierDesc: string | null
  carrierLogCount: number
  createdTime: string
  updatedTime: string
  /** 是否已订阅轨迹更新（内部/承运商最新轨迹变更时提醒） */
  subscribed?: boolean
  /** 签收时间存在待轨迹审批候选 */
  hasPendingSignedTimeReview?: boolean
  /** 所属分组（只读，来自 shipment_group_members） */
  groups?: ShipmentGroupSummary[]
}

export type ShipmentPayload = Partial<
  Omit<Shipment, 'id' | 'createdTime' | 'updatedTime'>
> & {
  shipmentNo: string
}

export interface ShipmentListResponse {
  items: Shipment[]
  total: number
  limit: number
  offset: number
}

export interface ShipmentExceptionType {
  code: string
  nameZh: string
  phaseCategory?: 'pre_port' | 'post_port' | string
}

export interface ShipmentExceptionEvent {
  id: string
  shipmentNo: string
  exceptionCode: string
  openedTime: string
  closedTime: string | null
  note: string | null
  durationSeconds: number | null
  durationLabel: string
  createdTime: string
  updatedTime: string
}

export interface ShipmentExceptionBatchResult {
  ok: boolean
  opened?: number
  closed?: number
  skipped: { shipmentNo: string; message: string }[]
  errors: { shipmentNo: string; message: string }[]
}

export interface ShipmentBatchItemError {
  id?: string
  shipmentNo?: string
  message: string
}

export interface ShipmentBatchResult {
  total: number
  updated?: number
  deleted?: number
  skipped: ShipmentBatchItemError[]
  errors: ShipmentBatchItemError[]
}

export interface ShipmentImportResult {
  ok: boolean
  totalRows: number
  created: number
  updated: number
  failed: number
  errors: { row?: number; message: string; shipmentNo?: string }[]
  /** Excel 表头中未配置映射、已忽略的列名 */
  skippedColumns?: string[]
  groupsCreated?: number
  groupsTouched?: number
  membersAdded?: number
  groupErrors?: { row?: number; message: string; shipmentNo?: string; groupNo?: string }[]
}

export interface ShipmentDpsSyncByOrderResult {
  skipped: boolean
  reason?: string | null
  error?: string | null
  remoteTotal?: number
  total: number
  created: number
  updated: number
  unchanged?: number
  failed: number
  notFound?: number
  notFoundNos?: string[]
  pages?: number
  errors?: string[]
}

export function emptyShipmentForm(): ShipmentPayload {
  return {
    shipmentNo: '',
    customer: null,
    customerNo: null,
    refShipmentNo: null,
    channelCode: null,
    countryCode: null,
    addressType: null,
    addressCode: null,
    deliveryAddress: null,
    ctns: null,
    zipcode: null,
    productName: null,
    originWarehouseCode: null,
    supplierName: null,
    carrierCode: null,
    carrierId: null,
    trackingNumber: null,
    expressCode: null,
    customerShipmentId: null,
    amazonRefId: null,
    billOfLadingNo: null,
    containerNo: null,
    vesselName: null,
    voyageNo: null,
    vesselVoyage: null,
    etd: null,
    eta: null,
    atd: null,
    ata: null,
    originPortCode: null,
    destinationPortCode: null,
    expectedDeliveryTime: null,
    warehouseEntryTime: null,
    deliveredTime: null,
    statusCode: '0',
    paymentStatus: null,
  }
}

export function shipmentToForm(row: Shipment): ShipmentPayload {
  return {
    shipmentNo: row.shipmentNo,
    customer: row.customer,
    customerNo: row.customerNo,
    refShipmentNo: row.refShipmentNo ?? null,
    channelCode: row.channelCode,
    countryCode: row.countryCode,
    addressType: row.addressType,
    addressCode: row.addressCode,
    deliveryAddress: row.deliveryAddress,
    ctns: row.ctns,
    zipcode: row.zipcode,
    productName: row.productName,
    originWarehouseCode: row.originWarehouseCode,
    supplierName: row.supplierName,
    carrierCode: row.carrierCode,
    carrierId: row.carrierId,
    trackingNumber: row.trackingNumber,
    expressCode: row.expressCode ?? null,
    customerShipmentId: row.customerShipmentId,
    amazonRefId: row.amazonRefId,
    billOfLadingNo: row.billOfLadingNo,
    containerNo: row.containerNo,
    vesselName: row.vesselName,
    voyageNo: row.voyageNo,
    vesselVoyage: row.vesselVoyage,
    etd: row.etd,
    eta: row.eta,
    atd: row.atd,
    ata: row.ata,
    originPortCode: row.originPortCode,
    destinationPortCode: row.destinationPortCode,
    expectedDeliveryTime: row.expectedDeliveryTime,
    warehouseEntryTime: row.warehouseEntryTime,
    deliveredTime: row.deliveredTime,
    statusCode: row.statusCode,
    paymentStatus: row.paymentStatus ?? null,
  }
}
