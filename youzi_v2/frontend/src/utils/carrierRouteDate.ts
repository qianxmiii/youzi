// 原文是目的地日历日期。只有缺年份时才借用轨迹时间，跨年取最近的一年。
export function carrierRouteDate(text: string, trackingTime: string): string | null {
  const anchor = Date.parse((trackingTime || '').slice(0, 10) + 'T00:00:00Z')
  const year = new Date(anchor).getUTCFullYear()
  const dates = new Set<string>()
  const pattern = /(?<![A-Za-z0-9])(?:(\d{4})[-/.年])?(\d{1,2})[-/月.](\d{1,2})日?(?!\d)/g
  for (const match of (text || '').matchAll(pattern)) {
    const [, yyyy, mm, dd] = match
    // 无年份的小数、电话和编号片段不当作日期。
    if (!yyyy && (match[0].includes('.') || /\d[-/.]$/.test(text.slice(0, match.index))
      || /^([-/.]\d|[a-z])/i.test(text.slice(match.index + match[0].length)))) continue
    if (!yyyy && !Number.isFinite(anchor)) return null
    const years = yyyy ? [Number(yyyy)] : [year - 1, year, year + 1]
    const candidates = years.map(y => new Date(Date.UTC(y, Number(mm) - 1, Number(dd))))
      .filter(d => d.getUTCMonth() === Number(mm) - 1 && d.getUTCDate() === Number(dd))
    if (!candidates.length) return null
    const distance = (d: Date) => Math.abs(d.getTime() - anchor)
    const date = candidates.sort((a, b) => distance(a) - distance(b))[0]
    if (!yyyy && distance(date) > 183 * 86400000) return null
    dates.add(date.toISOString().slice(0, 10))
  }
  return dates.size === 1 ? [...dates][0] : null
}
