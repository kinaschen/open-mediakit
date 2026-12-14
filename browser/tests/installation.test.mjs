import test from 'node:test'
import assert from 'node:assert/strict'
import { installationSteps } from '../../src/open_mediakit/web/environment.js'

test('getting started keeps basic tools independent of optional Torch', () => {
  const steps = installationSteps({ ffmpeg: '/ffmpeg', ffprobe: '/ffprobe', torch: { installed: false }, tools: [{ basic: true, available: true }] })
  assert.match(steps[0].detail, /1 项基础工具可用/)
  assert.match(steps[1].detail, /基础工具无需 PyTorch/)
  assert.match(steps[1].detail, /不会默认下载全部模型/)
  assert.match(steps[2].detail, /可选自检/)
})

test('getting started reports a reusable existing Torch rather than asking for reinstall', () => {
  const steps = installationSteps({ torch: { installed: true, version: '2.13.0+cu132' } })
  assert.match(steps[0].detail, /FFmpeg/)
  assert.match(steps[1].detail, /2.13.0\+cu132/)
  assert.match(steps[1].detail, /复用/)
})
