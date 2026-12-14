import test from 'node:test'
import assert from 'node:assert/strict'
import { preparationState, preparationModel, preparationError, preparationTransferText } from '../../src/open_mediakit/web/setup.js'

test('preparation distinguishes automatic, manual and partial completion', () => {
  const automatic = [{ kind: 'package', label: '安装 PyTorch' }]
  const manual = [{ kind: 'manual', label: '导入权重' }]
  assert.equal(preparationState({ setup: { automatic, manual } }).kind, 'pending')
  const tool = { setup: { automatic: [], manual } }
  assert.equal(preparationState(tool).kind, 'manual')
  assert.equal(preparationState(tool, { status: 'succeeded', ready: false }).kind, 'manual')
  assert.equal(preparationState({ available: true }, { status: 'failed' }).kind, 'ready')
  assert.equal(preparationState({ setup: { automatic, manual: [] } }, { status: 'succeeded', ready: true }).kind, 'check')
})

test('active preparations describe actual steps and remain observable during disconnection', () => {
  const job = { status: 'running', steps: [
    { status: 'succeeded', label: '安装 PyTorch' },
    { status: 'waiting', label: '安装 FunASR' },
  ] }
  const summary = preparationState({ available: true }, job)
  assert.equal(summary.kind, 'running')
  assert.match(summary.detail, /1 \/ 2/)
  assert.match(summary.detail, /等待/)
  assert.match(preparationState({}, { ...job, connection_error: 'offline' }).detail, /重新获取进度/)
})

test('file sizes come from catalog artifacts rather than guessed package sizes', () => {
  const models = [{ id: 'lama', artifacts: [{ file: 'big-lama.pt', size_bytes: 205803670 }] }]
  assert.equal(preparationModel({ model: 'big-lama.pt' }, models).artifact.size_bytes, 205803670)
  assert.equal(preparationModel({ requirement: 'model: big-lama.pt' }, models).model.id, 'lama')
  assert.equal(preparationModel({ kind: 'package', component: 'torch' }, models).artifact, undefined)
})

test('failure guidance separates network, permissions, space and corrupt downloads', () => {
  assert.match(preparationError('URLError: DNS failed'), /网络/)
  assert.match(preparationError('Permission denied: /models'), /权限/)
  assert.match(preparationError('No space left on device'), /磁盘空间/)
  assert.match(preparationError('模型校验失败'), /完整性校验/)
})

test('multi-file downloads distinguish the next weight from a restarted download', () => {
  const first = preparationTransferText({ file: 'first.th', file_index: 1, file_count: 4, received: 80, total: 80 })
  const second = preparationTransferText({ file: 'second.th', file_index: 2, file_count: 4, received: 1, total: 80 })
  assert.match(first, /第 1 \/ 4 个文件.*first.th/)
  assert.match(second, /第 2 \/ 4 个文件.*second.th/)
  assert.equal(preparationState({}, { status: 'running', transfer: {} }).title, '正在下载模型')
  assert.equal(preparationState({}, { status: 'running', purpose: 'check', transfer: {} }).title, '正在运行本地自检')
})
