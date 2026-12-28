import { el, size } from './dom.js'
import { renderSettings, modelImportButton } from './settings.js?v=tabs-v2'
import { renderStorage } from './storage.js'

const modelTools = {
  'video-depth-small': 'video.depth',
  'realesrgan-torch': 'video.upscale', 'sttn-lite': 'video.remove_subtitles',
  'bisenet-face-parsing': 'image.face_blur', yunet: 'video.face_blur', lama: 'image.inpaint',
  'sensevoice-small': 'audio.transcribe', demucs: 'audio.separate',
}
const integrityLabels = { missing: '未准备', unchecked: '尚未校验', ok: '校验通过', 'size-mismatch': '大小不符', 'checksum-mismatch': '校验失败' }

function fact(label, value, note) {
  const card = el('div', 'status-fact')
  card.append(el('strong', '', label), el('b', '', value || '—'))
  if (note) card.append(el('small', '', note))
  return card
}

export function installationSteps(report) {
  const basic = (report.tools || []).filter(tool => tool.basic)
  const ready = basic.filter(tool => tool.available).length
  return [
    { title: '基础环境', detail: report.ffmpeg && report.ffprobe ? `视频引擎已就绪，${ready} 项基础工具可用。` : '先准备 FFmpeg / FFprobe，之后即可剪辑、抽帧和转换。' },
    { title: '按需启用 AI 功能', detail: report.torch?.installed ? `已检测到 PyTorch ${report.torch.version}，已有环境优先复用。` : '基础工具无需 PyTorch；可复用已有环境，需要模型功能时再选择准备，不会默认下载全部模型。' },
    { title: '下载后直接使用', detail: '模型与依赖会保存在服务器。可选自检用于提前发现加载问题，结果会保存；真实效果仍需用自己的素材确认。' },
  ]
}

const guideKey = 'open-mediakit-guide-dismissed'
const selectedTools = new Set()
let dismissed = false

export function guideHidden() {
  try { return dismissed || localStorage.getItem(guideKey) === '1' }
  catch { return dismissed }
}

export function hideGuide() {
  dismissed = true
  try { localStorage.setItem(guideKey, '1') } catch { /* This session only. */ }
}

export function guideModels(name, models) {
  const ids = Object.keys(modelTools).filter(id => modelTools[id] === name)
  if (name === 'image.face_blur') ids.push('yunet')
  if (name === 'video.erase') ids.push('sttn-lite')
  return models.filter(model => ids.includes(model.id))
}

function action(label, handler, style = 'secondary') {
  const button = el('button', style, label)
  button.type = 'button'
  button.onclick = handler
  return button
}

function installationGuide(report, models, setups, settings, onPrepare, onExample, expanded) {
  const section = el('section', 'installation-guide')
  const header = el('div', 'guide-row')
  const body = el('div')
  body.id = 'guide-body'
  const toggle = action('', () => {
    if (!body.hidden) hideGuide()
    show(body.hidden)
  }, 'quiet')
  toggle.setAttribute('aria-controls', body.id)
  function show(open) {
    body.hidden = !open
    toggle.textContent = open ? '收起引导' : '展开引导'
    toggle.setAttribute('aria-expanded', String(open))
  }
  show(expanded)
  header.append(el('h2', '', '首次使用向导'), toggle)
  section.append(header, el('p', 'installation-location', '当前服务 · ' + location.origin + '　素材将发送到此设备处理。'), body)
  const steps = el('ol', 'installation-steps')
  for (const step of installationSteps(report)) {
    const row = el('li')
    row.append(el('strong', '', step.title), el('p', '', step.detail))
    steps.append(row)
  }
  const controls = el('div', 'guide-row')
  controls.append(action('试用示例图片', onExample, 'primary'), action('配置国内 / 国际下载源', () => {
    settings.open = true
    const network = settings.querySelector('[name="OPEN_MEDIAKIT_NETWORK"]')
    network?.focus({ preventScroll: true })
    ;(network || settings).scrollIntoView({ block: 'center' })
  }))
  body.append(steps, controls, el('h3', '', '选择需要的功能'), el('p', 'guide-note',
    '可多选。勾选只生成清单，每项需在准备面板中确认。文件大小仅含已知权重，不含运行环境。'))
  const choices = el('div', 'guide-choices')
  const list = el('div', 'guide-list')
  const tools = report.tools.filter(tool => !tool.basic || !tool.available)
  function redraw() {
    list.replaceChildren()
    for (const tool of tools.filter(t => !t.unsupported_reason && selectedTools.has(t.name))) {
      const item = el('div', 'guide-item')
      const row = el('div', 'guide-row')
      const job = setups[tool.name]
      const active = ['running', 'cancelling'].includes(job?.status)
      const ready = tool.available && tool.readiness?.state !== 'failed'
      row.append(el('strong', '', tool.title), action(active ? '查看进度' : ready ? '打开工具' : '核对准备项',
        () => active || !ready ? onPrepare(tool.name) : location.assign('/' + tool.name)))
      item.append(row)
      if (!ready) item.append(el('p', '', tool.steps?.join(' · ') || tool.readiness?.message || '请在面板中检查环境'))
      for (const model of guideModels(tool.name, models)) {
        const files = (model.artifacts || []).filter(file => !file.present)
        const bytes = files.reduce((n, file) => n + (file.size_bytes || 0), 0)
        const weight = bytes ? ' · 待下载约 ' + size(bytes) : model.artifacts?.length ? ' · 已有本地文件' : ' · 大小以准备时为准'
        item.append(el('p', '', model.title + weight + ' · ' + model.purpose))
        if (model.weights_license) item.append(el('p', '', '权重许可 · ' + model.weights_license))
      }
      list.append(item)
    }
  }
  for (const tool of tools) {
    const option = el('label')
    const check = el('input')
    check.type = 'checkbox'
    check.disabled = Boolean(tool.unsupported_reason)
    if (check.disabled) option.title = tool.unsupported_reason
    check.checked = !check.disabled && selectedTools.has(tool.name)
    check.onchange = () => {
      if (check.checked) selectedTools.add(tool.name)
      else selectedTools.delete(tool.name)
      redraw()
    }
    option.append(check, el('span', '', tool.title), el('small', '', tool.unsupported_reason ? '不可用' : tool.readiness?.state === 'failed' ? '需检查' : tool.available ? '可用' : '待准备'))
    choices.append(option)
  }
  redraw()
  body.append(choices, list)
  return section
}

export function renderEnvironment(container, report, { models, setups, onExample, configuration, usage, onPreview, onCleanup, onSave, onImport, onPrepare, onCheck, onClear, storageAvailable }) {
  const expanded = new Set(Array.from(container.querySelectorAll('.model-details[open]'), item => item.dataset.model))
  const activeTab = container.querySelector('[role="tab"]:focus')?.id
  const previousForm = container.querySelector('.environment-settings-form')
  const focused = previousForm?.contains(document.activeElement) ? document.activeElement.name : null
  const edited = previousForm?.dataset.dirty === 'true'
    ? [...previousForm.elements].filter(input => input.name).map(input => [input.name, input.type === 'checkbox' ? input.checked : input.value])
    : []
  const environment = el('section', 'environment-overview')
  const torch = report.torch || {}
  environment.append(
    fact('Python', report.python, `Open MediaKit ${report.version}`),
    fact('视频引擎', report.ffmpeg && report.ffprobe ? '已就绪' : '缺少依赖', 'FFmpeg / FFprobe'),
    fact('推理设备', torch.installed ? torch.device.toUpperCase() : '基础处理可用', torch.installed ? `PyTorch ${torch.version}` : '模型工具需单独准备依赖'),
    fact('磁盘可用', report.storage ? size(report.storage.free_bytes) : '—', '服务工作目录所在磁盘'),
  )
  const grid = el('div', 'model-grid')
  for (const model of models) {
    const tool = report.tools.find(item => item.name === (modelTools[model.id] || 'video.trim'))
    const setup = setups[tool?.name]
    const running = ['running', 'cancelling'].includes(setup?.status)
    const damaged = model.artifacts?.some(item => ['size-mismatch', 'checksum-mismatch'].includes(item.integrity))
    const card = el('section', 'model-card')
    const head = el('div', 'model-card-head')
    const details = el('details', 'model-details')
    details.dataset.model = model.id
    details.open = expanded.has(model.id)
    details.append(el('summary', '', '文件与许可'))
    if (tool?.unsupported_reason) {
      card.classList.add('is-unsupported')
      head.append(el('h3', '', model.title), el('span', 'status-unavailable', '不可用'))
      card.append(head, el('p', 'model-purpose', model.purpose), el('p', 'model-steps', tool.unsupported_reason))
    } else {
      const checked = tool?.readiness?.state
      head.append(el('h3', '', model.title), el('span', checked === 'verified' && !damaged && !running ? 'status-ok' : 'status-wait', running ? (setup.purpose === 'check' || setup.steps?.some(step => step.kind === 'selfcheck' && ['waiting', 'running'].includes(step.status))) ? '自检中' : '准备中' : damaged ? '文件异常' : checked === 'failed' ? '自检未通过' : tool?.available ? checked === 'verified' ? '自检通过' : '已准备 · 待自检' : '待准备'))
      card.append(head, el('p', 'model-purpose', model.purpose))
      if (damaged) card.append(el('p', 'model-error', '本地文件未通过完整性检查，请替换后重新校验。'))
    }
    for (const artifact of model.artifacts || []) {
      const file = el('div', 'model-file')
      file.append(el('strong', '', artifact.file), el('span', '', `${size(artifact.size_bytes)} · ${integrityLabels[artifact.integrity] || '尚未校验'}`))
      const path = el('code', '', artifact.path)
      path.title = artifact.path
      file.append(path)
      details.append(file)
      if (!tool?.unsupported_reason) details.append(modelImportButton(model, artifact, onImport))
    }
    if (tool && !tool.available && !tool.unsupported_reason) {
      const steps = el('div', 'model-steps')
      for (const step of tool.steps || []) steps.append(el('p', '', step))
      details.append(steps)
    }
    if (setup && !tool?.unsupported_reason) card.append(el('p', setup.status === 'failed' ? 'model-error' : 'model-activity', running ? '准备正在后台进行，可打开面板查看进度。' : setup.status === 'failed' ? '上次准备未完成，可查看原因并继续。' : setup.message))
    const license = el('div', 'model-license')
    license.append(el('p', '', `代码：${model.code_license}`), el('p', '', `权重：${model.weights_license}`))
    const upstream = el('a', '', '查看上游项目 ↗')
    upstream.href = model.upstream
    upstream.target = '_blank'
    upstream.rel = 'noopener noreferrer'
    license.append(upstream)
    details.append(license)
    const actions = el('div', 'model-actions')
    if (tool && !tool.unsupported_reason) {
      const button = el('button', 'secondary', running ? '查看准备进度' : tool.available ? '查看准备 / 运行自检' : '查看准备项')
      button.type = 'button'
      button.onclick = () => onPrepare(tool.name)
      actions.append(button)
    }
    if (model.artifacts?.some(item => item.present)) {
      const button = el('button', 'secondary', '校验本地文件')
      button.type = 'button'
      button.onclick = async () => {
        button.disabled = true
        button.textContent = '正在校验…'
        try { await onCheck(model.id) } finally { button.disabled = false; button.textContent = '校验本地文件' }
      }
      details.append(button)
    }
    card.append(actions, details)
    grid.append(card)
  }
  const local = el('section', 'browser-storage')
  const copy = el('div')
  copy.append(el('h3', '', '当前浏览器的工作区'), el('p', '', storageAvailable ? '素材、参数与选区保存在此浏览器中，可在刷新后恢复。' : '当前浏览器存储不可用，操作仅在本次会话中保留。'))
  const clear = el('button', 'secondary', '清空工作区缓存')
  clear.type = 'button'
  clear.onclick = onClear
  local.append(copy, clear)
  const requested = new URLSearchParams(location.search).get('tab')
  const settings = renderSettings(configuration, onSave)
  settings.open = requested === 'settings' || Boolean(container.querySelector('#environment-settings')?.open)
  if (edited.length) {
    const form = settings.querySelector('form')
    form.dataset.dirty = 'true'
    for (const [name, value] of edited) {
      const input = form.elements.namedItem(name)
      if (!input) continue
      if (input.type === 'checkbox') input.checked = value
      else input.value = value
    }
  }
  const storage = container.querySelector('#server-storage') || renderStorage(usage, { onPreview, onCleanup })
  const previousGuide = container.querySelector('#guide-body')
  const showGuide = requested === 'guide' || (requested !== 'settings' && !(previousGuide?.hidden ?? guideHidden()))
  const guide = installationGuide(report, models, setups, settings, onPrepare, onExample, showGuide)
  const tabs = el('div', 'status-tabs')
  tabs.setAttribute('role', 'tablist')
  tabs.setAttribute('aria-label', '模型与环境')
  const sections = [
    ['environment', '运行环境', environment, guide, settings],
    ['models', '模型管理', grid],
    ['storage', '存储管理', storage, local],
  ]
  const panels = sections.map(([key, label, ...content], index) => {
    const tab = action(label, () => selectTab(key), 'status-tab')
    tab.id = 'tab-' + key
    tab.setAttribute('role', 'tab')
    tab.onkeydown = event => {
      const count = sections.length
      const next = { ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count,
        Home: 0, End: count - 1 }[event.key]
      if (next === undefined) return
      event.preventDefault()
      tabs.children[next].focus()
      tabs.children[next].click()
    }
    const panel = el('div', 'status-panel')
    panel.id = 'panel-' + key
    tab.setAttribute('aria-controls', panel.id)
    panel.setAttribute('role', 'tabpanel')
    panel.setAttribute('aria-labelledby', tab.id)
    panel.append(...content)
    tabs.append(tab)
    return panel
  })
  function selectTab(key) {
    const current = Math.max(0, sections.findIndex(([id]) => id === key))
    panels.forEach((panel, index) => {
      panel.hidden = index !== current
      tabs.children[index].tabIndex = panel.hidden ? -1 : 0
      tabs.children[index].setAttribute('aria-selected', String(!panel.hidden))
    })
    const url = new URL(location.href)
    if (current) url.searchParams.set('tab', sections[current][0])
    else url.searchParams.delete('tab')
    if (location.pathname === '/status' && url.href !== location.href) history.replaceState(null, '', url)
  }
  selectTab(requested)
  container.replaceChildren(tabs, ...panels)
  if (activeTab) document.getElementById(activeTab)?.focus({ preventScroll: true })
  if (focused) settings.querySelector('form').elements.namedItem(focused)?.focus({ preventScroll: true })
}
