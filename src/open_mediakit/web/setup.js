import { $, el, size } from './dom.js'
import { modelImportButton } from './settings.js'

export function preparationState(tool, job) {
  if (tool?.unsupported_reason) return { kind: 'unsupported', title: '当前平台不可用', detail: tool.unsupported_reason, action: '' }
  const automatic = tool?.setup?.automatic || []
  const manual = tool?.setup?.manual || []
  const current = job?.steps?.find(step => ['running', 'waiting'].includes(step.status))
  const completed = job?.steps?.filter(step => step.status === 'succeeded').length || 0
  const preparingTitle = current?.kind === 'selfcheck' ? '正在运行本地自检' : job?.transfer ? '正在下载模型' : current?.lane === 'file' ? '正在准备模型文件' : '正在准备运行环境'
  if (['running', 'cancelling'].includes(job?.status)) return {
    kind: 'running', title: job.status === 'cancelling' ? '正在取消准备' : job.connection_error ? '正在恢复准备状态' : job.purpose === 'check' ? '正在运行本地自检' : preparingTitle,
    detail: job.connection_error ? '连接暂时中断，正在重新获取进度。' : [current?.label || '正在准备依赖与模型', current?.status === 'waiting' ? '等待其他依赖安装完成' : '', job.steps?.length ? `${completed} / ${job.steps.length} 项已完成` : ''].filter(Boolean).join(' · '),
    action: '查看进度',
  }
  if (tool?.readiness?.state === 'failed') return { kind: 'failed', title: '本地自检未通过', detail: tool.readiness.message, action: '查看自检结果' }
  if (tool?.available) return { kind: 'ready', title: tool.readiness?.state === 'verified' ? '本地自检通过' : '文件与依赖已准备', detail: tool.readiness?.state === 'verified' ? '已验证本地文件与运行依赖，可开始处理素材。' : '可以开始处理，也可先运行本地自检确认模型能加载。', action: '查看准备情况' }
  if (job?.status === 'cancelled') return { kind: 'cancelled', title: '准备已取消', detail: '已完成和已下载的部分会保留，可继续准备。', action: '继续准备' }
  if (['failed', 'interrupted'].includes(job?.status)) return {
    kind: 'failed', title: job.status === 'interrupted' ? '准备已中断' : '准备未完成',
    detail: '已完成的部分会保留，查看原因后可继续准备。', action: '查看并处理',
  }
  if (job?.status === 'succeeded') return manual.length && !automatic.length
    ? { kind: 'manual', title: '还需导入模型文件', detail: `自动准备已完成，还有 ${manual.length} 项可在此上传导入。`, action: '导入剩余文件' }
    : { kind: 'check', title: '还有准备项未通过检查', detail: '可以重新检查工具状态，或继续准备剩余项目。', action: '检查准备情况' }
  if (!automatic.length) return { kind: 'manual', title: '需要导入模型文件', detail: '选择已下载的模型文件，上传后会自动校验并放到正确位置。', action: '导入模型' }
  return {
    kind: 'pending', title: '首次使用需要准备',
    detail: manual.length ? `可自动准备 ${automatic.length} 项，另有 ${manual.length} 项可在页面导入。` : '依赖和模型准备完成后，将自动运行本地自检。',
    action: '查看准备项',
  }
}

export function preparationTransferText(transfer) {
  const file = [transfer.file_count ? `第 ${transfer.file_index} / ${transfer.file_count} 个文件` : '', transfer.file].filter(Boolean).join(' · ')
  const bytes = `${size(transfer.received)}${transfer.total ? ` / ${size(transfer.total)}` : ''}${transfer.speed ? ` · ${size(transfer.speed)}/s` : ''}${transfer.resumed ? ' · 已续传' : ''}`
  return [file, bytes].filter(Boolean).join(' · ')
}

export function preparationError(message) {
  const text = String(message || '')
  if (/no space left|磁盘空间不足/i.test(text)) return '服务设备的磁盘空间不足，清理空间后可重试。'
  if (/permission denied|access is denied|权限/i.test(text)) return '服务无法安装依赖或写入模型目录，请检查运行账号和目录权限。'
  if (/checksum|校验失败/i.test(text)) return '下载文件未通过完整性校验，请重试未完成的项目。'
  if (/timed? ?out|timeout|connection|dns|urlopen|网络/i.test(text)) return '无法完成下载连接，请检查服务所在设备的网络或下载源后重试。'
  if (/no matching distribution|requires-python/i.test(text)) return '未找到兼容的依赖版本，请检查 Python 版本与软件源。'
  return text.split('\n')[0].slice(0, 220) || '准备没有完成，可展开运行详情查看原因。'
}

export function preparationModel(item, models) {
  const file = item.model || item.requirement?.replace(/^model: /, '')
  if (file) {
    const model = models.find(model => model.artifacts?.some(artifact => artifact.file === file))
    if (model) return { model, artifact: model.artifacts.find(artifact => artifact.file === file) }
  }
  const id = item.kind === 'sensevoice' ? 'sensevoice-small' : item.kind === 'demucs' || item.requirement === 'prepare demucs runtime' ? 'demucs' : null
  return id ? { model: models.find(model => model.id === id) } : {}
}

const stepLabels = { queued: '未开始', waiting: '等待安装环境', running: '进行中', succeeded: '已完成', failed: '未完成' }
export function createPreparationPanel({ getTool, getJob, getModels, onStart, onRefresh, onImport, onConfigure, onCancel, onResume, onSelfCheck }) {
  const dialog = $('preparation-dialog')
  const pending = new Set()
  let selected = null
  let checking = null
  let error = ''
  let signature = ''
  let opener = null

  function renderPlan(tool, job) {
    const plan = tool.setup || { automatic: [], manual: [] }
    const steps = job?.steps?.length ? job.steps : plan.automatic.map(item => ({ ...item, status: 'queued' }))
    const models = getModels()
    const nextSignature = JSON.stringify([steps, job?.status, plan.manual, models.map(model => [model.id, model.artifacts])])
    if (nextSignature === signature) return
    signature = nextSignature
    const root = $('preparation-plan')
    const openDetails = new Set([...root.querySelectorAll('details[open]')].map(node => node.dataset.key))
    root.replaceChildren()
    if (steps.length) {
      const section = el('section', 'preparation-section')
      const completed = steps.filter(step => step.status === 'succeeded').length
      const heading = el('div', 'preparation-section-head')
      heading.append(el('h3', '', '自动准备'), el('span', '', job ? `${completed} / ${steps.length} 项已完成` : `${steps.length} 项`))
      section.append(heading)
      for (const [index, step] of steps.entries()) {
        const row = el('div', `preparation-step is-${step.status}`)
        row.dataset.step = String(index)
        const mark = el('span', 'preparation-step-mark', step.status === 'succeeded' ? '✓' : step.status === 'failed' ? '!' : String(index + 1))
        mark.setAttribute('aria-hidden', 'true')
        const content = el('div', 'preparation-step-copy')
        const { artifact } = preparationModel(step, models)
        content.append(el('strong', '', step.label), el('small', '', step.lane === 'env' ? '运行环境与依赖 · 体积随系统变化' : artifact ? `模型文件 · ${size(artifact.size_bytes)}` : '模型文件 · 体积由上游发布决定'))
        row.append(mark, content, el('span', 'preparation-step-status', stepLabels[step.status] || '未开始'))
        section.append(row)
      }
      root.append(section)
    }
    if (plan.manual.length) {
      const section = el('section', 'preparation-section preparation-manual')
      const heading = el('div', 'preparation-section-head')
      heading.append(el('h3', '', '上传导入'), el('span', '', `${plan.manual.length} 项`))
      section.append(heading, el('p', 'preparation-manual-note', '从本机选择模型文件，系统会校验并保存到服务设备，无需手动放文件或修改配置。'))
      for (const [index, item] of plan.manual.entries()) {
        const row = el('div', 'preparation-manual-row')
        row.append(el('span', 'preparation-manual-dot', '•'), el('p', '', item.label))
        section.append(row)
        const { model, artifact } = preparationModel(item, models)
        if (artifact && onImport) {
          const button = modelImportButton(model, artifact, onImport)
          button.querySelector('button').disabled = job?.status === 'running'
          section.append(button)
        }
        if (model) {
          const details = el('details', 'preparation-resource')
          details.dataset.key = `manual-${index}`
          details.open = openDetails.has(details.dataset.key)
          details.append(el('summary', '', artifact ? `${artifact.file} · ${size(artifact.size_bytes)}` : '查看来源与配置位置'))
          if (artifact?.path) details.append(el('code', '', artifact.path))
          const source = el('a', '', '查看上游准备说明 ↗')
          source.href = model.upstream
          source.target = '_blank'
          source.rel = 'noopener noreferrer'
          details.append(source)
          section.append(details)
        }
      }
      root.append(section)
    }
    if (onConfigure) {
      const configure = el('button', 'preparation-configure', '使用已有环境 / 更改存储位置')
      configure.type = 'button'
      configure.onclick = () => onConfigure().catch(failure => { error = failure.message; update() })
      root.append(configure)
    }
  }

  function update() {
    if (!selected || !dialog.open) return
    const tool = getTool(selected)
    if (!tool) return
    const job = getJob(selected)
    const state = preparationState(tool, job)
    const starting = pending.has(selected)
    const isChecking = checking === selected
    dialog.dataset.state = state.kind
    $('preparation-title').textContent = tool.title
    $('preparation-state').textContent = isChecking ? '正在检查准备情况…' : starting ? '正在创建准备任务…' : state.title
    $('preparation-intro').textContent = ['ready', 'check'].includes(state.kind) || job?.connection_error || state.kind === 'manual' && job?.status === 'succeeded' ? state.detail : '准备的依赖与模型保存在当前服务所在设备，后续处理不会自动下载。'
    renderPlan(tool, job)
    const failure = error || (state.kind === 'failed' ? preparationError(tool.readiness?.state === 'failed' ? tool.readiness.message : job?.error || job?.message) : '')
    $('preparation-error').hidden = !failure
    $('preparation-error').textContent = failure
    const log = [job?.connection_error, ...(job?.log || []).map(item => item.message), job?.error || job?.message].filter(Boolean).join('\n')
    $('preparation-log').hidden = !log
    $('preparation-log-text').textContent = log
    const automatic = tool.setup?.automatic || []
    const canStart = automatic.length > 0 && ['pending', 'failed', 'check', 'cancelled'].includes(state.kind)
    $('preparation-start').hidden = !canStart && !starting
    $('preparation-start').disabled = starting || isChecking
    $('preparation-start').textContent = starting ? '正在提交…' : state.kind === 'cancelled' ? '继续准备' : state.kind === 'failed' ? '重试未完成项' : tool.setup?.manual?.length ? '开始自动准备' : '开始准备'
    $('preparation-run-check').hidden = !tool.available || state.kind === 'running'
    $('preparation-run-check').disabled = starting || isChecking
    $('preparation-cancel').hidden = state.kind !== 'running'
    $('preparation-cancel').disabled = job?.status === 'cancelling'
    $('preparation-cancel').textContent = job?.status === 'cancelling' ? '取消中…' : '取消准备'
    const transfer = job?.transfer
    $('preparation-transfer').hidden = !transfer || state.kind !== 'running'
    if (transfer) {
      $('preparation-transfer-text').textContent = preparationTransferText(transfer)
      const bar = $('preparation-transfer-progress')
      if (transfer.total) { bar.max = transfer.total; bar.value = transfer.received } else bar.removeAttribute('value')
    }
    $('preparation-check').hidden = state.kind === 'ready'
    $('preparation-check').disabled = isChecking || starting
    $('preparation-check').textContent = isChecking ? '检查中…' : '重新检查'
    $('preparation-check').className = !canStart && ['manual', 'check'].includes(state.kind) ? 'primary' : 'secondary'
    $('preparation-done').textContent = state.kind === 'running' || starting ? '收起，后台继续' : state.kind === 'ready' ? '完成' : ['manual', 'check'].includes(state.kind) ? '关闭' : '暂不准备'
    $('preparation-done').className = state.kind === 'ready' ? 'primary' : 'secondary'
    $('preparation-note').textContent = state.kind === 'running' ? '收起面板不会中断准备，完成后会自动更新此工具。' : state.kind === 'ready' ? '已更新工具状态，素材与参数保持不变。' : '只有点击准备按钮才会开始安装或下载。'
  }
  async function check() {
    if (checking === selected || !selected) return
    const name = selected
    checking = name
    error = ''
    update()
    try { await onRefresh(name) }
    catch (failure) { if (selected === name) error = `暂时无法检查：${failure.message}` }
    finally { if (checking === name) checking = null; update() }
  }
  function open(name) {
    if (selected !== name) { signature = ''; error = ''; $('preparation-log').open = false }
    selected = name
    update()
    if (!dialog.open) { opener = document.activeElement; dialog.showModal() }
    update()
    $('preparation-title').focus()
    check()
  }
  $('preparation-close').onclick = () => dialog.close()
  $('preparation-done').onclick = () => dialog.close()
  $('preparation-check').onclick = check
  $('preparation-cancel').onclick = async () => {
    const job = getJob(selected)
    if (!job || !onCancel) return
    try { await onCancel(job) } catch (failure) { error = failure.message; update() }
  }
  $('preparation-run-check').onclick = async () => {
    if (!selected || pending.has(selected) || !onSelfCheck) return
    const name = selected
    pending.add(name); error = ''; update()
    try { await onSelfCheck(name) } catch (failure) { error = failure.message }
    finally { pending.delete(name); update() }
  }
  dialog.addEventListener('close', () => {
    const fallback = document.querySelector('#workspace:not([hidden]) #prepare') || $('status-refresh')
    ;(opener?.isConnected ? opener : fallback)?.focus()
  })
  $('preparation-start').onclick = async () => {
    const name = selected
    const tool = getTool(name)
    if (!tool || pending.has(name) || checking === name || !tool.setup?.automatic?.length || ['running', 'cancelling'].includes(getJob(name)?.status)) return
    pending.add(name)
    error = ''
    update()
    try { const job = getJob(name); if (job && onResume && ['failed', 'cancelled', 'interrupted'].includes(job.status)) await onResume(job); else await onStart(name) }
    catch (failure) { if (selected === name) error = `${failure.network ? '未能确认准备状态' : '准备未能开始'}：${failure.message}` }
    finally { pending.delete(name); update() }
  }
  dialog.addEventListener('click', event => {
    const bounds = dialog.getBoundingClientRect()
    if (event.target === dialog && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) dialog.close()
  })
  return { open, update }
}
