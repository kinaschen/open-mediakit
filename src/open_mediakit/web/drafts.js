/** Local working drafts, unrelated to task history or reusable presets. */
export class DraftStore {
  constructor(onError = () => {}) {
    this.items = new Map()
    this.media = new Map()
    this.database = null
    this.onError = onError
    this.failed = false
    this.pending = Promise.resolve()
  }
  warn() {
    if (!this.failed) this.onError()
    this.failed = true
  }
  async open() {
    try {
      this.database = await new Promise((resolve, reject) => {
        const request = indexedDB.open('open-mediakit-workspace', 1)
        request.onupgradeneeded = () => {
          request.result.createObjectStore('drafts')
          request.result.createObjectStore('media')
        }
        request.onsuccess = () => resolve(request.result)
        request.onerror = () => reject(request.error)
        request.onblocked = () => reject(new Error('storage blocked'))
      })
      const read = name => new Promise((resolve, reject) => {
        const store = this.database.transaction(name).objectStore(name)
        const request = store.openCursor()
        const entries = new Map()
        request.onsuccess = () => {
          const cursor = request.result
          if (cursor) { entries.set(cursor.key, cursor.value); cursor.continue() }
          else resolve(entries)
        }
        request.onerror = () => reject(request.error)
      })
      const [items, media] = await Promise.all([read('drafts'), read('media')])
      this.items = items
      this.media = media
    } catch { this.warn() }
    return this
  }
  get(name) {
    const value = this.items.get(name)
    return value ? { ...value, files: this.media.get(name) || {} } : null
  }
  save(name, draft) {
    const { files, ...values } = draft
    const previous = this.media.get(name) || {}
    const changed = Object.keys({ ...previous, ...files }).some(key => {
      const before = previous[key] || []
      const after = files[key] || []
      return before.length !== after.length || before.some((file, index) => file !== after[index])
    })
    const media = Object.fromEntries(Object.entries(files).map(([key, list]) => [key, [...list]]))
    this.items.set(name, structuredClone(values))
    this.media.set(name, media)
    if (!this.database) return Promise.resolve()
    this.pending = this.pending.then(() => {
      if (this.failed) return
      return new Promise((resolve, reject) => {
      const transaction = this.database.transaction(changed ? ['drafts', 'media'] : ['drafts'], 'readwrite')
      transaction.objectStore('drafts').put(values, name)
      if (changed) transaction.objectStore('media').put(media, name)
      transaction.oncomplete = resolve
      transaction.onabort = () => reject(transaction.error)
      transaction.onerror = () => reject(transaction.error)
      })
    }).catch(() => this.warn())
    return this.pending
  }
  async clear() {
    await this.pending
    this.items.clear()
    this.media.clear()
    if (!this.database) return
    await new Promise((resolve, reject) => {
      const transaction = this.database.transaction(['drafts', 'media'], 'readwrite')
      transaction.objectStore('drafts').clear()
      transaction.objectStore('media').clear()
      transaction.oncomplete = resolve
      transaction.onabort = () => reject(transaction.error)
    })
  }
}

export function captureValues(root) {
  return Object.fromEntries([...root.querySelectorAll('[data-parameter]')].map(input => [input.dataset.parameter, input.type === 'checkbox' ? input.checked : input.value]))
}
