import { h, reactive, ref, onDeactivated, watch } from 'vue'
import { CopyPlus, Pencil, Trash2 } from 'lucide-vue-next'
import { NButton, NSwitch, useMessage } from 'naive-ui'
import { setCodeActive } from '@/api/codeTables'

const actionIcons = { 编辑: Pencil, 复制新增: CopyPlus, 删除: Trash2 }

export function actionButton(label: keyof typeof actionIcons, onClick?: () => void) {
  return h(NButton, {
    size: 'tiny', quaternary: true, circle: true,
    title: label, 'aria-label': label, onClick,
    type: label === '删除' ? 'error' : 'default',
  }, { icon: () => h(actionIcons[label], { size: 15 }) })
}

export function codeRowProps(row: { isActive: boolean }) {
  return row.isActive ? {} : { style: { color: 'var(--color-muted)' } }
}

export function updatedDate(row: { updatedTime: string }) {
  return h('time', { title: row.updatedTime }, row.updatedTime?.slice(0, 10) || '—')
}

interface References {
  shipmentCount?: number
  ambiguousShipmentCount?: number
}

export function useReferences(table: () => string) {
  const selection = ref<{ table: string; code: string; name: string; ambiguous: boolean } | null>(null)
  const close = () => { selection.value = null }
  onDeactivated(close)
  watch(table, close)
  const referenceColumn = {
    title: '引用运单', key: 'shipmentCount', width: 114, align: 'right' as const,
    render(row: References & { code: string; nameZh: string }) {
      function link(count: number, ambiguous: boolean) {
        return h(NButton, {
          text: true, size: 'small', type: ambiguous ? 'warning' : 'primary',
          title: ambiguous ? '查看归属不明的运单' : '查看全部关联运单',
          onClick: () => {
            selection.value = { table: table(), code: row.code, name: row.nameZh, ambiguous }
          },
        }, () => ambiguous ? `待核 ${count}` : String(count))
      }
      return h('div', { class: 'flex flex-wrap items-center justify-end gap-2 tabular-nums' }, [
        row.shipmentCount ? link(row.shipmentCount, false) : row.shipmentCount ?? '—',
        row.ambiguousShipmentCount ? link(row.ambiguousShipmentCount, true) : null,
      ])
    },
  }
  return { selection, referenceColumn }
}

export function deletePrompt(row: References & { code: string }) {
  const count = row.shipmentCount
  const uncertain = row.ambiguousShipmentCount
  const warning = count || uncertain
    ? `关联 ${count} 票${uncertain ? `，另有 ${uncertain} 票归属不明` : ''}。删除后可能无法匹配，建议停用。`
    : count === 0 ? '未发现关联运单。' : ''
  return h('div', { style: 'max-width: 18rem' }, [
    h('div', `确定删除「${row.code}」？`),
    warning && h('div', { class: 'mt-1 text-xs' }, warning),
  ])
}

export const statusOptions = [
  { label: '已启用', value: 1 },
  { label: '已停用', value: 0 },
]

export function useCodeTableTools(table: () => string, reload: () => Promise<void>) {
  const message = useMessage()
  const statusFilter = ref<number | null>(null)
  const pending = reactive(new Set<string>())

  function renderSwitch(row: { code: string; isActive: boolean }) {
    const name = table()
    const key = JSON.stringify([name, row.code])
    return h(NSwitch, {
      size: 'small',
      value: row.isActive,
      loading: pending.has(key),
      'aria-label': (row.isActive ? '停用 ' : '启用 ') + row.code,
      async onUpdateValue(value: boolean) {
        if (pending.has(key)) return
        pending.add(key)
        try {
          await setCodeActive(name, row.code, value)
          if (name === table()) await reload()
        } catch (e) {
          message.error(e instanceof Error ? e.message : '状态更新失败')
        } finally {
          pending.delete(key)
        }
      },
    })
  }

  function copyCell(text?: string) {
    if (!text) return '—'
    return h('button', {
      type: 'button',
      class: 'cursor-pointer hover:text-primary hover:underline',
      title: '点击复制 ' + text,
      async onClick() {
        try {
          await navigator.clipboard.writeText(text!)
          message.success('已复制')
        } catch {
          message.error('无法访问剪贴板，请手动复制')
        }
      },
    }, text)
  }

  return { renderSwitch, copyCell, statusFilter }
}
