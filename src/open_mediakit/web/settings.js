import { el } from './dom.js'

export function modelImportButton(model, artifact, onImport) {
  const button = el('button', 'secondary', artifact.present ? '替换权重' : '导入权重文件')
  button.type = 'button'
  const input = el('input')
  input.type = 'file'
  input.accept = '.pt,.pth,.onnx'
  input.hidden = true
  input.setAttribute('aria-label', `导入 ${artifact.file}`)
  input.onchange = async () => {
    const file = input.files[0]
    if (!file) return
    button.disabled = true
    button.textContent = '正在上传并校验…'
    try { await onImport(model.id, artifact.file, file) }
    catch (error) {
      const message = el('p', 'model-error', error.message)
      message.setAttribute('role', 'alert')
      button.parentElement?.append(message)
    } finally {
      button.disabled = false
      button.textContent = artifact.present ? '替换权重' : '导入权重文件'
      input.value = ''
    }
  }
  button.onclick = () => input.click()
  const group = el('span', 'model-import')
  group.append(button, input)
  return group
}

export function renderSettings(configuration, onSave) {
  const section = el('details', 'environment-settings')
  section.id = 'environment-settings'
  section.append(el('summary', '', '环境设置 · 复用已有环境与更改存储位置'))
  section.append(el('p', '', '默认自动管理。路径均指服务所在设备；留空恢复自动选择。修改目录不会搬移已有文件，可随时改回原路径。'))
  const form = el('form', 'environment-settings-form')
  form.oninput = () => { form.dataset.dirty = 'true' }
  let group = null
  let lastGroup = null
  for (const field of configuration?.fields || []) {
    if (lastGroup !== field.group) {
      group = el('fieldset')
      group.append(el('legend', '', field.group))
      form.append(group)
      lastGroup = field.group
    }
    const label = el('label', 'environment-setting')
    label.append(el('span', '', field.label))
    let input
    if (field.kind === 'network') {
      input = el('select')
      for (const [value, title] of [['auto', '自动 · 允许官方源与大学镜像回退'], ['global', '国际网络 · 官方源'], ['china', '国内网络 · 大学镜像']]) {
        const option = el('option', '', title)
        option.value = value
        input.append(option)
      }
      input.value = field.value || 'global'
    } else {
      input = el('input')
      input.type = field.kind === 'url' ? 'url' : ['timeout', 'attempts'].includes(field.kind) ? 'number' : 'text'
      if (field.kind === 'timeout') { input.min = '10'; input.max = '300' }
      if (field.kind === 'attempts') { input.min = '1'; input.max = '6' }
      input.value = field.value || ''
      input.placeholder = '自动选择'
      input.autocomplete = 'off'
      input.spellcheck = false
    }
    input.name = field.name
    label.append(input)
    if (field.source === 'environment') label.append(el('small', '', '当前继承部署配置，可在此覆盖'))
    group.append(label)
  }
  const footer = el('div', 'environment-settings-footer')
  const button = el('button', 'primary', '保存并检查')
  button.type = 'submit'
  const message = el('p')
  message.setAttribute('role', 'status')
  footer.append(button, message)
  form.append(footer)
  form.onsubmit = async event => {
    event.preventDefault()
    if (button.disabled) return
    const values = {}
    for (const field of configuration.fields) {
      const input = form.elements.namedItem(field.name)
      values[field.name] = input.value
    }
    button.disabled = true
    message.textContent = '正在保存并检查…'
    try {
      await onSave(values)
      form.dataset.dirty = 'false'
      message.textContent = '已保存并更新工具状态。缺少的部分可在对应工具卡片中继续准备。'
      message.className = ''
    } catch (error) { message.textContent = error.message; message.className = 'model-error' }
    finally { button.disabled = false }
  }
  section.append(el('p', 'network-source-note', '网络区域决定留空项的默认下载源；手动填写的 HTTPS 地址优先。通用 Python 包镜像与 PyTorch CPU/CUDA 专用源分别配置。模型可使用你信任的 GitHub 下载代理，文件仍会校验，代理失败后尝试上游源。'), form)
  return section
}
