import { onActivated, onDeactivated, onUnmounted } from 'vue'

const listeners = new Set<() => void>()
let timer: ReturnType<typeof setTimeout> | undefined

// Task history and the scheduler can report the same completion independently.
let lastCompletion = ''
export function observeServerRun(id: string, running: boolean) {
  if (running) {
    if (lastCompletion === id) lastCompletion = ''
    return
  }
  if (lastCompletion === id) return
  lastCompletion = id
  invalidateWorkspace()
}

export function invalidateWorkspace() {
  if (timer) return
  timer = setTimeout(() => {
    timer = undefined
    for (const notify of listeners) notify()
  }, 250)
}

// KeepAlive pages read the latest data once when they become visible again.
export function useWorkspaceRefresh(reload: () => void, refreshOnReturn = true) {
  let active = true
  let dirty = false
  function notify() {
    if (active) reload()
    else dirty = true
  }
  listeners.add(notify)
  onDeactivated(() => { active = false })
  onActivated(() => {
    active = true
    if (dirty && refreshOnReturn) reload()
    dirty = false
  })
  onUnmounted(() => listeners.delete(notify))
}
