import { readFileSync } from 'node:fs'
import { test, expect } from './fixtures/mock.mjs'
import { visit, handshake, live } from './fixtures/live.mjs'

test.use({ locale: 'zh-CN' })

async function start(page, index, stream = live) {
  await page.locator('#micStart').click()
  await handshake(page, index, stream)
  await expect(page.locator('.status-pill')).toContainText('录音中')
}
async function close(page) {
  await page.evaluate(() => {
    const socket = window.sockets.at(-1)
    socket.emit({ type: 'session.closed', reason: 'end' })
    socket.close()
  })
  await expect(page.locator('.status-pill')).toContainText('收尾完成')
}
async function download(page, selector) {
  const [file] = await Promise.all([page.waitForEvent('download'), page.locator(selector).click()])
  return readFileSync(await file.path(), 'utf8')
}

test('修订、场景、警告、尾帧到收尾，只写两句定稿', async ({ page, fixture }) => {
  const stream = { ...live, partial_results: true, scene: true }
  await visit(page, fixture, stream)
  await expect(page.getByRole('main').getByText('边说边出字')).toBeVisible()
  await start(page, 0, stream)
  await page.evaluate(() => {
    const ws = window.sockets[0]
    ws.emit({ type: 'partial', seg_id: 0, text: '旧' })
    ws.emit({ type: 'partial', seg_id: 0, text: '新' })
    ws.emit({ type: 'scene', label: 'speech', confidence: 1, since: 0 })
    ws.emit({ type: 'error', code: 'params_ignored', message: 'diarize' })
    ws.emit({ type: 'final', seg_id: 0, text: '正文', start: 0, end: 1200 })
    ws.emit({ type: 'final', seg_id: 0, text: '重复' })
    ws.emit({ type: 'error', code: 'auxiliary_failed', message: 'with_words', seg_id: 0 })
    ws.emit({ type: 'partial', seg_id: 1, text: '最后的草稿' })
    document.querySelector('#micStop').click()
    document.querySelector('#micStop').click()
  })
  await expect(page.locator('.n-alert')).toContainText('词级时间戳')
  await expect(page.locator('#force-close')).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.stats.events)).toEqual(['start', 34, 'stop'])
  await page.evaluate(() => window.sockets[0].emit({ type: 'final', seg_id: 1, text: '末句', start: 1200, end: 1900,
    words: [{ text: '末句', start: 1.2, end: 1.9 }] }))
  await close(page)
  await expect(page.locator('.reader .line')).toHaveCount(2)
  await expect(page.locator('.reader')).toContainText('部分片段缺少词级时间戳')
  await expect(page.locator('.reader')).not.toContainText('按句回听')
  await expect(page.locator('.reader .line').first()).toContainText('本句有附加结果缺失')
  await expect(page.locator('.reader .line').last()).not.toContainText('本句有附加结果缺失')
  await expect(page.locator('.unconfirmed')).toHaveCount(0)
  expect((await download(page, '#download-finals')).split('\n')).toEqual(['── 第 1 场 ──', '正文', '末句'])
})

test('同标签自动匹配甲、未命中、匹配乙，逐句保留身份且阅读器子模块可重试', async ({ page, fixture }) => {
  await page.addInitScript(() => {
    window.copied = []
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => window.copied.push(text) } })
  })
  await page.route('**/reader-window.js', route => route.abort(), { times: 1 })
  await visit(page, fixture)
  await page.locator('[name=identify_speakers]').check()
  await page.locator('[name=return_speaker_id]').check()
  await start(page, 0)
  const lines = [{ speaker_name: '甲', speaker_id: 'first-id' }, {}, { speaker_name: '乙', speaker_id: 'last-id' }]
    .map((identity, i) => ({ type: 'final', seg_id: i, speaker: 'A', start: i * 1000, end: (i + 1) * 1000,
      text: '句' + i, ...identity }))
  const badges = page.locator('.live-feed .speaker-badge')
  await page.evaluate(lines => lines.forEach(line => window.sockets[0].emit(line)), lines.slice(0, 2))
  await expect(badges).toHaveText(['甲', 'A'])
  await expect(badges.nth(1)).toHaveAttribute('title', '')
  await expect(page.getByPlaceholder('输入姓名')).toBeVisible()
  await page.locator('#enroll-consent').check()
  await page.evaluate(line => window.sockets[0].emit(line), lines[2])
  await expect(badges).toHaveText(['甲', 'A', '乙'])
  for (const badge of await badges.all()) await badge.click()
  expect(await page.evaluate(() => window.copied)).toEqual(['first-id', 'last-id'])
  await page.locator('#micStop').click()
  await expect.poll(() => page.evaluate(() => window.stats.sent.at(-1).type)).toBe('stop')
  await close(page)
  await Promise.all([
    page.waitForRequest(/\/reader-window\.js\?retry=1$/), page.getByText('重试加载阅读器').click(),
  ])
  await expect(page.locator('.reader .rename')).toHaveText(['甲', 'A', '乙'])
  expect((await download(page, '#download-finals')).split('\n').slice(1)).toEqual(['甲 · 句0', 'A · 句1', '乙 · 句2'])
  await page.getByRole('tab', { name: '原始 JSON' }).click()
  expect(JSON.parse(await page.locator('.json-pre').innerText()).finals).toEqual(lines)
})

test('当前标签的身份变化撤销同意，只有显式登记回执能回填本场该标签', async ({ page, fixture }) => {
  await visit(page, fixture)
  await page.locator('[name=identify_speakers]').check()
  await start(page, 0)
  const emit = (seg_id, data = {}) => page.evaluate(line => window.sockets[0].emit(line), {
    type: 'final', seg_id, text: '句' + seg_id, speaker: 'A', start: seg_id * 1000, end: (seg_id + 1) * 1000, ...data,
  })
  await emit(0)
  await page.locator('#enroll-consent').check()
  await emit(1, { speaker_name: '甲', speaker_id: 'first-id' })
  await emit(2)
  await expect(page.locator('#enroll-consent')).not.toBeChecked()
  await page.getByPlaceholder('输入姓名').fill('明确登记')
  await page.locator('#enroll-consent').check()
  await page.locator('#enroll').click()
  await page.evaluate(() => window.sockets[0].emit({
    type: 'enroll.ack', label: 'A', name: '明确登记', speaker_id: 'enrolled-id', matched_existing: false,
  }))
  await emit(3)
  await emit(4, { speaker: 'B' })
  const names = ['明确登记', '明确登记', '明确登记', '明确登记', 'B']
  await expect(page.locator('.live-feed .speaker-badge')).toHaveText(names)
  await expect(page.locator('#enroll-consent')).toHaveCount(0)
  await page.locator('#micStop').click()
  await expect.poll(() => page.evaluate(() => window.stats.sent.at(-1).type)).toBe('stop')
  await close(page)
  await expect(page.locator('.reader .rename')).toHaveText(names)
  expect((await download(page, '#download-finals')).split('\n').slice(1)).toEqual(names.map((name, i) => name + ' · 句' + i))
  await page.getByRole('tab', { name: '原始 JSON' }).click()
  const raw = JSON.parse(await page.locator('.json-pre').innerText())
  expect(raw.finals.map(line => line.speaker_name)).toEqual([undefined, '甲', undefined, undefined, undefined])
  expect(raw.finals[1].speaker_id).toBe('first-id')
})

test('断线后追加，未定稿与历史消息不串场，字幕分场从零计时', async ({ page, fixture }) => {
  await visit(page, fixture)
  for (const index of [0, 1]) {
    await start(page, index)
    await page.evaluate(index => {
      const ws = window.sockets[index]
      ws.emit({ type: 'final', seg_id: 0, speaker: 'A', text: '第' + index + '句', start: 0, end: 1234 })
      if (index === 0) {
        window.late = ws.onmessage
        ws.emit({ type: 'partial', seg_id: 1, text: '尚待确认' })
        ws.close(1011)
      } else {
        window.late({ data: JSON.stringify({ type: 'final', seg_id: 1, text: '迟到' }) })
      }
    }, index)
    if (!index) {
      await expect(page.locator('.unconfirmed')).toContainText('尚待确认')
      await expect(page.locator('.reader')).toContainText('本场未保存录音')
    } else {
      await page.locator('#micStop').click()
      await close(page)
    }
  }
  for (const index of [1, 0]) {
    await page.locator('#review-session').selectOption(String(index + 1))
    await expect(page.locator('.reader .line')).toContainText('第' + index + '句')
    const details = page.locator('.reading-pane .details-link')
    if (await details.isVisible()) await details.click()
    await page.locator('.export-trigger').click()
    const srt = await download(page, '[data-export=srt]')
    if (await details.isVisible()) await page.locator('.inspector .details-link').click()
    expect(srt).toContain('00:00:00,000 --> 00:00:01,234')
    expect(srt).not.toMatch(/尚待确认|迟到/)
  }
  const all = await download(page, '#download-finals')
  expect(all).toMatch(/第 1 场[\s\S]*第0句[\s\S]*中断[\s\S]*第 2 场[\s\S]*第1句/)
  expect(all).not.toMatch(/尚待确认|迟到/)
})

test('十次启动停止都释放轨道、连接和音频上下文，设备断开保留定稿', async ({ page, fixture }) => {
  await visit(page, fixture)
  await page.locator('#mic-list').click()
  await page.locator('#mic-device').selectOption('usb')
  expect(await page.evaluate(() => window.stats.permissions)).toBe(0)
  for (let i = 0; i < 10; i++) {
    await start(page, i)
    await expect(page.locator('#mic-device')).toBeDisabled()
    if (!i) {
      await page.evaluate(() => {
        window.sockets[0].emit({ type: 'final', text: '保留', seg_id: 0 })
        window.track.dispatchEvent(new Event('ended'))
      })
    } else await page.locator('#micStop').click()
    await expect.poll(() => page.evaluate(() => window.stats.sent.filter(m => m.type === 'stop').length)).toBe(i + 1)
    await close(page)
    if (!i) await expect(page.locator('.live-gaps')).toContainText('设备已断开')
    expect(await page.evaluate(() => [window.stats.contexts, window.stats.tracks,
      window.sockets.filter(s => s.readyState !== 3).length])).toEqual([0, 0, 0])
  }
  expect(await download(page, '#download-finals')).toContain('保留')
})

test('拒绝权限或缺设备可改文件，重复点击只开一条连接', async ({ page, fixture }) => {
  await visit(page, fixture)
  for (const [i, error] of ['NotAllowedError', 'NotFoundError'].entries()) {
    await page.evaluate(error => {
      window.rejectDevice = error
      document.querySelector('#micStart').click()
      document.querySelector('#micStart').click()
    }, error)
    await handshake(page, i)
    await expect(page.locator('#micStart')).toBeVisible()
    await expect(page.getByText(i ? /未找到麦克风/ : /拒绝麦克风权限/)).toBeVisible()
    expect(await page.evaluate(() => [window.sockets.at(-1).readyState, window.stats.tracks, window.stats.sent.length]))
      .toEqual([3, 0, 0])
  }
  await page.getByText('文件模拟', { exact: true }).click()
  await expect(page.locator('#fileStart')).toBeVisible()
})

test('一千句只渲染两百条，向前翻阅保持位置，回到最新后可下载全部', async ({ page, fixture }) => {
  await visit(page, fixture)
  await start(page, 0)
  for (const offset of [0, 500]) {
    await page.evaluate(offset => {
      const ws = window.sockets[0]
      for (let i = offset; i < offset + 500; i++) {
        ws.emit({ type: 'partial', seg_id: i, text: '?' })
        ws.emit({ type: 'final', seg_id: i, text: '句' + i, start: i * 100, end: i * 100 + 90 })
      }
    }, offset)
    if (!offset) {
      await page.locator('#transcript').evaluate(el => { el.scrollTop = 0 })
      await expect(page.locator('#latest')).toBeVisible()
    }
    await expect(page.locator('.transcript-line')).toHaveCount(200)
    await expect(page.locator('.transcript-line').last()).toContainText('句499')
  }
  await page.locator('#latest').click()
  await expect(page.locator('.transcript-line').last()).toContainText('句999')
  const all = await download(page, '#download-finals')
  expect(all.split('\n').slice(1)).toEqual(Array.from({ length: 1000 }, (_, i) => '句' + i))
  await page.locator('#micStop').click()
  await close(page)
  await expect(page.locator('.reader .line').first()).toContainText('句0')
})

test('麦克风积压记录缺口，强制关闭和致命错误不会标成正常完成', async ({ page, fixture }) => {
  await visit(page, fixture)
  await start(page, 0)
  await page.evaluate(() => {
    window.sockets[0].bufferedAmount = 8388608
    window.processor.port.onmessage({ data: new Float32Array(128) })
  })
  await page.locator('#micStop').click()
  page.once('dialog', d => d.accept())
  await page.locator('#force-close').click()
  await expect(page.locator('.status-pill')).toContainText('已强制结束')
  await expect(page.locator('.live-gaps')).toContainText('积压')
  expect(await page.evaluate(() => window.stats.frames)).toBe(0)
  await start(page, 1)
  await page.evaluate(() => window.sockets[1].emit({ type: 'error', code: 'backlog_overflow', fatal: true }))
  await expect(page.locator('.status-pill')).toContainText('已断开')
  await expect(page.locator('.live-gaps')).toContainText('积压超限')
})

test('停止时才收到积压事件，保留缺口，迟到的收尾确认清除等待提示', async ({ page, fixture }) => {
  await visit(page, fixture)
  await start(page, 0)
  await page.evaluate(() => {
    const port = window.processor.port
    const post = port.postMessage.bind(port)
    port.postMessage = message => {
      if (message === 'flush') return queueMicrotask(() => {
        port.onmessage({ data: 'overflow' })
        post(message)
      })
      post(message)
    }
    const delay = window.setTimeout
    window.setTimeout = (fn, ms, ...args) => delay(fn, ms === 30000 ? 0 : ms, ...args)
  })
  await page.locator('#micStop').click()
  await expect(page.getByText(/仍在等待尾句/)).toBeVisible()
  await close(page)
  await expect(page.getByText(/仍在等待尾句/)).toHaveCount(0)
  await expect(page.locator('.live-gaps')).toContainText('缓冲已满')
  expect(await page.evaluate(() => window.stats.events)).toEqual(['start', 34, 'stop'])
})

test('无效 PCM 限额在申请权限和 start 前拒绝', async ({ page, fixture }) => {
  await visit(page, fixture)
  const cases = [{ max_frame_bytes: 0 }, { max_frame_bytes: 1 }, { max_backlog_bytes: null }, { max_backlog_bytes: 3.5 }]
  for (const [i, limits] of cases.entries()) {
    await page.locator('#micStart').click()
    await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(i + 1)
    await page.evaluate(({ limits, capabilities }) => window.sockets.at(-1).emit({
      type: 'session.created', capabilities, backend: 'vad-offline', sample_rate: 16000, limits,
    }), { limits, capabilities: live })
    await expect(page.locator('#micStart')).toBeVisible()
    await expect(page.getByText(/积压限制无效/)).toBeVisible()
  }
  expect(await page.evaluate(() => [window.stats.permissions, window.stats.events])).toEqual([0, []])
})

test('正常结束的空场可离开，有定稿则提醒保存', async ({ page, fixture }) => {
  await visit(page, fixture)
  for (const i of [0, 1]) {
    await start(page, i)
    if (i) await page.evaluate(() => window.sockets.at(-1).emit({ type: 'final', text: '未保存', seg_id: 0 }))
    await page.locator('#micStop').click()
    await close(page)
    expect(await page.evaluate(() => window.dispatchEvent(new Event('beforeunload', { cancelable: true })))).toBe(!i)
  }
})

test('输入电平只来自采集帧，查看协议期间继续收稿，返回后保留当前记录', async ({ page, fixture }) => {
  await visit(page, fixture)
  await start(page, 0)
  const meter = page.locator('.vu-canvas')
  const plotted = () => meter.evaluate(canvas => canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data.some(Boolean))
  expect(await plotted()).toBe(false)
  await page.evaluate(() => window.processor.port.onmessage({ data: new Float32Array(2048).fill(0.125) }))
  await expect(page.locator('.meter')).toContainText('50%')
  expect(await plotted()).toBe(true)
  await page.getByRole('button', { name: '协议日志' }).click()
  await expect(page.locator('.diag-row dd')).toHaveCount(5)
  await page.evaluate(() => {
    for (let i = 0; i < 40; i++) window.processor.port.onmessage({ data: new Float32Array(2048) })
    window.sockets[0].emit({ type: 'final', seg_id: 0, text: '不进入日志', start: 0, end: 500 })
  })
  expect(await plotted()).toBe(false)
  await expect(page.locator('.proto-log')).not.toContainText('不进入日志')
  await page.getByRole('button', { name: '转写结果' }).click()
  await expect(page.locator('#transcript')).toContainText('不进入日志')
  expect(await page.evaluate(() => window.stats.permissions)).toBe(1)
  await page.locator('#micStop').click()
  await close(page)
  await expect(page.locator('.reader .line')).toContainText('不进入日志')
})

test('旋转屏幕后继续跟随最新一句，手动向前翻阅时不强制回底', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await visit(page, fixture)
  await start(page, 0)
  await page.evaluate(() => {
    const ws = window.sockets[0]
    for (let i = 0; i < 7; i++) ws.emit({ type: 'final', seg_id: i, text: '这是一句需要在手机窄屏下折行显示的转写定稿。', start: i * 3000, end: i * 3000 + 2800 })
    ws.emit({ type: 'partial', seg_id: 7, text: '最新的一句' })
  })
  const transcript = page.locator('#transcript')
  await expect(page.locator('.partial-line')).toBeInViewport()
  await page.setViewportSize({ width: 390, height: 700 })
  await expect.poll(() => transcript.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThan(2)
  await transcript.evaluate(el => { el.scrollTop = 0 })
  await expect(page.locator('#latest')).toBeVisible()
  await page.setViewportSize({ width: 360, height: 680 })
  await expect(page.locator('.transcript-line').first()).toBeInViewport()
  await page.locator('#latest').click()
  await expect(page.locator('.partial-line')).toBeInViewport()
  await page.locator('#micStop').click()
  await close(page)
})
