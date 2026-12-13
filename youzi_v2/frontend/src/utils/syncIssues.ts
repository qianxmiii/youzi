export const issueKinds = ['配置问题', '网络异常', '授权异常', '其他'] as const
type Kind = typeof issueKinds[number]
type Rule = { kind: Kind; title: string; table?: string; pattern: RegExp }
const rules: Rule[] = [
  { kind: '授权异常', title: '授权失效或权限不足', pattern: /授权|鉴权|未登录|unauthorized|forbidden|\b40[13]\b/i },
  { kind: '配置问题', title: '承运商未匹配', pattern: /未匹配承运商|config\.vendors|承运商.*(?:未匹配|未配置)|未配置承运商/i, table: 'carrier_codes' },
  { kind: '配置问题', title: '渠道未匹配', pattern: /未(?:匹配|配置)渠道|渠道.*(?:未匹配|未配置)/, table: 'channel_codes' },
  { kind: '配置问题', title: '接口配置缺失', pattern: /缺少配置|未配置|请配置|配置文件/ },
  { kind: '网络异常', title: '请求超时', pattern: /timeout|timed out|超时/i },
  { kind: '网络异常', title: '连接异常', pattern: /connection|网络|连接|DNS|\b50[234]\b/i },
  { kind: '其他', title: '未找到运单', pattern: /无此运单|运单不存在|未找到运单/ },
  { kind: '其他', title: '缺少 DPS 运单 ID', pattern: /缺少.*运单\s*ID|无 waybillId/i },
]

export function parseSyncIssue(raw: string) {
  const text = raw.replace(/https?:\/\/\S+/gi, '[地址已隐藏]')
    .replace(/(?:\b(?:bearer|basic|authorization|cookie|password|[\w-]*token|api[_-]?key|secret)\b|密码|密钥)[\s\S]*/i, '[凭据已隐藏]')
  const match = text.match(/^(?:([^/：:\n]{1,80})\/)?([a-z0-9][\w-]{3,50})\s*[:：]\s*(.*)$/is)
  const shipment = match && /\d/.test(match[2]) && !/^http/i.test(match[2]) ? match[2] : ''
  const reason = shipment && match ? match[3] : text
  const rule = rules.find(r => r.pattern.test(reason)) ?? rules.find(r => r.pattern.test(text))
  const carrier = reason.match(/承运商「([^」]+)」/)?.[1]
  const title = rule?.title ?? '其他错误'
  return {
    kind: rule?.kind ?? '其他', table: rule?.table, shipment, reason,
    title: carrier ? title + ' · ' + carrier : title,
  }
}

export function groupSyncIssues(errors: string[]) {
  const groups = new Map<string, ReturnType<typeof parseSyncIssue>[]>()
  for (const error of errors) {
    const issue = parseSyncIssue(error)
    const key = issue.title === '其他错误' ? 'other:' + issue.reason : issue.title
    const rows = groups.get(key) ?? []
    rows.push(issue)
    groups.set(key, rows)
  }
  return [...groups.values()].sort((a, b) => b.length - a.length)
}
