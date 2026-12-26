import os
from tempfile import TemporaryDirectory
import logging
import numpy as np
import soundfile as sf

from app.engines.forced_alignment import resolve_words, valid_words
from app.pipeline.audio_preprocessor import convert_to_wav, get_audio_duration
from app.pipeline.sentence_segmenter import segment_sentences
from app.utils.result_parser import extract_words
import app.config as cfg

logger = logging.getLogger(__name__)


class ASRPipeline:
    def __init__(
        self,
        asr_engine,
        vad_engine,
        punc_engine=None,
        speaker_engine=None,
        speaker_service=None,
        tagger=None,
        scene_map=None,
        *, work_dir=None, settings=cfg, aligner=None,
    ):
        self.work_dir = work_dir
        self.settings = settings
        self.aligner = aligner
        self.asr = asr_engine
        self._remote = getattr(asr_engine, "is_remote", False) is True
        self.vad = vad_engine
        self.punc = punc_engine
        self.speaker = speaker_engine
        self.speaker_service = speaker_service    # 声纹库联动（None = 未启用）
        self.tagger = tagger                      # 音频打标引擎（None = 未启用）
        self._scene_map = scene_map               # 自定义场景映射（None = 内置默认）

    def run(
        self,
        audio_path: str,
        *,
        language: str | None = None,
        progress_callback=None,
        cancelled=None,
        identify_speakers: bool = False,
        options: dict | None = None,
    ) -> dict:
        """
        执行完整 ASR Pipeline。

        流程：
        0. ffmpeg 格式转换 → 16kHz WAV
        1. VAD 切片 → 处理用音频块（受 MAX_SEGMENT_DURATION 约束）
        2. 超长 segment 二次切分
        3. ASR 识别
        4. 标点恢复（可选）
        4.5 说话人分离（可选）：全局 VAD 时间轴聚类，先给 ASR 块打 speaker
        4.6 分句：把 ASR 处理块重组为句子（标点/停顿/说话人切换；max_segment 仅显式上限）
        4.7 句子级说话人标签精修 + 声纹识别（可选，进度 0.90→0.95）
        5. 合并结果，回算绝对时间戳
        6. 清理临时文件
        """
        # 按请求覆盖（缺省=服务端默认）；降级开关只能关、不能开启未加载模型
        opts = options or {}
        with_punc = opts.get("with_punc", True)
        with_words = opts.get("with_words", True)
        diarize = opts.get("diarize", True)
        max_segment = opts.get("max_segment")            # None → cfg
        id_threshold = opts.get("speaker_id_threshold")
        id_margin = opts.get("speaker_id_margin")
        return_speaker_id = bool(opts.get("return_speaker_id", False))
        # 合法但功能未启用的参数 → 软提示（不报错），随 result 返回
        align_enabled = self.asr.capabilities.word_timestamps or self.aligner is not None
        warnings = []
        if opts.get("with_punc") is True and self.punc is None:
            warnings.append("with_punc")
        if opts.get("with_words") is True and not align_enabled:
            warnings.append("with_words")
        if opts.get("diarize") is True and self.speaker is None:
            warnings.append("diarize")
        # 声纹识别真正能跑的前提：声纹库 + 说话人引擎 + diarize 同时就位（diarize 关时
        # 不聚类，identify/id 阈值全部失效）——任一缺失即软提示，避免静默丢弃
        spk_id_ready = self.speaker_service is not None and self.speaker is not None and diarize
        if opts.get("scene_preset") and (self.tagger is None or not self.settings.SCENE_ENABLE):
            warnings.append("scene_preset")
        if return_speaker_id and not (identify_speakers and spk_id_ready):
            warnings.append("return_speaker_id")
        if identify_speakers and not spk_id_ready:
            warnings.append("identify_speakers")
        if (id_threshold is not None or id_margin is not None) and not (identify_speakers and spk_id_ready):
            warnings.append("speaker_id_threshold/margin")

        with TemporaryDirectory(dir=self.work_dir) as chunk_dir:

            # 0. 格式转换
            if progress_callback:
                progress_callback(0.05)
            wav_path = os.path.join(chunk_dir, "input.wav")
            convert_to_wav(audio_path, wav_path)

            # 检查音频时长
            duration = get_audio_duration(wav_path)
            logger.info(f"[Pipeline] 音频转换完成: 时长={duration:.1f}s, 路径={wav_path}")
            if duration < self.settings.MIN_AUDIO_DURATION:
                raise ValueError(f"音频过短（{duration:.1f}s），最短要求 {self.settings.MIN_AUDIO_DURATION}s")
            if duration > self.settings.MAX_AUDIO_DURATION:
                raise ValueError(
                    f"音频过长（{duration:.0f}s），最大支持 {self.settings.MAX_AUDIO_DURATION}s，请分段上传"
                )

            # 1. VAD 切片
            if progress_callback:
                progress_callback(0.1)
            vad_segments = []
            if not (cancelled and cancelled()):
                vad_segments = self.vad.detect(wav_path)
                logger.info(f"[Pipeline] VAD 检测完成: {len(vad_segments)} 个语音段")

            if not vad_segments or (cancelled and cancelled()):
                result = {
                    "segments": [],
                    "full_text": "",
                    "language": language,
                    "align_enabled": align_enabled,
                    "punc_enabled": self.punc is not None,
                }
                if self.speaker is not None and diarize:
                    result["speakers"] = []
                if warnings:
                    result["warnings"] = warnings
                return result

            # 2. 合并相邻 VAD 段 + 切分写入 chunk 文件
            chunks = self._split_segments_to_chunks(
                wav_path, vad_segments, chunk_dir, max_segment, cancelled)
            total_chunks = len(chunks)
            logger.info(f"[Pipeline] 切片完成: {len(vad_segments)} 个 VAD 段 -> {total_chunks} 个 chunk")

            # 3. 批量 ASR 识别（按 batch 分批推理，每批之间更新进度）
            segments = []
            if cancelled and cancelled():
                logger.info("[Pipeline] 任务已取消，跳过 ASR 识别")
            elif self.asr.capabilities.batch:
                segments = self._transcribe_batched(
                    chunks, total_chunks, language, cancelled, progress_callback, with_words,
                )
            else:
                segments = self._transcribe_sequential(
                    chunks, total_chunks, language, cancelled, progress_callback, with_words,
                )

            # 4. 标点恢复（可选）
            if self.punc and with_punc:
                punc_count = 0
                for seg in segments:
                    if cancelled and cancelled():
                        break
                    if seg["text"] and seg["text"] != "[识别失败]":
                        try:
                            original = seg["text"]
                            seg["text"] = self.punc.restore(seg["text"])
                            if seg["text"] != original:
                                punc_count += 1
                        except Exception as e:
                            logger.warning(f"标点恢复失败，使用原始文本: {e}")
                logger.info(f"[Pipeline] 标点恢复完成: {punc_count}/{len(segments)} 个段落有变化")

            if with_words and align_enabled:
                paths = {chunk["offset_sec"]: chunk["path"] for chunk in chunks}
                for seg in segments:
                    if seg["text"] == "[识别失败]":
                        continue
                    aligner = None if cancelled and cancelled() else self.aligner
                    words = resolve_words(
                        seg["text"], seg.pop("words", None), seg["start"], seg["end"],
                        aligner, paths[seg["start"]], seg.get("language") or language)
                    if words:
                        seg["words"] = words
                    elif "with_words" not in warnings:
                        warnings.append("with_words")

            if self._remote:
                language = next((s["language"] for s in segments if s.get("language")), language)

            # 4.5 说话人分离（可选；容错：失败只丢标签，不破坏转写）。
            #     先在全局 VAD 时间轴聚类，给每个 ASR 处理块打 speaker——供 4.6 分句
            #     判定说话人切换；最终句子边界确定后（4.7）再按句精修标签。
            diar = None
            speakers_result = None
            speaker_active = (self.speaker is not None and diarize and segments
                              and not (cancelled and cancelled()))
            if speaker_active:
                if progress_callback:
                    progress_callback(0.90)
                try:
                    diar = self._run_diarization(wav_path, vad_segments, cancelled)
                    if diar is not None:
                        for seg in segments:
                            label = diar.label_for(seg["start"], seg["end"])
                            if label is not None:
                                seg["speaker"] = label
                except Exception as e:
                    logger.warning(f"说话人分离失败，跳过: {e}")
                    diar = None

            # 4.6 分句：把 ASR 处理块重组为句子（标点/停顿/说话人切换）。
            #     max_segment 仅在调用方显式给定时作为输出句长上限，缺省不按时长切。
            transcript_parts = []
            segments = segment_sentences(
                segments, max_segment=max_segment, long_pause_ms=self.settings.SENTENCE_LONG_PAUSE_MS,
                short_pause_ms=self.settings.SENTENCE_SHORT_PAUSE_MS, transcript_parts=transcript_parts)

            for seg in segments:
                if seg.get("words") and not valid_words(
                        seg["text"], seg["words"], seg["start"], seg["end"]):
                    del seg["words"]
                    if "with_words" not in warnings:
                        warnings.append("with_words")

            # 4.7 句子级说话人标签精修 + 声纹识别/自动登记（可选）
            if diar is not None:
                for seg in segments:
                    label = diar.label_for(seg["start"], seg["end"])
                    if label is not None:
                        seg["speaker"] = label
                speakers_result = diar.labels_in_order
                logger.info(
                    f"[Pipeline] 说话人分离完成: {len(speakers_result)} 人 {speakers_result}"
                )
                # 声纹识别 + 自动登记：speakers 升级为带 speaker_id/name 的映射表；
                # map_and_enroll_clusters 永不抛错（失败退回匿名）
                if (identify_speakers and self.speaker_service is not None
                        and not (cancelled and cancelled())):
                    mapping = self.speaker_service.map_and_enroll_clusters(
                        diar.clusters, id_threshold=id_threshold, id_margin=id_margin)
                    name_of = {m["label"]: m for m in mapping}
                    for seg in segments:
                        m = name_of.get(seg.get("speaker"))
                        if m and m.get("name"):
                            seg["speaker_name"] = m["name"]
                        # speaker_id 仅在客户端请求时落到段级（speakers[] 映射恒含 id）
                        if return_speaker_id and m and m.get("speaker_id"):
                            seg["speaker_id"] = m["speaker_id"]
                    speakers_result = mapping
                    named = sum(1 for m in mapping if m.get("name"))
                    logger.info(f"[Pipeline] 声纹识别完成: {named}/{len(mapping)} 簇有名")
            if speaker_active and progress_callback:
                progress_callback(0.95)

            # 4.8 通用音频标注（可选；容错旁路：失败只丢标签，不破坏转写）。
            #     滑窗打标 → audio_events 事件段 + per-segment scene（复用阶段0的 16k wav）。
            audio_events = None
            tagging_active = (self.tagger is not None and segments
                              and not (cancelled and cancelled()))
            if tagging_active:
                try:
                    audio_events = self._run_tagging(
                        wav_path, segments, scene_enable=self.settings.SCENE_ENABLE,
                        scene_preset=opts.get("scene_preset"))
                except Exception as e:
                    logger.warning(f"音频标注失败，跳过: {e}")
                    audio_events = None

            if progress_callback:
                progress_callback(1.0)

            result = {
                "segments": segments,
                "full_text": "".join(transcript_parts),
                "language": language,
                "align_enabled": align_enabled,
                "punc_enabled": self.punc is not None,
            }
            if speakers_result is not None:
                result["speakers"] = speakers_result
            if audio_events is not None:
                result["audio_events"] = audio_events
            if warnings:
                result["warnings"] = warnings
            return result

    def _transcribe_batched(
        self,
        chunks: list[dict],
        total_chunks: int,
        language: str | None,
        cancelled,
        progress_callback,
        with_words=True,
    ) -> list[dict]:
        """按 batch 分批调用 ASR 推理，每批之间更新进度和检查取消"""
        batch_size = getattr(self.asr, "batch_size", None) or self.settings.ASR_BATCH_SIZE
        segments: list[dict] = []
        processed = 0

        logger.info(
            f"[Pipeline] ASR 批量处理: {total_chunks} 个 chunk, batch_size={batch_size}"
        )

        word_options = {"with_words": with_words} if self.asr.capabilities.word_timestamps else {}
        for batch_start in range(0, total_chunks, batch_size):
            if cancelled and cancelled():
                logger.info(
                    f"[Pipeline] 任务已取消，已完成 {processed}/{total_chunks} 个 chunk"
                )
                break

            batch_end = min(batch_start + batch_size, total_chunks)
            batch_chunks = chunks[batch_start:batch_end]
            batch_paths = [c["path"] for c in batch_chunks]

            logger.info(
                f"[Pipeline] ASR 推理批次 {batch_start // batch_size + 1}: "
                f"chunk {batch_start + 1}-{batch_end}/{total_chunks}"
            )

            try:
                batch_results = self.asr.batch_transcribe(
                    audio_paths=batch_paths,
                    language=language,
                    **word_options,
                )
            except Exception as e:
                logger.error(f"批次推理失败，回退到逐条处理: {e}")
                fallback = self._transcribe_sequential(
                    chunks[batch_start:], total_chunks, language,
                    cancelled, progress_callback, with_words,
                )
                segments.extend(fallback)
                break

            if len(batch_results) != len(batch_chunks):
                logger.error(
                    f"批次结果数不匹配: 期望 {len(batch_chunks)}, 得到 {len(batch_results)}，"
                    "回退到逐条处理"
                )
                fallback = self._transcribe_sequential(
                    chunks[batch_start:], total_chunks, language,
                    cancelled, progress_callback, with_words,
                )
                segments.extend(fallback)
                break

            for chunk_info, result in zip(batch_chunks, batch_results):
                text = result.text
                words = extract_words(result, chunk_info["offset_sec"]) if word_options.get("with_words") else None

                segment = {
                    "start": chunk_info["offset_sec"],
                    "end": chunk_info["offset_sec"] + chunk_info["duration_sec"],
                    "text": text,
                    "language": result.language,
                }
                if words:
                    segment["words"] = words
                if chunk_info.get("split_after"):
                    segment["split_after"] = True
                if text.strip():
                    segments.append(segment)

            processed = batch_end
            logger.info(
                f"[Pipeline] ASR 进度: {processed}/{total_chunks} 个 chunk 完成"
            )
            if progress_callback:
                progress_callback(0.1 + 0.8 * processed / total_chunks)

        return segments

    def _transcribe_sequential(
        self,
        chunks: list[dict],
        total_chunks: int,
        language: str | None,
        cancelled,
        progress_callback,
        with_words=True,
    ) -> list[dict]:
        """逐 chunk 串行 ASR 识别（fallback 路径）"""
        segments = []
        word_options = {"with_words": with_words} if self.asr.capabilities.word_timestamps else {}
        for i, chunk_info in enumerate(chunks):
            if cancelled and cancelled():
                logger.info(f"[Pipeline] 任务已取消，已完成 {i}/{total_chunks} 个 chunk")
                break

            logger.info(
                f"[Pipeline] ASR 处理中: chunk {i + 1}/{total_chunks} "
                f"({chunk_info['offset_sec']:.1f}s ~ "
                f"{chunk_info['offset_sec'] + chunk_info['duration_sec']:.1f}s)"
            )
            try:
                results = self.asr.transcribe(
                    audio_path=chunk_info["path"],
                    language=language,
                    **word_options,
                )
                if self._remote and cancelled and cancelled():
                    break
                text = results.text
                words = extract_words(results, chunk_info["offset_sec"]) if word_options.get("with_words") else None

                segment = {
                    "start": chunk_info["offset_sec"],
                    "end": chunk_info["offset_sec"] + chunk_info["duration_sec"],
                    "text": text,
                    "language": results.language,
                }
                if words:
                    segment["words"] = words
                if chunk_info.get("split_after"):
                    segment["split_after"] = True

                if text.strip():
                    segments.append(segment)
            except Exception as e:
                if self._remote:
                    raise
                logger.error(f"chunk {i} 识别失败: {e}")
                segments.append({
                    "start": chunk_info["offset_sec"],
                    "end": chunk_info["offset_sec"] + chunk_info["duration_sec"],
                    "text": "[识别失败]",
                })

            if progress_callback:
                progress_callback(0.1 + 0.8 * (i + 1) / total_chunks)
        return segments

    def _run_diarization(self, wav_path: str, vad_segments: list[tuple[int, int]], cancelled=None):
        """说话人分离：原始 VAD 段（合并前）滑窗 → embedding → 全局聚类。

        返回 DiarizationResult（label_for 投票 + clusters 衔接面，声纹库 V 系列用），取消时返回 None。
        延迟导入：speaker 关闭时本模块零额外依赖。
        """
        from app.engines.speaker_embedding_engine import make_windows
        from app.runtime.speaker_cluster import DiarizationResult, cluster_offline

        windows: list[tuple[float, float]] = []
        for start_ms, end_ms in vad_segments:
            windows.extend(make_windows(start_ms / 1000.0, end_ms / 1000.0))
        if not windows:
            return DiarizationResult([], [], [])

        # 窗数上限抽稀：规避超长音频谱聚类 N² 亲和阵内存
        if len(windows) > self.settings.SPEAKER_MAX_WINDOWS:
            k = -(-len(windows) // self.settings.SPEAKER_MAX_WINDOWS)
            windows = windows[::k]
            logger.info(f"[Pipeline] 说话人滑窗抽稀: 每 {k} 取 1 → {len(windows)} 窗")

        wav, _sr = sf.read(wav_path, dtype="float32")  # 阶段 0 已保证 16k 单声道
        if cancelled and cancelled():
            return None
        embeddings = self.speaker.embed_windows(wav, windows)
        if cancelled and cancelled():
            return None
        labels = cluster_offline(embeddings, max_speakers=self.settings.SPEAKER_MAX)
        return DiarizationResult(windows, labels, embeddings)

    def _run_tagging(self, wav_path: str, segments: list[dict],
                     scene_enable: bool = True, scene_preset: str | None = None) -> list[dict]:
        """通用音频打标：非重叠滑窗 predict_window → audio_events 事件段 + per-seg scene。

        复用阶段0已保证的 16k 单声道 wav；逐窗 top-k 经 onset/offset 聚合成事件段
        （不逐窗全量落库，规避 result/tasks.db 膨胀）。scene_enable 时按段时间窗投票
        写 seg["scene"]。延迟导入：打标关闭时本路径零额外依赖。返回 audio_events。
        """
        from app.runtime import audio_tagging, scene_mapper

        wav, sr = sf.read(wav_path, dtype="float32")   # 阶段 0 已保证 16k 单声道
        if wav.ndim > 1:
            wav = wav.mean(axis=1)
        if len(wav) == 0:
            return []

        windows = audio_tagging.tag_windows(
            self.tagger, wav, sr, self.settings.AUDIO_TAGGING_INTERVAL_MS, self.settings.AUDIO_TAGGING_TOPK)
        audio_events = audio_tagging.events_from_windows(windows)

        # per-segment scene：对每个 ASR 句，用其时间窗内各窗 scene 投票
        if scene_enable and windows:
            silence_dbfs = self.settings.SCENE_SILENCE_DBFS
            # per-request 预设覆盖服务端默认（缺省=服务端生效权重）
            if scene_preset:
                _p = scene_mapper.resolve_preset(scene_preset)
                vocal_priority, singing_min, singing_bias = (
                    _p["vocal_priority"], _p["singing_min"], _p["singing_bias"])
            else:
                vocal_priority = self.settings.SCENE_VOCAL_PRIORITY
                singing_min = self.settings.SCENE_SINGING_MIN
                singing_bias = self.settings.SCENE_SINGING_BIAS
            weights = self.settings.SCENE_WEIGHTS or None
            for s in segments:
                s_start = int(s["start"] * 1000)
                s_end = int(s["end"] * 1000)
                # 与段重叠的窗 + 重叠时长权重：大部分落在段外的跨界窗按比例压低，
                # 不让「说话结束后 BGM 恢复」的尾窗整窗拉高 music
                seg_scores, seg_ov, dbfs_acc = [], [], 0.0
                for (ws, we, _top, scores, dbfs) in windows:
                    ov = min(we, s_end) - max(ws, s_start)
                    if ov > 0:
                        seg_scores.append(scores)
                        seg_ov.append(ov)
                        dbfs_acc += dbfs * ov
                if seg_scores:
                    bs = scene_mapper.mean_bucket_scores(                    # 各桶重叠加权平均（+桶权重）
                        seg_scores, self._scene_map, weights=weights, window_weights=seg_ov)
                    seg_dbfs = dbfs_acc / (sum(seg_ov) or 1.0)
                    label, _ = scene_mapper.classify_buckets(               # 聚合后定主场景
                        bs, seg_dbfs, silence_dbfs=silence_dbfs, vocal_priority=vocal_priority,
                        singing_min=singing_min, singing_bias=singing_bias)
                    if self.settings.SCENE_LYRICS_AWARE:
                        # 转写文本作人声证据：带伴奏歌声 PANNs 常只给 music，靠歌词救回 singing
                        txt = (s.get("text") or "").strip()
                        has_text = bool(txt) and txt != "[识别失败]"
                        label = scene_mapper.refine_scene_with_text(
                            label, bs, has_text, speech_min=self.settings.SCENE_SPEECH_MIN)
                    s["scene"] = label
                    s["scene_scores"] = bs

        logger.info(f"[Pipeline] 音频标注完成: {len(windows)} 窗 → {len(audio_events)} 事件段")
        return audio_events

    def _merge_vad_segments(
        self,
        vad_segments: list[tuple[int, int]],
        max_segment_sec: float | None = None,
    ) -> list[tuple[int, int]]:
        """
        贪心合并相邻 VAD 段：从第一段开始，持续追加后续段，
        直到合并后总跨度（首段 start 到末段 end）超过 max_segment_sec（缺省=cfg），
        则切出一组，开始新的一组。保留段间静音以维持时间戳准确性。
        """
        if not vad_segments:
            return []

        max_span_ms = int((max_segment_sec or self.settings.MAX_SEGMENT_DURATION) * 1000)
        merged = []
        group_start, group_end = vad_segments[0]

        for start_ms, end_ms in vad_segments[1:]:
            # 如果追加后总跨度仍在阈值内，合并
            if end_ms - group_start <= max_span_ms:
                group_end = end_ms
            else:
                merged.append((group_start, group_end))
                group_start, group_end = start_ms, end_ms

        merged.append((group_start, group_end))
        return merged

    @staticmethod
    def _find_quiet_cut(data, sr, target, window, frame_ms=20, dip_ratio=0.5):
        """在 [target-window, target+window] 内找最安静帧作为切点（落在停顿中点）。

        无明显停顿（区域能量平坦/静音）时回退到名义切点 target，保持确定性。
        返回样本下标。
        """
        lo = max(0, int(target - window))
        hi = min(len(data), int(target + window))
        if hi - lo < int(0.1 * sr):
            return target
        fr = max(1, int(frame_ms / 1000 * sr))
        region = data[lo:hi]
        n = (len(region) - fr) // fr + 1
        if n <= 0:
            return target
        rms = np.empty(n, dtype=np.float64)
        for i in range(n):
            f = region[i * fr:i * fr + fr]
            rms[i] = float(np.sqrt(np.mean(np.square(f, dtype=np.float64)))) if len(f) else 0.0
        med = float(np.median(rms))
        if med <= 1e-6:                       # 平坦/静音 → 名义切点（确定性，单测可控）
            return target
        k = int(np.argmin(rms))
        if rms[k] < dip_ratio * med:          # 存在明显能量低谷（停顿）→ 谷中点下刀
            return lo + k * fr + fr // 2
        return target

    def _split_segments_to_chunks(
        self,
        wav_path: str,
        vad_segments: list[tuple[int, int]],
        chunk_dir: str,
        max_segment_sec: float | None = None,
        cancelled=None,
    ) -> list[dict]:
        """
        合并相邻 VAD 段后切分音频，超长「连续语音段」在最安静处二次切分。

        两个阈值解耦（关键）：
        - 合并跨度上限 merge_max（=max_segment_sec 或 MAX_SEGMENT_DURATION）：相邻 VAD 段
          的合并发生在静音间隙处，安全。
        - 强制二次切分阈值 force_max（恒为 MAX_ASR_CHUNK_DURATION，显存/质量旋钮）：仅当
          「单个连续语音段」超过此值才切，且切在最安静处（停顿），避免把连续语句切在词中
          间导致边界词重复识别/漏字。force_max 远大于 merge_max，故大多数连续语句整段送 ASR。
          注意 force_max 不随显式 max_segment 变动——max_segment 只作句子输出上限（见
          sentence_segmenter），若令其压低 force_max 会重新引入词中切分。

        返回:
            [{"path": str, "offset_sec": float, "duration_sec": float, "split_after"?: bool}, ...]
            split_after=True 标记 force-split 产生的人为切点（供边界去重精准定位）。
        """
        data, sr = sf.read(wav_path)
        merge_max = max_segment_sec if max_segment_sec is not None else self.settings.MAX_SEGMENT_DURATION
        force_max = self.settings.MAX_ASR_CHUNK_DURATION

        # 先合并碎片段（仅在静音间隙处合并）
        merged = self._merge_vad_segments(vad_segments, merge_max)
        logger.info(
            f"VAD 段合并: {len(vad_segments)} -> {len(merged)} "
            f"(合并阈值={merge_max}s, 强制切分阈值={force_max}s)"
        )

        chunks = []
        idx = 0

        for start_ms, end_ms in merged:
            if cancelled and cancelled():
                break
            start_sample = int(start_ms / 1000 * sr)
            end_sample = int(end_ms / 1000 * sr)
            segment_data = data[start_sample:end_sample]
            segment_duration = len(segment_data) / sr

            if segment_duration <= force_max:
                chunk_path = os.path.join(chunk_dir, f"chunk_{idx:04d}.wav")
                sf.write(chunk_path, segment_data, sr)
                chunks.append({
                    "path": chunk_path,
                    "offset_sec": start_ms / 1000,
                    "duration_sec": segment_duration,
                })
                idx += 1
            else:
                # 单段连续语音超长：在最安静处下刀（无明显停顿则回退到名义切点）
                sub_samples = int(force_max * sr)
                window = int(min(force_max * 0.5, 2.5) * sr)
                offset = 0
                while offset < len(segment_data):
                    if cancelled and cancelled():
                        return chunks
                    if len(segment_data) - offset <= sub_samples + window:
                        end = len(segment_data)              # 末块到结尾，免切出过短尾巴
                    else:
                        end = self._find_quiet_cut(
                            segment_data, sr, offset + sub_samples, window)
                        if end <= offset:
                            end = min(offset + sub_samples, len(segment_data))
                    sub_data = segment_data[offset:end]
                    chunk_path = os.path.join(chunk_dir, f"chunk_{idx:04d}.wav")
                    sf.write(chunk_path, sub_data, sr)
                    chunk_offset_sec = start_ms / 1000 + offset / sr
                    chunks.append({
                        "path": chunk_path,
                        "offset_sec": chunk_offset_sec,
                        "duration_sec": len(sub_data) / sr,
                        "split_after": end < len(segment_data),   # 非末子块=force-split 人为切点
                    })
                    offset = end
                    idx += 1

        logger.info(f"切分完成: {len(merged)} 个合并段 -> {len(chunks)} 个 chunk")
        return chunks
