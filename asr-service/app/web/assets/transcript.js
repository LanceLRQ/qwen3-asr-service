// 重试入口时也更换依赖的 URL，绕开浏览器缓存的模块加载失败。
const retry = new URL(import.meta.url).search
const [{ documentFor, timed, alignEvents }, { useReaderWindow }] = await Promise.all([
  import('./manuscript.js' + retry), import('./reader-window.js' + retry),
])

const { computed, ref, reactive, watch, nextTick, onBeforeUnmount } = Vue
const { tr, locale, fmtMs, fmtBytes, spkIdx } = window.AsrCommon

function sceneLabel(label) {
  return ({
    silence: tr('静音', 'Silence'), speech: tr('语音', 'Speech'), singing: tr('歌唱', 'Singing'),
    music: tr('音乐', 'Music'), other: tr('其他', 'Other'),
  })[label] || label
}
function sceneDetails(scores) {
  return Object.entries(scores || {}).map(([label, n]) => sceneLabel(label) + ' ' + Math.round(n * 100) + '%').join(' · ')
}

export default {
  props: { job: { type: Object, required: true }, src: { type: String, default: '' } },
  emits: ['associate', 'dirty', 'saved'],
  setup(props, { emit }) {
    const doc = documentFor(props.job)
    const rows = computed(() => doc.read(true))
    const timedRows = doc.rows.filter(timed).sort((a, b) => a.start - b.start)
    const { slots, positions } = alignEvents(doc.rows, timedRows, doc.events)
    const { viewport, windowed, top, reveal, measure } = useReaderWindow(slots)
    const limits = reactive(new Map())
    const visible = computed(() => windowed.value.rows.map(({ index, events }, i) => {
      const limit = limits.get(index) || 3
      return {
        slot: windowed.value.start + i, row: rows.value[index], events: events.slice(0, limit),
        remaining: Math.max(0, events.length - limit), expanded: limit > 3,
      }
    }))
    const paired = doc.rows.length > 0 && doc.events.length > 0
    const view = ref(props.job.purpose === 'subtitles' ? 'subtitles' : 'segments')
    const modes = computed(() => [
      ['segments', tr('分段稿', 'Segments')], ['text', tr('全文', 'Text')], ['subtitles', tr('字幕', 'Subtitles')],
    ])
    function moveTab(event) {
      const tabs = event.currentTarget.children
      const index = Array.from(tabs).indexOf(event.target)
      const target = {
        ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length,
        Home: 0, End: tabs.length - 1,
      }[event.key]
      if (target == null) return
      event.preventDefault()
      tabs[target].click()
      tabs[target].focus()
    }
    const media = window.matchMedia('(min-width: 801px)')
    const desktop = ref(media.matches)
    const activePanel = ref('info')
    const hasExamples = !props.job.preview && (doc.source === 'live' || props.job.status === 'completed')
    const panels = computed(() => [
      ['info', tr('识别详情', 'Details')],
      ...(hasExamples ? [['examples', tr('接入示例', 'API examples')]] : []),
      ['raw', tr('原始 JSON', 'Raw JSON')],
    ])
    const rawOpen = ref(false)
    function changeLayout() {
      desktop.value = media.matches
      rawOpen.value = false
    }
    media.addEventListener('change', changeLayout)
    onBeforeUnmount(() => media.removeEventListener('change', changeLayout))
    const rawText = computed(() => rawOpen.value ? JSON.stringify(doc.raw, null, 2) : '')
    const changed = computed(() => !!(doc.edits.size || doc.aliases.size))
    const dirty = computed(() => changed.value && doc.state.version !== doc.state.saved)
    watch(dirty, value => emit('dirty', props.job, value), { immediate: true })
    const selected = ref(0)
    const following = ref(true)
    const playing = ref(-1)
    const player = ref(null)
    const playbackError = ref(false)
    const speed = ref(1)
    const time = ref(0)
    const query = ref('')
    const matches = computed(() => {
      const q = query.value.trim().toLocaleLowerCase()
      return q ? rows.value.filter(row => (row.label + ' ' + row.text).toLocaleLowerCase().includes(q)) : []
    })
    const foundIndices = computed(() => new Set(matches.value.map(row => row.index)))
    const hover = ref(null)
    const hasTime = doc.rows.some(timed)
    const paused = ref(true)
    const muted = ref(false)
    const volume = ref(1)
    function clock(ms) {
      const seconds = Math.floor(ms / 1000)
      const pad = n => String(n).padStart(2, '0')
      return (seconds >= 3600 ? Math.floor(seconds / 3600) + ':' : '') +
        pad(Math.floor(seconds / 60) % 60) + ':' + pad(seconds % 60)
    }
    function stamp(ms) {
      const ticks = Math.round(ms / 10)
      if (ticks < 360000) return fmtMs(ms)
      return clock(ticks * 10) + '.' + String(ticks % 100).padStart(2, '0')
    }
    const speakers = new Map()
    for (const row of doc.rows) {
      if (!row.speaker || row.failed) continue
      if (!speakers.has(row.speaker)) speakers.set(row.speaker, [])
      speakers.get(row.speaker).push(row.index)
    }
    const speakerLimit = ref(8)
    const voices = Array.from(speakers, ([speaker, indices]) => ({ speaker, indices }))
    function jump(indices) {
      select(indices.find(i => i > selected.value) ?? indices[0], true)
    }
    // 当前句直接按原文定位。补齐标点和空格，词串与原文对不上时保留独立的逐词回听。
    const wordRuns = computed(() => {
      const row = rows.value[selected.value]
      if (!row?.words.length || !props.src || row.failed || view.value === 'text') return null
      const parts = []
      let cursor = 0
      for (const word of row.words) {
        const start = row.text.indexOf(word.text, cursor)
        if (start < 0) return null
        if (start > cursor) parts.push({ text: row.text.slice(cursor, start) })
        parts.push(word)
        cursor = start + word.text.length
      }
      if (cursor < row.text.length) parts.push({ text: row.text.slice(cursor) })
      return parts
    })
    // 一人一轨，按真实发言间隔绘制。超出五人汇入第六轨，节点数不随句数增长。
    const playbackMs = ref(0)
    const paths = new Map()
    for (const row of timedRows) {
      let key = row.failed ? null : row.speaker || ''
      if (!paths.has(key) && paths.size >= 5) key = '…'
      if (!paths.has(key)) paths.set(key, [])
      paths.get(key).push('M' + row.start + ' 0H' + row.end + 'V1H' + row.start + 'Z')
    }
    const tracks = Array.from(paths, ([key, pieces]) => ({
      key, path: pieces.join(''), color: key == null ? 'danger' : speakers.has(key) ? 'spk-' + spkIdx(key) : 'neutral',
    }))
    function scrub(ms) {
      player.value.currentTime = Math.max(0, Math.min(ms, playbackMs.value)) / 1000
      following.value = true
      updateTime()
    }
    function seek(ms) {
      const audio = player.value
      if (!audio || !Number.isFinite(ms) || ms < 0) return
      playbackError.value = false
      audio.currentTime = ms / 1000
      audio.play().catch(error => {
        if (audio === player.value && error.name !== 'AbortError') playbackError.value = true
      })
    }
    function select(index, focus = false, play = true) {
      const row = rows.value[index]
      if (!row) return
      selected.value = index
      reveal(positions[index], focus, play || focus)
      if (play && timed(row)) seek(row.start)
    }
    function search(back = false) {
      const found = matches.value
      if (!found.length) return
      const target = back ? found.findLast(row => row.index < selected.value) || found.at(-1)
        : found.find(row => row.index > selected.value) || found[0]
      select(target.index)
    }
    function updateTime() {
      const ms = time.value = player.value.currentTime * 1000
      let lo = 0, hi = timedRows.length
      while (lo < hi) {
        const mid = (lo + hi) >>> 1
        if (timedRows[mid].start <= ms) lo = mid + 1
        else hi = mid
      }
      const row = timedRows[lo - 1]
      const index = row && ms < row.end ? row.index : -1
      if (playing.value === index) return
      playing.value = index
      if (following.value && index >= 0) select(index, false, false)
    }
    function follow() {
      following.value = true
      select(playing.value >= 0 ? playing.value : selected.value, false, false)
    }
    function manualScroll() {
      if (props.src) following.value = false
    }
    // 模式切换会同时改变整个可见窗口的行高，按渲染后的实际位置重新定位。
    watch(view, () => nextTick(() => reveal(positions[selected.value], false, true)))
    watch(() => props.src, () => {
      playbackError.value = false
      paused.value = true
      speed.value = 1
      playing.value = -1
      time.value = playbackMs.value = 0
    })

    const audioPicker = ref(null)
    const linkDialog = ref(null)
    const candidate = ref(null)
    const duration = ref(null)
    const durationUnknown = ref(false)
    function discardCandidate() {
      if (candidate.value) URL.revokeObjectURL(candidate.value.url)
      candidate.value = null
    }
    function propose(file) {
      if (!file) return
      discardCandidate()
      candidate.value = { file, url: URL.createObjectURL(file) }
      duration.value = null
      durationUnknown.value = false
      audioPicker.value.value = ''
      linkDialog.value.showModal()
    }
    function link() {
      emit('associate', candidate.value.file)
      linkDialog.value.close()
    }
    // 历史响应通常不带总时长，合法片段的结束时间只能作为录音时长的下界。
    const minimumDuration = [...timedRows, ...doc.events.filter(timed)].reduce((end, row) => Math.max(end, row.end), 0)
    const mismatch = computed(() => Number.isFinite(duration.value) && (Number.isFinite(doc.duration)
      ? Math.abs(duration.value - doc.duration) > 0.5
      : duration.value * 1000 + 50 < minimumDuration))
    window.addEventListener('pagehide', discardCandidate)
    onBeforeUnmount(() => {
      window.removeEventListener('pagehide', discardCandidate)
      discardCandidate()
    })

    const editor = ref(null)
    const edit = reactive({ kind: '', key: null, value: '' })
    const variant = ref('edited')
    function openEditor(row, kind) {
      if (row.failed || (kind === 'alias' && !row.speaker)) return
      player.value?.pause()
      Object.assign(edit, {
        kind, key: kind === 'alias' ? row.speaker : row.index,
        value: kind === 'alias' ? row.label : row.text,
      })
      nextTick(() => editor.value.showModal())
    }
    function saveEdit() {
      if (!edit.value.trim()) return
      doc.change(edit.kind, edit.key, edit.value.trim())
      variant.value = 'edited'
      editor.value.close()
    }
    function reset() {
      if (window.confirm(tr('放弃这份稿子的所有修改？', 'Discard all changes to this transcript?'))) doc.reset()
    }
    const notices = computed(() => {
      const missing = new Set(doc.warnings)
      const msgs = []
      const { words, total, speakers } = doc.coverage
      if (missing.has('asr') && !doc.gaps.length) msgs.push(tr('部分语音未能转写，请对照录音。', 'Transcription is incomplete. Check the audio.'))
      if (missing.has('with_words') || words > 0 && words < total || total && !words && props.job.options?.with_words) {
        msgs.push(doc.source === 'live' && !props.src
          ? tr('部分片段缺少词级时间戳。', 'Some segments have no word timestamps.')
          : tr('部分词时间不可用，对应片段按句回听。', 'Some word timings are missing. Use segment playback.'))
      }
      if (doc.hasSpeakers && speakers < total) {
        msgs.push(tr('有些片段无法区分说话人，已标出。', 'Some speakers could not be distinguished.'))
      } else if (missing.has('diarize')) {
        msgs.push(tr('说话人分离未完整完成，请核对是否有遗漏的发言。', 'Diarization was incomplete. Check for missing speech.'))
      }
      if (missing.has('with_punc')) msgs.push(tr('标点恢复未完全生效，原生标点保留。', 'Punctuation settings were not fully applied. Native punctuation stays.'))
      if ([...missing].some(key => !['asr', 'with_words', 'diarize', 'with_punc'].includes(key))) {
        msgs.push(tr('部分附加设置未生效，请查看识别详情。', 'Some options were not applied. See details.'))
      }
      return msgs
    })
    const issues = ref([])
    const gapPage = ref(0)
    const issuePage = ref(0)
    const info = ref('')
    const copying = ref('')
    const exporting = ref(false)
    let attempts = 0
    async function deliver(format) {
      if (exporting.value) return
      exporting.value = true
      copying.value = info.value = ''
      issues.value = []
      issuePage.value = 0
      const edited = format !== 'json' && changed.value && variant.value === 'edited'
      const version = doc.state.version
      const snapshot = { rows: doc.read(edited), raw: doc.raw, events: doc.events, partial: doc.partial, lang: locale.value }
      try {
        const { renderExport, downloadFile, exportName } = await (attempts ?
          import('./export.js?retry=' + attempts) : import('./export.js'))
        const text = renderExport(format === 'copy' ? 'txt' : format, snapshot)
        if (format === 'copy') {
          if (!navigator.clipboard) copying.value = text
          else await navigator.clipboard.writeText(text).catch(() => { copying.value = text })
          if (!copying.value) info.value = tr('已复制', 'Copied')
        } else {
          downloadFile(exportName(props.job.name, props.job.id, edited, format), text, format)
          if (edited) doc.state.saved = version
          if (format !== 'json') emit('saved', props.job)
        }
      } catch (error) {
        if (error.issues) issues.value = error.issues
        else {
          attempts++
          info.value = tr('导出失败，请重试。稿件仍保留在页面中。', 'Export failed. Retry here. Your transcript is intact.')
        }
      } finally {
        exporting.value = false
      }
    }
    watch(() => doc.state.version, () => { issues.value = []; info.value = copying.value = '' })
    return { tr, fmtBytes, timed, clock, stamp, hover, paused, volume, muted, wordRuns, voices, speakerLimit, jump, foundIndices, sceneLabel, sceneDetails, spkIdx, doc, rows, view, modes, moveTab, rawOpen, rawText,
      desktop, activePanel, panels, paired, visible, limits, changed, dirty, viewport, windowed, top, measure, selected, following, playing, player, hasTime, time,
      playbackMs, tracks, scrub, speed, playbackError, query, matches, select, search, seek, updateTime, follow, manualScroll,
      audioPicker, linkDialog, candidate, duration, durationUnknown, minimumDuration, mismatch, discardCandidate, propose, link,
      editor, edit, openEditor, saveEdit, reset, notices, variant, issues, gapPage, issuePage, info, exporting, copying, deliver }
  },
  template: `
    <div class="reader stack">
      <div v-if="changed" class="spread reader-top">
        <div class="actions">
          <span v-if="dirty" class="note">{{ tr('本页草稿，离开前请下载', 'Local draft. Download before leaving.') }}</span>
        </div>
        <div class="actions">
          <button v-if="doc.state.canUndo" id="undo" class="btn" @click="doc.undo">{{ tr('撤销', 'Undo') }}</button>
          <button v-if="changed" class="btn quiet" @click="reset">{{ tr('还原原稿', 'Reset') }}</button>
        </div>
      </div>
      <div v-if="src || doc.source !== 'live'" class="audio-tools">
        <audio v-if="src" :key="src" :src="src" ref="player" preload="metadata" :volume="volume" :muted="muted"
          @loadedmetadata="playbackMs = Number.isFinite($event.target.duration) ? $event.target.duration * 1000 : 0"
          @play="paused = false" @pause="paused = true" @ended="paused = true"
          @timeupdate="updateTime" @seeked="updateTime" @error="playbackError = true"></audio>
        <div v-if="src" class="transport">
          <button class="iconbtn listen" :aria-label="paused ? tr('播放音频', 'Play audio') : tr('暂停音频', 'Pause audio')"
            @click="paused ? seek(player.ended ? 0 : time) : player.pause()"><a-icon :name="paused ? 'play' : 'pause'" size="20"></a-icon></button>
          <div class="play-time"><strong :title="stamp(time)">{{ clock(time) }}</strong><span>{{ playbackMs ? clock(playbackMs) : '—' }}</span></div>
          <div class="segment-map" v-if="playbackMs">
            <div class="ruler" aria-hidden="true">
              <span v-for="n in 9" :key="n">{{ clock(playbackMs * (n - 1) / 8) }}</span>
            </div>
            <div class="segment-rail" :class="{ empty: !tracks.length }" :style="{ '--position': Math.min(100, time / playbackMs * 100) + '%' }">
              <svg v-for="track in tracks" :key="track.key" aria-hidden="true" :viewBox="'0 0 ' + playbackMs + ' 1'" preserveAspectRatio="none">
                <path :class="track.color" :d="track.path" fill="currentColor"></path>
              </svg>
              <span v-if="hover != null" class="seek-hint" :style="{ left: hover * 100 + '%' }" aria-hidden="true">{{ stamp(hover * playbackMs) }}</span>
              <input type="range" min="0" :max="playbackMs" step="10" :value="time"
                @pointermove="hover = Math.max(0, Math.min(1, $event.offsetX / $event.target.clientWidth))" @pointerleave="hover = null" :aria-label="tr('分段时间轴', 'Segment timeline')"
                :aria-valuetext="stamp(time)" @input="scrub($event.target.valueAsNumber)"
                @keydown.left.prevent="scrub(time - 5000)" @keydown.right.prevent="scrub(time + 5000)">
            </div>
          </div>
          <div class="audio-controls actions">
            <button class="iconbtn" :aria-label="muted ? tr('取消静音', 'Unmute') : tr('静音播放', 'Mute')"
              :aria-pressed="muted" @click="muted = !muted"><a-icon :name="muted || !volume ? 'mute' : 'volume'" size="18"></a-icon></button>
            <input class="volume" :aria-label="tr('音量', 'Volume')" type="range" min="0" max="1" step=".05" v-model.number="volume" @input="muted = false">
            <label class="play-rate">
              <select :aria-label="tr('倍速', 'Speed')" v-model="speed" class="field" @change="player.playbackRate = Number($event.target.value)">
                <option v-for="rate in [0.5, 0.75, 1, 1.25, 1.5, 2]" :key="rate" :value="rate">{{ rate }}×</option>
              </select>
            </label>
            <field-help field="speed" :label="tr('回听倍速', 'Playback speed')"
              :text="tr('0.5× 到 2×，默认 1×。只改变回听速度，稿件时间和字幕导出不变。开启跟随播放可自动定位到当前句。', '0.5× to 2×, default 1×. Speed affects playback only. Transcript and subtitle times stay unchanged. Enable following to track the current line.')"></field-help>
            <template v-if="hasTime">
              <button class="btn follow" :aria-pressed="following" @click="following ? manualScroll() : follow()">
                {{ following ? tr('跟随播放', 'Following') : tr('回到当前句', 'Follow playback') }}</button>
            </template>
          </div>
        </div>
        <div v-else class="actions">
          <button class="btn" @click="audioPicker.click()">{{ tr('关联原音频', 'Link original audio') }}</button>
          <span class="note">{{ tr('当前无音频，仍可阅读和导出。', 'No playback file. Reading and export are available.') }}</span>
        </div>
        <p v-if="playbackError" class="note" role="alert">{{ tr('浏览器未能播放，请检查文件或换一种格式。', 'Playback failed. Check the file or try another format.') }}</p>
      </div>
      <p v-else class="note">{{ tr('本场未保存录音，无法回听。', 'This session has no saved audio to play back.') }}</p>

      <div class="review-body">
        <div class="reading-pane" ref="reading" tabindex="-1">
          <div v-if="rows.length || doc.events.length" class="reader-nav spread">
            <template v-if="rows.length">
              <div class="actions" role="tablist" :aria-label="tr('阅读方式', 'Reading mode')" @keydown="moveTab">
                <button class="btn" v-for="[id, title] in modes" :key="id" :id="'mode-' + id" role="tab"
                  :aria-selected="id === view" :tabindex="id === view ? 0 : -1" aria-controls="reader-text" @click="view = id">{{ title }}</button>
              </div>
              <div class="actions sentence-nav">
                <button class="iconbtn" :disabled="selected === 0" :aria-label="tr('上一句', 'Previous segment')" @click="select(selected - 1, true)">
                  <a-icon name="back"></a-icon></button>
                <span class="note">{{ selected + 1 }} / {{ rows.length }}</span>
                <button class="iconbtn" :disabled="selected + 1 === rows.length" :aria-label="tr('下一句', 'Next segment')" @click="select(selected + 1, true)">
                  <a-icon name="arrow"></a-icon></button>
              </div>
              <div class="reader-search actions">
                <a-icon name="search"></a-icon>
                <input class="field" type="search" v-model="query" :placeholder="tr('查找文字或说话人', 'Find text or speaker')"
                  :aria-label="tr('查找', 'Search')" @keydown.enter.prevent="search($event.shiftKey)">
                <template v-if="query">
                  <span class="note" role="status">{{ matches.length }} {{ tr('处', 'matches') }}</span>
                  <button class="iconbtn" :disabled="!matches.length" :aria-label="tr('上一个', 'Previous')" @click="search(true)"><a-icon name="back"></a-icon></button>
                  <button class="iconbtn" :disabled="!matches.length" :aria-label="tr('下一个', 'Next')" @click="search()"><a-icon name="arrow"></a-icon></button>
                </template>
              </div>
            </template>
            <h3 v-else class="events-title">{{ tr('事件和场景', 'Events and scenes') }} · {{ doc.events.length }}</h3>
            <button class="btn quiet details-link" @click="$refs.inspector.scrollIntoView({ block: 'start' }); $refs.inspector.focus({ preventScroll: true })">
              {{ tr('详情与导出', 'Details & export') }}<a-icon name="chev"></a-icon></button>
          </div>
          <div v-if="paired" class="reader-columns" aria-hidden="true">
            <span>{{ view === 'text' ? tr('全文', 'Text') : tr('时间', 'Time') }}</span>
            <span v-if="view !== 'text'">{{ view === 'subtitles' ? tr('字幕', 'Subtitles') : tr('转写内容', 'Transcript') }}</span>
            <span>{{ tr('事件和场景', 'Events and scenes') }} · {{ doc.events.length }}</span>
          </div>
          <div v-if="rows.length || doc.events.length" ref="viewport" class="timeline" :class="['mode-' + view, { paired }]"
            id="reader-text" :role="rows.length ? 'tabpanel' : 'region'" :aria-labelledby="rows.length ? 'mode-' + view : null"
            :aria-label="rows.length ? null : tr('事件和场景', 'Events and scenes')" tabindex="0"
            @scroll="top = $event.target.scrollTop" @wheel.passive="manualScroll" @touchmove.passive="manualScroll"
            @pointerdown.self="manualScroll" @keydown.page-up="manualScroll" @keydown.page-down="manualScroll">
            <div :style="windowed.style">
              <div v-for="{ slot, row, events, remaining, expanded } in visible" :key="slot" :ref="el => measure(el, slot)" :data-slot="slot"
                class="reader-row" :class="{ current: row?.index === selected, 'event-only': !row }">
                <article v-if="row" :data-index="row.index" :aria-current="selected === row.index ? 'true' : null" class="line"
                  :class="{ playing: playing === row.index, gap: row.failed, found: query && foundIndices.has(row.index) }">
                  <div v-if="view !== 'text' || row.failed" class="line-clock">
                    <span v-if="view === 'subtitles'" class="subtitle-index">#{{ row.index + 1 }}</span>{{ stamp(row.start) }}
                    <span v-if="view === 'subtitles' || row.failed"> → {{ stamp(row.end) }}</span>
                  </div>
                  <div class="line-body">
                    <div v-if="row.label || (!paired && row.scene && row.scene !== 'speech') || row.changed || row.warnings.length" class="line-meta actions">
                      <button v-if="row.speaker && !row.failed" class="rename" :class="'spk-' + spkIdx(row.speaker)"
                        :title="tr('本稿改名', 'Rename here')" :aria-label="tr('本稿改名', 'Rename here') + ' ' + row.label"
                        @click="openEditor(row, 'alias')">{{ row.label }}</button>
                      <span v-else-if="row.label" class="note">{{ row.label }}</span>
                      <span v-if="!paired && row.scene && row.scene !== 'speech'" class="note" :title="sceneDetails(row.scores)">{{ sceneLabel(row.scene) }}</span>
                      <span v-if="row.changed" class="note">{{ tr('已校对 · 按句定位', 'Edited · segment timing') }}</span>
                      <span v-if="row.warnings.length" class="note">{{ tr('本句有附加结果缺失', 'Missing auxiliary data') }}</span>
                    </div>
                    <div class="line-text" tabindex="0" :role="selected === row.index && wordRuns ? 'group' : 'button'"
                      :title="sceneDetails(row.scores) || sceneLabel(row.scene)" @click="select(row.index)"
                      @keydown.enter.self.prevent="select(row.index)" @keydown.space.self.prevent="select(row.index)" @dblclick="openEditor(row, 'text')"
                      @keydown.f2.prevent="openEditor(row, 'text')" @keydown.up.prevent="select(row.index - 1, true)"
                      @keydown.down.prevent="select(row.index + 1, true)">
                      <template v-if="selected === row.index && wordRuns">
                        <template v-for="(part, i) in wordRuns" :key="i">
                          <button v-if="part.start != null" class="word-btn" @click.stop="seek(part.start)" :title="stamp(part.start)"
                            :class="{ spoken: playing === row.index && part.start <= time && part.end > time }">{{ part.text }}</button>
                          <template v-else>{{ part.text }}</template>
                        </template>
                      </template>
                      <template v-else>{{ row.text }}</template>
                    </div>
                    <div v-if="selected === row.index && !wordRuns && row.words.length && view !== 'text' && src && !row.failed" class="word-list">
                      <button class="word-btn" v-for="(word, i) in row.words" :key="i" @click="seek(word.start)"
                        :class="{ spoken: playing === row.index && word.start <= time && word.end > time }" :title="stamp(word.start)">
                        {{ word.text }}</button>
                    </div>
                  </div>
                  <button v-if="!row.failed" class="iconbtn edit-line" :aria-label="tr('编辑第 ', 'Edit segment ') + (row.index + 1)"
                    :title="tr('编辑句子', 'Edit sentence') + ' (F2)'" @click="openEditor(row, 'text')"><a-icon name="edit"></a-icon></button>
                </article>
                <div v-else-if="paired" class="event-gap">
                  <span>{{ events[0].start == null ? '—' : stamp(events[0].start) }}</span>
                  <span>{{ tr('无对应字幕', 'No transcript') }}</span>
                </div>
                <div v-if="events.length || (paired && row?.scene && row.scene !== 'speech')" class="events-cell"
                  :aria-label="tr('事件和场景', 'Events and scenes')" role="group">
                  <span v-if="paired && row?.scene && row.scene !== 'speech'" class="scene-badge" :title="sceneDetails(row.scores)">{{ sceneLabel(row.scene) }}</span>
                  <button v-for="(event, i) in events" :key="i" class="event-row"
                    :disabled="!src || event.start == null || event.start < 0" @click="seek(event.start)">
                    <span class="event-label">{{ sceneLabel(event.label) }}</span>
                    <span v-if="event.confidence != null" class="event-conf">{{ Math.round(event.confidence * 100) }}%</span>
                    <span class="event-span">{{ event.start == null ? '—' : stamp(event.start) }}<template v-if="event.end != null"> – {{ stamp(event.end) }}</template></span>
                    <span v-if="event.scores" class="event-scores">{{ sceneDetails(event.scores) }}</span>
                  </button>
                  <button v-if="remaining || expanded" class="more-events" @click="limits.set(row.index, remaining ? events.length + 20 : 3)">
                    {{ remaining ? tr('显示更多', 'Show more') + ' · ' + remaining : tr('收起', 'Collapse') }}
                  </button>
                </div>
              </div>
            </div>
          </div>
          <p v-else class="note" role="status">
            {{ doc.source === 'events' ? tr('未检测到声音事件。', 'No sound events detected.') :
              doc.partial ? tr('没有收到可交付的片段。', 'No final segments received.') :
              tr('没有检测到可转写的语音。可试听或更换文件。', 'No speech detected. Listen or choose another file.') }}</p>
        </div>
        <aside class="inspector" ref="inspector" tabindex="-1" :aria-label="tr('稿件详情', 'Transcript details')">
          <div class="spread">
            <h2>{{ tr('稿件详情', 'Transcript details') }}</h2>
            <button v-if="rows.length || doc.events.length" class="btn quiet details-link" @click="$refs.reading.scrollIntoView({ block: 'start' }); $refs.reading.focus({ preventScroll: true })">
              <a-icon name="back"></a-icon>{{ rows.length ? tr('返回正文', 'Back to text') : tr('返回事件', 'Back to events') }}</button>
          </div>
          <div class="summary-meta">
            <span v-if="rows.length">{{ rows.length }} {{ tr('段', 'segments') }}</span>
            <span v-if="doc.language">{{ doc.language }}</span>
            <span v-if="job.file">{{ fmtBytes(job.file.size) }}</span>
          </div>
          <div v-if="doc.partial || notices.length || doc.gaps.length" role="status" class="notice">
            <p v-if="doc.partial">{{ tr('只包含已收到的部分结果。', 'Only partial results are available.') }}</p>
            <p v-for="notice in notices" :key="notice">{{ notice }}</p>
            <div class="actions" v-if="doc.gaps.length">
              <span>{{ tr('未识别片段', 'Missing speech') }}</span>
              <span>{{ doc.gaps.length }}</span>
              <button v-if="gapPage" class="btn" @click="gapPage--">{{ tr('上一页', 'Previous') }}</button>
              <button class="btn" v-for="gap in doc.gaps.slice(gapPage * 8, gapPage * 8 + 8)" :key="gap.index" @click="select(gap.index, true)">
                #{{ gap.index + 1 }} · {{ stamp(gap.start) }}</button>
              <button v-if="(gapPage + 1) * 8 < doc.gaps.length" class="btn" @click="gapPage++">{{ tr('下一页', 'Next') }}</button>
            </div>
          </div>
          <div class="reader-tools" :key="desktop">
            <div v-if="desktop" class="inspector-tabs" role="tablist" :aria-label="tr('稿件工具', 'Transcript tools')" @keydown="moveTab">
              <button v-for="[id, label] in panels" :key="id" role="tab" :id="'tab-' + id" :aria-controls="'panel-' + id"
                :aria-selected="activePanel === id" :tabindex="activePanel === id ? 0 : -1" @click="activePanel = id">{{ label }}</button>
            </div>
            <div v-for="[id] in panels" :key="id" :id="'panel-' + id" :hidden="desktop && activePanel !== id"
              :role="desktop ? 'tabpanel' : null" :aria-labelledby="desktop ? 'tab-' + id : null">
              <tool-panel v-if="id === 'examples'" kind="examples" :open="desktop && activePanel === id"
                :source="doc.source" :options="job.options"></tool-panel>
              <details v-else-if="id === 'info'" :open="desktop && activePanel === id">
                <summary>{{ tr('识别详情', 'Recognition details') }}</summary>
                <dl class="coverage">
                  <template v-if="doc.rows.length">
                    <dt>{{ tr('原稿词时间覆盖', 'Original word timings') }}</dt><dd>{{ doc.coverage.words }} / {{ doc.coverage.total }}</dd>
                    <dt>{{ tr('说话人标签', 'Speaker labels') }}</dt><dd>{{ doc.coverage.speakers }} / {{ doc.coverage.total }}</dd>
                  </template>
                  <template v-if="doc.events.length || !rows.length"><dt>{{ tr('事件和场景', 'Events and scenes') }}</dt><dd>{{ doc.events.length }}</dd></template>
                  <template v-if="doc.duration != null"><dt>{{ tr('音频时长', 'Audio duration') }}</dt><dd>{{ doc.duration }} s</dd></template>
                </dl>
                <p v-if="doc.warnings.length" class="note">{{ doc.warnings.join(' · ') }}</p>
              </details>
              <details v-else :open="desktop && activePanel === id" @toggle="rawOpen = $event.target.open">
                <summary>{{ tr('查看原始 JSON', 'View raw JSON') }}</summary>
                <pre v-if="rawOpen" class="json-pre">{{ rawText }}</pre>
              </details>
            </div>
          </div>
          <section v-if="voices.length" class="voice-summary">
            <h3>{{ tr('说话人', 'Speakers') }} <span class="note">{{ voices.length }}</span></h3>
            <button v-for="voice in voices.slice(0, speakerLimit)" :key="voice.speaker" class="speaker-jump"
              :title="tr('定位到下一处发言', 'Jump to next contribution')" @click="jump(voice.indices)">
              <span :class="'spk-' + spkIdx(voice.speaker)">{{ rows[voice.indices[0]].label }}</span>
              <span class="speaker-bar" aria-hidden="true"><i :class="'spk-' + spkIdx(voice.speaker)" :style="{ width: voice.indices.length / rows.length * 100 + '%' }"></i></span>
              <span>{{ voice.indices.length }} {{ tr('段', 'segments') }}</span>
            </button>
            <button v-if="speakerLimit < voices.length" class="btn quiet" @click="speakerLimit += 8">{{ tr('显示更多', 'Show more') }}</button>
          </section>
          <div class="delivery stack">
            <h3>{{ tr('导出', 'Export') }}</h3>
            <div class="actions">
              <select v-if="changed" id="export-version" class="field" :aria-label="tr('导出版本', 'Export version')" v-model="variant">
                <option value="original">{{ tr('原稿', 'Original') }}</option>
                <option value="edited">{{ tr('校对稿', 'Edited') }}</option>
              </select>
              <field-help v-if="changed" field="export-version" :label="tr('导出版本', 'Export version')"
                :text="tr('原稿使用识别结果，校对稿包含本页的文本修改和说话人改名。此选项影响复制和文本、字幕下载，原始 JSON 始终保留服务返回值。', 'Original uses the recognition result. Edited includes your text and speaker changes. This affects copies, text and subtitles. Raw JSON always retains the service response.')"></field-help>
              <template v-if="rows.length || doc.events.length">
                <button class="btn primary" data-export="copy" :disabled="exporting" @click="deliver('copy')">
                  <a-icon name="copy"></a-icon>{{ rows.length ? tr('复制全文', 'Copy text') : tr('复制事件', 'Copy events') }}</button>
                <button class="btn" v-for="format in rows.length ? ['txt', 'srt', 'vtt'] : ['txt']" :key="format" :data-export="format"
                  :disabled="exporting" @click="deliver(format)" :title="tr('下载 ', 'Download ') + format.toUpperCase()">{{ format.toUpperCase() }}</button>
              </template>
              <button class="btn" data-export="json" :disabled="exporting" @click="deliver('json')">{{ tr('原始 JSON', 'Raw JSON') }}</button>
            </div>
            <p class="note">{{ tr('原始 JSON 可能包含文件名和身份信息，分享前请检查。', 'Raw JSON may include filenames and identities. Review it before sharing.') }}</p>
            <p v-if="info" role="status">{{ info }}</p>
            <label v-if="copying">{{ tr('无法直接复制，请手动复制下方内容。', 'Copy this text manually.') }}
              <textarea class="field" readonly :value="copying" @focus="$event.target.select()"></textarea></label>
            <div v-if="issues.length" class="export-issues notice" role="alert">
              <p>{{ tr('无法生成合法字幕，可先下载 TXT。', 'Cannot create valid subtitles. TXT is available.') }}</p>
              <span>{{ issues.length }} {{ tr('段', 'segments') }}</span>
              <button v-if="issuePage" class="btn" @click="issuePage--">{{ tr('上一页', 'Previous') }}</button>
              <button class="btn" v-for="issue in issues.slice(issuePage * 8, issuePage * 8 + 8)" :key="issue.index" @click="select(issue.index - 1, true, false)">
                #{{ issue.index }} · {{ issue.reason }}</button>
              <button v-if="(issuePage + 1) * 8 < issues.length" class="btn" @click="issuePage++">{{ tr('下一页', 'Next') }}</button>
            </div>
          </div>
          <div v-if="doc.source !== 'live' || src" class="file-details stack">
            <p v-if="job.id" class="note">{{ tr('任务编号', 'Task ID') }}<br>{{ job.id }}</p>
            <input hidden type="file" ref="audioPicker" id="link-audio" accept="audio/*" @change="propose($event.target.files[0])">
            <button class="btn quiet" v-if="src && !job.preview" @click="audioPicker.click()">
              {{ tr('更换回听音频', 'Change playback file') }}</button>
            <span v-if="job.playbackFile" class="note">{{ job.playbackFile.name }}</span>
            <slot></slot>
          </div>
        </aside>
      </div>
      <dialog class="sheet" ref="editor" aria-labelledby="edit-label">
        <form @submit.prevent="saveEdit">
          <h2 id="edit-label">{{ edit.kind === 'alias' ? tr('本稿改名', 'Rename in transcript') : tr('编辑句子', 'Edit sentence') }}</h2>
          <template v-if="edit.kind === 'alias'">
            <label for="alias-edit">{{ tr('仅替换本稿的说话人标签，不修改声纹库。', 'Only this transcript changes. The voiceprint library stays untouched.') }}</label>
            <input class="field" v-model="edit.value" id="alias-edit" maxlength="80" autofocus required>
          </template>
          <template v-else>
            <label for="line-edit">{{ tr('修改后此句使用句级定位。', 'Edited segments use sentence timing.') }}</label>
            <textarea class="field" id="line-edit" autofocus rows="5" v-model="edit.value" required @keydown.ctrl.enter.prevent="saveEdit"></textarea>
          </template>
          <div class="actions">
            <button type="button" class="btn" @click="editor.close()">{{ tr('取消', 'Cancel') }}</button>
            <button class="btn primary" id="save-edit" :disabled="!edit.value.trim()">{{ tr('应用到本稿', 'Apply') }}</button>
          </div>
        </form>
      </dialog>
      <dialog class="sheet" ref="linkDialog" aria-labelledby="link-title" @close="discardCandidate">
        <h2 id="link-title">{{ tr('确认回听音频', 'Confirm playback file') }}</h2>
        <template v-if="candidate">
          <p>{{ candidate.file.name }}</p>
          <audio :key="candidate.url" preload="metadata" :src="candidate.url" @loadedmetadata="duration = $event.target.duration" @error="durationUnknown = true"></audio>
          <p v-if="duration != null">{{ tr('所选音频', 'Selected') }} · {{ stamp(duration * 1000) }}</p>
          <p v-if="doc.duration != null">{{ tr('原稿时长', 'Original duration') }} · {{ stamp(doc.duration * 1000) }}</p>
          <p v-else-if="minimumDuration">{{ tr('最后片段结束', 'Last segment ends') }} · {{ stamp(minimumDuration) }}</p>
          <p v-if="mismatch" class="notice">{{ tr('时长不一致，定位可能有偏差。', 'Durations differ. Timing may be inaccurate.') }}</p>
          <p v-if="durationUnknown || doc.duration == null">{{ tr('无法核实原始时长。', 'Original timing cannot be verified.') }}</p>
          <p>{{ tr('请确认这是对应的录音。只用于本地回听，不会上传。', 'Confirm this recording matches. It stays in this browser.') }}</p>
          <div class="actions">
            <button class="btn" @click="linkDialog.close()">{{ tr('取消', 'Cancel') }}</button>
            <button class="btn primary" :disabled="duration == null && !durationUnknown" @click="link">{{ tr('确认关联', 'Link file') }}</button>
          </div>
        </template>
      </dialog>
    </div>`,
}
