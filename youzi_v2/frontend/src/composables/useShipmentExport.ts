import { ref } from 'vue'
import { useMessage } from 'naive-ui'
import {
  exportShipmentsExcel,
  listShipmentExportTemplates,
  previewShipmentsExcel,
  UnmappedExportChannelsError,
  type ListShipmentsParams,
  type ShipmentExportChannelOption,
  type ShipmentExportField,
  type ShipmentExportPreview,
  type ShipmentExportTemplate,
} from '@/api/shipments'
import { apiErrorMessage } from '@/utils/apiError'
import { downloadBlob } from '@/utils/downloadBlob'

export function useShipmentExport() {
  const message = useMessage()
  const exporting = ref(false)
  const exportTemplateModalShow = ref(false)
  const exportTemplateFields = ref<ShipmentExportField[]>([])
  const exportTemplateChannels = ref<ShipmentExportChannelOption[]>([])
  const exportTemplates = ref<ShipmentExportTemplate[]>([])
  const initialExportTemplateId = ref<string | null>(null)
  const loadingExportTemplates = ref(false)
  const exportPreviewShow = ref(false)
  const exportPreviewLoading = ref(false)
  const exportPreview = ref<ShipmentExportPreview | null>(null)
  const exportPreviewError = ref('')
  const exportPreviewScope = ref<{ params: ListShipmentsParams; templateId: string } | null>(null)
  const editingPreviewMappings = ref(false)
  let exportPreviewRevision = 0

  async function loadExportTemplates() {
    if (loadingExportTemplates.value) return
    loadingExportTemplates.value = true
    try {
      const result = await listShipmentExportTemplates()
      exportTemplateFields.value = result.fields
      exportTemplates.value = result.templates
      exportTemplateChannels.value = result.channels
    } catch (error) {
      message.error(apiErrorMessage(error, '加载导出模板失败'))
    } finally {
      loadingExportTemplates.value = false
    }
  }

  function updateExportTemplate(template: ShipmentExportTemplate) {
    exportTemplates.value = [...exportTemplates.value.filter(({ id }) => id !== template.id), template]
      .sort((a, b) => a.name.localeCompare(b.name, 'zh'))
    if (editingPreviewMappings.value && template.id === exportPreviewScope.value?.templateId) {
      setExportTemplateModalShow(false)
    }
  }

  async function openExportPreview(params: ListShipmentsParams, templateId: string) {
    exportPreviewScope.value = { params, templateId }
    exportPreviewShow.value = true
    await loadExportPreview()
  }

  function openTemplateManager(templateId: string | null = null) {
    initialExportTemplateId.value = templateId
    exportTemplateModalShow.value = true
  }

  async function loadExportPreview() {
    const scope = exportPreviewScope.value
    if (!scope) return
    const revision = ++exportPreviewRevision
    exportPreview.value = null
    exportPreviewError.value = ''
    exportPreviewLoading.value = true
    try {
      const preview = await previewShipmentsExcel(scope.params, scope.templateId)
      if (revision === exportPreviewRevision) exportPreview.value = preview
    } catch (error) {
      if (revision === exportPreviewRevision) exportPreviewError.value = apiErrorMessage(error, '加载导出预览失败')
    } finally {
      if (revision === exportPreviewRevision) exportPreviewLoading.value = false
    }
  }

  function closeExportPreview() {
    exportPreviewRevision += 1
    exportPreviewShow.value = false
    exportPreviewLoading.value = false
    exportPreviewScope.value = null
  }

  function editExportPreviewMappings() {
    const scope = exportPreviewScope.value
    if (!scope) return
    editingPreviewMappings.value = true
    exportPreviewShow.value = false
    openTemplateManager(scope.templateId)
  }

  function setExportTemplateModalShow(show: boolean) {
    exportTemplateModalShow.value = show
    if (!show && editingPreviewMappings.value) {
      editingPreviewMappings.value = false
      exportPreviewShow.value = true
      void loadExportPreview()
    }
  }

  async function confirmExportPreview(allowUnmapped: boolean) {
    const scope = exportPreviewScope.value
    if (!scope || !exportPreview.value) return
    if (await downloadShipmentExport(scope.params, exportPreview.value.total, scope.templateId, allowUnmapped)) {
      closeExportPreview()
    }
  }

  async function downloadShipmentExport(
    params: ListShipmentsParams, count: number, templateId?: string, allowUnmapped = false,
  ) {
    if (exporting.value) return
    exporting.value = true
    const templateName = templateId
      ? exportTemplates.value.find(({ id }) => id === templateId)?.name ?? '自定义模板'
      : '标准模板'
    try {
      const blob = await exportShipmentsExcel(params, templateId, allowUnmapped)
      const ts = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '').slice(0, 14)
      const filenameTemplate = templateName.replace(/[<>:"/\\|?*]/g, '_')
      downloadBlob(blob, `运单导出_${filenameTemplate}_${ts}.xlsx`)
      message.success(`已按「${templateName}」导出 ${count} 条运单`)
      return true
    } catch (e) {
      if (e instanceof UnmappedExportChannelsError && exportPreviewShow.value) {
        await loadExportPreview()
      } else {
        message.error(e instanceof Error ? e.message : '导出失败')
      }
      return false
    } finally {
      exporting.value = false
    }
  }

  return {
    exporting, exportTemplateModalShow, exportTemplateFields, exportTemplateChannels, exportTemplates,
    initialExportTemplateId, loadingExportTemplates, exportPreviewShow, exportPreviewLoading,
    exportPreview, exportPreviewError, loadExportTemplates, openTemplateManager, updateExportTemplate,
    openExportPreview, downloadShipmentExport, closeExportPreview, loadExportPreview,
    editExportPreviewMappings, setExportTemplateModalShow, confirmExportPreview,
  }
}
