import { $, el, size, formatClock } from './dom.js'
import { statuses, taskMessage, progressBar } from './tasks.js'
import { loadPreview, comparisonSource, addComparison } from './preview.js'

function downloadIcon() {
  const icon = el('span', 'glyph')
  icon.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v10m-4-4 4 4 4-4M5 18h14"/></svg>'
  return icon
}
export function createResultView({ api, title, isCurrent, onError, syncChrome }) {
  let activeId = null
  let views = []
  function releaseUrls() { for (const destroy of views) destroy(); views = [] }
  async function render(job, version) {
    const changed = activeId !== job.id
    activeId = job.id
    $('result-card').dataset.status = job.status
    $('job-state').hidden = false
    $('job-state').className = `status ${job.status}`
    $('job-state').textContent = statuses[job.status] || job.status
    $('job-id').textContent = job.id
    $('job-context').textContent = `${title(job.tool)} · ${new Date(job.created * 1000).toLocaleString([], { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`
    $('job-details').hidden = false
    if (changed) $('job-details').open = false
    $('cancel').hidden = !['queued', 'running'].includes(job.status)
    $('job-message').hidden = job.status === 'succeeded'
    $('job-message').textContent = job.error || ({ queued: '等待处理，可以继续使用其他工具。', running: '正在处理，可以继续使用其他工具，稍后从最近任务查看结果。', cancelled: '任务已取消。调整参数后可重新开始。' }[job.status] || '')
    const bar = progressBar(job)
    $('job-progress').replaceChildren(...(bar ? [bar] : []))
    if (['running', 'queued'].includes(job.status)) $('job-message').textContent = taskMessage(job)
    releaseUrls()
    $('outputs').replaceChildren()
    syncChrome()
    if (job.status !== 'succeeded') return
    for (const [index, artifact] of job.artifacts.entries()) {
      if (!isCurrent(version)) return
      const card = document.createElement('div')
      card.className = 'artifact'
      const header = el('header', 'artifact-info')
      const kind = artifact.media_type.startsWith('image/') ? '图片' : artifact.media_type.startsWith('video/') ? '视频' : artifact.media_type.startsWith('audio/') ? '音频' : '文件'
      const name = el('strong', 'artifact-name', artifact.name)
      const extension = artifact.name.split('.').pop().toUpperCase()
      const meta = el('p', 'artifact-meta', `${extension} · ${size(artifact.size)}`)
      const description = el('div', 'artifact-description')
      description.append(el('span', 'artifact-label', `${kind}文件`), name, meta)
      const measurements = el('span', 'artifact-measurements')
      description.append(measurements)
      const button = document.createElement('button')
      button.type = 'button'
      button.className = 'primary artifact-download'
      const buttonText = `下载${kind}`
      button.append(downloadIcon(), document.createTextNode(buttonText))
      button.onclick = async () => {
        try {
          button.disabled = true
          button.lastChild.textContent = '正在准备下载…'
          const file = await (await api(`/api/v1/files/${encodeURIComponent(artifact.id)}/download`, { method: 'POST' })).json()
          const link = document.createElement('a')
          link.href = file.download_url
          link.download = file.filename
          link.hidden = true
          document.body.append(link)
          try { link.click() } finally { link.remove() }
        } catch (error) { onError(error.message) }
        finally { button.disabled = false; button.lastChild.textContent = buttonText }
      }
      header.append(description, button)
      card.append(header)
      $('outputs').append(card)
      if (index < 3 && /^(image|video|audio)\//.test(artifact.media_type)) {
        const tag = artifact.media_type.startsWith('image/') ? 'img' : artifact.media_type.startsWith('video/') ? 'video' : 'audio'
        const surface = el('div', `artifact-preview ${tag}`)
        surface.setAttribute('aria-label', `${artifact.name} 预览`)
        card.classList.add('has-preview')
        if (tag === 'audio') card.classList.add('artifact-audio')
        card.prepend(surface)
        const options = { api, isCurrent: () => isCurrent(version) && activeId === job.id,
          onMetadata(preview) {
            const dimensions = tag === 'img' ? `${preview.naturalWidth} × ${preview.naturalHeight}` : tag === 'video' ? `${preview.videoWidth} × ${preview.videoHeight}` : ''
            const duration = tag !== 'img' && Number.isFinite(preview.duration) ? formatClock(preview.duration) : ''
            measurements.textContent = [dimensions, duration].filter(Boolean).join(' · ')
          },
        }
        const view = await loadPreview(surface, artifact, options)
        if (!options.isCurrent()) { view.destroy(); return }
        views.push(() => view.destroy())
        const source = comparisonSource(job, artifact)
        if (source) views.push(addComparison(surface, view, source, job, options))
      }

    }
  }
  return { render, releaseUrls, reset() { activeId = null; releaseUrls() } }
}
