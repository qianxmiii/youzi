import { computed } from 'vue'
import { useLocalStorage } from '@vueuse/core'
import type { GlobalThemeOverrides } from 'naive-ui'

export const densities = [
  { value: 'compact', label: '紧凑', font: 13, padding: '7px 10px', control: 28, page: 12, gap: 6 },
  { value: 'standard', label: '标准', font: 14, padding: '10px 12px', control: 32, page: 16, gap: 8 },
  { value: 'relaxed', label: '宽松', font: 15, padding: '13px 14px', control: 36, page: 20, gap: 12 },
] as const

const preference = useLocalStorage<string>('youzi.display.density', 'compact')
export const density = computed(() => densities.find(item => item.value === preference.value) ?? densities[0])
export function setDensity(value: string) {
  preference.value = value
}

export const densityTheme = computed<GlobalThemeOverrides>(() => {
  const { font, padding, control } = density.value
  return {
    common: { heightSmall: control + 'px' },
    DataTable: {
      fontSizeSmall: font + 'px', fontSizeMedium: font + 'px', fontSizeLarge: font + 'px',
      tdPaddingSmall: padding, tdPaddingMedium: padding, tdPaddingLarge: padding,
      thPaddingSmall: padding, thPaddingMedium: padding, thPaddingLarge: padding,
    },
  }
})
