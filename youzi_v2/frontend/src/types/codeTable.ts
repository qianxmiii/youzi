export interface CodeTableMeta {
  table: string
  label: string
  hasMarkFields?: boolean
  hasPortType: boolean
  hasChannelFields?: boolean
  hasCarrierFields?: boolean
  hasRouteStatusFields?: boolean
  hasExceptionPhaseFields?: boolean
  hasAmzPortRuleFields?: boolean
}

export interface CodeTableRow {
  shipmentCount?: number
  ambiguousShipmentCount?: number
  vendorStatus?: 'matched' | 'missing' | 'skipped' | 'unknown'
  code: string
  nameZh: string
  color?: string
  nameEn: string
  sortOrder: number
  isActive: boolean
  portType?: string
  country?: string
  category?: string
  note?: string
  dpsChannelName?: string
  carrierId?: string
  dpsStatus?: string
  phaseCategory?: string
  transportMode?: string
  countryCode?: string
  leg?: string
  portCode?: string
  ruleKind?: string
  matchText?: string
  isDefault?: boolean
  createdTime: string
  updatedTime: string
}

export interface CodeTableListResponse {
  lastSyncTime?: string | null
  table: string
  label: string
  items: CodeTableRow[]
  total: number
  limit: number
  offset: number
}

export interface CodeTablePayload {
  code: string
  nameZh: string
  color?: string
  nameEn: string
  sortOrder: number
  isActive: boolean
  portType?: string
  country?: string
  category?: string
  note?: string
  dpsChannelName?: string
  carrierId?: string
  dpsStatus?: string
  phaseCategory?: string
  transportMode?: string
  countryCode?: string
  leg?: string
  portCode?: string
  ruleKind?: string
  matchText?: string
  isDefault?: boolean
}

export interface CodeTableImportResult {
  table: string
  created: number
  updated: number
  failed: number
  errors: { row: number; message: string }[]
}
