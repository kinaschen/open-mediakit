/** Geometry for on-media controls. Fractions use the real picture, not letterbox bars. */

export function containedMediaRect(elementRect, mediaWidth, mediaHeight) {
  const left = Number(elementRect?.left) || 0
  const top = Number(elementRect?.top) || 0
  const width = Number(elementRect?.width) || 0
  const height = Number(elementRect?.height) || 0
  const intrinsicWidth = Number(mediaWidth) || 0
  const intrinsicHeight = Number(mediaHeight) || 0
  if (width <= 0 || height <= 0 || intrinsicWidth <= 0 || intrinsicHeight <= 0) {
    return { left, top, width, height }
  }
  const elementRatio = width / height
  const mediaRatio = intrinsicWidth / intrinsicHeight
  if (mediaRatio > elementRatio) {
    const renderedHeight = width / mediaRatio
    return { left, top: top + (height - renderedHeight) / 2, width, height: renderedHeight }
  }
  const renderedWidth = height * mediaRatio
  return { left: left + (width - renderedWidth) / 2, top, width: renderedWidth, height }
}

function clamp01(value) {
  return Math.min(1, Math.max(0, Number(value) || 0))
}

function roundTo(value, places) {
  const factor = 10 ** places
  return Math.round((Number(value) || 0) * factor) / factor
}

export function normalizedPoint(clientX, clientY, rect) {
  const width = Number(rect?.width) || 0
  const height = Number(rect?.height) || 0
  if (width <= 0 || height <= 0) return { x: 0, y: 0 }
  return {
    x: clamp01((Number(clientX) - (Number(rect.left) || 0)) / width),
    y: clamp01((Number(clientY) - (Number(rect.top) || 0)) / height),
  }
}

/** [top, bottom, left, right], each clamped to 0–1. */
export function regionFromPoints(start, end) {
  const left = Math.min(start.x, end.x)
  const right = Math.max(start.x, end.x)
  const top = Math.min(start.y, end.y)
  const bottom = Math.max(start.y, end.y)
  return [top, bottom, left, right].map(value => roundTo(clamp01(value), 4))
}

/** Keep the previous region when the drag is only a click. `previous` may be null. */
export function settleRegion(previous, start, end, minFraction = 0.004) {
  const next = regionFromPoints(start, end)
  if (next[1] - next[0] < minFraction || next[3] - next[2] < minFraction) return previous ?? null
  return next
}

export function clampTrimStart(start, end, duration) {
  const length = Math.max(0, Number(duration) || 0)
  const limit = Math.max(0, (Number(end) || 0) - 0.1)
  return roundTo(Math.min(Math.max(0, Number(start) || 0), Math.min(limit, length)), 3)
}

export function clampTrimEnd(start, end, duration) {
  const length = Math.max(0, Number(duration) || 0)
  const limit = Math.min(length, (Number(start) || 0) + 0.1)
  return roundTo(Math.max(limit, Math.min(length, Number(end) || 0)), 3)
}

export function moveTrim(start, end, deltaSeconds, duration) {
  const length = Math.max(0, Number(duration) || 0)
  const clip = Math.max(0, (Number(end) || 0) - (Number(start) || 0))
  const next = Math.min(Math.max(0, (Number(start) || 0) + (Number(deltaSeconds) || 0)), Math.max(0, length - clip))
  return { start: roundTo(next, 3), end: roundTo(next + clip, 3) }
}

/** Bitmap size for a rotated preview. Crop pixels use fullWidth/fullHeight, before the preview scale. */
export function previewLayout(width, height, rotation) {
  const angle = ((Number(rotation) % 360) + 360) % 360
  const swap = angle === 90 || angle === 270
  const fullWidth = swap ? Number(height) || 0 : Number(width) || 0
  const fullHeight = swap ? Number(width) || 0 : Number(height) || 0
  const longest = Math.max(fullWidth, fullHeight)
  const scale = longest > 0 ? Math.min(1, 1600 / longest) : 1
  return {
    angle,
    fullWidth,
    fullHeight,
    width: Math.max(1, Math.round(fullWidth * scale)),
    height: Math.max(1, Math.round(fullHeight * scale)),
    scale,
  }
}

/** Integer [x, y, width, height] on the transformed image. Null when the region has no area. */
export function cropPixels(region, width, height) {
  if (!Array.isArray(region) || region.length !== 4) return null
  const [top, bottom, left, right] = region.map(Number)
  const pixelWidth = Math.round(Number(width) || 0)
  const pixelHeight = Math.round(Number(height) || 0)
  if (!(top < bottom && left < right) || pixelWidth < 1 || pixelHeight < 1) return null
  let x = Math.round(left * pixelWidth)
  let y = Math.round(top * pixelHeight)
  let cropWidth = Math.round((right - left) * pixelWidth)
  let cropHeight = Math.round((bottom - top) * pixelHeight)
  if (cropWidth < 1 || cropHeight < 1) return null
  x = Math.max(0, Math.min(x, pixelWidth - 1))
  y = Math.max(0, Math.min(y, pixelHeight - 1))
  cropWidth = Math.min(cropWidth, pixelWidth - x)
  cropHeight = Math.min(cropHeight, pixelHeight - y)
  if (cropWidth < 1 || cropHeight < 1 || x + cropWidth > pixelWidth || y + cropHeight > pixelHeight) return null
  return [x, y, cropWidth, cropHeight]
}

export const CROP_RATIOS = [
  ['original', '原比例'],
  ['free', '自由裁剪'],
  ['1:1', '1:1 方形'],
  ['4:3', '4:3 横图'],
  ['3:4', '3:4 竖图'],
  ['16:9', '16:9 横版'],
  ['9:16', '9:16 竖版'],
]

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}

/** Centered crop in full-image pixels. `original` and unknown ratios return null. */
export function ratioCrop(ratio, width, height) {
  const boundsW = Math.round(Number(width) || 0)
  const boundsH = Math.round(Number(height) || 0)
  if (boundsW < 1 || boundsH < 1 || !ratio || ratio === 'original') return null
  let cropW = ratio === 'free' ? boundsW * 0.8 : boundsW
  let cropH = ratio === 'free' ? boundsH * 0.8 : boundsH
  if (ratio !== 'free') {
    const parts = String(ratio).split(':').map(Number)
    if (parts.length !== 2 || !(parts[0] > 0) || !(parts[1] > 0)) return null
    if (cropW / cropH > parts[0] / parts[1]) cropW = cropH * parts[0] / parts[1]
    else cropH = cropW * parts[1] / parts[0]
  }
  cropW = Math.max(1, Math.min(boundsW, Math.round(cropW)))
  cropH = Math.max(1, Math.min(boundsH, Math.round(cropH)))
  return {
    x: Math.round((boundsW - cropW) / 2),
    y: Math.round((boundsH - cropH) / 2),
    width: cropW,
    height: cropH,
  }
}

/** `nw`/`n`/`move`/`new` in the same pixel space as `rect`. */
export function cropHandle(point, rect, radius) {
  if (!rect || !point) return 'new'
  const { x, y, width, height } = rect
  const reach = Number(radius) || 0
  const near = (a, b) => Math.abs(a - b) <= reach
  const horizontal = near(point.x, x) ? 'w' : near(point.x, x + width) ? 'e' : ''
  const vertical = near(point.y, y) ? 'n' : near(point.y, y + height) ? 's' : ''
  if (horizontal && point.y >= y - reach && point.y <= y + height + reach) return `${vertical}${horizontal}`
  if (vertical && point.x >= x - reach && point.x <= x + width + reach) return vertical
  if (point.x >= x && point.x <= x + width && point.y >= y && point.y <= y + height) return 'move'
  return 'new'
}

/** Resize or move a crop. `type` is a handle from `cropHandle`, not `new`. */
export function resizeCrop(rect, type, dx, dy, boundsWidth, boundsHeight, minSize = 8) {
  const width = Number(boundsWidth) || 0
  const height = Number(boundsHeight) || 0
  const minimum = Math.max(1, Number(minSize) || 1)
  if (type === 'new') return { x: rect?.x || 0, y: rect?.y || 0, width: rect?.width || 0, height: rect?.height || 0 }
  if (!rect || type === 'move') {
    const cropW = rect?.width || 0
    const cropH = rect?.height || 0
    return {
      x: clamp((rect?.x || 0) + (Number(dx) || 0), 0, Math.max(0, width - cropW)),
      y: clamp((rect?.y || 0) + (Number(dy) || 0), 0, Math.max(0, height - cropH)),
      width: cropW,
      height: cropH,
    }
  }
  let left = rect.x
  let top = rect.y
  let right = rect.x + rect.width
  let bottom = rect.y + rect.height
  if (String(type).includes('w')) left = clamp(rect.x + (Number(dx) || 0), 0, right - minimum)
  if (String(type).includes('e')) right = clamp(rect.x + rect.width + (Number(dx) || 0), left + minimum, width)
  if (String(type).includes('n')) top = clamp(rect.y + (Number(dy) || 0), 0, bottom - minimum)
  if (String(type).includes('s')) bottom = clamp(rect.y + rect.height + (Number(dy) || 0), top + minimum, height)
  return { x: left, y: top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }
}

/** Integer `[x, y, width, height]` inside the image, or null when it has no area. */
export function integerCrop(rect, width, height) {
  const boundsW = Math.round(Number(width) || 0)
  const boundsH = Math.round(Number(height) || 0)
  if (!rect || boundsW < 1 || boundsH < 1) return null
  let x = Math.round(Number(rect.x) || 0)
  let y = Math.round(Number(rect.y) || 0)
  let cropW = Math.round(Number(rect.width) || 0)
  let cropH = Math.round(Number(rect.height) || 0)
  if (cropW < 1 || cropH < 1) return null
  x = Math.max(0, Math.min(x, boundsW - 1))
  y = Math.max(0, Math.min(y, boundsH - 1))
  cropW = Math.max(1, Math.min(cropW, boundsW - x))
  cropH = Math.max(1, Math.min(cropH, boundsH - y))
  if (x + cropW > boundsW || y + cropH > boundsH) return null
  return [x, y, cropW, cropH]
}

/** Absolute shoelace area doubled, matching a minimum of 16 for a tiny stroke. */
export function lassoArea(points) {
  if (!Array.isArray(points) || points.length < 3) return 0
  let twice = 0
  for (let index = 0; index < points.length; index += 1) {
    const next = points[(index + 1) % points.length]
    twice += points[index][0] * next[1] - next[0] * points[index][1]
  }
  return Math.abs(twice)
}

export function lassoBounds(points) {
  if (!Array.isArray(points) || points.length < 3) return null
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const point of points) {
    minX = Math.min(minX, point[0])
    minY = Math.min(minY, point[1])
    maxX = Math.max(maxX, point[0])
    maxY = Math.max(maxY, point[1])
  }
  const x = Math.floor(minX)
  const y = Math.floor(minY)
  return { x, y, width: Math.ceil(maxX) - x, height: Math.ceil(maxY) - y }
}

/** Move the item at `fromIndex` so it lands at `toIndex`. */
export function reorderList(items, fromIndex, toIndex) {
  const next = Array.isArray(items) ? items.slice() : []
  if (!Number.isInteger(fromIndex) || !Number.isInteger(toIndex)) return next
  if (fromIndex < 0 || toIndex < 0 || fromIndex >= next.length || toIndex >= next.length) return next
  if (fromIndex === toIndex) return next
  const [item] = next.splice(fromIndex, 1)
  next.splice(toIndex, 0, item)
  return next
}
