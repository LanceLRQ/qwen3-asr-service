import { test, expect, url, audio } from './fixtures/mock.mjs'
import { visit, live, handshake } from './fixtures/live.mjs'

test.use({ locale: 'zh-CN' })
const button = (page, name) => page.getByRole('button', { name, exact: true })
const policy = { task_persistence: false, max_upload_bytes: 10485760 }
const secret = 'credential-fixture'
const denied = { status: 401, json: { detail: 'invalid' } }

test('桌面 Logo 悬停切换为折叠按钮，折叠后只保留 Logo，刷新和键盘展开可用', async ({ page, fixture }) => {
  await page.goto(url)
  const toggle = page.locator('.brand button')
  const logo = toggle.locator('svg').first()
  await expect(logo).toHaveCSS('opacity', '1')
  await toggle.hover()
  await expect(logo).toHaveCSS('opacity', '0')
  await toggle.click()
  await page.mouse.move(440, 140)
  await expect(logo).toHaveCSS('opacity', '1')
  await expect(page.locator('#main-nav')).toBeHidden()
  await expect(page.locator('.brand a')).toBeHidden()
  await page.reload()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.press('Enter')
  await expect(page.locator('#main-nav')).toBeVisible()
})

test('小屏桌面只滚动所在列，标题、侧栏和提交入口保持可见', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 1152, height: 510 })
  await page.goto(url)
  await page.locator('#advanced summary').click()
  const layout = () => page.evaluate(() => ['.appbar', '#main-nav', '.page-title', '#submit-file'].map(s =>
    Math.round(document.querySelector(s).getBoundingClientRect().y)))
  const before = await layout()
  for (const selector of ['.main-col', '.side-col']) {
    expect(await page.locator(selector).evaluate(el => { el.scrollTop = 500; return el.scrollTop })).toBeGreaterThan(0)
    expect(await layout()).toEqual(before)
  }
  await expect(page.locator('#submit-file')).toBeInViewport({ ratio: 1 })
  expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBe(510)
})

for (const path of ['', '/stream', '/speakers', '/docs/readme_zh']) {
  test('手机内容超长时顶栏固定，根页面不滚动 ' + (path || '文件'), async ({ page, fixture }) => {
    await page.setViewportSize({ width: 390, height: 530 })
    fixture.caps.stream = live
    await page.goto(url + path)
    await expect(page.locator('.svc-host.ok')).toBeVisible()
    const area = page.locator('.container')
    const bounds = await area.evaluate(el => {
      document.querySelector('main').style.minHeight = '1500px'
      el.scrollTop = 600
      return [el.scrollTop, document.documentElement.scrollHeight, el.scrollWidth - el.clientWidth]
    })
    expect(bounds).toEqual([600, 530, 0])
    await expect(page.locator('.appbar')).toBeInViewport({ ratio: 1 })
  })
}

test('保存前验证，拒绝错误密钥，已保存密钥刷新自动复验，不读任务或上传', async ({ page, fixture }) => {
  fixture.caps.task_history = { policy: true }
  const headers = []
  fixture.respond = (path, request) => {
    if (path !== '/v2/policy') return
    const auth = request.headers().authorization
    headers.push(auth)
    return auth === 'Bearer ' + secret ? { json: policy } : denied
  }
  await page.goto(url)
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  expect(headers).toEqual([])
  await button(page, 'API Key').click()
  const key = page.locator('#access-key')
  await key.fill('  ' + secret + '  ')
  await page.getByLabel('在此设备记住密钥').check()
  expect(headers).toEqual([])
  await button(page, '保存').click()
  await expect(button(page, 'API Key')).toContainText('已验证')
  await page.reload()
  await expect(button(page, 'API Key')).toContainText('已验证')
  expect(headers).toEqual([undefined, 'Bearer ' + secret, undefined, 'Bearer ' + secret])
  await button(page, 'API Key').click()
  await key.fill('new-fixture-key')
  await button(page, '保存').click()
  await expect(page.getByRole('dialog')).toContainText('密钥无效')
  expect(await page.evaluate(() => localStorage.getItem('asr_remembered_key'))).toBe(secret)
  await button(page, '关闭').click()
  await expect(button(page, 'API Key')).toContainText('已验证')
  expect(fixture.calls.filter(x => /\/v2\/(tasks|speakers|asr)/.test(x))).toEqual([])
})

test('保存过的密钥失效、网络异常、无需鉴权和手动复检分别可辨', async ({ page, fixture }) => {
  fixture.caps.task_history = { policy: true }
  await page.addInitScript(value => sessionStorage.setItem('asr_api_key', value), secret)
  let reply = denied
  fixture.respond = path => path === '/v2/policy' && reply
  await page.goto(url)
  await expect(button(page, 'API Key')).toContainText('密钥无效')
  await button(page, 'API Key').click()
  for (const [response, message] of [[{ status: 502, body: 'error' }, '暂时无法验证'], [{ json: {} }, '暂时无法验证'], [{ json: policy }, '无需密钥']]) {
    reply = response
    await button(page, '验证密钥').click()
    await expect(page.getByRole('dialog')).toContainText(message)
  }
  expect(await page.evaluate(() => sessionStorage.getItem('asr_api_key'))).toBe(secret)
})

test('界面语言显式选择，识别语种可按名称或代码搜索、选择与还原', async ({ page, fixture }) => {
  await page.goto(url)
  await page.locator('.lang-btn').click()
  await button(page, 'English').click()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await button(page, 'Choose language').click()
  const picker = page.getByRole('dialog')
  await picker.getByRole('searchbox').fill('粤语')
  await picker.getByRole('button', { name: /Cantonese/ }).click()
  await expect(page.locator('[name=language]')).toHaveValue('yue')
  await button(page, 'Choose language').click()
  await picker.getByRole('button', { name: /Detect automatically/ }).click()
  await expect(page.locator('[name=language]')).toHaveValue('')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
})

test('参数帮助悬停、键盘和触屏操作可用，不改变值且浮层留在屏内', async ({ page, fixture }) => {
  fixture.caps.speaker_identification = true
  await page.goto(url)
  const tip = page.getByRole('tooltip')
  const segment = page.locator('[data-help=max_segment]')
  await segment.hover()
  await expect(tip).toContainText('1–30')
  await page.keyboard.press('Escape')
  await expect(tip).toBeHidden()
  await page.setViewportSize({ width: 360, height: 620 })
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#advanced summary').click()
  await page.locator('[data-help=identify_speakers]').click()
  await expect(tip).toContainText('声纹')
  await expect(tip).toBeInViewport({ ratio: 1 })
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
  await page.keyboard.press('Escape')
  await expect(tip).toBeHidden()
  await segment.focus()
  await expect(tip).toContainText('秒')
})

test('实时语种和会话名进入握手，动态参数的取值帮助可查', async ({ page, fixture }) => {
  const stream = { ...live, chunk_size_tunable: true }
  await visit(page, fixture, stream)
  await button(page, '选择语种').click()
  const picker = page.getByRole('dialog')
  await picker.getByRole('searchbox').fill('ja')
  await picker.getByRole('button', { name: /日语/ }).click()
  await page.locator('.session-advanced summary').click()
  await page.locator('[name=wav_name]').fill('周会')
  await page.locator('[name=noise_filter]').selectOption({ label: '开启' })
  await page.locator('[name=identify_speakers]').check()
  await expect(page.locator('.session-advanced .n-input-number')).toHaveCount(10)
  for (const [field, range] of [['chunk_size_sec', '0.5–5'], ['snr_min_db', '0–40'], ['speaker_id_margin', '0–1']]) {
    await page.locator('[data-help=' + field + ']').click()
    await expect(page.getByRole('tooltip')).toContainText(range)
    await page.keyboard.press('Escape')
  }
  await page.locator('#micStart').click()
  await handshake(page, 0, stream)
  await expect.poll(() => page.evaluate(() => window.stats.sent[0])).toMatchObject({ language: 'ja', wav_name: '周会' })
})

test('验证中修改或关闭草稿，迟到的成功结果不能切换身份', async ({ page, fixture }) => {
  fixture.caps.task_history = { policy: true }
  let release
  const slow = new Promise(resolve => { release = resolve })
  fixture.respond = (path, request) => {
    if (path === '/v2/policy') return request.headers().authorization ? slow : denied
  }
  await page.goto(url)
  await button(page, 'API Key').click()
  await page.locator('#access-key').fill(secret)
  await button(page, '保存').click()
  await expect.poll(() => fixture.calls.filter(x => x === '/v2/policy').length).toBe(2)
  await page.locator('#access-key').fill('other')
  release({ json: policy })
  await expect(page.locator('#key-feedback')).toContainText('保存时自动验证')
  await button(page, '关闭').click()
  await expect(button(page, 'API Key')).not.toHaveClass(/has-key/)
  expect(await page.evaluate(() => sessionStorage.getItem('asr_api_key'))).toBeNull()
})

test.describe('触屏', () => {
  test.use({ hasTouch: true })
  test('移动端可直达设置，触摸问号和选择语种，数字控件留足五位输入空间', async ({ page, fixture }) => {
    fixture.caps.stream = live
    await page.setViewportSize({ width: 390, height: 720 })
    await page.goto(url)
    await button(page, '转到设置').tap()
    await page.locator('[data-help=purpose]').tap()
    await expect(page.getByRole('tooltip')).toContainText('普通转写')
    await page.locator('[data-help=purpose]').tap()
    await expect(page.getByRole('tooltip')).toBeHidden()
    await expect(page.locator('#purpose')).toBeInViewport()
    await button(page, '选择语种').click()
    await expect(page.locator('.language-list button')).toHaveCount(30)
    await page.getByRole('dialog').getByRole('button', { name: /中文/ }).click()
    await expect(page.locator('[name=language]')).toHaveValue('zh')
    await page.goto(url + '/stream')
    await page.locator('.session-advanced summary').click()
    const input = page.locator('.number-setting input').first()
    for (const width of [320, 390, 768, 1030, 1440]) {
      await page.setViewportSize({ width, height: 720 })
      expect((await input.boundingBox()).width).toBeGreaterThanOrEqual(50)
      expect(await page.locator('.side-col').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    }
  })
})

test('文件转写、声音事件和实时会话均按能力提供参数说明', async ({ page, fixture }) => {
  Object.assign(fixture.caps, {
    audio_tagging: true, scene: true, scene_presets: ['live', 'balanced'],
    word_timestamps: true, speaker_identification: true,
    features: { punctuation: { native: false, auxiliary: 'punc', can_disable: true } },
  })
  const fields = async (root, names) => {
    const help = root.locator('[data-help]')
    expect(await help.evaluateAll(items => items.map(el => el.dataset.help).sort())).toEqual(names.sort())
    for (const name of names) {
      await expect(page.locator('#tip-' + name)).toHaveText(/.{18,}/)
    }
  }
  const common = ['with_words', 'with_punc', 'diarize', 'speaker_id_threshold', 'speaker_id_margin',
    'scene_preset', 'language', 'identify_speakers', 'return_speaker_id']
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await fields(page.locator('.file-options'), [...common, 'purpose', 'max_segment'])
  await page.locator('#purpose').selectOption('events')
  await fields(page.locator('.file-options'), ['purpose', 'with_scene', 'scene_preset'])
  await visit(page, fixture, { ...live, features: fixture.caps.features, chunk_size_tunable: true, scene_preset_tunable: true })
  await page.locator('.session-advanced summary').click()
  await page.locator('[name=identify_speakers]').check()
  await page.locator('[name=noise_filter]').selectOption({ label: '开启' })
  await fields(page.locator('.session-settings'), [...common, 'noise_filter', 'energy_floor_dbfs', 'snr_min_db',
    'max_end_silence_ms', 'max_segment_sec', 'chunk_size_sec', 'speaker_threshold', 'speaker_min_seg_ms', 'speaker_max', 'wav_name'])
})

test('界面语言菜单可取消，语种弹窗可用键盘选短码，直接输入仍支持地区标签', async ({ page, fixture }) => {
  await page.goto(url)
  await page.locator('.lang-btn').press('Enter')
  await expect(button(page, 'English')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('.lang-btn')).toBeFocused()
  const input = page.locator('[name=language]')
  await input.press('ArrowDown')
  const search = page.getByRole('dialog').getByRole('searchbox')
  await expect(search).toBeFocused()
  await search.fill('en')
  await search.press('Enter')
  await expect(input).toHaveValue('en')
  await input.fill('中文')
  await input.blur()
  await expect(input).toHaveValue('zh')
  await input.fill('en-US')
  await input.blur()
  await expect(input).toHaveValue('en-US')
})
