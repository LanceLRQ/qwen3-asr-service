// 重试入口时也更换依赖的 URL，绕开浏览器缓存的模块加载失败。
const retry = new URL(import.meta.url).search
const [{ documentFor, timed }, { useReaderWindow }] = await Promise.all([
  import('./manuscript.js' + retry), import('./reader-window.js' + retry),
])

const { computed, ref, reactive, watch, nextTick, onBeforeUnmount } = Vue
const { tr, locale, fmtMs, spkIdx } = window.AsrCommon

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
    const { viewport, windowed, top, reveal, measure } = useReaderWindow(rows)
    const view = ref(props.job.purpose === 'subtitles' ? 'subtitles' : 'segments')
    const modes = computed(() => [
      ['segments', tr('分段稿', 'Segments')], ['text', tr('全文', 'Text')], ['subtitles', tr('字幕', 'Subtitles')],
    ])
    const rawOpen = ref(false)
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
    const hasTime = computed(() => doc.rows.some(timed))
    const timedRows = doc.rows.filter(timed).sort((a, b) => a.start - b.start)
    // 按实际分段时间着色。长稿每种颜色只画一条路径，避免为每句话创建 DOM 节点。
    const playbackMs = ref(0)
    const tracks = computed(() => {
      const paths = new Map()
      for (const row of timedRows) {
        const lane = row.failed ? 'danger' : row.speaker ? 'spk-' + spkIdx(row.speaker) : 'neutral'
        if (!paths.has(lane)) paths.set(lane, [])
        paths.get(lane).push('M' + row.start + ' 0H' + row.end + 'V1H' + row.start + 'Z')
      }
      return Array.from(paths, ([lane, pieces]) => [lane, pieces.join('')])
    })
    function scrub(ms) {
      player.value.currentTime = ms / 1000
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
      reveal(index, focus, play || focus)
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
    watch(view, () => nextTick(() => reveal(selected.value)))
    watch(() => props.src, () => {
      playbackError.value = false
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
        msgs.push(tr('部分词时间不可用，对应片段按句回听。', 'Some word timings are missing. Use segment playback.'))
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
    const eventLimit = ref(50)
    return { tr, fmtMs, timed, sceneLabel, sceneDetails, spkIdx, doc, rows, view, modes, rawOpen, rawText,
      changed, dirty, viewport, windowed, top, measure, selected, following, playing, player, hasTime, time,
      playbackMs, tracks, scrub, speed, playbackError, query, matches, select, search, seek, updateTime, follow, manualScroll,
      audioPicker, linkDialog, candidate, duration, durationUnknown, minimumDuration, mismatch, discardCandidate, propose, link,
      editor, edit, openEditor, saveEdit, reset, notices, variant, issues, gapPage, issuePage, info, exporting, copying, deliver, eventLimit }
  },
  template: `
    <div class="reader stack">
      <div class="spread reader-top">
        <div class="actions">
          <span v-if="doc.rows.length">{{ doc.rows.length }} {{ tr('段', 'segments') }}</span>
          <span v-if="doc.language" class="note">{{ doc.language }}</span>
          <span v-if="dirty" class="note">{{ tr('本页草稿，离开前请下载', 'Local draft. Download before leaving.') }}</span>
        </div>
        <div class="actions">
          <button v-if="doc.state.canUndo" id="undo" class="btn" @click="doc.undo">{{ tr('撤销', 'Undo') }}</button>
          <button v-if="changed" class="btn quiet" @click="reset">{{ tr('还原原稿', 'Reset') }}</button>
        </div>
      </div>
      <div v-if="src || doc.source !== 'live'" class="audio-tools">
        <div v-if="src && playbackMs && hasTime" class="segment-map">
          <span class="note">{{ fmtMs(time) }}</span>
          <div class="segment-rail" :style="{ '--position': Math.min(100, time / playbackMs * 100) + '%' }">
            <svg aria-hidden="true" :viewBox="'0 0 ' + playbackMs + ' 1'" preserveAspectRatio="none">
              <path v-for="[lane, path] in tracks" :key="lane" :class="lane" :d="path" fill="currentColor"
                stroke="var(--raised)" stroke-width="1" vector-effect="non-scaling-stroke"></path>
            </svg>
            <input type="range" min="0" :max="playbackMs" step="10" :value="time" :aria-label="tr('分段时间轴', 'Segment timeline')"
              :aria-valuetext="fmtMs(time)" @input="scrub($event.target.valueAsNumber)">
          </div>
          <span class="note">{{ fmtMs(playbackMs) }}</span>
        </div>
        <audio v-if="src" :key="src" :src="src" ref="player" class="audio-box" controls preload="metadata"
          @loadedmetadata="playbackMs = Number.isFinite($event.target.duration) ? $event.target.duration * 1000 : 0"
          @timeupdate="updateTime" @seeked="updateTime" @error="playbackError = true"></audio>
        <div class="actions">
          <label v-if="src">{{ tr('倍速', 'Speed') }}
            <select v-model="speed" class="field" @change="player.playbackRate = Number($event.target.value)">
              <option v-for="rate in [0.5, 0.75, 1, 1.25, 1.5, 2]" :key="rate" :value="rate">{{ rate }}×</option>
            </select>
          </label>
          <field-help v-if="src" field="speed" :label="tr('回听倍速', 'Playback speed')"
            :text="tr('0.5× 到 2×，默认 1×。只改变回听速度，稿件时间和字幕导出不变。开启跟随播放可自动定位到当前句。', '0.5× to 2×, default 1×. Speed affects playback only. Transcript and subtitle times stay unchanged. Enable following to track the current line.')"></field-help>
          <template v-if="src && hasTime">
            <button class="btn" :aria-pressed="following" @click="following ? manualScroll() : follow()">
              {{ following ? tr('跟随播放', 'Following') : tr('回到当前句', 'Follow playback') }}</button>
          </template>
          <input hidden type="file" ref="audioPicker" id="link-audio" accept="audio/*" @change="propose($event.target.files[0])">
          <button class="btn quiet" v-if="!job.preview" @click="audioPicker.click()">
            {{ src ? tr('更换回听音频', 'Change playback file') : tr('关联原音频', 'Link original audio') }}</button>
          <span v-if="job.playbackFile" class="note">{{ job.playbackFile.name }}</span>
          <span v-if="!src" class="note">{{ tr('当前无音频，仍可阅读和导出。', 'No playback file. Reading and export are available.') }}</span>
        </div>
        <p v-if="playbackError" class="note" role="alert">{{ tr('浏览器未能播放，请检查文件或换一种格式。', 'Playback failed. Check the file or try another format.') }}</p>
      </div>
      <p v-else class="note">{{ tr('本场未保存录音，无法回听。', 'This session has no saved audio to play back.') }}</p>

      <div v-if="doc.partial || notices.length || doc.gaps.length" role="status" class="notice">
        <p v-if="doc.partial">{{ tr('只包含已收到的部分结果。', 'Only partial results are available.') }}</p>
        <p v-for="notice in notices" :key="notice">{{ notice }}</p>
        <div class="actions" v-if="doc.gaps.length">
          <span>{{ tr('未识别片段', 'Missing speech') }}</span>
          <span>{{ doc.gaps.length }}</span>
          <button v-if="gapPage" class="btn" @click="gapPage--">{{ tr('上一页', 'Previous') }}</button>
          <button class="btn" v-for="gap in doc.gaps.slice(gapPage * 8, gapPage * 8 + 8)" :key="gap.index" @click="select(gap.index, true)">
            #{{ gap.index + 1 }} · {{ fmtMs(gap.start) }}</button>
          <button v-if="(gapPage + 1) * 8 < doc.gaps.length" class="btn" @click="gapPage++">{{ tr('下一页', 'Next') }}</button>
        </div>
      </div>
      <template v-if="rows.length">
        <div class="reader-nav spread">
          <div class="actions" role="group" :aria-label="tr('阅读方式', 'Reading mode')">
            <button class="btn" v-for="[id, title] in modes" :key="id" :aria-pressed="id === view" @click="view = id">{{ title }}</button>
          </div>
          <div class="actions">
            <button class="iconbtn" :disabled="selected === 0" :aria-label="tr('上一句', 'Previous segment')" @click="select(selected - 1, true)">
              <a-icon name="back"></a-icon></button>
            <span class="note">{{ selected + 1 }} / {{ rows.length }}</span>
            <button class="iconbtn" :disabled="selected + 1 === rows.length" :aria-label="tr('下一句', 'Next segment')" @click="select(selected + 1, true)">
              <a-icon name="arrow"></a-icon></button>
          </div>
        </div>
        <div class="reader-search actions">
          <input class="field" type="search" v-model="query" :placeholder="tr('查找文字或说话人', 'Find text or speaker')"
            :aria-label="tr('查找', 'Search')" @keydown.enter.prevent="search($event.shiftKey)">
          <template v-if="query">
            <span class="note" role="status">{{ matches.length }} {{ tr('处', 'matches') }}</span>
            <button class="btn" :disabled="!matches.length" @click="search(true)">{{ tr('上一个', 'Previous') }}</button>
            <button class="btn" :disabled="!matches.length" @click="search()">{{ tr('下一个', 'Next') }}</button>
          </template>
        </div>
        <div ref="viewport" class="timeline" :class="'mode-' + view" role="region" :aria-label="tr('稿件正文', 'Transcript')"
          @scroll="top = $event.target.scrollTop" @wheel.passive="manualScroll" @touchmove.passive="manualScroll"
          @pointerdown.self="manualScroll" @keydown.page-up="manualScroll" @keydown.page-down="manualScroll">
          <div :style="windowed.style">
            <article v-for="row in windowed.rows" :ref="el => measure(el, row.index)" :key="row.index"
              :data-index="row.index" :aria-current="selected === row.index ? 'true' : null" class="line"
              :class="{ playing: playing === row.index, gap: row.failed, found: query && matches.includes(row) }">
              <div v-if="view !== 'text' || row.failed" class="line-clock">
                <span v-if="view === 'subtitles'">{{ row.index + 1 }} · </span>{{ fmtMs(row.start) }}
                <span v-if="view === 'subtitles' || row.failed"> → {{ fmtMs(row.end) }}</span>
              </div>
              <div class="line-body">
                <div v-if="row.label || row.scene || row.changed || row.warnings.length" class="line-meta actions">
                  <button v-if="row.speaker && !row.failed" class="rename" :class="'spk-' + spkIdx(row.speaker)"
                    :title="tr('本稿改名', 'Rename here')" :aria-label="tr('本稿改名', 'Rename here') + ' ' + row.label"
                    @click="openEditor(row, 'alias')">{{ row.label }}</button>
                  <span v-else-if="row.label" class="note">{{ row.label }}</span>
                  <span v-if="row.scene" class="note" :title="sceneDetails(row.scores)">{{ sceneLabel(row.scene) }}</span>
                  <span v-if="row.changed" class="note">{{ tr('已校对 · 按句定位', 'Edited · segment timing') }}</span>
                  <span v-if="row.warnings.length" class="note">{{ tr('本句有附加结果缺失', 'Missing auxiliary data') }}</span>
                </div>
                <button class="line-text" @click="select(row.index)" @dblclick="openEditor(row, 'text')"
                  @keydown.f2.prevent="openEditor(row, 'text')" @keydown.up.prevent="select(row.index - 1, true)"
                  @keydown.down.prevent="select(row.index + 1, true)">
                  {{ row.text }}
                </button>
                <div v-if="selected === row.index && row.words.length && view !== 'text' && src && !row.failed" class="word-list">
                  <button class="word-btn" v-for="(word, i) in row.words" :key="i" @click="seek(word.start)"
                    :class="{ spoken: playing === row.index && word.start <= time && word.end > time }" :title="fmtMs(word.start)">
                    {{ word.text }}</button>
                </div>
              </div>
              <button v-if="!row.failed" class="iconbtn edit-line" :aria-label="tr('编辑第 ', 'Edit segment ') + (row.index + 1)"
                :title="tr('编辑句子', 'Edit sentence') + ' (F2)'" @click="openEditor(row, 'text')"><a-icon name="edit"></a-icon></button>
            </article>
          </div>
        </div>
      </template>
      <p v-else-if="!doc.events.length" class="note" role="status">
        {{ doc.source === 'events' ? tr('未检测到声音事件。', 'No sound events detected.') :
          doc.partial ? tr('没有收到可交付的片段。', 'No final segments received.') :
          tr('没有检测到可转写的语音。可试听或更换文件。', 'No speech detected. Listen or choose another file.') }}</p>

      <section v-if="doc.events.length" class="stack">
        <h3>{{ tr('事件和场景', 'Events and scenes') }}</h3>
        <button v-for="(event, i) in doc.events.slice(0, eventLimit)" :key="i" class="event-row"
          :aria-disabled="!src || event.start == null" @click="seek(event.start)">
          <span class="event-span">{{ fmtMs(event.start) }}<template v-if="event.end != null"> – {{ fmtMs(event.end) }}</template></span>
          <span>{{ sceneLabel(event.label) }}</span>
          <span v-if="event.confidence != null" class="note">{{ Math.round(event.confidence * 100) }}%</span>
          <span v-if="event.scores" class="note">{{ sceneDetails(event.scores) }}</span>
        </button>
        <button v-if="eventLimit < doc.events.length" class="btn" @click="eventLimit += 50">{{ tr('显示更多', 'Show more') }}</button>
      </section>

      <div class="delivery stack">
        <div class="actions">
          <select v-if="changed" id="export-version" class="field" :aria-label="tr('导出版本', 'Export version')" v-model="variant">
            <option value="original">{{ tr('原稿', 'Original') }}</option>
            <option value="edited">{{ tr('校对稿', 'Edited') }}</option>
          </select>
          <field-help v-if="changed" field="export-version" :label="tr('导出版本', 'Export version')"
            :text="tr('原稿使用识别结果，校对稿包含本页的文本修改和说话人改名。此选项影响复制和文本、字幕下载，原始 JSON 始终保留服务返回值。', 'Original uses the recognition result. Edited includes your text and speaker changes. This affects copies, text and subtitles. Raw JSON always retains the service response.')"></field-help>
          <template v-if="rows.length || doc.events.length">
            <button class="btn primary" data-export="copy" :disabled="exporting" @click="deliver('copy')">
              {{ rows.length ? tr('复制全文', 'Copy text') : tr('复制事件', 'Copy events') }}</button>
            <button class="btn" v-for="format in rows.length ? ['txt', 'srt', 'vtt'] : ['txt']" :key="format" :data-export="format"
              :disabled="exporting" @click="deliver(format)"><a-icon name="download"></a-icon>{{ format.toUpperCase() }}</button>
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
      <tool-panel v-if="!job.preview && (doc.source === 'live' || job.status === 'completed')" kind="examples"
        :source="doc.source" :options="job.options"></tool-panel>
      <details v-if="doc.rows.length">
        <summary>{{ tr('识别详情', 'Recognition details') }}</summary>
        <p class="note">{{ tr('原稿词时间覆盖', 'Original word timings') }} {{ doc.coverage.words }}/{{ doc.coverage.total }}
          · {{ tr('说话人标签', 'Speaker labels') }} {{ doc.coverage.speakers }}/{{ doc.coverage.total }}</p>
        <p v-if="doc.warnings.length" class="note">{{ doc.warnings.join(' · ') }}</p>
        <p v-if="doc.duration != null" class="note">{{ doc.duration }} s</p>
      </details>
      <details @toggle="rawOpen = $event.target.open">
        <summary>{{ tr('查看原始 JSON', 'View raw JSON') }}</summary>
        <pre v-if="rawOpen" class="json-pre">{{ rawText }}</pre>
      </details>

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
          <p v-if="duration != null">{{ tr('所选音频', 'Selected') }} · {{ fmtMs(duration * 1000) }}</p>
          <p v-if="doc.duration != null">{{ tr('原稿时长', 'Original duration') }} · {{ fmtMs(doc.duration * 1000) }}</p>
          <p v-else-if="minimumDuration">{{ tr('最后片段结束', 'Last segment ends') }} · {{ fmtMs(minimumDuration) }}</p>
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
