import { ref } from 'vue'
import { markShipmentNotificationsRead, type ShipmentTrackingNotification } from '@/api/shipmentSubscriptions'

export const notificationRevision = ref(0)
let pending: { key: string; items: ShipmentTrackingNotification[] } | undefined

export function prepareNotificationBatch(items: ShipmentTrackingNotification[]) {
  const key = String(Date.now())
  pending = { key, items }
  return key
}

export async function acknowledgeNotificationBatch(key: string, visibleIds: Set<string>) {
  if (!pending || pending.key !== key) return
  const batch = pending
  pending = undefined
  const ids = batch.items.filter(n => visibleIds.has(n.shipmentId)).map(n => n.id)
  try {
    if (ids.length) await markShipmentNotificationsRead(ids)
    return { opened: ids.length, skipped: batch.items.length - ids.length }
  } finally {
    notificationRevision.value++
  }
}
