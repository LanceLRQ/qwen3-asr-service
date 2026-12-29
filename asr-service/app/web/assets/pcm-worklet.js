/* 麦克风采集。音频线程将单声道输入重采样到 16 kHz，输出端保持静音。
 * 主线程确认收帧，避免页面卡顿时消息队列无限积压。
 */
class PCMWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Float32Array(2048);
    this.used = this.pending = this.sum = this.weight = 0;
    this.port.onmessage = ({ data }) => {
      if (data === 'ack') this.pending--;
      if (data !== 'flush' || this.stopped) return;
      this.stopped = true;
      if (this.weight) this.frame[this.used++] = this.sum / this.weight;
      if (this.used) this.postFrame();
      this.port.postMessage('flushed');
    };
  }

  postFrame() {
    const frame = this.frame.subarray(0, this.used);
    this.port.postMessage(frame, [frame.buffer]);
    this.pending++;
    this.used = 0;
    if (!this.stopped) this.frame = new Float32Array(2048);
  }

  process(inputs) {
    if (this.stopped) return false;
    const ch = inputs[0]?.[0];
    if (!ch || this.overflow) return true;
    // 以整数计量输入样本在目标采样周期内的占比，跨音频块保留余量。
    for (let i = 0; i < ch.length; i++) {
      let left = 16000;
      while (left > 0) {
        const n = Math.min(left, sampleRate - this.weight);
        this.sum += ch[i] * n;
        this.weight += n;
        left -= n;
        if (this.weight < sampleRate) continue;
        this.frame[this.used++] = this.sum / this.weight;
        this.sum = this.weight = 0;
        if (this.used === this.frame.length) {
          if (this.pending >= 8) {
            this.overflow = true;
            this.port.postMessage('overflow');
            return true;
          }
          this.postFrame();
        }
      }
    }
    return true;
  }
}

registerProcessor('pcm-worklet', PCMWorklet);
