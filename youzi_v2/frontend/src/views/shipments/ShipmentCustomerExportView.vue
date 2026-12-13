<script setup lang="ts">
import { computed, onActivated, ref } from 'vue'
import { NAlert, NButton, NDatePicker, NForm, NFormItem, NInput, NSelect } from 'naive-ui'
import { getShipmentFilterOptions, type ShipmentExportTemplate, type ShipmentFilterOptions } from '@/api/shipments'
import ShipmentExportPreviewModal from '@/components/shipments/ShipmentExportPreviewModal.vue'
import ShipmentExportTemplatesModal from '@/components/shipments/ShipmentExportTemplatesModal.vue'
import { useShipmentExport } from '@/composables/useShipmentExport'
import { SHIPMENT_TIME_FIELD_OPTIONS, type ShipmentTimeField } from '@/constants/shipmentListFilterMeta'
import { shipmentStatusLabel } from '@/constants/shipmentWorkspace'
import { apiErrorMessage } from '@/utils/apiError'
import { formatDateEndOfDayForApi, formatDateOnlyForApi } from '@/utils/formatDateTime'
import { parseBatchSearchTokens } from '@/utils/parseBatchSearch'

const {
  exporting, exportTemplateModalShow, exportTemplateFields, exportTemplateChannels, exportTemplates,
  initialExportTemplateId, loadingExportTemplates, exportPreviewShow, exportPreviewLoading,
  exportPreview, exportPreviewError, loadExportTemplates, openTemplateManager, updateExportTemplate,
  openExportPreview, closeExportPreview, loadExportPreview,
  editExportPreviewMappings, setExportTemplateModalShow, confirmExportPreview,
} = useShipmentExport()

const filterOptions = ref<ShipmentFilterOptions | null>(null)
const filtersLoading = ref(false)
const filtersError = ref('')
const customer = ref<string | null>(null)
const templateId = ref<string | null>(null)
const statusCode = ref<string | null>(null)
const timeField = ref<ShipmentTimeField>('createdTime')
const dateRange = ref<[number, number] | null>(null)
const shipmentNoText = ref('')
const maxShipmentNos = 200

const customers = computed(() => (filterOptions.value?.customers ?? []).map((name) => ({ label: name, value: name })))
const statuses = computed(() => (filterOptions.value?.statusCodes ?? []).map((code) => ({
  label: shipmentStatusLabel(code), value: code,
})))
const templates = computed(() => exportTemplates.value.map(({ id, name }) => ({ label: name, value: id })))
const timeFields = [...SHIPMENT_TIME_FIELD_OPTIONS]
const shipmentNos = computed(() => parseBatchSearchTokens(shipmentNoText.value.toUpperCase()))
const tooManyShipmentNos = computed(() => shipmentNos.value.length > maxShipmentNos)

async function loadFilters() {
  if (filtersLoading.value) return
  filtersLoading.value = true
  filtersError.value = ''
  try {
    filterOptions.value = await getShipmentFilterOptions()
  } catch (error) {
    filtersError.value = apiErrorMessage(error, '加载客户及状态失败')
  } finally {
    filtersLoading.value = false
  }
}

onActivated(() => {
  void loadFilters()
  void loadExportTemplates()
})

function onTemplateSaved(template: ShipmentExportTemplate) {
  updateExportTemplate(template)
  templateId.value ??= template.id
}

function preview() {
  if (!customer.value || !templateId.value || tooManyShipmentNos.value) return
  const range = dateRange.value
  void openExportPreview({
    customer: customer.value,
    statusCode: statusCode.value ?? undefined,
    timeField: range ? timeField.value : undefined,
    timeFrom: range ? formatDateOnlyForApi(range[0]) : undefined,
    timeTo: range ? formatDateEndOfDayForApi(range[1]) : undefined,
    exactShipmentNos: shipmentNos.value,
  }, templateId.value)
}
</script>

<template>
  <div class="h-full overflow-auto gap-2">
      <div class="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <h2 class="page-h2">客户导出</h2>
        <NButton size="small" :loading="loadingExportTemplates" @click="openTemplateManager()">管理模板</NButton>
      </div>
    <section class="panel w-full shrink-0 p-4">
      <NAlert v-if="filtersError" type="error" class="mb-4">
        {{ filtersError }}
        <NButton text size="small" @click="loadFilters()">重试</NButton>
      </NAlert>
      <NForm label-placement="top" size="small" @submit.prevent="preview">
        <div class="export-fields grid gap-x-3 gap-y-3 mb-3">
          <NFormItem label="客户" required :show-feedback="false">
            <NSelect v-model:value="customer" :options="customers" :loading="filtersLoading" placeholder="搜索客户" filterable clearable />
          </NFormItem>
          <NFormItem label="客户模板" required :show-feedback="false">
            <NSelect
              v-model:value="templateId"
              :options="templates"
              :loading="loadingExportTemplates"
              placeholder="选择客户模板"
              filterable
              clearable
              @update:show="show => show && loadExportTemplates()"
            />
          </NFormItem>
          <NFormItem label="运单状态" :show-feedback="false">
            <NSelect v-model:value="statusCode" :options="statuses" placeholder="全部状态" filterable clearable />
          </NFormItem>
          <NFormItem label="日期类型" :show-feedback="false">
            <NSelect v-model:value="timeField" :options="timeFields" />
          </NFormItem>
          <NFormItem label="日期范围" class="export-range" :show-feedback="false">
            <NDatePicker v-model:value="dateRange" type="daterange" start-placeholder="开始日期" end-placeholder="结束日期" clearable class="w-full" />
          </NFormItem>
        </div>
        <NFormItem
          label="指定运单号"
          :validation-status="tooManyShipmentNos ? 'error' : undefined"
          :feedback="tooManyShipmentNos ? `一次最多输入 ${maxShipmentNos} 个运单号` : undefined"
        >
          <NInput
            v-model:value="shipmentNoText"
            type="textarea"
            placeholder="选填，可粘贴运单号，用换行、空格或逗号分隔"
            :autosize="{ minRows: 2, maxRows: 8 }"
          />
        </NFormItem>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span class="text-xs text-[var(--color-muted)]" aria-live="polite">
            {{ shipmentNos.length ? `已识别 ${shipmentNos.length} 个运单号，仍需符合上方筛选` : '' }}
          </span>
          <NButton
            type="primary"
            attr-type="submit"
            :disabled="!customer || !templateId || tooManyShipmentNos"
          >预览导出</NButton>
        </div>
      </NForm>
    </section>
    <ShipmentExportTemplatesModal
      :show="exportTemplateModalShow"
      :fields="exportTemplateFields"
      :templates="exportTemplates"
      :channels="exportTemplateChannels"
      :initial-template-id="initialExportTemplateId"
      @update:show="setExportTemplateModalShow"
      @saved="onTemplateSaved"
    />
    <ShipmentExportPreviewModal
      :show="exportPreviewShow"
      :data="exportPreview"
      :loading="exportPreviewLoading"
      :downloading="exporting"
      :error="exportPreviewError"
      @close="closeExportPreview"
      @retry="loadExportPreview"
      @edit-mappings="editExportPreviewMappings"
      @download="confirmExportPreview"
    />
  </div>
</template>

<style scoped>
.panel { container-type: inline-size; }
.export-fields :deep(.n-form-item) { min-width: 0; }
@container (min-width: 36rem) {
  .export-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .export-range { grid-column: span 2; }
}
@container (min-width: 64rem) {
  .export-fields { grid-template-columns: 1.2fr 1.2fr 1fr 1fr minmax(17rem, 1.6fr); }
  .export-range { grid-column: auto; }
}
</style>
