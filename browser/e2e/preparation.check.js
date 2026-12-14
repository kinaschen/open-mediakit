async (page, options = {}) => {
  // All preparation POSTs are intercepted. This check never installs or downloads.
  const baseURL = options.baseURL || (page.url().startsWith('http') ? new URL(page.url()).origin : 'http://127.0.0.1:8000')
  const fixtureDir = options.fixtureDir || '/tmp/open-mediakit-e2e'
  const assert = (condition, message) => { if (!condition) throw new Error(message) }
  const automatic = [
    { kind: 'package', component: 'torch', label: '安装 PyTorch', lane: 'env' },
    { kind: 'model', model: 'big-lama.pt', label: '下载图片去水印模型 big-lama.pt', lane: 'file' },
  ]
  let phase = 'pending'
  let posts = 0
  let polls = 0
  let manualReady = false
  let mediaJobs = 0
  let simulateDisconnection = false
  const job = () => ({
    id: `fixture-prepare-${posts}`, tool: 'image.inpaint',
    status: phase === 'done' ? 'succeeded' : phase === 'failed' ? 'failed' : 'running',
    ready: phase === 'done',
    error: phase === 'failed' ? 'URLError: DNS resolution failed for fixture.invalid' : null,
    message: phase === 'done' ? '准备完成，可以开始处理。' : phase === 'failed' ? '下载未完成' : '正在准备模型文件',
    steps: automatic.map((step, index) => ({ ...step, status: index === 0 || phase === 'done' ? 'succeeded' : phase === 'failed' ? 'failed' : 'running' })),
  })
  const onRequest = request => { if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/v1/jobs') mediaJobs++ }
  page.on('request', onRequest)
  await page.route('**/api/v1/tools', async route => {
    const response = await route.fetch()
    const body = await response.json()
    body.tools = body.tools.map(tool => {
      if (tool.name === 'image.inpaint') return {
        ...tool, available: phase === 'done', missing: phase === 'done' ? [] : ['model: big-lama.pt'],
        setup: { automatic: phase === 'done' ? [] : phase === 'failed' ? automatic.slice(1) : automatic, manual: [] },
      }
      if (tool.name === 'video.upscale') return {
        ...tool, available: manualReady, missing: manualReady ? [] : ['model: realesr-general-x4v3.pth'],
        setup: { automatic: [], manual: manualReady ? [] : [{ kind: 'manual', requirement: 'model: realesr-general-x4v3.pth', label: 'Real-ESRGAN 权重需要按说明导入，页面不能代下载' }] },
      }
      return tool
    })
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/v1/setup', route => route.fulfill({ json: { setups: [] } }))
  await page.route('**/api/v1/tools/*/prepare', async route => {
    posts++
    phase = 'running'
    await route.fulfill({ status: 202, json: job() })
  })
  await page.route('**/api/v1/setup/fixture-prepare-*/resume', async route => {
    posts++
    phase = 'running'
    await route.fulfill({ status: 202, json: job() })
  })
  await page.route('**/api/v1/setup/fixture-prepare-*', async route => {
    if (route.request().method() === 'POST') { posts++; phase = 'running'; return route.fulfill({ status: 202, json: job() }) }
    polls++
    if (simulateDisconnection) { simulateDisconnection = false; await route.abort('failed'); return }
    await route.fulfill({ json: job() })
  })
  const openPanel = async () => {
    await page.locator('#prepare').click()
    await page.locator('#preparation-dialog').waitFor({ state: 'visible' })
    await page.waitForFunction(() => !document.getElementById('preparation-check').disabled)
  }
  try {
    await page.setViewportSize({ width: 1440, height: 960 })
    await page.goto(`${baseURL}/image.inpaint`)
    await page.locator('#prepare').waitFor()
    await page.locator('#inputs input[type=file]').setInputFiles(`${fixtureDir}/image.png`)
    await openPanel()
    assert(posts === 0, 'Opening the panel started a download')
    assert((await page.locator('#preparation-plan').innerText()).includes('196.3 MB'), 'Missing catalog download size')
    assert((await page.locator('#preparation-plan').innerText()).includes('随系统变化'), 'Package size presented as fixed')
    await page.keyboard.press('Enter')
    assert(posts === 0, 'Opening focus activated installation with Enter')
    await page.keyboard.press('Escape')
    assert(await page.locator('#preparation-dialog').isHidden(), 'Escape did not dismiss panel')
    assert(await page.locator('#prepare').evaluate(node => node === document.activeElement), 'Dialog did not return focus')
    await openPanel()
    await page.locator('#preparation-start').dblclick()
    await page.waitForFunction(() => document.querySelector('.preparation-step.is-running'))
    assert(posts === 1, 'Duplicate preparation request')
    await page.getByRole('button', { name: '收起，后台继续', exact: true }).click()
    const before = polls
    await page.waitForTimeout(1200)
    assert(polls > before, 'Collapsing the dialog stopped observation')
    await openPanel()
    assert(posts === 1, 'Reopening the dialog restarted preparation')
    simulateDisconnection = true
    await page.waitForFunction(() => document.getElementById('preparation-state').textContent === '正在恢复准备状态')
    await page.waitForFunction(() => document.getElementById('preparation-state').textContent === '正在准备模型文件')
    phase = 'failed'
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'failed')
    assert((await page.locator('#preparation-error').innerText()).includes('网络'), 'Missing actionable failure guidance')
    assert(await page.locator('.preparation-step.is-succeeded').count() === 1, 'Completed step was discarded after failure')
    assert(await page.locator('#preparation-log').evaluate(node => !node.open), 'Technical output expanded by default')
    await page.waitForFunction(() => !document.getElementById('preparation-start').disabled)
    await page.getByRole('button', { name: '重试未完成项', exact: true }).click()
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'running')
    assert(posts === 2, 'Retry did not create exactly one preparation')
    phase = 'done'
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'ready')
    await page.getByRole('button', { name: '完成', exact: true }).click()
    assert(await page.locator('#availability').isHidden(), 'Readiness hint did not clear after completion')
    assert(await page.locator('#submit').isEnabled(), 'Processing did not unlock after completion')
    assert(mediaJobs === 0, 'Preparation automatically started media processing')

    await page.locator('a[href="/video.upscale"]').first().click()
    await openPanel()
    assert(await page.locator('#preparation-start').isHidden(), 'Manual preparation advertised automatic download')
    assert((await page.locator('#preparation-plan').innerText()).includes('上传导入'), 'Missing manual preparation guidance')
    await page.locator('.preparation-resource summary').click()
    assert(await page.locator('.preparation-resource a').count() === 1, 'Missing upstream preparation instructions')
    manualReady = true
    await page.locator('#preparation-check').click()
    await page.waitForFunction(() => document.getElementById('preparation-dialog').dataset.state === 'ready')
    assert(posts === 2, 'Readiness refresh started another preparation')
    await page.locator('#preparation-done').click()
    return ['opening is read-only and focus returns on dismiss', 'known sizes and honest package estimates', 'background progress and connection recovery', 'failure guidance and retry retain completed steps', 'readiness unlocks without starting media processing', 'page import and explicit recheck']
  } catch (error) {
    throw new Error(`${error.message}; phase=${phase}; posts=${posts}; state=${await page.locator('#preparation-state').textContent()}; detail=${await page.locator('#preparation-error').textContent()}`)
  } finally {
    page.off('request', onRequest)
    await page.unrouteAll({ behavior: 'wait' })
  }
}
