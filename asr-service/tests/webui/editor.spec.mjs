import { readFileSync } from 'node:fs'
import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })
const wav = readFileSync(new URL('../../app/web/assets/example/review.wav', import.meta.url))

test('上传按请求体字节、实测时间和回执推进，排队与解析不复用上传比例', async ({ page, fixture }) => {
  await page.addInitScript(() => {
    sessionStorage.asr_api_key = 'sample-only'
    let clock = 0
    performance.now = () => clock
    window.XMLHttpRequest = class extends EventTarget {
      upload = new EventTarget()
      headers = {}
      open(method, path) { this.path = path }
      setRequestHeader(key, value) { this.headers[key] = value }
      send(body) {
        window.sent = [this.path, this.headers.Authorization, body.get('file').name]
        window.advance = (type, loaded, total, ms) => {
          clock = ms
          this.upload.dispatchEvent(new ProgressEvent(type, { loaded, total, lengthComputable: !!total }))
        }
        window.accept = () => {
          this.status = 200
          this.responseText = '{"task_id":"measured"}'
          this.dispatchEvent(new Event('load'))
        }
      }
    }
  })
  let status = 'pending'
  fixture.respond = path => {
    if (path === '/v2/tasks/measured') return { json: { task_id: 'measured', status, progress: status === 'pending' ? 0 : 0.376 } }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  const upload = page.getByRole('progressbar', { name: '上传进度' })
  const process = page.getByRole('progressbar', { name: '解析进度' })
  await expect(upload).toBeVisible()
  expect(await page.evaluate(() => window.sent)).toEqual(['/v2/asr', 'Bearer sample-only', audio.name])
  await page.evaluate(() => window.advance('progress', 256, 0, 150))
  await expect(upload).not.toHaveAttribute('value', /.+/)
  await page.evaluate(() => window.advance('progress', 1048576, 4194304, 500))
  await expect(upload).toHaveJSProperty('position', 0.25)
  await expect(page.locator('.transfer-speed')).toHaveText('2.00 MB/s')
  await expect(page.locator('.transfer-panel')).toContainText('1.00 MB / 4.00 MB')
  expect((await upload.boundingBox()).width).toBeGreaterThan(620)
  await page.evaluate(() => window.advance('progress', 1310720, 4194304, 1000))
  await expect(page.locator('.transfer-speed')).toHaveText('512.0 KB/s')
  await expect(page.locator('.rate-bars i')).toHaveCount(2)
  await page.evaluate(() => window.advance('load', 4194304, 4194304, 2000))
  await expect(page.locator('.transfer-speed')).toHaveText('2.00 MB/s')
  await expect(page.locator('.transfer-panel')).toContainText('等待服务确认')
  expect(fixture.calls).not.toContain('/v2/tasks/measured')
  await page.evaluate(() => window.accept())
  await expect(page.locator('.transfer-panel')).toContainText('排队中')
  await expect(process).not.toHaveAttribute('value', /.+/)
  status = 'processing'
  await expect(process).toHaveJSProperty('position', 0.376)
  await expect(page.locator('.transfer-panel')).toContainText('37.6%')
  await expect(upload).toHaveJSProperty('position', 1)
})

test('恢复历史只展示服务已知进度，缺失值与零不同', async ({ page, fixture }) => {
  await page.addInitScript(() => sessionStorage.asr_recent = '["old"]')
  let progress
  fixture.respond = path => {
    if (path === '/v2/tasks/old') return { json: { task_id: 'old', status: 'processing', progress } }
  }
  await page.goto(url)
  await page.locator('.recent button').click()
  const bar = page.getByRole('progressbar', { name: '解析进度' })
  await expect(bar).toBeVisible()
  await expect(bar).toHaveJSProperty('position', -1)
  await expect(page.locator('.transfer-speed')).toHaveCount(0)
  progress = 0
  await expect(bar).toHaveJSProperty('position', 0)
})

for (const [width, height] of [[1749, 895], [390, 844]]) {
  test('万段稿首屏、分轨、跳转和变高行只操作可见窗口 ' + width, async ({ page, fixture }) => {
    const segments = Array.from({ length: 10000 }, (_, i) => ({
      start: i / 1000, end: (i + 1) / 1000, speaker: i % 5 ? 'A' : 'B',
      text: '采访记录第 ' + i + ' 段。' + (i % 7 ? '' : '这一句用于测试更长的换行。'.repeat(3)),
    }))
    fixture.respond = path => {
      if (path === '/v2/asr') return { json: { task_id: 'review' } }
      if (path === '/v2/tasks/review') return { json: { task_id: 'review', status: 'completed', result: { segments } } }
    }
    await page.setViewportSize({ width, height })
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles({ ...audio, buffer: wav })
    await page.locator('#submit-file').click()
    await expect(page.locator('.segment-rail svg path')).toHaveCount(2)
    const viewport = page.locator('.timeline')
    const rect = await viewport.boundingBox()
    expect(rect.y + Math.min(rect.height, height * 0.5)).toBeLessThanOrEqual(height)
    expect(rect.height).toBeGreaterThan(height * 0.48)
    expect(await page.locator('.container').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    if (width === 390) await page.locator('.reading-pane .details-link').click()
    await expect(page.locator('.speaker-jump')).toHaveCount(2)
    await page.locator('.speaker-jump').filter({ hasText: 'B' }).click()
    await expect(page.locator('[data-index="5"]')).toHaveAttribute('aria-current', 'true')
    await page.locator('.reader input[type=search]').fill('第 9999 段')
    await page.locator('.reader input[type=search]').press('Enter')
    await expect(page.locator('[data-index="9999"]')).toBeInViewport()
    await page.getByRole('tab', { name: '分段稿' }).press('End')
    await expect(page.getByRole('tab', { name: '字幕', selected: true })).toBeFocused()
    await expect(page.locator('[data-index="9999"]')).toBeInViewport()
    expect(await page.locator('.line').count()).toBeLessThan(50)
    await viewport.evaluate(el => { el.scrollTop = 0 })
    await expect(page.locator('[data-index="0"]')).toBeInViewport()
  })
}

test('逐词回听保留标点和空格，双击非当前句也能编辑，词文不匹配时分开显示', async ({ page, fixture }) => {
  const result = { segments: [
    { text: '你好， 世界！', start: 0, end: 3, words: [{ text: '你好', start: 0, end: 1 }, { text: '世界', start: 2, end: 3 }] },
    { text: '再见。', start: 4, end: 5, words: [{ text: '再见', start: 4, end: 5 }] },
    { text: '9点见', start: 6, end: 7, words: [{ text: '九点', start: 6, end: 7 }] },
  ] }
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'words' } }
    if (path === '/v2/tasks/words') return { json: { task_id: 'words', status: 'completed', result } }
  }
  await page.addInitScript(() => { HTMLMediaElement.prototype.play = () => Promise.resolve() })
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles({ ...audio, buffer: wav })
  await page.locator('#submit-file').click()
  const first = page.locator('[data-index="0"]')
  await expect(first.locator('.line-text')).toHaveText('你好， 世界！')
  await expect(first.locator('.word-list')).toHaveCount(0)
  await first.getByRole('button', { name: '世界' }).click()
  await expect(page.locator('.reader audio')).toHaveJSProperty('currentTime', 2)
  await page.locator('[data-index="1"] .line-text').dblclick()
  await expect(page.locator('#line-edit')).toHaveValue('再见。')
  await page.keyboard.press('Escape')
  await page.locator('[data-index="2"] .line-text').press('Enter')
  await expect(page.locator('.word-list .word-btn')).toHaveText('九点')
  await expect(page.locator('[data-index="2"] .line-text')).toHaveText('9点见')
})

test('小屏可进入详情、跳回正文，切换页面不会重复提交', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(url)
  await page.locator('#preview-example').click()
  await page.getByRole('button', { name: '详情与导出' }).click()
  await expect(page.locator('.export-trigger')).toBeInViewport()
  await page.getByRole('button', { name: '返回正文' }).click()
  await expect(page.getByRole('tab', { name: '分段稿' })).toBeInViewport()
  await page.getByRole('tab', { name: '分段稿' }).press('ArrowRight')
  await expect(page.getByRole('tab', { name: '全文', selected: true })).toBeFocused()
  for (const width of [320, 390, 768, 1024, 1280]) {
    await page.setViewportSize({ width, height: 844 })
    await page.getByRole('tab', { name: '分段稿' }).click()
    expect(await page.locator('.container, .reader, .timeline, .inspector').evaluateAll(nodes =>
      nodes.filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.className))).toEqual([])
  }
  expect(fixture.calls).not.toContain('/v2/asr')
})
