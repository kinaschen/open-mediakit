import test from 'node:test'
import assert from 'node:assert/strict'
import {
  containedMediaRect, normalizedPoint, regionFromPoints, settleRegion,
  clampTrimStart, clampTrimEnd, moveTrim, previewLayout, cropPixels, reorderList,
  ratioCrop, cropHandle, resizeCrop, integerCrop, lassoArea, lassoBounds,
} from '../../src/open_mediakit/web/gestures.js'
import { imageCompressionEstimate as browserEstimate } from '../../browser/image-compression.mjs'
import { imageCompressionEstimate as pageEstimate } from '../../src/open_mediakit/web/estimate.js'

test('object-contain math ignores letterbox bars', () => {
  assert.deepEqual(containedMediaRect({ left: 10, top: 20, width: 200, height: 100 }, 400, 100), {
    left: 10, top: 45, width: 200, height: 50,
  })
  assert.deepEqual(containedMediaRect({ left: 10, top: 20, width: 200, height: 100 }, 100, 400), {
    left: 97.5, top: 20, width: 25, height: 100,
  })
  assert.deepEqual(containedMediaRect({ left: 1, top: 2, width: 30, height: 40 }, 0, 10), {
    left: 1, top: 2, width: 30, height: 40,
  })
})

test('a drag becomes a normalized region and a click keeps the previous one', () => {
  assert.deepEqual(regionFromPoints({ x: -0.2, y: 1.2 }, { x: 0.5, y: 0.25 }), [0.25, 1, 0, 0.5])
  assert.deepEqual(normalizedPoint(25, 40, { left: 10, top: 20, width: 100, height: 50 }), { x: 0.15, y: 0.4 })
  const previous = [0.68, 0.8, 0.04, 0.96]
  assert.deepEqual(settleRegion(previous, { x: 0.2, y: 0.2 }, { x: 0.2, y: 0.2001 }), previous)
  assert.equal(settleRegion(null, { x: 0.2, y: 0.2 }, { x: 0.2, y: 0.2 }), null)
  assert.deepEqual(settleRegion(previous, { x: 0.1, y: 0.2 }, { x: 0.4, y: 0.5 }), [0.2, 0.5, 0.1, 0.4])
})

test('trim handles keep at least 0.1s and a move stays inside the video', () => {
  assert.equal(clampTrimStart(9, 9.05, 10), 8.95)
  assert.equal(clampTrimEnd(0, 0.05, 10), 0.1)
  assert.equal(clampTrimStart(0, 10, 10), 0)
  assert.deepEqual(moveTrim(0, 1.5, 0.2, 10), { start: 0.2, end: 1.7 })
  assert.deepEqual(moveTrim(1, 2, 100, 10), { start: 9, end: 10 })
  assert.deepEqual(moveTrim(1, 2, -5, 10), { start: 0, end: 1 })
})

test('crop pixels are integers on the rotated image and stay inside it', () => {
  assert.deepEqual(previewLayout(4000, 2000, 90), {
    angle: 90, fullWidth: 2000, fullHeight: 4000, width: 800, height: 1600, scale: 0.4,
  })
  assert.equal(previewLayout(30, 40, -90).angle, 270)
  assert.deepEqual(previewLayout(30, 40, -90).fullWidth, 40)
  assert.deepEqual(cropPixels([0.25, 0.75, 0.25, 0.75], 100, 80), [25, 20, 50, 40])
  assert.deepEqual(cropPixels([0, 1, 0, 1], 10, 10), [0, 0, 10, 10])
  assert.equal(cropPixels([0.4, 0.4, 0.2, 0.3], 100, 80), null)
})

test('ratio presets fit inside the transformed image', () => {
  assert.equal(ratioCrop('original', 200, 100), null)
  assert.deepEqual(ratioCrop('1:1', 200, 100), { x: 50, y: 0, width: 100, height: 100 })
  assert.deepEqual(ratioCrop('4:3', 1600, 900), { x: 200, y: 0, width: 1200, height: 900 })
  assert.deepEqual(ratioCrop('16:9', 1920, 1080), { x: 0, y: 0, width: 1920, height: 1080 })
  assert.deepEqual(ratioCrop('free', 100, 100), { x: 10, y: 10, width: 80, height: 80 })
  assert.deepEqual(integerCrop({ x: 1.2, y: 3.8, width: 10.4, height: 8.2 }, 20, 20), [1, 4, 10, 8])
  assert.equal(integerCrop({ x: 0, y: 0, width: 0, height: 4 }, 20, 20), null)
})

test('crop handles move and resize without leaving the picture', () => {
  const rect = { x: 10, y: 20, width: 100, height: 80 }
  assert.equal(cropHandle({ x: 10, y: 20 }, rect, 12), 'nw')
  assert.equal(cropHandle({ x: 60, y: 60 }, rect, 12), 'move')
  assert.equal(cropHandle({ x: 200, y: 200 }, rect, 12), 'new')
  assert.deepEqual(resizeCrop(rect, 'move', 1000, -40, 200, 200, 8), { x: 100, y: 0, width: 100, height: 80 })
  assert.deepEqual(resizeCrop(rect, 'e', 30, 0, 200, 200, 8), { x: 10, y: 20, width: 130, height: 80 })
  assert.deepEqual(resizeCrop(rect, 'new', 5, 5, 200, 200, 8), rect)
})

test('lasso area rejects a tiny stroke and bounds use the outer pixels', () => {
  assert.equal(lassoArea([[0, 0], [4, 0]]), 0)
  assert.equal(lassoArea([[0, 0], [4, 0], [0, 4]]), 16)
  assert.deepEqual(lassoBounds([[1.2, 2.2], [5.1, 2.4], [3.3, 8.8]]), { x: 1, y: 2, width: 5, height: 7 })
})

test('page compression estimate matches the browser module', () => {
  const samples = [
    { width: 1536, height: 2752, sizeBytes: 5.28 * 1024 * 1024, mode: 'scale', scale: 0.5 },
    { width: 1536, height: 2752, sizeBytes: 1000, mode: 'longest_edge', longestEdge: 1024 },
    { width: 0, height: 10, sizeBytes: 100, mode: 'scale', scale: 0.5 },
  ]
  for (const sample of samples) assert.deepEqual(pageEstimate(sample), browserEstimate(sample))
  const half = pageEstimate(samples[0])
  assert.deepEqual([half.width, half.height, half.areaPercent], [768, 1376, 25])
})

test('reordering moves one clip to the dropped index', () => {
  assert.deepEqual(reorderList(['a', 'b', 'c'], 0, 2), ['b', 'c', 'a'])
  assert.deepEqual(reorderList(['a', 'b', 'c'], 2, 0), ['c', 'a', 'b'])
  assert.deepEqual(reorderList(['a', 'b'], 1, 1), ['a', 'b'])
  assert.deepEqual(reorderList(['a'], 0, 3), ['a'])
})
