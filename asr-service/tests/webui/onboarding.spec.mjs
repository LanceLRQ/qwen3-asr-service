import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })
test('后端离线时可以读示例和试听，不能真实提交', async ({ page, fixture }) => {
  fixture.respond = () => ({ status: 503, json: { detail: 'unavailable' } })
  await page.goto(url)
  await page.locator('#preview-example').click()
  await expect(page.locator('main')).toContainText('不代表当前服务能力')
  await expect(page.locator('main')).toContainText('Can we move the design review')
  expect(fixture.calls.filter(x => x.startsWith('/v2/') && !/health|capabilities/.test(x))).toEqual([])
  expect(fixture.calls.filter(x => x.includes('/example/review.wav'))).toHaveLength(1)
})

test('示例测试需确认，真实结果来自任务详情', async ({ page, fixture }) => {
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'demo' } }
    if (path === '/v2/tasks/demo') return { json: { task_id: 'demo', status: 'completed', result: { segments: [{ text: '服务返回' }] } } }
  }
  await page.goto(url)
  await page.locator('#try-example').click()
  expect(fixture.calls.includes('/v2/asr')).toBeFalsy()
  await page.getByRole('button', { name: '确认提交' }).click()
  await expect(page.locator('main')).toContainText('服务返回')
  await expect(page.locator('main')).not.toContainText('Can we move the design review')
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
})

for (const [purpose, expected] of [
  ['general', {}], ['meeting', { diarize: 'true' }], ['subtitles', { with_words: 'true' }], ['events', { with_scene: 'true' }],
]) {
  test(purpose + ' 仅发送本次用途的有效字段', async ({ page, fixture }) => {
    Object.assign(fixture.caps, { word_timestamps: true, speaker_identification: true, audio_tagging: true, scene: true })
    const path = purpose === 'events' ? '/v2/audio/tag' : '/v2/asr'
    let payload
    fixture.respond = (route, req) => {
      if (route !== path) return
      payload = req.postDataBuffer().toString()
      return { json: path.endsWith('/tag') ? { audio_events: [] } : { task_id: 'test' } }
    }
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#purpose').selectOption(purpose)
    expect(fixture.calls.includes(path)).toBeFalsy()
    await page.locator('#submit-file').click()
    await expect.poll(() => !!payload).toBe(true)
    const fields = Object.fromEntries([...payload.matchAll(/name="(\w+)"\r\n\r\n([^\r]*)/g)].map(([, key, value]) => [key, value]))
    expect(fields).toEqual(expected)
    if (purpose === 'events') {
      await expect(page.locator('main')).toContainText('未检测到声音事件')
      expect(fixture.calls.some(x => x.startsWith('/v2/tasks'))).toBeFalsy()
      await expect(page.locator('.recent')).toHaveCount(0)
    }
  })
}

test('分段时长和阈值边界，撤销身份识别后清空相关字段', async ({ page, fixture }) => {
  fixture.caps.speaker_identification = true
  let body
  fixture.respond = (path, request) => {
    if (path === '/v2/asr') body = request.postDataBuffer().toString()
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await page.locator('#speaker-id').check()
  for (const [field, values] of [
    ['max_segment', ['1', '30', '0', '31']],
    ['speaker_id_margin', ['0', '1', '-0.01', '1.01']],
    ['speaker_id_threshold', ['0', '1', '-0.01', '1.01']],
  ]) {
    const input = page.locator('[name="' + field + '"]')
    for (const [i, value] of values.entries()) {
      await input.fill(value)
      expect(await input.evaluate(node => node.checkValidity())).toBe(i < 2)
    }
    await input.fill(values[0])
  }
  await page.locator('select[name="diarize"]').selectOption({ label: '关闭' })
  await expect(page.locator('#identify-speakers')).toHaveCount(0)
  await page.locator('#submit-file').click()
  await expect.poll(() => !!body).toBe(true)
  expect(body).toContain('name="diarize"\r\n\r\nfalse')
  expect(body).not.toMatch(/speaker_id|identify_speakers/)
})

test('键盘能关闭服务面板并返回，系统深色跟随与减少动画', async ({ page, fixture }) => {
  await page.addInitScript(() => localStorage.setItem('asr_theme', 'auto'))
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await page.goto(url)
  await expect(page.locator('body')).toHaveClass(/dark/)
  const button = page.locator('.svc-host')
  await button.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(button).toBeFocused()
  expect(await button.evaluate(node => getComputedStyle(node).transitionDuration)).toBe('0s')
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(page.locator('body')).not.toHaveClass(/dark/)
  expect(fixture.calls.some(path => path.includes('/asr'))).toBeFalsy()
})

for (const [name, path] of Object.entries({ files: '', live: '/stream', speakers: '/speakers', help: '/docs' })) {
  for (const width of [390, 768, 1440]) {
    for (const lang of ['zh', 'en']) {
      for (const theme of ['light', 'dark']) {
        test([name, width, lang, theme].join('-'), async ({ page, fixture }, info) => {
          await page.setViewportSize({ width, height: 900 })
          await page.addInitScript(([language, color]) => {
            localStorage.setItem('asr_lang', language)
            localStorage.setItem('asr_theme', color)
          }, [lang, theme])
          await page.goto(url + path)
          await expect(page.locator('.svc-host.ok')).toBeVisible()
          if (name === 'help' && lang === 'zh') expect(fixture.calls).toContain('/web-ui/docs/readme_zh')
          expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
          await expect(page.locator('html')).toHaveAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en')
          const selector = { files: '.drop', live: '#micStart', speakers: '.library-refresh', help: '.help-topics a' }[name]
          const action = page.locator(selector).first()
          await expect(action).toBeVisible()
          await action.scrollIntoViewIfNeeded()
          const rect = await action.boundingBox()
          expect(rect.width).toBeGreaterThanOrEqual(44)
          expect(rect.height).toBeGreaterThanOrEqual(44)
          expect(rect.x).toBeGreaterThanOrEqual(0)
          expect(rect.x + rect.width).toBeLessThanOrEqual(width + 0.5)
          await page.evaluate(() => window.scrollTo(0, 0))
          const image = await page.screenshot({ animations: 'disabled' })
          await info.attach('first-screen', { body: image, contentType: 'image/png' })
        })
      }
    }
  }
}

test('缺少发布许可或素材时示例不可用，仍能自行选择文件', async ({ page, fixture }) => {
  fixture.example = false
  await page.goto(url)
  await expect(page.locator('#try-example')).toBeDisabled()
  await expect(page.locator('#preview-example')).toBeDisabled()
  await page.locator('#audio-input').setInputFiles(audio)
  await expect(page.locator('#submit-file')).toBeEnabled()
  expect(fixture.calls.some(x => x.includes('/example/') || x === '/v2/asr')).toBeFalsy()
})

test('服务撤销标注能力后明确切换用途，不会自动改发转写', async ({ page, fixture }) => {
  fixture.caps.audio_tagging = true
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#purpose').selectOption('events')
  fixture.caps.audio_tagging = false
  await page.locator('.svc-host').click()
  await page.getByRole('dialog').getByText('重新检查').click()
  await page.keyboard.press('Escape')
  await expect(page.locator('#submit-file')).toBeDisabled()
  await page.locator('#purpose').selectOption('general')
  await expect(page.locator('#submit-file')).toBeEnabled()
  expect(fixture.calls.some(x => x === '/v2/asr' || x === '/v2/audio/tag')).toBeFalsy()
})

for (const [purpose, feature] of [['events', 'audio_tagging'], ['meeting', 'speaker_labels']]) {
  test(purpose + ' 切批时能力消失，原批次保留用途并禁止提交', async ({ page, fixture }) => {
    fixture.caps[feature] = true
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#purpose').selectOption(purpose)
    await page.locator('#audio-input').setInputFiles({ ...audio, name: 'other.wav' })
    await expect(page.locator('#purpose')).toHaveValue('general')
    fixture.caps[feature] = false
    await page.locator('.svc-host').click()
    await page.getByRole('dialog').getByText('重新检查').click()
    await page.keyboard.press('Escape')
    await page.locator('[data-local="1"] .file-row').click()
    await expect(page.locator('#purpose')).toHaveValue(purpose)
    await expect(page.locator('.file-options')).toContainText(purpose === 'events' ? '声音事件不可用' : '未提供说话人分离')
    await expect(page.locator('#submit-file')).toBeDisabled()
    await page.locator('#purpose').selectOption('general')
    await expect(page.locator('#submit-file')).toBeEnabled()
    expect(fixture.calls.some(path => path === '/v2/asr' || path === '/v2/audio/tag')).toBe(false)
  })

  test(purpose + ' 批量提交 401 后只恢复文件和用途，不自动发送或沿用声纹授权', async ({ page, fixture }) => {
    Object.assign(fixture.caps, { audio_tagging: true, speaker_identification: true })
    const posts = []
    fixture.respond = (path, req) => {
      if (req.method() !== 'POST') return
      posts.push({ path, body: req.postDataBuffer().toString() })
      if (posts.length === 1) return { status: 401, json: {} }
      return { json: path.endsWith('/tag') ? { audio_events: [] } : { task_id: 'retry-' + posts.length } }
    }
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles([audio, { ...audio, name: 'next.wav' }])
    await page.locator('#purpose').selectOption(purpose)
    if (purpose === 'meeting') {
      await page.locator('#advanced summary').click()
      await page.locator('#identify-speakers').check()
      await page.locator('#speaker-id').check()
      await page.locator('[name=language]').fill('zh')
    }
    await page.locator('#submit-file').click()
    await page.locator('#access-key').fill('new-fixture-key')
    await page.getByRole('button', { name: '保存', exact: true }).click()
    await expect(page.locator('.batch-row').filter({ hasText: '待提交' })).toHaveCount(2)
    await expect(page.locator('#purpose')).toHaveValue(purpose)
    expect(posts).toHaveLength(1)
    if (purpose === 'meeting') {
      await expect(page.locator('#identify-speakers')).not.toBeChecked()
      await expect(page.locator('[name=language]')).toHaveValue('')
    }
    await page.locator('#submit-file').click()
    await expect.poll(() => posts.length).toBe(3)
    const path = purpose === 'events' ? '/v2/audio/tag' : '/v2/asr'
    expect(posts.map(post => post.path)).toEqual([path, path, path])
    for (const post of posts.slice(1)) {
      expect(post.body).not.toMatch(/identify_speakers|return_speaker_id|name="language"/)
      if (purpose === 'meeting') expect(post.body).toContain('name="diarize"\r\n\r\ntrue')
    }
  })
}

for (const [purpose, field, wire] of [['meeting', 'diarize', 'diarize'], ['subtitles', 'withWords', 'with_words']]) {
  test(purpose + ' 改回服务默认后，切批、失败重试及复制参数仍省略该字段', async ({ page, fixture }) => {
    fixture.caps.word_timestamps = true
    const posts = []
    fixture.respond = (path, request) => {
      if (path === '/v2/asr') {
        posts.push(request.postDataBuffer().toString())
        if (posts.length === 1) return { status: 422, json: {} }
        return { json: { task_id: 'copy-' + posts.length } }
      }
      if (path.startsWith('/v2/tasks/')) return { json: {
        task_id: path.split('/').pop(), status: 'completed', result: { full_text: '已识别' },
      } }
    }
    await page.goto(url)
    await expect(page.locator('.svc-host.ok')).toBeVisible()
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#purpose').selectOption(purpose)
    await page.locator('#advanced summary').click()
    const option = page.locator('select[name="' + field + '"]')
    await expect(option.locator('option:checked')).toHaveText('开启')
    await option.selectOption({ label: '服务默认' })
    await page.locator('#audio-input').setInputFiles({ ...audio, name: 'other.wav' })
    await page.locator('[data-local="1"] .file-row').click()
    for (let n = 1; n <= 3; n++) {
      if (n === 2) await page.getByText('保留文件，重新设置').click()
      if (n === 3) {
        const picker = page.waitForEvent('filechooser')
        await page.locator('.import-trigger').click()
        await page.locator('#reuse-file').click()
        await (await picker).setFiles({ ...audio, name: 'copy.wav' })
      }
      await expect(page.locator('#purpose')).toHaveValue(purpose)
      await expect(option.locator('option:checked')).toHaveText('服务默认')
      await page.locator('#submit-file').click()
      await expect.poll(() => posts.length).toBe(n)
      expect(posts.at(-1)).not.toContain('name="' + wire + '"')
    }
  })
}

test('未提交时主动更换凭据只保留各批文件和用途，含当前尚未切出的批次', async ({ page, fixture }) => {
  Object.assign(fixture.caps, { audio_tagging: true, speaker_identification: true })
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#purpose').selectOption('events')
  await page.locator('#audio-input').setInputFiles({ ...audio, name: 'meeting.wav' })
  await page.locator('#purpose').selectOption('meeting')
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await page.locator('#access-key').fill('new-fixture-key')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('#purpose')).toHaveValue('meeting')
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
  await page.locator('.batch-row .file-row').filter({ hasText: audio.name }).click()
  await expect(page.locator('#purpose')).toHaveValue('events')
  expect(fixture.calls.some(path => path === '/v2/asr' || path === '/v2/audio/tag')).toBe(false)
})

test('重试标注失败项时能力未知，恢复后只发原标注请求', async ({ page, fixture }) => {
  fixture.caps.audio_tagging = true
  let unknown = false
  fixture.respond = path => {
    if (unknown && path === '/v2/capabilities') return { status: 503, json: {} }
    if (path === '/v2/audio/tag') return { status: 503, json: {} }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#purpose').selectOption('events')
  await page.locator('#submit-file').click()
  await expect(page.getByText('保留文件，重新设置')).toBeVisible()
  unknown = true
  await page.locator('.svc-host').click()
  await page.getByRole('dialog').getByText('重新检查').click()
  await expect(page.getByRole('dialog')).toContainText('暂时无法确认服务能力')
  await page.keyboard.press('Escape')
  await page.getByText('保留文件，重新设置').click()
  await expect(page.locator('#purpose')).toHaveValue('events')
  await expect(page.locator('#submit-file')).toBeDisabled()
  unknown = false
  await page.locator('.svc-host').click()
  await page.getByRole('dialog').getByText('重新检查').click()
  await page.keyboard.press('Escape')
  await page.locator('#submit-file').click()
  await expect.poll(() => fixture.calls.filter(path => path === '/v2/audio/tag')).toHaveLength(2)
  expect(fixture.calls).not.toContain('/v2/asr')
})

test('Tab 和 Enter 可选文件并明确提交，选择本身不上传', async ({ page, fixture }) => {
  await page.goto(url)
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  async function tabTo(target) {
    for (let n = 0; n < 30; n++) {
      await page.keyboard.press('Tab')
      if (await target.evaluate(node => node === document.activeElement)) return
    }
    throw new Error('Keyboard target unreachable')
  }
  await tabTo(page.locator('.drop'))
  const chooser = page.waitForEvent('filechooser')
  await page.keyboard.press('Enter')
  await (await chooser).setFiles(audio)
  await tabTo(page.locator('#submit-file'))
  expect(fixture.calls).not.toContain('/v2/asr')
  await page.keyboard.press('Enter')
  await expect.poll(() => fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
})

test('合法边界与用途切换后的真实表单', async ({ page, fixture }) => {
  Object.assign(fixture.caps, { speaker_identification: true, scene: true, scene_presets: ['live'], audio_tagging: true })
  const bodies = []
  fixture.respond = (path, req) => {
    if (req.method() !== 'POST') return
    const payload = req.postDataBuffer().toString()
    bodies.push(Object.fromEntries([...payload.matchAll(/name="(\w+)"\r\n\r\n([^\r]*)/g)].map(([, k, v]) => [k, v])))
    return { json: path.endsWith('tag') ? { audio_events: [] } : { task_id: 'demo' + bodies.length } }
  }
  await page.goto(url)
  for (const [seconds, threshold] of [[1, 0], [30, 1]]) {
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#purpose').selectOption('meeting')
    await page.locator('[name=language]').fill('zh')
    await page.locator('#advanced').evaluate(el => { el.open = true })
    await page.locator('#identify-speakers').check()
    await page.locator('#speaker-id').check()
    await page.locator('[name=max_segment]').fill(String(seconds))
    await page.locator('[name=speaker_id_threshold]').fill(String(threshold))
    await page.locator('[name=speaker_id_margin]').fill(String(1 - threshold))
    await page.locator('#advanced select:not([name])').selectOption('live')
    await page.locator('#submit-file').click()
    await expect.poll(() => bodies.length).toBe(threshold + 1)
    expect(bodies.at(-1)).toEqual({ language: 'zh', max_segment: String(seconds), diarize: 'true',
      identify_speakers: 'true', return_speaker_id: 'true', speaker_id_threshold: String(threshold),
      speaker_id_margin: String(1 - threshold), scene_preset: 'live' })
  }
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#purpose').selectOption('events')
  await page.getByLabel('包含场景时间线').uncheck()
  await page.locator('#submit-file').click()
  await expect.poll(() => bodies.length).toBe(3)
  expect(bodies.at(-1)).toEqual({ with_scene: 'false' })
})

test('用原用途重新设置失败项，不携带另一文件的事件设置或身份意愿', async ({ page, fixture }) => {
  Object.assign(fixture.caps, { speaker_identification: true, audio_tagging: true })
  fixture.respond = path => path === '/v2/asr' ? { status: 503, json: { detail: 'queue full' } } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#purpose').selectOption('meeting')
  await page.locator('[name=language]').fill('zh')
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await page.locator('#submit-file').click()
  await expect(page.locator('main')).toContainText('队列已满')
  await page.locator('#audio-input').setInputFiles({ ...audio, name: 'other.wav' })
  await page.locator('#purpose').selectOption('events')
  await page.locator('.recent button').filter({ hasText: audio.name }).first().click()
  await page.getByText('保留文件，重新设置').click()
  await expect(page.locator('#purpose')).toHaveValue('meeting')
  await expect(page.locator('[name=language]')).toHaveValue('zh')
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
})

test('确认后可中止尚未完成的样例下载，不触发提交', async ({ page, fixture }) => {
  let waiting
  const gate = new Promise(resolve => { waiting = resolve })
  let requested = false
  await page.route('**/example/review.wav', async route => {
    requested = true
    await gate
    await route.abort()
  })
  await page.goto(url)
  await page.locator('#try-example').click()
  await page.getByRole('button', { name: '确认提交' }).click()
  await expect.poll(() => requested).toBe(true)
  await page.keyboard.press('Escape')
  waiting()
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await expect(page.locator('.drop')).toBeEnabled()
  expect(fixture.calls).not.toContain('/v2/asr')
})
