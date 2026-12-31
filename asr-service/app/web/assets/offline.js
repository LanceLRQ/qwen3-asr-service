import './common.js'
import { LanguagePicker, ParamHelp } from './parameters.js'
import { fileFeatures, fileOptions, isChinese } from './capabilities.js'
import { useTasks, active, statusText, taskNote, explain } from './tasks.js'

const { computed, ref, reactive, watch, shallowRef, onBeforeUnmount } = Vue
const { tr, service, ready, refreshService, loadPolicy, openKey, syncStoredKey, fmtBytes, fmtDate, fmtTime, mountApp, locale } = window.AsrCommon

const defaultSettings = () => ({
  context: '', hotwords: '', withItn: false,
  language: '', tagOnly: false, tagScene: true, scenePreset: '', identifySpeakers: false, returnSpeakerId: false,
  adv: { withWords: null, diarize: null, withPunc: null, maxSegment: null, idThreshold: null, idMargin: null },
})

const ReuseFile = {
  props: ['job'],
  emits: ['choose'],
  setup: () => ({ tr }),
  template: `
    <div>
      <button type="button" class="btn" id="reuse-file" @click="$emit('choose', job)">
        {{ job.options ? tr('复制可用参数并选文件', 'Copy available options to new files') : tr('用当前设置新建', 'New task with current settings') }}
      </button>
      <p v-if="!job.options" class="note">{{ tr('没有原始参数快照，无法精确复跑。', 'Original options are unavailable. Exact replay is not possible.') }}</p>
    </div>`,
}

mountApp({
  components: { LanguagePicker, ParamHelp, ReuseFile },
  setup() {
    const tasks = useTasks()
    const { current, submit, choose } = tasks
    const settings = reactive(defaultSettings())
    const srv = computed(() => fileFeatures(service.caps))
    const options = computed(() => fileOptions(service.caps, settings))
    const words = computed(() => options.value.hotwords || [])
    const promptError = computed(() => {
      const context = options.value.context || ''
      if ([...context].length > 512) return tr('场景限 512 个字符', 'Context limit is 512 characters')
      if (words.value.length > 64 || words.value.some(word => [...word].length > 64)) {
        return tr('最多 64 个热词，每个词限 64 个字符', 'Up to 64 terms of 64 characters each')
      }
      const prompt = [context, words.value.join(' ')].filter(Boolean).join('\n')
      return [...prompt].length > 1024 ? tr('场景与热词合计限 1024 个字符', 'Combined limit is 1024 characters') : ''
    })
    const demoDialog = ref(null)
    const exampleBusy = ref(false)
    const exampleFailed = ref(false)
    const license = new URL('./example/README.md', import.meta.url).href
    const sampleAvailable = document.body.dataset.example === '1'
    // review.wav 每 40 ms 的压缩振幅，按 review.json 三个原始片段排列。首屏无需请求音频或稿件。
    const sampleParts = [
      ['A', 0, 2.72, '011001crszzxzvuzsxutxvsldksisobgnnllptsnpolotsuj9l325lmmnonome211000'],
      ['B', 3.52, 6.74, '000244ejjhhdgjjidike945dc4115bfjg54adachiid45bff8379iiifgjlkehkljkffhikllkh521100'],
      ['A', 7.54, 10.225, '1110152enpqrpi51035looo98joosuphpttrssrd713eoh8npl37hokopppjl6211000'],
    ].map(([speaker, start, end, peaks]) => ({
      speaker, start, end,
      path: Array.from(peaks, (digit, i) => {
        const height = Math.max(1, parseInt(digit, 36))
        return 'M' + (start * 25 + i + .5) + ',' + (36 - height) + 'v' + height * 2
      }).join(''),
    }))
    const sampleLength = sampleParts.at(-1).end
    const sampleAudio = ref(null)
    const sampleTime = ref(0)
    const playingSample = ref(false)
    const listenFailed = ref(false)
    function listen(seek) {
      const audio = sampleAudio.value
      if (!audio.src) {
        audio.preload = 'metadata'
        audio.src = new URL('./example/review.wav', import.meta.url).href
        audio.load()
      }
      if (seek != null) {
        audio.currentTime = sampleTime.value = seek
        return
      }
      if (!audio.paused) return audio.pause()
      listenFailed.value = false
      audio.play().catch(error => {
        if (error.name !== 'AbortError' && audio === sampleAudio.value) listenFailed.value = true
      })
    }
    const dragging = ref(false)
    const duration = ref(null)
    const preset = ref('general')
    const purposes = computed(() => [
      ['general', tr('普通转写', 'Transcript')],
      ['meeting', tr('会议访谈', 'Meeting or interview')],
      ['subtitles', tr('制作字幕', 'Subtitles')],
      ...(srv.value.tagging || settings.tagOnly ? [['events', tr('声音事件', 'Sound events')]] : []),
    ])
    function applyPreset(name) {
      preset.value = name
      Object.assign(settings, defaultSettings(), { language: settings.language })
      settings.tagOnly = name === 'events'
      if (name === 'meeting' && srv.value.speaker) settings.adv.diarize = true
      if (name === 'subtitles' && srv.value.align) settings.adv.withWords = true
    }
    const unavailable = computed(() => preset.value === 'meeting' && !srv.value.speaker)
    watch(() => service.caps, (_, before) => {
      if (preset.value === 'meeting' && srv.value.speaker && !before?.speaker_labels) settings.adv.diarize = true
      if (preset.value === 'subtitles' && srv.value.align && !before?.word_timestamps) settings.adv.withWords = true
      if (!srv.value.align) settings.adv.withWords = null
      if (!srv.value.speaker) settings.adv.diarize = null
      if (!srv.value.punc) settings.adv.withPunc = null
      if (!service.caps?.scene_presets?.includes(settings.scenePreset)) settings.scenePreset = ''
    })
    const language = computed(() => service.caps?.languages_auto ?
      tr('自动检测', 'Detect automatically') : tr('服务默认', 'Service default'))
    const differences = computed(() => Object.entries(options.value).filter(([key]) => key !== 'language').map(([key, value]) => {
      if (key === 'context') return tr('场景提示', 'Context')
      if (key === 'hotwords') return tr('热词', 'Hotwords') + ' ' + value.length
      const label = {
        with_itn: tr('中文阅读稿', 'Chinese ITN'),
        with_words: tr('词时间', 'Words'), with_punc: tr('额外标点恢复', 'Restore punctuation'),
        diarize: tr('分人', 'Diarization'), identify_speakers: tr('声纹匹配', 'Identify'),
        return_speaker_id: tr('声纹 ID', 'Speaker ID'), speaker_id_threshold: tr('识别阈值', 'Threshold'),
        speaker_id_margin: tr('区分余量', 'Margin'), max_segment: tr('分段秒数', 'Segment (s)'),
        with_scene: tr('场景时间线', 'Scenes'), scene_preset: tr('场景分类', 'Preset'),
      }[key]
      return label + ' ' + (typeof value !== 'boolean' ? value : value ? tr('开', 'on') : tr('关', 'off'))
    }))
    let sampleRequest
    function cancelExample() {
      sampleRequest?.abort()
      sampleRequest = null
      exampleBusy.value = false
      demoDialog.value?.close()
    }
    async function example(preview) {
      if (exampleBusy.value || !sampleAvailable || (!preview && (!tasks.canUpload.value || !service.caps?.offline_api))) return
      sampleAudio.value?.pause()
      const controller = sampleRequest = new AbortController()
      const timeout = setTimeout(() => controller.abort(), 15000)
      exampleBusy.value = true
      exampleFailed.value = false
      try {
        const get = async (extension, format) => {
          const response = await fetch(new URL('./example/review.' + extension, import.meta.url), { signal: controller.signal })
          if (!response.ok) throw new Error('Missing sample')
          return response[format]()
        }
        const [blob, result] = await Promise.all([get('wav', 'blob'), preview ? get('json', 'json') : null])
        if (controller !== sampleRequest) return
        if (!blob.size) throw new Error('Empty sample')
        if (!preview) demoDialog.value.close()
        const job = choose(new File([blob], 'design-review.wav', { type: 'audio/wav' }))
        applyPreset('general')
        settings.language = ''
        if (preview) {
          job.preview = true
          job.status = 'completed'
          job.data = { status: 'completed', result }
        } else {
          submit(job, 'asr', {})
        }
      } catch {
        if (controller === sampleRequest) exampleFailed.value = true
      } finally {
        clearTimeout(timeout)
        if (controller === sampleRequest) {
          sampleRequest = null
          exampleBusy.value = false
        }
      }
    }
    const batchReport = ref(null)
    const bundling = ref(false)
    const exportFormat = ref('txt')
    const selected = computed(() => tasks.batches.flatMap(batch => batch.rows.filter(job => job.selected)))
    const hasReading = computed(() => selected.value.some(job => job.document ? job.document.state.reading === 'display' :
      job.data?.result?.segments?.some(segment => segment.display_text)))
    const pending = computed(() => tasks.batches.some(batch =>
      batch.rows.some(job => ['draft', 'waiting', 'uploading', 'uncertain'].includes(job.status))))
    const draftCount = computed(() => current.value?.batch?.rows.filter(job => job.status === 'draft').length || 0)
    const showQueue = computed(() => tasks.batches.length > 1 || tasks.batches.some(batch =>
      batch.rows.length > 1 || batch.rows.some(job => job.status === 'waiting' || job.status === 'draft' || job.path === 'audio/tag')))
    function selectCompleted() {
      for (const batch of tasks.batches) for (const job of batch.rows) job.selected = job.status === 'completed'
    }
    let bundleAttempt = 0
    async function downloadBatch() {
      if (bundling.value || !selected.value.length) return
      bundling.value = true
      batchReport.value = null
      const version = service.credentialChange
      const jobs = selected.value
      const format = exportFormat.value
      try {
        const module = await (bundleAttempt ? import('./bundle.js?retry=' + bundleAttempt) : import('./bundle.js'))
        if (version === service.credentialChange) batchReport.value = module.exportBatch(jobs, format, locale.value)
      } catch {
        bundleAttempt++
        if (version === service.credentialChange) batchReport.value = { failed: true }
      } finally {
        bundling.value = false
      }
    }
    const reuseSource = ref(null)
    function reuse(job, sameDraft = false) {
      const tag = job.path === 'audio/tag'
      const purpose = tag ? 'events' : job.purpose || 'general'
      settings.language = ''
      applyPreset(purpose)
      const opts = job.options
      if (!opts) return
      // 只复制当前可用的非敏感参数。阈值在重新选择匹配前不生效。
      if (tag) settings.tagScene = opts.with_scene ?? true
      if (!tag) {
        settings.language = opts.language ?? ''
        settings.withItn = !!opts.with_itn
        if (sameDraft) {
          settings.context = opts.context || ''
          settings.hotwords = opts.hotwords?.join('\n') || ''
        }
        const adv = settings.adv
        // 有快照时，字段省略代表“服务默认”，不能沿用用途预设的开启值。
        adv.withWords = srv.value.align && (opts.with_words !== false || srv.value.omitWords) ? opts.with_words ?? null : null
        adv.diarize = srv.value.speaker && (opts.diarize !== false || srv.value.omitSpeaker) ? opts.diarize ?? null : null
        if (srv.value.punc) adv.withPunc = opts.with_punc ?? null
        adv.maxSegment = opts.max_segment ?? null
        if (srv.value.speakerDb && adv.diarize !== false) {
          adv.idThreshold = opts.speaker_id_threshold ?? null
          adv.idMargin = opts.speaker_id_margin ?? null
        }
      }
      if ((tag ? settings.tagScene : srv.value.scene) && service.caps?.scene_presets?.includes(opts.scene_preset)) {
        settings.scenePreset = opts.scene_preset
      }
    }
    function draftOptions() {
      const copy = { ...options.value }
      delete copy.identify_speakers
      delete copy.return_speaker_id
      if (settings.adv.idThreshold != null) copy.speaker_id_threshold = settings.adv.idThreshold
      if (settings.adv.idMargin != null) copy.speaker_id_margin = settings.adv.idMargin
      return { purpose: preset.value, path: settings.tagOnly ? 'audio/tag' : 'asr', options: copy }
    }
    watch(current, (job, previous) => {
      sampleAudio.value?.pause()
      if (job?.batch === previous?.batch) return
      if (previous?.batch && previous.status === 'draft') {
        if (previous.batch.rows.length) previous.batch.draft = draftOptions()
        else settings.context = settings.hotwords = ''
      }
      settings.identifySpeakers = false
      if (job?.batch && job.status === 'draft') reuse(job.batch.draft || {}, true)
    }, { flush: 'sync' })
    function retry(job) {
      if (!canSwitch() || job.issue?.status === 401) return
      tasks.chooseFiles([job.file])
      reuse(job)
    }
    function useWithNewFile(job) {
      reuseSource.value = job.options ? job : draftOptions()
      picker.value.click()
    }
    const policyText = computed(() => {
      const policy = service.policy
      if (policy?.task_persistence === false) return tr('未启用持久化，重启后无法恢复。', 'In-memory only. Tasks cannot be restored after a restart.')
      if (policy?.task_persistence !== true) return tr('当前服务的持久化和保留期未知。', 'Persistence and retention unknown.')
      const days = policy.task_retention_days
      return days === 0 ? tr('已持久化，启动时不自动清理。', 'Persisted. No automatic cleanup on startup.') :
        days > 0 ? tr('已持久化，服务启动时清理超过 ' + days + ' 天的记录。', 'Persisted. Records older than ' + days + ' days are removed on startup.') :
          tr('已持久化，保留期未知。', 'Persisted. Retention unknown.')
    })

    function home() {
      if (!canSwitch()) return
      current.value = null
      dragging.value = false
      reuse({})
    }
    const configuring = computed(() => !current.value || current.value.status === 'draft')
    const canSubmit = computed(() => !promptError.value && !unavailable.value && tasks.canUpload.value && current.value?.status === 'draft' &&
      (settings.tagOnly ? srv.value.tagging : !!service.caps?.offline_api))
    const toggles = computed(() => [
      ['withWords', tr('词时间', 'Word timestamps'), srv.value.align, srv.value.omitWords],
      ['diarize', tr('说话人分离', 'Separate speakers'), srv.value.speaker, srv.value.omitSpeaker],
      ['withPunc', tr('额外标点恢复', 'Restore punctuation'), srv.value.punc, true],
    ].filter(([, , available]) => available))
    const identifyAllowed = computed(() => srv.value.speakerDb && !settings.tagOnly && settings.adv.diarize !== false)
    watch(identifyAllowed, allowed => {
      if (allowed) return
      settings.identifySpeakers = false
      settings.adv.idThreshold = settings.adv.idMargin = null
    }, { flush: 'sync' })
    watch(() => settings.identifySpeakers, enabled => {
      if (enabled) return
      settings.returnSpeakerId = false
      settings.adv.idThreshold = settings.adv.idMargin = null
    }, { flush: 'sync' })
    function send() {
      if (!canSubmit.value) return
      tasks.enqueue(current.value, preset.value, settings.tagOnly ? 'audio/tag' : 'asr', options.value)
      settings.context = settings.hotwords = ''
      settings.identifySpeakers = false
    }
    const picker = ref(null)
    const audioSrc = ref('')
    function releaseAudio() {
      if (audioSrc.value) URL.revokeObjectURL(audioSrc.value)
      audioSrc.value = ''
    }
    function updateAudio() {
      sampleTime.value = 0
      playingSample.value = listenFailed.value = false
      releaseAudio()
      duration.value = null
      const file = current.value?.playbackFile || current.value?.file
      if (file) audioSrc.value = URL.createObjectURL(file)
    }
    watch([current, () => current.value?.playbackFile || current.value?.file], updateAudio)
    function pick(files) {
      dragging.value = false
      if (exampleBusy.value) return
      if (files?.length && canSwitch()) {
        tasks.chooseFiles(files, !current.value ? draftOptions() : undefined)
        if (reuseSource.value) reuse(reuseSource.value)
      }
      reuseSource.value = null
      picker.value.value = ''
    }
    const editedJobs = new Set()
    function dirtyChange(job, dirty) {
      if (dirty) editedJobs.add(job.local)
      else editedJobs.delete(job.local)
    }
    function canSwitch() {
      const job = current.value
      // 只有示例预览不进入本页文件列表。
      if (!job?.preview || !editedJobs.has(job.local)) return true
      if (!window.confirm(tr('离开会放弃当前示例稿的修改，仍要继续？', 'Leave and discard your example edits?'))) return false
      editedJobs.delete(job.local)
      return true
    }
    function openJob(job) {
      if (canSwitch()) tasks.openJob(job)
    }
    async function deleteJob(job) {
      await tasks.removeHistory(job, editedJobs.has(job.local))
      if (job.status === 'not_found') editedJobs.delete(job.local)
    }
    const uploading = computed(() => tasks.batches.some(b => b.rows.some(j => j.status === 'uploading')) ||
      tasks.recent.some(j => j.status === 'uploading'))
    function confirmKeyChange(event) {
      if (uploading.value) {
        service.keyBlocked = !event.detail.external
        event.preventDefault()
        return
      }
      if (editedJobs.size && (event.detail.external ||
          !window.confirm(tr('切换凭据会清除本页草稿，继续？', 'Changing credentials clears page drafts. Continue?')))) {
        event.preventDefault()
        return
      }
      if (demoDialog.value?.open) cancelExample()
    }
    function beforeLeave(event) {
      if (!editedJobs.size && !pending.value) return
      event.preventDefault()
      event.returnValue = true
    }
    watch(() => service.credentialChange, () => {
      editedJobs.clear()
      settings.context = settings.hotwords = ''
      batchReport.value = reuseSource.value = null
      if (current.value?.status !== 'draft') reuse({})
    })
    window.addEventListener('asr-key-change', confirmKeyChange)
    window.addEventListener('beforeunload', beforeLeave)
    window.addEventListener('pagehide', cancelExample)
    window.addEventListener('pagehide', releaseAudio)
    window.addEventListener('pageshow', updateAudio)
    onBeforeUnmount(() => {
      window.removeEventListener('asr-key-change', confirmKeyChange)
      window.removeEventListener('beforeunload', beforeLeave)
      window.removeEventListener('pagehide', cancelExample)
      cancelExample()
      window.removeEventListener('pagehide', releaseAudio)
      window.removeEventListener('pageshow', updateAudio)
      releaseAudio()
    })
    const Reader = shallowRef(null)
    const loadFailed = ref(false)
    let readerAttempt = 0
    async function loadReader() {
      loadFailed.value = false
      try {
        const module = await (++readerAttempt === 1 ? import('./transcript.js') : import('./transcript.js?retry=' + readerAttempt))
        Reader.value = module.default
      } catch {
        loadFailed.value = true
      }
    }
    watch(() => current.value?.data?.result, result => {
      if (result && !Reader.value) loadReader()
    })
    watch([locale, () => tasks.history.open], () => {
      document.title = (tasks.history.open ? tr('服务任务', 'Service tasks') : tr('文件转写', 'Transcribe')) + ' · Qwen3-ASR'
    }, { immediate: true })
    const transfer = computed(() => current.value?.transfer)
    const uploaded = computed(() => {
      const t = transfer.value
      if (t?.sent || current.value?.id) return 1
      return t?.total ? t.loaded / t.total : null
    })
    const processing = computed(() => {
      const job = current.value
      return job?.status === 'processing' && Number.isFinite(job.progress) && job.progress >= 0 && job.progress <= 1
        ? job.progress : null
    })
    const percent = ratio => ratio === 1 ? '100%' : Math.min(99.9, Math.round(ratio * 1000) / 10) + '%'
    const peak = computed(() => Math.max(1, ...transfer.value.samples))
    const size = n => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : fmtBytes(n)
    const statuses = ['pending', 'processing', 'completed', 'failed', 'cancelled']
    return { ...tasks, openJob, tr, service, ready, refreshService, active, statusText, taskNote, explain, statuses, openKey, syncStoredKey, uploading,
      configuring, sampleParts, sampleLength, sampleAudio, sampleTime, playingSample, listenFailed, listen,
      picker, pick, settings, srv, canSubmit, toggles, identifyAllowed, send, fmtBytes, fmtDate, isChinese, words, promptError,
      demoDialog, example, cancelExample, retry, exampleBusy, exampleFailed, sampleAvailable, license, dragging, home, duration, fmtTime,
      preset, applyPreset, purposes, language, unavailable, differences, deleteJob, policyText, loadPolicy,
      showQueue, pending, draftCount, reuseSource, useWithNewFile, batchReport, bundling, exportFormat, selected, hasReading, selectCompleted, downloadBatch,
      transfer, uploaded, processing, percent, size, peak, audioSrc, dirtyChange, Reader, loadReader, loadFailed }
  },
  template: `
    <main class="file-page stack" :class="{ reviewing: !history.open && current?.data?.result, 'task-page': !configuring, 'queue-page': history.open }">
      <div v-if="service.keyPending" class="notice spread" role="status">
        {{ tr('其他页面已更改密钥。本页暂用原凭据，已暂停后续上传。切换前请下载校对稿。', 'Key changed elsewhere. This page keeps its original credentials and pauses new uploads. Download edits before switching.') }}
        <button class="btn" id="sync-key" :disabled="uploading" @click="syncStoredKey(false)">{{ tr('同步密钥', 'Apply key change') }}</button>
      </div>
      <input type="file" id="audio-input" multiple @cancel="reuseSource = null" accept="audio/*,.amr,.wma,.opus" hidden ref="picker" @change="pick($event.target.files)">
      <div v-if="!history.open" class="spread page-title">
        <div class="actions file-heading">
          <button v-if="current" class="iconbtn" :aria-label="tr('返回文件转写', 'Back to files')" @click="home"><a-icon name="back" size="20"></a-icon></button>
          <h1 v-if="configuring">{{ tr('新建转写', 'New transcription') }}</h1>
          <template v-else>
            <h1 :title="current.name || current.id">{{ current.name || current.id }}</h1>
            <span v-if="current.preview" class="note">{{ tr('示例稿', 'Example') }}</span>
            <span v-else-if="current.status === 'completed'" class="done-mark"><a-icon name="check"></a-icon>{{ statusText(current) }}</span>
          </template>
        </div>
        <div class="actions file-controls">
          <button v-if="current" class="btn" type="button" :aria-label="tr('选择其他音频', 'Choose another file')" @click="picker.click()">
            <a-icon name="upload"></a-icon><span>{{ tr('选择其他音频', 'Choose another file') }}</span>
          </button>
          <button v-if="configuring" class="btn jump-settings" :aria-label="tr('转到设置', 'Go to settings')"
            @click="$refs.options.scrollIntoView({ block: 'start' }); $refs.options.focus({ preventScroll: true })">
            <a-icon name="sliders"></a-icon><span>{{ tr('设置', 'Settings') }}</span>
          </button>
          <button class="btn" :aria-label="tr('服务任务', 'Service tasks')" @click="history.open = true">
            <a-icon name="history"></a-icon><span>{{ tr('服务任务', 'Service tasks') }}</span></button>
        </div>
      </div>
      <section v-if="history.open" class="history">
        <header class="spread queue-heading">
          <div class="actions">
            <button class="iconbtn" :aria-label="tr('返回文件转写', 'Back to files')" @click="history.open = false"><a-icon name="back" size="20"></a-icon></button>
            <h1>{{ tr('服务任务', 'Service tasks') }}</h1>
            <field-help field="retention" :label="tr('保留策略', 'Retention')" :text="policyText +
              (service.policy?.task_result_ttl_seconds != null ? tr(' 内存结果保留秒数', ' In-memory retention (s)') + ' · ' + service.policy.task_result_ttl_seconds +
                tr('，清理间隔', ', cleanup interval (s)') + ' · ' + service.policy.task_cleanup_interval_seconds : '')"></field-help>
          </div>
          <button class="btn primary" @click="history.open = false; home()"><a-icon name="upload"></a-icon>{{ tr('新建转写', 'New transcription') }}</button>
        </header>
        <form class="actions queue-filter" @submit.prevent="searchHistory">
          <select class="field" v-model="history.filter" :aria-label="tr('任务状态', 'Task status')">
            <option value="">{{ tr('不限状态', 'All states') }}</option>
            <option v-for="status in statuses" :value="status" :key="status">{{ statusText({ status }) }}</option>
          </select>
          <label class="reader-search actions">
            <a-icon name="search"></a-icon>
            <input id="history-query" type="search" class="field" v-model.trim="history.search" maxlength="255"
              :aria-label="tr('文件名', 'File name')" :placeholder="paged ? tr('按文件名搜索', 'Search by filename') : tr('搜索已加载文件', 'Search loaded names')">
          </label>
          <button class="btn" :disabled="history.loading">{{ tr('搜索', 'Search') }}</button>
          <button class="btn quiet" type="button" :disabled="history.loading" @click="loadHistory"><a-icon name="refresh"></a-icon>{{ tr('刷新', 'Refresh') }}</button>
        </form>
        <p v-if="history.issue" role="alert">{{ explain(history.issue) }}
          <button v-if="history.issue.status === 401" class="btn" @click="openKey">{{ tr('更新密钥', 'Update key') }}</button>
        </p>
        <p v-if="history.notice" role="status">{{ history.notice }}</p>
        <div class="history-list" :aria-busy="history.loading" tabindex="0">
          <div class="queue-labels" aria-hidden="true">
            <span>{{ tr('文件名 / 任务编号', 'Recording / Task ID') }}</span><span>{{ tr('创建时间', 'Created') }}</span>
            <span>{{ tr('状态', 'Status') }}</span><span>{{ tr('操作', 'Action') }}</span>
          </div>
          <p v-if="!history.issue && !history.loading && !rows.length" class="queue-empty">
            {{ history.filename || history.filter ? tr('没有符合条件的任务', 'No matching tasks') : tr('暂无任务', 'No tasks') }}</p>
          <div v-for="job in rows" :key="job.id" class="history-row">
            <a class="task-row" :href="taskUrl(job.id)" :aria-disabled="job.deleting" :aria-current="job === current ? 'true' : null"
              @click.exact.prevent="openJob(job)">
              <span class="queue-name">{{ job.name || job.id }}<small v-if="job.name">{{ job.id }}</small></span>
              <time>{{ job.created ? fmtDate(job.created) : '—' }}</time>
              <span class="queue-status" :class="job.status">{{ statusText(job) }}
                <template v-if="job.status === 'processing' && Number.isFinite(job.progress)"> · {{ percent(job.progress) }}</template>
              </span>
            </a>
            <button class="iconbtn delete-history" v-if="job.canDelete && !active(job)" :disabled="job.deleting" @click="deleteJob(job)"
              :aria-label="tr('删除历史', 'Delete history')" :title="tr('删除历史', 'Delete history')"><a-icon name="trash"></a-icon></button>
          </div>
        </div>
        <footer class="spread queue-footer">
            <span v-if="!history.loading" class="note" id="history-count">{{ paged ?
              tr('第 ' + (history.previous.length + 1) + ' 页 · ' + rows.length + ' 条', 'Page ' + (history.previous.length + 1) + ' · ' + rows.length + ' items') :
              tr('已加载 ' + history.rows.length + ' 条，仅在已加载记录中搜索文件名', history.rows.length + ' loaded. File search covers loaded items only.') }}</span>
            <span v-else role="status">{{ tr('正在读取…', 'Loading…') }}</span>
            <div v-if="paged" class="actions">
              <button id="history-prev" class="btn" :disabled="!history.previous.length || history.loading" @click="changePage(false)">{{ tr('上一页', 'Previous') }}</button>
              <button id="history-next" class="btn" :disabled="!history.next || history.loading" @click="changePage(true)">{{ tr('下一页', 'Next') }}</button>
            </div>
        </footer>
      </section>
      <div v-else class="workspace file-studio" @dragover.prevent @drop.prevent="pick($event.dataTransfer.files)">
        <div class="main-col stack">
          <section v-if="!current" class="welcome stack">
            <button type="button" class="drop" :class="{ dragging }" :disabled="exampleBusy"
              @dragover.prevent="dragging = true" @dragleave="dragging = false" @click="picker.click()">
              <svg class="audio-mark" width="68" height="54" viewBox="0 0 68 54" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">
                <rect x="8" y="9" width="32" height="40" rx="5" transform="rotate(-12 8 9)" fill="var(--paper)" stroke="var(--edge)"></rect>
                <path d="M27 5h17l11 11v27a5 5 0 0 1-5 5H27a5 5 0 0 1-5-5V10a5 5 0 0 1 5-5Z" fill="var(--paper)"></path>
                <path d="M44 5v9a2 2 0 0 0 2 2h9"></path>
                <path d="M30 29v3m4-7v11m4-15v19m4-14v9m4-7v5" stroke-linecap="round" stroke-width="2.4" stroke="var(--accent)"></path>
              </svg>
              <strong class="drag-hint">{{ tr('把录音拖到这里', 'Drop audio files here') }}</strong>
              <strong class="touch-hint">{{ tr('导入设备中的录音', 'Import recordings') }}</strong>
              <span class="note">{{ tr('支持批量导入 WAV、MP3、FLAC、M4A 等格式', 'Import one or more WAV, MP3, FLAC or M4A files') }}</span>
              <span class="btn primary"><a-icon name="upload" size="17"></a-icon>{{ tr('选择音频', 'Choose audio') }}</span>
            </button>
            <div class="sample-block stack">
              <div class="spread">
                <h2>{{ tr('示例录音', 'Sample recording') }}</h2>
                <button id="try-example" class="btn quiet" :disabled="!sampleAvailable || exampleFailed || exampleBusy || !canUpload || !service.caps?.offline_api"
                  @click="demoDialog.showModal()">{{ tr('用示例测试服务', 'Test with example') }}<a-icon name="arrow"></a-icon></button>
              </div>
              <div class="sample-row stack">
                <div class="sample-header">
                  <button v-if="sampleAvailable" class="iconbtn listen" :aria-label="playingSample ? tr('暂停示例', 'Pause example') : tr('试听示例', 'Play example')"
                    :disabled="exampleBusy" @click="listen()"><a-icon :name="playingSample ? 'pause' : 'play'" size="18"></a-icon></button>
                  <div class="sample-title">
                    <strong>{{ tr('设计评审改期', 'Rescheduling a review') }}</strong>
                    <p class="note">{{ tr('合成对话 · 英语 · 2 人', 'Synthetic · English · 2 voices') }}</p>
                  </div>
                  <span v-if="sampleAvailable" class="sample-clock">{{ fmtTime(sampleTime) }} <span>/ {{ fmtTime(sampleLength) }}</span></span>
                </div>
                <template v-if="sampleAvailable">
                  <audio ref="sampleAudio" preload="none" @timeupdate="sampleTime = $event.target.currentTime"
                    @playing="playingSample = true" @pause="playingSample = false" @error="listenFailed = true"></audio>
                  <div class="sample-track" :style="{ '--position': sampleTime / sampleLength * 100 + '%' }">
                    <div class="scale" aria-hidden="true">
                      <span v-for="tick in [0,2,4,6,8,10]" :key="tick" :style="{ left: tick / sampleLength * 100 + '%' }">
                        {{ fmtTime(tick).slice(0, 5) }}
                      </span>
                    </div>
                    <svg aria-hidden="true" :viewBox="'0 0 ' + sampleLength * 25 + ' 72'" preserveAspectRatio="none">
                      <path v-for="part in sampleParts" :key="part.start" :d="part.path" :class="'voice-' + part.speaker" stroke="currentColor" stroke-width=".66"></path>
                    </svg>
                    <div class="speaker-lane" aria-hidden="true">
                      <span v-for="part in sampleParts" :key="part.start" :class="'voice-' + part.speaker"
                        :style="{left: part.start / sampleLength * 100 + '%', width: (part.end - part.start) / sampleLength * 100 + '%'}">{{ part.speaker }}</span>
                    </div>
                    <input type="range" min="0" :max="sampleLength" step="0.01" :value="sampleTime" :aria-label="tr('示例播放位置', 'Example position')"
                      :aria-valuetext="fmtTime(sampleTime)" @input="listen($event.target.valueAsNumber)">
                  </div>
                  <p v-if="listenFailed" role="alert" class="notice">{{ tr('无法试听，可以直接查看示例稿。', 'Playback unavailable. Open the example transcript instead.') }}</p>
                </template>
                <div class="spread sample-footer">
                  <span class="note">{{ tr('本地预览，无需连接服务', 'Preview locally without a service') }}</span>
                  <button id="preview-example" class="btn" :disabled="!sampleAvailable || exampleBusy" @click="example(true)">
                    {{ tr('查看示例稿', 'Preview transcript') }}<a-icon name="arrow"></a-icon></button>
                </div>
              </div>
              <p v-if="!sampleAvailable || exampleFailed" class="notice" role="alert">
                {{ tr('示例暂不可用，可选择自己的文件。', 'Example unavailable. Choose your own file.') }}
              </p>
            </div>
            <button v-if="exampleBusy && !demoDialog?.open" class="btn" @click="cancelExample">{{ tr('取消加载', 'Cancel loading') }}</button>
            <dialog ref="demoDialog" @cancel="cancelExample" class="sheet" aria-labelledby="ask-title">
              <h2 id="ask-title">{{ tr('提交示例录音？', 'Send the example?') }}</h2>
              <p>{{ tr('合成录音将提交给本服务，可能转交上游。转写会生成一条服务任务，有访问权限的人可能看到结果。', 'This synthetic recording goes to this service and possibly its upstream. The task may be visible to others with access.') }}</p>
              <p v-if="exampleFailed" class="notice">{{ tr('示例不可用，请选择本地文件。', 'Example unavailable. Choose a local file.') }}</p>
              <div class="actions">
                <button class="btn" @click="cancelExample">{{ tr('取消', 'Cancel') }}</button>
                <button class="btn primary" :disabled="exampleBusy || exampleFailed || !canUpload || !service.caps?.offline_api" @click="example(false)">
                  {{ tr('确认提交', 'Confirm submission') }}</button>
              </div>
            </dialog>
          </section>
          <section v-else class="result-panel stack">
            <div v-if="configuring" class="source-file stack">
              <div class="spread">
                <h2 class="panel-title"><a-icon name="offline" size="19"></a-icon>{{ current.name || current.id }}</h2>
                <div v-if="current.file" class="file-meta">
                  {{ fmtBytes(current.file.size) }} <span v-if="duration != null">· {{ fmtTime(duration) }}</span>
                </div>
              </div>
              <audio v-if="audioSrc" :src="audioSrc" class="audio-box" controls preload="metadata"
                @loadedmetadata="duration = Number.isFinite($event.target.duration) ? $event.target.duration : null"></audio>
            </div>
            <template v-if="!configuring">
              <section v-if="!current.data?.result" class="transfer-panel">
                <div class="spread transfer-heading">
                  <h2 role="status">{{ statusText(current) }}</h2>
                  <div v-if="current.file" class="file-meta">
                    {{ size(current.file.size) }} <span v-if="duration != null">· {{ fmtTime(duration) }}</span>
                  </div>
                </div>
                <div v-if="transfer" class="transfer-step" :class="{ sent: transfer.sent }">
                  <div class="spread">
                    <h3 class="panel-title"><a-icon name="upload" size="18"></a-icon>{{ tr('文件上传', 'File upload') }}</h3>
                    <strong v-if="uploaded != null">{{ percent(uploaded) }}</strong>
                    <span v-else class="note">—</span>
                  </div>
                  <progress max="1" :value="uploaded" :aria-label="tr('上传进度', 'Upload progress')"></progress>
                  <div class="transfer-stats">
                    <div>
                      <span>{{ tr('已发送', 'Sent') }}</span>
                      <b>{{ transfer.loaded == null ? '—' : size(transfer.loaded) }} / {{ transfer.total ? size(transfer.total) : '—' }}</b>
                    </div>
                    <div>
                      <span>{{ transfer.sent ? tr('平均速度', 'Average speed') : tr('上传速度', 'Upload speed') }}</span>
                      <b class="transfer-speed">{{ transfer.rate != null ? size(Math.round(transfer.rate)) + '/s' : '—' }}</b>
                    </div>
                    <div>
                      <span>{{ tr('上传用时', 'Upload time') }}</span>
                      <b>{{ transfer.seconds < 0.1 ? '< 0.1' : transfer.seconds.toFixed(1) }} s</b>
                    </div>
                    <div v-if="transfer.samples.length > 1" class="transfer-trend">
                      <span>{{ tr('最近测速', 'Recent speeds') }}</span>
                      <div class="rate-bars">
                        <i v-for="(rate, i) in transfer.samples" :key="i" :style="{ height: rate / peak * 100 + '%' }"
                          :title="size(Math.round(rate)) + '/s'"></i>
                      </div>
                    </div>
                  </div>
                </div>
                <div v-if="active(current) || current.status === 'uploading' || current.status === 'waiting'" class="transfer-step"
                  :class="{ standby: !active(current) && !transfer?.sent }">
                  <div class="spread">
                    <h3 class="panel-title"><a-icon name="logo" size="19"></a-icon>{{ tr('音频解析', 'Audio analysis') }}</h3>
                    <strong v-if="processing != null">{{ percent(processing) }}</strong>
                    <span v-else class="note">{{ current.status === 'processing' || (current.path === 'audio/tag' && transfer?.sent)
                      ? tr('服务未提供百分比', 'Percentage unavailable')
                      : current.status === 'pending' ? tr('等待调度', 'Waiting for a worker') : tr('尚未开始', 'Not started') }}</span>
                  </div>
                  <progress :aria-label="tr('解析进度', 'Processing progress')" max="1" :value="processing"></progress>
                </div>
                <div class="spread transfer-actions" v-if="current.id">
                  <span class="note">{{ tr('任务编号', 'Task ID') }} · {{ current.id }}</span>
                  <button type="button" class="btn" v-if="active(current)" :disabled="!canCancel || current.querying || current.cancelling"
                    @click="cancel(current)">{{ tr('取消任务', 'Cancel task') }}</button>
                  <button type="button" class="btn" v-if="current.issue && current.id" @click="poll(current)">{{ tr('重新查询', 'Check again') }}</button>
                </div>
                <details v-if="audioSrc" class="source-preview">
                  <summary>{{ tr('试听原音频', 'Listen to source') }}</summary>
                  <audio :src="audioSrc" class="audio-box" controls preload="metadata"
                    @loadedmetadata="duration = Number.isFinite($event.target.duration) ? $event.target.duration : null"></audio>
                </details>
              </section>
              <p v-if="active(current) && !canCancel" class="note">
                {{ tr('服务未声明可安全区分取消与删除，仅能查询进度。', 'This service cannot confirm safe cancellation. You can still check progress.') }}</p>
              <p v-if="taskNote(current)" role="alert">{{ taskNote(current) }}</p>
              <button type="button" class="btn" v-if="current.issue?.status === 401" @click="openKey">{{ tr('更新密钥', 'Update key') }}</button>
              <button type="button" class="btn" v-else-if="current.status === 'failed' && current.file"
                @click="retry(current)">{{ tr('保留文件，重新设置', 'Retry with this file') }}</button>
              <reuse-file v-if="current.id && !current.data?.result && !active(current) && current.status !== 'checking'"
                :job="current" @choose="useWithNewFile"></reuse-file>
              <template v-if="current.data?.result">
                <component v-if="Reader" :is="Reader" :key="current.local" :job="current" :src="audioSrc"
                  @associate="current.playbackFile = $event" @dirty="dirtyChange">
                  <p v-if="transfer?.sent && transfer.rate != null" class="note">
                    {{ tr('上传用时', 'Upload time') }} {{ transfer.seconds.toFixed(1) }} s · {{ tr('平均速度', 'Average speed') }} {{ size(Math.round(transfer.rate)) }}/s
                  </p>
                  <p v-if="current.preview" class="note">{{ tr('固定示例稿，不代表当前服务能力。', 'Fixed example. Does not represent this service’s capabilities.') }}
                    <a :href="license" target="_blank" rel="noopener">{{ tr('示例来源与许可', 'Example and license') }}</a>
                  </p>
                  <template v-if="current.id" #reuse="{ close }">
                    <reuse-file :job="current" @choose="close(); useWithNewFile($event)"></reuse-file>
                  </template>
                </component>
                <button v-else-if="loadFailed" class="btn" @click="loadReader">{{ tr('重试加载稿件', 'Reload reader') }}</button>
              </template>
            </template>
          </section>
          <section v-if="showQueue" class="panel batch-panel stack">
            <div class="spread">
              <h2>{{ tr('本页文件', 'Files on this page') }}</h2>
              <div v-if="batches.some(b => b.rows.some(j => j.status === 'completed'))" class="actions">
                <button class="btn quiet" @click="selectCompleted">{{ tr('选中成功项', 'Select completed') }}</button>
                <select class="field" v-model="exportFormat" :aria-label="hasReading ? tr('打包格式', 'Batch format') : tr('原稿格式', 'Original format')">
                  <option v-for="format in ['txt','srt','vtt','json']" :key="format" :value="format">{{ format.toUpperCase() }}</option>
                </select>
                <field-help field="batch-format" :label="tr('批量导出', 'Batch export')"
                  :text="tr('TXT、SRT、VTT 跟随各任务的阅读版本，不含本地校对。JSON 保留原始数据。', 'TXT, SRT and VTT follow the reading version of each task without local edits. JSON preserves the raw data.')"></field-help>
                <button id="batch-export" class="btn" :disabled="bundling || !selected.length" @click="downloadBatch">
                  {{ hasReading ? tr('打包所选', 'Export selected') : tr('打包原稿', 'Export originals') }} · {{ selected.length }}
                </button>
              </div>
            </div>
            <div v-for="batch in batches" :key="batch.rows[0].local" class="batch">
              <div v-if="batch.rows.some(j => j.status === 'waiting')" class="spread">
                <span class="note">{{ batch.reason === 'uncertain' ? tr('请先核对服务任务。', 'Check service tasks first.') :
                  batch.paused ? tr('后续上传已暂停。', 'Remaining uploads paused.') : tr('正在逐项提交。', 'Sending one file at a time.') }}</span>
                <button v-if="batch.paused" class="btn resume" :disabled="batch.running || !canUpload" @click="runBatch(batch)">
                  {{ tr('继续后续上传', 'Resume remaining uploads') }}</button>
                <button v-else class="btn pause" @click="batch.paused = true">{{ tr('暂停后续上传', 'Pause remaining uploads') }}</button>
              </div>
              <div class="batch-row" v-for="job in batch.rows" :key="job.local" :data-local="job.local">
                <input v-if="job.status === 'completed'" type="checkbox" v-model="job.selected" :aria-label="tr('导出 ', 'Export ') + job.name + ' #' + job.local">
                <button class="btn file-row" :aria-pressed="job === current" @click="openJob(job)">
                  <span>#{{ job.local }} · {{ job.name }}<small v-if="job.id">{{ job.id }}</small></span><span>{{ statusText(job) }}</span>
                </button>
                <button v-if="['draft','waiting'].includes(job.status)" class="btn quiet remove" @click="remove(job)">{{ tr('移除', 'Remove') }}</button>
                <button v-else-if="active(job)" class="btn quiet" :disabled="!canCancel || job.querying || job.cancelling" @click="cancel(job)">{{ tr('取消', 'Cancel') }}</button>
                <button v-else-if="job.status === 'failed' && job.issue?.status !== 401" class="btn retry" @click="retry(job)">{{ tr('重新设置', 'Set up retry') }}</button>
                <p v-if="job.issue && job !== current" class="note">{{ taskNote(job) }}</p>
              </div>
            </div>
            <p v-if="pending" class="note">{{ tr('未上传文件只保留在本页，刷新后需要重新选择。', 'Unsubmitted files must be selected again after reloading.') }}</p>
            <div v-if="batchReport" role="status" id="batch-report">
              <p v-if="batchReport.failed">{{ tr('打包失败，请减少所选文件或重试。', 'Packaging failed. Select fewer files or try again.') }}</p>
              <template v-else>
                <p>{{ tr('已打包', 'Packed') }} {{ batchReport.count }} · {{ tr('未导出', 'Skipped') }} {{ batchReport.skipped.length }}</p>
                <p v-for="[name, reason] in batchReport.skipped" :key="name">{{ name }} · {{ reason }}</p>
              </template>
            </div>
          </section>
        </div>
        <aside v-if="configuring" class="side-col">
          <form class="file-options" ref="options" tabindex="-1" @submit.prevent="send" @invalid.capture="$event.target.closest('details')?.setAttribute('open', '')">
            <div class="spread">
              <h2 class="panel-title"><a-icon name="sliders" size="18"></a-icon>{{ tr('转写设置', 'Settings') }}</h2>
              <button class="btn quiet" type="button" @click="settings.language = ''; applyPreset('general')">
                <a-icon name="refresh" size="14"></a-icon>{{ tr('重置', 'Reset') }}
              </button>
            </div>
            <div class="adv-field">
              <div class="field-title">
                <label for="purpose">{{ tr('用途', 'Purpose') }}</label>
                <param-help field="purpose" :label="tr('用途', 'Purpose')"></param-help>
              </div>
              <select id="purpose" :value="preset" @change="applyPreset($event.target.value)">
                <option v-for="[key, label] in purposes" :key="key" :value="key">{{ label }}</option>
              </select>
            </div>
            <p v-if="settings.tagOnly && !srv.tagging" class="notice" role="alert">{{ tr('声音事件不可用，请选择其他用途。', 'Sound events are unavailable. Choose another purpose.') }}</p>
            <div v-if="unavailable" class="notice">
              {{ tr('当前服务未提供说话人分离。', 'Speaker separation is unavailable.') }}
              <button type="button" class="btn quiet" @click="applyPreset('general')">{{ tr('改为普通转写', 'Use transcript') }}</button>
            </div>
            <p v-if="preset === 'subtitles' && !srv.align" class="note">{{ tr('当前可按句制作字幕。', 'Use sentence timing for subtitles.') }}</p>
            <language-picker v-if="!settings.tagOnly" v-model="settings.language" :placeholder="language"></language-picker>
            <p v-if="ready && service.caps && !service.caps.offline_api && !settings.tagOnly" class="notice">
              {{ tr('当前服务未提供文件转写。', 'File transcription is unavailable.') }}
              <a v-if="service.caps.stream?.enabled" href="/web-ui/stream">{{ tr('转到实时转写', 'Try live transcription') }}</a>
            </p>
            <div class="field-title" v-if="settings.tagOnly">
              <label><input type="checkbox" v-model="settings.tagScene"> {{ tr('包含场景时间线', 'Include scene timeline') }}</label>
              <param-help field="with_scene" :label="tr('场景时间线', 'Scene timeline')"></param-help>
            </div>
            <div v-if="!settings.tagOnly" class="segment-control">
              <div class="spread">
                <div class="field-title">
                  <label for="segment-length">{{ tr('分段时长（秒）', 'Segment length (s)') }}</label>
                  <param-help field="max_segment" :label="tr('分段时长', 'Segment length')"></param-help>
                </div>
                <input type="number" id="segment-length" name="max_segment" min="1" max="30" step="1"
                  :placeholder="srv.defaults.max_segment ?? tr('默认', 'Default')" :value="settings.adv.maxSegment"
                  @input="settings.adv.maxSegment = $event.target.value ? $event.target.valueAsNumber : null">
              </div>
              <input type="range" min="1" max="30" step="1" :aria-label="tr('调节分段时长', 'Set segment length')"
                :aria-valuetext="settings.adv.maxSegment == null ? tr('服务默认', 'Service default') : settings.adv.maxSegment + ' s'"
                :class="{ unset: settings.adv.maxSegment == null && srv.defaults.max_segment == null }"
                :value="settings.adv.maxSegment ?? srv.defaults.max_segment ?? 1" @input="settings.adv.maxSegment = $event.target.valueAsNumber"
                @click="settings.adv.maxSegment = $event.target.valueAsNumber">
              <div class="spread note"><span>1 s</span><button type="button" @click="settings.adv.maxSegment = null">
                {{ tr('服务默认', 'Service default') }}{{ srv.defaults.max_segment != null ? ' · ' + srv.defaults.max_segment + ' s' : '' }}
              </button><span>30 s</span></div>
            </div>
            <details id="enhancements" v-if="!settings.tagOnly && (srv.context || srv.hotwords || srv.itn)">
              <summary>{{ tr('转写增强（实验性）', 'Transcription enhancements (experimental)') }}</summary>
              <template v-if="srv.context">
                <label for="context">{{ tr('场景提示', 'Context') }}</label>
                <textarea class="field" id="context" name="context" rows="2" v-model="settings.context" autocomplete="off"
                  :placeholder="tr('例如，这是一段电力调度通话。', 'For example, a power dispatch call.')"></textarea>
              </template>
              <template v-if="srv.hotwords">
                <label for="hotwords">{{ tr('热词，每行一个', 'Hotwords, one per line') }} · {{ words.length }} / 64</label>
                <textarea class="field" id="hotwords" name="hotwords" rows="3" v-model="settings.hotwords" autocomplete="off" spellcheck="false"
                  aria-describedby="hotwords-hint"></textarea>
                <p id="hotwords-hint" class="note">{{ tr('只填容易听错的术语，如「差动保护」，避免把整句拆成热词。',
                  'Enter terms the model may mishear, such as “busbar”. Avoid splitting a whole sentence into hotwords.') }}</p>
              </template>
              <label v-if="srv.itn"><input name="with_itn" type="checkbox" v-model="settings.withItn" :disabled="!isChinese(settings.language)">
                {{ tr('逆文本规范化（ITN）', 'Chinese ITN') }}</label>
              <p class="note" v-if="srv.itn && !isChinese(settings.language)">{{ tr('选定中文后可生成阅读稿。', 'Select Chinese to enable ITN.') }}</p>
            </details>
            <p v-if="promptError" class="notice" role="alert">{{ promptError }}</p>
            <details id="advanced" v-if="!settings.tagOnly || (settings.tagScene && service.caps?.scene_presets?.length)">
              <summary>{{ tr('高级设置', 'Advanced settings') }}</summary>
              <template v-if="!settings.tagOnly">
                <div v-for="[key, label, , canDisable] in toggles" :key="key" class="adv-field">
                  <div class="field-title">
                    <label :for="key">{{ label }}</label>
                    <param-help :field="({ withWords: 'with_words', withPunc: 'with_punc' })[key] || key" :label="label"></param-help>
                  </div>
                  <select v-model="settings.adv[key]" :name="key" :id="key">
                    <option :value="null">{{ tr('服务默认', 'Default') }}</option>
                    <option :value="true">{{ tr('开启', 'On') }}</option>
                    <option v-if="canDisable" :value="false">{{ tr('关闭', 'Off') }}</option>
                  </select>
                </div>
                <p v-if="!service.caps" class="note">{{ tr('连接后可按服务能力设置词时间、说话人分离和标点。', 'Connect to see available timestamps, speaker and punctuation settings.') }}</p>
                <p v-else-if="!srv.canStrip" class="note">{{ srv.nativePunc === true ? tr('保留原生标点', 'Native punctuation stays') :
                  srv.nativePunc == null ? tr('原生标点未确认', 'Native punctuation unknown') : tr('未提供标点恢复', 'No punctuation restoration') }}</p>
                <div class="field-title" v-if="current && identifyAllowed">
                  <label><input type="checkbox" id="identify-speakers" v-model="settings.identifySpeakers">
                    {{ tr('匹配声纹库，可能自动登记', 'Match voiceprints. May auto-enroll.') }}</label>
                  <param-help field="identify_speakers" :label="tr('匹配声纹库', 'Voiceprint lookup')"></param-help>
                </div>
                <template v-if="settings.identifySpeakers">
                  <p class="note">{{ service.policy?.speaker_auto_enroll === true ?
                    tr('服务开启了自动登记。', 'Automatic enrollment is on.') : service.policy?.speaker_auto_enroll === false ?
                    tr('服务已关闭自动登记。', 'Automatic enrollment is off.') :
                    tr('策略未知，匹配可能生成持久声纹记录。', 'Policy unknown. Matching may create persistent voiceprints.') }}</p>
                  <div class="field-title">
                    <label><input type="checkbox" id="speaker-id" v-model="settings.returnSpeakerId"> {{ tr('返回声纹 ID', 'Return voiceprint IDs') }}</label>
                    <param-help field="return_speaker_id" :label="tr('返回声纹 ID', 'Return voiceprint IDs')"></param-help>
                  </div>
                  <div class="adv-field" v-for="[key, name, label] in [
                    ['idThreshold', 'speaker_id_threshold', tr('识别阈值', 'ID threshold')],
                    ['idMargin', 'speaker_id_margin', tr('区分余量', 'ID margin')]
                  ]" :key="key">
                    <div class="field-title">
                      <label :for="name">{{ label }} (0–1)</label>
                      <param-help :field="name" :label="label"></param-help>
                    </div>
                    <input type="number" min="0" max="1" step="any" :name="name" :id="name" :placeholder="srv.defaults[name]"
                      :value="settings.adv[key]" @input="settings.adv[key] = $event.target.value ? $event.target.valueAsNumber : null">
                  </div>
                </template>
              </template>
              <div v-if="(settings.tagOnly ? settings.tagScene : srv.scene) && service.caps?.scene_presets?.length" class="adv-field">
                <div class="field-title">
                  <label for="scene-preset">{{ tr('场景分类预设', 'Scene preset') }}</label>
                  <param-help field="scene_preset" :label="tr('场景分类预设', 'Scene preset')"></param-help>
                </div>
                <select v-model="settings.scenePreset" id="scene-preset">
                  <option value="">{{ tr('服务默认', 'Default') }}</option>
                  <option v-for="preset in service.caps.scene_presets" :key="preset">{{ preset }}</option>
                </select>
              </div>
            </details>
            <p v-if="differences.length" class="note">{{ tr('本次指定', 'Overrides') }} · {{ differences.join(' · ') }}</p>
            <p v-if="!current" class="note">{{ tr('选择文件后可先试听，点击开始才会上传。', 'Preview files locally. Upload starts only when you submit.') }}</p>
            <p v-else-if="settings.tagOnly" class="note">{{ tr('发送至本服务，仅标注声音事件，不生成转写任务。', 'Sent to this service for sound events only. No transcript or task.') }}</p>
            <p v-else class="note">{{ tr('提交后音频将发送给本服务，可能转交上游识别并在服务任务中留存结果。', 'This service may forward audio upstream and retain the task result.') }}</p>
            <details v-if="service.caps?.task_history?.policy" @toggle="$event.target.open && loadPolicy()">
              <summary>{{ tr('上传与留存策略', 'Upload and retention') }}</summary>
              <p class="note">{{ policyText }}</p>
              <p v-if="service.policy?.max_upload_bytes != null" class="note">
                {{ tr('上传上限', 'Upload limit') }} · {{ fmtBytes(service.policy.max_upload_bytes) }}</p>
              <button v-if="service.policyFailed" type="button" class="btn" @click="loadPolicy">{{ tr('重试读取', 'Retry') }}</button>
            </details>
            <p v-if="draftCount > 1" class="note">{{ tr('本批 ' + draftCount + ' 个文件共用以上设置，逐个上传。', 'These settings apply to all ' + draftCount + ' files. Uploads are sequential.') }}</p>
            <div class="submit-bar">
              <div v-if="!service.checking && (!ready || !service.caps)" class="spread reconnect" role="status">
                <span>{{ tr('服务未连接', 'Service offline') }}</span>
                <button class="btn quiet" type="button" @click="refreshService"><a-icon name="refresh" size="14"></a-icon>{{ tr('重新检查', 'Check again') }}</button>
              </div>
              <button class="btn primary" id="submit-file" :disabled="!canSubmit">{{ settings.tagOnly ? tr('开始标注', 'Tag audio') : tr('开始转写', 'Transcribe') }}{{ draftCount > 1 ? ' · ' + draftCount : '' }} <a-icon name="arrow"></a-icon></button>
            </div>
          </form>
        </aside>
      </div>
      <div v-if="!history.open && recent.length && (recent.length > 1 || recent[0] !== current)" class="recent">
        <strong>{{ tr('本标签页', 'This tab') }}</strong>
        <button v-for="job in recent" :key="job.local" class="btn" :aria-pressed="job === current" @click="openJob(job)">
          {{ job.name || job.id }} · {{ statusText(job) }}</button>
      </div>
    </main>`,
})
