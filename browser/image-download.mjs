/** Dimensions and byte-limit policy shared by the download editor. */
export function imageDownloadDimensions(width, height, { mode = 'original', longestEdge, maxWidth, maxHeight } = {}) {
  if (![width, height].every(value => Number.isSafeInteger(value) && value > 0)) throw new Error('无法读取有效图片尺寸')
  const limit = (value, name) => {
    const number = Number(value)
    if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${name}应为正整数像素`)
    return number
  }
  let scale = 1
  if (mode === 'longest') scale = Math.min(1, limit(longestEdge, '最长边') / Math.max(width, height))
  else if (mode === 'bounds') {
    if (maxWidth === '' && maxHeight === '') throw new Error('请至少设置宽度或高度上限')
    if (maxWidth !== '') scale = Math.min(scale, limit(maxWidth, '宽度上限') / width)
    if (maxHeight !== '') scale = Math.min(scale, limit(maxHeight, '高度上限') / height)
  } else if (mode !== 'original') throw new Error('请选择有效的尺寸设置')
  return { width: Math.max(1, Math.floor(width * scale)), height: Math.max(1, Math.floor(height * scale)) }
}

export function imageDownloadByteLimit(value, unit = 'MB') {
  if (value === '' || value == null) return null
  const number = Number(value)
  if (!Number.isFinite(number) || number <= 0 || !['KB', 'MB'].includes(unit)) throw new Error('文件大小上限应大于 0')
  const bytes = Math.floor(number * (unit === 'MB' ? 1024 * 1024 : 1024))
  if (!Number.isSafeInteger(bytes) || bytes < 1) throw new Error('文件大小上限无效')
  return bytes
}

export function imageDownloadFilename(filename, mime) {
  const extension = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' }[mime]
  if (!extension) throw new Error('不支持的下载格式')
  const base = String(filename || '图片').replace(/[\\/:*?"<>|]/g, '').replace(/\.(?:png|jpe?g|webp|avif|gif|bmp|tiff?)$/i, '') || '图片'
  return `${base}-按需下载.${extension}`
}

/** Work in source-image pixels so pointer and keyboard edits share the same bounds. */
export function updateDownloadCrop(rect, operation, start, end, bounds) {
  const clamp = (value, min, max) => Math.min(max, Math.max(min, Math.round(value)))
  const dx = end.x - start.x
  const dy = end.y - start.y
  if (operation === 'new') {
    const x = clamp(Math.min(start.x, end.x), 0, bounds.width - 1)
    const y = clamp(Math.min(start.y, end.y), 0, bounds.height - 1)
    return { x, y, width: clamp(Math.abs(dx), 1, bounds.width - x), height: clamp(Math.abs(dy), 1, bounds.height - y) }
  }
  if (operation === 'move') return {
    ...rect,
    x: clamp(rect.x + dx, 0, bounds.width - rect.width),
    y: clamp(rect.y + dy, 0, bounds.height - rect.height),
  }
  let left = rect.x
  let top = rect.y
  let right = left + rect.width
  let bottom = top + rect.height
  if (operation.includes('w')) left = clamp(left + dx, 0, right - 1)
  if (operation.includes('e')) right = clamp(right + dx, left + 1, bounds.width)
  if (operation.includes('n')) top = clamp(top + dy, 0, bottom - 1)
  if (operation.includes('s')) bottom = clamp(bottom + dy, top + 1, bounds.height)
  return { x: left, y: top, width: right - left, height: bottom - top }
}

/** Encode actual files; never present an estimate as a guaranteed size. */
export async function encodeImageDownload(encode, { mime, maxBytes = null, cancelled = () => false }) {
  const run = async quality => {
    if (cancelled()) throw new Error('已取消处理')
    const blob = await encode(mime, quality)
    if (cancelled()) throw new Error('已取消处理')
    if (!blob || blob.size < 1) throw new Error('图片编码失败，请调整尺寸后重试')
    if (blob.type !== mime) throw new Error('当前浏览器不支持此输出格式，请选择 PNG 或 JPG')
    return blob
  }
  let blob = await run(0.92)
  if (!maxBytes || blob.size <= maxBytes || mime === 'image/png') return { blob, fits: !maxBytes || blob.size <= maxBytes }
  const smallest = await run(0.35)
  if (smallest.size > maxBytes) return { blob: smallest, fits: false }
  blob = smallest
  let low = 0.35
  let high = 0.92
  for (let index = 0; index < 7; index++) {
    const quality = (low + high) / 2
    const candidate = await run(quality)
    if (candidate.size <= maxBytes) { low = quality; blob = candidate }
    else high = quality
  }
  return { blob, fits: blob.size <= maxBytes }
}

export function drawDownloadImage(image, { crop, width, height, white = false }) {
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d', { alpha: !white })
  if (!ctx) throw new Error('当前浏览器无法处理图片')
  if (white) { ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, width, height) }
  ctx.imageSmoothingEnabled = true
  ctx.imageSmoothingQuality = 'high'
  ctx.drawImage(image, crop.x, crop.y, crop.width, crop.height, 0, 0, width, height)
  return canvas
}
