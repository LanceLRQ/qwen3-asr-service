import { test, expect, url } from './fixtures/mock.mjs'

// 空页仅载入待测模块。模拟时钟让阻塞、取消、超时都无需真实等待。
test.beforeEach(async ({ page, fixture }) => {
  fixture.respond = path => path === '/web-ui/input-test' ? { body: '<!doctype html>', contentType: 'text/html' } : null
  await page.goto(url + '/input-test')
  await page.evaluate(async () => {
    Object.assign(window, await import('/web-ui/assets/recorder.js'), await import('/web-ui/assets/file-stream.js'))
    let now = 0, next = 0
    const timers = window.timers = new Map()
    Object.defineProperty(performance, 'now', { value: () => now })
    window.setTimeout = (run, ms) => {
      timers.set(++next, { run, at: now + ms })
      return next
    }
    window.clearTimeout = id => timers.delete(id)
    window.advance = ms => {
      now += ms
      for (const [id, { run, at }] of [...timers]) {
        if (at <= now) {
          timers.delete(id)
          run()
        }
      }
    }
  })
})

test('Worklet 跨块重采样，尾帧和确认只发一次，主线程阻塞时限制排队帧数', async ({ page }) => {
  const result = await page.evaluate(async () => {
    window.AudioWorkletProcessor = class {
      events = []
      port = { postMessage: (data, transfer = []) => this.events.push(structuredClone(data, { transfer })) }
    }
    window.registerProcessor = (name, Processor) => { if (name === 'pcm-worklet') window.Processor = Processor }
    await import('/web-ui/assets/pcm-worklet.js')
    const counts = [16000, 44100, 48000].map(rate => {
      window.sampleRate = rate
      const worklet = new Processor()
      const audio = new Float32Array(rate + 1).fill(0.5)
      audio[rate] = -1
      for (let i = 0; i < audio.length; i += 128) worklet.process([[audio.subarray(i, i + 128)]])
      worklet.port.onmessage({ data: 'flush' })
      worklet.port.onmessage({ data: 'flush' })
      const stopped = !worklet.process([[audio]])
      const ack = worklet.events.pop()
      return [worklet.events.reduce((n, data) => n + data.length, 0), worklet.events.at(-1).at(-1), ack, stopped]
    })
    window.sampleRate = 16000
    const blocked = new Processor()
    for (let i = 0; i < 32; i++) blocked.process([[new Float32Array(2048)]])
    return { counts, queued: blocked.events.length, last: blocked.events.at(-1) }
  })
  expect(result.counts).toEqual(Array(3).fill([16001, -1, 'flushed', true]))
  expect([result.queued, result.last]).toEqual([9, 'overflow'])
})

async function fakeMic(page) {
  await page.evaluate(() => {
    const stats = window.stats = { tracks: 0, contexts: 0, ports: 0, raf: 0 }
    window.requestAnimationFrame = () => ++stats.raf
    window.cancelAnimationFrame = id => { if (id) stats.raf-- }
    navigator.mediaDevices.getUserMedia = async ({ audio }) => {
      window.requested = audio
      const track = window.track = new EventTarget()
      stats.tracks++
      track.stop = () => stats.tracks--
      return { getTracks: () => [track] }
    }
    window.AudioContext = class {
      constructor() { stats.contexts++ }
      audioWorklet = { addModule: async () => { if (window.fail) throw new Error('module') } }
      createMediaStreamSource() { return { connect() {}, disconnect() {} } }
      close() { stats.contexts-- }
    }
    window.AudioWorkletNode = class {
      constructor() { stats.ports++; window.port = this.port }
      port = {
        postMessage(data) {
          if (data !== 'flush' || window.hang) return
          queueMicrotask(() => {
            this.onmessage?.({ data: Float32Array.of(-0.25) })
            this.onmessage?.({ data: 'flushed' })
            this.onmessage?.({ data: Float32Array.of(0.2) })
          })
        },
        close() { stats.ports-- },
      }
      connect() {}
      disconnect() {}
    }
  })
}

test('连续十轮指定设备、拔出、重复停止，尾帧先于 stop，全部采集资源归零', async ({ page }) => {
  await fakeMic(page)
  const runs = await page.evaluate(async () => {
    const runs = []
    for (let i = 0; i < 10; i++) {
      const input = new AbortController(), events = [], levels = []
      const start = await prepareRecorder({ signal: input.signal, canvas: document.createElement('canvas'),
        deviceId: 'selected', onEnded: reason => events.push(reason), onLevel: value => levels.push(value) })
      start(pcm => events.push([...pcm]))
      port.onmessage({ data: Float32Array.of(-1, 0, 1) })
      track.dispatchEvent(new Event('ended'))
      track.dispatchEvent(new Event('ended'))
      await Promise.all([start.flush(), start.flush()])
      input.abort()
      events.push('stop')
      runs.push([requested, events, levels[0] > 0, levels.at(-1), { ...stats }, timers.size])
    }
    return runs
  })
  expect(runs).toEqual(Array(10).fill([{ deviceId: { exact: 'selected' } },
    [[-32768, 0, 32767], 'device', [-8192], 'stop'], true, 0, { tracks: 0, contexts: 0, ports: 0, raf: 0 }, 0]))
})

test('授权迟到和模块失败均释放设备，尾帧确认超时或中途取消都能结束等待', async ({ page }) => {
  await fakeMic(page)
  const result = await page.evaluate(async () => {
    const late = new AbortController()
    const pending = prepareRecorder({ signal: late.signal })
    late.abort()
    await pending
    window.fail = true
    const failed = await prepareRecorder({ signal: new AbortController().signal }).catch(e => e.message)
    window.fail = false
    window.hang = true
    const errors = []
    for (const cancel of [false, true]) {
      const input = new AbortController()
      const start = await prepareRecorder({ signal: input.signal })
      start(() => {})
      const done = start.flush().catch(e => e.name)
      if (cancel) input.abort()
      else advance(1500)
      errors.push(await done)
      input.abort()
    }
    return [failed, errors, stats, timers.size]
  })
  expect(result).toEqual(['module', ['TimeoutError', 'AbortError'], { tracks: 0, contexts: 0, ports: 0, raf: 0 }, 0])
})

test('文件推送先检查下一帧是否会越界，按定稿进度恢复，奇数限额不会切断样本', async ({ page }) => {
  const result = await page.evaluate(async () => {
    const socket = { readyState: 1, bufferedAmount: 5 }, frames = [], progress = []
    let processed = 0
    const done = pushFile(Int16Array.of(1, 2, 3, 4, 5), {
      signal: new AbortController().signal, socket, limits: { max_frame_bytes: 5, max_backlog_bytes: 8 },
      send: data => { frames.push([...data]); socket.bufferedAmount += data.byteLength },
      unthrottled: () => true, processedMs: () => processed, progress: p => progress.push(p),
    })
    const sent = [frames.length]
    socket.bufferedAmount = 0
    await advance(25)
    sent.push(frames.length)
    processed = 0.125
    await advance(25)
    sent.push(frames.length)
    socket.bufferedAmount = 0
    advance(25)
    await done
    return [sent, frames, progress, timers.size]
  })
  expect(result).toEqual([[0, 1, 2], [[1, 2], [3, 4], [5]], [40, 80, 100], 0])
})

test('长静音退回实时速率，阻塞可终止，缓冲长时间不下降或限制过小不会卡死', async ({ page }) => {
  const result = await page.evaluate(async () => {
    const input = new AbortController(), socket = { readyState: 1, bufferedAmount: 0 }
    const events = []
    const options = { signal: input.signal, socket, limits: { max_frame_bytes: 6, max_backlog_bytes: 8 },
      send: data => events.push(data.length), progress() {}, processedMs: () => 0, unthrottled: () => true,
      onThrottle: () => events.push('realtime') }
    const pcm = new Int16Array(4)
    const silence = pushFile(pcm, options)
    await advance(2000)
    advance(1)
    await silence
    const slow = pushFile(new Int16Array(6), options).catch(e => e.name)
    await advance(30000)
    const stalledProcessing = await slow
    socket.bufferedAmount = 8
    const stall = pushFile(pcm, options).catch(e => e.name)
    await advance(30000)
    const timeout = await stall
    const cancelled = pushFile(pcm, { ...options, unthrottled: () => false })
    input.abort()
    await cancelled
    const errors = []
    for (const limits of [{ max_frame_bytes: 0 }, { max_backlog_bytes: 1 }, { max_frame_bytes: 1.5 }]) {
      errors.push(await pushFile(pcm, { ...options, limits, signal: new AbortController().signal }).catch(e => e.name))
    }
    return [events, stalledProcessing, timeout, errors, timers.size]
  })
  expect(result).toEqual([[3, 'realtime', 1, 3], 'TimeoutError', 'TimeoutError', Array(3).fill('RangeError'), 0])
})

test('取消原生解码后立即结束，迟到的解码结果不会转成 PCM', async ({ page }) => {
  const result = await page.evaluate(async () => {
    let complete, read = false, started
    const decoding = new Promise(resolve => { started = resolve })
    window.OfflineAudioContext = class {
      decodeAudioData() {
        started()
        return new Promise(resolve => { complete = resolve })
      }
    }
    const input = new AbortController()
    const done = decodeFile({ signal: input.signal, file: new Blob(['stub']) }).catch(e => e.name)
    await decoding
    input.abort()
    const reason = await done
    complete({ length: 1, numberOfChannels: 1, getChannelData() { read = true; return Float32Array.of(0) } })
    await Promise.resolve()
    return [reason, read, timers.size]
  })
  expect(result).toEqual(['AbortError', false, 0])
})

test('增强解码成功、坏输出、失败、超时和取消均销毁 Worker 与临时 URL，取消不触发原生解码', async ({ page }) => {
  const result = await page.evaluate(async () => {
    let workers = 0, decodes = 0, fallbacks = 0, mode, started
    const urls = new Set()
    window.fetch = async () => new Response('stub')
    URL.createObjectURL = () => { const url = 'blob:' + urls.size; urls.add(url); return url }
    URL.revokeObjectURL = url => urls.delete(url)
    window.OfflineAudioContext = class {
      async decodeAudioData() {
        decodes++
        return { length: 3, numberOfChannels: 2, getChannelData: i => Float32Array.of(1, -1, i ? 0.5 : -0.5) }
      }
    }
    window.FFmpegWASM = { FFmpeg: class {
      load() {
        workers++
        started()
        if (mode === 'timeout' || mode === 'cancel') return new Promise(() => {})
      }
      terminate() { workers-- }
      writeFile() {}
      exec() { return mode === 'fail' ? 1 : 0 }
      readFile() { return mode === 'bad' ? new Uint8Array(1) : Uint8Array.of(1, 0) }
    } }
    const rows = []
    for (mode of ['ok', 'fail', 'bad', 'timeout', 'cancel']) {
      const input = new AbortController()
      const loaded = new Promise(resolve => { started = resolve })
      const done = decodeFile({ signal: input.signal, file: new Blob(['stub']), enhanced: true,
        fallback: () => fallbacks++ }).then(pcm => [...pcm], e => e.name)
      await loaded
      if (mode === 'timeout') advance(60000)
      if (mode === 'cancel') input.abort()
      rows.push([await done, workers, urls.size, timers.size])
    }
    return [rows, decodes, fallbacks]
  })
  expect(result).toEqual([[
    [[1], 0, 0, 0],
    ...Array(3).fill([[32767, -32768, 0], 0, 0, 0]),
    ['AbortError', 0, 0, 0],
  ], 3, 3])
})
