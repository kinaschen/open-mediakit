import test from 'node:test'
import assert from 'node:assert/strict'
import { imageDownloadDimensions, encodeImageDownload, updateDownloadCrop } from '../image-download.mjs'
import { imageCompressionEstimate } from '../image-compression.mjs'

test('dimension limits preserve aspect ratio and do not enlarge inputs', () => {
  assert.deepEqual(imageDownloadDimensions(1200, 800, { mode: 'longest', longestEdge: 600 }), { width: 600, height: 400 })
  assert.deepEqual(imageDownloadDimensions(120, 80, { mode: 'longest', longestEdge: 600 }), { width: 120, height: 80 })
  assert.equal(imageCompressionEstimate({ width: 1200, height: 800, scale: 0.5 }).pixels, 240000)
})

test('actual encoding reports a limit that cannot be met', async () => {
  const result = await encodeImageDownload(async () => ({ size: 120, type: 'image/webp' }), { mime: 'image/webp', maxBytes: 100 })
  assert.equal(result.fits, false)
  await assert.rejects(encodeImageDownload(async () => ({ size: 10, type: 'image/png' }), { mime: 'image/webp' }), /格式/)
})

test('moving a crop stays within the image bounds', () => {
  assert.deepEqual(updateDownloadCrop({ x: 10, y: 10, width: 40, height: 20 }, 'move',
    { x: 0, y: 0 }, { x: 500, y: -50 }, { width: 100, height: 80 }), { x: 60, y: 0, width: 40, height: 20 })
})
