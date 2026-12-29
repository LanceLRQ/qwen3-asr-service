"""FSMN-VAD 在线分块封装：复用已加载的 VAD 模型权重，按块喂音频做实时断句。

每会话独立 cache（仅共享只读权重）。feed / flush 返回句边界事件列表。

FunASR 在线 VAD 真实调用与返回语义已对照已装 funasr==1.3.1 核实
（funasr/models/fsmn_vad_streaming/model.py:inference）：
    model.generate(input=chunk, cache=cache, is_final=bool, chunk_size=ms, fs=16000)
    → [{"key":..., "value": segments}]
    value 中每个区间（model.py:576 注释确认）：
        [beg, -1]  → 语音开始（start）
        [-1, end]  → 语音结束（end）
        [beg, end] → 完整语音段（complete）
        []         → 本块无事件
"""
import numpy as np


class StreamingVADEngine:
    """单会话 FSMN-VAD，边界事件使用相对会话起点的毫秒。"""

    def __init__(self, generate, chunk_ms: int, max_end_silence_ms: int):
        self._generate = generate
        self._chunk_ms = chunk_ms
        self._silence_ms = max_end_silence_ms
        self._cache = {}
        self._samples = 0
        self._offset_samples = 0

    def feed(self, pcm16k: np.ndarray) -> list[dict]:
        if self._cache is None:
            raise RuntimeError("在线 VAD 会话已关闭")
        self._samples += pcm16k.size
        return self._process(pcm16k, False)

    def flush(self) -> list[dict]:
        if not self._samples or self._cache is None:
            return []
        try:
            return self._process(np.zeros(0, dtype=np.float32), True)
        finally:
            # 兼容协议允许 commit 后继续喂音频。新缓存的事件从零开始计时。
            self._offset_samples += self._samples
            self._samples = 0
            self._cache = {}

    def close(self):
        self._cache = None

    def _process(self, samples, final):
        res = self._generate(
            input=samples, cache=self._cache, is_final=final, chunk_size=self._chunk_ms,
            fs=16000, disable_pbar=True, max_end_silence_time=self._silence_ms)
        events: list[dict] = []
        if not res or len(res) == 0:
            return events
        value = res[0].get("value", []) or []
        offset_ms = self._offset_samples // 16
        for pair in value:
            if len(pair) != 2:
                continue
            beg, end = pair
            if beg != -1 and end == -1:
                events.append({"type": "start", "start": offset_ms + int(beg), "end": None})
            elif beg == -1 and end != -1:
                events.append({"type": "end", "start": None, "end": offset_ms + int(end)})
            elif beg != -1 and end != -1:
                events.append({"type": "complete", "start": offset_ms + int(beg), "end": offset_ms + int(end)})
            # [-1, -1] 等异常区间忽略
        return events
