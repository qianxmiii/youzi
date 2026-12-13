<script setup lang="ts">
import {
  NButton,
  NSelect,
  NSwitch,
  useMessage,
} from 'naive-ui'
import { computed, onMounted, ref } from 'vue'
import {
  getWorldClocksSettings,
  updateWorldClocksSettings,
  type WorldClockZone,
  type WorldClocksSettings,
} from '@/api/worldClocks'
import { apiErrorMessage } from '@/utils/apiError'
import { ArrowDown, ArrowUp, Check, Clock3, Rows3, Sun, Moon, X } from 'lucide-vue-next'
import { formatWorldClockTime, getWorldClockDayPhase, useWorldClocks, setWorldClocksCache } from '@/composables/useWorldClocks'
import { densities, density, setDensity } from '@/composables/useDisplayDensity'
import {
  MAX_WORLD_CLOCK_ZONES,
  WORLD_CLOCK_PRESETS,
} from '@/constants/worldClockPresets'

const { tick } = useWorldClocks()
const previewTime = computed(() => tick.value || Date.now())
const message = useMessage()
const loaded = ref(false)
const locked = computed(() => !loaded.value || saving.value)
const loading = ref(false)
const saving = ref(false)

const enabled = ref(true)
const use24h = ref(true)
const zones = ref<WorldClockZone[]>([])

const addPick = ref<string | null>(null)

const addOptions = computed(() =>
  WORLD_CLOCK_PRESETS.filter((p) => !zones.value.some((z) => z.tz === p.tz)).map((p) => ({
    label: `${p.label} (${p.tz})`,
    value: p.tz,
  })),
)

async function load() {
  loading.value = true
  try {
    const res = await getWorldClocksSettings()
    apply(res)
    loaded.value = true
  } catch (e) {
    message.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function apply(res: WorldClocksSettings) {
  enabled.value = res.enabled
  use24h.value = res.use24h
  zones.value = res.zones.map((z) => ({ ...z }))
}

function addZone() {
  const tz = addPick.value
  if (!tz) return
  if (zones.value.length >= MAX_WORLD_CLOCK_ZONES) {
    message.warning(`最多 ${MAX_WORLD_CLOCK_ZONES} 个时区`)
    return
  }
  const preset = WORLD_CLOCK_PRESETS.find((p) => p.tz === tz)
  if (!preset) return
  zones.value.push({ tz: preset.tz, label: preset.label })
  addPick.value = null
}

function removeZone(index: number) {
  zones.value.splice(index, 1)
}

function moveZone(index: number, delta: number) {
  const next = index + delta
  if (next < 0 || next >= zones.value.length) return
  const copy = [...zones.value]
  const tmp = copy[index]
  copy[index] = copy[next]
  copy[next] = tmp
  zones.value = copy
}

async function save() {
  if (enabled.value && zones.value.length === 0) {
    message.warning('请至少保留一个时区，或关闭世界时间显示')
    return
  }
  saving.value = true
  try {
    const res = await updateWorldClocksSettings({
      enabled: enabled.value,
      use24h: use24h.value,
      zones: zones.value,
    })
    apply(res)
    setWorldClocksCache(res)
    message.success('世界时间已保存')
  } catch (e) {
    message.error(apiErrorMessage(e, '保存失败'))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="display-settings w-full gap-2 overflow-y-auto">
    <h2 class="page-h2">显示设置</h2>
    <div class="settings-grid grid shrink-0 items-start gap-3">
      <section class="panel min-w-0 p-4">
        <header class="setting-head">
          <Rows3 :size="17" />
          <h3>界面密度</h3>
          <span class="scope ml-auto">仅当前浏览器</span>
        </header>
        <div class="density-list mt-3 grid gap-2" role="group" aria-label="界面密度">
          <button v-for="item in densities" :key="item.value" type="button"
            class="density-option flex items-center gap-3 rounded-lg border px-3 py-2 text-sm"
            :aria-pressed="density.value === item.value" @click="setDensity(item.value)">
            <span class="flex h-10 w-12 flex-col justify-center" :style="{ gap: item.gap - 2 + 'px' }" aria-hidden="true">
              <span v-for="i in 3" :key="i" class="flex gap-1">
                <span class="size-1 rounded-sm bg-current"></span>
                <span class="h-1 flex-1 rounded-sm bg-current opacity-40"></span>
              </span>
            </span>
            {{ item.label }}
            <Check v-if="density.value === item.value" class="ml-auto" :size="16" />
          </button>
        </div>
      </section>

      <section class="panel min-w-0 p-4">
        <header class="setting-head">
          <Clock3 :size="17" />
          <h3>世界时间</h3>
          <span class="scope">全员共享</span>
          <NButton v-if="loaded" class="ml-auto" size="small" type="primary" :loading="saving" @click="save">保存</NButton>
          <NButton v-else class="ml-auto" size="small" :loading="loading" @click="load">重试</NButton>
        </header>
        <div class="my-3 flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
          <div class="flex items-center gap-2">顶栏显示<NSwitch size="small" aria-label="顶栏显示" v-model:value="enabled" :disabled="locked" /></div>
          <div class="flex items-center gap-2">24 小时制<NSwitch size="small" aria-label="24 小时制" v-model:value="use24h" :disabled="locked" /></div>
        </div>
        <div class="zones overflow-hidden rounded-lg border border-[var(--color-border)]">
          <div class="zone-row bg-[var(--color-btn-ghost-bg)] text-xs text-[var(--color-muted)]">
            <span title="从上到下对应顶栏从左到右">城市 · {{ zones.length }}/{{ MAX_WORLD_CLOCK_ZONES }}</span>
            <span>当地时间</span>
            <span class="text-center">操作</span>
          </div>
          <ul>
            <li v-for="(z, idx) in zones" :key="z.tz" class="zone-row border-t border-[var(--color-border)] text-sm">
              <div class="flex min-w-0 items-center gap-2" :title="z.label + ' · ' + z.tz">
                <span class="truncate font-medium">{{ z.label }}</span>
                <span class="zone-id truncate text-xs text-[var(--color-muted)]">{{ z.tz }}</span>
              </div>
              <div class="flex items-center gap-2 whitespace-nowrap font-medium tabular-nums">
                <Sun v-if="getWorldClockDayPhase(z.tz, previewTime) === 'day'" :size="15" class="text-amber-500" />
                <Moon v-else :size="15" class="text-indigo-400" />
                {{ formatWorldClockTime(z.tz, use24h, previewTime) }}
              </div>
              <div class="flex justify-center">
                <NButton size="tiny" circle quaternary title="上移" :aria-label="'上移' + z.label" :disabled="locked || idx === 0" @click="moveZone(idx, -1)">
                  <ArrowUp :size="15" />
                </NButton>
                <NButton size="tiny" circle quaternary title="下移" :aria-label="'下移' + z.label" :disabled="locked || idx === zones.length - 1" @click="moveZone(idx, 1)">
                  <ArrowDown :size="15" />
                </NButton>
                <NButton size="tiny" circle quaternary title="移除" :aria-label="'移除' + z.label" :disabled="locked" @click="removeZone(idx)">
                  <X :size="15" />
                </NButton>
              </div>
            </li>
          </ul>
          <p v-if="loaded && !zones.length" class="py-4 text-center text-sm text-[var(--color-muted)]">暂无时区</p>
        </div>
        <div class="mt-3 flex items-center gap-2">
          <NSelect v-model:value="addPick" size="small" class="min-w-0 flex-1" :options="addOptions"
            filterable clearable :placeholder="zones.length >= MAX_WORLD_CLOCK_ZONES ? '已达时区上限' : '搜索城市或时区'"
            :disabled="locked || zones.length >= MAX_WORLD_CLOCK_ZONES" />
          <NButton size="small" :disabled="locked || !addPick" @click="addZone">添加</NButton>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.display-settings, .zones { container-type: inline-size; }
.setting-head { display: flex; align-items: center; gap: 8px; min-height: 28px; font-size: 15px; font-weight: 600; }
.setting-head > svg { color: var(--color-accent-text); }
.scope { font-size: 12px; font-weight: 400; color: var(--color-muted); }
.density-option { border-color: var(--color-border); cursor: pointer; }
.density-option:hover, .density-option[aria-pressed="true"] { border-color: #8b5cf6; }
.density-option[aria-pressed="true"] { background: rgb(139 92 246 / 9%); color: var(--color-accent-text); font-weight: 600; }
.zone-row { display: grid; grid-template-columns: minmax(0, 1fr) 8rem 5rem; align-items: center; gap: 8px; padding: 8px 12px; }
li.zone-row:hover { background: var(--color-btn-ghost-bg); }
@container (min-width: 52rem) {
  .settings-grid { grid-template-columns: minmax(16rem, 28%) minmax(0, 1fr); }
}
@container (min-width: 31rem) and (max-width: 51.99rem) {
  .density-list { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container (max-width: 30rem) {
  .zone-id { display: none; }
  .zone-row { grid-template-columns: minmax(0, 1fr) 6.5rem 4.5rem; padding: 7px 4px; gap: 4px; }
}
</style>
