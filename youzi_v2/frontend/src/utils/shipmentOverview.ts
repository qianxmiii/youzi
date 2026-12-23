import { BILL_MILESTONES, type BillShipmentMilestones } from '@/constants/billMilestones'
import type { Shipment } from '@/types/shipment'
import { formatDateYmd } from './formatDateTime'

const stages = {
  warehouseIn: '待装柜', warehouseOut: '待出口放行', exportRelease: '待开船',
  departed: '海上运输', arrived: '待进口放行', importRelease: '待提柜',
  pickedUp: '中转仓待派送', deliveryArranged: '派送安排中', signed: '已签收',
}

function days(from?: string | null, to?: string | null) {
  const diff = (Date.parse(formatDateYmd(to)) - Date.parse(formatDateYmd(from))) / 86400000
  return Number.isFinite(diff) ? diff : null
}

function duration(value: number | null) {
  return value == null || value < 0 ? '—' : value === 0 ? '今天' : value + ' 天'
}

export function shipmentOverview(s: Shipment, events: BillShipmentMilestones, today: string) {
  const last = [...BILL_MILESTONES].reverse().find(n => events[n.key])
  const signedAt = s.deliveredTime || events.signed?.time || s.routeTrackSignedTime
  const cancelled = s.statusCode === '4' || s.statusCode === 'CANCELLED'
  const signed = Boolean(signedAt || events.signed || ['3', 'DELIVERED'].includes(s.statusCode || ''))
  const ended = signed || cancelled
  const arrival = s.ata || events.arrived?.time || s.routeArrivedPodTime
  const arrived = arrival || BILL_MILESTONES.slice(4).some(n => events[n.key]) || signed
  const eta = days(today, s.eta)
  const stage = cancelled ? '已取消' : signed ? '已签收' : last ? stages[last.key] : '暂无节点'
  const stageDays = last && !ended ? days(events[last.key]?.time, today) : null
  const transport = cancelled ? null : days(s.atd, signed ? signedAt : today)
  const stale = ended ? null : days(s.latestTrackingTime, today)
  return [
    { label: '当前阶段', value: stage, accent: true },
    { label: '阶段持续', value: duration(stageDays) },
    { label: signed ? '运输用时' : '已运输', value: duration(transport), hint: '从实际离港日计算' },
    { label: arrived ? '实际到港' : '距预计到港',
      value: arrived ? formatDateYmd(arrival) : cancelled || eta == null ? '—' : eta < 0 ? '已过 ' + -eta + ' 天' : duration(eta),
      warning: !arrived && !cancelled && eta != null && eta < 0 },
    { label: ended ? '最后内部轨迹' : '内部轨迹未更新',
      value: ended ? formatDateYmd(s.latestTrackingTime) : stale === 0 ? '今日已更新' : duration(stale),
      hint: s.latestTrackingTime || undefined },
    { label: '预计送仓', value: formatDateYmd(s.expectedDeliveryTime) },
  ]
}
