import { el, size } from './dom.js'

export function renderStorage(usage, { onPreview, onCleanup }) {
  const section = el('section', 'server-storage')
  section.id = 'server-storage'
  section.append(el('h2', 'section-title', '服务器空间'))
  const facts = el('div', 'storage-facts')
  for (const [key, label] of [['uploads', '上传素材'], ['results', '任务结果与日志'], ['download_cache', '下载缓存'], ['models', '模型权重'], ['runtimes', '程序与下载缓存']]) {
    const item = el('div')
    item.append(el('span', '', label), el('strong', '', size(usage?.[key] || 0)))
    facts.append(item)
  }
  const form = el('form', 'storage-form')
  const days = el('select')
  days.setAttribute('aria-label', '清理时保留的天数')
  for (const [value, text] of [[7, '保留最近 7 天'], [30, '保留最近 30 天'], [90, '保留最近 90 天'], [0, '清理全部已结束任务']]) {
    const option = el('option', '', text)
    option.value = String(value)
    days.append(option)
  }
  days.value = localStorage.getItem('open-mediakit-retention-days') || '30'
  const cache = el('input')
  cache.type = 'checkbox'
  const cacheLabel = el('label', 'storage-cache')
  cacheLabel.append(cache, document.createTextNode('同时清理下载缓存'))
  const button = el('button', 'secondary', '预览清理范围')
  button.type = 'submit'
  const message = el('p', 'storage-message')
  message.setAttribute('role', 'status')
  form.append(days, cacheLabel, button)
  section.append(facts, el('p', 'storage-description', '按保留天数筛选已结束任务和不再引用的素材。先预览再确认；进行中的任务、仍被其他任务引用的文件、模型与运行环境会保留。'), form, message)
  form.onsubmit = async event => {
    event.preventDefault()
    if (button.disabled) return
    button.disabled = true
    message.textContent = '正在计算可清理范围…'
    try {
      const plan = await onPreview({ days: Number(days.value), cache: cache.checked })
      localStorage.setItem('open-mediakit-retention-days', days.value)
      message.textContent = ''
      const dialog = el('dialog', 'storage-dialog')
      dialog.setAttribute('aria-labelledby', 'storage-cleanup-title')
      const title = el('h2', '', '确认清理服务器文件')
      title.id = 'storage-cleanup-title'
      const description = el('p', '', `将删除 ${plan.jobs} 个已结束任务、${plan.unused_files} 个未被引用的素材${plan.cache ? '及下载缓存' : ''}，预计释放 ${size(plan.bytes)}。`)
      const note = el('p', 'storage-warning', '任务记录和对应文件会永久删除，请先下载需要保留的结果。')
      const actions = el('div', 'storage-dialog-actions')
      const cancel = el('button', 'secondary', '取消')
      const confirm = el('button', 'danger', '确认清理')
      const error = el('p', 'model-error')
      confirm.type = cancel.type = 'button'
      confirm.disabled = plan.bytes === 0 && plan.jobs === 0 && plan.unused_files === 0
      actions.append(cancel, confirm)
      dialog.append(title, description, note, error, actions)
      document.body.append(dialog)
      let deleting = false
      dialog.addEventListener('cancel', event => { if (deleting) event.preventDefault() })
      dialog.onclose = () => { dialog.remove(); button.focus() }
      cancel.onclick = () => dialog.close()
      confirm.onclick = async () => {
        if (deleting) return
        deleting = true
        confirm.disabled = cancel.disabled = true
        confirm.textContent = '正在清理…'
        try {
          const result = await onCleanup(plan.id)
          dialog.close()
          message.textContent = `已清理 ${result.jobs} 个任务和 ${result.unused_files} 个素材，释放约 ${size(result.bytes)}。`
        } catch (failure) {
          error.textContent = failure.message
          confirm.disabled = cancel.disabled = false
          confirm.textContent = '确认清理'
        } finally { deleting = false }
      }
      dialog.showModal()
      cancel.focus()
    } catch (error) { message.textContent = error.message }
    finally { button.disabled = false }
  }
  return section
}
