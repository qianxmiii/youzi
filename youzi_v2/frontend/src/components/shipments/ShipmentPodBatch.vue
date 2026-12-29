<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { NButton, NModal, NProgress } from 'naive-ui'
import { checkShipmentPod, downloadShipmentPod } from '@/api/shipments'
import { isPodRouteEligible } from '@/constants/shipmentRouteStatus'
import type { Shipment } from '@/types/shipment'
import { podCustomerFolders, podFilename } from '@/utils/shipmentCopyFormat'
import { downloadBlob } from '@/utils/downloadBlob'

const emit = defineEmits<{ finished: [] }>()
const show = ref(false)
const busy = ref(false)
const stopping = ref(false)
const downloading = ref(false)
const total = ref(0)
const done = ref(0)
const available = ref(0)
const issues = ref<string[]>([])
const archives = shallowRef<Blob[]>([])

function save(index: number) {
  downloadBlob(archives.value[index], archives.value.length === 1 ? 'POD.zip' : `POD-${index + 1}.zip`)
}

async function start(selected: Shipment[], download: boolean) {
  if (busy.value || !selected.length) return
  const rows = [...selected]
  const folders = podCustomerFolders(rows)
  downloading.value = download
  total.value = rows.length
  done.value = available.value = 0
  issues.value = []
  stopping.value = false
  archives.value = []
  busy.value = show.value = true
  try {
    const zip = download ? (await import('fflate')).zipSync : null
    let files: Record<string, Uint8Array> = {}
    let bytes = 0
    function pack() {
      if (!zip || !bytes) return
      const data = zip(files, { level: 0 })
      archives.value = [...archives.value, new Blob([data], { type: 'application/zip' })]
      files = {}
      bytes = 0
    }
    async function worker() {
      while (!stopping.value && rows.length) {
        const row = rows.shift()!
        try {
          if (!isPodRouteEligible(row.routeStatus)) {
            issues.value.push(row.shipmentNo + ' · 尚未约仓或签收')
            continue
          }
          if (download) {
            const pdf = await downloadShipmentPod(row.id)
            const data = new Uint8Array(await pdf.arrayBuffer())
            if (bytes + data.length > 64 * 1024 * 1024) pack()
            const name = folders.get(row.customer?.trim() || '') + '/' + podFilename(row)
            let key = name
            for (let i = 2; files[key]; i++) key = name.slice(0, -4) + ' (' + i + ').pdf'
            files[key] = data
            bytes += data.length
          } else {
            const { podStatus } = await checkShipmentPod(row.id)
            if (podStatus !== 'available') {
              const reason = podStatus === 'missing' ? '未上传' : podStatus === 'unsupported' ? '暂不支持' : '查询失败'
              issues.value.push(row.shipmentNo + ' · ' + reason)
              continue
            }
          }
          available.value++
        } catch (e) {
          issues.value.push(row.shipmentNo + ' · ' + (e instanceof Error ? e.message : '查询失败'))
        } finally {
          done.value++
        }
      }
    }
    await Promise.all(Array.from({ length: 3 }, worker))
    pack()
    if (archives.value.length === 1) save(0)
  } catch {
    issues.value.push('打包失败，请减少勾选数量后重试')
  } finally {
    busy.value = false
    emit('finished')
  }
}

defineExpose({ start })
</script>

<template>
  <NModal v-model:show="show" preset="card" style="width:min(480px,94vw)"
    :title="downloading ? 'POD 下载' : 'POD 核查'" :closable="!busy" :mask-closable="!busy"
    :close-on-esc="!busy" @after-leave="archives = []">
    <div class="mb-2 flex justify-between">
      <span>{{ downloading ? '已获取' : '已有回单' }} {{ available }} 票</span>
      <span>{{ done }} / {{ total }}</span>
    </div>
    <NProgress v-if="busy" type="line" :percentage="Math.round(done * 100 / total)" :show-indicator="false" />
    <NButton v-if="busy" size="small" :disabled="stopping" @click="stopping = true">
      {{ stopping ? '等待当前请求完成' : '停止' }}
    </NButton>
    <div v-else-if="stopping && total > done">已停止，剩余 {{ total - done }} 票未处理</div>
    <div v-if="issues.length" class="mt-2 max-h-64 overflow-auto text-sm">
      <div v-for="(issue, i) in issues" :key="i" class="py-1 break-all">{{ issue }}</div>
    </div>
    <div v-if="!busy && archives.length" class="mt-3 flex flex-wrap gap-2">
      <NButton v-for="(_, i) in archives" :key="i" size="small" @click="save(i)">
        {{ archives.length === 1 ? '重新下载 ZIP' : '下载分包 ' + (i + 1) }}
      </NButton>
    </div>
  </NModal>
</template>
