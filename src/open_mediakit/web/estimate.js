/** Pixel-ratio size estimate. Keep the results aligned with browser/image-compression.mjs. */

export const IMAGE_COMPRESSION_SCALES = [0.8, 0.5, 0.3, 0.1]

export function imageCompressionEstimate({ width, height, sizeBytes, mode = 'scale', scale = 0.5, longestEdge = 2048 }) {
  width = Number(width)
  height = Number(height)
  if (!(width > 0 && height > 0)) return null
  let ratio = Number(scale)
  if (mode === 'longest_edge') {
    const edge = Number(longestEdge)
    if (!Number.isInteger(edge) || edge < 1) return null
    ratio = Math.min(1, edge / Math.max(width, height))
  } else if (mode !== 'scale') return null
  if (!Number.isFinite(ratio) || ratio <= 0 || ratio > 1) return null
  const outputWidth = Math.max(1, Math.round(width * ratio))
  const outputHeight = Math.max(1, Math.round(height * ratio))
  const areaRatio = outputWidth * outputHeight / (width * height)
  return {
    width: outputWidth, height: outputHeight, scale: ratio,
    pixels: outputWidth * outputHeight,
    estimatedBytes: Number(sizeBytes) > 0 ? Math.round(Number(sizeBytes) * areaRatio) : null,
    areaPercent: Math.round(areaRatio * 100),
  }
}

export function imageFileSizeText(bytes) {
  if (!(Number(bytes) > 0)) return '—'
  return Number(bytes) >= 1024 * 1024
    ? `${(Number(bytes) / 1024 / 1024).toFixed(2)} MB`
    : `${Math.max(0.1, Number(bytes) / 1024).toFixed(1)} KB`
}
