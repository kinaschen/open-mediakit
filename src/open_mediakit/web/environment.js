import { el, size } from './dom.js'
import { renderSettings, modelImportButton } from './settings.js?v=ubuntu-install-v1'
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
    { title: '按需启用 AI 功能', detail: report.torch?.installed ? `已检测到 PyTorch ${report.torch.version}，已有环境优先复用。` : '基础工具无需 PyTorch；需要模型功能时再选择准备，不会默认下载全部模型。' },
    { title: '下载后直接使用', detail: '模型与依赖会保存在服务器。可选自检用于提前发现加载问题，结果会保存；真实效果仍需用自己的素材确认。' },
  ]
}

export function renderEnvironment(container, report, { models, setups, configuration, usage, onPreview, onCleanup, onSave, onImport, onPrepare, onCheck, onClear, storageAvailable }) {
  const settingsOpen = container.querySelector('#environment-settings')?.open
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
    const checked = tool?.readiness?.state
    head.append(el('h3', '', model.title), el('span', checked === 'verified' && !damaged && !running ? 'status-ok' : 'status-wait', running ? setup.purpose === 'check' ? '自检中' : '准备中' : damaged ? '文件异常' : checked === 'failed' ? '自检未通过' : tool?.available ? checked === 'verified' ? '自检通过' : '已准备 · 待自检' : '待准备'))
    card.append(head, el('p', 'model-purpose', model.purpose))
    if (damaged) card.append(el('p', 'model-error', '本地文件未通过完整性检查，请替换后重新校验。'))
    for (const artifact of model.artifacts || []) {
      const file = el('div', 'model-file')
      file.append(el('strong', '', artifact.file), el('span', '', `${size(artifact.size_bytes)} · ${integrityLabels[artifact.integrity] || '尚未校验'}`))
      const path = el('code', '', artifact.path)
      path.title = artifact.path
      file.append(path)
      card.append(file)
      card.append(modelImportButton(model, artifact, onImport))
    }
    if (tool && !tool.available) {
      const steps = el('div', 'model-steps')
      for (const step of tool.steps || []) steps.append(el('p', '', step))
      card.append(steps)
    }
    if (setup) card.append(el('p', setup.status === 'failed' ? 'model-error' : 'model-activity', running ? '准备正在后台进行，可打开面板查看进度。' : setup.status === 'failed' ? '上次准备未完成，可查看原因并继续。' : setup.message))
    const license = el('details', 'model-license')
    license.append(el('summary', '', '来源与许可'), el('p', '', `代码：${model.code_license}`), el('p', '', `权重：${model.weights_license}`))
    const upstream = el('a', '', '查看上游项目 ↗')
    upstream.href = model.upstream
    upstream.target = '_blank'
    upstream.rel = 'noopener noreferrer'
    license.append(upstream)
    card.append(license)
    const actions = el('div', 'model-actions')
    if (tool) {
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
      actions.append(button)
    }
    card.append(actions)
    grid.append(card)
  }
  const local = el('section', 'browser-storage')
  const copy = el('div')
  copy.append(el('h3', '', '当前浏览器的工作区'), el('p', '', storageAvailable ? '素材、参数与选区保存在此浏览器中，可在刷新后恢复。' : '当前浏览器存储不可用，操作仅在本次会话中保留。'))
  const clear = el('button', 'secondary', '清空工作区缓存')
  clear.type = 'button'
  clear.onclick = onClear
  local.append(copy, clear)
  const settings = renderSettings(configuration, onSave)
  settings.open = Boolean(settingsOpen)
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
  container.replaceChildren(
    environment,
    el('h2', 'section-title', '模型与依赖'),
    grid,
    settings,
    storage,
    local,
  )
  if (focused) settings.querySelector('form').elements.namedItem(focused)?.focus({ preventScroll: true })
}
