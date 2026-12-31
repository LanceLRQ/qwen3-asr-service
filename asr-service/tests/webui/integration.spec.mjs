import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { test, expect, audio, url } from './fixtures/mock.mjs'
import { live, visit, handshake } from './fixtures/live.mjs'

test.use({ locale: 'zh-CN' })

const topic = '[data-panel=examples]'
const codeField = '#request-code'
const key = 'credential-fixture'
const file = { ...audio, name: 'private audio; $(x).wav' }
const raw = { task_id: 'private-id', status: 'completed', wav_name: file.name,
  result: { segments: [{ speaker: 'A', speaker_name: 'private person', text: 'private transcript', start: 0, end: 1 }] } }
const forbidden = /credential-fixture|private[- ]|token=|https?:\/\/upstream|\/sensitive\/|Bearer sample-only/

function pythonOptions(source) {
  // 只检查 Python 源码的语法和 JSON 实参，不运行任何生成的客户端。
  execFileSync('python3', ['-I', '-B', '-c', 'import ast,sys; ast.parse(sys.stdin.read())'], { input: source })
  return JSON.parse(JSON.parse(source.match(/^options = json.loads\((.+)\)$/m)[1]))
}

async function openExamples(page, fixture) {
  expect(fixture.calls.some(p => /examples\.js|\/snippets\//.test(p))).toBe(false)
  await page.getByRole('tab', { name: '接入示例' }).or(page.locator(topic + ' > summary:visible')).click()
  await expect(page.locator(codeField)).toBeVisible()
  return page.locator(codeField)
}

test('离线接入示例保留 ITN 开关并说明已省略业务提示', async ({ page, fixture }) => {
  Object.assign(fixture.caps.features, { context: { native: true }, hotwords: { auxiliary: 'context' },
    itn: { auxiliary: 'wetext' } })
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: raw.task_id } }
    if (path === '/v2/tasks/' + raw.task_id) return { json: raw }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(file)
  await page.locator('[name=language]').fill('zh')
  await page.locator('#enhancements summary').click()
  await page.locator('[name=with_itn]').check()
  await page.locator('[name=context]').fill('内部调度场景')
  await page.locator('[name=hotwords]').fill('内部线路甲\n内部线路乙')
  await page.locator('#submit-file').click()
  const code = await openExamples(page, fixture)
  const curl = await code.inputValue()
  expect(curl).toContain("--form-string 'with_itn=true'")
  expect(curl).not.toMatch(/内部|hotwords=|context=/)
  await expect(page.locator(topic)).toContainText(/省略.*场景提示.*热词/)
  await page.getByLabel('示例语言').selectOption('python')
  await expect(code).toHaveValue(/import httpx/)
  expect(pythonOptions(await code.inputValue())).toEqual({ language: 'zh', with_itn: 'true' })
})

test('CRLF 接入示例保留表单的省略、false、0 和引号，凭据和私有数据不入代码', async ({ page, fixture }) => {
  const submitted = []
  fixture.crlfSnippets = true
  Object.assign(fixture.caps, { speaker_identification: true, word_timestamps: true, compat: { openai: true, dashscope: false } })
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') {
      submitted.push(Object.fromEntries([...req.postDataBuffer().toString().matchAll(/name="(\w+)"\r\n\r\n([^\r]*)/g)].map(m => [m[1], m[2]])))
      return { json: { task_id: raw.task_id } }
    }
    if (path === '/v2/tasks/' + raw.task_id) return { json: raw }
  }
  await page.addInitScript(key => {
    sessionStorage.setItem('asr_api_key', key)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
  }, key)
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(file)
  const language = 'zh\' " $& $HOME ; \\'
  await page.locator('[name=language]').fill(language)
  await page.locator('#advanced summary').click()
  await page.locator('[name=withWords]').selectOption({ label: '关闭' })
  await page.locator('#identify-speakers').check()
  await page.locator('[name=speaker_id_margin]').fill('0')
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toContainText('private transcript')
  const code = await openExamples(page, fixture)
  const curl = await code.inputValue()
  // textarea 会自动统一换行，剪贴板才是复制给调用方的原文。
  await page.locator('#copy-code').click()
  expect(await page.evaluate(() => window.copied)).toBe(curl)
  expect(curl).not.toContain('\r')
  execFileSync('bash', ['-n'], { input: curl })
  expect(curl).not.toMatch(forbidden)
  expect(curl).toContain("language=zh'\"'\"'")
  expect(curl).toContain("--form-string 'with_words=false'")
  expect(curl).toContain("--form-string 'speaker_id_margin=0'")
  expect(curl).toContain('ASR_API_KEY')
  expect(curl).toContain('/v2/tasks/')
  expect(curl.match(/-F "file=/g)).toHaveLength(1)
  await expect(page.locator(topic)).toContainText('OpenAI')
  await expect(page.locator(topic)).not.toContainText('DashScope')
  await page.getByLabel('示例语言').selectOption('python')
  await expect(code).toHaveValue(/import httpx/)
  const py = await code.inputValue()
  expect(py).not.toMatch(forbidden)
  expect(py).toContain('route = "asr"')
  expect(py).toContain('ASR_API_KEY')
  expect(py.match(/client\.post/g)).toHaveLength(1)
  expect(pythonOptions(py)).toEqual(submitted[0])
  await page.locator('#sync-example').check()
  await expect(code).toHaveValue(/route = "asr\/sync"/)
  const sync = await code.inputValue()
  expect(sync).not.toMatch(/\/tasks\/|task_id/)
  expect(pythonOptions(sync)).toEqual(submitted[0])
  expect(submitted).toHaveLength(1)
})

test('CRLF 模板只标注不读任务，按需切换 Python 示例', async ({ page, fixture }) => {
  fixture.crlfSnippets = true
  fixture.caps.audio_tagging = true
  fixture.respond = path => path === '/v2/audio/tag' ? { json: { audio_events: [] } } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(file)
  await page.locator('#purpose').selectOption('events')
  await page.getByLabel('包含场景时间线').uncheck()
  await page.locator('#submit-file').click()
  const code = await openExamples(page, fixture)
  const curl = await code.inputValue()
  expect(curl).toContain('route=audio/tag')
  expect(curl).not.toMatch(/\/tasks\/|task_id/)
  execFileSync('bash', ['-n'], { input: curl })
  await page.getByLabel('示例语言').selectOption('python')
  await expect(code).toHaveValue(/route = "audio\/tag"/)
  const tag = await code.inputValue()
  expect(pythonOptions(tag)).toEqual({ with_scene: 'false' })
  expect(tag).not.toMatch(/\/tasks\/|task_id/)
  await expect(page.locator('#sync-example')).toHaveCount(0)
  expect(fixture.calls.filter(p => p.startsWith('/v2/tasks'))).toEqual([])
})

test('历史无快照时仅有通用参数，可独立重试加载失败的示例', async ({ page, fixture }) => {
  fixture.respond = path => path === '/v2/tasks' ? { json: { tasks: [raw] } } :
    path.endsWith('/private-id') ? { json: raw } : null
  await page.route('**/examples.js', route => route.abort(), { times: 1 })
  await page.goto(url)
  await page.getByText('服务任务', { exact: true }).click()
  await page.locator('.task-row').click()
  await page.getByRole('tab', { name: '接入示例' }).or(page.locator(topic + ' > summary:visible')).click()
  await page.getByText('加载失败，点击重试').click()
  await expect(page.locator(topic)).toContainText('通用示例')
  await expect(page.locator(codeField)).toHaveValue(/route=asr/)
  expect(await page.locator(codeField).inputValue()).not.toMatch(forbidden)
  await expect(page.locator('.reader')).toContainText('private transcript')
  expect(fixture.calls.filter(p => p === '/v2/asr')).toEqual([])
})

for (const stream of [live, { enabled: true, backend: 'vllm-native', language_hint: true, chunk_size_tunable: true }]) {
  test(stream.backend + ' WS 示例只用 start 快照，包含并发收发和正常结束判断', async ({ page, fixture }) => {
    await visit(page, fixture, stream)
    await page.locator('.side-col summary').click()
    if (stream.chunk_size_tunable) {
      const chunk = page.locator('.adv-field').filter({ hasText: '解码块长' }).locator('input')
      await chunk.fill('5')
      await chunk.blur()
    } else {
      await page.locator('[name=diarize]').selectOption({ label: '关闭' })
    }
    await page.locator('#micStart').click()
    await handshake(page, 0, stream)
    await expect(page.locator('.status-pill')).toContainText('录音中')
    await page.evaluate(() => window.sockets[0].emit({ type: 'final', seg_id: 0, text: 'private transcript' }))
    await page.locator('#micStop').click()
    await expect.poll(() => page.evaluate(() => window.stats.sent.at(-1)?.type)).toBe('stop')
    await page.evaluate(() => window.sockets[0].emit({ type: 'session.closed', reason: 'end' }))
    const code = await openExamples(page, fixture)
    const source = await code.inputValue()
    expect(source).not.toMatch(forbidden)
    expect(source).toContain('except InvalidStatus')
    expect(source).toContain('ASR_API_KEY, ASR_URL, /v2/asr/stream, service readiness and session limits')
    expect(source).toContain('session.created')
    expect(source).toContain('audio.readframes')
    expect(source).toContain('session.closed')
    expect(source).toContain('event.get("fatal")')
    expect(source.indexOf('session.created')).toBeLessThan(source.indexOf('"type": "start"'))
    expect(source.match(/"type":"stop"/g)).toHaveLength(1)
    const start = await page.evaluate(() => window.stats.sent[0])
    expect(pythonOptions(source)).toEqual(stream.chunk_size_tunable ? { chunk_size_sec: 5 } : { diarize: false })
    expect({ type: 'start', audio_fs: 16000, wav_name: 'stream', ...pythonOptions(source) }).toEqual(start)
    await expect(page.locator('#sync-example')).toHaveCount(0)
  })
}

test('诊断预览、剪贴板和下载使用同一白名单，不含注入内容', async ({ page, fixture }) => {
  const privateText = 'private person /sensitive/config.yaml https://upstream.example?token=credential-fixture Authorization: Bearer sample-only'
  fixture.caps.backend = privateText
  fixture.caps.private = privateText
  fixture.caps.stream = { enabled: false, backend: privateText, partial_results: privateText }
  fixture.respond = path => {
    if (path === '/v2/health') return { json: {
      status: 'ready', version: privateText, config_file: privateText, asr_backend: privateText,
    } }
    if (path === '/v2/asr') return { status: 502, json: { detail: privateText, text: raw.result } }
  }
  await page.addInitScript(key => {
    sessionStorage.setItem('asr_api_key', key)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
  }, key)
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(file)
  await page.locator('#submit-file').click()
  await expect(page.locator('main')).toContainText('提交结果未知')
  await page.locator('.svc-host').click()
  expect(fixture.calls.some(p => p.endsWith('/diagnostics.js'))).toBe(false)
  await page.locator('[data-panel=diagnostics] summary').click()
  const field = page.locator('#diagnostic-json')
  await expect(field).toHaveValue(/HTTP_502/)
  const report = await field.inputValue()
  expect(report).not.toMatch(forbidden)
  expect(JSON.parse(report)).not.toHaveProperty('service')
  expect(JSON.parse(report)).not.toHaveProperty('stream_partial_results')
  expect(JSON.parse(report).mode).toBe('standard')
  await expect(page.getByRole('dialog')).not.toContainText('private person')
  await expect(page.getByRole('dialog')).toContainText('上游请求失败')
  await page.locator('#copy-diagnostics').click()
  expect(await page.evaluate(() => window.copied)).toBe(report)
  await page.route('**/export.js', route => route.abort(), { times: 1 })
  const save = page.locator('#save-diagnostics')
  await save.click()
  await expect(page.getByRole('dialog')).toContainText('下载失败')
  await expect(field).toHaveValue(report)
  const [fileOut] = await Promise.all([
    page.waitForEvent('download'), page.waitForRequest(/\/export\.js\?retry=1$/), save.click(),
  ])
  expect(readFileSync(await fileOut.path(), 'utf8')).toBe(report)
  await expect(page.getByRole('dialog')).not.toContainText('下载失败')
  await page.getByRole('dialog').getByText('重新检查').click()
  await expect.poll(() => fixture.calls.filter(p => p === '/v2/health').length).toBe(2)
})

for (const lang of ['zh', 'en']) {
  test('断开 API 时打开随包帮助与示例 ' + lang, async ({ page, fixture }) => {
    await page.addInitScript(language => {
      if (!localStorage.getItem('asr_lang')) localStorage.setItem('asr_lang', language)
    }, lang)
    fixture.respond = path => path.startsWith('/v2/') ? { status: 503, json: {} } : null
    await page.goto(url + '/docs')
    await expect(page.locator('.help-topics a')).toHaveCount(4)
    await expect(page).toHaveURL(url + (lang === 'zh' ? '/docs/readme_zh' : '/docs'))
    await expect(page.locator('.markdown-body')).toContainText(lang === 'zh' ? 'Qwen3-ASR 服务' : 'Qwen3-ASR Service')
    expect(await page.evaluate(() => localStorage.getItem('asr_lang'))).toBe(lang)
    await expect(page.locator('.help-topics a').first()).toHaveAttribute('href', lang === 'zh' ?
      '/web-ui/docs/webui#第一次转写' : '/web-ui/docs/webui_en#first-transcription')
    expect(fixture.calls.some(p => /examples\.js|\/snippets\//.test(p))).toBe(false)
    await page.locator('.help-tabs [href="#examples"]').click()
    await expect(page.locator(codeField)).toHaveValue(/ASR_API_KEY/)
    expect(fixture.calls.some(p => /\/v2\/(tasks|speakers|asr)/.test(p))).toBe(false)
    expect(fixture.calls.filter(p => p.includes('/assets/')).every(p => /\/assets\/v\/[a-f0-9]{16}\//.test(p))).toBe(true)
    await expect(page.locator('#web-boot')).toHaveCount(0)
    const explicit = url + (lang === 'zh' ? '/docs/readme' : '/docs/readme_zh')
    await page.goto(explicit)
    await expect(page.locator('.help-topics a')).toHaveCount(4)
    await expect(page).toHaveURL(explicit)
    await expect(page.locator('html')).toHaveAttribute('lang', lang === 'zh' ? 'en' : 'zh-CN')
    await expect(page.locator('.markdown-body')).toContainText(lang === 'zh' ? 'Qwen3-ASR Service' : 'Qwen3-ASR 服务')
  })
}

test('项目主页可离线复制地址、指令、完整 Skill，拒绝写剪贴板时可手动复制', async ({ page, fixture }) => {
  fixture.skill = '---\nname: qwen3-asr-service\n---\nUse &lt;file&gt; and {{ text }}.\n'
  await page.addInitScript(() => {
    localStorage.setItem('asr_lang', 'zh')
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
      writeText: async text => { window.copied = text },
    } })
  })
  await page.goto(url + '/docs/readme_zh')
  const box = page.locator('.help-skill')
  const input = box.locator('textarea')
  const address = await box.locator('h2 a').getAttribute('href')
  await expect(box.locator('[download]')).toHaveCount(0)
  await expect(input).toHaveValue(address)
  await box.getByRole('button', { name: '复制地址' }).click()
  await expect.poll(() => page.evaluate(() => window.copied)).toBe(address)
  await page.setViewportSize({ width: 320, height: 660 })
  expect(await input.evaluate(el => el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth)).toBe(true)
  await box.getByText('指令', { exact: true }).click()
  await box.getByRole('button', { name: '复制指令' }).click()
  await expect.poll(() => page.evaluate(() => window.copied)).toBe('请使用 ' + address)
  await page.locator('.help-tabs [href="#project"]').click()
  await box.getByText('全文', { exact: true }).click()
  const raw = '---\nname: qwen3-asr-service\n---\nUse <file> and {{ text }}.\n'
  await box.getByRole('button', { name: '复制全文' }).click()
  await expect.poll(() => page.evaluate(() => window.copied)).toBe(raw)
  await page.evaluate(() => { navigator.clipboard.writeText = async () => { throw Error('denied') } })
  await box.getByRole('button', { name: '复制全文' }).click()
  await expect(box.getByRole('status')).toContainText('手动复制')
  expect(await input.evaluate(el => el.value.slice(el.selectionStart, el.selectionEnd))).toBe(raw)
  await page.goto(url + '/docs/deployment')
  await expect(page.locator('.markdown-body')).toBeVisible()
  await expect(box).toHaveCount(0)
})

for (const lang of ['zh', 'en']) {
  test('完整 Skill 可选择日常指令并下载，' + lang, async ({ page, fixture }) => {
    fixture.skillPackage = true
    await page.addInitScript(value => {
      localStorage.setItem('asr_lang', value)
      Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
    }, lang)
    await page.setViewportSize({ width: 320, height: 700 })
    const zh = lang === 'zh'
    await page.goto(url + (zh ? '/docs/readme_zh' : '/docs/readme'))
    const box = page.locator('.help-skill')
    await expect(box.locator('[download]')).toHaveAttribute('href', '/web-ui/skill.zip')
    await expect(box.locator('.actions a').first()).toHaveAttribute('href', '/web-ui/docs/skill' + (zh ? '' : '_en'))
    await box.getByRole('button', { name: zh ? '指令' : 'Prompt', exact: true }).click()
    for (const id of ['batch', 'video', 'speakers', 'events', 'history']) {
      await box.getByRole('combobox').selectOption(id)
      const prompt = await box.locator('textarea').inputValue()
      expect(prompt).toContain('$qwen3-asr-service')
      expect(prompt).not.toContain('review.wav')
      await box.getByRole('button', { name: zh ? '复制指令' : 'Copy Prompt' }).click()
      await expect.poll(() => page.evaluate(() => window.copied)).toBe(prompt)
    }
    expect(await box.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
  })
}

test('页面入口不可用时显示重载入口，恢复后正常加载', async ({ page, fixture }) => {
  await page.route('**/offline.js', route => route.abort(), { times: 1 })
  await page.goto(url)
  await expect(page.locator('#web-boot')).toContainText('刷新重试')
  await page.reload()
  await expect(page.locator('.drop')).toBeVisible()
  await expect(page.locator('#web-boot')).toHaveCount(0)
})

test('文档目录可搜索且能在手机收起，帮助入口支持浏览器导航和切换接入方式', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1440, height: 770 })
  await page.goto(url + '/docs/readme_zh')
  await expect(page.locator('.help-topics')).toBeVisible()
  const input = page.locator('.docs-index input')
  await input.fill('配置')
  await expect(page.locator('.docs-sidebar a:visible')).toHaveText(['配置文档'])
  await input.fill('不存在的文档')
  await expect(page.locator('.docs-index [role=status]')).toBeVisible()
  await page.locator('.help-tabs [href="#project"]').click()
  await expect(page.locator('.markdown-body')).toBeVisible()
  await page.goBack()
  await expect(page.locator('.help-topics')).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('.docs-menu').click()
  await expect(input).toHaveValue('')
  await expect(page.locator('.docs-sidebar a:visible')).toHaveCount(6)
  await input.fill('部署')
  await expect(page.locator('.docs-sidebar a:visible')).toHaveText(['部署指南'])
  await page.locator('.docs-index .iconbtn').click()
  await expect(input).toBeHidden()
  await page.locator('.help-tabs [href="#examples"]').click()
  await page.locator('.help-examples select').first().selectOption('live')
  await expect(page.locator(codeField)).toHaveValue(/asr\/stream/)
  await page.locator('.help-examples select').first().selectOption('events')
  await expect(page.locator(codeField)).toHaveValue(/audio\/tag/)
  await page.reload()
  await expect(page.locator(codeField)).toHaveValue(/ASR_API_KEY/)
  expect(fixture.calls).not.toContain('/v2/asr')
})
