import test from 'node:test'
import assert from 'node:assert/strict'
import { DraftStore } from '../../src/open_mediakit/web/drafts.js'
import { taskMessage } from '../../src/open_mediakit/web/tasks.js'

test('drafts retain separate files and raw editing values for each tool', async () => {
  const drafts = new DraftStore()
  const image = new File(['fixture'], 'image.png', { type: 'image/png' })
  const files = { image: [image] }
  const values = { scale: '0.25', crop: '[10,20,30,40]', flip_horizontal: true }
  await drafts.save('image.edit', { files, values })
  values.scale = '0.5'
  files.image = []
  await drafts.save('video.trim', { files: {}, values: { start: '1.2', end: '4.5' } })
  assert.equal(drafts.get('image.edit').files.image[0], image)
  assert.equal(drafts.get('image.edit').values.scale, '0.25')
  assert.equal(drafts.get('image.edit').values.crop, '[10,20,30,40]')
  assert.equal(drafts.get('video.trim').values.end, '4.5')
  await drafts.clear()
  assert.equal(drafts.get('image.edit'), null)
})

test('unavailable persistent storage leaves working drafts usable and reports once', async () => {
  let warnings = 0
  const drafts = await new DraftStore(() => { warnings++ }).open()
  await drafts.save('image.compress', { files: {}, values: { scale: '0.4' } })
  drafts.warn()
  assert.equal(warnings, 1)
  assert.equal(drafts.get('image.compress').values.scale, '0.4')
})

test('task descriptions expose actual counts and leave unknown progress unquantified', () => {
  assert.equal(taskMessage({ status: 'queued', queue_position: 3 }), '排队第 3 位')
  assert.match(taskMessage({ status: 'running', elapsed_seconds: 10, progress: { message: '处理视频帧', completed: 20, total: 100, unit: '帧' } }), /20 \/ 100 帧/)
  assert.doesNotMatch(taskMessage({ status: 'running', progress: { message: '加载模型' } }), /%|\/|undefined/)
})
