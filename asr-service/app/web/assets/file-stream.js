// 只在选择增强解码时访问 CDN。worker 文件名是 @ffmpeg/ffmpeg 的版本相关构建产物。
const ffFile = path => 'https://registry.npmmirror.com/@ffmpeg/' + path.replace('/', '/0.12.10/files/dist/')

async function decodeEnhanced(file, signal) {
  if (!window.FFmpegWASM) {
    await new Promise((resolve, reject) => {
      const script = document.createElement('script')
      script.src = ffFile('ffmpeg/umd/ffmpeg.js')
      function done(event) {
        signal.removeEventListener('abort', done)
        script.onload = script.onerror = null
        script.remove()
        if (event.type === 'load') resolve()
        else reject(new Error('Decoder unavailable'))
      }
      script.onload = script.onerror = done
      signal.addEventListener('abort', done, { once: true })
      document.head.appendChild(script)
    })
  }
  // 模块 Worker 用同源 blob URL 和 ESM core。全部下载成功后再创建 URL，便于统一释放。
  const blobs = await Promise.all(['ffmpeg/umd/814.ffmpeg.js', 'core/esm/ffmpeg-core.js', 'core/esm/ffmpeg-core.wasm']
    .map(async path => {
      const response = await fetch(ffFile(path), { signal })
      if (!response.ok) throw new Error('Decoder unavailable')
      return new Blob([await response.arrayBuffer()], { type: path.endsWith('.wasm') ? 'application/wasm' : 'text/javascript' })
    }))
  signal.throwIfAborted()
  const ff = new window.FFmpegWASM.FFmpeg()
  const urls = []
  signal.addEventListener('abort', () => {
    ff.terminate()
    urls.forEach(url => URL.revokeObjectURL(url))
  }, { once: true })
  for (const blob of blobs) urls.push(URL.createObjectURL(blob))
  const [classWorkerURL, coreURL, wasmURL] = urls
  await ff.load({ classWorkerURL, coreURL, wasmURL })
  signal.throwIfAborted()
  const input = await file.arrayBuffer()
  signal.throwIfAborted()
  await ff.writeFile('input', new Uint8Array(input))
  signal.throwIfAborted()
  const status = await ff.exec(['-i', 'input', '-ac', '1', '-ar', '16000', '-f', 's16le', 'out.pcm'])
  if (status !== 0) throw new Error('Decoder failed')
  signal.throwIfAborted()
  const out = await ff.readFile('out.pcm')
  if (!(out instanceof Uint8Array) || !out.byteLength || out.byteLength % 2) throw new Error('Invalid PCM')
  return new Int16Array(out.buffer, out.byteOffset, out.byteLength / 2)
}

function pause(ms, signal) {
  if (signal.aborted) return
  return new Promise(resolve => {
    const timer = setTimeout(resume, ms)
    function resume() {
      clearTimeout(timer)
      signal.removeEventListener('abort', resume)
      resolve()
    }
    signal.addEventListener('abort', resume, { once: true })
  })
}

async function decodeNative(file, signal) {
  const buffer = await file.arrayBuffer()
  signal.throwIfAborted()
  // decodeAudioData 重采样至 16 kHz，直接混合声道，省去一份完整的离线渲染。
  const decoded = await new OfflineAudioContext(1, 1, 16000).decodeAudioData(buffer)
  signal.throwIfAborted()
  const channels = Array.from({ length: decoded.numberOfChannels }, (_, i) => decoded.getChannelData(i))
  if (!channels.length || !decoded.length) throw new Error('Empty audio')
  const pcm = new Int16Array(decoded.length)
  for (let i = 0; i < pcm.length; i++) {
    if (i && i % 1048576 === 0) {
      await pause(0, signal)
      signal.throwIfAborted()
    }
    let sum = 0
    for (const channel of channels) sum += channel[i]
    const v = Math.max(-1, Math.min(1, sum / channels.length))
    pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff
  }
  return pcm
}

export async function decodeFile({ file, signal, enhanced, fallback }) {
  // 每次尝试独占取消信号。超时或退出时主动结束 Worker，忽略无法取消的原生解码结果。
  async function decode(decoder) {
    signal.throwIfAborted()
    const job = new AbortController()
    const cancel = () => job.abort(signal.reason)
    signal.addEventListener('abort', cancel, { once: true })
    const timer = setTimeout(() => job.abort(new DOMException('Decoder timeout', 'TimeoutError')), 60000)
    const cancelled = new Promise((_, reject) => {
      job.signal.addEventListener('abort', () => reject(job.signal.reason), { once: true })
    })
    try {
      return await Promise.race([decoder(file, job.signal), cancelled])
    } finally {
      clearTimeout(timer)
      signal.removeEventListener('abort', cancel)
      job.abort()
    }
  }
  if (enhanced) {
    try {
      return await decode(decodeEnhanced)
    } catch {
      signal.throwIfAborted()
      fallback()
    }
  }
  return decode(decodeNative)
}

export async function pushFile(pcm, { signal, socket, limits, progress, send, processedMs, unthrottled, onThrottle }) {
  const { max_frame_bytes: maxFrame = 6400, max_backlog_bytes: backlog = 1048576 } = limits
  if (![maxFrame, backlog].every(n => Number.isSafeInteger(n) && n >= 2)) throw new RangeError('Invalid PCM limits')
  const budget = Math.max(2, Math.floor(backlog * 0.75))
  const frame = Math.min(3200, Math.floor(Math.min(maxFrame, budget) / 2))
  const bufferLimit = Math.min(1048576, backlog)
  let realtime = false
  for (let i = 0; i < pcm.length; i += frame) {
    const end = Math.min(i + frame, pcm.length)
    const chunk = pcm.subarray(i, end)
    let leastBuffered = Infinity, drainedAt, lastProcessed = 0, advancedAt = performance.now()
    while (true) {
      if (signal.aborted) return
      if (socket.readyState !== WebSocket.OPEN) throw new DOMException('Stream closed', 'NetworkError')
      const now = performance.now()
      const buffered = socket.bufferedAmount
      if (buffered + chunk.byteLength > bufferLimit) {
        if (buffered < leastBuffered) {
          leastBuffered = buffered
          drainedAt = now
        } else if (now - drainedAt >= 30000) {
          throw new DOMException('Send buffer stalled', 'TimeoutError')
        }
      } else {
        // WS 可写不表示服务已消费。final.end 单位为毫秒，16 kHz 单声道每毫秒 32 字节。
        const processed = processedMs()
        const outstanding = end * 2 - processed * 32
        if (processed > lastProcessed) {
          lastProcessed = processed
          advancedAt = now
        }
        // 协议无逐帧确认，静音可能一直无定稿。降速后仍受硬上限约束，不能无限等待。
        if (outstanding > backlog) {
          if (now - advancedAt >= 30000) throw new DOMException('No confirmed progress', 'TimeoutError')
        } else if (realtime || !unthrottled() || outstanding <= budget) {
          break
        } else if (now - advancedAt >= 2000) {
          realtime = true
          onThrottle?.()
          break
        }
      }
      await pause(25, signal)
    }
    if (signal.aborted) return
    send(chunk)
    progress(Math.floor(end / pcm.length * 100))
    if (realtime || !unthrottled()) await pause(chunk.length / 16, signal)
  }
}
