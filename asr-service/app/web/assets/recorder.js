// 仅在收到可用的 session.created 后申请麦克风。取消授权等待时，迟到的音轨也要释放。
export async function prepareRecorder({ signal, canvas, deviceId, onEnded, onLevel }) {
  signal.throwIfAborted()
  const meter = canvas?.getContext('2d')
  const audio = deviceId ? { deviceId: { exact: deviceId } } : true
  const stream = await navigator.mediaDevices.getUserMedia({ audio })
  const tracks = stream.getTracks()
  if (signal.aborted) {
    for (const track of tracks) track.stop()
    return
  }
  let context, source, node
  let released = false, interrupted = false, flushing, settleFlush
  function ended(reason) {
    if (released || interrupted) return
    interrupted = true
    if (onEnded) onEnded(reason)
    else release()
  }
  const deviceEnded = () => ended('device')
  function release() {
    if (released) return
    released = true
    signal.removeEventListener('abort', release)
    settleFlush?.(signal.reason)
    for (const track of tracks) {
      track.removeEventListener('ended', deviceEnded)
      track.stop()
    }
    if (node) {
      node.onprocessorerror = node.port.onmessage = null
      node.port.close()
      node.disconnect()
    }
    source?.disconnect()
    context?.close()
    meter?.clearRect(0, 0, canvas.width, canvas.height)
    onLevel?.(0)
  }
  signal.addEventListener('abort', release, { once: true })
  try {
    if (!tracks.length || tracks.some(track => track.readyState === 'ended')) {
      throw new DOMException('Microphone disconnected', 'NotFoundError')
    }
    for (const track of tracks) track.addEventListener('ended', deviceEnded)
    const AC = window.AudioContext || window.webkitAudioContext
    try { context = new AC({ sampleRate: 16000 }) } catch { context = new AC() }
    if (context.state === 'suspended') await context.resume()
    if (released) return
    await context.audioWorklet.addModule(new URL('./pcm-worklet.js', import.meta.url))
    if (released) return
    source = context.createMediaStreamSource(stream)
    node = new AudioWorkletNode(context, 'pcm-worklet', { channelCount: 1, channelCountMode: 'explicit' })
    node.onprocessorerror = () => ended('processor')
  } catch (error) {
    release()
    throw error
  }
  // 每个 128 ms 音频帧绘制四个 RMS 柱，仅保留画布像素，不缓存录音。
  function draw(pcm) {
    const { width, height } = canvas
    const step = width / 160
    const columns = Math.ceil(pcm.length / 512)
    meter.globalCompositeOperation = 'copy'
    meter.drawImage(canvas, -step * columns, 0)
    meter.globalCompositeOperation = 'source-over'
    for (let i = 0; i < columns; i++) {
      const start = i * 512, end = Math.min(start + 512, pcm.length)
      let sum = 0
      for (let j = start; j < end; j++) sum += pcm[j] ** 2
      const size = height * Math.min(1, 4 * Math.sqrt(sum / (end - start)) / 32768)
      meter.fillRect(width - step * (columns - i), (height - size) / 2, step * 0.65, size)
    }
  }
  function start(send) {
    node.port.onmessage = ({ data }) => {
      if (released) return
      if (data === 'flushed') return settleFlush?.()
      if (data === 'overflow') return ended('overflow')
      node.port.postMessage('ack')
      const pcm = new Int16Array(data.length)
      let sum = 0
      for (let i = 0; i < pcm.length; i++) {
        const v = Math.max(-1, Math.min(1, data[i]))
        sum += v * v
        pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff
      }
      const rms = Math.sqrt(sum / pcm.length)
      if (meter) draw(pcm)
      onLevel?.(rms)
      send(pcm)
    }
    source.connect(node)
    node.connect(context.destination)
    if (meter) meter.fillStyle = getComputedStyle(canvas).getPropertyValue('--accent')
  }
  // 同一端口按序送达尾帧和确认。调用方等待确认后才取消输入并发送 stop。
  start.flush = () => flushing ??= new Promise((resolve, reject) => {
    signal.throwIfAborted()
    const timer = setTimeout(() => settleFlush(new DOMException('Recorder did not flush', 'TimeoutError')), 1500)
    settleFlush = error => {
      clearTimeout(timer)
      settleFlush = null
      node.port.onmessage = null
      if (error) reject(error)
      else resolve()
    }
    node.port.postMessage('flush')
  })
  return start
}
