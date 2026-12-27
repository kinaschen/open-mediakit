async (page, options = {}) => {
  // Setup and import writes are intercepted; no runtime or model is downloaded.
  const baseURL = options.baseURL || new URL(page.url()).origin
  const assert = (condition, message) => { if (!condition) throw new Error(message) }
  let imported = false
  let imports = 0
  let saves = 0
  let settings = null
  let started = 0
  const errors = []
  const onError = error => errors.push(error.message)
  page.on('pageerror', onError)
  await page.route('**/api/v1/tools/*/prepare', route => { started++; return route.fulfill({ status: 400, json: { error: 'fixture: no downloads allowed' } }) })
  await page.route('**/api/v1/setup', route => route.fulfill({ json: { setups: [] } }))
  await page.route('**/api/v1/tools', async route => {
    const response = await route.fetch()
    const body = await response.json()
    body.tools = body.tools.map(tool => tool.name === 'video.remove_subtitles' ? {
      ...tool, available: imported, missing: imported ? [] : ['model: infer_model.pth'],
      setup: { automatic: [], manual: imported ? [] : [{ kind: 'manual', requirement: 'model: infer_model.pth', label: '上传导入 STTN 权重 infer_model.pth' }] },
    } : tool)
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/v1/models', async route => {
    const response = await route.fetch()
    const body = await response.json()
    for (const model of body.models) if (model.id === 'sttn-lite') for (const artifact of model.artifacts) {
      artifact.present = imported
      artifact.integrity = imported ? 'ok' : 'missing'
    }
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/v1/models/sttn-lite/import?*', async route => {
    imports++
    assert(new URL(route.request().url()).searchParams.get('filename') === 'infer_model.pth', 'Import destination follows user filename')
    if (imports === 1) return route.fulfill({ status: 400, json: { error: '模型文件校验失败，请选择匹配的权重' } })
    imported = true
    await route.fulfill({ status: 201, json: { model: { id: 'sttn-lite' } } })
  })
  await page.route('**/api/v1/settings', async route => {
    if (route.request().method() === 'PUT') {
      saves++
      if (saves === 1) return route.fulfill({ status: 400, json: { error: 'fixture: 程序文件不存在，请检查路径' } })
      const values = route.request().postDataJSON()
      settings.fields = settings.fields.map(field => ({ ...field, value: values[field.name], source: 'page' }))
      return route.fulfill({ json: settings })
    }
    if (!settings) settings = await (await route.fetch()).json()
    await route.fulfill({ json: settings })
  })
  try {
    await page.setViewportSize({ width: 1440, height: 960 })
    await page.goto(`${baseURL}/video.remove_subtitles`)
    await page.locator('#prepare').click()
    await page.locator('#preparation-dialog').waitFor({ state: 'visible' })
    await page.waitForFunction(() => !document.getElementById('preparation-check').disabled)
    assert((await page.locator('#preparation-plan').innerText()).includes('上传导入'), 'Import has no page action')
    const payload = { name: 'upstream-weight.pth', mimeType: 'application/octet-stream', buffer: Buffer.from('synthetic import fixture') }
    await page.locator('#preparation-plan input[type=file]').setInputFiles(payload)
    await page.getByRole('alert').filter({ hasText: '模型文件校验失败' }).waitFor()
    assert(await page.locator('#preparation-dialog').isVisible(), 'Import failure dismissed setup')
    await page.locator('#preparation-plan input[type=file]').setInputFiles(payload)
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'ready')
    assert(imports === 2 && started === 0, 'Import triggered another setup operation')
    await page.locator('#preparation-done').click()
    await page.locator('a[href="/audio.separate"]').first().click()
    await page.locator('#prepare').click()
    await page.getByRole('button', { name: '使用已有环境 / 更改存储位置' }).click()
    await page.locator('#environment-settings').waitFor()
    const root = page.locator('input[name="OPEN_MEDIAKIT_MODEL_DIR"]')
    await root.fill('/fixture/models')
    await page.getByRole('button', { name: '保存并检查', exact: true }).click()
    await page.locator('.environment-settings-footer').getByText('fixture: 程序文件不存在，请检查路径').waitFor()
    assert(await root.inputValue() === '/fixture/models', 'Save failure discarded edits')
    await page.getByRole('button', { name: '保存并检查', exact: true }).click()
    await page.getByText('设置已保存并检查。缺少的部分可在对应卡片中继续准备。', { exact: true }).waitFor()
    await page.locator('a[href="/audio.separate"]').first().click()
    await page.locator('#status-link').click()
    await page.getByRole('tab', { name: '运行环境' }).click()
    const settings = page.locator('#environment-settings')
    if (!await settings.evaluate(node => node.open)) await settings.locator('summary').click()
    await root.waitFor()
    assert(await root.inputValue() === '/fixture/models', 'Saved page configuration was lost')
    assert(started === 0 && errors.length === 0, `Unexpected setup or script failure: ${errors.join('; ')}`)
    return ['model import reports checksum failure and retries in place', 'successful import refreshes readiness without installing', 'preparation links directly to page configuration', 'settings retain failed edits and reload saved paths']
  } finally {
    page.off('pageerror', onError)
    await page.unrouteAll({ behavior: 'wait' })
  }
}
