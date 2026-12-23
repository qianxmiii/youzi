import { createRouter, createWebHistory } from 'vue-router'
import AppLayout from '@/layouts/AppLayout.vue'
import { usePageTabs } from '@/composables/usePageTabs'
import { ORDER_FLOW_MODULE, useModuleSettings } from '@/composables/useModuleSettings'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      component: AppLayout,
      children: [
        {
          path: '',
          name: 'home',
          component: () => import('@/views/HomeView.vue'),
          meta: { title: '工作台' },
        },
        {
          path: 'box',
          name: 'box',
          component: () => import('@/views/PlaceholderView.vue'),
          meta: { title: '箱规计算', migration: 'index.html 箱规模块' },
        },
        {
          path: 'quote',
          name: 'quote',
          component: () => import('@/views/PlaceholderView.vue'),
          meta: { title: '单地址报价', migration: 'logistics.js updateQuote' },
        },
        {
          path: 'quote/batch',
          name: 'quote-batch',
          component: () => import('@/views/PlaceholderView.vue'),
          meta: { title: '批量报价', migration: 'generateBatchQuote' },
        },
        {
          path: 'cost',
          name: 'cost',
          component: () => import('@/views/cost/CostCalculationView.vue'),
          meta: { title: '成本计算' },
        },
        {
          path: 'quote-center/followups',
          name: 'quote-followups',
          component: () => import('@/views/quote-followup/QuoteFollowupView.vue'),
          meta: { title: '报价跟进' },
        },
        {
          path: 'library',
          name: 'library',
          component: () => import('@/views/PlaceholderView.vue'),
          meta: { title: '资料库', migration: '术语 / 网址 / 备忘录' },
        },
        {
          path: 'addresses',
          name: 'addresses',
          component: () => import('@/views/addresses/AddressesView.vue'),
          meta: { title: '地址簿' },
        },
        {
          path: 'order-flow',
          name: 'order-flow',
          component: () => import('@/views/order-flow/OrderFlowView.vue'),
          meta: { title: '订单流转', module: ORDER_FLOW_MODULE },
        },
        {
          path: 'shipments/pre-port',
          name: 'shipments-pre-port',
          component: () => import('@/views/shipments/ShipmentsView.vue'),
          meta: { title: '港前运单', shipmentWorkspace: 'preport' },
        },
        {
          path: 'shipments',
          name: 'shipments',
          component: () => import('@/views/shipments/ShipmentsView.vue'),
          meta: { title: '在途运单', shipmentWorkspace: 'transit' },
        },
        {
          path: 'shipment-exceptions',
          name: 'shipment-exceptions',
          component: () => import('@/views/shipment-exceptions/ShipmentExceptionsView.vue'),
          meta: { title: '异常跟踪' },
        },
        {
          path: 'shipments/customer-export',
          name: 'shipment-customer-export',
          component: () => import('@/views/shipments/ShipmentCustomerExportView.vue'),
          meta: { title: '客户导出' },
        },
        {
          path: 'shipments/payment-reminders',
          name: 'payment-reminders',
          component: () => import('@/views/payment-reminders/PaymentRemindersView.vue'),
          meta: { title: '催款管理' },
        },
        {
          path: 'shipments/profit',
          name: 'shipment-profit',
          component: () => import('@/views/shipments/ShipmentProfitView.vue'),
          meta: { title: '利润管理' },
        },
        {
          path: 'shipment-groups',
          name: 'shipment-groups',
          component: () => import('@/views/shipment-groups/ShipmentGroupsView.vue'),
          meta: { title: '运单分组' },
        },
        {
          path: 'bills-of-lading',
          name: 'bills-of-lading',
          component: () => import('@/views/shipments/BillsOfLadingView.vue'),
          meta: { title: '提单管理' },
        },
        {
          path: 'vessel-schedules',
          name: 'vessel-schedules',
          component: () => import('@/views/vessel-schedules/VesselSchedulesView.vue'),
          meta: { title: '船期监控' },
        },
        {
          path: 'approvals/tracking-time',
          name: 'approval-tracking-time',
          component: () => import('@/views/approvals/TrackingTimeApprovalView.vue'),
          meta: { title: '轨迹审批' },
        },
        {
          path: 'statistics',
          name: 'statistics',
          component: () => import('@/views/statistics/StatisticsView.vue'),
          meta: { title: '统计管理' },
        },
        {
          path: 'admin/data-issues',
          name: 'shipment-data-issues',
          component: () => import('@/views/admin/ShipmentDataIssuesView.vue'),
          meta: { title: '数据待处理' },
        },
        {
          path: 'admin/modules',
          name: 'module-management',
          component: () => import('@/views/admin/ModuleManagementView.vue'),
          meta: { title: '模块管理' },
        },
        {
          path: 'admin/attention-rules',
          name: 'transport-attention-rules',
          component: () => import('@/views/admin/TransportAttentionRulesView.vue'),
          meta: { title: '时效规则' },
        },
        {
          path: 'admin',
          name: 'admin',
          component: () => import('@/views/admin/AdminCodeTablesView.vue'),
          meta: { title: '码表' },
        },
        {
          path: 'customers/addresses',
          name: 'customer-addresses',
          component: () => import('@/views/customers/CustomerAddressesView.vue'),
          meta: { title: '客户地址簿' },
        },
        {
          path: 'customers',
          name: 'customers',
          component: () => import('@/views/admin/CustomersView.vue'),
          meta: { title: '客户管理' },
        },
        {
          path: 'channels',
          redirect: { path: '/admin', query: { table: 'channel_codes' } },
        },
        {
          path: 'scheduled-tasks',
          name: 'scheduled-tasks',
          component: () => import('@/views/scheduled/ScheduledTasksView.vue'),
          meta: { title: '计划任务' },
        },
        {
          path: 'display-settings',
          name: 'display-settings',
          component: () => import('@/views/settings/DisplaySettingsView.vue'),
          meta: { title: '显示设置' },
        },
        {
          path: 'tools',
          name: 'tools-center',
          component: () => import('@/views/tools/ToolsCenterView.vue'),
          meta: { title: '工具中心' },
        },
        {
          path: 'tools/link-download',
          name: 'tools-link-download',
          component: () => import('@/views/tools/LinkDownloadView.vue'),
          meta: { title: '链接批量下载' },
        },
        {
          path: 'tools/image-link-zip',
          name: 'tools-image-link-zip',
          component: () => import('@/views/tools/ImageLinkZipView.vue'),
          meta: { title: '标签图片打包' },
        },
        {
          path: 'tools/shipment-file-rename',
          name: 'tools-shipment-file-rename',
          component: () => import('@/views/tools/ShipmentFileRenameView.vue'),
          meta: { title: '运单文件重命名' },
        },
        {
          path: 'tools/product-import',
          name: 'tools-product-import',
          component: () => import('@/views/tools/ProductImportView.vue'),
          meta: { title: '箱单转产品导入' },
        },
        {
          path: 'tools/fba-box-code-expand',
          name: 'tools-fba-box-code-expand',
          component: () => import('@/views/tools/FbaBoxCodeExpandView.vue'),
          meta: { title: 'FBA 箱号展开' },
        },
      ],
    },
  ],
})

router.beforeEach(async (to) => {
  const module = to.meta.module
  if (typeof module !== 'string') return
  const { refreshModules, isModuleEnabled } = useModuleSettings()
  try {
    await refreshModules()
    if (isModuleEnabled(module)) return
  } catch {
    // 模块管理页提供加载失败后的重试入口。
  }
  return { name: 'module-management', query: { module } }
})

router.afterEach((to, _from, failure) => {
  if (failure) return
  const title = (to.meta.title as string) || 'Youzi'
  document.title = `${title} · Youzi`
  usePageTabs().openFromRoute(to)
})

export default router
