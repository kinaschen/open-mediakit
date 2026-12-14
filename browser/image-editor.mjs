/** Local Canvas transforms. The caller supplies an ImageBitmap or decoded image. */
export function editImage(image, {
  rotation = 0, flipHorizontal = false, flipVertical = false,
  brightness = 0, contrast = 0, saturation = 0, crop = null, lasso = null,
} = {}) {
  const width = image.naturalWidth || image.width
  const height = image.naturalHeight || image.height
  if (!(width > 0 && height > 0)) throw new Error('图片尺寸无效')
  if (!Number.isFinite(rotation) || rotation % 90 !== 0) throw new Error('旋转角度须为 90 的整数倍')
  for (const value of [brightness, contrast, saturation]) {
    if (!Number.isFinite(value) || value < -100 || value > 100) throw new Error('调整值须在 -100 到 100 之间')
  }
  if (crop && lasso) throw new Error('请选择矩形裁剪或套索其中一种')
  const angle = ((rotation % 360) + 360) % 360
  const quarter = angle === 90 || angle === 270
  const rawWidth = quarter ? height : width
  const rawHeight = quarter ? width : height
  const scale = Math.min(1, 4096 / Math.max(rawWidth, rawHeight), Math.sqrt(24000000 / (rawWidth * rawHeight)))
  const base = document.createElement('canvas')
  base.width = Math.max(1, Math.round(rawWidth * scale))
  base.height = Math.max(1, Math.round(rawHeight * scale))
  const context = base.getContext('2d')
  if (!context) throw new Error('Canvas 不可用')
  context.imageSmoothingEnabled = true
  context.imageSmoothingQuality = 'high'
  context.translate(base.width / 2, base.height / 2)
  context.rotate(angle * Math.PI / 180)
  context.scale((flipHorizontal ? -1 : 1) * scale, (flipVertical ? -1 : 1) * scale)
  context.filter = `brightness(${100 + brightness}%) contrast(${100 + contrast}%) saturate(${100 + saturation}%)`
  context.drawImage(image, -width / 2, -height / 2, width, height)
  if (!crop && !lasso) return base
  let bounds = crop
  if (lasso) {
    if (!Array.isArray(lasso) || lasso.length < 3 || !lasso.every(p => Number.isFinite(p.x) && Number.isFinite(p.y))) {
      throw new Error('套索至少需要三个有效坐标点')
    }
    const left = Math.floor(Math.min(...lasso.map(p => p.x)))
    const top = Math.floor(Math.min(...lasso.map(p => p.y)))
    bounds = { x: left, y: top, width: Math.ceil(Math.max(...lasso.map(p => p.x))) - left,
      height: Math.ceil(Math.max(...lasso.map(p => p.y))) - top }
  }
  const { x, y, width: w, height: h } = bounds
  if (![x, y, w, h].every(Number.isFinite) || x < 0 || y < 0 || w < 1 || h < 1 ||
      x + w > base.width || y + h > base.height) throw new Error('裁剪坐标超出变换后的画布')
  const result = document.createElement('canvas')
  result.width = Math.max(1, Math.round(w))
  result.height = Math.max(1, Math.round(h))
  const output = result.getContext('2d')
  if (!output) throw new Error('Canvas 不可用')
  if (lasso) {
    output.beginPath()
    output.moveTo(lasso[0].x - x, lasso[0].y - y)
    for (const point of lasso.slice(1)) output.lineTo(point.x - x, point.y - y)
    output.closePath()
    output.clip()
    output.drawImage(base, -x, -y)
  } else output.drawImage(base, x, y, w, h, 0, 0, result.width, result.height)
  return result
}
