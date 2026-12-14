import test from 'node:test'
import assert from 'node:assert/strict'
import { comparisonSource } from '../../src/open_mediakit/web/preview.js'
import { preparationState } from '../../src/open_mediakit/web/setup.js'

test('comparison selects target video rather than face image and excludes multi-clip alignment', () => {
  const sources = [{ id: 'face', media_type: 'image/jpeg' }, { id: 'video', media_type: 'video/mp4' }]
  assert.equal(comparisonSource({ tool: 'video.upscale', sources }, { media_type: 'video/mp4' }).id, 'video')
  assert.equal(comparisonSource({ tool: 'video.merge', sources }, { media_type: 'video/mp4' }), null)
  assert.equal(comparisonSource({ tool: 'image.edit', sources }, { media_type: 'image/png' }).id, 'face')
})

test('prepared, verified, cancelled and cancelling are shown honestly', () => {
  assert.match(preparationState({ available: true, readiness: { state: 'prepared' } }).title, /已准备/)
  assert.match(preparationState({ available: true, readiness: { state: 'verified' } }).title, /自检通过/)
  assert.equal(preparationState({ available: true, readiness: { state: 'failed', message: 'broken' } }).kind, 'failed')
  assert.match(preparationState({}, { status: 'cancelling' }).title, /正在取消/)
  assert.equal(preparationState({}, { status: 'cancelled' }).action, '继续准备')
})
