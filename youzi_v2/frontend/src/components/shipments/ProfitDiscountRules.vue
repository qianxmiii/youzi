<script setup lang="ts">
import { computed, ref } from 'vue'
import { NButton, NInput, NInputNumber, NModal, NPopconfirm, NSelect, NSwitch, useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { apiErrorMessage } from '@/utils/apiError'

interface Rule {
  name: string
  channels: string[]
  enabled: boolean
  minRate?: number | null
  minPerKg?: number | null
  tiers?: { floor: number | null; price: number | null }[]
}
interface Config {
  revision: number
  rules: Rule[]
  channels: { label: string; value: string }[]
}

const props = defineProps<{ disabled: boolean; warning?: boolean }>()
const title = props.warning ? '低利润预警' : '比重减规则'
const emit = defineEmits<{ saved: [] }>()
const endpoint = '/api/v1/shipment-profit/' + (props.warning ? 'warning-rules' : 'discount-rules')
const message = useMessage()
const config = ref<Config>()
const busy = ref(false)
const index = ref(0)
const current = computed(() => config.value?.rules[index.value])
const options = computed(() => {
  const data = config.value
  if (!data) return []
  const assigned = new Map<string, string>()
  const choices = new Map(data.channels.map(c => [c.value, c.label]))
  data.rules.forEach((rule, i) => {
    for (const code of rule.channels) {
      if (i !== index.value) assigned.set(code, rule.name || '其他规则')
      if (!choices.has(code)) choices.set(code, code)
    }
  })
  return Array.from(choices, ([value, label]) => ({
    value, disabled: assigned.has(value),
    label: assigned.has(value) ? label + ' · ' + assigned.get(value) : label,
  }))
})

async function open() {
  busy.value = true
  try {
    index.value = 0
    config.value = await api<Config>(endpoint)
  } catch (e) {
    message.error(apiErrorMessage(e, title + '加载失败'))
  } finally {
    busy.value = false
  }
}

function addRule() {
  if (!config.value || !current.value) return
  const { minRate, minPerKg, tiers } = current.value
  const values = props.warning ? { minRate, minPerKg } : { tiers: tiers?.map(t => ({ ...t })) }
  config.value.rules.push({ name: '', enabled: true, channels: [], ...values })
  index.value = config.value.rules.length - 1
}

function removeRule() {
  if (!index.value) return
  config.value?.rules.splice(index.value, 1)
  index.value--
}

async function save() {
  if (!config.value || busy.value) return
  const { revision, rules } = config.value
  const names = new Set<string>()
  for (const [i, rule] of rules.entries()) {
    const invalid = (reason: string) => {
      index.value = i
      message.warning(reason)
    }
    rule.name = rule.name.trim()
    if (!rule.name || names.has(rule.name)) return invalid('规则名称不能为空或重复')
    names.add(rule.name)
    if (i && !rule.channels.length) return invalid('请选择适用渠道')
    if (props.warning) {
      if (rule.enabled && rule.minRate == null && rule.minPerKg == null) return invalid('请至少填写一个预警下限')
      continue
    }
    if (!rule.tiers?.length) {
      if (rule.enabled) return invalid('启用比重减规则前请添加档位')
      continue
    }
    if (rule.tiers.some(t => t.floor == null || t.floor < 0 || t.price == null || t.price <= 0)) {
      return invalid('请填写比重下限和大于零的优惠单价')
    }
    if (new Set(rule.tiers.map(t => t.floor)).size !== rule.tiers.length) return invalid('比重下限不能重复')
  }
  busy.value = true
  try {
    await api(endpoint, { method: 'PUT', body: { revision, rules } })
    config.value = undefined
    message.success(title + '已保存')
    emit('saved')
  } catch (e) {
    message.error(apiErrorMessage(e, '保存失败'))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <NButton size="small" :disabled="disabled" :loading="busy" @click="open">{{ title }}</NButton>
  <NModal :show="!!config" preset="card" :title="title" style="width: min(740px, 95vw)"
    :mask-closable="false" :closable="!busy" :close-on-esc="!busy"
    @update:show="show => { if (!show) config = undefined }">
    <div v-if="config && current" class="grid grid-cols-[165px_minmax(0,1fr)] gap-5" :inert="busy">
      <div class="max-h-[60vh] space-y-1 overflow-auto">
        <button v-for="(rule, i) in config.rules" :key="i" type="button"
          class="flex w-full cursor-pointer items-center gap-1 rounded-lg px-2 py-2 text-left text-sm"
          :class="i === index ? 'bg-violet-500/12 text-violet-500' : 'hover:bg-gray-500/10'"
          @click="index = i">
          <span class="flex-1 truncate" :title="rule.name">{{ rule.name || '新规则' }}</span>
          <span class="text-xs opacity-70">{{ !rule.enabled ? '停用' : i ? rule.channels.length : '默认' }}</span>
        </button>
        <NButton block dashed size="small" :title="warning ? '沿用当前下限' : '沿用当前档位'" @click="addRule">+ 新增规则</NButton>
      </div>
      <div :key="index" class="max-h-[60vh] space-y-3 overflow-auto pr-2">
        <div class="flex items-center gap-2">
          <NInput v-model:value="current.name" placeholder="规则名称" :maxlength="48" />
          <NSwitch v-model:value="current.enabled" size="small" :aria-label="'启用' + title" />
          <NPopconfirm v-if="index" positive-text="删除" negative-text="取消" @positive-click="removeRule">
            <template #trigger><NButton text type="error" size="small">删除</NButton></template>
            删除后，关联渠道将使用默认规则。
          </NPopconfirm>
        </div>
        <NSelect v-if="index" v-model:value="current.channels" filterable multiple clearable
          :max-tag-count="3" :options="options" placeholder="选择渠道（可多选）" />
        <div v-else class="text-xs text-[var(--color-muted)]">适用于未绑定专属规则的渠道</div>
        <div v-if="warning" class="grid grid-cols-2 gap-3 text-sm">
          <label>最低利润率（%）
            <NInputNumber v-model:value="current.minRate" class="mt-1" :min="0" :max="100" clearable
              :show-button="false" :precision="2" placeholder="不限" @update:value="v => { if (v != null && current) current.enabled = true }" />
          </label>
          <label>最低利润（元/kg）
            <NInputNumber v-model:value="current.minPerKg" class="mt-1" :min="0" clearable
              :show-button="false" :precision="2" placeholder="不限" @update:value="v => { if (v != null && current) current.enabled = true }" />
          </label>
        </div>
        <template v-else-if="current.tiers">
        <div class="grid grid-cols-[1fr_1fr_36px] items-center gap-2 text-xs">
          <span>比重 ≥（kg/m³）</span><span>优惠单价（元/kg，填正数）</span><span />
          <template v-for="(tier, i) in current.tiers" :key="i">
            <NInputNumber v-model:value="tier.floor" size="small" :min="0" :show-button="false" placeholder="比重下限" />
            <NInputNumber v-model:value="tier.price" size="small" :precision="2" :min="0" :show-button="false" placeholder="优惠单价" />
            <NButton text size="tiny" :disabled="current.enabled && current.tiers.length === 1" @click="current.tiers.splice(i, 1)">移除</NButton>
          </template>
        </div>
        <NButton size="small" block dashed @click="current.tiers.push({ floor: null, price: null })">+ 添加档位</NButton>
        </template>
      </div>
    </div>
    <template #footer>
      <div class="flex justify-end gap-2">
        <NButton :disabled="busy" @click="config = undefined">取消</NButton>
        <NButton type="primary" :loading="busy" @click="save">保存全部</NButton>
      </div>
    </template>
  </NModal>
</template>
