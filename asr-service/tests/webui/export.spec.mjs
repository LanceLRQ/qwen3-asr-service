import { readFileSync } from 'node:fs'
import { test, expect, url } from './fixtures/mock.mjs'

const cases = JSON.parse(readFileSync(new URL('fixtures/subtitles.json', import.meta.url), 'utf8'))

test.beforeEach(async ({ page, fixture }) => {
  await page.goto(url)
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  expect(fixture.calls.some(path => path.endsWith('/export.js'))).toBe(false)
  await page.evaluate(async () => { window.exporter = await import('/web-ui/assets/export.js') })
})

test('兼容层共用字幕样例，断开 API 后就地生成并下载 UTF-8', async ({ page, fixture }) => {
  fixture.respond = () => ({ status: 503, json: { detail: 'offline' } })
  const before = fixture.calls.length
  for (const { name, segments, srt, vtt } of cases) {
    const actual = await page.evaluate(segments => {
      const rows = segments.map(({ start, end, text }) => ({ start: start * 1000, end: end * 1000, text }))
      const { renderExport } = window.exporter
      return [renderExport('srt', { rows }), renderExport('vtt', { rows })]
    }, segments)
    expect(actual, name).toEqual([srt, vtt])
  }
  const [download] = await Promise.all([page.waitForEvent('download'), page.evaluate(text => {
    const { downloadFile, exportName } = window.exporter
    const revoke = URL.revokeObjectURL
    window.released = []
    URL.revokeObjectURL = url => { window.released.push(url); revoke.call(URL, url) }
    downloadFile(exportName('../会议?.wav', 'task-2', true, 'srt'), text, 'srt')
  }, cases[0].srt)])
  expect(download.suggestedFilename()).toBe('会议_-task-2-edited.srt')
  expect(readFileSync(await download.path())).toEqual(Buffer.from(cases[0].srt, 'utf8'))
  await expect.poll(() => page.evaluate(() => window.released)).toEqual([download.url()])
  expect(fixture.calls.slice(before)).toEqual([])
})

test('无效段一次列出段号与原因，TXT 仍可保留所有段', async ({ page, fixture }) => {
  const result = await page.evaluate(() => {
    const { renderExport } = window.exporter
    const rows = [[0, 1], [null, 2], [2, null], [-1, 4], [4, Infinity], [5, 4], [6, 6], [6.1, 6.4], [8, 10], [7, 10]]
      .map(([start, end], i) => ({ start, end, text: String(i + 1) }))
    rows.push({ start: 11, end: 12, text: '上\n\n下' }, { start: 12, end: 13, label: 'A', text: ' ' })
    const issues = []
    for (const [format, lang] of [['srt', 'zh'], ['vtt', 'en']]) {
      try { renderExport(format, { rows, lang }) } catch (error) { issues.push(error.issues) }
    }
    return { issues, txt: renderExport('txt', { rows }) }
  })
  expect(result.issues).toHaveLength(2)
  for (const [i, issues] of result.issues.entries()) {
    expect(issues.map(issue => issue.index)).toEqual([2, 3, 4, 5, 6, 7, 8, 10, 11, 12])
    for (const { reason } of issues) expect(reason).toMatch(i ? /[A-Za-z]/ : /[\u4e00-\u9fff]/)
    expect(issues.find(issue => issue.index === 8).reason).toContain(i ? 'rounding' : '舍入')
  }
  expect(result.txt).toBe('1\n2\n3\n4\n5\n6\n7\n8\n9\n10\n上\n\n下\nA:  ')
})

test('部分稿保留失败时间与说话人，原始 JSON 不混入草稿', async ({ page, fixture }) => {
  const result = await page.evaluate(() => {
    const { renderExport, exportName } = window.exporter
    const raw = { task_id: 'a', result: { full_text: '原稿', speakers: [{ label: 'A', speaker_id: 'id' }] } }
    const rows = [
      { start: 0, end: 1000, label: '主持人', text: 'A & <B> --> C' },
      { start: 1000, end: 2000, failed: true, text: '[识别失败]' },
      { start: 2000, end: 3000, text: '第一行\r\n第二行' },
    ]
    const data = { raw, rows, partial: true }
    return {
      txt: renderExport('txt', data), srt: renderExport('srt', data),
      vtt: renderExport('vtt', { ...data, lang: 'en' }), json: renderExport('json', data),
      names: [exportName('会议.wav', 'a', false, 'txt'), exportName('会议.wav', 'b', true, 'json')],
    }
  })
  expect(result.txt).toBe('[部分结果]\n主持人: A & <B> --> C\n[00:00:01.000 – 00:00:02.000] [识别失败]\n第一行\r\n第二行')
  expect(result.srt).toContain('[部分结果]\n主持人: A & <B> --> C\n\n2\n00:00:01,000 --> 00:00:02,000\n[识别失败]')
  expect(result.vtt).toContain('[Partial result]\n主持人: A &amp; &lt;B&gt; --&gt; C')
  expect(result.vtt).toContain('第一行\n第二行\n')
  expect(JSON.parse(result.json)).toEqual({ task_id: 'a', result: { full_text: '原稿', speakers: [{ label: 'A', speaker_id: 'id' }] } })
  expect(result.names).toEqual(['会议-a-original.txt', '会议-b-raw.json'])
})

test('事件清单保留未知时间、零置信度与原始标签', async ({ page, fixture }) => {
  expect(await page.evaluate(() => {
    const { renderExport, clockText } = window.exporter
    const events = [{ start: 0, end: 4686, label: '音乐', confidence: 0 }, { start: 4686, end: null, label: 'Speech' }]
    return [renderExport('txt', { events }), clockText(4686, 2), clockText(59999, 0)]
  })).toEqual(['[00:00:00.000 – 00:00:04.686] 音乐 0\n[00:00:04.686 – --:--] Speech', '00:00:04.69', '00:01:00'])
})
