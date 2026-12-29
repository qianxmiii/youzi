import type { Shipment } from '@/types/shipment'
import type { ListedFile, RenamePlanItem } from './shipmentFileRename'
import { podFilename } from './shipmentCopyFormat'

export type PodGrouping = 'original' | 'reference' | 'customer'

// Only match whole identifiers. Existing detail names start with the shipment number.
export function podCandidates(file: ListedFile): string[] {
  const stem = file.fileName.replace(/\.[^.]+$/, '').toUpperCase()
  if (stem.startsWith('~$') || file.fileName.startsWith('.')) return []
  const generated = stem.match(/^([A-Z0-9]+)(?: = .+)? POD(?:-\d+)?$/)
  if (generated) return [generated[1]]
  return [...new Set(stem.match(/[A-Z0-9]+/g)?.filter(part =>
    part.length >= 6 && part.length <= 48 && /\d/.test(part),
  ) ?? [])]
}

function safeFolder(value: string) {
  const name = value.replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').trim().slice(0, 150).replace(/[. ]+$/, '')
  return /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name) ? '_' + name : name
}

export function unmatchedPodNos(plans: RenamePlanItem[]): string[] {
  return [...new Set(plans.flatMap(plan => plan.status === 'unmatched' ? plan.unmatchedNos ?? [] : []))]
}

export function buildPodPlans(files: ListedFile[], rows: Shipment[], group: PodGrouping): RenamePlanItem[] {
  const byNo = new Map(rows.map(row => [row.shipmentNo.trim().toUpperCase(), row]))
  const taken = new Set(files.map(file => file.relativePath.toUpperCase()))
  const plans: RenamePlanItem[] = []
  const batches = new Map<Shipment, RenamePlanItem[]>()
  const folders = new Map<string, string>()
  const owners = new Set<string>()
  const sorted = [...files].sort((a, b) => a.relativePath.localeCompare(b.relativePath, 'zh', { numeric: true }))
  for (const file of sorted) {
    const candidates = podCandidates(file)
    const matches = candidates.map(key => byNo.get(key)).filter((r): r is Shipment => !!r)
    const dpsNumbers = candidates.filter(key => key.startsWith('DPS'))
    const displayNumbers = matches.length ? matches.map(row => row.shipmentNo)
      : dpsNumbers.length ? dpsNumbers : candidates
    const sourcePath = file.relativePath
    const plan: RenamePlanItem = {
      sourcePath, targetPath: sourcePath, folderName: sourcePath.slice(0, -file.fileName.length).replace(/\/$/, ''),
      newName: file.fileName, shipmentNo: displayNumbers.join('、'), status: matches.length > 1 ? 'ambiguous' : 'unmatched',
      unmatchedNos: matches.length === 0 ? displayNumbers : undefined,
      ambiguousNos: matches.length > 1 ? displayNumbers : undefined,
    }
    plans.push(plan)
    if (matches.length !== 1) continue
    const row = matches[0]
    if (group !== 'original') {
      const key = (group === 'reference' ? row.refShipmentNo : row.customer)?.trim() || ''
      const base = safeFolder(key)
      if (base) {
        if (!folders.has(key)) {
          let name = base
          for (let i = 2; owners.has(name.toUpperCase()); i++) name = base + '-' + i
          folders.set(key, name)
          owners.add(name.toUpperCase())
        }
        plan.folderName = folders.get(key)!
      } else {
        plan.warning = group === 'reference' ? '缺关联单号，原地改名' : '缺客户，原地改名'
      }
    }
    const batch = batches.get(row) ?? []
    batch.push(plan)
    batches.set(row, batch)
  }
  for (const [row, batch] of batches) {
    // Keep existing POD numbering stable when new files are added.
    const rank = (p: RenamePlanItem) => Number(p.newName.match(/ POD(?:-(\d+))?(?:\.[^.]+)?$/i)?.[1] ?? Infinity)
    batch.sort((a, b) => rank(a) - rank(b))
    batch.forEach((plan, index) => {
      const ext = plan.newName.match(/\.[^.]+$/)?.[0] ?? ''
      plan.newName = podFilename(row, ext, batch.length > 1 ? index + 1 : undefined)
      plan.targetPath = [plan.folderName, plan.newName].filter(Boolean).join('/')
      const target = plan.targetPath.toUpperCase()
      plan.status = target === plan.sourcePath.toUpperCase() ? 'skip-same' : taken.has(target) ? 'conflict' : 'ready'
      taken.add(target)
    })
  }
  return plans
}
