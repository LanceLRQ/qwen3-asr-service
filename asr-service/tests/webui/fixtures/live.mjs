import { expect, url } from './mock.mjs'

export const live = {
  enabled: true, backend: 'vad-offline', language_hint: true, output_toggles: true, speaker_labels: true,
  speaker_identification: true, speaker_tunable: true, noise_filter_tunable: true,
  endpoint_tunable: true, word_timestamps: true, partial_results: false,
  features: {
    punctuation: { native: true, auxiliary: null, can_disable: false },
    word_timestamps: { native: true, auxiliary: 'aligner', can_disable: true },
    speaker_labels: { native: false, auxiliary: 'speaker', can_disable: true },
  },
}

export async function visit(page, fixture, stream = live) {
  fixture.caps.stream = stream
  await page.addInitScript(() => {
    const stats = window.stats = { permissions: 0, tracks: 0, contexts: 0, decodes: 0, frames: 0, sent: [], events: [] }
    window.sockets = []
    window.WebSocket = class {
      static OPEN = 1
      static CLOSING = 2
      bufferedAmount = 0
      readyState = 1
      constructor() {
        window.sockets.push(this)
        queueMicrotask(() => this.onopen?.())
      }
      emit(message) {
        this.onmessage?.({ data: JSON.stringify(message) })
      }
      send(data) {
        if (typeof data === 'string') stats.sent.push(JSON.parse(data))
        else stats.frames++
        stats.events.push(typeof data === 'string' ? JSON.parse(data).type : data.byteLength)
      }
      close(code = 1000) {
        this.readyState = 3
        this.onclose?.({ code })
      }
    }
    navigator.mediaDevices.enumerateDevices = async () => [{ kind: 'audioinput', label: 'USB', deviceId: 'usb' }]
    navigator.mediaDevices.getUserMedia = async () => {
      stats.permissions++
      if (window.rejectDevice) throw new DOMException('test device', window.rejectDevice)
      stats.tracks++
      const track = window.track = new EventTarget()
      track.stop = () => stats.tracks--
      return { getTracks: () => [track] }
    }
    window.AudioContext = class {
      sampleRate = 16000
      audioWorklet = { addModule: async path => { await fetch(path) } }
      constructor() { stats.contexts++ }
      createMediaStreamSource() { return { connect() {}, disconnect() {} } }
      close() { stats.contexts-- }
    }
    window.AudioWorkletNode = class {
      constructor() { window.processor = this }
      port = { close() {}, postMessage(message) {
        if (message === 'flush') {
          this.onmessage?.({ data: new Float32Array(17) })
          this.onmessage?.({ data: 'flushed' })
        }
      } }
      connect() {}
      disconnect() {}
    }
    window.OfflineAudioContext = class {
      async decodeAudioData() { stats.decodes++; return { length: 3200, numberOfChannels: 1, getChannelData: () => new Float32Array(3200) } }
      createBufferSource() { return { connect() {}, start() {} } }
      async startRendering() { return { getChannelData: () => new Float32Array(3200) } }
    }
  })
  await page.goto(url + '/stream')
  await expect(page.locator('.svc-host.ok')).toBeVisible()
}

export async function handshake(page, index, stream = live) {
  await expect.poll(() => page.evaluate(() => window.sockets.length)).toBe(index + 1)
  await page.evaluate(({ index, stream }) => {
    const { enabled, backend, ...capabilities } = stream
    window.sockets[index].emit({ type: 'session.created', protocol: 'qwen3-asr-stream',
      protocol_version: '1.0', mode: 'standard', sample_rate: 16000, backend, capabilities,
      limits: { max_frame_bytes: 2097152, max_backlog_bytes: 8388608 } })
  }, { index, stream })
}
