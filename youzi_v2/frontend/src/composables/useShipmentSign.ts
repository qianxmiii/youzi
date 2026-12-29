import { h, ref } from 'vue'
import { NButton, useDialog, useMessage } from 'naive-ui'
import { signDpsOrders, type SignedRoute } from '@/api/shipments'
import type { Shipment } from '@/types/shipment'
import { apiErrorMessage } from '@/utils/apiError'

const signing = ref(false)

export function useShipmentSign() {
  const dialog = useDialog()
  const message = useMessage()

  function confirmSign(rows: Shipment[], onSigned: (ids: string[]) => Promise<void>, viewRoute?: (row: Shipment) => void, signedRoute?: SignedRoute) {
    if (signing.value || !rows.length) return
    if (rows.length > 50) return message.warning('每次最多签收 50 票')
    const invalid = rows.find(row => !['2', 'IN_TRANSIT'].includes(row.statusCode ?? ''))
    if (invalid) return message.warning(`${invalid.shipmentNo} 不在转运中，请仅勾选转运中的运单`)
    const missing = rows.find(row => !row.waybillId?.trim())
    if (missing) return message.warning(`${missing.shipmentNo} 缺少 DPS 运单 ID，请先更新运单`)
    const ids = rows.map(row => row.id)
    const modal = dialog.warning({
      title: signedRoute ? '签收运单并删除自动签收轨迹？' : `确认在 DPS 签收 ${ids.length} 票订单？`,
      content: () => h('div', { class: 'max-h-64 overflow-y-auto' },
        [...rows.map(row => h('div', { key: row.id }, row.shipmentNo)),
          signedRoute && h('p', { class: 'mt-2' }, '保留刚新增的签收路由，仅删除本次 DPS 自动生成的 “Your goods have been signed for”。无法确认时保留。')]),
      positiveText: signedRoute ? '签收并删除自动轨迹' : '确认签收',
      negativeText: signedRoute ? '仅保留路由' : '取消',
      maskClosable: false,
      onPositiveClick: async () => {
        if (signing.value) return false
        signing.value = modal.loading = true
        try {
          const result = await signDpsOrders(ids, signedRoute)
          const refreshed = result.routesRefreshed ?? 0
          const complete = refreshed === result.count && (!signedRoute || result.autoRouteCleanup === 'deleted')
          const notice = signedRoute
            ? complete ? '已签收，已删除 DPS 自动签收轨迹' : '运单已签收，自动轨迹删除未确认，请刷新内部路由核对，勿重复签收'
            : complete
            ? `已签收 ${result.count} 票，已刷新内部路由`
            : `已签收 ${result.count} 票，内部路由已刷新 ${refreshed} 票。请手动刷新未完成的路由，无需重复签收。`
          const signedRow = viewRoute && rows.length === 1 ? rows[0] : null
          message.create(() => h('div', { class: 'flex items-center gap-2' }, [
            notice,
            signedRow && h(NButton, {
              text: true, type: 'primary', onClick: () => viewRoute?.(signedRow),
            }, () => '查看路由'),
          ]), { type: complete ? 'success' : 'warning', duration: signedRow || !complete ? 8000 : 3500, closable: true })
        } catch (e) {
          const status = (e as { status?: number })?.status
          message.error(status && status < 500 ? apiErrorMessage(e, '签收失败') :
            '签收结果未确认，请先在 DPS 核对，勿重复提交', { duration: 8000 })
          signing.value = false
          return
        }
        try {
          await onSigned(ids)
        } catch {
          message.warning('签收已成功，页面刷新失败，请重新打开运单')
        } finally {
          signing.value = false
        }
      },
    })
  }
  return { signing, confirmSign }
}
