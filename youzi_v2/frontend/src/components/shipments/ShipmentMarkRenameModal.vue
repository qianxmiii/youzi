<script setup lang="ts">
import { NButton, NInput, NModal, NPopconfirm, NSelect, useMessage } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { api } from '@/api/client'
import { apiErrorMessage } from '@/utils/apiError'
import { listDictByType } from '@/api/dict'
import type { Shipment } from '@/types/shipment'
import {
  MARK_RENAME_COUNTRY_LANG_OPTIONS,
  MARK_RENAME_FIELDS,
  MARK_RENAME_SEPARATORS,
  DEFAULT_MARK_RENAME_COUNTRY_LANG,
  DEFAULT_MARK_RENAME_FIELDS,
  normalizeStoredMarkRenameCountryLang,
  normalizeStoredMarkRenameFields,
  previewMarkRenameFolder,
  previewMarkRenameStem,
  type MarkRenameCountryLabelMap,
  type MarkRenameCountryLang,
  type MarkRenameFieldKey,
} from '@/utils/markRename'

const STORAGE_KEY = 'youzi.markRename.v1'

const props = defineProps<{
  show: boolean
  previewRow: Shipment | null
  count: number
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  confirm: [
    payload: {
      fields: MarkRenameFieldKey[]
      separator: string
      folder: string
      countryLang: MarkRenameCountryLang
    },
  ]
}>()

const selected = ref<MarkRenameFieldKey[]>([...DEFAULT_MARK_RENAME_FIELDS])
const separator = ref('-')
const folderField = ref<MarkRenameFieldKey | ''>('')
const countryLang = ref<MarkRenameCountryLang>(DEFAULT_MARK_RENAME_COUNTRY_LANG)
const countryLabels = ref<MarkRenameCountryLabelMap>({})

const labelOf = Object.fromEntries(MARK_RENAME_FIELDS.map((item) => [item.key, item.label]))

const available = computed(() =>
  MARK_RENAME_FIELDS.filter((item) => !selected.value.includes(item.key)),
)

const folderOptions = computed(() => [
  { label: '不使用', value: '' },
  ...MARK_RENAME_FIELDS.map((item) => ({ label: item.label, value: item.key })),
])

const usesCountry = computed(
  () => selected.value.includes('countryCode') || folderField.value === 'countryCode',
)

const resolveOpts = computed(() => ({
  countryLang: countryLang.value,
  countryLabels: countryLabels.value,
}))

const previewName = computed(() => {
  const row = props.previewRow
  if (!row) return ''
  const file = `${previewMarkRenameStem(row, selected.value, separator.value, resolveOpts.value)}.pdf`
  const folder = previewMarkRenameFolder(row, folderField.value, resolveOpts.value)
  return folder ? `${folder}/${file}` : file
})

async function loadCountryLabels() {
  try {
    const res = await listDictByType('country_code')
    const map: MarkRenameCountryLabelMap = {}
    for (const item of res.items) {
      const code = (item.code || '').trim().toUpperCase()
      if (!code) continue
      map[code] = {
        zh: (item.value || '').trim(),
        en: (item.desc || '').trim(),
      }
    }
    countryLabels.value = map
  } catch {
    countryLabels.value = {}
  }
}

function loadStored() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as {
      fields?: unknown
      separator?: unknown
      folder?: unknown
      countryLang?: unknown
    }
    selected.value = normalizeStoredMarkRenameFields(parsed.fields)
    const sep = parsed.separator
    if (sep === '-' || sep === '_' || sep === ' ') separator.value = sep
    const folder = parsed.folder
    folderField.value =
      typeof folder === 'string' && MARK_RENAME_FIELDS.some((item) => item.key === folder)
        ? (folder as MarkRenameFieldKey)
        : ''
    countryLang.value = normalizeStoredMarkRenameCountryLang(parsed.countryLang)
  } catch {
    selected.value = [...DEFAULT_MARK_RENAME_FIELDS]
    separator.value = '-'
    folderField.value = ''
    countryLang.value = DEFAULT_MARK_RENAME_COUNTRY_LANG
  }
}

interface Rule {
  name: string
  fields: MarkRenameFieldKey[]
  separator: string
  folder: MarkRenameFieldKey | ''
  countryLang: MarkRenameCountryLang
}

interface RuleList {
  revision: number
  rules: Rule[]
}

const endpoint = '/api/v1/shipments/mark-rename-rules'
const defaultKey = STORAGE_KEY + '.default'
const message = useMessage()
const saved = ref<RuleList>({ revision: 0, rules: [] })
const active = ref('')
const preferred = ref('')
const editing = ref(false)
const newName = ref('')
const loading = ref(false)
const saving = ref(false)
const ready = ref(false)
let session = 0

const options = computed(() => [
  { value: '', label: '上次下载' },
  ...saved.value.rules.map(({ name }) => ({
    value: name, label: name === preferred.value ? name + ' · 默认' : name,
  })),
])

function currentSettings() {
  return {
    fields: selected.value.slice(),
    separator: separator.value,
    folder: folderField.value,
    countryLang: countryLang.value,
  }
}

function choose(name: string) {
  const rule = saved.value.rules.find(item => item.name === name)
  active.value = rule?.name ?? ''
  newName.value = ''
  if (rule) {
    selected.value = rule.fields.slice()
    separator.value = rule.separator
    folderField.value = rule.folder
    countryLang.value = rule.countryLang
  } else {
    selected.value = [...DEFAULT_MARK_RENAME_FIELDS]
    separator.value = '-'
    folderField.value = ''
    countryLang.value = DEFAULT_MARK_RENAME_COUNTRY_LANG
    loadStored()
  }
}

function setPreferred(name: string) {
  try {
    localStorage.setItem(defaultKey, name)
    preferred.value = name
  } catch {
    message.warning('浏览器无法保存默认规则')
  }
}

async function save(action: 'create' | 'update' | 'remove') {
  if (!ready.value || saving.value) return
  const name = action === 'create' ? newName.value.trim() : active.value
  if (!name || (action !== 'remove' && !selected.value.length)) return
  const rules = saved.value.rules.slice()
  const index = rules.findIndex(item => item.name === name)
  if (action === 'create') {
    if (index >= 0) return message.warning('规则名称已存在')
    rules.push({ name, ...currentSettings() })
  } else if (index < 0) return
  else if (action === 'remove') rules.splice(index, 1)
  else rules[index] = { name, ...currentSettings() }
  saving.value = true
  try {
    saved.value = await api<RuleList>(endpoint, {
      method: 'PUT', body: { revision: saved.value.revision, rules },
    })
    if (action === 'remove' && preferred.value === name) setPreferred('')
    choose(action === 'remove' ? preferred.value : name)
    message.success(action === 'remove' ? '规则已删除' : '规则已保存')
  } catch (error) {
    message.error(apiErrorMessage(error, '规则保存失败'))
  } finally {
    saving.value = false
  }
}

watch(() => props.show, async open => {
  const id = ++session
  if (!open) return
  editing.value = ready.value = false
  loading.value = true
  saved.value = { revision: 0, rules: [] }
  choose('')
  void loadCountryLabels()
  try {
    const result = await api<RuleList>(endpoint)
    if (id !== session) return
    saved.value = result
    ready.value = true
    try {
      preferred.value = localStorage.getItem(defaultKey) || ''
    } catch {
      preferred.value = ''
    }
    choose(preferred.value)
  } catch (error) {
    if (id === session) message.warning(apiErrorMessage(error, '规则加载失败，沿用上次下载设置'))
  } finally {
    if (id === session) loading.value = false
  }
}, { immediate: true })

function move(index: number, delta: number) {
  const next = index + delta
  if (next < 0 || next >= selected.value.length) return
  const copy = selected.value.slice()
  const [item] = copy.splice(index, 1)
  if (!item) return
  copy.splice(next, 0, item)
  selected.value = copy
}

function remove(key: MarkRenameFieldKey) {
  selected.value = selected.value.filter((item) => item !== key)
}

function add(key: MarkRenameFieldKey) {
  if (!selected.value.includes(key)) selected.value = [...selected.value, key]
}

function submit() {
  if (!selected.value.length) return
  const settings = currentSettings()
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings))
  } catch {
    message.warning('浏览器无法记住本次设置')
  }
  emit('confirm', settings)
  emit('update:show', false)
}
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    :title="'唛头重命名 · ' + count + ' 票'"
    :closable="!saving"
    :close-on-esc="!saving"
    :content-style="{ maxHeight: 'calc(100dvh - 165px)', overflowY: 'auto' }"
    :style="{ width: '480px', maxWidth: 'calc(100vw - 2rem)' }"
    :mask-closable="false"
    @update:show="emit('update:show', $event)"
  >
    <div class="flex items-center gap-2">
      <NSelect class="min-w-0 flex-1" :value="active" :options="options" :loading="loading"
        :disabled="!ready || saving" @update:value="choose" />
      <NButton :disabled="!ready || saving" @click="editing = !editing">
        {{ editing ? '收起配置' : '规则配置' }}
      </NButton>
    </div>
    <div v-if="editing" class="mt-2 space-y-2 rounded-lg border border-[var(--color-border)] p-2">
      <div class="flex gap-2">
        <NInput v-model:value="newName" :maxlength="48" placeholder="新规则名称" :disabled="saving" />
        <NButton :disabled="saving || !newName.trim() || !selected.length" @click="save('create')">
          另存为
        </NButton>
      </div>
      <div v-if="active" class="flex items-center gap-3">
        <NButton size="small" type="primary" secondary :disabled="saving || !selected.length" @click="save('update')">保存修改</NButton>
        <NButton text size="small" :disabled="saving" @click="setPreferred(active === preferred ? '' : active)">
          {{ active === preferred ? '取消默认' : '设为默认' }}
        </NButton>
        <NPopconfirm positive-text="删除" negative-text="取消" @positive-click="save('remove')">
          <template #trigger>
            <NButton class="ml-auto" text type="error" size="small" :disabled="saving">删除</NButton>
          </template>
          删除共享规则「{{ active }}」？
        </NPopconfirm>
      </div>
    </div>

    <fieldset :disabled="saving || loading" :inert="saving || loading" class="min-w-0">
      <ol class="mt-3 space-y-1.5">
        <li
          v-for="(key, index) in selected"
          :key="key"
          class="flex items-center gap-2 rounded-lg border border-[var(--color-border)] bg-[var(--color-elevated)] px-2 py-1.5"
        >
          <span class="w-5 shrink-0 text-center text-xs text-[var(--color-muted)]">{{ index + 1 }}</span>
          <span class="min-w-0 flex-1 text-sm text-[var(--color-fg)]">{{ labelOf[key] }}</span>
          <button
            type="button"
            class="cursor-pointer rounded border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-fg-secondary)] disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="index === 0"
            @click="move(index, -1)"
          >
            上移
          </button>
          <button
            type="button"
            class="cursor-pointer rounded border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-fg-secondary)] disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="index === selected.length - 1"
            @click="move(index, 1)"
          >
            下移
          </button>
          <button
            type="button"
            class="cursor-pointer rounded border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-fg-secondary)]"
            @click="remove(key)"
          >
            移除
          </button>
        </li>
      </ol>
      <p v-if="!selected.length" class="mt-2 text-xs text-[var(--color-muted)]">请至少加入一个字段。</p>

      <div v-if="available.length" class="mt-3 flex flex-wrap gap-1.5">
        <button
          v-for="item in available"
          :key="item.key"
          type="button"
          class="cursor-pointer rounded-full border border-[var(--color-border)] px-2.5 py-1 text-xs text-[var(--color-fg-secondary)] hover:bg-[var(--color-btn-ghost-hover)]"
          @click="add(item.key)"
        >
          + {{ item.label }}
        </button>
      </div>

      <div class="mt-4 space-y-2">
        <label class="flex items-center gap-2">
          <span class="w-14 shrink-0 text-sm text-[var(--color-fg-secondary)]">分隔符</span>
          <NSelect
            v-model:value="separator"
            class="min-w-0 flex-1"
            :options="MARK_RENAME_SEPARATORS.map((item) => ({ label: item.label, value: item.value }))"
          />
        </label>
        <label class="flex items-center gap-2">
          <span class="w-14 shrink-0 text-sm text-[var(--color-fg-secondary)]">文件夹</span>
          <NSelect v-model:value="folderField" class="min-w-0 flex-1" :options="folderOptions" />
        </label>
        <label v-if="usesCountry" class="flex items-center gap-2">
          <span class="w-14 shrink-0 text-sm text-[var(--color-fg-secondary)]">国家</span>
          <NSelect
            v-model:value="countryLang"
            class="min-w-0 flex-1"
            :options="MARK_RENAME_COUNTRY_LANG_OPTIONS.map((item) => ({ label: item.label, value: item.value }))"
          />
        </label>
      </div>

    </fieldset>
    <p v-if="previewName && selected.length" class="mt-3 break-all text-sm text-[var(--color-fg)]">
      预览：{{ previewName }}
    </p>

    <template #footer>
      <div class="flex items-center justify-end gap-2">
        <NButton :disabled="saving" @click="emit('update:show', false)">取消</NButton>
        <NButton type="primary" :disabled="loading || saving || !selected.length" @click="submit">{{ count > 1 || folderField ? '下载 ZIP' : '下载' }}</NButton>
      </div>
    </template>
  </NModal>
</template>
