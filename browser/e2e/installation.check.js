async (page, options = {}) => {
  // Writes are mocked: no software installation or model download is allowed.
  const baseURL = options.baseURL || new URL(page.url()).origin
  const assert = (condition, message) => { if (!condition) throw new Error(message) }
  let posts = 0
  let accepted = false
  let settings
  const job = { id: 'fixture-accepted-install', tool: 'video.upscale', purpose: 'prepare', status: 'running',
    created: Date.now() / 1000, ready: false, message: 'fixture model preparation',
    steps: [{ kind: 'model', model: 'realesr-general-x4v3.pth', label: '下载超分模型', lane: 'file', status: 'running' }] }
  await page.route('**/api/v1/settings', async route => {
    if (!settings) settings = await (await route.fetch()).json()
    if (route.request().method() === 'PUT') {
      const values = route.request().postDataJSON()
      settings.fields = settings.fields.map(field => ({ ...field, value: values[field.name], source: 'page' }))
    }
    await route.fulfill({ json: settings })
  })
  await page.route('**/api/v1/setup', route => route.fulfill({ json: { setups: accepted ? [job] : [] } }))
  await page.route('**/api/v1/tools/video.upscale/prepare', async route => {
    posts++
    accepted = true
    await route.abort('failed')
  })
  await page.route('**/api/v1/setup/fixture-accepted-install', route => route.fulfill({ json: job }))
  try {
    await page.goto(`${baseURL}/status?tab=guide`)
    await page.getByRole('heading', { name: '首次使用向导', exact: true }).waitFor()
    assert((await page.locator('.installation-location').textContent()).includes(new URL(baseURL).origin), 'Wrong service location')
    assert((await page.locator('.installation-steps').textContent()).includes('复用'), 'Existing Torch not explained')
    await page.getByRole('button', { name: '配置国内 / 国际下载源', exact: true }).click()
    await page.locator('[name="OPEN_MEDIAKIT_NETWORK"]').selectOption('auto')
    await page.locator('[name="OPEN_MEDIAKIT_PIP_INDEX_URL"]').fill('https://fixture.invalid/simple')
    await page.locator('[name="OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT"]').fill('60')
    await page.getByRole('button', { name: '保存并检查', exact: true }).click()
    await page.getByText('设置已保存并检查。缺少的部分可在对应卡片中继续准备。', { exact: true }).waitFor()
    assert(settings.fields.find(field => field.name === 'OPEN_MEDIAKIT_NETWORK').value === 'auto', 'Source profile lost')
    assert(settings.fields.find(field => field.name === 'OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT').value === '60', 'Timeout setting lost')
    assert(posts === 0, 'Guide or source settings started downloads')
    await page.goto(`${baseURL}/video.upscale`)
    await page.locator('#prepare').click()
    await page.waitForFunction(() => !document.getElementById('preparation-check').disabled)
    await page.locator('#preparation-start').click()
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'running')
    await page.waitForTimeout(1100)
    assert(posts === 1, 'Ambiguous POST response was submitted again')
    assert(await page.locator('#preparation-error').isHidden(), 'Accepted setup recovery still reports failure')
    return ['first-use guide identifies service and reuses existing Torch', 'network settings are saved without downloading',
      'lost prepare response recovers the accepted task without another POST']
  } finally {
    await page.unrouteAll({ behavior: 'wait' })
  }
}
