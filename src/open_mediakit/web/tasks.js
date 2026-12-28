import { el, formatClock } from './dom.js'

export const statuses = { queued: '排队中', running: '处理中', succeeded: '已完成', failed: '处理失败', cancelled: '已取消' }
export function taskMessage(job) {
  if (job.status === 'queued') return `排队第 ${job.queue_position || '—'} 位`
  if (job.status === 'running') {
    const progress = job.progress || {}
    return [progress.message || '正在准备处理', progress.total > 0 ? `${Math.min(progress.completed, progress.total)} / ${progress.total} ${progress.unit || ''}` : '', job.elapsed_seconds != null ? `已用时 ${formatClock(job.elapsed_seconds)}` : ''].filter(Boolean).join(' · ')
  }
  return job.error || (job.elapsed_seconds != null ? `处理用时 ${formatClock(job.elapsed_seconds)}` : statuses[job.status])
}
export function progressBar(job) {
  if (job.status !== 'running' || !(job.progress?.total > 0)) return null
  const bar = el('progress', 'task-progress')
  bar.max = job.progress.total
  bar.value = Math.max(0, Math.min(job.progress.completed, bar.max))
  bar.setAttribute('aria-label', job.progress.message || '处理进度')
  return bar
}
export function renderTasks(container, jobs, { title, open, cancel, filter = 'all' }) {
  container.replaceChildren()
  const visible = jobs.filter(job => filter === 'all' || (filter === 'active' ? ['queued', 'running'].includes(job.status) : !['queued', 'running'].includes(job.status)))
  if (!visible.length) {
    const empty = el('div', 'task-empty')
    const messages = { active: '当前没有进行中的任务', finished: '暂无已结束的任务' }
    empty.append(el('strong', '', messages[filter] || '暂无处理任务'))
    if (!jobs.length) empty.append(el('p', '', '选择工具并开始处理后，任务会显示在这里。'))
    container.append(empty)
    return
  }
  for (const job of visible) {
    const row = el('div', 'task-row')
    row.dataset.jobId = job.id
    const hit = el('button', 'task-open')
    hit.type = 'button'
    const name = el('strong', '', title(job.tool))
    const description = el('span', 'task-description', taskMessage(job))
    hit.append(name, description)
    if (job.source_names?.length) hit.insertBefore(el('span', 'task-source', job.source_names.join('、')), description)
    const progress = progressBar(job)
    if (progress) hit.append(progress)
    hit.append(el('small', 'task-date', new Date(job.created * 1000).toLocaleString()))
    hit.onclick = () => open(job.id)
    const actions = el('div', 'task-actions')
    actions.append(el('span', `status ${job.status}`, statuses[job.status]))
    if (['queued', 'running'].includes(job.status)) {
      const button = el('button', 'quiet', '取消')
      button.type = 'button'
      button.onclick = async () => {
        button.disabled = true
        try { await cancel(job.id) } finally { button.disabled = false }
      }
      actions.append(button)
    }
    row.append(hit, actions)
    container.append(row)
  }
}
