import { el, formatClock } from './dom.js'

// Named HTTP URLs stream through the browser. Refresh only an expired grant;
// codec failures stay visible rather than entering an endless retry loop.
export async function loadPreview(surface, file, { api, isCurrent, onMetadata = () => {} }) {
  const kind = file.media_type.startsWith('image/') ? 'img' : file.media_type.startsWith('video/') ? 'video' : 'audio'
  const media = el(kind)
  let expires = 0
  let recovering = false
  let disposed = false
  let restores = 0
  media.dataset.fileId = file.id
  if (kind === 'img') media.alt = file.name
  else { media.controls = true; media.preload = 'metadata'; media.setAttribute('controlslist', 'nodownload') }
  const note = el('span', 'preview-note', '正在加载预览…')
  surface.replaceChildren(note, media)
  const alive = () => !disposed && isCurrent()
  async function refresh() {
    const saved = kind === 'img' ? null : { time: media.currentTime || 0, playing: !media.paused }
    const grant = await (await api(`/api/v1/files/${encodeURIComponent(file.id)}/download`, { method: 'POST' })).json()
    if (!alive()) return
    expires = grant.expires_at || Infinity
    if (saved?.time) media.addEventListener('loadedmetadata', () => {
      media.currentTime = Math.min(saved.time, media.duration || saved.time)
      if (saved.playing) media.play().catch(() => {})
    }, { once: true })
    media.src = grant.download_url
  }
  function fail(message) {
    note.textContent = message
    const retry = el('button', 'secondary preview-retry', '重试预览')
    retry.type = 'button'
    retry.onclick = async () => {
      restores = 0
      surface.replaceChildren(note, media)
      note.textContent = '正在重新加载…'
      try { await refresh() } catch { fail('预览加载失败，仍可下载文件。') }
    }
    surface.replaceChildren(note, retry)
  }
  media.addEventListener(kind === 'img' ? 'load' : 'loadedmetadata', () => {
    if (!alive()) return
    note.remove()
    onMetadata(media)
  })
  media.addEventListener('error', async () => {
    if (!alive() || recovering) return
    if (Date.now() / 1000 >= expires - 10 && restores++ < 2) {
      recovering = true
      try { await refresh() } catch { fail('预览链接刷新失败，点击重试。') }
      finally { recovering = false }
    } else fail('浏览器无法预览此格式，可下载后查看或重试。')
  })
  try { await refresh() } catch { if (alive()) fail('预览加载失败，仍可下载文件。') }
  return { media, destroy() { disposed = true; if (kind !== 'img') { media.pause(); media.removeAttribute('src'); media.load() } } }
}

const videoTools = new Set(['video.trim', 'video.upscale', 'video.depth', 'video.remove_subtitles', 'video.erase', 'video.face_blur', 'video.mute'])
export function comparisonSource(job, artifact) {
  const type = artifact.media_type.split('/')[0]
  if (type === 'image' && job.tool.startsWith('image.')) return job.sources?.find(file => file.media_type.startsWith('image/'))
  if (type === 'video' && videoTools.has(job.tool)) return job.sources?.find(file => file.media_type.startsWith('video/'))
  return null
}

export function addComparison(surface, result, source, job, options) {
  const toolbar = el('div', 'comparison-toolbar')
  const toggle = el('button', 'secondary comparison-toggle', '与原素材对比')
  toggle.type = 'button'
  toggle.setAttribute('aria-pressed', 'false')
  toolbar.append(toggle)
  surface.before(toolbar)
  let opened = false
  let original = null
  let controls = null
  let panes = null
  const extra = []
  const video = result.media.tagName === 'VIDEO'
  const listeners = []
  const listen = (node, event, callback) => { node.addEventListener(event, callback); listeners.push(() => node.removeEventListener(event, callback)) }
  toggle.onclick = async () => {
    opened = !opened
    toggle.textContent = opened ? '仅看结果' : '与原素材对比'
    toggle.setAttribute('aria-pressed', String(opened))
    surface.classList.toggle('is-comparing', opened)
    if (!panes) {
      toggle.disabled = true
      panes = el('div', 'comparison-panes')
      const left = el('div', 'comparison-pane comparison-original')
      const right = el('div', 'comparison-pane comparison-result')
      const before = el('div', 'comparison-media')
      const after = el('div', 'comparison-media')
      left.append(el('span', 'comparison-label', '原素材'), before)
      right.append(el('span', 'comparison-label', '处理结果'), after)
      after.append(result.media)
      panes.append(left, right)
      surface.replaceChildren(panes)
      controls = el('div', 'comparison-controls')
      toolbar.append(controls)
      original = await loadPreview(before, source, { ...options, onMetadata: () => {} })
      extra.push(original)
      if (video) {
        original.media.muted = true
        original.media.controls = false
        const play = el('button', 'secondary comparison-play', '同步播放')
        play.type = 'button'
        const clock = el('span', 'comparison-clock', '0:00')
        const seek = el('input', 'comparison-seek')
        seek.type = 'range'; seek.min = '0'; seek.max = '1'; seek.step = '0.01'; seek.value = '0'
        seek.setAttribute('aria-label', '对比播放位置')
        const offset = job.tool === 'video.trim' ? Number(job.parameters?.start || 0) : 0
        function sync(force = false) {
          if (!opened) return
          const time = result.media.currentTime + offset
          if (force || Math.abs(original.media.currentTime - time) > 0.15) {
            if (original.media.readyState >= 1) original.media.currentTime = time
          }
          seek.max = String(result.media.duration || 1)
          seek.value = String(result.media.currentTime)
          clock.textContent = `${formatClock(result.media.currentTime)} / ${formatClock(result.media.duration)}`
        }
        play.onclick = () => {
          if (result.media.paused) result.media.play().catch(() => {})
          else result.media.pause()
        }
        seek.oninput = () => { result.media.currentTime = Number(seek.value); sync(true) }
        listen(result.media, 'play', () => { if (opened) { sync(true); original.media.play().catch(() => {}); play.textContent = '暂停' } })
        listen(result.media, 'pause', () => { original.media.pause(); play.textContent = '同步播放' })
        listen(result.media, 'ended', () => { original.media.pause(); play.textContent = '同步播放' })
        listen(result.media, 'seeking', () => sync(true))
        listen(result.media, 'timeupdate', () => sync())
        listen(result.media, 'ratechange', () => { original.media.playbackRate = result.media.playbackRate })
        listen(original.media, 'loadedmetadata', () => sync(true))
        controls.append(play, seek, clock)
        sync(true)
      } else {
        const zoom = el('input', 'comparison-zoom')
        zoom.type = 'range'; zoom.min = '1'; zoom.max = '4'; zoom.step = '0.25'; zoom.value = '1'
        zoom.setAttribute('aria-label', '对比缩放')
        const label = el('span', '', '100%')
        zoom.oninput = () => {
          const value = Number(zoom.value)
          label.textContent = `${Math.round(value * 100)}%`
          for (const media of [original.media, result.media]) {
            media.style.width = `${value * 100}%`
            media.style.maxWidth = 'none'
          }
        }
        let scrolling = false
        for (const [from, to] of [[before, after], [after, before]]) listen(from, 'scroll', () => {
          if (scrolling || !opened) return
          scrolling = true
          to.scrollLeft = from.scrollLeft / Math.max(1, from.scrollWidth - from.clientWidth) * Math.max(0, to.scrollWidth - to.clientWidth)
          to.scrollTop = from.scrollTop / Math.max(1, from.scrollHeight - from.clientHeight) * Math.max(0, to.scrollHeight - to.clientHeight)
          requestAnimationFrame(() => { scrolling = false })
        })
        controls.append(el('span', '', '缩放'), zoom, label)
      }
      toggle.disabled = false
    }
    panes.querySelector('.comparison-original').hidden = !opened
    controls.hidden = !opened
    if (!video && !opened) { const zoom = controls.querySelector('.comparison-zoom'); zoom.value = '1'; zoom.oninput() }
    if (video) {
      result.media.controls = !opened
      if (!opened) original.media.pause()
      else if (!result.media.paused) original.media.play().catch(() => {})
    }
  }
  return () => { extra.forEach(view => view.destroy()); listeners.forEach(remove => remove()) }
}
