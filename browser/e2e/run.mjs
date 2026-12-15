import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'

const { chromium } = await import('playwright').catch(() => { throw new Error('Install the optional test runner first: npm install --no-save --package-lock=false playwright') })
const fixtures = await mkdtemp(join(tmpdir(), 'open-mediakit-e2e-'))
const ffmpeg = process.env.FFMPEG_BIN || 'ffmpeg'
execFileSync(ffmpeg, ['-v', 'error', '-f', 'lavfi', '-i', 'color=c=steelblue:s=640x360', '-frames:v', '1', '-threads', '1', join(fixtures, 'image.png')])
execFileSync(ffmpeg, ['-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=10', '-t', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-threads', '1', join(fixtures, 'video.mp4')])
const check = eval(`(${await readFile(new URL('./workspace.check.js', import.meta.url), 'utf8')})`)
const browser = await chromium.launch()
try {
  const guide = eval(`(${await readFile(new URL('./guide.check.js', import.meta.url), 'utf8')})`)
  const sample = await browser.newPage()
  try {
    const checks = await guide(sample, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000' })
    for (const result of checks) console.log(`PASS ${result}`)
  } finally { await sample.close() }
  const context = await browser.newContext({ acceptDownloads: true })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const results = await check(page, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000', fixtureDir: fixtures })
  const checkPreparation = eval(`(${await readFile(new URL('./preparation.check.js', import.meta.url), 'utf8')})`)
  results.push(...await checkPreparation(page, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000', fixtureDir: fixtures }))
  const checkSettings = eval(`(${await readFile(new URL('./settings.check.js', import.meta.url), 'utf8')})`)
  results.push(...await checkSettings(page, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000' }))
  const checkProduct = eval(`(${await readFile(new URL('./product.check.js', import.meta.url), 'utf8')})`)
  results.push(...await checkProduct(page, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000' }))
  const checkInstallation = eval(`(${await readFile(new URL('./installation.check.js', import.meta.url), 'utf8')})`)
  results.push(...await checkInstallation(page, { baseURL: process.env.OPEN_MEDIAKIT_E2E_URL || 'http://127.0.0.1:8000' }))
  if (errors.length) throw new Error(errors.join('\n'))
  for (const result of results) console.log(`PASS ${result}`)
} finally { await browser.close(); await rm(fixtures, { recursive: true, force: true }) }
