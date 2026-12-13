export const BILL_MILESTONES = [
  { key: 'warehouseIn', label: '入库' },
  { key: 'warehouseOut', label: '出库', title: '出库（已装柜）' },
  { key: 'exportRelease', label: '出口放行' },
  { key: 'departed', label: '开船' },
  { key: 'arrived', label: '到港' },
  { key: 'importRelease', label: '进口放行' },
  { key: 'pickedUp', label: '提柜', title: '提柜（到达目的国中转仓库）' },
  { key: 'deliveryArranged', label: '派送安排' },
  { key: 'signed', label: '签收' },
] as const

export type BillMilestoneKey = (typeof BILL_MILESTONES)[number]['key']
export type BillShipmentMilestones = Partial<Record<BillMilestoneKey, { time: string | null; status: string } | null>>
