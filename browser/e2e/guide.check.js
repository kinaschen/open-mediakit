async (page, { baseURL }) => {
  const assert = (value, message) => { if (!value) throw new Error(message) }
  const posts = []
  await page.route('**/api/v1/**', route => {
    if (route.request().method() === 'GET') return route.continue()
    posts.push(route.request().url())
    return route.abort()
  })
  const button = name => page.getByRole('button', { name, exact: true })
  await page.goto(baseURL)
  await button('首次使用向导').click()
  await page.locator('.guide-choices label').filter({ hasText: '视频超分辨率' }).click()
  await page.locator('.guide-choices label').filter({ hasText: '图片人脸模糊' }).click()
  const list = page.locator('.guide-list')
  assert(await list.locator('.guide-item').count() === 2, 'Selections lost')
  const text = await list.textContent()
  assert(text.includes('Real-ESRGAN') && text.includes('YuNet') && text.includes('权重许可'), 'Missing weights or license')
  await button('收起引导').click()
  await page.reload()
  await button('展开引导').click()
  await button('试用示例图片').click()
  await page.waitForFunction(() => document.querySelector('#stage-media')?.width === 960)
  await page.locator('[data-ratio="1:1"]').click()
  assert(await page.locator('#param-crop').inputValue(), 'Example crop unavailable')
  await page.goto(baseURL)
  await page.getByRole('heading', { name: '媒体工作台' }).waitFor()
  assert(await page.locator('.guide-welcome').count() === 0, 'Dismissal lost')
  assert(posts.length === 0, 'Guide triggered a write without explicit consent')
  return ['guide multi-select, disclosure, dismissal and local example without uploads']
}
