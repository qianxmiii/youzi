import { shallowReactive } from 'vue'
import type { DpsExportJobType } from './dpsExportWithProgress'
import { supportsDirectoryPicker } from './shipmentFileRename'

type Directory = FileSystemDirectoryHandle & {
  requestPermission(options: { mode: 'readwrite' }): Promise<PermissionState>
}

export const folderLabels = {
  packinglist: '箱单发票',
  warehouseEntry: '进仓单',
  warehouseform: '排仓单',
}
export type FolderKey = keyof typeof folderLabels
export const folderKeys = Object.keys(folderLabels) as FolderKey[]
export const directories = shallowReactive<Partial<Record<FolderKey, Directory | null>>>({})

export function folderKey(type: DpsExportJobType): FolderKey | null {
  switch (type) {
    case 'packinglist':
    case 'warehouseform':
    case 'warehouseEntry': return type
    case 'warehouseEntryPdf': return 'warehouseEntry'
    default: return null
  }
}

export const canPickDirectory = supportsDirectoryPicker()

// Keep the handle on the user's device. Only request write access from a click.
function storedDirectory(key: FolderKey, value?: Directory | null): Promise<Directory | null> {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('youzi.markDownloads', 1)
    open.onupgradeneeded = () => open.result.createObjectStore('folders')
    open.onerror = () => reject(open.error)
    open.onsuccess = () => {
      const db = open.result
      try {
        const tx = db.transaction('folders', value === undefined ? 'readonly' : 'readwrite')
        const store = tx.objectStore('folders')
        const read = value === undefined ? store.get(key) : null
        if (value === null) store.delete(key)
        else if (value) store.put(value, key)
        tx.oncomplete = () => resolve(read?.result ?? null)
        tx.onabort = () => reject(tx.error)
      } catch (e) {
        reject(e)
      } finally {
        db.close()
      }
    }
  })
}

if (canPickDirectory) {
  for (const key of folderKeys) {
    void storedDirectory(key).then(dir => {
      if (!(key in directories)) directories[key] = dir
    }).catch(() => {})
  }
}

export async function selectDirectory(key: FolderKey, reset = false) {
  const browser = window as unknown as Window & {
    showDirectoryPicker(options: { mode: 'readwrite'; id: string }): Promise<Directory>
  }
  const dir = reset ? null : await browser.showDirectoryPicker({ mode: 'readwrite', id: 'youzi-' + key })
  await storedDirectory(key, dir)
  directories[key] = dir
}

async function writeUnique(dir: FileSystemDirectoryHandle, name: string, data: Blob) {
  const ext = name.slice(name.lastIndexOf('.'))
  const stem = name.slice(0, -ext.length)
  for (let i = 1; i <= 10000; i++) {
    const candidate = i === 1 ? name : stem + ' (' + i + ')' + ext
    try {
      await dir.getFileHandle(candidate)
      continue
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'NotFoundError')) throw e
    }
    const file = await dir.getFileHandle(candidate, { create: true })
    const stream = await file.createWritable()
    try {
      await stream.write(data)
      await stream.close()
      return
    } catch (error) {
      await stream.abort().catch(() => {})
      throw error
    }
  }
  throw new Error('同名文件过多')
}

type DocumentFile = { path: string; data: Blob }

async function documentFiles(blob: Blob, filename: string, allowed: RegExp,
  budget = { total: 0 }, depth = 0): Promise<DocumentFile[]> {
  if (!/\.zip$/i.test(filename)) return [{ path: filename, data: blob }]
  const { unzip } = await import('fflate')
  const bytes = new Uint8Array(await blob.arrayBuffer())
  if (depth >= 2) throw new Error("压缩层级过多")
  const names = new Set<string>()
  let invalid = false
  const entries = await new Promise<Record<string, Uint8Array>>((resolve, reject) => {
    unzip(bytes, {
      filter(entry) {
        if (entry.name.endsWith('/')) return false
        budget.total += entry.originalSize
        if (names.has(entry.name) || budget.total > 512 * 1024 * 1024 ||
          !(allowed.test(entry.name) || /\.zip$/i.test(entry.name))) invalid = true
        names.add(entry.name)
        return !invalid
      },
    }, (error, files) => error ? reject(error) : resolve(files))
  })
  if (invalid || !Object.keys(entries).length) throw new Error('压缩包不适合直接保存')
  const files: DocumentFile[] = []
  for (const [path, bytes] of Object.entries(entries)) {
    const data = new Blob([new Uint8Array(bytes)])
    if (/\.zip$/i.test(path)) {
      const nested = await documentFiles(data, path, allowed, budget, depth + 1)
      for (const item of nested) files.push({ path: path.slice(0, -4) + '/' + item.path, data: item.data })
    } else files.push({ path, data })
  }
  return files
}

export async function saveDocumentFiles(root: FileSystemDirectoryHandle, blob: Blob, filename: string,
  progress: (done: number, total: number) => void) {
  const allowed = /\.(xlsx?|pdf|csv)$/i
  const files = await documentFiles(blob, filename, allowed)
  const paths = files.map(({ path }) => path.replaceAll('\\', '/').split('/'))
  for (const parts of paths) {
    if (parts.some(p => !p || /[. ]$|[<>:"|?*\x00-\x1f]/.test(p)) || !allowed.test(parts.at(-1)!)) {
      throw new Error('单据路径或格式不支持')
    }
  }
  const write = async () => {
    for (const [i, file] of files.entries()) {
      let dir = root
      const parts = paths[i]!
      for (const folder of parts.slice(0, -1)) dir = await dir.getDirectoryHandle(folder, { create: true })
      await writeUnique(dir, parts.at(-1)!, file.data)
      progress(i + 1, files.length)
    }
  }
  if (navigator.locks) await navigator.locks.request('youzi.saveMarks', write)
  else await write()
  return files.length
}
