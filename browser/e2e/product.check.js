async (page, options = {}) => {
  const baseURL = options.baseURL || new URL(page.url()).origin
  const assert = (condition, message) => { if (!condition) throw new Error(message) }
  const results = []
  const errors = []
  const onError = error => errors.push(error.message)
  page.on('pageerror', onError)
  let posts = 0
  let phase = 'running'
  const job = () => ({ id: `fixture-cancel-${posts}`, tool: 'image.inpaint', status: phase,
    message: 'fixture download', ready: false, transfer: { received: 50 * 1024**2, total: 100 * 1024**2, speed: 2 * 1024**2, resumed: posts > 1 ? 50 * 1024**2 : 0 },
    steps: [{ kind: 'model', model: 'big-lama.pt', lane: 'file', label: '下载图片模型', status: phase === 'cancelled' ? 'cancelled' : 'running' }],
  })
  await page.route('**/api/v1/tools', async route => {
    const response = await route.fetch()
    const body = await response.json()
    body.tools = body.tools.map(tool => tool.name === 'image.inpaint' ? { ...tool, available: false,
      setup: { automatic: [{ kind: 'model', model: 'big-lama.pt', label: '下载图片模型', lane: 'file' }], manual: [] } } : tool)
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/v1/tools/*/prepare', async route => {
    posts++; phase = 'running'
    await route.fulfill({ status: 202, json: job() })
  })
  await page.route('**/api/v1/setup', route => route.fulfill({ json: { setups: posts ? [job()] : [] } }))
  await page.route('**/api/v1/setup/fixture-cancel-*', async route => {
    if (phase === 'cancelling') phase = 'cancelled'
    await route.fulfill({ json: job() })
  })
  await page.route('**/api/v1/setup/fixture-cancel-*/cancel', async route => {
    phase = 'cancelling'
    await route.fulfill({ json: job() })
  })
  await page.route('**/api/v1/setup/fixture-cancel-*/resume', async route => {
    posts++; phase = 'running'
    await route.fulfill({ status: 202, json: job() })
  })
  try {
    await page.goto(`${baseURL}/image.inpaint`)
    await page.locator('#prepare').click()
    await page.waitForFunction(() => !document.getElementById('preparation-start').disabled)
    await page.locator('#preparation-start').click()
    await page.locator('#preparation-transfer').waitFor({ state: 'visible' })
    assert((await page.locator('#preparation-transfer-text').textContent()).includes('MB/s'), 'Missing byte speed')
    await page.locator('#preparation-cancel').click()
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'cancelled')
    await page.locator('#preparation-start').click()
    assert(posts === 2, 'Resume duplicated setup request')
    await page.reload()
    await page.locator('#prepare').click()
    await page.waitForFunction(() => document.getElementById('preparation-transfer-text').textContent.includes('已续传'))
    await page.locator('#preparation-cancel').click()
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'cancelled')
    await page.locator('#preparation-close').click()
    results.push('cancel, resume, byte speed and reload observation stay consistent')
  } catch (error) { page.off('pageerror', onError); throw error } finally { await page.unrouteAll({ behavior: 'wait' }) }

  try {
    await page.goto(`${baseURL}/video.trim`)
    await page.locator('.artifact video').waitFor()
    const jobId = await page.locator('#job-id').textContent()
    const actual = await (await page.request.get(`${baseURL}/api/v1/jobs/${jobId}`)).json()
    const artifact = actual.artifacts.find(file => file.media_type.startsWith('video/'))
    let grants = 0
    await page.route(`**/api/v1/jobs/${jobId}`, async route => {
      const response = await route.fetch()
      const body = await response.json()
      body.artifacts = body.artifacts.map(file => file.id === artifact.id ? { ...file, size: 150 * 1024**2 } : file)
      await route.fulfill({ response, json: body })
    })
    await page.route(`**/api/v1/files/${artifact.id}/download`, async route => {
      grants++
      if (grants === 1) return route.fulfill({ json: { download_url: '/api/v1/downloads/expired/fixture.mp4', expires_at: 1, filename: artifact.name } })
      await route.continue()
    })
    await page.reload()
    await page.waitForFunction(() => document.querySelector('.artifact video')?.readyState >= 1)
    assert((await page.locator('.artifact-meta').first().textContent()).includes('150.0 MB'), 'Large video fixture not applied')
    assert(grants >= 2, 'Expired preview URL was not refreshed')
    await page.locator('.comparison-toggle').click()
    await page.waitForFunction(() => document.querySelector('.comparison-original video')?.readyState >= 1)
    await page.locator('.comparison-seek').evaluate(input => { input.value = '0.3'; input.dispatchEvent(new Event('input', { bubbles: true })) })
    const offset = Number(actual.parameters.start || 0)
    await page.waitForFunction(offset => {
      const original = document.querySelector('.comparison-original video')
      const result = document.querySelector('.comparison-result video')
      return original && result && Math.abs(original.currentTime - result.currentTime - offset) < 0.1
    }, offset)
    assert(artifact.name.endsWith('.mp4') && artifact.name !== 'result.mp4', 'Result filename is not descriptive')
    results.push('large videos stream, expired URLs refresh and trimmed comparison seeks align')
    await page.unrouteAll({ behavior: 'wait' })

    await page.goto(`${baseURL}/image.edit`)
    await page.locator('.artifact img').waitFor({ state: 'attached' })
    await page.locator('#result-tab').click()
    await page.locator('.comparison-toggle').click()
    await page.waitForFunction(() => document.querySelector('.comparison-original img')?.naturalWidth > 0)
    await page.locator('.comparison-zoom').evaluate(input => { input.value = '2'; input.dispatchEvent(new Event('input', { bubbles: true })) })
    assert(await page.locator('.comparison-result img').evaluate(image => image.style.width) === '200%', 'Result zoom did not update')
    assert(await page.locator('.comparison-original img').evaluate(image => image.style.width) === '200%', 'Source zoom did not update')
    results.push('image comparison shares zoom between source and result')

    let cleanups = 0
    await page.route('**/api/v1/storage/preview', route => route.fulfill({ json: { id: 'fixture-plan', jobs: 2, unused_files: 3, bytes: 1024**2, cache: false, protected_jobs: 4 } }))
    await page.route('**/api/v1/storage/cleanup', route => { cleanups++; return route.fulfill({ json: { jobs: 2, unused_files: 3, bytes: 1024**2 } }) })
    await page.locator('#status-link').click()
    await page.getByRole('tab', { name: '存储管理' }).click()
    await page.getByRole('button', { name: '预览清理范围', exact: true }).click()
    await page.locator('.storage-dialog').waitFor()
    assert(cleanups === 0, 'Preview deleted server files')
    await page.locator('.storage-dialog').getByRole('button', { name: '取消', exact: true }).click()
    assert(cleanups === 0, 'Dismissal submitted cleanup')
    await page.getByRole('button', { name: '预览清理范围', exact: true }).click()
    await page.getByRole('button', { name: '确认清理', exact: true }).click()
    await page.locator('.storage-dialog').waitFor({ state: 'detached' })
    assert(cleanups === 1, 'Confirmation did not submit exactly one cleanup')
    results.push('storage cleanup requires preview and explicit confirmation')
    assert(errors.length === 0, errors.join('; '))
    return results
  } finally {
    page.off('pageerror', onError)
    await page.unrouteAll({ behavior: 'wait' })
  }
}
