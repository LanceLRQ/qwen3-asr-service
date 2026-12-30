import './common.js'
import { LanguagePicker, ParamHelp } from './parameters.js'
import { newSession, streamControls } from './session.js'

(function () {
  'use strict';
  const { ref, shallowRef, reactive, computed, watch, onBeforeUnmount } = Vue;
  const { fmtMs, fmtBytes, spkIdx, apiKey, mountApp, makeT, locale, tr, ready, service,
    refreshService, reportAuth, openKey, loadPolicy, recordFailure, popup, sceneLabel, sceneCls } = window.AsrCommon;

  const M = {
    zh: {
      // 页面标题
      'page.title': '实时转写 - Qwen3-ASR Service',
      // 能力告警
      'cap.warning': '当前服务未启用实时转写。',
      // 状态条（statusKey → 文案）
      'st.idle': '未连接', 'st.connecting': '连接中…', 'st.connected': '已连接 · {0}',
      'st.recording': '录音中…', 'st.pushing': '推流中…', 'st.loadingFf': '正在加载转码器 (ffmpeg-wasm)…',
      'st.micStopped': '已停止，等待末段结果…', 'st.fileStopped': '已停止推流，等待末段结果…', 'st.fileDone': '推流完成，等待末段结果…',
      'st.disconnected': '已断开', 'st.disconnectedCode': '已断开 ({0})',
      'st.sessionClosed': '收尾完成', 'st.forced': '已强制结束',
      // 会话协议卡片：标量标签（版本/模式/后端/采样率；协议 ID 以等宽原样呈现，无需标签）
      'cap.version': 'v', 'cap.mode': '模式', 'cap.backend': '后端',
      'cap.sampleRate': '采样率', 'cap.capabilities': '能力',
      // 会话协议卡片（输入源下方）
      'sess.title': '会话协议',
      'cap.flag.partial_results': '增量结果', 'cap.flag.word_timestamps': '词级时间戳',
      'cap.flag.languages_auto': '自动语种', 'cap.flag.speaker_labels': '说话人分离',
      'cap.flag.speaker_identification': '声纹识别', 'cap.flag.noise_filter_tunable': '降噪可调',
      'cap.flag.speaker_tunable': '说话人可调', 'cap.flag.endpoint_tunable': '断句可调',
      'cap.flag.language_hint': '语言提示', 'cap.flag.chunk_size_tunable': '解码块长可调',
      'cap.flag.scene_preset_tunable': '场景预设可调',
      'cap.flag.output_toggles': '输出可控', 'cap.flag.scene': '场景识别',
      'scene.preset': '场景预设',
      'preset.balanced': '均衡（人声优先）', 'preset.live': '直播（人声优先+清唱偏置）',
      'preset.music': '音乐优先',
      'cap.tip.partial_results': 'vLLM 原生流式和远端 Qwen 流式后端支持句中更新',
      // 诊断指标
      'diag.sent': '发送速率', 'diag.recv': '接收速率', 'diag.buf': '发送缓冲',
      'diag.frame': '最大帧', 'diag.stall': '渲染延迟',
      'diag.unit.frame': '帧/s', 'diag.unit.msg': '条/s', 'diag.unit.kb': 'KB',
      'diag.unit.sample': '样本', 'diag.unit.ms': 'ms',
      // 输入源面板
      'panel.input': '输入源', 'input.langPlaceholder': '自动检测，如 zh / en',
      'input.identify': '匹配声纹库，可能自动登记',
      'input.returnId': '返回声纹 ID（UUID，供客户端记忆）',
      // 声纹登记面板
      'spk.panel': '声纹登记', 'spk.empty': '说话后此处列出本场说话人',
      'spk.consent': '我已获得说话人同意（声纹属生物识别信息）',
      'spk.namePlaceholder': '输入姓名',
      'spk.enroll': '登记', 'spk.enrolled': '已登记',
      'spk.idTip': '点击复制 UUID',
      // 高级设置（随 start 消息按会话覆盖）
      'adv.title': '高级设置',
      'adv.hint': '留空沿用服务默认值。开始后锁定本场设置。',
      'adv.noiseFilter': '段级降噪过滤', 'adv.energyFloor': '能量门 (dBFS)', 'adv.snrMin': '信噪比门 (dB)',
      'adv.endSilence': '断句尾静音 (ms)', 'adv.segmentSec': '长句切分 (秒)',
      'adv.chunkSize': '解码块长 (秒)',
      'adv.speaker': '说话人', 'adv.diarize': '说话人分离', 'adv.spkThreshold': '归簇阈值 (余弦)', 'adv.spkMinSeg': '短段门槛 (ms)', 'adv.spkMax': '说话人上限',
      'adv.idThreshold': '识别阈值 (余弦)', 'adv.idMargin': '区分余量 (余弦)',
      'adv.punc': '额外标点恢复', 'adv.words': '词级时间戳', 'adv.default': '默认',
      'warn.ignored': '以下参数未生效：{0}', 'warn.failed': '{0}不完整',
      'tab.mic': '麦克风', 'tab.file': '文件模拟',
      // 麦克风
      'mic.start': '开始录音', 'mic.stop': '停止录音', 'mic.forceClose': '强制断开',
      'mic.hint': '点击后授权麦克风，边说边转写。',
      // 文件模拟
      'file.dragHint': '点击或拖拽选择音频文件',
      'file.frameNote': '解码后分帧推流，每帧最长 200 ms',
      'file.useFfmpeg': '用 ffmpeg-wasm 解码（兼容更多格式）',
      'file.ffmpegTip': '遇到浏览器无法解码的封装/编码时启用。按需加载 ffmpeg-wasm 转码器：需外网，首次约 25–30MB；加载失败自动回退浏览器原生解码。',
      'file.ffLoading': '正在加载转码器 (ffmpeg-wasm)，首次约 25–30MB…',
      'file.noThrottle': '不限速（自适应最大速率）',
      'file.start': '开始模拟推流', 'file.stop': '停止', 'file.forceClose': '强制断开',
      'file.longHint': '默认浏览器原生解码 → 转 16k 单声道 → 200ms 分帧推流，模拟实时输入。勾选不限速时按服务端积压上限自适应控速，积压过多时服务可能断开连接。',
      // 提示与错误
      'err.authFailed': '鉴权失败：请检查 API Key。',
      'err.concurrencyFull': '并发会话已满（1013）。',
      'err.notReady': '实时端点未就绪，请检查服务状态。',
      // 转写结果
      'panel.result': '转写结果', 'result.waiting': '等待音频输入…', 'result.divider': '新会话',
      // 协议日志
      'log.title': '协议日志', 'log.clear': '清空', 'log.empty': '（暂无消息）',
    },
    en: {
      'page.title': 'Live Transcription - Qwen3-ASR Service',
      'cap.warning': 'Live transcription is disabled.',
      'st.idle': 'Disconnected', 'st.connecting': 'Connecting…', 'st.connected': 'Connected · {0}',
      'st.recording': 'Recording…', 'st.pushing': 'Streaming…', 'st.loadingFf': 'Loading transcoder (ffmpeg-wasm)…',
      'st.micStopped': 'Stopped, waiting for final segment…', 'st.fileStopped': 'Stream stopped, waiting for final segment…', 'st.fileDone': 'Streaming done, waiting for final segment…',
      'st.disconnected': 'Disconnected', 'st.disconnectedCode': 'Disconnected ({0})',
      'st.sessionClosed': 'Finalized', 'st.forced': 'Force closed',
      'cap.version': 'v', 'cap.mode': 'Mode', 'cap.backend': 'Backend',
      'cap.sampleRate': 'Sample rate', 'cap.capabilities': 'Capabilities',
      'sess.title': 'Session protocol',
      'cap.flag.partial_results': 'Partial results', 'cap.flag.word_timestamps': 'Word timestamps',
      'cap.flag.languages_auto': 'Auto language', 'cap.flag.speaker_labels': 'Speaker labels',
      'cap.flag.speaker_identification': 'Speaker ID', 'cap.flag.noise_filter_tunable': 'Denoise tunable',
      'cap.flag.speaker_tunable': 'Speaker tunable', 'cap.flag.endpoint_tunable': 'Endpoint tunable',
      'cap.flag.language_hint': 'Language hints', 'cap.flag.chunk_size_tunable': 'Chunk size tunable',
      'cap.flag.scene_preset_tunable': 'Scene preset tunable',
      'cap.flag.output_toggles': 'Output toggles', 'cap.flag.scene': 'Scene',
      'scene.preset': 'Scene preset',
      'preset.balanced': 'Balanced (vocal-priority)', 'preset.live': 'Live (vocal + a-cappella bias)',
      'preset.music': 'Music-first',
      'cap.tip.partial_results': 'Available with native vLLM streaming or the remote Qwen streaming backend',
      'diag.sent': 'Send rate', 'diag.recv': 'Recv rate', 'diag.buf': 'Send buffer',
      'diag.frame': 'Max frame', 'diag.stall': 'Render lag',
      'diag.unit.frame': 'fr/s', 'diag.unit.msg': 'msg/s', 'diag.unit.kb': 'KB',
      'diag.unit.sample': 'samples', 'diag.unit.ms': 'ms',
      'panel.input': 'Input source', 'input.langPlaceholder': 'Auto, e.g. zh / en',
      'input.identify': 'Match voiceprints. May auto-enroll.',
      'input.returnId': 'Return voiceprint ID (UUID, for the client to remember)',
      'spk.panel': 'Voiceprint enrollment', 'spk.empty': 'Speakers will be listed here once they talk',
      'spk.consent': 'I have the speaker’s consent (voiceprint is biometric data)',
      'spk.namePlaceholder': 'Enter a name',
      'spk.enroll': 'Enroll', 'spk.enrolled': 'Enrolled',
      'spk.idTip': 'Click to copy UUID',
      'adv.title': 'Advanced settings',
      'adv.hint': 'Empty fields use service defaults. Settings lock during a session.',
      'adv.noiseFilter': 'Segment denoise gate', 'adv.energyFloor': 'Energy gate (dBFS)', 'adv.snrMin': 'SNR gate (dB)',
      'adv.endSilence': 'End silence (ms)', 'adv.segmentSec': 'Max segment (s)',
      'adv.chunkSize': 'Decoding chunk (s)',
      'adv.speaker': 'Speaker', 'adv.diarize': 'Speaker diarization', 'adv.spkThreshold': 'Cluster threshold (cosine)', 'adv.spkMinSeg': 'Min segment (ms)', 'adv.spkMax': 'Max speakers',
      'adv.idThreshold': 'ID threshold (cosine)', 'adv.idMargin': 'ID margin (cosine)',
      'adv.punc': 'Restore punctuation', 'adv.words': 'Word timestamps', 'adv.default': 'default',
      'warn.ignored': 'Ignored options: {0}', 'warn.failed': 'Incomplete processing: {0}',
      'tab.mic': 'Microphone', 'tab.file': 'File simulation',
      'mic.start': 'Start recording', 'mic.stop': 'Stop recording', 'mic.forceClose': 'Force disconnect',
      'mic.hint': 'Grant microphone access, then speak to transcribe live.',
      'file.dragHint': 'Click or drag to select an audio file',
      'file.frameNote': 'Streams decoded audio in frames of up to 200 ms.',
      'file.useFfmpeg': 'Decode with ffmpeg-wasm (more formats)',
      'file.ffmpegTip': 'Enable for containers/codecs the browser cannot decode. Lazily loads the ffmpeg-wasm transcoder: needs internet, ~25–30MB on first use; falls back to native decoding on failure.',
      'file.ffLoading': 'Loading transcoder (ffmpeg-wasm), ~25–30MB on first use…',
      'file.noThrottle': 'Unthrottled (adaptive max rate)',
      'file.start': 'Start streaming', 'file.stop': 'Stop', 'file.forceClose': 'Force disconnect',
      'file.longHint': 'Defaults to native browser decoding → converts to 16k mono → frames at 200ms to simulate live input. When unthrottled, the rate adapts to the server backlog limit but excessive backlog may interrupt streaming.',
      'err.authFailed': 'Authentication failed: please check the API Key.',
      'err.concurrencyFull': 'Concurrent sessions are full (1013).',
      'err.notReady': 'Live endpoint not ready. Check service status.',
      'panel.result': 'Transcription', 'result.waiting': 'Waiting for audio input…', 'result.divider': 'New session',
      'log.title': 'Protocol log', 'log.clear': 'Clear', 'log.empty': '(no messages)',
    },
  };
  const t = makeT(M);

  // 主场景桶的概率后缀（该桶有分即显示，含文本救回的低分歌声；非内容桶 silence/other 无分则只留标签）
  function scenePct(scores, key) {
    return (scores && scores[key] != null) ? ' ' + Math.round(scores[key] * 100) + '%' : '';
  }

  const AppBody = {
    components: { LanguagePicker, ParamHelp },
    setup() {
      const streamState = ref('idle');
      const busy = computed(() => streamState.value !== 'idle');
      const source = ref('mic');
      const setupOpen = ref(false), workspace = ref(null), optionsPanel = ref(null);
      const statusKey = ref('idle'), statusDetail = ref('');
      const statusText = computed(() => t('st.' + statusKey.value, statusDetail.value));
      const hint = ref(''), warn = ref(''), auxiliary = ref(''), handshakeFailed = ref(false);
      const enabled = computed(() => ready.value && service.caps?.stream?.enabled === true);
      const capWarning = computed(() => {
        if (service.checking || enabled.value) return '';
        return service.caps?.stream?.enabled === false ? t('cap.warning') :
          tr('无法确认实时服务状态。', 'Cannot confirm live service availability.');
      });
      const capParts = ref(null);
      watch(() => service.caps, () => { if (!busy.value) capParts.value = null; });
      const caps = computed(() => capParts.value?.capabilities || service.caps?.stream || {});
      const presets = computed(() => service.caps?.scene_presets || []);
      const settings = reactive({
        language: '', scene_preset: '', wav_name: '', identify_speakers: null, return_speaker_id: null,
        noise_filter: null, diarize: null, with_words: null, with_punc: null,
      });
      function resetSettings() {
        for (const key of Object.keys(settings)) {
          settings[key] = ['language', 'scene_preset', 'wav_name'].includes(key) ? '' : null;
        }
      }
      const controls = computed(() => streamControls(caps.value, settings, presets.value));
      watch(() => settings.diarize, on => {
        if (on !== false) return;
        settings.speaker_threshold = settings.speaker_min_seg_ms = settings.speaker_max = null;
      }, { flush: 'sync' });
      watch(() => controls.value.identify, available => {
        if (!available) settings.identify_speakers = null;
      }, { flush: 'sync' });
      watch(() => settings.identify_speakers, on => {
        if (on) return;
        settings.return_speaker_id = settings.speaker_id_threshold = settings.speaker_id_margin = null;
      }, { flush: 'sync' });
      function ph(key) {
        const value = service.caps?.defaults?.[key];
        return value == null ? t('adv.default') : String(value);
      }

      const CAP_ORDER = [
        'languages_auto', 'language_hint', 'partial_results', 'word_timestamps',
        'speaker_labels', 'speaker_identification',
        'noise_filter_tunable', 'speaker_tunable', 'endpoint_tunable', 'chunk_size_tunable',
        'output_toggles', 'scene', 'scene_preset_tunable',
      ];
      const capFlags = computed(() => {
        const c = capParts.value && capParts.value.capabilities;
        if (!c) return [];
        const known = CAP_ORDER.filter(k => k in c);
        // 已启用排前：成排亮色芯片更易扫读，禁用项弱化随后（sort 稳定，组内保持 CAP_ORDER）
        // 目前仅「增量结果」带「为何不可用」说明；后续若多了再抽成集合/由服务端下发
        return known
          .map(k => ({ key: k, label: t('cap.flag.' + k), on: !!c[k], tip: k === 'partial_results' ? t('cap.tip.partial_results') : '' }))
          .sort((a, b) => Number(b.on) - Number(a.on));
      });

      // 只分页实时显示；每场的原始定稿、说话人映射与不完整区间分别保存。
      const finals = reactive([]);
      const rounds = reactive([]);
      const session = shallowRef(null);
      const reviewJob = shallowRef(null), Reader = shallowRef(null), readError = ref(false);
      const reviewing = computed(() => !busy.value && !!reviewJob.value);
      function showOptions() {
        if (reviewing.value) setupOpen.value = !setupOpen.value;
        else optionsPanel.value?.focus();
      }
      let nextSession = 0, readAttempt = 0, saveAttempt = 0;
      const filters = ref(null), filterSpeaker = ref(null), query = ref('');
      const showEvents = ref(true), showSpeakers = ref(true), showWords = ref(true), descending = ref(false);
      const sortLabel = computed(() => descending.value ? tr('时间倒序', 'Latest first') : tr('时间正序', 'Earliest first'));
      const filtering = computed(() => !!query.value.trim() || filterSpeaker.value != null ||
        !showEvents.value || !showSpeakers.value || !showWords.value);
      function resetFilters() {
        query.value = '';
        filterSpeaker.value = null;
        showEvents.value = showSpeakers.value = showWords.value = true;
        descending.value = false;
      }
      // 说话人标签只在本场内有效。声纹自动匹配的姓名仍只随句子显示。
      const voices = reactive(new Map());
      const hasWords = ref(false), hasEvents = ref(false), hasUnknown = ref(false);
      function voiceLabel(line) {
        const prefix = rounds.length > 1 ? tr('第 ' + line.sessionId + ' 场', 'Session ' + line.sessionId) + ' · ' : '';
        return prefix + line.speaker;
      }
      const matches = computed(() => {
        const term = query.value.trim().toLocaleLowerCase();
        const who = filterSpeaker.value, events = showEvents.value;
        if (!term && who == null && events) return finals;
        return finals.filter(line => (who == null || who === line.voice) &&
          (events || !line.sceneOnly) &&
          (!term || [line.text, line.speaker, line.identity?.name].some(v => v?.toLocaleLowerCase().includes(term))));
      });
      const partials = computed(() => filterSpeaker.value == null && !query.value.trim() ? Array.from(session.value?.partials || []) : []);
      const pageSize = 200;
      const pageEnd = ref(null);
      const visible = computed(() => {
        const end = pageEnd.value ?? matches.value.length;
        const page = matches.value.slice(Math.max(0, end - pageSize), end);
        return descending.value ? page.reverse() : page;
      });
      const transcriptRef = ref(null);
      let followedTop = 0;
      function holdPosition() {
        if (pageEnd.value == null && matches.value.length) pageEnd.value = matches.value.length;
      }
      function onScroll({ target }) {
        // 自动滚动的事件可能晚于下一次换行或窗口缩放，不能把它当成手动翻阅。
        if (target.scrollTop === followedTop) return;
        const distance = descending.value ? target.scrollTop : target.scrollHeight - target.scrollTop - target.clientHeight;
        if (distance > 2) holdPosition();
      }
      function changePage(step) {
        const count = matches.value.length;
        const end = (pageEnd.value ?? count) + step * pageSize;
        pageEnd.value = end >= count ? null : Math.max(Math.min(pageSize, count), end);
        if (transcriptRef.value && pageEnd.value != null) transcriptRef.value.scrollTop = 0;
      }
      function followLatest() {
        const el = transcriptRef.value;
        if (el && pageEnd.value == null) {
          el.scrollTop = descending.value ? 0 : el.scrollHeight;
          followedTop = el.scrollTop;
        }
      }
      watch([filterSpeaker, query, showEvents, showSpeakers, showWords, descending], () => { pageEnd.value = null; });
      watch([visible, partials, pageEnd, descending, showWords, showSpeakers], followLatest, { flush: 'post' });
      // 旋转屏幕、切换视图或折叠导航也会改变正文换行和可见高度。
      watch(transcriptRef, (el, _, cleanup) => {
        if (!el) return;
        const observer = new ResizeObserver(followLatest);
        observer.observe(el);
        cleanup(() => observer.disconnect());
      });
      function clearResults() {
        if (busy.value || !window.confirm(tr('清空本页全部定稿与校对？此操作无法撤销。', 'Clear all transcripts and edits on this page? This cannot be undone.'))) return;
        finals.length = rounds.length = 0;
        voices.clear();
        hasWords.value = hasEvents.value = hasUnknown.value = false;
        resetFilters();
        latestScene.value = '';
        reviewJob.value = pageEnd.value = null;
      }
      function beforeLeave(event) {
        if (!busy.value && !rounds.some(r => r.dirty ||
          (!r.saved && (r.data.finals.length || r.data.scenes.length || r.unconfirmed.length)))) return;
        event.preventDefault();
        event.returnValue = true;
      }
      async function review(job) {
        reviewJob.value = job;
        if (Reader.value || !job) return;
        readError.value = false;
        try {
          const module = await (readAttempt ? import('./transcript.js?retry=' + readAttempt) : import('./transcript.js'));
          Reader.value = module.default;
        } catch {
          readAttempt++;
          readError.value = true;
        }
      }
      async function download() {
        try {
          const exporter = await (saveAttempt ? import('./export.js?retry=' + saveAttempt) : import('./export.js'));
          const pages = rounds.map(job => {
            const lines = job.data.finals.map(line => {
              const name = job.enrollments.get(line.speaker)?.name || line.speaker_name || line.speaker;
              return (name ? name + ' · ' : '') + line.text;
            });
            const title = tr('第 ' + job.local + ' 场', 'Session ' + job.local);
            const gaps = job.gaps.map(gap => '[' + exporter.clockText(gap.at) + ' · ' + gap.reason + ']');
            return ['── ' + title + ' ──', ...lines, ...gaps].join('\n');
          });
          exporter.downloadFile('sessions-original.txt', pages.join('\n'), 'txt');
          for (const job of rounds) if (job.closed) job.saved = true;
        } catch {
          saveAttempt++;
          hint.value = tr('下载失败，定稿仍保留在本页，请重试。', 'Download failed. Your text is still here. Try again.');
        }
      }
      const deviceId = ref(''), devices = ref([]), deviceNotice = ref('');
      const waitingForTail = ref(false);
      const elapsed = ref(0), level = ref(0), latestScene = ref('');
      const micIssue = computed(() => !window.isSecureContext ?
        tr('麦克风需要 HTTPS 或 localhost。可改用文件模拟。', 'Use HTTPS or localhost for microphone access, or simulate with a file.') :
        !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode ?
          tr('浏览器不支持麦克风采集，请使用文件模拟。', 'Microphone capture is unavailable. Use file simulation.') : '');
      const inputName = computed(() => source.value === 'mic' ?
        devices.value.find(item => item.id === deviceId.value)?.name || tr('系统默认麦克风', 'Default microphone') :
        streamFile.value?.name || t('tab.file'));
      async function listDevices() {
        if (!navigator.mediaDevices?.enumerateDevices) return;
        try {
          const inputs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput');
          devices.value = inputs.filter(d => d.deviceId && d.deviceId !== 'default').map((d, i) => ({
            id: d.deviceId, name: d.label || tr('麦克风 ', 'Microphone ') + (i + 1),
          }));
          if (!busy.value && !devices.value.some(d => d.id === deviceId.value)) deviceId.value = '';
          deviceNotice.value = inputs.length ? '' : tr('未列出麦克风，请连接设备或切换到文件模拟。', 'No microphones listed. Connect one or choose a file.');
        } catch {
          deviceNotice.value = tr('无法读取设备列表，请检查浏览器权限。', 'Cannot list audio devices. Check browser permissions.');
        }
      }

      const speakers = computed(() => Array.from(session.value?.speakers.values() || []));
      const selectedLabel = ref('');
      const speaker = computed(() => speakers.value.find(sp => sp.label === selectedLabel.value) || speakers.value[0]);
      const consent = ref(false), pendingLabel = ref('');
      const drafts = ref(Object.create(null));
      watch(speaker, () => { consent.value = false; }, { flush: 'sync' });
      function enrollSpeaker() {
        const sp = speaker.value;
        if (!sp || sp.name || !consent.value || pendingLabel.value || !session.value?.identify ||
            streamState.value !== 'streaming' || active?.socket?.readyState !== WebSocket.OPEN) return;
        const name = drafts.value[sp.label]?.trim();
        if (!name) return;
        pendingLabel.value = sp.label;
        consent.value = false;
        sendJson(active.socket, { type: 'enroll', label: sp.label, name, consent: true });
      }
      function copyId(id) {
        if (id) navigator.clipboard?.writeText(id).catch(() => {});
      }

      // 只记事件类型与段号；服务端正文、用户姓名、连接地址和异常文本不得写入日志。
      const logs = reactive([]), logOpen = ref(false), logRef = ref(null);
      watch(logRef, el => { if (el) el.scrollTop = el.scrollHeight; }, { flush: 'post' });
      let logSeq = 0;
      function log(kind, text) {
        logs.push({ key: ++logSeq, ts: new Date().toISOString().slice(11, 23), kind, text });
        if (logs.length > 300) logs.shift();
        if (logOpen.value) Vue.nextTick(() => {
          if (logRef.value) logRef.value.scrollTop = logRef.value.scrollHeight;
        });
      }
      // —— 诊断指标（发送/接收速率、WS 缓冲、最大帧、渲染延迟＝主线程 rAF 间隔峰值）——
      const diag = reactive({ on: false, sent: 0, recv: 0, buf: 0, frame: 0, stall: 0 });
      let diagTimer = null, rafId = null, sentFrames = 0, recvMsgs = 0, lastRaf = 0, maxStall = 0, maxFrame = 0;
      function startDiag() {
        sentFrames = 0; recvMsgs = 0; maxStall = 0; lastRaf = 0; maxFrame = 0;
        Object.assign(diag, { on: true, sent: 0, recv: 0, buf: 0, frame: 0, stall: 0 });
        const tick = now => {
          if (lastRaf) { const gap = now - lastRaf; if (gap > maxStall) maxStall = gap; }
          lastRaf = now;
          rafId = requestAnimationFrame(tick);
        };
        rafId = requestAnimationFrame(tick);
        diagTimer = setInterval(() => {
          if (active && streamState.value === 'streaming') elapsed.value = performance.now() - active.started;
          diag.sent = sentFrames; diag.recv = recvMsgs;
          diag.buf = Math.round((active?.socket?.bufferedAmount || 0) / 1024);
          diag.frame = maxFrame; diag.stall = Math.round(maxStall);
          sentFrames = 0; recvMsgs = 0; maxStall = 0; maxFrame = 0;
        }, 1000);
      }
      function stopDiag() {
        diag.on = false;
        if (diagTimer) { clearInterval(diagTimer); diagTimer = null; }
        if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
      }

      const vuRef = ref(null);
      const streamFile = ref(null), streamFileList = ref([]), fileProgress = ref(0);
      const fileDuration = ref(0), sentMs = ref(0);
      const useFfmpeg = ref(false), noThrottle = ref(false), ffLoading = ref(false);
      function onStreamUploadChange({ fileList }) {
        const item = fileList.at(-1);
        streamFileList.value = item ? [item] : [];
        streamFile.value = item?.file || null;
        fileProgress.value = fileDuration.value = sentMs.value = 0;
      }

      // 每次启动只允许一个输入源。取消输入与关闭 WS 分开，停止后仍可接收尾句。
      let active = null;
      const retries = { mic: 0, file: 0 };
      function sendJson(socket, message) {
        socket.send(JSON.stringify(message));
        log('send', message.type);
      }
      function recordGap(run, reason) {
        const job = run.job;
        if (!job) return;
        if (job.gaps.at(-1)?.reason !== reason || !run.dropping) {
          job.gaps.push({ at: run.audioMs, reason });
        }
        job.data.incomplete = true;
        warn.value = reason;
      }
      function finish(status = 'disconnected', detail = '', leaving = false) {
        if (!active) return;
        const run = active;
        const { input, socket, job } = run;
        active = null;
        clearTimeout(run.deadline);
        waitingForTail.value = false;
        if (job) {
          if (status !== 'sessionClosed' || !run.stopSent) {
            recordGap(run, tr('连接中断，尾句可能缺失。', 'Interrupted. The last sentence may be missing.'));
          }
          job.unconfirmed = [...session.value.partials.values()].filter(Boolean);
          if (job.unconfirmed.length) recordGap(run, tr('另有未确认文字。', 'Some words were not finalized.'));
          job.closed = true;
          settings.identify_speakers = settings.return_speaker_id = null;
          if (!leaving) review(job);
        }
        input.abort();
        if (socket) {
          socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null;
          if (socket.readyState < WebSocket.CLOSING) socket.close();
        }
        stopDiag();
        ffLoading.value = false;
        level.value = 0;
        session.value = null;
        selectedLabel.value = pendingLabel.value = '';
        consent.value = false;
        drafts.value = Object.create(null);
        streamState.value = 'idle';
        statusKey.value = status;
        statusDetail.value = detail;
      }
      async function stop() {
        const run = active;
        if (!run || streamState.value === 'stopping') return;
        if (streamState.value !== 'streaming' || run.socket.readyState !== WebSocket.OPEN) {
          finish('idle');
          return;
        }
        elapsed.value = performance.now() - run.started;
        streamState.value = 'stopping';
        statusKey.value = run.mic ? 'micStopped' : fileProgress.value === 100 ? 'fileDone' : 'fileStopped';
        if (run.capture) {
          try {
            await run.capture.flush();
          } catch {
            if (run === active) recordGap(run, tr('尾帧未确认，末尾可能不完整。', 'Could not flush the last audio frame.'));
          }
        }
        if (run !== active) return;
        run.input.abort();
        if (run.socket.readyState !== WebSocket.OPEN) { finish(); return; }
        run.stopSent = true;
        sendJson(run.socket, { type: 'stop' });
        run.deadline = setTimeout(() => {
          if (run === active) waitingForTail.value = true;
        }, 30000);
      }
      function forceClose() {
        if (!active || streamState.value !== 'stopping') return;
        if (!window.confirm(tr('强制结束可能丢失尾句，仍要结束？', 'Force close? The last sentence might be lost.'))) return;
        hint.value = tr('已强制结束，尾句可能不完整。', 'Force closed. The last sentence may be incomplete.');
        finish('forced');
      }

      async function connected(run, message) {
        const { socket, input, mic, module, requested, previous } = run;
        reportAuth(200);
        if (!enabled.value) { finish(); return; }
        if (!message.capabilities) {
          hint.value = tr('握手未返回实时能力，请检查服务。', 'The server did not report live capabilities.');
          finish();
          return;
        }
        capParts.value = {
          protocol: message.protocol, version: message.protocol_version, mode: message.mode,
          backend: message.backend, sampleRate: message.sample_rate, capabilities: message.capabilities,
        };
        const actual = { ...controls.value.options };
        // 新增能力不能使隐藏的旧选项重新生效。
        for (const key of Object.keys(actual)) if (!(key in requested)) delete actual[key];
        const lost = Object.keys(requested).filter(key => !(key in actual));
        if (previous.partial_results && !message.capabilities.partial_results) lost.push('partial_results');
        if (lost.length) {
          for (const key of lost) {
            if (key in settings) settings[key] = typeof settings[key] === 'string' ? '' : null;
          }
          hint.value = tr('本场不支持所选功能，已暂停。请核对设置后重新开始。', 'Session capabilities changed. Check the options and restart.') + ' ' + lost.join(', ');
          finish();
          return;
        }
        statusKey.value = 'connected';
        statusDetail.value = message.backend;
        const limits = message.limits || {};
        const { max_frame_bytes: limit = 6400, max_backlog_bytes: budget = 1048576 } = limits;
        if (![limit, budget].every(n => Number.isSafeInteger(n) && n >= 2)) {
          hint.value = tr('服务端帧长或积压限制无效，无法传输音频。', 'Invalid frame or backlog limit. Cannot send audio.');
          finish();
          return;
        }
        const frameSize = Math.floor(Math.min(limit, budget) / 2);
        const capture = mic && await module.prepareRecorder({
          signal: input.signal, canvas: vuRef.value, deviceId: deviceId.value,
          onLevel: rms => { if (active === run) level.value = Math.min(100, Math.round(400 * rms)); },
          onEnded: reason => {
            if (run !== active) return;
            const problem = reason === 'device' ? tr('输入设备已断开。', 'Input device disconnected.') :
              reason === 'overflow' ? tr('录音缓冲已满，部分音频未采集。', 'Capture buffer full. Some audio was lost.') :
                tr('录音处理已中断。', 'Audio capture interrupted.');
            hint.value = problem;
            recordGap(run, problem);
            if (streamState.value !== 'stopping') stop();
          },
        });
        if (run !== active || socket.readyState !== WebSocket.OPEN) return;
        run.capture = capture;
        sendJson(socket, requested);
        session.value = { ...newSession(++nextSession), identify: !!requested.identify_speakers };
        const id = nextSession;
        const job = run.job = reactive({
          local: id, name: 'session-' + id, id: '', source: 'live', path: 'asr/stream',
          data: { finals: [], scenes: [], warnings: [], incomplete: false },
          enrollments: session.value.enrollments, options: { ...requested }, segmentWarnings: new Map(), gaps: [], unconfirmed: [], saved: false, closed: false,
        });
        rounds.push(job);
        streamState.value = 'streaming';
        statusKey.value = mic ? 'recording' : 'pushing';
        pageEnd.value = null;
        latestScene.value = '';
        query.value = '';
        filterSpeaker.value = null;
        run.started = performance.now();
        startDiag();
        const send = pcm => {
          if (run !== active || input.signal.aborted || run.stopSent || socket.readyState !== WebSocket.OPEN) return;
          for (let offset = 0; offset < pcm.length; offset += frameSize) {
            const frame = pcm.subarray(offset, offset + frameSize);
            if (mic && socket.bufferedAmount + frame.byteLength > budget) {
              recordGap(run, tr('发送积压，部分麦克风音频未送达。', 'Microphone audio lost to backpressure.'));
              run.dropping = true;
            } else {
              run.dropping = false;
              socket.send(frame);
              sentFrames++;
              maxFrame = Math.max(maxFrame, frame.length);
            }
            run.audioMs += frame.length / 16;
          }
        };
        if (mic) {
          capture(send);
          listDevices();
          return;
        }
        await module.pushFile(run.pcm, {
          signal: input.signal, socket, limits, send,
          processedMs: () => run.processedMs, unthrottled: () => noThrottle.value,
          onThrottle: () => { warn.value = tr('暂未收到定稿，已改为实时速率推流。', 'No progress yet. Switched to real-time pacing.'); },
          progress: value => { fileProgress.value = value; sentMs.value = run.audioMs; },
        });
        run.pcm = null;
        if (run === active && !input.signal.aborted) stop();
      }

      function receive(run, data) {
        if (run !== active) return;
        recvMsgs++;
        let m;
        try { m = JSON.parse(data); } catch { return; }
        if (!['session.created', 'partial', 'final', 'enroll.ack', 'scene', 'error', 'session.closed'].includes(m?.type)) return;
        log('recv', m.type + (Number.isSafeInteger(m.seg_id) ? ' #' + m.seg_id : ''));
        if (m.type === 'session.created' && !run.created) {
          run.created = true;
          clearTimeout(run.deadline);
          connected(run, m).catch(error => {
            if (run !== active) return;
            if (error.name === 'NetworkError' && run.socket.readyState !== WebSocket.OPEN) return;
            recordFailure(run.mic ? 'MICROPHONE' : 'NETWORK');
            const errors = {
              NotAllowedError: tr('浏览器拒绝麦克风权限。请在站点设置中允许，或选择文件模拟。', 'Microphone permission denied. Check site settings or simulate with a file.'),
              NotFoundError: tr('未找到麦克风。请连接设备或使用文件模拟。', 'No microphone found. Connect one or simulate with a file.'),
              OverconstrainedError: tr('所选设备不可用，请刷新设备列表。', 'Device unavailable. Refresh the list.'),
              NotReadableError: tr('无法读取麦克风，请检查系统权限或设备占用。', 'Microphone unavailable. Check permissions and other apps.'),
              TimeoutError: tr('发送或定稿进度持续停滞。长静音也可能没有定稿，请改用文件转写。', 'Sending or transcription stalled. Long silence can also prevent progress. Try file transcription.'),
            };
            hint.value = Object.hasOwn(errors, error.name) ? errors[error.name] : run.mic ?
              tr('采集失败，请检查麦克风和浏览器录音支持。', 'Check microphone and browser recording support.') :
              tr('文件推流失败，请重试。', 'File streaming failed. Retry.');
            finish();
          });
        } else if (m.type === 'session.closed') {
          const complete = m.reason === 'end' && run.stopSent;
          finish(complete ? 'sessionClosed' : 'disconnected');
        } else if (m.type === 'scene' && run.job) {
          latestScene.value = m.label;
          run.job.data.scenes.push(m);
        } else if (m.type === 'error') {
          recordFailure(m.code);
          if (m.code === 'params_ignored' || m.code === 'auxiliary_failed') {
            const fields = [...new Set([...Object.keys(run.requested), 'with_words', 'with_punc', 'diarize',
              'identify_speakers', 'scene', 'speaker_id_threshold', 'speaker_id_margin'])]
              .filter(key => typeof m.message === 'string' && m.message.includes(key));
            if (run.job) {
              const target = Number.isSafeInteger(m.seg_id) ?
                run.job.segmentWarnings.get(m.seg_id) || [] : run.job.data.warnings;
              for (const key of fields.length ? fields : [m.code]) if (!target.includes(key)) target.push(key);
              if (Number.isSafeInteger(m.seg_id)) run.job.segmentWarnings.set(m.seg_id, target);
            }
            const labels = { with_words: t('adv.words'), with_punc: t('adv.punc'), diarize: t('adv.diarize'),
              identify_speakers: tr('声纹匹配', 'Voice matching'), scene: tr('场景识别', 'Scene detection') };
            auxiliary.value = t(m.code === 'params_ignored' ? 'warn.ignored' : 'warn.failed',
              fields.map(key => labels[key] || key).join(', ') || tr('请核对本场结果', 'Check the transcript'));
            return;
          }
          const messages = {
            invalid_config: tr('请检查本场设置。', 'Check the session options.'),
            enroll_failed: tr('登记失败，请确认说话时长足够后重试。', 'Enrollment failed. Collect more speech and retry.'),
            backlog_overflow: tr('积压超限，请降低推流速度。', 'Backlog limit reached. Reduce streaming speed.'),
            session_timeout: tr('会话超时，请重新开始。', 'Session timed out. Start again.'),
            frame_too_large: tr('音频帧过大，已丢失部分音频。', 'An oversized audio frame was dropped.'),
            feed_failed: tr('部分音频处理失败。', 'Some audio could not be processed.'),
          };
          hint.value = Object.hasOwn(messages, m.code) ? messages[m.code] : tr('实时处理失败。', 'Live processing failed.');
          if (m.code === 'enroll_failed') pendingLabel.value = '';
          if (['frame_too_large', 'feed_failed', 'backlog_overflow'].includes(m.code)) recordGap(run, hint.value);
          if (m.fatal) finish();
        } else if (session.value && (m.type === 'partial' || m.type === 'final')) {
          const line = session.value.receive(m);
          if (line) {
            run.job.data.finals.push(m);
            line.segmentWarnings = run.job.segmentWarnings;
            line.voice = line.speaker ? line.sessionId + ':' + line.speaker : '';
            line.sceneOnly = !line.text?.trim() && !!(line.scene || line.scene_scores);
            if (!line.voice) hasUnknown.value = true;
            else if (!voices.has(line.voice)) voices.set(line.voice, line);
            if (line.scene || line.scene_scores) hasEvents.value = true;
            if (line.words?.length) hasWords.value = true;
            // 实时列表按场次、起点插入，导出仍使用上方按接收顺序保存的原稿。
            let at = finals.length;
            while (at && finals[at - 1].sessionId === line.sessionId && finals[at - 1].start > line.start) at--;
            if (at === finals.length) finals.push(line);
            else finals.splice(at, 0, line);
            run.processedMs = Math.max(run.processedMs, line.end || 0);
          }
        } else if (session.value && m.type === 'enroll.ack' && pendingLabel.value && m.label === pendingLabel.value) {
          const identity = { label: m.label, name: m.name, speakerId: m.speaker_id,
            enrolled: m.matched_existing === true ? 'matched' : m.matched_existing === false ? 'created' : '' };
          session.value.speakers.set(m.label, identity);
          run.job.enrollments.set(m.label, identity);
          delete drafts.value[m.label];
          pendingLabel.value = '';
          consent.value = false;
        }
      }
      async function start() {
        if (!enabled.value || active || (source.value === 'file' && !streamFile.value)) return;
        const kind = source.value;
        if (kind === 'mic' && micIssue.value) { hint.value = micIssue.value; return; }
        logOpen.value = setupOpen.value = false;
        Vue.nextTick(() => {
          workspace.value?.closest('.container')?.scrollTo(0, 0);
          optionsPanel.value?.scrollTo(0, 0);
        });
        elapsed.value = 0;
        const run = active = { input: new AbortController(), mic: kind === 'mic', processedMs: 0, audioMs: 0, stopSent: false,
          previous: caps.value, requested: controls.value.options };
        streamState.value = statusKey.value = 'connecting';
        hint.value = warn.value = auxiliary.value = '';
        handshakeFailed.value = false;
        fileProgress.value = fileDuration.value = sentMs.value = 0;
        const retry = retries[kind] ? '?retry=' + retries[kind] : '';
        try {
          run.module = await (run.mic ? import('./recorder.js' + retry) : import('./file-stream.js' + retry));
        } catch {
          retries[kind]++;
          if (run !== active) return;
          hint.value = tr('输入模块加载失败，请再次点击开始重试。', 'Input module unavailable. Click Start to retry.');
          finish();
          return;
        }
        if (run !== active) return;
        if (!run.mic) {
          ffLoading.value = useFfmpeg.value;
          if (ffLoading.value) statusKey.value = 'loadingFf';
          try {
            run.pcm = await run.module.decodeFile({
              file: streamFile.value, enhanced: useFfmpeg.value, signal: run.input.signal,
              fallback: () => { warn.value = tr('增强解码不可用，已尝试浏览器解码。', 'Enhanced decoder unavailable. Using browser decoding.'); },
            });
          } catch {
            if (run !== active) return;
            hint.value = tr('音频解码失败，请更换文件或解码方式。', 'Cannot decode audio. Try a different file or decoder.');
            finish();
            return;
          }
          if (run !== active) return;
          fileDuration.value = run.pcm.length / 16;
          ffLoading.value = false;
        }
        if (!enabled.value) { finish(); return; }
        statusKey.value = 'connecting';
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const token = apiKey.value ? '?token=' + encodeURIComponent(apiKey.value) : '';
        try {
          run.socket = new WebSocket(proto + '://' + location.host + '/v2/asr/stream' + token);
        } catch {
          hint.value = tr('无法建立实时连接。', 'Cannot connect to the live service.');
          finish();
          return;
        }
        const { socket } = run;
        run.deadline = setTimeout(() => {
          if (active !== run || run.created) return;
          hint.value = tr('实时握手超时，请检查代理和服务状态。', 'Handshake timed out. Check the proxy and the service.');
          finish();
        }, 15000);
        socket.onopen = () => log('evt', 'WS open');
        socket.onmessage = event => receive(run, event.data);
        socket.onerror = () => log('evt', 'WS error');
        socket.onclose = ({ code }) => {
          if (run !== active) return;
          log('evt', 'WS close ' + code);
          recordFailure(code);
          handshakeFailed.value = !run.created && code === 1006;
          if (code === 1008) {
            hint.value = t('err.authFailed');
            reportAuth(401);
          } else if (code === 1013) hint.value = t('err.concurrencyFull');
          else if (code === 1011) hint.value = t('err.notReady');
          else hint.value = tr('连接中断，请检查服务和访问条件后重试。', 'Disconnected. Check service availability and access, then retry.');
          finish('disconnectedCode', code);
        };
      }

      const leave = () => finish('disconnected', '', true);
      watch(apiKey, () => finish());
      window.addEventListener('beforeunload', beforeLeave);
      window.addEventListener('pagehide', leave);
      onBeforeUnmount(() => {
        window.removeEventListener('pagehide', leave);
        window.removeEventListener('beforeunload', beforeLeave);
        leave();
      });
      watch(locale, () => { document.title = t('page.title'); }, { immediate: true });

      return {
        t, tr, service, refreshService, openKey, loadPolicy, enabled, settings, resetSettings, controls, caps, presets, ph,
        streamState, statusText, busy, source, capWarning, hint, warn, handshakeFailed, capParts, capFlags, diag, vuRef,
        session, speakers, speaker, selectedLabel, drafts, pendingLabel, consent, enrollSpeaker, copyId,
        finals, pageEnd, pageSize, visible, changePage, partials, download, clearResults, transcriptRef,
        auxiliary, filters, popup, filterSpeaker, query, filtering, showEvents, showSpeakers, showWords,
        descending, sortLabel, resetFilters, voices, voiceLabel, hasEvents, hasWords, hasUnknown, matches,
        sceneLabel, sceneCls, scenePct, fmtMs, spkIdx, logs, logOpen, logRef,
        reviewing, setupOpen, showOptions, optionsPanel, workspace, fileDuration, sentMs,
        streamFile, streamFileList, fmtBytes, onStreamUploadChange, noThrottle, useFfmpeg, ffLoading, fileProgress,
        start, stop, forceClose, devices, deviceId, deviceNotice, listDevices, micIssue, inputName,
        waitingForTail, elapsed, level, latestScene, rounds, reviewJob, readError, review, Reader, holdPosition, onScroll, followLatest,
      };
    },
    template: `
      <main ref="workspace" class="page-flex live-page" :class="{ reviewing, recording: busy }">
        <div class="spread page-title">
          <div class="actions live-title">
            <h1>{{ tr('实时转写', 'Live transcription') }}</h1>
            <span class="status-pill" role="status" :class="streamState"><span class="dot"></span>{{ statusText }}</span>
            <span v-if="busy && auxiliary" class="live-warning" role="status">{{ auxiliary }}</span>
          </div>
          <div class="actions live-actions">
            <button v-if="!busy && (enabled || reviewing)" class="btn" :class="{ 'jump-settings': !reviewing }"
              :aria-label="tr('输入与会话设置', 'Input and session settings')" @click="showOptions">
              <a-icon name="sliders" size="16"></a-icon><span>{{ reviewing && setupOpen ? tr('收起设置', 'Hide settings') : tr('设置', 'Settings') }}</span>
            </button>
            <button v-if="busy" class="btn end-stream" :id="source === 'mic' ? 'micStop' : 'fileStop'"
              :disabled="streamState === 'stopping'" @click="stop">
              <a-icon name="stop" size="16"></a-icon>
              {{ streamState === 'connecting' ? tr('取消', 'Cancel') : streamState === 'stopping' ?
                tr('等待尾句…', 'Finalizing…') : t(source === 'mic' ? 'mic.stop' : 'file.stop') }}
            </button>
            <button v-else-if="source === 'mic'" id="micStart" class="btn primary" :disabled="!enabled || !!micIssue" @click="start">
              <a-icon name="mic" size="17"></a-icon>{{ finals.length ? tr('追加录音', 'Append recording') : t('mic.start') }}
            </button>
            <button v-else id="fileStart" class="btn primary" :disabled="!enabled || !streamFile" @click="start">
              <a-icon name="play" size="16"></a-icon>{{ finals.length ? tr('追加模拟推流', 'Append stream') : t('file.start') }}
            </button>
          </div>
        </div>

        <section v-show="!reviewing || setupOpen" class="monitor" :aria-label="tr('输入监测', 'Input monitor')">
          <div class="input-panel" :class="source">
            <div v-if="!busy" class="source-switch" role="group" :aria-label="t('panel.input')">
              <button v-for="key in ['mic','file']" :key="key" :aria-pressed="source === key" @click="source = key">
                <a-icon :name="key === 'mic' ? 'mic' : 'offline'" size="16"></a-icon>{{ t('tab.' + key) }}
              </button>
            </div>
            <div v-if="busy" class="file-meta">
              <a-icon :name="source === 'mic' ? 'mic' : 'offline'" size="18"></a-icon>
              <span class="file-name" :title="inputName">{{ inputName }}</span>
            </div>
            <div v-show="!busy" v-if="source === 'mic' && !micIssue" class="actions devices">
              <select id="mic-device" class="field" :title="inputName" v-model="deviceId" :disabled="busy" :aria-label="tr('输入设备', 'Input device')">
                <option value="">{{ tr('系统默认麦克风', 'Default input') }}</option>
                <option v-for="device in devices" :key="device.id" :value="device.id">{{ device.name }}</option>
              </select>
              <button id="mic-list" class="iconbtn" :aria-label="tr('刷新设备', 'Refresh devices')" :title="tr('刷新设备', 'Refresh devices')" @click="listDevices"><a-icon name="refresh" size="16"></a-icon></button>
              <field-help field="device" :label="tr('输入设备', 'Input device')" :text="tr('默认使用系统麦克风。授权后可刷新列表选择具体设备。开始录音后需先停止才能切换。', 'Defaults to the system microphone. Refresh after granting permission. Stop recording before switching devices.')"></field-help>
            </div>
            <p v-else-if="source === 'mic'" class="notice" role="alert">{{ micIssue }}</p>
            <n-upload v-else-if="!busy" :file-list="streamFileList" :default-upload="false" :show-file-list="false"
                      accept="audio/*" @change="onStreamUploadChange">
              <n-upload-dragger>
                <div class="file-meta">
                  <a-icon name="upload" size="16"></a-icon>
                  <span class="file-name" :title="streamFile?.name">{{ streamFile?.name || t('file.dragHint') }}</span>
                  <span v-if="streamFile">{{ fmtBytes(streamFile.size) }}</span>
                </div>
              </n-upload-dragger>
            </n-upload>
          </div>
          <div v-if="source === 'mic' && !micIssue" class="meter">
            <div class="spread note"><span>{{ tr('输入电平', 'Input level') }}</span><span>{{ level }}%</span></div>
            <canvas ref="vuRef" class="vu-canvas" width="1280" height="88" aria-hidden="true"></canvas>
          </div>
          <div v-else-if="source === 'file' && fileDuration && busy" class="transfer-step">
            <div class="spread">
              <span>{{ tr('已推送音频', 'Audio sent') }} · {{ fmtMs(sentMs) }} / {{ fmtMs(fileDuration) }}</span>
              <strong>{{ fileProgress }}%</strong>
            </div>
            <progress :value="fileProgress" max="100" :aria-label="tr('已推送音频', 'Audio sent')"></progress>
          </div>
          <div v-else-if="source === 'file'" class="note">{{ ffLoading ? t('file.ffLoading') : t('file.frameNote') }}</div>
          <div class="live-clock" v-if="!micIssue || source === 'file'">
            <span class="note">{{ tr('会话用时', 'Elapsed') }}</span>
            <strong>{{ fmtMs(busy ? elapsed : 0).slice(0, -3) }}</strong>
          </div>
        </section>
        <div v-if="capWarning" class="spread notice" role="status">{{ capWarning }}
          <button class="btn quiet" @click="refreshService"><a-icon name="refresh" size="14"></a-icon>{{ tr('重新检查', 'Check again') }}</button>
        </div>
        <p v-if="source === 'mic' && deviceNotice" class="note" role="status">{{ deviceNotice }}</p>
        <p v-if="waitingForTail" class="note" role="status">{{ tr('仍在等待尾句。可继续等待，或强制结束并保留已定稿内容。', 'Still waiting for the last result. Wait or force close to keep confirmed text.') }}</p>
        <button v-if="streamState === 'stopping'" id="force-close" class="btn danger" @click="forceClose">
          {{ tr('强制结束', 'Force close') }}
        </button>
        <n-alert v-if="hint" type="error" :show-icon="true">{{ hint }}
          <button v-if="service.auth === 'denied' || handshakeFailed" class="btn" @click="openKey">{{ tr('检查密钥', 'Check key') }}</button>
        </n-alert>
        <n-alert v-if="warn && !(reviewing && reviewJob.gaps.some(gap => gap.reason === warn))" type="warning" :show-icon="true" :bordered="false">{{ warn }}</n-alert>
        <p v-if="!busy && (!reviewing || setupOpen)" class="note privacy-note">{{ tr('开始后音频将发送给本服务，可能转交上游识别。', 'Audio is sent to this service and may be forwarded upstream.') }}</p>
        <dialog v-if="!reviewing" ref="filters" class="reader-popup" aria-labelledby="live-filter-title" @click.self="filters.close()">
          <div class="popup-body">
            <div class="spread">
              <div class="actions">
                <h3 id="live-filter-title">{{ tr('列表筛选', 'List filters') }}</h3>
                <field-help field="live-filter" :label="tr('列表筛选', 'List filters')"
                  :text="tr('只改变实时列表。搜索或筛选说话人时只显示定稿。全部原稿 TXT 保留各场所有定稿及原序。', 'Search and speaker filters show confirmed lines only. The TXT export keeps all original lines in session order.')"></field-help>
              </div>
              <button class="iconbtn" autofocus :aria-label="tr('关闭', 'Close')" @click="filters.close()"><a-icon name="close"></a-icon></button>
            </div>
            <input class="field" v-model="query" type="search" :aria-label="tr('查找文字或说话人', 'Find text or speaker')"
              :placeholder="tr('查找文字或说话人', 'Find text or speaker')" @keydown.enter.prevent="filters.close()">
            <label v-if="voices.size" class="speaker-picker">{{ tr('说话人', 'Speaker') }}
              <select v-model="filterSpeaker" id="live-speaker" class="field">
                <option :value="null">{{ tr('全部说话人', 'All speakers') }}</option>
                <option v-for="[key, line] in voices" :key="key" :value="key">{{ voiceLabel(line) }}</option>
                <option v-if="hasUnknown" value="">{{ tr('未区分', 'Unattributed') }}</option>
              </select>
            </label>
            <div class="events-toggle">
              <label v-if="voices.size" class="actions"><input type="checkbox" v-model="showSpeakers">{{ tr('显示说话人', 'Show speakers') }}</label>
              <label v-if="hasEvents || latestScene" class="actions"><input type="checkbox" v-model="showEvents">{{ tr('显示事件和场景', 'Show events and scenes') }}</label>
              <label v-if="hasWords" class="actions"><input type="checkbox" v-model="showWords">{{ tr('显示词数', 'Show word counts') }}</label>
            </div>
            <div class="spread">
              <button class="btn quiet" @click="resetFilters">{{ tr('重置', 'Reset') }}</button>
              <button class="btn primary" @click="filters.close()">{{ tr('完成', 'Done') }}</button>
            </div>
          </div>
        </dialog>
        <div class="workspace live-studio">
          <div class="main-col">
            <teleport defer to=".live-page .page-title" :disabled="!reviewing">
              <div class="spread live-toolbar">
                <div class="view-switch" role="group" :aria-label="tr('会话视图', 'Session view')">
                  <button :aria-pressed="!logOpen" @click="logOpen = false">
                    {{ reviewing ? tr('分场校对', 'Review') : t('panel.result') }}
                    <span v-if="finals.length" class="note">{{ !reviewing && matches.length !== finals.length ? matches.length + ' / ' : '' }}{{ finals.length }}</span>
                  </button>
                  <button :aria-pressed="logOpen" @click="logOpen = true">{{ t('log.title') }}</button>
                </div>
                <label v-if="reviewing && !logOpen && (rounds.length > 1 || reviewJob.options.wav_name !== 'stream')" class="round-picker">
                  <select id="review-session" :aria-label="tr('会话', 'Session')" class="field" :value="reviewJob.local" @change="review(rounds.find(r => r.local === +$event.target.value))">
                    <option v-for="round in rounds" :key="round.local" :value="round.local">
                      {{ tr('第 ' + round.local + ' 场', 'Session ' + round.local) }}
                      {{ round.options.wav_name === 'stream' ? '' : ' · ' + round.options.wav_name }} · {{ round.data.finals.length }}
                      {{ round.data.incomplete ? tr('（不完整）', '(incomplete)') : '' }}{{ round.dirty ? ' *' : '' }}
                    </option>
                  </select>
                </label>
                <button v-if="logOpen" class="btn quiet" @click="logs.length = 0">{{ t('log.clear') }}</button>
                <div v-else-if="rounds.length" class="actions live-tools">
                  <span v-if="busy && latestScene && showEvents" class="scene-badge" :class="sceneCls(latestScene)">{{ sceneLabel(latestScene) }}</span>
                  <template v-if="!reviewing && finals.length">
                    <button class="iconbtn sort-order" :class="{ descending }" @click="descending = !descending"
                      :aria-label="sortLabel" :title="sortLabel" :aria-pressed="descending"><a-icon name="sort"></a-icon></button>
                    <button class="btn filter-trigger" aria-haspopup="dialog" :aria-pressed="filtering" @click="popup(filters, $event.currentTarget)"
                      :aria-label="tr('列表筛选', 'List filters')" :title="tr('列表筛选', 'List filters')">
                      <a-icon name="filter"></a-icon><span>{{ filterSpeaker == null ? tr('筛选', 'Filter') :
                        filterSpeaker ? voiceLabel(voices.get(filterSpeaker)) : tr('未区分', 'Unattributed') }}</span>
                    </button>
                  </template>
                  <button v-if="finals.length" id="download-finals" class="btn quiet" @click="download"
                    :title="tr('全部原稿 TXT', 'All originals TXT')" :aria-label="tr('全部原稿 TXT', 'All originals TXT')">
                    <a-icon name="download" size="16"></a-icon><span>{{ tr('全部原稿 TXT', 'All originals TXT') }}</span>
                  </button>
                  <button v-if="!busy" id="clear-finals" class="btn quiet" @click="clearResults" :title="tr('清空', 'Clear')" :aria-label="tr('清空', 'Clear')">
                    <a-icon name="trash" size="16"></a-icon><span>{{ tr('清空', 'Clear') }}</span>
                  </button>
                </div>
                <span v-else-if="enabled && caps.partial_results != null" class="note">{{ caps.partial_results ?
                  tr('边说边出字', 'Partial updates') : tr('停顿后出整句', 'Results after a pause') }}</span>
              </div>
            </teleport>
            <section v-if="logOpen" class="protocol-view">
              <dl v-if="diag.on" class="diag-row">
                <div v-for="[key, unit] in [['sent','frame'],['recv','msg'],['buf','kb'],['frame','sample'],['stall','ms']]" :key="key">
                  <dt class="note">{{ t('diag.' + key) }}</dt>
                  <dd>{{ diag[key] }} <span class="note">{{ t('diag.unit.' + unit) }}</span></dd>
                </div>
              </dl>
              <div ref="logRef" class="proto-log" tabindex="0">
                <div v-for="l in logs" :key="l.key" :class="l.kind">{{ l.ts }} {{ l.kind === 'send' ? '→' : l.kind === 'recv' ? '←' : '•' }} {{ l.text }}</div>
                <div v-if="!logs.length">{{ t('log.empty') }}</div>
              </div>
              <n-card v-if="capParts" :bordered="false" class="panel sess-card" size="small">
                <template #header><span class="panel-title"><a-icon name="chip" size="15"></a-icon>{{ t('sess.title') }}</span></template>
                <div class="sess-proto">
                  <span class="id">{{ capParts.protocol }}</span>
                  <span class="ver">{{ t('cap.version') }}{{ capParts.version }}</span>
                </div>
                <div class="sess-meta">
                  <span class="k">{{ t('cap.mode') }}</span><span class="v">{{ capParts.mode }}</span>
                  <span class="k">{{ t('cap.backend') }}</span><span class="v">{{ capParts.backend }}</span>
                  <span class="k">{{ t('cap.sampleRate') }}</span><span class="v">{{ capParts.sampleRate }} Hz</span>
                </div>
                <template v-if="capFlags.length">
                  <div class="sess-caps-label">{{ t('cap.capabilities') }}</div>
                  <div class="sess-caps">
                    <n-tooltip v-for="f in capFlags" :key="f.key" trigger="hover" :disabled="!f.tip">
                      <template #trigger><span class="cap-chip" :class="[f.on ? 'on' : 'off', { 'has-tip': f.tip }]">{{ f.label }}</span></template>
                      {{ f.tip }}
                    </n-tooltip>
                  </div>
                </template>
              </n-card>
            </section>
            <div v-show="!logOpen" v-if="!reviewing || !Reader" class="live-feed">
              <div v-if="matches.length > pageSize || pageEnd != null" class="actions live-pager">
                <template v-if="matches.length > pageSize">
                  <button class="btn quiet" :disabled="pageEnd != null && pageEnd <= pageSize" @click="changePage(-1)">{{ tr('更早', 'Earlier') }}</button>
                  <button class="btn quiet" :disabled="pageEnd == null" @click="changePage(1)">{{ tr('更晚', 'Later') }}</button>
                </template>
                <button v-if="pageEnd != null" id="latest" class="btn" @click="pageEnd = null">{{ tr('回到最新', 'Jump to latest') }}<span v-if="matches.length > pageEnd">· {{ matches.length - pageEnd }}</span></button>
              </div>
              <div id="transcript" ref="transcriptRef" tabindex="0" :aria-label="t('panel.result')"
                @scroll.passive="onScroll" @wheel.passive="(descending ? $event.deltaY > 0 : $event.deltaY < 0) && holdPosition()"
                @keydown.up="!descending && holdPosition()" @keydown.page-up="!descending && holdPosition()" @keydown.home="!descending && holdPosition()"
                @keydown.down="descending && holdPosition()" @keydown.page-down="descending && holdPosition()" @keydown.end="descending && holdPosition()">
                <div v-if="!finals.length && !partials.length" class="empty-studio">
                  <a-icon name="logo" size="38"></a-icon>
                  <strong>{{ busy ? tr('等待转写结果', 'Listening for speech') :
                    source === 'file' && streamFile ? tr('音频已就绪', 'Audio ready') : t('result.waiting') }}</strong>
                  <span class="note">{{ busy ? tr('结束后可分场校对和导出。', 'Review and export when finished.') :
                    source === 'file' ? tr('开始模拟推流后，定稿会按时间排列。', 'Start streaming to see the transcript in order.') : micIssue ? tr('可切换至文件模拟', 'Switch to file simulation') : t('mic.hint') }}</span>
                </div>
                <div v-else-if="!matches.length && !partials.length" class="empty-studio">
                  <strong>{{ tr('没有符合条件的定稿', 'No matching results') }}</strong>
                  <button class="btn" @click="resetFilters">{{ tr('重置筛选', 'Reset filters') }}</button>
                </div>
                <div v-else class="live-table" role="table" :aria-label="t('panel.result')"
                  :class="{ descending, 'with-speakers': showSpeakers && voices.size, 'with-events': showEvents && hasEvents, 'with-words': showWords && hasWords }">
                  <div v-if="matches.length" class="live-columns" role="row">
                    <span role="columnheader" class="t" :aria-sort="descending ? 'descending' : 'ascending'">
                      <button :title="sortLabel" @click="descending = !descending">{{ tr('时间', 'Time') }} {{ descending ? '↓' : '↑' }}</button>
                    </span>
                    <span v-if="showSpeakers && voices.size" role="columnheader" class="live-speaker">{{ tr('说话人', 'Speaker') }}</span>
                    <span class="tx" role="columnheader">{{ tr('转写内容', 'Transcript') }}</span>
                    <span v-if="showEvents && hasEvents" class="live-scenes" role="columnheader">{{ tr('事件和场景', 'Events and scenes') }}</span>
                    <span v-if="showWords && hasWords" class="word-count" role="columnheader">{{ tr('词数', 'Words') }}</span>
                  </div>
                  <template v-for="(line, i) in visible" :key="line.key">
                    <div v-if="rounds.length > 1 && (!i || line.sessionId !== visible[i - 1].sessionId)" class="transcript-divider" role="row">
                      <span role="rowheader">{{ tr('第 ' + line.sessionId + ' 场', 'Session ' + line.sessionId) }}</span>
                    </div>
                    <div class="transcript-line" role="row" :data-line="line.key">
                      <span class="t" role="cell">{{ line.start != null ? fmtMs(line.start) : '—' }}</span>
                      <span v-if="showSpeakers && voices.size" class="live-speaker" role="cell">
                        <span v-if="line.identity?.name && line.identity.name !== line.speaker" class="note">{{ line.speaker }} </span>
                        <component v-if="line.speaker" :is="line.identity.speakerId ? 'button' : 'span'" class="speaker-badge"
                          :class="'spk-' + spkIdx(line.speaker)" :title="line.identity.speakerId ? line.identity.speakerId + ' · ' + t('spk.idTip') : ''"
                          @click="line.identity.speakerId && copyId(line.identity.speakerId)">{{ line.identity.name || line.speaker }}</component>
                        <span v-else class="missing-cell">—</span>
                      </span>
                      <span class="tx" role="cell">
                        <template v-if="line.text?.trim()">{{ line.text }}</template>
                        <span v-else class="note">{{ tr('无对应字幕', 'No transcript') }}</span>
                        <small v-if="line.segmentWarnings.has(line.seg_id)" class="notice">{{ tr('本句有附加结果缺失', 'Missing auxiliary data') }}</small>
                      </span>
                      <div v-if="showEvents && hasEvents" class="live-scenes" role="cell">
                        <scene-entry v-if="line.scene || line.scene_scores" :scores="line.scene_scores" :label="line.scene || ''" :field="'live-' + line.key" @resize="followLatest">
                          <span v-if="line.scene" class="scene-badge" :class="sceneCls(line.scene)">{{ sceneLabel(line.scene) }}{{ scenePct(line.scene_scores, line.scene) }}</span>
                          <span v-else class="note">{{ tr('场景', 'Scene') }}</span>
                        </scene-entry>
                      </div>
                      <span v-if="showWords && hasWords" class="word-count" role="cell">
                        <template v-if="line.words?.length">{{ line.words.length }}<span>{{ tr(' 词', ' words') }}</span></template>
                        <span v-else class="missing-cell">—</span>
                      </span>
                    </div>
                  </template>
                  <template v-if="pageEnd == null">
                    <div v-for="[segId, text] in partials" :key="segId" class="partial-line" role="row">
                      <span role="cell">{{ text }}<span class="cursor-blk"></span></span>
                    </div>
                  </template>
                </div>
              </div>
            </div>
            <section v-if="reviewing" v-show="!logOpen" class="live-review">
              <div v-if="reviewJob.gaps.length" class="live-gaps" role="status">
                <p v-for="(gap, i) in reviewJob.gaps" :key="i">{{ fmtMs(gap.at) }} · {{ gap.reason }}</p>
              </div>
              <details v-if="reviewJob.unconfirmed.length" class="unconfirmed">
                <summary>{{ tr('未确认文字，不计入导出', 'Unconfirmed text, excluded from exports') }}</summary>
                <p v-for="(text, i) in reviewJob.unconfirmed" :key="i">{{ text }}</p>
              </details>
              <component v-if="Reader" :is="Reader" :job="reviewJob" :key="reviewJob.local"
                @dirty="(job, dirty) => job.dirty = dirty" @saved="job => job.saved = true"></component>
              <button v-else-if="readError" class="btn" @click="review(reviewJob)">{{ tr('重试加载阅读器', 'Reload reader') }}</button>
            </section>
          </div>
          <aside ref="optionsPanel" v-show="!reviewing || setupOpen" class="side-col" tabindex="-1">
            <n-card v-if="session?.identify && streamState === 'streaming'" :bordered="false" class="panel enrollment" size="small">
              <template #header><span class="panel-title"><a-icon name="mic" size="15"></a-icon>{{ t('spk.panel') }}</span></template>
              <n-empty v-if="!speaker" :description="t('spk.empty')" size="small"></n-empty>
              <template v-else>
                <label class="adv-field">{{ t('adv.speaker') }}
                  <select class="btn" id="enroll-target" :value="speaker.label" @change="selectedLabel = $event.target.value">
                    <option v-for="sp in speakers" :key="sp.label" :value="sp.label">{{ sp.name || sp.label }}</option>
                  </select>
                </label>
                <div v-if="speaker.name" class="actions">
                  <n-tag size="tiny" type="success" :bordered="false">{{ speaker.enrolled === 'matched' ? tr('已匹配已有说话人', 'Matched existing speaker') :
                    speaker.enrolled === 'created' ? t('spk.enrolled') : tr('已关联声纹库', 'Linked to library') }}</n-tag>
                  <button v-if="speaker.speakerId" class="btn" :title="t('spk.idTip')" @click="copyId(speaker.speakerId)">
                    {{ speaker.speakerId.slice(0, 8) }}…
                  </button>
                </div>
                <template v-else>
                  <div class="field-title">
                    <span>{{ tr('登记姓名', 'Enrollment name') }}</span>
                    <field-help field="enroll-name" :label="tr('声纹登记', 'Voiceprint enrollment')" :text="tr('选择本场的说话人标签，输入 1–128 个字符的显示名。仅在本人同意后登记，此操作会持久保存声纹。', 'Choose a speaker label from this session and a display name of 1–128 characters. Enrollment stores a persistent voiceprint and requires consent.')"></field-help>
                  </div>
                  <n-input :key="speaker.label" v-model:value="drafts[speaker.label]" :maxlength="128" :placeholder="t('spk.namePlaceholder')" :disabled="!!pendingLabel"></n-input>
                  <label class="adv-field"><span class="lbl">{{ t('spk.consent') }}</span>
                    <input type="checkbox" id="enroll-consent" v-model="consent" :disabled="!!pendingLabel">
                  </label>
                  <n-button id="enroll" type="primary" :disabled="!!pendingLabel || !consent || !drafts[speaker.label]?.trim()"
                    @click="enrollSpeaker">{{ t('spk.enroll') }}</n-button>
                </template>
              </template>
            </n-card>
            <section v-if="source === 'file'" class="stream-options">
              <h2>{{ tr('模拟推流', 'File stream') }}</h2>
              <div class="ff-opt">
                <n-checkbox v-model:checked="useFfmpeg" size="small" :disabled="busy">{{ t('file.useFfmpeg') }}</n-checkbox>
                <field-help field="ffmpeg" :label="tr('增强解码', 'Enhanced decoding')" :text="t('file.ffmpegTip')"></field-help>
              </div>
              <div class="ff-opt">
                <n-checkbox v-model:checked="noThrottle" size="small">{{ t('file.noThrottle') }}</n-checkbox>
                <field-help field="noThrottle" :label="tr('推流速度', 'Stream pacing')" :text="t('file.longHint')"></field-help>
              </div>
              <p class="note">{{ tr('在浏览器中解码整个文件。长录音建议使用', 'Decodes the entire file in memory. For long recordings use') }}
                <a href="/web-ui">{{ tr('文件转写', 'File transcription') }}</a>
              </p>
              <p v-if="useFfmpeg" class="note">{{ tr('从公共 CDN 下载 ffmpeg-wasm，失败后尝试原生解码。', 'Loads ffmpeg-wasm from a public CDN with browser decoding as fallback.') }}</p>
            </section>
            <section class="session-settings" v-if="enabled">
              <div class="spread">
                <h2 class="panel-title">{{ tr('会话设置', 'Session settings') }}</h2>
                <button class="btn quiet" id="reset-session" :disabled="busy" @click="resetSettings">
                  <a-icon name="refresh" size="14"></a-icon>{{ tr('重置', 'Reset') }}
                </button>
              </div>
              <language-picker class="session-language" v-if="controls.language" v-model="settings.language"
                :placeholder="caps.languages_auto === false ? tr('服务默认', 'Service default') : t('input.langPlaceholder')" :disabled="busy"></language-picker>
              <div v-if="controls.scenePreset" class="adv-field">
                <div class="field-title">
                  <label for="live-scene">{{ t('scene.preset') }}</label>
                  <param-help field="scene_preset" :label="t('scene.preset')"></param-help>
                </div>
                <select class="btn" v-model="settings.scene_preset" id="live-scene" name="scene_preset" :disabled="busy">
                  <option value="">{{ tr('服务默认', 'Default') }}</option>
                  <option v-for="preset in presets" :key="preset" :value="preset">{{ ['balanced', 'live', 'music'].includes(preset) ? t('preset.' + preset) : preset }}</option>
                </select>
              </div>
              <template v-if="controls.identify">
                <div class="adv-field">
                  <div class="field-title">
                    <label for="live-identify">{{ t('input.identify') }}</label>
                    <param-help field="identify_speakers" :label="t('input.identify')"></param-help>
                  </div>
                  <input type="checkbox" name="identify_speakers" id="live-identify" v-model="settings.identify_speakers" :disabled="busy">
                </div>
                <p v-if="settings.identify_speakers" class="note">
                  {{ service.policy?.stream_speaker_auto_enroll === true ? tr('实时自动登记已开启。', 'Live auto-enrollment is on.') :
                    service.policy?.stream_speaker_auto_enroll === false ? tr('实时自动登记已关闭。', 'Live auto-enrollment is off.') :
                    tr('策略未知，匹配可能生成持久声纹记录。', 'Policy unknown. Matching may create persistent voiceprints.') }}
                  <button v-if="service.caps?.task_history?.policy && !service.policy && !busy" class="btn quiet" @click="loadPolicy">{{ tr('查看策略', 'Check policy') }}</button>
                </p>
                <div class="adv-field" v-if="settings.identify_speakers">
                  <div class="field-title">
                    <label for="live-return">{{ t('input.returnId') }}</label>
                    <param-help field="return_speaker_id" :label="t('input.returnId')"></param-help>
                  </div>
                  <input type="checkbox" name="return_speaker_id" id="live-return" v-model="settings.return_speaker_id" :disabled="busy">
                </div>
              </template>
              <details class="session-advanced">
                <summary>{{ t('adv.title') }}</summary>
                <p class="adv-hint">{{ t('adv.hint') }}</p>
                <div class="adv-field">
                  <div class="field-title">
                    <label for="live-name">{{ tr('会话名称', 'Session name') }}</label>
                    <param-help field="wav_name" :label="tr('会话名称', 'Session name')"></param-help>
                  </div>
                  <input class="field" id="live-name" maxlength="64" v-model="settings.wav_name" name="wav_name" placeholder="stream" :disabled="busy">
                </div>
                <div v-for="[key, label, canDisable] in controls.toggles" :key="key" class="adv-field">
                  <div class="field-title">
                    <label :for="key">{{ t('adv.' + label) }}</label>
                    <param-help :field="key" :label="t('adv.' + label)"></param-help>
                  </div>
                  <select class="btn" v-model="settings[key]" :name="key" :id="key" :disabled="busy">
                    <option :value="null">{{ tr('服务默认', 'Default') }}</option>
                    <option :value="true">{{ tr('开启', 'On') }}</option>
                    <option v-if="canDisable" :value="false">{{ tr('关闭', 'Off') }}</option>
                  </select>
                </div>
                <p v-if="caps.features?.punctuation?.native !== false" class="adv-hint">
                  {{ caps.features?.punctuation?.native ? tr('保留原生标点', 'Native punctuation stays') :
                    tr('原生标点未确认', 'Native punctuation unknown') }}
                </p>
                <div v-for="[key, label, min, max, step] in controls.numbers" :key="key" class="number-setting">
                  <label class="adv-field">
                    <span class="lbl">{{ t('adv.' + label) }}<small>{{ min }} – {{ max }}</small></span>
                    <n-input-number v-model:value="settings[key]" size="small" :min="min" :max="max" :step="step"
                      clearable :placeholder="ph(key)" :disabled="busy"></n-input-number>
                  </label>
                  <param-help :field="key" :label="t('adv.' + label)"></param-help>
                </div>
              </details>
            </section>
            <p class="note">{{ tr('定稿只保留在本页，追加时另起一场。', 'Transcripts stay in this tab. Each new session starts its own timeline.') }}</p>
          </aside>
        </div>
      </main>`,
  };

  mountApp(AppBody);
})();
