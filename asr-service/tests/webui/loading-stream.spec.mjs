import { readFileSync } from 'node:fs'
import { test, expect, audio } from './fixtures/mock.mjs'
import { live, visit, handshake } from './fixtures/live.mjs'

test.use({ locale: 'zh-CN' })

test('实时关闭或能力未知时两种输入都不可启动', async ({ page, fixture }) => {
  fixture.caps.speaker_identification = true
  await visit(page, fixture, { enabled: false })
  await expect(page.locator('#micStart')).toBeDisabled()
  await expect(page.locator('[name=identify_speakers]')).toHaveCount(0)
  await page.getByText('文件模拟', { exact: true }).click()
  await page.locator('input[type=file]').setInputFiles(audio)
  await expect(page.locator('#fileStart')).toBeDisabled()
  fixture.respond = path => path === '/v2/capabilities' ? { status: 503, json: {} } : null
  await page.getByRole('button', { name: '重新检查' }).click()
  await expect(page.getByText('无法确认实时服务状态。', { exact: false })).toBeVisible()
  await expect(page.locator('#fileStart')).toBeDisabled()
  await page.getByText('麦克风', { exact: true }).click()
  await expect(page.locator('#micStart')).toBeDisabled()
  expect(await page.evaluate(() => [window.stats.permissions, window.sockets.length])).toEqual([0, 0])
  expect(fixture.calls.filter(path => /recorder|file-stream|pcm-worklet/.test(path))).toEqual([])
})

test('缓存为空时只做一次预检，录音模块首次失败可重试，握手前不访问麦克风', async ({ page, fixture }) => {
  await page.route('**/recorder.js', route => route.abort(), { times: 1 })
  await visit(page, fixture)
  for (const name of ['health', 'capabilities']) {
    expect(fixture.calls.filter(path => path === '/v2/' + name)).toHaveLength(1)
  }
  expect(fixture.calls.filter(path => /recorder|file-stream|pcm-worklet/.test(path))).toEqual([])
  expect(await page.evaluate(() => [window.sockets.length, window.stats.permissions, window.stats.contexts])).toEqual([0, 0, 0])
  await page.locator('#micStart').click()
  await expect(page.getByText(/输入模块加载失败/)).toBeVisible()
  await page.locator('#micStart').click()
  await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(1)
  expect(await page.evaluate(() => window.stats.permissions)).toBe(0)
  await handshake(page, 0)
  await expect(page.locator('.status-pill')).toContainText('录音中')
  expect(fixture.calls.filter(path => path.endsWith('pcm-worklet.js'))).toHaveLength(1)
  expect(fixture.calls.some(path => path.includes('file-stream'))).toBeFalsy()
  await page.evaluate(() => window.dispatchEvent(new Event('pagehide')))
  expect(await page.evaluate(() => [window.stats.contexts, window.stats.tracks, window.sockets[0].readyState])).toEqual([0, 0, 3])
})

test('文件模拟按需解码，鉴权失败保留文件并可重试，协议日志隐藏凭据', async ({ page, fixture }) => {
  const decoderRequests = []
  page.on('request', req => { if (/ffmpeg|\.wasm/.test(req.url())) decoderRequests.push(req.url()) })
  await visit(page, fixture)
  await page.getByText('文件模拟', { exact: true }).click()
  await page.locator('input[type=file]').setInputFiles(audio)
  expect(await page.evaluate(() => window.stats.decodes)).toBe(0)
  await page.locator('#fileStart').click()
  await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(1)
  await page.evaluate(() => window.sockets[0].close(1008))
  await page.locator('#access-key').fill('sample-only')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('.file-name')).toHaveText(audio.name)
  await page.locator('#fileStart').click()
  await handshake(page, 1)
  await expect.poll(() => page.evaluate(() => window.stats.sent.map(m => m.type))).toEqual(['start', 'stop'])
  await page.evaluate(() => {
    const ws = window.sockets[1]
    ws.emit({ type: 'error', code: 'params_ignored', message: 'wss://webui.invalid/?token=sample-only' })
    ws.emit({ type: 'session.closed', reason: 'end' })
  })
  await page.getByRole('button', { name: '协议日志' }).click()
  await expect(page.locator('.proto-log')).toContainText('session.created')
  await expect(page.locator('body')).not.toContainText('sample-only')
  await expect(page.locator('body')).not.toContainText('wss://')
  expect(await page.evaluate(() => [window.stats.frames, window.stats.permissions])).toEqual([1, 0])
  expect(fixture.calls.filter(path => /recorder|pcm-worklet/.test(path))).toEqual([])
  expect(decoderRequests).toEqual([])
})

test('文件模块失败可重试，只有选择增强解码才访问 CDN，失败时回退到浏览器', async ({ page, fixture }) => {
  let loads = 0
  await page.route('**/file-stream.js', route => route.abort(), { times: 1 })
  await page.route('https://registry.npmmirror.com/**', route => { loads++; return route.abort() })
  await visit(page, fixture)
  await page.getByText('文件模拟', { exact: true }).click()
  await page.locator('input[type=file]').setInputFiles(audio)
  await page.locator('#fileStart').click()
  await expect(page.getByText(/输入模块加载失败/)).toBeVisible()
  expect(loads).toBe(0)
  await page.getByText('用 ffmpeg-wasm 解码（兼容更多格式）', { exact: true }).click()
  await page.locator('#fileStart').click()
  await handshake(page, 0)
  await expect(page.getByText(/增强解码不可用/)).toBeVisible()
  expect(loads).toBe(1)
  expect(await page.evaluate(() => window.stats.decodes)).toBe(1)
  await expect.poll(() => page.evaluate(() => window.stats.sent.map(m => m.type))).toEqual(['start', 'stop'])
  await page.evaluate(() => window.sockets[0].emit({ type: 'session.closed', reason: 'end' }))
})

test('实时语种、场景和解码块长分别服从能力声明，不按后端名称猜测', async ({ page, fixture }) => {
  fixture.caps.scene_presets = ['balanced', 'live']
  const stream = { enabled: true, backend: 'vad-offline', language_hint: false,
    scene: true, scene_preset_tunable: false, chunk_size_tunable: true }
  await visit(page, fixture, stream)
  await expect(page.locator('[name=language], [name=scene_preset]')).toHaveCount(0)
  await page.locator('.session-advanced summary').click()
  const chunk = page.locator('.adv-field').filter({ hasText: '解码块长' }).locator('input')
  await chunk.fill('0.5')
  await chunk.blur()
  await page.locator('#micStart').click()
  const changed = { ...stream, backend: 'remote-qwen-streaming', language_hint: true,
    scene_preset_tunable: true, chunk_size_tunable: false }
  await handshake(page, 0, changed)
  await expect(page.getByText(/本场不支持所选功能/)).toContainText('chunk_size_sec')
  await expect(chunk).toHaveCount(0)
  expect(await page.evaluate(() => [window.stats.permissions, window.stats.sent.length])).toEqual([0, 0])
  await page.locator('[name=language]').fill('zh')
  await page.locator('[name=scene_preset]').selectOption('live')
  await page.locator('#micStart').click()
  await handshake(page, 1, changed)
  await expect.poll(() => page.evaluate(() => window.stats.sent)).toEqual([
    { type: 'start', audio_fs: 16000, wav_name: 'stream', language: 'zh', scene_preset: 'live' },
  ])
})

test('握手降级时告知并暂停，重试只发送本场支持的选项', async ({ page, fixture }) => {
  const reduced = { enabled: true, backend: 'remote-qwen-streaming',
    features: { punctuation: { native: null, can_disable: false } }, output_toggles: false }
  await visit(page, fixture)
  await page.locator('.side-col summary').click()
  await expect(page.getByText('保留原生标点')).toBeVisible()
  await expect(page.locator('[name=with_punc]')).toHaveCount(0)
  await page.locator('[name=identify_speakers]').check()
  await page.locator('[name=return_speaker_id]').check()
  await page.locator('[name=noise_filter]').selectOption({ label: '关闭' })
  await page.locator('#micStart').click()
  await handshake(page, 0, reduced)
  await expect(page.getByText(/本场不支持所选功能/)).toBeVisible()
  expect(await page.evaluate(() => [window.stats.permissions, window.stats.sent.length])).toEqual([0, 0])
  await expect(page.getByText('原生标点未确认')).toBeVisible()
  await expect(page.locator('[name=identify_speakers], [name=noise_filter], [name=diarize]')).toHaveCount(0)
  await page.locator('#micStart').click()
  await handshake(page, 1, reduced)
  await expect.poll(() => page.evaluate(() => window.stats.sent)).toEqual([{ type: 'start', audio_fs: 16000, wav_name: 'stream' }])
})

test('保留省略、开、关和数值零，关闭分人不发送声纹或归簇参数', async ({ page, fixture }) => {
  const stream = { ...live, features: { ...live.features,
    word_timestamps: { native: true, can_disable: false },
    punctuation: { native: true, auxiliary: 'punc', can_disable: false } } }
  await visit(page, fixture, stream)
  await page.locator('.side-col summary').click()
  await page.locator('[name=identify_speakers]').check()
  await page.locator('[name=return_speaker_id]').check()
  await page.locator('[name=noise_filter]').selectOption({ label: '开启' })
  const snr = page.locator('label').filter({ hasText: '信噪比门' }).locator('input')
  await snr.fill('0')
  await snr.blur()
  const threshold = page.locator('label').filter({ hasText: '归簇阈值' }).locator('input')
  const margin = page.locator('label').filter({ hasText: '区分余量' }).locator('input')
  await threshold.fill('0.5')
  await threshold.blur()
  await margin.fill('0.1')
  await margin.blur()
  const diarize = page.locator('[name=diarize]')
  await diarize.selectOption({ label: '关闭' })
  await expect(page.locator('[name=identify_speakers], [name=return_speaker_id]')).toHaveCount(0)
  await diarize.selectOption({ label: '开启' })
  await expect(threshold).toHaveValue('')
  await expect(page.locator('[name=identify_speakers]')).not.toBeChecked()
  await page.locator('[name=identify_speakers]').check()
  await expect(page.locator('[name=return_speaker_id]')).not.toBeChecked()
  await expect(margin).toHaveValue('')
  await diarize.selectOption({ label: '关闭' })
  await expect(page.locator('[name=with_words] option')).toHaveCount(2)
  await page.locator('[name=with_punc]').selectOption({ label: '关闭' })
  await page.locator('#micStart').click()
  await handshake(page, 0, stream)
  await expect.poll(() => page.evaluate(() => window.stats.sent)).toEqual([
    { type: 'start', audio_fs: 16000, wav_name: 'stream', noise_filter: true, snr_min_db: 0, diarize: false, with_punc: false },
  ])
})

test('两场各 125 条去重定稿，声纹同意与回执不跨人或跨场，连接失败不丢稿', async ({ page, fixture }) => {
  await visit(page, fixture)
  const draft = page.getByPlaceholder('输入姓名')
  for (let index = 0; index < 2; index++) {
    if (index) {
      await expect(page.locator('.session-settings')).toBeHidden()
      await page.getByRole('button', { name: '输入与会话设置' }).click()
      await expect(page.locator('.session-settings')).toBeVisible()
    }
    await expect(page.locator('[name=identify_speakers]')).not.toBeChecked()
    await page.locator('[name=identify_speakers]').check()
    await page.locator('#micStart').click()
    await handshake(page, index)
    await expect(page.locator('.status-pill')).toContainText('录音中')
    await page.evaluate(index => {
      const ws = window.sockets[index]
      ws.emit({ type: 'partial', seg_id: 1, text: '临时' })
      ws.emit({ type: 'partial', seg_id: 1, text: '临时修订' })
      ws.emit({ type: 'partial', seg_id: 0, text: '首句临时' })
      ws.emit({ type: 'final', seg_id: 0, text: index + '/0', speaker: 'A', start: 0, end: 1000 })
    }, index)
    await expect(page.locator('.partial-line')).toHaveText('临时修订')
    await page.evaluate(index => {
      const ws = window.sockets[index]
      for (let i = 0; i < 125; i++) {
        const line = { type: 'final', seg_id: i, start: i * 1000, end: (i + 1) * 1000, text: index + '/' + i,
          speaker: i % 2 ? 'B' : 'A', scene: 'speech', words: [{ start: i, end: i + 1, text: '词' }] }
        ws.emit(line)
        ws.emit(line)
        ws.emit({ type: 'partial', seg_id: i, text: '迟到的临时文本' })
      }
    }, index)
    await expect(page.locator('.partial-line')).toHaveCount(0)
    await expect(draft).toHaveValue('')
    await expect(page.locator('#enroll-consent')).not.toBeChecked()
    await draft.fill(index ? '小陈' : '第一场未提交')
    await expect(page.locator('#enroll')).toBeDisabled()
    expect(await page.evaluate(() => window.stats.sent.filter(m => m.type === 'enroll'))).toEqual([])
    await page.locator('#enroll-consent').check()
    if (index === 0) {
      await page.evaluate(() => { window.late = window.sockets[0].onmessage })
    } else {
      await page.locator('#enroll-target').selectOption('B')
      await expect(page.locator('#enroll-consent')).not.toBeChecked()
      await expect(draft).toHaveValue('')
      await page.locator('#enroll-target').selectOption('A')
      await expect(draft).toHaveValue('小陈')
      await expect(page.locator('#enroll')).toBeDisabled()
      await page.locator('#enroll-consent').check()
      await page.locator('#enroll').click()
      await expect(page.locator('#enroll-consent')).not.toBeChecked()
      expect(await page.evaluate(() => window.stats.sent.filter(m => m.type === 'enroll'))).toEqual([
        { type: 'enroll', label: 'A', name: '小陈', consent: true },
      ])
      await page.evaluate(() => {
        const old = { type: 'enroll.ack', label: 'A', name: '迟到', speaker_id: 'old' }
        window.late({ data: JSON.stringify(old) })
        window.sockets[1].emit({ ...old, label: 'B' })
        window.sockets[1].emit({ ...old, name: '小陈', speaker_id: 'second', matched_existing: true })
      })
      await expect(page.locator('[data-line="2-0"] .speaker-badge')).toHaveText('小陈')
      await expect(page.getByText('已匹配已有说话人')).toBeVisible()
      await expect(page.locator('main')).not.toContainText('已追加模板')
      await expect(page.locator('.transcript-line')).toHaveCount(200)
    }
    await page.locator('#micStop').click()
    await expect.poll(() => page.evaluate(() => window.stats.sent.filter(m => m.type === 'stop').length)).toBe(index + 1)
    await page.evaluate(index => window.sockets[index].emit({ type: 'session.closed', reason: 'end' }), index)
  }
  await page.locator('#micStart').click()
  await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(3)
  await page.evaluate(() => window.sockets[2].close(1013))
  await expect(page.getByText(/并发会话已满/)).toBeVisible()
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#download-finals').click()])
  const lines = readFileSync(await download.path(), 'utf8').split('\n')
  expect(lines.filter(line => line.startsWith('── '))).toHaveLength(2)
  expect(lines.filter(line => !line.startsWith('── '))).toEqual(Array.from({ length: 250 }, (_, i) => {
    const n = i % 125, index = Math.floor(i / 125)
    return (n % 2 ? 'B' : index ? '小陈' : 'A') + ' · ' + index + '/' + n
  }))
  expect(await page.evaluate(() => [window.stats.permissions, window.stats.tracks, window.stats.contexts])).toEqual([2, 0, 0])
  page.once('dialog', dialog => dialog.dismiss())
  await page.locator('#clear-finals').click()
  await expect(page.locator('#download-finals')).toBeVisible()
  page.once('dialog', dialog => dialog.accept())
  await page.locator('#clear-finals').click()
  await expect(page.locator('#download-finals')).toHaveCount(0)
})

test('握手前 1006 可检查密钥，不将通用断线当作鉴权拒绝', async ({ page, fixture }) => {
  await visit(page, fixture)
  await page.locator('#micStart').click()
  await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(1)
  await page.evaluate(() => window.sockets[0].close(1006))
  await expect(page.locator('#access-key')).not.toBeVisible()
  await page.getByRole('button', { name: '检查密钥' }).click()
  await expect(page.locator('#access-key')).toBeVisible()
  await expect(page.getByRole('dialog')).not.toContainText('需要有效密钥')
})

test('文件模拟按实际入队帧展示进度，提前停止和自然推完都须等待尾句', async ({ page, fixture }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await visit(page, fixture)
  await page.getByText('文件模拟', { exact: true }).click()
  await page.locator('input[type=file]').setInputFiles(audio)
  await page.evaluate(() => {
    // 恰好四帧。第一帧之后人为保持缓冲满，直到用户停止。
    window.OfflineAudioContext.prototype.decodeAudioData = async () => ({
      length: 12800, numberOfChannels: 1, getChannelData: () => new Float32Array(12800),
    })
    const send = window.WebSocket.prototype.send
    window.WebSocket.prototype.send = function (frame) {
      send.call(this, frame)
      if (typeof frame !== 'string' && window.sockets.length === 1) this.bufferedAmount = 8388608
    }
  })
  const progress = page.getByRole('progressbar', { name: '已推送音频' })
  for (let i = 0; i < 2; i++) {
    await page.locator('#fileStart').click()
    await handshake(page, i)
    await expect(progress).toHaveAttribute('value', i ? '100' : '25')
    await expect(page.locator('.transfer-step')).toContainText(i ? '00:00.80 / 00:00.80' : '00:00.20 / 00:00.80')
    expect((await progress.boundingBox()).width).toBeGreaterThan(200)
    if (!i) await page.locator('#fileStop').click()
    await expect(page.locator('.status-pill')).toContainText(i ? '推流完成，等待末段结果' : '已停止推流，等待末段结果')
    await expect(page.locator('.reader')).toHaveCount(0)
    await page.evaluate(() => {
      const ws = window.sockets.at(-1)
      ws.emit({ type: 'final', seg_id: 0, text: '尾句', start: 0, end: 200 })
      ws.emit({ type: 'session.closed', reason: 'end' })
    })
    await expect(page.locator('.reader .line')).toContainText('尾句')
    await expect(progress).toHaveCount(0)
  }
})

test('英文窄屏切换音源无横向溢出，选中长文件名后主操作仍在首屏', async ({ page, fixture }) => {
  await page.addInitScript(() => localStorage.setItem('asr_lang', 'en'))
  await visit(page, fixture)
  for (const width of [320, 600]) {
    await page.setViewportSize({ width, height: 720 })
    for (const source of ['Microphone', 'File simulation']) {
      await page.getByRole('button', { name: source, exact: true }).click()
      if (source === 'File simulation') {
        await page.locator('input[type=file]').setInputFiles({ ...audio, name: 'recording'.repeat(16) + '.wav' })
        await expect(page.locator('#fileStart')).toBeInViewport()
      }
      const clipped = await page.locator('.source-switch, .input-panel, .monitor, .page-title').evaluateAll(
        nodes => nodes.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className))
      expect(clipped).toEqual([])
    }
  }
})
