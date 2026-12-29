/** 保留船公司提供的港口当地时间，避免转换成浏览器时区。 */
export function formatPortCallTime(value?: string | null, stacked = false): string {
  const text = value?.trim()
  if (!text) return '—'
  const match = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/.exec(text)
  return match ? match[1] + (stacked ? '\n' : ' ') + match[2] : text
}

/** 从航次摘要解析船名 / 航次（兼容仅填 vessel_voyage 的旧数据）。 */

export interface VesselVoyageLike {
  vesselName?: string | null
  voyageNo?: string | null
  vesselVoyage: string
}

export function resolveVesselName(v: VesselVoyageLike): string {
  const name = (v.vesselName || '').trim()
  if (name) return name
  const vv = (v.vesselVoyage || '').trim()
  const idx = vv.lastIndexOf('/')
  if (idx > 0) return vv.slice(0, idx).trim()
  return vv
}

export function resolveVoyageNo(v: VesselVoyageLike): string {
  const no = (v.voyageNo || '').trim()
  if (no) return no
  const vv = (v.vesselVoyage || '').trim()
  const idx = vv.lastIndexOf('/')
  if (idx > 0) return vv.slice(idx + 1).trim()
  return vv
}
