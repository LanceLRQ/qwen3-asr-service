import { readFileSync } from 'node:fs'
import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })
const example = [
  { start: 0, end: 3, text: 'A 先说。', speaker: 'A' },
  { start: 4.686, end: 8, text: 'B 回答。', speaker: 'B', words: [{ start: 4.686, end: 5, text: 'B' }] },
  { start: 8, end: 9, text: '谢谢。', speaker: 'A' },
]

async function visit(page, fixture, segments, options = {}) {
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'file-1' } }
    if (path === '/v2/tasks/file-1') return { json: { status: 'completed', task_id: 'file-1', result: { segments, ...options } } }
  }
  // 时间定位只记录对本地播放器的操作。无需系统扬声器或解码器。
  await page.addInitScript(() => {
    Object.defineProperty(HTMLMediaElement.prototype, 'currentTime', {
      get() { return this.testTime ?? 0 },
      set(time) { this.testTime = time },
    })
    HTMLMediaElement.prototype.play = () => Promise.resolve()
  })
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles({ ...audio, buffer: readFileSync(
    new URL('../../app/web/assets/example/review.wav', import.meta.url)) })
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toBeVisible()
}

async function download(page, format) {
  await page.locator('.export-trigger').click()
  const waiting = page.waitForEvent('download')
  await page.locator('[data-export="' + format + '"]').click()
  const result = await waiting
  const chunks = []
  for await (const chunk of await result.createReadStream()) chunks.push(chunk)
  return { name: result.suggestedFilename(), text: Buffer.concat(chunks).toString('utf8') }
}

test('阅读稿切换、定位、搜索和下载，校对从原文开始', async ({ page, fixture }) => {
  const original = '增长了百分之三。'
  await visit(page, fixture, [{ start: 0, end: 2, text: original, display_text: '增长了3%。',
    words: [{ text: original, start: 0, end: 1 }] }])
  const line = page.locator('.line-text').first()
  await expect(line).toHaveText('增长了3%。')
  await line.click()
  await expect(line.locator('button')).toHaveCount(0)
  const subtitle = await download(page, 'srt')
  expect(subtitle.name).toContain('-display.srt')
  expect(subtitle.text).toContain('00:00:00,000 --> 00:00:02,000\n增长了3%。')
  const pick = page.locator('#reading-version')
  await pick.selectOption('original')
  await expect(line).toHaveText(original)
  await expect(line.locator('button')).toHaveCount(1)
  expect((await download(page, 'vtt')).text).toContain(original)
  await pick.selectOption('display')
  await page.locator('.reader-search input').fill('3%')
  await expect(page.locator('.reader-search [role=status]')).toContainText('1')
  await page.locator('.edit-line').first().click()
  await expect(page.locator('#line-edit')).toHaveValue(original)
  await page.locator('#line-edit').fill('人工校对。')
  await page.locator('#save-edit').click()
  await pick.selectOption('original')
  await pick.selectOption('display')
  await expect(line).toHaveText('人工校对。')
  expect((await download(page, 'txt')).text).toContain('人工校对。')
  const json = JSON.parse((await download(page, 'json')).text)
  expect(json.result.segments[0]).toMatchObject({ text: original, display_text: '增长了3%。' })
})

test('增强仅向支持的服务提交去重后的独立热词，空白项省略', async ({ page, fixture }) => {
  Object.assign(fixture.caps.features, { context: { native: true }, hotwords: { auxiliary: 'context' },
    itn: { auxiliary: 'wetext' } })
  let sent
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') {
      sent = req.postDataBuffer().toString()
      return { json: { task_id: 'example' } }
    }
    if (path === '/v2/tasks/example') return { json: { task_id: 'example', status: 'completed', result: { full_text: '你好' } } }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#enhancements summary').click({ timeout: 3000 })
  await expect(page.locator('#hotwords')).toHaveAccessibleDescription(/术语.*整句/)
  await expect(page.locator('[name=with_itn]')).toBeDisabled()
  await page.locator('[name=language]').fill('zh')
  await page.locator('[name=with_itn]').check()
  await page.locator('[name=context]').fill('电力调度')
  await page.locator('[name=hotwords]').fill(' 芦汀线\n\nA, B\n芦汀线 ')
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toBeVisible()
  expect(sent.match(/name="hotwords"/g)).toHaveLength(2)
  for (const value of ['电力调度', 'A, B', '芦汀线', 'name="with_itn"']) expect(sent).toContain(value)
  await page.locator('#audio-input').setInputFiles(audio)
  await expect(page.locator('[name=context]')).toHaveValue('')
  await expect(page.locator('[name=hotwords]')).toHaveValue('')
})

for (const dependency of ['manuscript.js', 'reader-window.js', 'json-viewer.js']) {
  test('阅读器子模块 ' + dependency + ' 首次下载失败可原页重试', async ({ page, fixture }) => {
    await page.route('**/' + dependency, route => route.abort(), { times: 1 })
    await page.goto(url)
    await page.locator('#preview-example').click()
    await Promise.all([
      page.waitForRequest(req => req.url().includes('/' + dependency + '?retry=')),
      page.getByText('重试加载稿件').click(),
    ])
    await expect(page.locator('.reader')).toContainText('Can we move the design review')
    expect(fixture.calls.filter(path => path.endsWith('/example/review.json'))).toHaveLength(1)
    expect(fixture.calls).not.toContain('/v2/asr')
  })
}

test('秒、毫秒和实时词时间只换算一次，直接响应不需要 result 外壳', async ({ page, fixture }) => {
  await page.goto(url)
  const values = await page.evaluate(async () => {
    const { normalizeTranscript } = await import('/web-ui/assets/manuscript.js')
    const file = normalizeTranscript({ segments: [{ start: 4.686, end: 6, text: 'test' }] })
    const live = normalizeTranscript({
      finals: [{ start: 4686, end: 6000, text: 'test', words: [{ start: 4.686, end: 6, text: 'test' }] }],
      scenes: [{ label: 'speech', since: 4686 }],
    }, 'live')
    return [file.rows[0].start, live.rows[0].start, live.rows[0].words[0].start, live.events[0].start]
  })
  expect(values).toEqual([4686, 4686, 4686, 4686])
  expect(await page.evaluate(async () => {
    const { normalizeTranscript } = await import('/web-ui/assets/manuscript.js')
    const words = [{ text: '词', start: 1.001, end: 1.002 }]
    return normalizeTranscript({ segments: [{ start: 1.001, end: 1.002, text: '词', words }] }).coverage.words
  })).toBe(1)
  expect(fixture.calls).not.toContain('/v2/asr')
})

test('点句、词定位、搜索与播放进度一致', async ({ page, fixture }) => {
  await visit(page, fixture, example)
  const second = page.locator('[data-index="1"]')
  await second.locator('.line-text').click()
  const player = page.locator('.reader audio')
  expect(await player.evaluate(node => node.currentTime)).toBe(4.686)
  await second.locator('.word-btn').first().click()
  expect(await player.evaluate(node => node.currentTime)).toBe(4.686)
  await player.evaluate(node => { node.currentTime = 8.5; node.dispatchEvent(new Event('timeupdate')) })
  await expect(page.locator('[data-index="2"]')).toHaveAttribute('aria-current', 'true')
  await page.locator('.reader input[type=search]').fill('回答')
  await page.locator('.reader input[type=search]').press('Enter')
  await expect(second).toHaveAttribute('aria-current', 'true')
  expect(await player.evaluate(node => node.currentTime)).toBe(4.686)
})

test('事件按首次重叠对齐，独立行不改变字幕编号、回听和导出', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const events = [
    { label: '跨句', start_ms: 2400, end_ms: 6000, confidence: 0 },
    { label: '片头', start_ms: 0, end_ms: 1001 },
    { label: '句间', start_ms: 3000, end_ms: 4686 },
    { label: '未知时间' },
  ]
  await visit(page, fixture, [{ ...example[0], start: 1.001 }, ...example.slice(1)], {
    audio_events: events, scene_timeline: [{ label: 'music', start_ms: 8000, end_ms: 8500 }],
  })
  await expect(page.locator('.event-only .event-label')).toHaveText(['片头', '句间', '未知时间'])
  await expect(page.locator('.event-row:disabled')).toHaveCount(1)
  const first = page.locator('.reader-row:has([data-index="0"])')
  await expect(first.locator('.event-label')).toHaveText('跨句')
  await expect(first.locator('.event-conf')).toHaveText('0%')
  await expect(page.locator('.event-row')).toHaveCount(5)
  await first.locator('.event-row').click()
  expect(await page.locator('.reader audio').evaluate(el => el.currentTime)).toBe(2.4)
  await page.locator('#mode-subtitles').click()
  const line = await first.locator('.line').boundingBox()
  const cell = await first.locator('.events-cell').boundingBox()
  expect(cell.x).toBeCloseTo(line.x + line.width, 0)
  expect(cell.y).toBe(line.y)
  await page.getByRole('button', { name: '下一句' }).click()
  await expect(page.locator('.line[aria-current] .subtitle-index')).toHaveText('#2')
  await expect(page.locator('.reader-row.current .event-row')).toHaveCount(0)
  await page.getByRole('button', { name: '下一句' }).click()
  await expect(page.locator('.reader-row.current .event-label')).toHaveText('音乐')
  const srt = (await download(page, 'srt')).text
  expect(srt).toContain('3\n00:00:08,000 --> 00:00:09,000')
  expect(srt).not.toContain('跨句')
  expect(JSON.parse((await download(page, 'json')).text).result.audio_events).toEqual(events)
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await expect.poll(() => first.evaluate(row => {
      const line = row.querySelector('.line').getBoundingClientRect()
      const cell = row.querySelector('.events-cell').getBoundingClientRect()
      const timeline = row.closest('.timeline')
      return { stacked: cell.top >= line.bottom, overflow: timeline.scrollWidth - timeline.clientWidth }
    })).toEqual({ stacked: true, overflow: 0 })
  }
})

test('长稿穿插独立事件仍能搜索首尾，密集事件可按行展开', async ({ page, fixture }) => {
  const segments = Array.from({ length: 1000 }, (_, i) => ({ start: i + 0.2, end: i + 0.8, text: '第 ' + i + ' 句' }))
  const gaps = segments.map((_, i) => ({ label: '片间', start_ms: i * 1000, end_ms: i * 1000 + 100 }))
  const last = Array.from({ length: 5 }, (_, i) => ({ label: '声' + i, start_ms: 999210 + i, end_ms: 999700 }))
  await visit(page, fixture, segments, { audio_events: [...gaps, ...last] })
  const search = page.locator('.reader input[type=search]')
  await search.fill(segments.at(-1).text)
  await search.press('Enter')
  const current = page.locator('.reader-row.current')
  await expect(current.locator('[data-index="999"]')).toBeInViewport()
  await expect(current.locator('.event-row')).toHaveCount(3)
  await current.locator('.more-events').click()
  await expect(current.locator('.event-label')).toHaveText(last.map(item => item.label))
  await current.locator('.more-events').click()
  await expect(current.locator('.event-row')).toHaveCount(3)
  await search.fill(segments[0].text)
  await search.press('Enter')
  await expect(current.locator('[data-index="0"]')).toBeInViewport()
  expect(await page.locator('.reader-row').count()).toBeLessThan(50)
})

test('纯事件列表按窗口渲染，手机可在详情与事件间往返', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const events = Array.from({ length: 1000 }, (_, i) => ({ label: '声' + i, start_ms: i * 10, end_ms: i * 10 + 5 }))
  await visit(page, fixture, [], { audio_events: events })
  await expect(page.locator('.reader .line')).toHaveCount(0)
  await page.locator('.timeline').evaluate(el => { el.scrollTop = el.scrollHeight })
  await expect(page.locator('.event-label').last()).toHaveText('声999')
  expect(await page.locator('.event-row').count()).toBeLessThan(50)
  await page.getByRole('button', { name: '详情与导出' }).click()
  await expect(page.locator('.export-trigger')).toBeInViewport()
  await page.getByRole('button', { name: '返回事件' }).click()
  await expect(page.locator('.events-title')).toBeInViewport()
})

test('稿件工具桌面支持键盘切换，手机纵向展开，示例和 JSON 按需显示', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await visit(page, fixture, example)
  const tabs = page.locator('.inspector-tabs [role=tab]')
  const json = page.locator('.inspector .json-pre')
  await expect(tabs).toHaveText(['识别详情', '接入示例', '原始 JSON'])
  await expect(page.locator('.coverage')).toBeVisible()
  await expect(json).toHaveCount(0)
  expect(fixture.calls.some(path => path.endsWith('/examples.js'))).toBe(false)
  await tabs.first().press('End')
  await expect(tabs.last()).toBeFocused()
  await expect(json).toContainText('B 回答。')
  await tabs.last().press('ArrowLeft')
  await expect(page.locator('#request-code')).toBeVisible()
  await expect(json).toHaveCount(0)
  await tabs.nth(1).press('Home')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(tabs).toHaveCount(0)
  await page.locator('.reading-pane .details-link').click()
  await expect(page.locator('.reader-tools details[open]')).toHaveCount(1)
  await page.locator('#panel-raw summary').click()
  await expect(json).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true')
  await expect(json).toHaveCount(0)
  expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
})

test('全文里说话人和正文首行并排，窄屏换行不挤出编辑区', async ({ page, fixture }) => {
  const longText = '正文换行时，下一行仍与正文起点对齐。'.repeat(6)
  await visit(page, fixture, [example[0], { ...example[1], text: longText, speaker_name: '项目讨论主持人' },
    { ...example[2], speaker: null }], { scene_timeline: [{ label: 'speech', start_ms: 200, end_ms: 500 }] })
  await page.locator('#mode-text').click()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await expect(page.locator('.mode-text .rename')).toHaveText(['A', '项目讨论主持人'])
    // 视口变化后，字体和虚拟列表的列宽可能晚于文字更新。
    await page.evaluate(() => document.fonts.ready)
    const rows = page.locator('.mode-text .line:has(.rename)')
    await expect.poll(() => rows.evaluateAll(lines => lines.map(line => {
      const speaker = line.querySelector('.rename').getBoundingClientRect()
      const range = document.createRange()
      range.selectNodeContents(line.querySelector('.line-text'))
      const rects = [...range.getClientRects()]
      if (!rects.length) return null
      return {
        inline: speaker.right <= rects[0].left && speaker.top < rects[0].bottom && speaker.bottom > rects[0].top,
        aligned: rects.every(rect => Math.abs(rect.left - rects[0].left) < 1),
        wrapped: rects.length > 1, overflow: line.scrollWidth > line.clientWidth,
      }
    }))).toEqual([false, true].map(wrapped => ({ inline: true, aligned: true, wrapped, overflow: false })))
  }
  await page.locator('.mode-text .rename').first().click()
  await expect(page.locator('#alias-edit')).toHaveValue('A')
})

test('改字和本稿改名可独立撤销，导出不改原稿', async ({ page, fixture }) => {
  await visit(page, fixture, example)
  await page.locator('[data-index="1"] .line-text').press('F2')
  await page.locator('#line-edit').fill('修改第二句')
  await page.locator('#save-edit').click()
  await expect(page.locator('[data-index="1"] .word-btn')).toHaveCount(0)
  await page.locator('[data-index="0"] .rename').click()
  await page.locator('#alias-edit').fill('主持人')
  await page.locator('#save-edit').click()
  await expect(page.locator('.rename').filter({ hasText: '主持人' })).toHaveCount(2)
  await expect(page.locator('[data-index="0"] .line-text')).toContainText('A 先说。')
  const edited = await download(page, 'srt')
  expect(edited.name).toContain('edited')
  expect(edited.text).toContain('00:00:04,686')
  expect(edited.text).toContain('修改第二句')
  expect(edited.text).toContain('主持人')
  await page.locator('#export-version').selectOption('original')
  expect((await download(page, 'vtt')).text).toContain('B 回答。')
  const json = await download(page, 'json')
  expect(JSON.parse(json.text).result.segments).toEqual(example)
  await page.locator('#undo').click()
  await page.locator('#undo').click()
  await page.locator('[data-index="1"] .line-text').click()
  await expect(page.locator('[data-index="1"] .word-btn')).toHaveCount(1)
  await expect(page.locator('.rename').filter({ hasText: '主持人' })).toHaveCount(0)
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
  expect(fixture.calls.some(x => x.startsWith('/v2/speakers'))).toBeFalsy()
})

test('缺口、缺词时间和缺少标签不丢弃成功正文', async ({ page, fixture }) => {
  const gap = { start: 3, end: 4.686, text: '[识别失败]' }
  await visit(page, fixture, [example[0], gap, { text: '尾句', start: 4.686, end: 5 }], { warnings: ['asr', 'with_words', 'diarize'] })
  await expect(page.locator('.reader')).toContainText('未区分')
  await expect(page.locator('.reader')).toContainText('按句')
  await expect(page.locator('.warning-tags')).toContainText('缺少词时间')
  const txt = (await download(page, 'txt')).text
  expect(txt).toContain('[00:00:03.000 – 00:00:04.686] [识别失败]')
  expect(txt).toContain('尾句')
  const srt = (await download(page, 'srt')).text
  expect(srt).toContain('[识别失败]')
  expect(srt).toContain('00:00:04,686')
})

test('千句稿只渲染附近段落，搜索和导出使用全部句子', async ({ page, fixture }) => {
  const rows = Array.from({ length: 1000 }, (_, i) => ({ start: i, end: i + 1, text: '句子-' + i + '。' }))
  await visit(page, fixture, rows)
  for (const index of [0, 499, 999]) {
    const search = page.locator('.reader input[type=search]')
    await search.fill(rows[index].text)
    await search.press('Enter')
    await expect(page.locator('[data-index="' + index + '"]')).toBeInViewport()
    expect(await page.locator('.line-text').count()).toBeLessThan(60)
  }
  expect((await download(page, 'txt')).text.split('\n')).toHaveLength(1000)
})

test('非法时间明确指出段号，TXT 仍保留全部正文', async ({ page, fixture }) => {
  await visit(page, fixture, [example[0], { text: '没有时间' }])
  await page.locator('.export-trigger').click()
  await page.locator('[data-export="vtt"]').click()
  await expect(page.locator('.export-issues')).toContainText('2')
  await expect(page.locator('.export-issues')).toContainText('缺少')
  expect((await download(page, 'txt')).text).toContain('没有时间')
})

test('空识别不给出虚构正文，仍能核对 JSON', async ({ page, fixture }) => {
  await visit(page, fixture, [])
  await expect(page.locator('.reader')).toContainText('没有检测到可转写的语音')
  await page.locator('.export-trigger').click()
  await expect(page.locator('[data-export=srt]')).toHaveCount(0)
  await expect(page.locator('[data-export=json]')).toBeVisible()
})

test('历史以本地文件回听，时长不一致先提醒，既不匹配同名也不重传', async ({ page, fixture }) => {
  const row = { task_id: 'history-1', wav_name: audio.name, status: 'completed' }
  fixture.respond = path => {
    if (path === '/v2/tasks') return { json: { tasks: [row], total: 1 } }
    if (path === '/v2/tasks/history-1') return { json: { ...row, result: { segments: [...example, { text: '末句', start: 12, end: 14 }] } } }
  }
  await page.goto(url)
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await page.locator('.task-row').first().click()
  await expect(page.locator('.reader')).toContainText('当前无音频')
  await page.locator('#link-audio').setInputFiles({ ...audio, buffer: readFileSync(
    new URL('../../app/web/assets/example/review.wav', import.meta.url)) })
  await expect(page.getByRole('dialog')).toContainText('时长不一致')
  await expect(page.getByRole('dialog')).toContainText('最后片段结束')
  await expect(page.locator('.reader > .audio-tools audio')).toHaveCount(0)
  await page.getByRole('button', { name: '确认关联' }).click()
  await expect(page.locator('.reader > .audio-tools audio')).toHaveCount(1)
  await expect(page.getByRole('button', { name: '播放音频', exact: true })).toBeVisible()
  await expect(page.getByRole('slider', { name: '分段时间轴' })).toBeVisible()
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(0)
})

test('原稿草稿隔离，复制和阅读切换不再发业务请求', async ({ page, fixture }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
  })
  await visit(page, fixture, example)
  await page.locator('[data-index="0"] .line-text').dblclick()
  await page.locator('#line-edit').fill('第一份的修改')
  await page.locator('#save-edit').click()
  const calls = fixture.calls.filter(path => path.startsWith('/v2/'))
  for (const label of ['全文', '字幕', '分段稿']) await page.getByRole('tab', { name: label, exact: true }).click()
  await page.locator('[data-export=copy]').click()
  await expect.poll(() => page.evaluate(() => window.copied)).toContain('第一份的修改')
  expect(fixture.calls.filter(path => path.startsWith('/v2/'))).toEqual(calls)
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'file-2' } }
    if (path === '/v2/tasks/file-2') return { json: { task_id: 'file-2', status: 'completed', result: { segments: example } } }
  }
  await page.locator('#audio-input').setInputFiles({ ...audio, name: 'second.wav' })
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toContainText('A 先说。')
  await expect(page.locator('.reader')).not.toContainText('第一份的修改')
  await page.locator('.recent button').filter({ hasText: audio.name }).first().click()
  await expect(page.locator('.reader')).toContainText('第一份的修改')
})

test('进入编辑时暂停未开始的播放，不阻止下一次定位', async ({ page, fixture }) => {
  await visit(page, fixture, example)
  await page.locator('.reader audio').evaluate(audio => {
    audio.play = () => new Promise((resolve, reject) => {
      audio.pause = () => reject(new DOMException('Paused', 'AbortError'))
    })
  })
  await page.locator('[data-index="0"] .line-text').dblclick()
  await page.getByRole('dialog').getByText('取消').click()
  await page.locator('[data-index="1"] .line-text').click()
  expect(await page.locator('.reader audio').evaluate(audio => audio.currentTime)).toBe(4.686)
  await expect(page.locator('.reader')).not.toContainText('浏览器未能播放')
})

test('越界与重叠词按句回落，零时长不连带删除其他合法词', async ({ page, fixture }) => {
  await page.goto(url)
  const values = await page.evaluate(async () => {
    const { normalizeTranscript } = await import('/web-ui/assets/manuscript.js')
    return [[[0, 1]], [[4, 7]], [[4, 5], [4.8, 6]], [[4, 4], [4, 5]], [[4, 4]]].map(times => {
      const words = times.map(([start, end]) => ({ start, end, text: '词' }))
      const doc = normalizeTranscript({ segments: [{ start: 4, end: 6, words, text: '词词' }] })
      return [doc.rows[0].words.length, doc.coverage.words]
    })
  })
  expect(values).toEqual([[0, 0], [0, 0], [0, 0], [1, 1], [0, 0]])
  expect(fixture.calls).not.toContain('/v2/asr')
})

test('千条缺口和字幕错误均分页且可定位', async ({ page, fixture }) => {
  await visit(page, fixture, Array.from({ length: 1000 }, () => ({ text: '[识别失败]' })), { warnings: ['asr'] })
  await page.locator('.export-trigger').click()
  await page.locator('[data-export=srt]').click()
  const problems = page.locator('.export-issues')
  await expect(problems).toContainText('1000')
  await expect(problems.getByRole('button', { name: '下一页' })).toBeVisible()
  expect(await page.locator('.reader .notice button').count()).toBeLessThan(25)
  await problems.getByRole('button', { name: '下一页' }).click()
  await problems.getByRole('button', { name: /^#10 / }).click()
  await expect(page.locator('[data-index="9"]')).toHaveAttribute('aria-current', 'true')
})

test('稿件已加载、API 离线，首次复制和下载只按需获取格式化脚本', async ({ page, fixture }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
  })
  await visit(page, fixture, example, { warnings: ['diarize'] })
  await expect(page.locator('.reader')).toContainText('请核对是否有遗漏的发言')
  await expect(page.locator('.reader')).not.toContainText('已标出')
  expect(fixture.calls.some(path => path.endsWith('/export.js'))).toBeFalsy()
  const start = fixture.calls.length
  fixture.respond = () => ({ status: 503, json: {} })
  await page.locator('[data-export=copy]').click()
  await expect.poll(() => page.evaluate(() => window.copied)).toContain('谢谢。')
  expect((await download(page, 'srt')).text).toContain('谢谢。')
  expect(fixture.calls.slice(start).filter(path => path.startsWith('/v2/'))).toEqual([])
  expect(fixture.calls.filter(path => path.endsWith('/export.js'))).toHaveLength(1)
})

test('按说话人筛选、隐藏事件和时间倒序共用可见行，下载仍按原序', async ({ page, fixture }) => {
  const segments = [{ ...example[0], scene: 'music' }, ...example.slice(1), { text: '未标注' }]
  const events = [{ label: '风声', start_ms: 500, end_ms: 850 }, { label: '掌声', start_ms: 3200, end_ms: 3900 }]
  await visit(page, fixture, segments, { audio_events: events })
  const lines = page.locator('.timeline .line-text')
  const trigger = page.locator('.filter-trigger')
  const speaker = page.locator('#reader-speaker')
  const close = () => page.getByRole('button', { name: '完成', exact: true }).click()
  await expect(page.locator('.event-only')).toHaveCount(1)
  await page.locator('.reader-columns button').click()
  await expect(lines).toHaveText(['谢谢。', 'B 回答。', 'A 先说。', '未标注'])
  await trigger.click()
  await page.locator('.events-toggle input').uncheck()
  await close()
  await expect(page.locator('.reader-columns, .event-only, .events-cell')).toHaveCount(0)
  await expect(lines).toHaveCount(4)
  await trigger.click()
  await speaker.selectOption('A')
  await close()
  await expect(lines).toHaveText(['谢谢。', 'A 先说。'])
  await page.getByRole('button', { name: '下一句', exact: true }).click()
  await expect(page.locator('.current .line-text')).toHaveText('A 先说。')
  await lines.last().press('ArrowUp')
  await expect(lines.first()).toBeFocused()
  const search = page.locator('.reader-search input')
  await search.fill('回答')
  await expect(page.locator('.reader-search [role=status]')).toHaveText('0 处')
  await search.fill('先说')
  await search.press('Enter')
  await expect(page.locator('.current .line-text')).toHaveText('A 先说。')
  const txt = (await download(page, 'txt')).text
  expect(txt).toMatch(/A 先说。[\s\S]*B 回答。[\s\S]*谢谢。[\s\S]*未标注/)
  await trigger.click()
  await speaker.selectOption({ label: '未区分' })
  await close()
  await expect(lines).toHaveText(['未标注'])
  await trigger.click()
  await page.getByRole('button', { name: '重置', exact: true }).click()
  await close()
  await expect(lines).toHaveText(segments.map(row => row.text))
  await expect(page.locator('.event-only')).toHaveCount(1)
  await expect(trigger).toHaveAttribute('aria-pressed', 'false')
})

test('桌面和手机的详情中间独立滚动，摘要与底部操作保持固定', async ({ page, fixture }) => {
  const segments = Array.from({ length: 1600 }, (_, i) => ({
    text: '访谈第' + i + '段', start: 2 * i, end: 2 * i + 1, speaker: i % 2 ? 'B' : 'A',
  }))
  await page.setViewportSize({ width: 1440, height: 740 })
  await visit(page, fixture, segments)
  await page.locator('.filter-trigger').click()
  await page.locator('#reader-speaker').selectOption('A')
  await page.keyboard.press('Escape')
  await page.locator('.sort-order').click()
  await expect(page.locator('.line-text').first()).toHaveText('访谈第1598段')
  const find = page.locator('.reader-search input')
  await find.fill('访谈第0段')
  await find.press('Enter')
  await expect(page.locator('.current .line-text')).toHaveText('访谈第0段')
  expect(await page.locator('.line-text').count()).toBeLessThan(50)
  for (const [width, height] of [[1440, 740], [1440, 510], [390, 740]]) {
    await page.setViewportSize({ width, height })
    const sheet = width === 390 || height === 510
    if (sheet) await page.locator('.reading-pane .details-link').click()
    if (width === 390) {
      await page.locator('#panel-raw summary').click()
    } else {
      await page.locator('#tab-raw').click()
      await expect(page.locator('.speaker-jump').first()).toBeHidden()
    }
    const bounds = () => page.locator('.inspector-heading,.delivery').evaluateAll(nodes =>
      nodes.map(el => el.getBoundingClientRect().y))
    const before = await bounds()
    await expect(page.locator('.inspector .json-pre')).toBeVisible()
    expect(await page.locator('.reader-tools').evaluate(el => {
      el.scrollTop = 700
      return el.scrollTop
    })).toBeGreaterThan(0)
    expect(await bounds()).toEqual(before)
    await expect(page.locator('.export-trigger')).toBeInViewport({ ratio: 1 })
    await page.locator('.import-trigger').click()
    await expect(page.locator('#reuse-file')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.locator('.inspector')).toBeVisible()
    if (sheet) await page.locator('.inspector .details-link').click()
  }
})

test('列表说明默认收起，提示不改变勾选，Esc 只收起当前层', async ({ page, fixture }) => {
  await visit(page, fixture, example, { audio_events: [{ label: '风声', start_ms: 500, end_ms: 850 }] })
  await page.locator('.filter-trigger').click()
  const dialog = page.getByRole('dialog')
  const help = dialog.locator('.events-toggle [data-help=reader-filter]')
  const tooltip = dialog.getByRole('tooltip')
  await expect(tooltip).toBeHidden()
  await help.hover()
  await expect(tooltip).toContainText('原始顺序')
  await help.click()
  await expect(dialog.locator('input[type=checkbox]')).toBeChecked()
  await page.keyboard.press('Escape')
  await expect(tooltip).toBeHidden()
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
})

test('词时间警告带有可读标签和解释，原始数据与实际覆盖率保留', async ({ page, fixture }) => {
  await visit(page, fixture, example, { warnings: ['with_words', 'diarize', 'other_option'] })
  const tags = page.locator('#panel-info .warning-tag')
  await expect(tags).toHaveCount(3)
  await expect(tags.first()).toContainText('词时间不完整')
  expect(await tags.first().innerText()).not.toContain('with_words')
  await expect(page.locator('.coverage dd').first()).toHaveText('1 / 3')
  // 提交按钮的位置可能变成另一条警告，先移开鼠标再单独验证键盘焦点。
  await page.mouse.move(0, 0)
  await tags.first().locator('button').focus()
  await expect(page.getByRole('tooltip')).toContainText('with_words')
  await expect(page.getByRole('tooltip')).toContainText('起止时间')
  await page.keyboard.press('Escape')
  await expect(tags.nth(1)).toContainText('说话人分离不完整')
  await expect(tags.last()).toContainText('other_option')
  await page.locator('#tab-raw').click()
  expect(JSON.parse(await page.locator('.json-pre').innerText()).result.warnings).toEqual(['with_words', 'diarize', 'other_option'])
})

test('每段都有词时间时，服务的参数提示不会被误报成词时间缺失', async ({ page, fixture }) => {
  await visit(page, fixture, [example[1]], { warnings: ['with_words'] })
  await expect(page.locator('.coverage dd').first()).toHaveText('1 / 1')
  await expect(page.locator('.warning-tag')).toContainText('词时间设置受限')
  await expect(page.locator('.inspector-heading')).not.toContainText('按句回听')
})

test('树形按需展开长数组，切换视图和复制始终使用完整原始稿件', async ({ page, fixture }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async value => { window.copied = value } } })
  })
  const segments = Array.from({ length: 1001 }, (_, index) => ({
    start: index, end: index + 1, text: '原稿第' + index + '段', speaker: index % 2 ? 'A' : 'B',
  }))
  const metadata = { safe: '<b>保留原文</b>', empty: null, quiet: false, duration: 0 }
  await visit(page, fixture, segments, { metadata })
  await page.locator('.line-text').first().press('F2')
  await page.locator('#line-edit').fill('修改后的句子')
  await page.locator('#save-edit').click()
  await page.locator('.filter-trigger').click()
  await expect(page.getByRole('tooltip')).toBeHidden()
  await page.locator('#reader-speaker').selectOption('A')
  await page.keyboard.press('Escape')
  await page.locator('.sort-order').click()
  await page.locator('#tab-raw').click()
  const pre = page.locator('.json-pre')
  const viewer = page.locator('.json-viewer')
  const text = await pre.textContent()
  const open = label => viewer.locator('summary').filter({ hasText: label }).first().click()
  await viewer.getByRole('button', { name: '树形' }).click()
  await expect(pre).toHaveCount(0)
  await expect(viewer.locator('summary')).toHaveCount(1)
  await open('result')
  await open('metadata')
  const leaves = viewer.locator('.json-leaf')
  await expect(leaves).toContainText(['safe: "<b>保留原文</b>"', 'empty: null', 'quiet: false', 'duration: 0'])
  await expect(viewer.locator('b')).toHaveCount(0)
  await open('segments')
  await expect(viewer.locator('.json-pages')).toContainText('1–50 / 1001')
  expect(await viewer.locator('summary').count()).toBeLessThan(60)
  await viewer.getByRole('button', { name: '下一页' }).click()
  await open('[50]')
  await expect(viewer).toContainText('原稿第50段')
  await viewer.locator('.copy-json').click()
  await expect(viewer.locator('.copy-json')).toContainText('已复制')
  expect(await page.evaluate(() => window.copied)).toBe(text)
  expect(JSON.parse(text).result).toEqual({ segments, metadata })
  await viewer.getByRole('button', { name: '文本', exact: true }).click()
  await expect(pre).toBeVisible()
  await viewer.getByRole('button', { name: '树形' }).click()
  await expect(viewer.getByText(/原稿第50段/)).toBeVisible()
  await open('segments')
  await expect(viewer.locator('.json-pages')).toHaveCount(0)
  expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
})

for (const legacy of [true, false]) {
  test('手机上复制完整 JSON，' + (legacy ? 'HTTP 兼容复制保留展开项' : '权限被拒绝时保留选区'), async ({ page, fixture }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.addInitScript(legacy => {
      Object.defineProperty(navigator, 'clipboard', { value: legacy ? undefined : {
        writeText: () => Promise.reject(new Error('denied')),
      } })
      document.execCommand = action => {
        window.copied = document.activeElement.value
        return action === 'copy'
      }
    }, legacy)
    await visit(page, fixture, example)
    await page.locator('.reading-pane .details-link').click()
    await page.locator('#panel-raw > details > summary').click()
    const raw = await page.locator('.json-pre').textContent()
    await page.locator('.json-mode button').last().click()
    await page.locator('.json-branch summary').first().click()
    await expect(page.locator('.json-branch summary').filter({ hasText: 'segments' })).toBeVisible()
    await page.locator('.copy-json').click()
    if (legacy) {
      await expect(page.locator('.copy-json')).toContainText('已复制')
      expect(await page.evaluate(() => window.copied)).toBe(raw)
      await expect(page.locator('.json-manual')).toHaveCount(0)
      await expect(page.locator('.json-branch summary').filter({ hasText: 'segments' })).toBeVisible()
    } else {
      const manual = page.locator('.json-manual textarea')
      await expect(manual).toBeFocused()
      expect(await manual.evaluate(el => el.value.slice(el.selectionStart, el.selectionEnd))).toBe(raw)
      expect(await page.evaluate(() => window.copied)).toBeUndefined()
      await expect(page.locator('.copy-json')).not.toContainText('已复制')
    }
    await expect(page.locator('.export-trigger')).toBeInViewport()
  })
}

test('稿件事件、场景分数与详情统计共用颜色，折叠后仍保留原始事件', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1540, height: 840 })
  await visit(page, fixture, example, {
    audio_events: [{ label: 'Music', start_ms: 20, end_ms: 650, confidence: .45 },
      { label: 'Music', start_ms: 660, end_ms: 900, confidence: .81 }],
    scene_timeline: [{ label: 'speech', start_ms: 5100, end_ms: 6120, confidence: .84,
      scene_scores: { speech: .76, singing: 0, music: .15 } }],
  })
  const events = page.locator('.event-row')
  await expect(events.locator('.scene-music .event-label')).toHaveText(['Music', 'Music'])
  await expect(events.locator('.scene-speech .event-label')).toHaveText('语音')
  const scores = page.locator('.event-scores')
  await expect(scores).toHaveCount(0)
  const toggle = page.locator('.events-cell .score-toggle')
  await expect(toggle).toHaveCount(1)
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(scores.locator('.score-line > :first-child')).toHaveText(['语音', '歌唱', '音乐'])
  await expect(scores.locator('.score-line > :last-child')).toHaveText(['76%', '0%', '15%'])
  await expect(scores.locator('.scene-badge')).toHaveCount(0)
  expect(await page.locator('audio').evaluate(el => el.currentTime)).toBe(0)
  await toggle.click()
  await expect(scores).toHaveCount(0)
  await expect(events.locator('.event-conf')).toHaveText(['45%', '81%', '84%'])
  const colors = await events.locator('.scene-badge').evaluateAll(nodes => nodes.map(el => getComputedStyle(el).backgroundColor))
  expect(colors[0]).not.toBe(colors[2])
  await expect(page.locator('.event-summary .scene-music')).toHaveCSS('background-color', colors[0])
  await page.locator('.filter-trigger').click()
  await page.getByLabel('显示事件和场景').uncheck()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  await expect(events).toHaveCount(0)
  await expect(page.locator('.event-summary .scene-music')).toHaveText('Music · 2')
  await expect(page.locator('.event-summary .scene-speech')).toHaveText('语音 · 1')
})

test('窄屏选中行铺满列表，分项展开占满事件区且不触发回听', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await visit(page, fixture, example, { scene_timeline: [
    { label: 'singing', start_ms: 500, confidence: .45, scene_scores: { speech: .03, singing: .79, music: .14 } },
  ] })
  const item = page.locator('.current .scene-entry')
  await expect(item.locator('.scene-badge')).toHaveCount(1)
  await expect(item.locator('.event-label')).toHaveText('歌唱')
  await expect(item.locator('.event-conf')).toHaveText('45%')
  await item.locator('.score-toggle').press('Enter')
  await expect(item.locator('.score-line > :last-child')).toHaveText(['3%', '79%', '14%'])
  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: 824 })
    expect(await item.evaluate(el => {
      const row = el.closest('.reader-row')
      const list = row.closest('.timeline')
      const cell = el.parentElement
      const inner = cell.clientWidth - parseFloat(getComputedStyle(cell).paddingInline) * 2
      return [Math.abs(list.clientWidth - row.offsetWidth), list.offsetWidth - list.clientWidth,
        Math.abs(el.offsetWidth - inner), Math.abs(el.clientWidth - el.querySelector('.event-scores').offsetWidth),
        list.scrollWidth - list.clientWidth]
    })).toEqual([0, 0, 0, 0, 0])
  }
  expect(await page.locator('audio').evaluate(el => el.currentTime)).toBe(0)
  await item.locator('.event-row').click()
  expect(await page.locator('audio').evaluate(el => el.currentTime)).toBe(.5)
})
