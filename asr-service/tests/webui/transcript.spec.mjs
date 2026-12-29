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
  const waiting = page.waitForEvent('download')
  await page.locator('[data-export="' + format + '"]').click()
  const result = await waiting
  const chunks = []
  for await (const chunk of await result.createReadStream()) chunks.push(chunk)
  return { name: result.suggestedFilename(), text: Buffer.concat(chunks).toString('utf8') }
}

for (const dependency of ['manuscript.js', 'reader-window.js']) {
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
  await page.locator('[data-export="vtt"]').click()
  await expect(page.locator('.export-issues')).toContainText('2')
  await expect(page.locator('.export-issues')).toContainText('缺少')
  expect((await download(page, 'txt')).text).toContain('没有时间')
})

test('空识别不给出虚构正文，仍能核对 JSON', async ({ page, fixture }) => {
  await visit(page, fixture, [])
  await expect(page.locator('.reader')).toContainText('没有检测到可转写的语音')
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
