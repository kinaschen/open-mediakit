import {
  containedMediaRect, normalizedPoint, regionFromPoints, settleRegion, clampTrimStart, clampTrimEnd,
  moveTrim, previewLayout, reorderList, CROP_RATIOS, ratioCrop, cropHandle, resizeCrop, integerCrop,
  lassoArea, lassoBounds,
} from './gestures.js'
import { $, el, size, formatClock } from './dom.js'
import { DraftStore, captureValues } from './drafts.js'
import { statuses, renderTasks } from './tasks.js'
import { createResultView } from './results.js'
import { renderEnvironment, guideHidden, hideGuide } from './environment.js?v=tabs-v2'
import { createPreparationPanel, preparationState } from './setup.js?v=platform-v1'
import { IMAGE_COMPRESSION_SCALES, imageCompressionEstimate, imageFileSizeText } from './estimate.js'

$('open-about').onclick = () => {
  $('about').showModal()
  $('about').querySelector('.credits-body').scrollTop = 0
}

const state = {
  tools: [],
  jobs: [],
  tool: null,
  files: {},
  key: sessionStorage.getItem('open-mediakit-key') || '',
  active: null,
  previewUrls: [],
  busy: false,
  palette: 0,
  setup: null,
  setups: {},
  view: 'home',
  gesture: null,
}
const domains = [['image', '图片'], ['video', '视频'], ['audio', '音频']]
const paths = {
  compress: '<path d="M8 4h8v4l3 3v9H5v-9l3-3z"/><path d="M9 13h6"/>',
  edit: '<path d="M4 16.5 15.5 5a2 2 0 0 1 3 3L7 19.5 4 20z"/>',
  face: '<circle cx="12" cy="9" r="3"/><path d="M6 19c1.2-2.4 3.2-3.5 6-3.5s4.8 1.1 6 3.5"/><path d="M4 14c2 2 4 2 6 0"/>',
  brush: '<path d="M14 5l5 5-8 8H6v-5z"/><path d="M13 6l5 5"/>',
  cut: '<circle cx="6" cy="7" r="2"/><circle cx="6" cy="17" r="2"/><path d="M8 8.5 20 18M8 15.5 20 6"/>',
  layers: '<path d="m12 4 8 4-8 4-8-4z"/><path d="m4 12 8 4 8-4M4 16l8 4 8-4"/>',
  mute: '<path d="M4 10h3l4-3v10l-4-3H4z"/><path d="m16 10 4 4M20 10l-4 4"/>',
  frame: '<rect x="4" y="5" width="16" height="14" rx="1"/><path d="m10 9 5 3-5 3z"/>',
  film: '<rect x="4" y="4" width="16" height="16" rx="1"/><path d="M8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4"/>',
  grid: '<rect x="4" y="4" width="7" height="7"/><rect x="13" y="4" width="7" height="7"/><rect x="4" y="13" width="7" height="7"/><rect x="13" y="13" width="7" height="7"/>',
  zoom: '<circle cx="10" cy="10" r="5"/><path d="m14 14 5 5M10 8v4M8 10h4"/>',
  text: '<path d="M5 6h14M12 6v12M8 18h8"/>',
  erase: '<path d="M4 15l7-8 6 6-5 5H7z"/><path d="M13 20h7"/>',
  mic: '<rect x="9" y="3" width="6" height="10" rx="3"/><path d="M6 11a6 6 0 0 0 12 0M12 17v4"/>',
  wave: '<path d="M3 12h2l2-5 3 10 3-7 2 2h6"/>',
  users: '<circle cx="9" cy="9" r="3"/><circle cx="16" cy="10" r="2"/><path d="M4 19c1-3 3-4 5-4s4 1 5 4M14 15c2 0 3 .7 4 3"/>',
}
const icons = {
  'image.compress': 'compress',
  'image.edit': 'edit',
  'image.face_blur': 'face',
  'image.inpaint': 'brush',
  'video.trim': 'cut',
  'video.merge': 'layers',
  'video.mute': 'mute',
  'video.extract_frame': 'frame',
  'video.shot_split': 'film',
  'video.storyboard': 'grid',
  'video.upscale': 'zoom',
  'video.face_blur': 'face',
  'video.remove_subtitles': 'text',
  'video.erase': 'erase',
  'audio.transcribe': 'mic',
  'audio.separate': 'wave',
}
let poll = null
let generation = 0
let stageObserver = null
let stageToken = 0
const toolTitle = name => state.tools.find(tool => tool.name === name)?.title || name
const resultView = createResultView({ api, title: toolTitle, isCurrent: version => version === generation, onError: notice, syncChrome })
const preparation = createPreparationPanel({
  getTool: name => state.tools.find(tool => tool.name === name),
  getJob: name => state.setups[name], getModels: () => state.models || [],
  onStart: startPreparation, onRefresh: refreshPreparation,
  onImport: importModel, onConfigure: configureEnvironment,
  onCancel: cancelPreparation, onResume: resumePreparation, onSelfCheck: checkTool,
})
let preparationMenuKey = ''
const drafts = new DraftStore(() => {
  $('draft-status').textContent = '仅当前会话保留'
  notice('浏览器无法保存工作区缓存，当前操作仍可继续，刷新后可能需要重新选择素材。')
})
let draftTimer = null
let queueTimer = null
let draftsReady = null

function saveWorkingDraft() {
  clearTimeout(draftTimer)
  if (state.view !== 'tool' || !state.tool || state.restoring) return Promise.resolve()
  const values = captureValues($('tool-form'))
  return drafts.save(state.tool.name, {
    files: state.files, values, previewMode: state.previewMode,
    jobId: state.active?.tool === state.tool.name ? state.active.id : null,
    stage: { compressMode: document.querySelector('.compress-sheet')?.dataset.mode,
      cropRatio: state.gesture?.cropRatio, selectionMode: state.gesture?.selectionMode },
  }).then(() => { $('draft-status').textContent = drafts.failed ? '仅当前会话保留' : '已保存在此浏览器' })
}
function scheduleDraft() {
  clearTimeout(draftTimer)
  draftTimer = setTimeout(saveWorkingDraft, 250)
}
async function checkModel(id) {
  try {
    const { model } = await json(`/api/v1/models/${encodeURIComponent(id)}/check`, { method: 'POST' })
    state.models = state.models.map(item => item.id === id ? model : item)
    if (state.view === 'status') fillStatus(state.statusReport)
  } catch (error) { notice(error.message) }
}
async function importModel(id, filename, file) {
  await json(`/api/v1/models/${encodeURIComponent(id)}/import?filename=${encodeURIComponent(filename)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
  })
  state.models = (await json('/api/v1/models')).models
  await refreshPreparation()
  notice('模型已导入并通过校验，工具状态已更新。')
}
async function saveEnvironment(values) {
  state.configuration = await json('/api/v1/settings', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values),
  })
  const form = document.querySelector('.environment-settings-form')
  if (form) form.dataset.dirty = 'false'
  await refreshPreparation()
  notice('设置已保存并检查。缺少的部分可在对应卡片中继续准备。')
}
async function configureEnvironment() {
  $('preparation-dialog').close()
  saveWorkingDraft()
  ++generation
  clearTimeout(poll)
  history.pushState(null, '', '/status?tab=settings')
  await showStatus()
  const settings = $('environment-settings')
  settings.scrollIntoView({ block: 'start', behavior: 'smooth' })
  settings.querySelector('input')?.focus({ preventScroll: true })
}
async function previewCleanup(options) {
  return json('/api/v1/storage/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options) })
}
async function cleanupStorage(id) {
  const result = await json('/api/v1/storage/cleanup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) })
  await refreshHistory()
  state.storageUsage = await json('/api/v1/storage')
  $('server-storage')?.remove()
  if (state.view === 'status') fillStatus(state.statusReport)
  notice(`已清理 ${result.jobs} 个任务、${result.unused_files} 个未引用素材，释放约 ${size(result.bytes)}。`)
  return result
}
async function clearWorkspace() {
  try {
    clearTimeout(draftTimer)
    await drafts.clear()
    notice('已清空此浏览器保存的工作区素材与参数。')
  } catch { notice('无法清空浏览器存储，请检查浏览器权限。') }
}
async function cancelTask(id) {
  try {
    await json(`/api/v1/jobs/${id}/cancel`, { method: 'POST' })
    await refreshHistory()
    if (state.active?.id === id && state.view === 'tool') await follow(id, generation, false)
  } catch (error) { notice(error.message) }
}
async function queueTick() {
  clearTimeout(queueTimer)
  if (!state.connected) return
  try {
    await refreshHistory()
    $('status-link').classList.remove('warn')
    $('status-link').classList.add('online')
  }
  catch { $('status-link').classList.remove('online'); $('status-link').classList.add('warn') }
  finally { if (state.connected) queueTimer = setTimeout(queueTick, 2000) }
}


function glyph(name, className = 'glyph') {
  const span = document.createElement('span')
  span.className = className
  span.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[icons[name] || 'frame']}</svg>`
  return span
}
function readList(key) {
  try { const value = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(value) ? value : [] }
  catch { return [] }
}
function favorites() { return readList('open-mediakit-favorites') }
function collapsed() {
  try { return JSON.parse(localStorage.getItem('open-mediakit-collapsed') || '{}') } catch { return {} }
}
function query() { return $('search').value.trim().toLowerCase() }
function matches(tool) {
  const text = query()
  if (!text) return true
  return `${tool.title} ${tool.description} ${tool.name} ${tool.domain}`.toLowerCase().includes(text)
}
function notice(message = '') { $('notice').textContent = message; $('notice').hidden = !message }
async function api(path, options = {}) {
  let response
  try { response = await fetch(path, { ...options, headers: { ...(state.key ? { Authorization: `Bearer ${state.key}` } : {}), ...(options.headers || {}) } }) }
  catch (cause) {
    const error = new Error(`无法连接当前服务 ${location.origin}。请确认服务已启动、地址和网络可用；刷新前请先检查任务是否已被接受。`, { cause })
    error.network = true
    throw error
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    if (response.status === 401) {
      state.connected = false
      $('auth-toggle').hidden = false
      $('auth-panel').hidden = false
      $('auth-toggle').setAttribute('aria-expanded', 'true')
      $('status-link').classList.remove('online')
      $('status-link').classList.add('warn')
    }
    const error = new Error(body.error || (typeof body.detail === 'string' ? body.detail : `请求失败 (${response.status})`))
    error.status = response.status
    throw error
  }
  return response
}
async function json(path, options) { return (await api(path, options)).json() }

function updateJobsLink() {
  const link = $('jobs-link')
  if (!link) return
  link.classList.toggle('active', state.view === 'jobs')
  $('status-link')?.classList.toggle('active', state.view === 'status')
  const running = state.jobs.filter(job => job.status === 'queued' || job.status === 'running').length
  const mark = $('jobs-count')
  if (!mark) return
  mark.hidden = running === 0
  mark.textContent = running ? `${running} 进行中` : ''
}
function renderMenu() {
  const menu = $('menu')
  menu.replaceChildren()
  updateJobsLink()
  const closed = collapsed()
  const groups = [{ id: 'favorite', label: '收藏' }, ...domains.map(([id, label]) => ({ id, label }))]
  for (const group of groups) {
    const tools = state.tools.filter(tool => matches(tool) && (group.id === 'favorite' ? favorites().includes(tool.name) : tool.domain === group.id))
    if (!tools.length) continue
    const head = document.createElement('button')
    head.type = 'button'
    head.className = `cat-head${closed[group.id] ? '' : ' open'}`
    head.innerHTML = '<svg viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>'
    head.append(document.createTextNode(group.label))
    head.onclick = () => {
      const next = collapsed()
      next[group.id] = !next[group.id]
      localStorage.setItem('open-mediakit-collapsed', JSON.stringify(next))
      renderMenu()
    }
    menu.append(head)
    if (closed[group.id]) continue
    for (const tool of tools) {
      const link = document.createElement('a')
      link.className = `menu-tool${state.tool?.name === tool.name && ! $('workspace').hidden ? ' active' : ''}`
      if (tool.unsupported_reason) {
        link.setAttribute('aria-disabled', 'true')
        link.title = tool.unsupported_reason
      } else link.href = `/${tool.name}`
      const title = document.createElement('span')
      title.className = 'menu-name'
      title.textContent = tool.title
      link.append(glyph(tool.name), title)
      if (!toolReady(tool)) link.append(downloadTag(tool))
      menu.append(link)
    }
  }
}
function downloadTag(tool) {
  if (tool.unsupported_reason) return el('span', 'menu-tag', '不可用')
  const status = preparationState(tool, state.setups[tool.name])
  const tag = el('span', `menu-tag${status.kind === 'running' ? ' is-running' : ''}`)
  tag.title = status.title
  const dot = el('span', 'setup-tag-dot')
  dot.setAttribute('aria-hidden', 'true')
  tag.append(dot, el('span', '', status.kind === 'running' ? '准备中' : '需准备'))
  return tag
}
function toolReady(tool = state.tool) {
  return Boolean(tool?.available) && tool.readiness?.state !== 'failed' && !['running', 'cancelling'].includes(state.setups[tool.name]?.status)
}
function heartButton(name) {
  const button = document.createElement('button')
  button.type = 'button'
  button.className = `heart${favorites().includes(name) ? ' on' : ''}`
  button.setAttribute('aria-label', favorites().includes(name) ? '取消收藏' : '收藏')
  button.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-9a4 4 0 0 1 7-2 4 4 0 0 1 7 2c0 4.6-7 9-7 9z"/></svg>'
  button.onclick = event => {
    event.preventDefault()
    event.stopPropagation()
    const next = favorites().filter(item => item !== name)
    if (!favorites().includes(name)) next.push(name)
    localStorage.setItem('open-mediakit-favorites', JSON.stringify(next))
    renderMenu()
    if (state.view === 'home') renderHome()
    else if (state.view === 'tool') updateFavorite()
  }
  return button
}
function card(tool) {
  const article = document.createElement('article')
  article.className = 'tool-card'
  const link = document.createElement('a')
  link.className = 'card-hit'
  if (tool.unsupported_reason) {
    article.classList.add('is-unsupported')
    link.title = tool.unsupported_reason
    link.setAttribute('aria-disabled', 'true')
  } else link.href = `/${tool.name}`
  link.setAttribute('aria-label', tool.title)
  const body = document.createElement('div')
  body.className = 'card-body'
  const top = document.createElement('div')
  top.className = 'card-top'
  top.append(glyph(tool.name))
  const title = document.createElement('h2')
  title.textContent = tool.title
  const copy = document.createElement('p')
  copy.textContent = tool.description
  body.append(top, title, copy)
  if (!tool.available) { const need = document.createElement('div'); need.className = 'need'; need.textContent = tool.unsupported_reason ? '当前平台不可用' : tool.setup?.automatic?.length ? '首次使用需准备' : '需导入模型'; body.append(need) }
  article.append(link, body, heartButton(tool.name))
  return article
}
async function tryExample() {
  const view = state.view
  const canvas = el('canvas')
  canvas.width = 960
  canvas.height = 640
  const context = canvas.getContext('2d')
  const sky = context.createLinearGradient(0, 0, 0, 540)
  sky.addColorStop(0, '#5264aa')
  sky.addColorStop(.55, '#ff927c')
  sky.addColorStop(1, '#ffe3ab')
  context.fillStyle = sky
  context.fillRect(0, 0, 960, 640)
  context.fillStyle = '#fff1be'
  context.beginPath()
  context.arc(560, 235, 105, 0, Math.PI * 2)
  context.fill()
  const colors = ['#bd647b', '#804f79', '#463e70', '#242950', '#111937']
  colors.forEach((color, layer) => {
    context.fillStyle = color
    context.beginPath()
    context.moveTo(0, 640)
    for (let x = 0; x <= 960; x++) {
      context.lineTo(x, 290 + layer * 62 + 56 * Math.sin(x / 156 + layer * 1.4) + 21 * Math.cos(x / 57 + layer) + 6 * Math.cos(x / 15))
    }
    context.lineTo(960, 640)
    context.fill()
  })
  const blob = await new Promise(resolve => canvas.toBlob(resolve))
  if (view !== state.view || !blob) return
  const draft = drafts.get('image.edit')
  if (draft && !window.confirm('使用示例将替换当前图片编辑草稿。继续吗？')) return
  const editor = state.tools.find(tool => tool.name === 'image.edit')
  if (!editor) return
  history.pushState(null, '', '/image.edit')
  ++generation
  showTool(editor, false, { files: { image: [new File([blob], 'Sunset.png', { type: 'image/png' })] } })
  notice('试试 1:1 裁剪，再点击「开始处理」。提交前，示例只保存在浏览器中。')
}

function renderHome() {
  const home = $('home')
  home.replaceChildren()
  const intro = el('div', 'home-heading')
  intro.append(el('h1', '', '媒体工作台'), el('p', '', '选择工具处理图片、视频和音频。每个工具的工作状态会自动保留。'))
  home.append(intro)
  if (!guideHidden() && !query()) {
    const welcome = el('section', 'guide-welcome guide-row')
    const copy = el('div')
    copy.append(el('strong', '', '第一次使用？'), el('p', '', '试用示例图片，或检查环境并选择需要的模型。'))
    const example = el('button', 'primary', '试用示例图片')
    example.onclick = tryExample
    const guide = el('button', 'secondary', '首次使用向导')
    guide.onclick = () => openPath('status?tab=guide')
    const skip = el('button', 'quiet', '跳过')
    skip.onclick = () => { hideGuide(); welcome.remove() }
    welcome.append(copy, example, guide, skip)
    home.append(welcome)
  }
  const text = query()
  const visible = state.tools.filter(matches)
  if (!visible.length) {
    const empty = document.createElement('p')
    empty.className = 'empty'
    empty.textContent = '没有匹配的工具'
    home.append(empty)
    return
  }
  const addGrid = (title, tools) => {
    if (!tools.length) return
    const heading = document.createElement('h3')
    heading.textContent = title
    const grid = document.createElement('div')
    grid.className = 'grid'
    for (const tool of tools) grid.append(card(tool))
    home.append(heading, grid)
  }
  if (!text) addGrid('收藏', visible.filter(tool => favorites().includes(tool.name)))
  addGrid(text ? '搜索结果' : '全部工具', visible)
}
function updateFavorite() {
  const on = state.tool && favorites().includes(state.tool.name)
  $('favorite').classList.toggle('on', Boolean(on))
  $('favorite').setAttribute('aria-pressed', on ? 'true' : 'false')
  $('favorite').setAttribute('aria-label', on ? '取消收藏' : '收藏')
}
function resetResult() {
  state.active = null
  resultView.reset()
  $('job-state').hidden = true
  $('job-state').textContent = ''
  $('job-id').textContent = ''
  $('job-context').textContent = ''
  $('job-details').hidden = true
  $('job-details').open = false
  $('cancel').hidden = true
  $('job-message').textContent = '选择素材并开始处理后，结果会显示在这里。'
  releaseUrls()
  $('outputs').replaceChildren()
  syncChrome()
}
function showHome() {
  clearStage()
  revokePreviews()
  state.view = 'home'
  state.tool = null
  state.files = {}
  $('workspace').hidden = true
  $('jobs').hidden = true
  $('status').hidden = true
  $('home').hidden = false
  document.title = 'Open MediaKit'
  renderHome()
  renderMenu()
}
function fillStatus(report) {
  renderEnvironment($('status-body'), report, {
    models: state.models || [], setups: state.setups, onPrepare: openPreparation, onExample: tryExample,
    onCheck: checkModel, onClear: clearWorkspace, storageAvailable: !drafts.failed,
    configuration: state.configuration, onSave: saveEnvironment, onImport: importModel,
    usage: state.storageUsage, onPreview: previewCleanup, onCleanup: cleanupStorage,
  })
}
async function showStatus() {
  clearStage()
  revokePreviews()
  state.view = 'status'
  state.tool = null
  state.files = {}
  $('home').hidden = true
  $('workspace').hidden = true
  $('jobs').hidden = true
  $('status').hidden = false
  document.title = '模型与环境 - Open MediaKit'
  renderMenu()
  const [report, models, configuration, usage] = await Promise.all([
    json('/api/v1/status'), json('/api/v1/models'), json('/api/v1/settings'), json('/api/v1/storage'),
  ])
  state.statusReport = report
  state.models = models.models
  state.configuration = configuration
  state.storageUsage = usage
  $('server-storage')?.remove()
  fillStatus(state.statusReport)
}
function showJobs() {
  clearStage()
  revokePreviews()
  state.view = 'jobs'
  state.tool = null
  state.files = {}
  $('home').hidden = true
  $('workspace').hidden = true
  $('status').hidden = true
  $('jobs').hidden = false
  document.title = '最近任务 - Open MediaKit'
  fillHistory($('history'))
  renderMenu()
}
function showAvailability(tool) {
  const job = state.setups[tool.name]
  const summary = preparationState(tool, job)
  $('availability').hidden = summary.kind === 'ready'
  $('availability').dataset.state = summary.kind
  $('availability-title').textContent = summary.title
  $('availability-detail').textContent = summary.detail
  $('availability-icon').textContent = summary.kind === 'running' ? '' : summary.kind === 'failed' ? '!' : summary.kind === 'pending' ? '↓' : 'i'
  $('prepare').hidden = Boolean(tool.unsupported_reason)
  $('prepare').textContent = summary.action
  fitWorkbench()
}
function showTool(tool, restoreResult = true, draft = drafts.get(tool.name)) {
  revokePreviews()
  state.restoring = draft
  state.view = 'tool'
  state.tool = tool
  state.files = draft?.files || {}
  state.previewMode = draft?.previewMode || 'source'
  $('home').hidden = true
  $('jobs').hidden = true
  $('status').hidden = true
  $('workspace').hidden = false
  $('tool-title').textContent = tool.title
  $('tool-description').textContent = tool.description
  document.title = `${tool.title} - Open MediaKit`
  showAvailability(tool)
  $('submit').disabled = !toolReady(tool) || state.busy
  updateFavorite()
  notice()
  resetResult()
  renderInputs()
  renderParameters()
  renderStage()
  state.restoring = null
  renderMenu()
  if (restoreResult && draft?.jobId) follow(draft.jobId, generation, false)
}
function toolUrl(name) { return name ? `/${name}` : '/' }
function currentName() {
  if (location.hash.startsWith('#/')) {
    const legacy = decodeURIComponent(location.hash.slice(2).replace(/^\/+/, ''))
    history.replaceState(null, '', toolUrl(legacy))
  }
  return decodeURIComponent(location.pathname).replace(/^\/+|\/+$/g, '')
}
function openPath(name) {
  const next = toolUrl(name)
  if (location.pathname + location.search !== next || location.hash) history.pushState(null, '', next)
  if (window.innerWidth <= 860) setMenu(true)
  route()
}
function route() {
  saveWorkingDraft()
  // User navigation ends observation of the previous task, not the task itself.
  ++generation
  clearTimeout(poll)
  const name = currentName()
  if (!name) { showHome(); return }
  if (name === 'jobs') { showJobs(); return }
  if (name === 'status') { showStatus().catch(error => notice(error.message)); return }
  const tool = state.tools.find(item => item.name === name)
  if (!tool) { if (location.pathname !== '/') history.replaceState(null, '', '/'); showHome(); return }
  if (state.tool?.name !== tool.name || $('workspace').hidden) showTool(tool)
}
function pageKind() {
  const name = state.tool?.name || ''
  if (name === 'image.compress') return 'compress'
  if (name === 'image.edit') return 'edit'
  if (name === 'image.inpaint' || name === 'video.remove_subtitles' || name === 'video.erase') return 'region'
  if (name === 'video.trim') return 'trim'
  if (name === 'video.extract_frame') return 'frame'
  if (name === 'video.merge') return 'merge'
  return 'preview'
}
function stagedFields(kind = pageKind()) {
  if (kind === 'compress') return ['scale', 'longest_edge', 'format']
  if (kind === 'edit') return ['rotation', 'flip_horizontal', 'flip_vertical', 'brightness', 'contrast', 'saturation', 'crop', 'lasso']
  if (kind === 'region') return ['region']
  if (kind === 'trim') return ['start', 'end']
  if (kind === 'frame') return ['position']
  return []
}
function mediaReady() {
  const names = Object.keys(state.tool?.inputs?.properties || {})
  return names.length > 0 && names.every(name => (state.files[name] || []).length >= 1)
}
function syncChrome() {
  const ready = Boolean(state.tool) && state.view === 'tool' && mediaReady()
  const gate = $('gate')
  const bench = $('workbench')
  const result = $('result-card')
  const hasJob = $('job-state') && !$('job-state').hidden
  if (gate) gate.hidden = ready || hasJob
  if (bench) bench.hidden = !(ready || hasJob)
  const showingResult = hasJob && (state.previewMode === 'result' || !ready)
  $('tool-form').hidden = showingResult || !ready
  if (result) result.hidden = !showingResult
  $('stage').hidden = showingResult || !ready
  $('source-tab').disabled = !ready
  $('result-tab').disabled = !hasJob
  $('source-tab').setAttribute('aria-selected', String(!showingResult))
  $('result-tab').setAttribute('aria-selected', String(showingResult))
  $('source-tab').tabIndex = showingResult ? -1 : 0
  $('result-tab').tabIndex = showingResult ? 0 : -1
  $('edit-settings').textContent = ready ? '调整参数' : '选择素材'
  if (!ready) $('submit').disabled = true
  fitWorkbench()
}
function fitWorkbench() {
  const bench = $('workbench')
  if (!bench.hidden) bench.style.height = `${Math.max(420, innerHeight - bench.getBoundingClientRect().top - 22)}px`
}
function inputHint(kind, schema) {
  if (kind === 'merge') return '点击或拖入至少两个视频，之后可调整顺序'
  if (kind === 'compress') return '点击或拖入图片，然后选择缩小方式'
  if (kind === 'edit') return '点击或拖入图片，然后裁剪、旋转或调整画面'
  if (kind === 'region') return '点击或拖入文件，然后在画面上框选区域'
  if (kind === 'trim') return '点击或拖入视频，然后在时间轴上选择片段'
  if (kind === 'frame') return '点击或拖入视频，然后选择要抽取的画面'
  if (schema.type === 'array') return '点击或拖入多个文件，按选择顺序处理'
  return '点击选择文件，或拖放到这里'
}
function renderInputs() {
  $('inputs').replaceChildren()
  const kind = pageKind()
  for (const [name, schema] of Object.entries(state.tool.inputs.properties)) {
    const zone = document.createElement('label')
    zone.className = 'dropzone'
    const title = document.createElement('strong')
    title.textContent = schema.title
    const hint = document.createElement('small')
    hint.textContent = inputHint(kind, schema)
    const input = document.createElement('input')
    input.type = 'file'
    input.multiple = schema.type === 'array'
    input.accept = schema['x-media-type'].split(',').map(type => `${type}/*`).join(',')
    input.setAttribute('aria-label', schema.title)
    const selected = document.createElement('div')
    selected.className = 'selected-files'
    selected.dataset.files = name
    const choose = files => {
      state.restoring = null
      state.previewMode = 'source'
      revokeInput(name)
      state.files[name] = input.multiple ? [...files] : [...files].slice(0, 1)
      updateSummary(name)
      renderStage()
    }
    input.onchange = () => choose(input.files)
    zone.ondragover = event => { event.preventDefault(); zone.classList.add('dragging') }
    zone.ondragleave = () => zone.classList.remove('dragging')
    zone.ondrop = event => { event.preventDefault(); zone.classList.remove('dragging'); if (event.dataTransfer.files.length) choose(event.dataTransfer.files) }
    zone.append(title, hint, selected, input)
    $('inputs').append(zone)
    updateSummary(name)
  }
}
function updateSummary(name) {
  const selected = document.querySelector(`[data-files="${name}"]`)
  const zone = selected?.closest('.dropzone')
  if (!selected || !zone) return
  const files = state.files[name] || []
  selected.replaceChildren()
  if (!files.length) return
  const label = document.createElement('span')
  label.textContent = pageKind() === 'merge' ? `已选择 ${files.length} 个视频` : files.map(file => `${file.name} · ${size(file.size)}`).join('，')
  selected.append(label)
}
const valueLabels = {
  fast: '快速', balanced: '均衡', high: '高画质', natural: '自然', hd: '高清',
  png: 'PNG', jpg: 'JPG', webp: 'WebP', auto: '自动', cpu: 'CPU', cuda: 'CUDA', mps: 'MPS', coreml: 'Core ML',
  cas: 'CAS', lanczos: 'Lanczos', 'realesr-general-x4v3': 'Real-ESRGAN',
  '720p': '720p', '1080p': '1080p', '2k': '2K', '4k': '4K',
}
function parameterControl(name, schema) {
  let input
  if (schema.enum) {
    input = document.createElement('select')
    for (const value of schema.enum) {
      const option = document.createElement('option')
      option.value = String(value)
      option.textContent = String(value)
      input.append(option)
    }
  } else if (schema.type === 'boolean') {
    input = document.createElement('input')
    input.type = 'checkbox'
  } else if (schema.type === 'array') {
    input = document.createElement('textarea')
    input.placeholder = 'JSON 数组，不使用时留空'
  } else {
    input = document.createElement('input')
    input.type = ['integer', 'number'].includes(schema.type) ? 'number' : 'text'
    if (input.type === 'number') input.step = schema.type === 'integer' ? '1' : 'any'
  }
  input.id = `param-${name}`
  input.dataset.parameter = name
  if ('default' in schema) {
    if (schema.type === 'boolean') input.checked = schema.default
    else input.value = schema.type === 'array' ? JSON.stringify(schema.default) : schema.default
  }
  if (state.restoring?.values && name in state.restoring.values) {
    if (schema.type === 'boolean') input.checked = state.restoring.values[name]
    else input.value = state.restoring.values[name]
  }
  if ('minimum' in schema) input.min = schema.minimum
  if ('maximum' in schema) input.max = schema.maximum
  return input
}
function chipButtons(input, schema) {
  const row = el('div', 'chips')
  row.setAttribute('role', 'group')
  row.setAttribute('aria-label', schema.title)
  const sync = () => {
    for (const button of row.querySelectorAll('.chip')) button.setAttribute('aria-pressed', String(button.dataset.value === input.value))
  }
  for (const value of schema.enum) {
    const button = el('button', 'chip', valueLabels[String(value)] || String(value))
    button.type = 'button'
    button.dataset.value = String(value)
    button.onclick = () => {
      input.value = String(value)
      sync()
      input.dispatchEvent(new Event('change', { bubbles: true }))
    }
    row.append(button)
  }
  sync()
  return row
}
function parameterField(name, schema) {
  const field = el('div', 'field')
  if (schema.type === 'array') field.classList.add('wide')
  const label = el('label', '', schema.title)
  label.htmlFor = `param-${name}`
  const input = parameterControl(name, schema)
  const ranged = ['integer', 'number'].includes(schema.type) && Number.isFinite(schema.minimum) && Number.isFinite(schema.maximum) && schema.maximum > schema.minimum && schema.maximum - schema.minimum <= 1000
  if (schema.enum) {
    input.hidden = true
    field.append(label, chipButtons(input, schema), input)
  } else if (schema.type === 'boolean') {
    field.classList.add('check')
    field.append(input, label)
  } else if (ranged) {
    input.type = 'range'
    input.step = schema.type === 'integer' ? '1' : (schema.maximum - schema.minimum <= 2 ? '0.01' : 'any')
    const value = el('span', 'range-value', input.value)
    label.append(value)
    input.addEventListener('input', () => { value.textContent = input.value })
    field.append(label, input)
  } else {
    if (state.tool.parameters.required.includes(name) && schema.type !== 'array') input.required = true
    field.append(label, input)
  }
  if (name === 'lasso' || name === 'crop') {
    field.append(el('small', '', '矩形裁剪和套索裁剪互斥'))
    input.addEventListener('input', () => {
      const other = fieldInput(name === 'lasso' ? 'crop' : 'lasso')
      if (input.value.trim() && other) other.value = ''
    })
  }
  return field
}
function renderParameters() {
  $('parameters').replaceChildren()
  const entries = Object.entries(state.tool.parameters.properties)
  const hiddenNames = new Set(stagedFields())
  const visible = entries.filter(([name]) => !hiddenNames.has(name))
  if (!visible.length) {
    if (!hiddenNames.size) $('parameters').append(el('p', 'empty', '这个工具没有额外参数。'))
    return
  }
  const advancedNames = new Set(['device', 'chunk_size', 'score_threshold', 'threshold', 'min_scene_len', 'accurate', 'execution_provider', 'model', 'hotwords'])
  const advanced = el('details', 'advanced-parameters')
  advanced.append(el('summary', '', '高级设置'))
  const fields = el('div', 'advanced-fields')
  for (const [name, schema] of visible) {
    (advancedNames.has(name) ? fields : $('parameters')).append(parameterField(name, schema))
  }
  if (fields.children.length) { advanced.append(fields); $('parameters').append(advanced) }
  if (pageKind() === 'frame') {
    for (const event of ['focus', 'input', 'change']) {
      fieldInput('timestamp')?.addEventListener(event, event => setFrameChoice('time', Number(event.target.value)))
      fieldInput('frame_number')?.addEventListener(event, () => setFrameChoice('frame'))
    }
  }
}
function fieldInput(name) {
  return document.querySelector(`#tool-form [data-parameter="${name}"]`)
}
function stageButton(text, onClick) {
  const button = el('button', 'stage-button', text)
  button.type = 'button'
  button.onclick = onClick
  return button
}
function revokeInputFile(file) {
  if (!file?._preview) return
  URL.revokeObjectURL(file._preview)
  state.previewUrls = state.previewUrls.filter(url => url !== file._preview)
  delete file._preview
}
function revokeInput(name) {
  for (const file of state.files[name] || []) revokeInputFile(file)
}
function revokePreviews() {
  for (const url of state.previewUrls) URL.revokeObjectURL(url)
  state.previewUrls = []
  for (const files of Object.values(state.files)) for (const file of files || []) delete file._preview
}
function previewUrl(file) {
  if (!file._preview) {
    file._preview = URL.createObjectURL(file)
    state.previewUrls.push(file._preview)
  }
  return file._preview
}
function regionText(region) {
  const percent = value => Math.round(value * 100)
  return `上 ${percent(region[0])}% · 下 ${percent(region[1])}% · 左 ${percent(region[2])}% · 右 ${percent(region[3])}%`
}
function defaultRegion() {
  const value = state.tool?.parameters?.properties?.region?.default
  return Array.isArray(value) && value.length === 4 ? value.map(Number) : [0.68, 0.8, 0.04, 0.96]
}
function restoredRegion() {
  try {
    const value = JSON.parse(state.restoring?.values?.region || 'null')
    if (Array.isArray(value) && value.length === 4) return value
  } catch { /* Use schema defaults for an incomplete draft. */ }
  return defaultRegion()
}
function stageFile() {
  if (pageKind() === 'merge') return null
  const name = Object.keys(state.tool?.inputs?.properties || {})[0]
  return state.files[name]?.[0] || null
}
function clearStage() {
  clearTimeout(state.gesture?.metadataTimer)
  const film = state.gesture?.film
  if (film) {
    film.pause()
    film.removeAttribute('src')
    film.load()
  }
  stageObserver?.disconnect()
  stageObserver = null
  const stage = $('stage')
  if (!stage) return
  for (const video of stage.querySelectorAll('video')) {
    video.pause()
    video.removeAttribute('src')
    video.load()
  }
  stage.replaceChildren()
  stage.hidden = true
  state.gesture = null
}
function renderStage() {
  clearStage()
  $('visual-controls').replaceChildren()
  for (const name of stagedFields()) fieldInput(name)?.remove()
  const stage = $('stage')
  if ($('submit')) $('submit').disabled = !toolReady() || state.busy
  if (!state.tool || !mediaReady()) { syncChrome(); return }
  const kind = pageKind()
  stage.hidden = false
  state.gesture = {
    kind, token: ++stageToken, region: kind === 'region' ? restoredRegion() : null,
    duration: 0, start: 0, end: 0, layout: null, image: null,
    cropRatio: 'original', selectionMode: '', cropRect: null, lasso: [],
  }
  const file = stageFile()
  if (kind === 'compress') mountCompress(stage, file)
  else if (kind === 'edit') mountEdit(stage, file)
  else if (kind === 'region') mountRegion(stage, file)
  else if (kind === 'trim') mountTrim(stage, file)
  else if (kind === 'frame') mountFrame(stage, file)
  else if (kind === 'merge') mountMerge(stage, state.files.videos || [])
  else mountPreview(stage)
  syncChrome()
}
function hiddenControl(name) {
  const input = parameterControl(name, state.tool.parameters.properties[name])
  input.hidden = true
  $('parameters').append(input)
  return input
}
function mediaContent() {
  const media = $('stage-media')
  const surface = $('stage-surface')
  if (!media || !surface) return null
  const width = media.videoWidth || media.naturalWidth || media.width
  const height = media.videoHeight || media.naturalHeight || media.height
  if (!(width > 0 && height > 0)) return null
  const frame = surface.getBoundingClientRect()
  const contained = containedMediaRect(media.getBoundingClientRect(), width, height)
  return {
    left: contained.left - frame.left,
    top: contained.top - frame.top,
    width: contained.width,
    height: contained.height,
  }
}
function placeBox() {
  const box = $('region-box')
  if (!box) return
  const region = state.gesture?.region
  const content = region && mediaContent()
  if (!content || content.width <= 0 || content.height <= 0) { box.hidden = true; return }
  box.hidden = false
  box.style.left = `${content.left + region[2] * content.width}px`
  box.style.top = `${content.top + region[0] * content.height}px`
  box.style.width = `${(region[3] - region[2]) * content.width}px`
  box.style.height = `${(region[1] - region[0]) * content.height}px`
}
function pointInContent(event, content) {
  const surface = $('stage-surface').getBoundingClientRect()
  return normalizedPoint(event.clientX, event.clientY, {
    left: surface.left + content.left,
    top: surface.top + content.top,
    width: content.width,
    height: content.height,
  })
}
function bindRegionDrag(surface) {
  const token = state.gesture.token
  let drag = null
  const finish = event => {
    if (!drag || drag.id !== event.pointerId) return
    if (state.gesture?.token !== token) { drag = null; return }
    const content = mediaContent()
    const end = content ? pointInContent(event, content) : drag.origin
    state.gesture.region = settleRegion(drag.previous, drag.origin, end)
    drag = null
    commitRegion()
  }
  surface.addEventListener('pointerdown', event => {
    if (event.button !== 0 || state.gesture?.token !== token) return
    const content = mediaContent()
    if (!content) return
    drag = { id: event.pointerId, origin: pointInContent(event, content), previous: state.gesture.region }
    try { surface.setPointerCapture(event.pointerId) } catch { /* Synthetic events have no capture. */ }
  })
  surface.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId || state.gesture?.token !== token) return
    const content = mediaContent()
    if (!content) return
    state.gesture.region = regionFromPoints(drag.origin, pointInContent(event, content))
    placeBox()
    const readout = $('stage-readout')
    if (readout && state.gesture.region) readout.textContent = regionText(state.gesture.region)
  })
  surface.addEventListener('pointerup', finish)
  surface.addEventListener('pointercancel', finish)
}
function commitRegion() {
  const input = fieldInput('region')
  if (input && state.gesture?.region) input.value = JSON.stringify(state.gesture.region)
  const readout = $('stage-readout')
  if (readout && state.gesture?.region) readout.textContent = regionText(state.gesture.region)
  placeBox()
}
function bindPlayback(video, button) {
  const sync = () => { button.textContent = video.paused ? '播放' : '暂停' }
  button.onclick = () => { if (video.paused) video.play().catch(() => {}); else video.pause() }
  video.addEventListener('play', sync)
  video.addEventListener('pause', sync)
}
function bindSeek(video, range, label) {
  const sync = () => {
    const duration = Number.isFinite(video.duration) ? video.duration : 0
    range.max = String(duration)
    if (document.activeElement !== range) range.value = String(video.currentTime || 0)
    if (label) label.textContent = `${formatClock(video.currentTime)} / ${formatClock(duration)}`
  }
  video.addEventListener('loadedmetadata', sync)
  video.addEventListener('timeupdate', sync)
  range.addEventListener('input', () => { video.currentTime = Number(range.value) || 0 })
}
function watchStage(surface, media, token) {
  const refresh = () => {
    if (state.gesture?.token !== token) return
    commitRegion()
    placeBox()
  }
  media.addEventListener('load', refresh)
  media.addEventListener('loadedmetadata', refresh)
  stageObserver = new ResizeObserver(() => { if (state.gesture?.token === token) placeBox() })
  stageObserver.observe(surface)
}
function mountRegion(stage, file) {
  hiddenControl('region')
  const video = file.type.startsWith('video/')
  const layout = el('div', 'region-layout')
  const surface = el('div', 'stage-frame selecting')
  surface.id = 'stage-surface'
  surface.setAttribute('role', 'application')
  surface.setAttribute('aria-label', '在画面上拖动框选区域')
  const media = document.createElement(video ? 'video' : 'img')
  media.id = 'stage-media'
  media.className = 'stage-media'
  if (video) { media.playsInline = true; media.preload = 'auto' }
  else media.alt = ''
  const box = el('div', 'region-box')
  box.id = 'region-box'
  surface.append(media, box)
  const hints = {
    'image.inpaint': '在画面上拖动，框选要去掉的水印。',
    'video.remove_subtitles': '在画面上拖动，框选硬字幕。可以先播放到字幕出现的位置。',
    'video.erase': '在画面上拖动，框选要擦除的文字或小标志。',
  }
  const foot = el('div', 'sheet-foot')
  const readout = el('span', 'stage-readout', regionText(state.gesture.region))
  readout.id = 'stage-readout'
  foot.append(readout, stageButton('恢复推荐选区', () => { state.gesture.region = defaultRegion(); commitRegion() }))
  layout.append(surface, el('p', 'stage-hint', hints[state.tool.name] || '在画面上拖动框选区域。'), foot)
  if (video) {
    const bar = el('div', 'stage-toolbar')
    const play = stageButton('播放')
    const range = document.createElement('input')
    range.type = 'range'
    range.min = '0'
    range.max = '0'
    range.step = '0.05'
    range.setAttribute('aria-label', '预览时间')
    const clock = el('span', 'stage-clock', '0:00.00 / 0:00.00')
    bindPlayback(media, play)
    bindSeek(media, range, clock)
    bar.append(play, range, clock)
    layout.insertBefore(bar, foot)
  }
  stage.append(layout)
  bindRegionDrag(surface)
  watchStage(surface, media, state.gesture.token)
  media.src = previewUrl(file)
  commitRegion()
}
function waitForMedia(media, eventName, timeoutMs = 2500) {
  if (eventName === 'loadedmetadata' && media.readyState >= 1) return Promise.resolve()
  return new Promise(resolve => {
    const finish = () => {
      clearTimeout(timer)
      media.removeEventListener(eventName, finish)
      media.removeEventListener('error', finish)
      resolve()
    }
    const timer = setTimeout(finish, timeoutMs)
    media.addEventListener(eventName, finish, { once: true })
    media.addEventListener('error', finish, { once: true })
  })
}
async function buildFilmstrip(file, count, token) {
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  video.preload = 'auto'
  video.src = previewUrl(file)
  if (state.gesture?.token === token) state.gesture.film = video
  try {
    if (video.readyState < 1) await waitForMedia(video, 'loadedmetadata')
    const duration = Number(video.duration)
    if (!Number.isFinite(duration) || duration <= 0 || state.gesture?.token !== token) return []
    const canvas = document.createElement('canvas')
    canvas.width = 160
    canvas.height = 90
    const context = canvas.getContext('2d')
    const frames = []
    for (let index = 0; index < count; index += 1) {
      if (state.gesture?.token !== token) return []
      const time = Math.min(Math.max(0.01, duration * ((index + 0.5) / count)), Math.max(0.01, duration - 0.01))
      if (Math.abs((video.currentTime || 0) - time) > 0.05) {
        video.currentTime = time
        await waitForMedia(video, 'seeked')
      }
      if (state.gesture?.token !== token) return []
      context.fillStyle = '#020617'
      context.fillRect(0, 0, canvas.width, canvas.height)
      if (video.videoWidth > 0 && video.videoHeight > 0) {
        const scale = Math.min(canvas.width / video.videoWidth, canvas.height / video.videoHeight)
        const renderWidth = video.videoWidth * scale
        const renderHeight = video.videoHeight * scale
        context.drawImage(video, (canvas.width - renderWidth) / 2, (canvas.height - renderHeight) / 2, renderWidth, renderHeight)
      }
      frames.push({ time, url: canvas.toDataURL('image/jpeg', 0.65) })
    }
    return frames
  } catch {
    return []
  }
}
function writeTrim() {
  const start = fieldInput('start')
  const end = fieldInput('end')
  if (start) start.value = String(state.gesture.start)
  if (end) end.value = state.gesture.end > 0 ? String(state.gesture.end) : ''
  layoutTrim()
  const clip = Math.max(0, state.gesture.end - state.gesture.start)
  const short = (!state.gesture.previewFailed && !(state.gesture.duration >= 0.1)) || clip < 0.1
  if ($('submit') && pageKind() === 'trim') $('submit').disabled = !toolReady() || state.busy || short
}
function layoutTrim() {
  const timeline = $('trim-timeline')
  if (!timeline || !state.gesture) return
  const duration = state.gesture.duration || 0
  const start = state.gesture.start || 0
  const end = state.gesture.end || 0
  const selection = timeline.querySelector('.trim-window')
  const left = timeline.querySelector('.trim-shade.left')
  const right = timeline.querySelector('.trim-shade.right')
  const head = timeline.querySelector('.trim-playhead')
  const video = $('stage-media')
  if (duration > 0) {
    selection.style.left = `${start / duration * 100}%`
    selection.style.width = `${Math.max(0, end - start) / duration * 100}%`
    left.style.width = `${start / duration * 100}%`
    right.style.width = `${Math.max(0, 1 - end / duration) * 100}%`
    head.style.left = `${Math.min(100, Math.max(0, (video?.currentTime || 0) / duration * 100))}%`
  }
  const readout = $('stage-readout')
  if (readout) {
    readout.textContent = state.gesture.previewFailed
      ? '无法在浏览器预览；请手动填写开始和结束秒数，再提交服务器处理。'
      : duration > 0 && duration < 0.1
      ? '视频短于 0.1 秒，无法剪辑'
      : (duration > 0 ? `${formatClock(start)} – ${formatClock(end)} / ${formatClock(duration)}` : '正在读取视频')
  }
  const length = $('trim-length')
  if (length) length.textContent = end > start ? formatClock(end - start) : '—'
  const playHead = $('trim-now')
  const total = $('trim-total')
  if (playHead) playHead.textContent = `播放位置 ${formatClock(video?.currentTime || 0)}`
  if (total) total.textContent = `原视频 ${formatClock(duration)}`
  for (const handle of timeline.querySelectorAll('.trim-handle')) {
    handle.setAttribute('aria-valuemin', '0')
    handle.setAttribute('aria-valuemax', String(duration))
    handle.setAttribute('aria-valuenow', String(handle.classList.contains('start') ? start : end))
  }
}
function applyTrimFields() {
  if (!state.gesture) return
  const rawStart = Number(fieldInput('start')?.value)
  const rawEnd = Number(fieldInput('end')?.value)
  if (state.gesture.previewFailed) {
    state.gesture.start = Number.isFinite(rawStart) ? Math.max(0, rawStart) : 0
    state.gesture.end = Number.isFinite(rawEnd) ? Math.max(0, rawEnd) : 0
    writeTrim()
    return
  }
  if (!(state.gesture.duration > 0)) return
  const end = clampTrimEnd(state.gesture.start, rawEnd, state.gesture.duration)
  state.gesture.start = clampTrimStart(rawStart, end, state.gesture.duration)
  state.gesture.end = clampTrimEnd(state.gesture.start, end, state.gesture.duration)
  writeTrim()
}
function bindTrimDrag(timeline, video) {
  let drag = null
  const modeOf = target => {
    if (target.closest('.trim-handle.start')) return 'start'
    if (target.closest('.trim-handle.end')) return 'end'
    if (target.closest('.trim-window')) return 'move'
    return 'seek'
  }
  timeline.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !(state.gesture.duration > 0)) return
    drag = { id: event.pointerId, mode: modeOf(event.target), x: event.clientX, start: state.gesture.start, end: state.gesture.end, moved: false }
    try { timeline.setPointerCapture(event.pointerId) } catch { /* Synthetic events have no capture. */ }
  })
  timeline.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return
    const rect = timeline.getBoundingClientRect()
    if (rect.width <= 0) return
    const delta = event.clientX - drag.x
    if (Math.abs(delta) > 2) drag.moved = true
    const seconds = delta / rect.width * state.gesture.duration
    if (drag.mode === 'start') state.gesture.start = clampTrimStart(drag.start + seconds, drag.end, state.gesture.duration)
    else if (drag.mode === 'end') state.gesture.end = clampTrimEnd(drag.start, drag.end + seconds, state.gesture.duration)
    else if (drag.mode === 'move') {
      const next = moveTrim(drag.start, drag.end, seconds, state.gesture.duration)
      state.gesture.start = next.start
      state.gesture.end = next.end
    } else return
    writeTrim()
    const previewAt = drag.mode === 'end' ? state.gesture.end : state.gesture.start
    if (Math.abs(video.currentTime - previewAt) >= 0.02) video.currentTime = previewAt
  })
  const finish = event => {
    if (!drag || drag.id !== event.pointerId) return
    const seek = drag.mode === 'seek' && !drag.moved
    drag = null
    if (!seek) return
    const rect = timeline.getBoundingClientRect()
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
    video.currentTime = ratio * state.gesture.duration
  }
  timeline.addEventListener('pointerup', finish)
  timeline.addEventListener('pointercancel', finish)
}
function trimBound(name, label, schema) {
  const input = parameterControl(name, schema)
  input.required = state.tool.parameters.required.includes(name)
  input.step = 'any'
  const row = el('label', 'trim-bound')
  row.append(el('span', '', label), input, el('span', '', '秒'))
  const button = stageButton('设为当前位置', () => {
    const video = $('stage-media')
    if (!video || !(state.gesture.duration > 0)) return
    if (name === 'start') state.gesture.start = clampTrimStart(video.currentTime, state.gesture.end, state.gesture.duration)
    else state.gesture.end = clampTrimEnd(state.gesture.start, video.currentTime, state.gesture.duration)
    writeTrim()
  })
  row.append(button)
  input.addEventListener('input', () => {
    if (state.gesture?.previewFailed) {
      const start = Number(fieldInput('start')?.value)
      const end = Number(fieldInput('end')?.value)
      $('submit').disabled = !toolReady() || state.busy || !(end - start >= 0.1)
    }
  })
  input.addEventListener('change', applyTrimFields)
  return row
}
function mountTrim(stage, file) {
  const draft = state.restoring
  const props = state.tool.parameters.properties
  const layout = el('div', 'trim-layout')
  const screen = el('div', 'trim-stage')
  const surface = el('div', 'stage-frame')
  surface.id = 'stage-surface'
  const video = document.createElement('video')
  video.id = 'stage-media'
  video.className = 'stage-media interactive'
  video.controls = true
  video.setAttribute('controlslist', 'nodownload')
  video.playsInline = true
  video.preload = 'auto'
  surface.append(video)
  const clocks = el('div', 'trim-clock')
  clocks.append(el('span', '', '播放位置 0:00.00'), el('span', '', '原视频 0:00.00'))
  clocks.firstElementChild.id = 'trim-now'
  clocks.lastElementChild.id = 'trim-total'
  screen.append(surface, clocks)
  const panel = el('div', 'trim-panel')
  const timeline = el('div', 'trim')
  timeline.id = 'trim-timeline'
  const film = el('div', 'trim-film')
  film.id = 'trim-film'
  for (let index = 0; index < 10; index += 1) film.append(el('span'))
  const selection = el('div', 'trim-window')
  selection.setAttribute('role', 'button')
  selection.setAttribute('aria-label', '拖动选中片段')
  const handleStart = el('div', 'trim-handle start')
  const handleEnd = el('div', 'trim-handle end')
  handleStart.setAttribute('role', 'slider')
  handleEnd.setAttribute('role', 'slider')
  handleStart.setAttribute('aria-label', '拖动开始时间')
  handleEnd.setAttribute('aria-label', '拖动结束时间')
  selection.append(handleStart, handleEnd)
  timeline.append(film, el('div', 'trim-shade left'), el('div', 'trim-shade right'), selection, el('div', 'trim-playhead'))
  const bounds = el('div', 'trim-bounds')
  bounds.append(trimBound('start', '开始', props.start), trimBound('end', '结束', props.end))
  const actions = el('div', 'trim-actions')
  const readout = el('span', 'stage-readout', '正在读取视频')
  readout.id = 'stage-readout'
  actions.append(
    stageButton('预览选中片段', () => {
      if (!(state.gesture.end - state.gesture.start >= 0.1)) return
      video.currentTime = state.gesture.start
      video.play().catch(() => {})
    }),
    el('span', '', '片段时长 '),
    readout,
  )
  actions.children[1].id = 'trim-length-label'
  const length = el('strong', '', '—')
  length.id = 'trim-length'
  actions.children[1].append(length)
  panel.append(timeline, el('p', 'fine-print', '拖动蓝色手柄调整选区，拖动中间区域整体平移。'), actions)
  $('visual-controls').append(el('h3', 'control-title', '剪辑范围'), bounds)
  layout.append(screen, panel)
  stage.append(layout)
  const token = state.gesture.token
  const alive = () => state.gesture?.token === token
  if (draft?.values) {
    state.gesture.start = Number(draft.values.start) || 0
    state.gesture.end = Number(draft.values.end) || 0
  }
  const failPreview = () => {
    if (!alive() || state.gesture.previewFailed) return
    clearTimeout(state.gesture.metadataTimer)
    state.gesture.previewFailed = true
    timeline.hidden = true
    for (const button of [...bounds.querySelectorAll('button'), actions.querySelector('button')]) button.disabled = true
    panel.querySelector('.fine-print').textContent = '服务器支持的格式可能无法在浏览器播放；可直接输入剪辑时间。'
    $('trim-status')?.remove()
    writeTrim()
  }
  state.gesture.metadataTimer = setTimeout(failPreview, 15000)
  video.addEventListener('error', failPreview)
  writeTrim()
  video.addEventListener('loadedmetadata', () => {
    if (!alive() || state.gesture.duration > 0 || !Number.isFinite(video.duration) || video.duration <= 0) return
    clearTimeout(state.gesture.metadataTimer)
    if (state.gesture.previewFailed) return
    state.gesture.duration = video.duration
    state.gesture.end = clampTrimEnd(0, Number(draft?.values?.end) || video.duration, video.duration)
    state.gesture.start = clampTrimStart(Number(draft?.values?.start) || 0, state.gesture.end, video.duration)
    writeTrim()
    const status = el('p', 'fine-print', '正在生成时间轴预览…')
    status.id = 'trim-status'
    panel.insertBefore(status, actions)
    buildFilmstrip(file, 10, token).then(frames => {
      if (!alive()) return
      status.remove()
      if (!frames.length) return
      film.replaceChildren()
      for (const frame of frames) {
        const image = document.createElement('img')
        image.src = frame.url
        image.alt = ''
        film.append(image)
      }
    })
  })
  video.addEventListener('timeupdate', () => {
    if (!alive()) return
    layoutTrim()
    if (!video.paused && video.currentTime >= state.gesture.end - 0.02) {
      video.pause()
      if (Number.isFinite(state.gesture.end)) video.currentTime = state.gesture.end
    }
  })
  bindTrimDrag(timeline, video)
  video.src = previewUrl(file)
}
function setFrameChoice(position, timestamp) {
  const select = fieldInput('position')
  if (select) select.value = position
  const video = pageKind() === 'frame' ? $('stage-media') : null
  if (position === 'first' && video) video.currentTime = 0
  if (position === 'last' && video && Number.isFinite(video.duration)) video.currentTime = Math.max(0, video.duration - 0.001)
  if (position === 'time') {
    const value = Math.max(0, Number(timestamp) || 0)
    const field = fieldInput('timestamp')
    if (field) field.value = String(Math.round(value * 1000) / 1000)
    if (video && Number.isFinite(video.duration) && Math.abs((video.currentTime || 0) - value) >= 0.02) video.currentTime = value
  }
  const readout = $('stage-readout')
  if (readout) {
    if (position === 'first') readout.textContent = '将抽取首帧'
    else if (position === 'last') readout.textContent = '将抽取尾帧'
    else if (position === 'frame') readout.textContent = `将抽取第 ${fieldInput('frame_number')?.value || '1'} 帧`
    else readout.textContent = `将抽取 ${formatClock(timestamp || 0)} 附近的帧`
  }
  for (const button of document.querySelectorAll('[data-choice]')) button.classList.toggle('on', button.dataset.choice === position)
}
function mountFrame(stage, file) {
  const draft = state.restoring
  hiddenControl('position')
  const layout = el('div', 'frame-layout')
  const surface = el('div', 'stage-frame')
  surface.id = 'stage-surface'
  const video = document.createElement('video')
  video.id = 'stage-media'
  video.className = 'stage-media interactive'
  video.controls = true
  video.setAttribute('controlslist', 'nodownload')
  video.playsInline = true
  video.preload = 'auto'
  surface.append(video)
  const clocks = el('div', 'trim-clock')
  const hint = el('span', '', '拖动进度条，或播放后暂停以选择画面')
  const clock = el('span', 'stage-clock', '0.000 / 0.000 秒')
  clocks.append(hint, clock)
  const range = document.createElement('input')
  range.type = 'range'
  range.min = '0'
  range.step = '0.001'
  range.value = '0'
  range.setAttribute('aria-label', '选择抽帧位置')
  const film = el('div', 'trim')
  film.id = 'frame-film'
  const strip = el('div', 'trim-film')
  for (let index = 0; index < 8; index += 1) strip.append(el('span'))
  film.append(strip)
  const choices = el('div', 'trim-actions')
  const first = stageButton('抽取首帧', () => setFrameChoice('first'))
  const last = stageButton('抽取尾帧', () => setFrameChoice('last'))
  const current = stageButton('抽取当前帧', () => setFrameChoice('time', video.currentTime || 0))
  first.dataset.choice = 'first'
  last.dataset.choice = 'last'
  current.dataset.choice = 'time'
  const readout = el('span', 'stage-readout', '将抽取首帧')
  readout.id = 'stage-readout'
  choices.append(first, last, current, readout)
  layout.append(el('div', 'rail-title', '视频定位'), surface, clocks, range, film, choices, el('p', 'fine-print', '点选画面后，用开始处理导出这一帧。指定帧号仍可在下方填写。'))
  stage.append(layout)
  const token = state.gesture.token
  const sync = () => {
    if (state.gesture?.token !== token) return
    const duration = Number.isFinite(video.duration) ? video.duration : 0
    range.max = String(duration)
    if (document.activeElement !== range) range.value = String(video.currentTime || 0)
    clock.textContent = `${(video.currentTime || 0).toFixed(3)} / ${duration.toFixed(3)} 秒`
  }
  video.addEventListener('loadedmetadata', () => {
    if (state.gesture?.token !== token) return
    if (draft) setFrameChoice(draft.values?.position || 'first', Number(draft.values?.timestamp) || 0)
    sync()
    buildFilmstrip(file, 8, token).then(frames => {
      if (state.gesture?.token !== token || !frames.length) return
      strip.replaceChildren()
      frames.forEach(frame => {
        const button = document.createElement('button')
        button.type = 'button'
        button.className = 'trim-shot'
        const image = document.createElement('img')
        image.src = frame.url
        image.alt = `${frame.time.toFixed(3)} 秒`
        button.append(image)
        button.onclick = event => { event.stopPropagation(); setFrameChoice('time', frame.time) }
        strip.append(button)
      })
    })
  })
  video.addEventListener('timeupdate', sync)
  range.addEventListener('input', () => { if (state.gesture?.token === token) setFrameChoice('time', Number(range.value) || 0) })
  video.src = previewUrl(file)
  setFrameChoice(draft?.values?.position || 'first', Number(draft?.values?.timestamp) || 0)
}
function applyEditFilter() {
  const canvas = $('stage-media')
  if (!canvas || pageKind() !== 'edit') return
  const value = name => Number(fieldInput(name)?.value || 0)
  canvas.style.filter = `brightness(${100 + value('brightness')}%) contrast(${100 + value('contrast')}%) saturate(${100 + value('saturation')}%)`
}
function editOutputSize() {
  const layout = state.gesture?.layout
  if (!layout) return null
  const scale = layout.scale || 1
  if (state.gesture.selectionMode === 'lasso' && state.gesture.lasso.length >= 3) {
    const bounds = lassoBounds(state.gesture.lasso.map(point => [point.x, point.y]))
    if (bounds) return { label: '套索结果', width: Math.max(1, Math.round(bounds.width / scale)), height: Math.max(1, Math.round(bounds.height / scale)) }
  }
  if (state.gesture.selectionMode === 'crop' && state.gesture.cropRect) {
    return {
      label: '输出尺寸',
      width: Math.max(1, Math.round(state.gesture.cropRect.width / scale)),
      height: Math.max(1, Math.round(state.gesture.cropRect.height / scale)),
    }
  }
  return { label: '输出尺寸', width: layout.fullWidth, height: layout.fullHeight }
}
function commitEditFields() {
  const crop = fieldInput('crop')
  const lasso = fieldInput('lasso')
  const layout = state.gesture?.layout
  const scale = layout?.scale || 1
  if (!crop || !lasso || !layout) return
  if (state.gesture.selectionMode === 'crop' && state.gesture.cropRect) {
    const rect = state.gesture.cropRect
    const pixels = integerCrop({ x: rect.x / scale, y: rect.y / scale, width: rect.width / scale, height: rect.height / scale }, layout.fullWidth, layout.fullHeight)
    crop.value = pixels ? JSON.stringify(pixels) : ''
    lasso.value = ''
  } else if (state.gesture.selectionMode === 'lasso' && state.gesture.lasso.length >= 3) {
    const points = state.gesture.lasso.map(point => [Math.round(point.x / scale * 100) / 100, Math.round(point.y / scale * 100) / 100])
    lasso.value = JSON.stringify(points)
    crop.value = ''
  } else {
    crop.value = ''
    lasso.value = ''
  }
  const size = editOutputSize()
  const readout = $('stage-readout')
  if (readout && size) readout.textContent = `${size.label}：${size.width} × ${size.height}`
}
function markEdit() {
  for (const button of document.querySelectorAll('[data-ratio]')) button.setAttribute('aria-pressed', String(button.dataset.ratio === state.gesture.cropRatio))
  const lasso = $('lasso-toggle')
  if (lasso) {
    const on = state.gesture.selectionMode === 'lasso'
    lasso.setAttribute('aria-pressed', String(on))
    lasso.textContent = on ? '正在使用套索' : '开始套索选取'
  }
  const again = $('lasso-again')
  if (again) again.hidden = !(state.gesture.selectionMode === 'lasso' && state.gesture.lasso.length)
  for (const name of ['flip_horizontal', 'flip_vertical']) {
    const button = document.querySelector(`[data-flip="${name}"]`)
    if (button) button.classList.toggle('on', Boolean(fieldInput(name)?.checked))
  }
  const overlay = $('edit-overlay')
  if (overlay) overlay.classList.toggle('crosshair', Boolean(state.gesture.selectionMode))
  const changed = state.gesture.selectionMode === 'crop' || state.gesture.lasso.length >= 3
    || Number(fieldInput('rotation')?.value || 0) !== 0
    || fieldInput('flip_horizontal')?.checked || fieldInput('flip_vertical')?.checked
    || ['brightness', 'contrast', 'saturation'].some(name => Number(fieldInput(name)?.value || 0) !== 0)
  const reset = $('edit-reset')
  if (reset) reset.disabled = !changed
}
function drawEditOverlay() {
  const canvas = $('stage-media')
  const overlay = $('edit-overlay')
  if (!canvas || !overlay || !state.gesture?.layout) return
  const context = overlay.getContext('2d')
  context.clearRect(0, 0, overlay.width, overlay.height)
  const displayScale = overlay.width / (overlay.getBoundingClientRect().width || overlay.width)
  const lineWidth = Math.max(1, 2 * displayScale)
  if (state.gesture.selectionMode === 'crop' && state.gesture.cropRect) {
    const { x, y, width, height } = state.gesture.cropRect
    context.fillStyle = 'rgba(15, 23, 42, 0.52)'
    context.fillRect(0, 0, overlay.width, y)
    context.fillRect(0, y, x, height)
    context.fillRect(x + width, y, overlay.width - x - width, height)
    context.fillRect(0, y + height, overlay.width, overlay.height - y - height)
    context.strokeStyle = '#ffffff'
    context.lineWidth = lineWidth
    context.strokeRect(x, y, width, height)
    context.strokeStyle = 'rgba(255,255,255,0.65)'
    context.lineWidth = Math.max(1, displayScale)
    for (let index = 1; index < 3; index += 1) {
      context.beginPath()
      context.moveTo(x + width * index / 3, y)
      context.lineTo(x + width * index / 3, y + height)
      context.moveTo(x, y + height * index / 3)
      context.lineTo(x + width, y + height * index / 3)
      context.stroke()
    }
    const size = 8 * displayScale
    context.fillStyle = '#ffffff'
    for (const px of [x, x + width / 2, x + width]) {
      for (const py of [y, y + height / 2, y + height]) {
        if (px === x + width / 2 && py === y + height / 2) continue
        context.fillRect(px - size / 2, py - size / 2, size, size)
      }
    }
  }
  if (state.gesture.selectionMode === 'lasso' && state.gesture.lasso.length) {
    const points = state.gesture.lasso
    const open = Boolean(state.gesture.lassoOpen)
    context.save()
    if (points.length >= 3 && !open) {
      context.beginPath()
      context.rect(0, 0, overlay.width, overlay.height)
      context.moveTo(points[0].x, points[0].y)
      for (const point of points.slice(1)) context.lineTo(point.x, point.y)
      context.closePath()
      context.fillStyle = 'rgba(15, 23, 42, 0.5)'
      context.fill('evenodd')
    }
    context.beginPath()
    context.moveTo(points[0].x, points[0].y)
    for (const point of points.slice(1)) context.lineTo(point.x, point.y)
    if (!open && points.length >= 3) context.closePath()
    context.lineWidth = lineWidth * 2
    context.strokeStyle = '#ffffff'
    context.stroke()
    context.setLineDash([5 * displayScale, 5 * displayScale])
    context.lineWidth = lineWidth
    context.strokeStyle = '#2563eb'
    context.stroke()
    context.restore()
  }
}
function editPoint(event) {
  const canvas = $('edit-overlay')
  const rect = canvas.getBoundingClientRect()
  const width = canvas.width
  const height = canvas.height
  return {
    x: Math.min(width, Math.max(0, (event.clientX - rect.left) * width / (rect.width || width))),
    y: Math.min(height, Math.max(0, (event.clientY - rect.top) * height / (rect.height || height))),
  }
}
function clearEditSelection() {
  state.gesture.selectionMode = ''
  state.gesture.cropRatio = 'original'
  state.gesture.cropRect = null
  state.gesture.lasso = []
  state.gesture.lassoOpen = false
}
function paintEdit() {
  const image = state.gesture?.image
  const canvas = $('stage-media')
  const overlay = $('edit-overlay')
  if (!image || !canvas || !overlay || !image.naturalWidth) return
  const rotation = Number(fieldInput('rotation')?.value || 0)
  const layout = previewLayout(image.naturalWidth, image.naturalHeight, rotation)
  state.gesture.layout = layout
  canvas.width = layout.width
  canvas.height = layout.height
  overlay.width = layout.width
  overlay.height = layout.height
  const context = canvas.getContext('2d')
  context.setTransform(1, 0, 0, 1, 0, 0)
  context.clearRect(0, 0, canvas.width, canvas.height)
  context.translate(canvas.width / 2, canvas.height / 2)
  context.rotate(layout.angle * Math.PI / 180)
  context.scale((fieldInput('flip_horizontal')?.checked ? -1 : 1) * layout.scale, (fieldInput('flip_vertical')?.checked ? -1 : 1) * layout.scale)
  context.drawImage(image, -image.naturalWidth / 2, -image.naturalHeight / 2)
  applyEditFilter()
  markEdit()
  commitEditFields()
  drawEditOverlay()
}
function setCropRatio(ratio) {
  if (!state.gesture?.layout) return
  state.gesture.cropRatio = ratio
  state.gesture.lasso = []
  state.gesture.lassoOpen = false
  const layout = state.gesture.layout
  if (!layout || ratio === 'original') {
    state.gesture.selectionMode = ''
    state.gesture.cropRect = null
  } else {
    state.gesture.selectionMode = 'crop'
    const full = ratioCrop(ratio, layout.fullWidth, layout.fullHeight)
    const scale = layout.scale || 1
    state.gesture.cropRect = full ? { x: full.x * scale, y: full.y * scale, width: full.width * scale, height: full.height * scale } : null
  }
  markEdit()
  commitEditFields()
  drawEditOverlay()
}
function toggleLasso() {
  if (!state.gesture?.layout) return
  if (state.gesture.selectionMode === 'lasso') clearEditSelection()
  else {
    state.gesture.selectionMode = 'lasso'
    state.gesture.cropRatio = 'original'
    state.gesture.cropRect = null
    state.gesture.lasso = []
  }
  markEdit()
  commitEditFields()
  drawEditOverlay()
}
function turnEdit(delta) {
  const input = fieldInput('rotation')
  const next = ((Number(input?.value || 0) + delta) % 360 + 360) % 360
  if (input) input.value = String(next)
  clearEditSelection()
  paintEdit()
}
function flipEdit(name) {
  const input = fieldInput(name)
  if (!input) return
  input.checked = !input.checked
  clearEditSelection()
  paintEdit()
}
function bindEditPointer(overlay) {
  const token = state.gesture.token
  let drag = null
  overlay.addEventListener('pointerdown', event => {
    if (event.button !== 0 || state.gesture?.token !== token || !state.gesture.selectionMode) return
    const point = editPoint(event)
    if (state.gesture.selectionMode === 'lasso') {
      state.gesture.lasso = [point]
      state.gesture.lassoOpen = true
      drag = { id: event.pointerId, type: 'lasso' }
    } else if (state.gesture.cropRect) {
      const displayScale = overlay.width / (overlay.getBoundingClientRect().width || overlay.width)
      const type = cropHandle(point, state.gesture.cropRect, 12 * displayScale)
      drag = { id: event.pointerId, type, start: point, rect: { ...state.gesture.cropRect } }
      if (type === 'new') state.gesture.cropRect = { x: point.x, y: point.y, width: 1, height: 1 }
    }
    try { overlay.setPointerCapture(event.pointerId) } catch { /* Synthetic events have no capture. */ }
    drawEditOverlay()
  })
  overlay.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId || state.gesture?.token !== token) return
    const point = editPoint(event)
    if (drag.type === 'lasso') {
      const last = state.gesture.lasso[state.gesture.lasso.length - 1]
      if (Math.hypot(point.x - last.x, point.y - last.y) >= 2) state.gesture.lasso.push(point)
    } else {
      const dx = point.x - drag.start.x
      const dy = point.y - drag.start.y
      if (drag.type === 'new') {
        state.gesture.cropRect = {
          x: Math.min(drag.start.x, point.x), y: Math.min(drag.start.y, point.y),
          width: Math.max(1, Math.abs(dx)), height: Math.max(1, Math.abs(dy)),
        }
      } else state.gesture.cropRect = resizeCrop(drag.rect, drag.type, dx, dy, overlay.width, overlay.height, 8)
      if (drag.type !== 'move') state.gesture.cropRatio = 'free'
    }
    markEdit()
    commitEditFields()
    drawEditOverlay()
  })
  const finish = event => {
    if (!drag || drag.id !== event.pointerId) return
    if (drag.type === 'lasso') {
      const point = editPoint(event)
      const points = state.gesture.lasso
      const last = points[points.length - 1]
      if (last && Math.hypot(point.x - last.x, point.y - last.y) >= 2) points.push(point)
      state.gesture.lassoOpen = false
      if (points.length < 3 || lassoArea(points.map(item => [item.x, item.y])) < 16) state.gesture.lasso = []
    } else if (state.gesture.cropRect && (state.gesture.cropRect.width < 8 || state.gesture.cropRect.height < 8)) {
      state.gesture.cropRect = drag.rect
    }
    drag = null
    markEdit()
    commitEditFields()
    drawEditOverlay()
  }
  overlay.addEventListener('pointerup', finish)
  overlay.addEventListener('pointercancel', event => {
    if (!drag || drag.id !== event.pointerId) return
    if (drag.type === 'lasso') state.gesture.lasso = []
    else state.gesture.cropRect = drag.rect
    state.gesture.lassoOpen = false
    drag = null
    markEdit()
    commitEditFields()
    drawEditOverlay()
  })
}
function resetEditSettings() {
  const rotation = fieldInput('rotation')
  if (rotation) rotation.value = '0'
  for (const name of ['flip_horizontal', 'flip_vertical']) {
    const input = fieldInput(name)
    if (input) input.checked = false
  }
  for (const name of ['brightness', 'contrast', 'saturation']) {
    const input = fieldInput(name)
    if (input) input.value = '0'
    const text = document.querySelector(`[data-readout="${name}"]`)
    if (text) text.textContent = '0'
  }
  clearEditSelection()
  paintEdit()
}
function editSlider(name, title) {
  const input = parameterControl(name, state.tool.parameters.properties[name])
  input.type = 'range'
  input.step = '1'
  const row = el('label', 'slider-row')
  const caption = el('span')
  caption.append(document.createTextNode(title), el('strong', '', input.value))
  caption.lastElementChild.dataset.readout = name
  input.addEventListener('input', () => {
    caption.lastElementChild.textContent = input.value
    applyEditFilter()
    markEdit()
  })
  row.append(caption, input)
  return row
}
function mountEdit(stage, file) {
  const draft = state.restoring
  hiddenControl('rotation')
  hiddenControl('flip_horizontal')
  hiddenControl('flip_vertical')
  const crop = hiddenControl('crop')
  const lasso = hiddenControl('lasso')
  const savedCrop = crop.value
  const savedLasso = lasso.value
  const layout = el('div', 'edit-layout')
  const well = el('div', 'edit-well')
  const holder = el('div', 'edit-canvas')
  holder.id = 'stage-surface'
  const canvas = document.createElement('canvas')
  canvas.id = 'stage-media'
  canvas.className = 'stage-media'
  const overlay = document.createElement('canvas')
  overlay.id = 'edit-overlay'
  overlay.className = 'edit-overlay'
  holder.append(canvas, overlay)
  const loading = el('p', 'fine-print', '正在载入图片…')
  well.append(loading, holder)
  const rail = el('aside', 'edit-rail')
  const cropSection = el('section', 'rail-section')
  cropSection.append(el('div', 'rail-title', '裁剪'))
  const ratios = el('div', 'ratio-grid')
  for (const [value, label] of CROP_RATIOS) {
    const button = el('button', 'chip', label)
    button.type = 'button'
    button.dataset.ratio = value
    button.onclick = () => setCropRatio(value)
    ratios.append(button)
  }
  cropSection.append(ratios, el('p', 'fine-print', '选“自由裁剪”后，拖动边缘或四角调整范围，也可以拖动框内移动。'))
  const lassoSection = el('section', 'rail-section')
  const lassoButton = stageButton('开始套索选取', toggleLasso)
  lassoButton.id = 'lasso-toggle'
  const again = stageButton('重新选取', () => { state.gesture.lasso = []; markEdit(); commitEditFields(); drawEditOverlay() })
  again.id = 'lasso-again'
  again.hidden = true
  lassoSection.append(el('div', 'rail-title', '套索选取'), lassoButton, el('p', 'fine-print', '按住鼠标沿目标边缘描画，松开后闭合。处理时仅保留选中区域，外部为透明背景。'), again)
  const turn = el('section', 'rail-section')
  const turns = el('div', 'rail-actions')
  const horizontal = stageButton('水平翻转', () => flipEdit('flip_horizontal'))
  const vertical = stageButton('垂直翻转', () => flipEdit('flip_vertical'))
  horizontal.dataset.flip = 'flip_horizontal'
  vertical.dataset.flip = 'flip_vertical'
  turns.append(stageButton('左转', () => turnEdit(-90)), stageButton('右转', () => turnEdit(90)), horizontal, vertical)
  turn.append(el('div', 'rail-title', '旋转与翻转'), turns)
  const adjust = el('section', 'rail-section')
  adjust.append(el('div', 'rail-title', '画面调整'), editSlider('brightness', '亮度'), editSlider('contrast', '对比度'), editSlider('saturation', '饱和度'))
  const reset = stageButton('恢复原图设置', resetEditSettings)
  reset.id = 'edit-reset'
  reset.disabled = true
  rail.append(cropSection, lassoSection, turn, adjust, reset)
  const foot = el('div', 'edit-foot')
  const readout = el('span', 'stage-readout', '正在读取图片')
  readout.id = 'stage-readout'
  foot.append(readout)
  layout.append(well)
  $('visual-controls').append(rail)
  stage.append(layout, foot)
  bindEditPointer(overlay)
  const token = state.gesture.token
  stageObserver = new ResizeObserver(() => { if (state.gesture?.token === token) drawEditOverlay() })
  stageObserver.observe(holder)
  const image = new Image()
  image.onload = () => {
    if (state.gesture?.token !== token) return
    state.gesture.image = image
    loading.remove()
    const restoredLayout = previewLayout(image.naturalWidth, image.naturalHeight, Number(fieldInput('rotation')?.value || 0))
    try {
      const cropValue = JSON.parse(savedCrop || 'null')
      const lassoValue = JSON.parse(savedLasso || 'null')
      if (cropValue?.length === 4) {
        const [x, y, width, height] = cropValue.map(value => value * restoredLayout.scale)
        state.gesture.cropRect = { x, y, width, height }
        state.gesture.selectionMode = 'crop'
        state.gesture.cropRatio = draft?.stage?.cropRatio || 'free'
      } else if (lassoValue?.length >= 3) {
        state.gesture.lasso = lassoValue.map(([x, y]) => ({ x: x * restoredLayout.scale, y: y * restoredLayout.scale }))
        state.gesture.selectionMode = 'lasso'
      } else if (draft?.stage?.selectionMode === 'lasso') state.gesture.selectionMode = 'lasso'
    } catch { /* Keep the source visible when a draft contains an incomplete selection. */ }
    paintEdit()
  }
  image.onerror = () => { if (state.gesture?.token === token) readout.textContent = '这张图片无法预览' }
  image.src = previewUrl(file)
}
function refreshCompress(file, width, height) {
  const sheet = document.querySelector('.compress-sheet')
  const controls = $('visual-controls')
  const mode = sheet?.dataset.mode || 'scale'
  const scaleInput = fieldInput('scale')
  const edgeInput = fieldInput('longest_edge')
  const active = mode === 'scale' ? scaleInput?.value : edgeInput?.value
  const custom = controls.querySelector('.inline-field input')
  if (custom && document.activeElement !== custom) custom.value = active || ''
  for (const button of controls.querySelectorAll('.compress-controls .chip')) {
    button.setAttribute('aria-pressed', String(Number(button.dataset.value) === Number(active)))
  }
  for (const button of controls.querySelectorAll('.segment button')) button.setAttribute('aria-pressed', String(button.dataset.mode === mode))
  const result = imageCompressionEstimate({
    width, height, sizeBytes: file.size, mode,
    scale: Number(scaleInput?.value), longestEdge: Number(edgeInput?.value || 2048),
  })
  const card = $('compress-estimate')
  if (!card) return
  card.replaceChildren()
  if (!(width > 0 && height > 0)) {
    card.append(el('p', 'fine-print', '正在读取图片信息…'))
  } else if (!result) {
    card.append(el('p', 'warn', '请输入有效的比例（大于 0，不超过 1）或正整数最长边。'))
  } else {
    const row = (label, value, marked) => {
      const line = el('div', 'estimate-row')
      line.append(el('span', '', label), el('strong', marked ? 'estimate-size' : '', value))
      return line
    }
    card.append(
      row('输出尺寸', `${result.width} × ${result.height}`),
      row('预计体积', result.estimatedBytes != null ? `约 ${imageFileSizeText(result.estimatedBytes)}` : '—', true),
      el('p', 'fine-print', `总像素约为原图的 ${result.areaPercent}%。`),
      el('p', 'fine-print', '体积按像素比例估算，图片内容和编码会影响实际大小，以压缩结果为准。'),
    )
  }
  if ($('submit')) $('submit').disabled = !toolReady() || state.busy || !result
}
function mountCompress(stage, file) {
  const draft = state.restoring
  const scaleInput = hiddenControl('scale')
  const edgeInput = hiddenControl('longest_edge')
  const formatInput = hiddenControl('format')
  if (!draft) edgeInput.value = ''
  const sheet = el('div', 'sheet compress-sheet')
  sheet.dataset.mode = draft?.stage?.compressMode || 'scale'
  const card = el('div', 'file-card')
  const thumb = document.createElement('img')
  thumb.alt = '待压缩原图'
  thumb.src = previewUrl(file)
  const info = el('p', '', '正在读取图片信息…')
  const meta = el('div', 'file-meta')
  meta.append(el('strong', '', file.name), info)
  card.append(thumb, meta)
  const segment = el('div', 'segment')
  segment.setAttribute('role', 'group')
  segment.setAttribute('aria-label', '缩小方式')
  const controls = el('div', 'compress-controls')
  const note = el('p', 'fine-print')
  const estimate = el('div', 'estimate')
  estimate.id = 'compress-estimate'
  const formatRow = el('div', 'format-row')
  formatRow.append(el('span', '', '输出格式'), chipButtons(formatInput, state.tool.parameters.properties.format))
  sheet.append(card, estimate)
  $('visual-controls').append(el('h3', 'control-title', '缩小方式'), segment, controls, note, formatRow)
  stage.append(sheet)
  let width = 0
  let height = 0
  const build = () => {
    const mode = sheet.dataset.mode
    controls.replaceChildren()
    if (mode === 'scale') {
      edgeInput.value = ''
      if (!scaleInput.value) scaleInput.value = '0.5'
      const grid = el('div', 'chip-grid four')
      for (const value of IMAGE_COMPRESSION_SCALES) {
        const button = el('button', 'chip', `${value} 倍`)
        button.type = 'button'
        button.dataset.value = String(value)
        button.onclick = () => { scaleInput.value = String(value); refreshCompress(file, width, height) }
        grid.append(button)
      }
      const custom = el('label', 'inline-field')
      const box = document.createElement('input')
      box.type = 'number'
      box.min = '0.01'
      box.max = '1'
      box.step = '0.01'
      box.value = scaleInput.value
      box.setAttribute('aria-label', '自定义比例')
      box.addEventListener('input', () => { scaleInput.value = box.value; refreshCompress(file, width, height) })
      custom.append(el('span', '', '自定义比例'), box)
      controls.append(grid, custom)
      note.textContent = '0.5 倍表示宽、高各减半，总像素约为原来的 25%。'
    } else {
      if (!edgeInput.value) edgeInput.value = '2048'
      const custom = el('label', 'inline-field')
      const box = document.createElement('input')
      box.type = 'number'
      box.min = '1'
      box.step = '1'
      box.value = edgeInput.value
      box.setAttribute('aria-label', '最长边（px）')
      box.addEventListener('input', () => { edgeInput.value = box.value; refreshCompress(file, width, height) })
      custom.append(el('span', '', '最长边（px）'), box)
      const grid = el('div', 'chip-grid three')
      for (const value of [4096, 2048, 1024]) {
        const button = el('button', 'chip', `${value} px`)
        button.type = 'button'
        button.dataset.value = String(value)
        button.onclick = () => { edgeInput.value = String(value); refreshCompress(file, width, height) }
        grid.append(button)
      }
      controls.append(custom, grid)
      note.textContent = '短边等比缩小；最长边已小于目标时不放大。'
    }
    refreshCompress(file, width, height)
  }
  for (const [mode, label] of [['scale', '按比例缩小'], ['longest_edge', '指定最长边']]) {
    const button = el('button', '', label)
    button.type = 'button'
    button.dataset.mode = mode
    button.onclick = () => { sheet.dataset.mode = mode; build() }
    segment.append(button)
  }
  thumb.addEventListener('load', () => {
    width = thumb.naturalWidth
    height = thumb.naturalHeight
    info.textContent = width && height ? `原图 ${width} × ${height} · ${imageFileSizeText(file.size)}` : '无法读取图片尺寸，请重新选择图片'
    refreshCompress(file, width, height)
  })
  thumb.addEventListener('error', () => {
    if (!(width > 0 && height > 0)) info.textContent = '无法读取图片尺寸，请重新选择图片'
    refreshCompress(file, width, height)
  })
  build()
}
function mountPreview(stage) {
  const layout = el('div', 'preview-layout')
  const row = el('div', Object.keys(state.tool.inputs.properties).length > 1 ? 'preview-row' : 'preview-single')
  const caption = el('p', 'preview-caption', '')
  for (const [name, schema] of Object.entries(state.tool.inputs.properties)) {
    const file = state.files[name]?.[0]
    if (!file) continue
    const frame = el('div', 'stage-frame preview-frame')
    const kind = file.type.startsWith('audio/') ? 'audio' : file.type.startsWith('video/') ? 'video' : schema['x-media-type'].includes('audio') && !schema['x-media-type'].includes('image') ? 'audio' : schema['x-media-type'].startsWith('video') ? 'video' : 'img'
    const media = document.createElement(kind === 'img' ? 'img' : kind)
    media.className = 'stage-media interactive'
    if (kind === 'img') media.alt = file.name
    else {
      media.controls = true
      media.setAttribute('controlslist', 'nodownload')
      media.playsInline = true
      media.preload = 'metadata'
    }
    media.src = previewUrl(file)
    const describe = () => {
      const pixels = media.videoWidth || media.naturalWidth
      const lines = media.videoHeight || media.naturalHeight
      caption.textContent = pixels && lines ? `${file.name} · 当前 ${pixels} × ${lines}` : file.name
    }
    media.addEventListener('load', describe)
    media.addEventListener('loadedmetadata', describe)
    frame.append(media)
    if (Object.keys(state.tool.inputs.properties).length > 1) {
      const wrap = el('div')
      wrap.append(el('div', 'rail-title', schema.title), frame)
      row.append(wrap)
    } else row.append(frame)
  }
  layout.append(row, caption)
  stage.append(layout)
}
function mountMerge(stage, files) {
  const layout = el('div', 'merge-layout')
  const row = el('div', 'merge-row')
  files.forEach((file, index) => {
    const card = el('div', 'merge-card')
    card.dataset.index = String(index)
    const video = document.createElement('video')
    video.muted = true
    video.playsInline = true
    video.preload = 'metadata'
    video.src = previewUrl(file)
    video.addEventListener('loadedmetadata', () => {
      if (Number.isFinite(video.duration) && video.duration > 0) video.currentTime = Math.min(0.1, video.duration / 2)
    })
    const remove = stageButton('移除', () => {
      revokeInputFile(file)
      state.files.videos = state.files.videos.filter(item => item !== file)
      updateSummary('videos')
      renderStage()
    })
    card.append(video, el('span', 'merge-name', `${index + 1}. ${file.name}`), remove)
    card.addEventListener('pointerdown', event => {
      if (event.button !== 0 || event.target.closest('button')) return
      try { card.setPointerCapture(event.pointerId) } catch { /* Synthetic events have no capture. */ }
      card.classList.add('dragging')
      card.dataset.pointer = String(event.pointerId)
    })
    card.addEventListener('pointerup', event => {
      if (card.dataset.pointer !== String(event.pointerId)) return
      delete card.dataset.pointer
      card.classList.remove('dragging')
      const target = [...row.querySelectorAll('.merge-card')].find(child => child !== adder && (() => {
        const rect = child.getBoundingClientRect()
        return event.clientX >= rect.left && event.clientX <= rect.right
      })())
      const to = target ? Number(target.dataset.index) : index
      if (to === index) return
      state.files.videos = reorderList(state.files.videos, index, to)
      updateSummary('videos')
      renderStage()
    })
    card.addEventListener('pointercancel', () => { card.classList.remove('dragging'); delete card.dataset.pointer })
    row.append(card)
  })
  const adder = el('label', 'merge-card merge-add')
  const addInput = document.createElement('input')
  addInput.type = 'file'
  addInput.accept = 'video/*'
  addInput.multiple = true
  addInput.setAttribute('aria-label', '添加视频')
  addInput.onchange = () => {
    const room = Math.max(0, 32 - (state.files.videos || []).length)
    state.files.videos = (state.files.videos || []).concat([...addInput.files].slice(0, room))
    updateSummary('videos')
    renderStage()
  }
  adder.append(el('strong', '', '添加视频'), el('span', 'fine-print', '接在当前顺序后面'), addInput)
  row.append(adder)
  layout.append(el('p', 'stage-hint', '拖动卡片调整拼接顺序，从左到右依次处理。'), row)
  stage.append(layout)
}
function parameters() {
  const result = {}
  for (const input of $('tool-form').querySelectorAll('[data-parameter]')) {
    const name = input.dataset.parameter
    const schema = state.tool.parameters.properties[name]
    if (!schema || result[name] !== undefined) continue
    if (schema.type === 'boolean') result[name] = input.checked
    else if (input.value !== '') {
      if (schema.type === 'array') {
        try { result[name] = JSON.parse(input.value) }
        catch { throw new Error(`${schema.title}：请输入有效 JSON 数组`) }
      } else result[name] = ['integer', 'number'].includes(schema.type) ? Number(input.value) : input.value
    }
  }
  if (result.crop && result.lasso) throw new Error('矩形裁剪和套索裁剪互斥')
  if (state.tool?.name === 'image.compress') {
    const mode = document.querySelector('.compress-sheet')?.dataset.mode || 'scale'
    if (mode === 'longest_edge') {
      if (!Number.isInteger(Number(result.longest_edge)) || result.longest_edge < 1) throw new Error('请输入有效的比例（大于 0，不超过 1）或正整数最长边。')
      delete result.scale
    } else if (!(result.scale > 0 && result.scale <= 1)) throw new Error('请输入有效的比例（大于 0，不超过 1）或正整数最长边。')
    else delete result.longest_edge
  }
  return result
}
function fillHistory(container) {
  renderTasks(container, state.jobs, { title: toolTitle, open: follow, cancel: cancelTask, filter: $('task-filter').value })
}
async function refreshHistory() {
  const body = await json('/api/v1/jobs?limit=50&include_active=true')
  const previous = state.jobs.map(job => `${job.id}:${job.status}`).join()
  state.jobs = body.jobs
  fillHistory($('history'))
  const next = state.jobs.map(job => `${job.id}:${job.status}`).join()
  if (previous !== next) renderMenu()
}
function releaseUrls() { resultView.releaseUrls() }
async function showJob(job, version, selectResult) {
  if (selectResult) state.previewMode = 'result'
  state.active = job
  await resultView.render(job, version)
  saveWorkingDraft()
}
async function follow(jobId, version = ++generation, selectResult = true) {
  if (version !== generation) return
  clearTimeout(poll)
  try {
    const job = await json(`/api/v1/jobs/${jobId}`)
    if (version !== generation) return
    const tool = state.tools.find(item => item.name === job.tool)
    if (tool && (state.tool?.name !== tool.name || $('workspace').hidden)) {
      saveWorkingDraft()
      showTool(tool, false)
      const next = `/${tool.name}`
      if (location.pathname + location.search !== next || location.hash) history.pushState(null, '', next)
    }
    await showJob(job, version, selectResult)
    await refreshHistory()
    if (version === generation && ['queued', 'running'].includes(job.status)) poll = setTimeout(() => follow(jobId, version, false), 1500)
  } catch (error) { if (version === generation) notice(error.message) }
}
function renderPalette() {
  const palette = $('palette')
  const tools = state.tools.filter(tool => !tool.unsupported_reason && matches(tool)).slice(0, 8)
  palette.replaceChildren()
  if (!query() || document.activeElement !== $('search') || !tools.length) { palette.hidden = true; return }
  tools.forEach((tool, index) => {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = index === state.palette ? 'active' : ''
    button.setAttribute('role', 'option')
    const title = document.createElement('strong')
    title.textContent = tool.title
    const copy = document.createElement('small')
    copy.textContent = tool.description
    button.append(title, copy)
    button.onmousedown = event => { event.preventDefault(); openPath(tool.name); $('search').blur() }
    palette.append(button)
  })
  state.palette = Math.min(state.palette, tools.length - 1)
  palette.hidden = false
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme
  document.querySelector('meta[name="color-scheme"]').content = theme
  localStorage.setItem('open-mediakit-theme', theme)
  const button = $('theme-toggle')
  if (!button) return
  const dark = theme === 'dark'
  button.dataset.tip = dark ? '切换浅色模式' : '切换深色模式'
  button.setAttribute('aria-label', button.dataset.tip)
  const icon = button.querySelector('svg')
  if (icon) icon.innerHTML = dark
    ? '<circle cx="12" cy="12" r="4"/><path d="M12 3v1.5M12 19.5V21M4.2 12H5.7M18.3 12H19.8M6.1 6.1l1.1 1.1M16.8 16.8l1.1 1.1M17.9 6.1l-1.1 1.1M7.2 16.8l-1.1 1.1"/>'
    : '<path d="M20 14.5A7.5 7.5 0 0 1 9.5 4 7 7 0 1 0 20 14.5z"/>'
}
function setMenu(collapsedMenu) {
  $('shell').classList.toggle('menu-collapsed', collapsedMenu)
  $('overlay').hidden = collapsedMenu || window.innerWidth > 860
}

$('tool-form').onsubmit = async event => {
  event.preventDefault()
  notice()
  try {
    const tool = state.tool
    const version = generation
    const options = parameters()
    const selected = { ...state.files }
    for (const [name, schema] of Object.entries(tool.inputs.properties)) if (!(selected[name]?.length >= (schema.minItems || 1))) throw new Error(`请选择${schema.title}`)
    state.busy = true
    $('submit').disabled = true
    $('submit').textContent = '上传并提交中…'
    const inputs = {}
    for (const [name, files] of Object.entries(selected)) {
      const ids = []
      for (const file of files) {
        const record = await json(`/api/v1/files?${new URLSearchParams({ filename: file.name })}`, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file })
        ids.push(record.id)
      }
      inputs[name] = tool.inputs.properties[name].type === 'array' ? ids : ids[0]
    }
    const job = await json('/api/v1/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tool: tool.name, inputs, parameters: options }) })
    if (version === generation) await follow(job.id)
    else { await refreshHistory(); notice('任务已提交，可在最近任务中查看进度。') }
  } catch (error) { notice(error.message) }
  finally {
    state.busy = false
    $('submit').disabled = !toolReady()
    if (pageKind() === 'trim' && state.gesture) writeTrim()
    $('submit').textContent = '开始处理'
  }
}
$('cancel').onclick = async () => {
  if (!state.active) return
  const jobId = state.active.id
  const version = generation
  try {
    await json(`/api/v1/jobs/${jobId}/cancel`, { method: 'POST' })
    if (version === generation) await follow(jobId)
    else await refreshHistory()
  } catch (error) { notice(error.message) }
}
const setupWatches = new Map()
function updatePreparationViews() {
  if (state.tool && state.view === 'tool') {
    showAvailability(state.tool)
    $('submit').disabled = !toolReady() || state.busy || !mediaReady()
    if (pageKind() === 'trim' && state.gesture) writeTrim()
    if (pageKind() === 'compress' && mediaReady()) {
      const image = document.querySelector('.file-card img')
      refreshCompress(stageFile(), image?.naturalWidth || 0, image?.naturalHeight || 0)
    }
  }
  if (state.view === 'status' && state.statusReport) fillStatus(state.statusReport)
  preparation.update()
  const key = state.tools.map(tool => `${tool.name}:${tool.available}:${tool.unsupported_reason || ""}:${state.setups[tool.name]?.status || ''}`).join('|')
  if (key !== preparationMenuKey) {
    preparationMenuKey = key
    renderMenu()
    if (state.view === 'home') renderHome()
  }
}
async function refreshPreparation() {
  const [tools, models, report] = await Promise.all([
    json('/api/v1/tools'),
    !state.models || state.view === 'status' ? json('/api/v1/models') : Promise.resolve(null),
    state.view === 'status' ? json('/api/v1/status') : Promise.resolve(null),
  ])
  state.tools = tools.tools
  if (models) state.models = models.models
  if (report) state.statusReport = report
  const current = state.tools.find(tool => tool.name === state.tool?.name)
  if (current) state.tool = current
  updatePreparationViews()
}
function openPreparation(name = state.tool?.name) {
  if (name && !state.tools.find(tool => tool.name === name)?.unsupported_reason) preparation.open(name)
}
function ensureSetupWatch(job) {
  if (setupWatches.has(job.id)) return
  const pending = watchSetup(job.id, job.tool).finally(() => setupWatches.delete(job.id))
  setupWatches.set(job.id, pending)
}
async function watchSetup(id, origin) {
  while (state.setups[origin]?.id === id) {
    let job
    try { job = await json(`/api/v1/setup/${id}`) }
    catch (error) {
      if (state.setups[origin]?.id !== id) return
      if (error.status === 404) {
        state.setups[origin] = {
          ...state.setups[origin], status: 'interrupted',
          error: '服务已重启，无法继续查询原准备任务；请重新检查已完成的部分。',
          steps: (state.setups[origin].steps || []).map(step => ['running', 'waiting'].includes(step.status) ? { ...step, status: 'failed' } : step),
        }
        try { await refreshPreparation() } catch { updatePreparationViews() }
        return
      }
      state.setups[origin] = { ...state.setups[origin], connection_error: error.message }
      updatePreparationViews()
      if (error.status === 401) return
      await new Promise(resolve => setTimeout(resolve, 2000))
      continue
    }
    if (state.setups[origin]?.id !== id) return
    state.setups[origin] = job
    updatePreparationViews()
    if (!['running', 'cancelling'].includes(job.status)) {
      try { await refreshPreparation() }
      catch (error) { state.setups[origin] = { ...job, connection_error: error.message }; updatePreparationViews() }
      return
    }
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
}
async function startPreparation(name) {
  const known = state.tools.find(tool => tool.name === name)
  if (!known?.setup?.automatic?.length) return
  let job
  try { job = await json(`/api/v1/tools/${encodeURIComponent(name)}/prepare`, { method: 'POST' }) }
  catch (error) {
    if (!error.network) throw error
    // A lost POST response is ambiguous. Recover the accepted setup; never
    // automatically repeat a write that may already have started a download.
    try {
      const body = await json('/api/v1/setup')
      job = body.setups.find(item => item.tool === name && item.purpose !== 'check' && ['running', 'cancelling'].includes(item.status))
    } catch { /* Preserve the original connection error. */ }
    if (!job) throw error
  }
  state.setups[name] = job
  updatePreparationViews()
  ensureSetupWatch(job)
}
async function checkTool(name) {
  const job = await json(`/api/v1/tools/${encodeURIComponent(name)}/check`, { method: 'POST' })
  state.setups[name] = job
  updatePreparationViews()
  ensureSetupWatch(job)
}
async function cancelPreparation(job) {
  state.setups[job.tool] = await json(`/api/v1/setup/${job.id}/cancel`, { method: 'POST' })
  updatePreparationViews()
  ensureSetupWatch(state.setups[job.tool])
}
async function resumePreparation(previous) {
  const job = await json(`/api/v1/setup/${previous.id}/resume`, { method: 'POST' })
  state.setups[job.tool] = job
  updatePreparationViews()
  ensureSetupWatch(job)
}
function clearMedia() {
  revokePreviews()
  state.files = {}
  state.restoring = null
  state.previewMode = 'source'
  resetResult()
  if (!state.tool) return
  renderInputs()
  renderParameters()
  renderStage()
  saveWorkingDraft()
}
$('prepare').onclick = () => openPreparation()
$('replace').onclick = () => clearMedia()
$('reset').onclick = () => { state.restoring = null; renderParameters(); renderStage(); scheduleDraft() }
$('source-tab').onclick = () => { state.previewMode = 'source'; syncChrome(); scheduleDraft() }
$('result-tab').onclick = () => { state.previewMode = 'result'; syncChrome(); scheduleDraft() }
$('edit-settings').onclick = () => {
  if (!mediaReady()) { clearMedia(); $('inputs').querySelector('input')?.focus(); return }
  state.previewMode = 'source'
  syncChrome()
  scheduleDraft()
  $('source-tab').focus()
}
document.querySelector('.preview-tabs').onkeydown = event => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  const tabs = [...document.querySelectorAll('.preview-tabs [role="tab"]:not(:disabled)')]
  if (!tabs.length) return
  event.preventDefault()
  const selected = tabs.indexOf(document.activeElement)
  const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
    : (selected + (event.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length
  tabs[index].click()
  tabs[index].focus()
}
const showInputPreview = () => { if (mediaReady()) { state.previewMode = 'source'; syncChrome() } }
$('visual-controls').addEventListener('click', showInputPreview, true)
$('parameters').addEventListener('input', showInputPreview)
$('parameters').addEventListener('change', showInputPreview)
$('task-filter').onchange = () => fillHistory($('history'))
for (const event of ['input', 'change', 'click', 'pointerup']) $('tool-form').addEventListener(event, scheduleDraft)
$('inputs').addEventListener('change', scheduleDraft)
$('inputs').addEventListener('drop', scheduleDraft)
$('refresh').onclick = () => refreshHistory().catch(error => notice(error.message))
$('status-refresh').onclick = () => showStatus().catch(error => notice(error.message))
$('favorite').onclick = () => { if (!state.tool) return; heartButton(state.tool.name).onclick(new Event('click')) }
$('auth-toggle').onclick = () => {
  $('auth-panel').hidden = !$('auth-panel').hidden
  $('auth-toggle').setAttribute('aria-expanded', String(!$('auth-panel').hidden))
}
$('api-key').value = state.key
$('auth-form').onsubmit = event => { event.preventDefault(); state.key = $('api-key').value.trim(); sessionStorage.setItem('open-mediakit-key', state.key); initialize() }
$('clear-key').onclick = () => { state.key = ''; $('api-key').value = ''; sessionStorage.removeItem('open-mediakit-key'); initialize() }
$('theme-toggle').onclick = () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')
$('menu-toggle').onclick = () => setMenu(!$('shell').classList.contains('menu-collapsed'))
$('overlay').onclick = () => setMenu(true)
$('search').oninput = () => { state.palette = 0; renderMenu(); if (state.view === 'home') renderHome(); renderPalette() }
$('search').onfocus = () => renderPalette()
$('search').onblur = () => { $('palette').hidden = true }
$('search').onkeydown = event => {
  const tools = state.tools.filter(tool => !tool.unsupported_reason && matches(tool))
  if (event.key === 'ArrowDown') { event.preventDefault(); state.palette = Math.min(state.palette + 1, Math.min(tools.length, 8) - 1); renderPalette() }
  else if (event.key === 'ArrowUp') { event.preventDefault(); state.palette = Math.max(state.palette - 1, 0); renderPalette() }
  else if (event.key === 'Enter' && query() && tools.length) { event.preventDefault(); openPath(tools[Math.min(state.palette, tools.length - 1)].name); $('search').blur() }
  else if (event.key === 'Escape') { $('search').value = ''; $('search').blur(); renderMenu(); if (state.view === 'home') renderHome() }
}
document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); $('search').focus(); $('search').select() }
})
document.addEventListener('click', event => {
  const link = event.target.closest('a[href]')
  if (!link || link.target || link.origin !== location.origin) return
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button) return
  const name = decodeURIComponent(link.pathname).replace(/^\/+|\/+$/g, '')
  const page = name === 'jobs' || name === 'status' || state.tools.some(tool => tool.name === name)
  if (name && !page) return
  event.preventDefault()
  openPath(name)
})
window.addEventListener('popstate', () => { if (window.innerWidth <= 860) setMenu(true); route() })
window.matchMedia('(max-width: 860px)').addEventListener('change', event => setMenu(event.matches))
window.addEventListener('resize', () => { $('overlay').hidden = window.innerWidth > 860 || $('shell').classList.contains('menu-collapsed'); fitWorkbench() })
window.addEventListener('pagehide', () => { saveWorkingDraft(); releaseUrls(); revokePreviews() })

async function initialize() {
  try {
    notice()
    const health = await (await fetch('/health')).json()
    $('version').textContent = health.version
    $('auth-toggle').hidden = !health.auth
    if (!health.auth) $('auth-panel').hidden = true
    state.tools = (await json('/api/v1/tools')).tools
    draftsReady ||= drafts.open()
    await draftsReady
    $('status-link')?.classList.remove('warn')
    $('status-link')?.classList.add('online')
    $('auth-panel').hidden = true
    $('auth-toggle').setAttribute('aria-expanded', 'false')
    await refreshHistory()
    state.connected = true
    route()
    queueTick()
    for (const job of (await json('/api/v1/setup')).setups) {
      state.setups[job.tool] = job
      if (['running', 'cancelling'].includes(job.status)) ensureSetupWatch(job)
    }
    updatePreparationViews()
  } catch (error) { notice(error.message) }
}
$('search-kbd').textContent = /Mac|iPhone|iPad/.test(navigator.platform) ? 'Cmd K' : 'Ctrl K'
applyTheme(localStorage.getItem('open-mediakit-theme') || 'light')
setMenu(window.innerWidth <= 860)
initialize()
