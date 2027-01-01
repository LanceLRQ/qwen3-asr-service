// 原始响应从不写回。文件、历史和实时交稿使用同一份以毫秒为单位的阅读数据。
const { markRaw, reactive } = Vue
const { tr } = window.AsrCommon
const milliseconds = (value, scale) => Number.isFinite(value) ? value * scale : null
export const timed = row => row?.start != null && row.start >= 0 && row.end > row.start

export function normalizeTranscript(raw, source = 'file', enrollments) {
  const result = raw.result || raw
  const live = source === 'live'
  const warnings = result.warnings || []
  const speakers = new Map((result.speakers || []).filter(s => s?.label).map(s => [s.label, s]))
  const events = [...(result.audio_events || []), ...(result.scene_timeline || [])].map(item => ({
    label: item.label, start: milliseconds(item.start_ms, 1), end: milliseconds(item.end_ms, 1),
    scores: item.scene_scores, confidence: item.confidence,
  }))
  for (const scene of result.scenes || []) {
    events.push({ label: scene.scene || scene.label, start: milliseconds(scene.since, 1), end: null, scores: scene.scores, confidence: scene.confidence })
  }
  events.sort((a, b) => (a.start ?? Infinity) - (b.start ?? Infinity))
  const segments = live ? result.finals : result.segments
  const rows = (segments?.length ? segments : result.full_text ? [{ text: result.full_text }] : []).map((seg, index) => {
    const start = milliseconds(seg.start, live ? 1 : 1000)
    const end = milliseconds(seg.end, live ? 1 : 1000)
    const words = (seg.words || []).map(word => ({
      text: word.text, start: milliseconds(word.start, 1000), end: milliseconds(word.end, 1000),
    }))
    // 与强制对齐约定一致，允许零时长标记。它没有独立音频区间，不显示为可点词。
    const validWords = start != null && start >= 0 && end > start && words.every((word, i) =>
      word.text?.trim() && word.start != null && word.end != null && (i ? word.start >= words[i - 1].end : Math.round(word.start) >= Math.round(start)) &&
      word.end >= word.start && Math.round(word.end) <= Math.round(end))
    const person = speakers.get(seg.speaker)
    const label = seg.speaker ? enrollments?.get(seg.speaker)?.name || seg.speaker_name || person?.name || seg.speaker : ''
    return {
      index, text: seg.text ?? '', failed: seg.text === '[识别失败]',
      display: !live && typeof seg.display_text === 'string' && seg.display_text !== seg.text ? seg.display_text : '',
      start, end, words: validWords ? words.filter(timed) : [], speaker: seg.speaker, label, person,
      sceneOnly: !!(seg.scene || seg.scene_scores) && !seg.text?.trim(),
      scene: seg.scene, scores: seg.scene_scores, segId: seg.seg_id, warnings: seg.warnings || [],
    }
  })
  const speech = rows.filter(row => !row.failed && row.text.trim() && (row.start == null || row.end == null || timed(row)))
  const gaps = rows.filter(row => row.failed)
  return {
    raw, source, events, rows, gaps, warnings, language: result.language, duration: result.duration,
    partial: raw.status === 'cancelled' || !!raw.incomplete,
    hasSpeakers: speech.some(row => row.speaker) || warnings.includes('diarize'),
    coverage: { total: speech.length, words: speech.filter(row => row.words.length).length,
      speakers: speech.filter(row => row.speaker).length },
  }
}

// 事件和可定位句子都已按开始时间排序。区间左闭右开，跨句事件仅在首次重叠处出现。
// 句间、片头、片尾保留独立行，未标时间的事件放到末尾，不改变原稿段号或导出顺序。
export function alignEvents(rows, timedRows, events) {
  // 事件时间是整数毫秒。消除秒转毫秒的浮点尾差，保留原稿时间供回听与导出。
  const slots = rows.map(row => ({ index: row.index, start: row.start, events: [] }))
  let cursor = 0
  for (const event of events) {
    const start = event.start
    const valid = start != null && start >= 0
    if (valid) {
      while (cursor < timedRows.length && Math.round(timedRows[cursor].end) <= start) cursor++
    }
    const next = valid && timedRows[cursor]
    const from = next && Math.round(next.start)
    if (next && (from <= start || (event.end != null && from < event.end))) {
      slots[next.index].events.push(event)
    } else {
      slots.push({ start: valid ? start : null, events: [event] })
    }
  }
  return slots
}

// 只改变显示顺序。行号仍指向原稿，搜索、跟随和虚拟滚动都使用同一份映射。
export function projectReader(slots, { rows, edits }, speaker, showEvents, descending) {
  const view = slots.filter(({ index }) => index == null
    ? showEvents && speaker == null
    : (showEvents || !rows[index].sceneOnly || edits.has(index)) && (speaker == null || (rows[index].speaker || '') === speaker))
  const direction = descending ? -1 : 1
  view.sort((a, b) => {
    if (a.start == null || b.start == null) return (a.start == null) - (b.start == null)
    return (a.start - b.start) * direction
  })
  const positions = [], order = [], ranks = []
  let count = 0
  view.forEach(({ index, events }, i) => {
    count += events.length
    if (index == null) return
    positions[index] = i
    ranks[index] = order.length
    order.push(index)
  })
  return { slots: view, positions, order, ranks, count }
}

// 草稿跟随本页的具体任务。以段号改字、以本稿标签改名，绝不替换正文中的同名字符串。
export function documentFor(job) {
  if (job.document) return job.document
  const source = job.source || (job.path === 'audio/tag' ? 'events' : 'file')
  const raw = source === 'events' ? job.data.result || job.data : job.data
  const original = normalizeTranscript(raw, source, job.enrollments)
  if (job.segmentWarnings) {
    for (const row of original.rows) row.warnings = job.segmentWarnings.get(row.segId) || row.warnings
  }
  if (job.options?.diarize || original.raw.result?.speakers?.length) original.hasSpeakers = true
  const edits = reactive(new Map())
  const aliases = reactive(new Map())
  const undoStack = []
  const hasDisplay = original.rows.some(row => row.display)
  const state = reactive({ version: 0, saved: 0, canUndo: false, reading: hasDisplay ? 'display' : 'original' })
  let sequence = 0
  function change(kind, key, value) {
    const map = kind === 'alias' ? aliases : edits
    const base = kind === 'alias' ? original.rows.find(row => row.speaker === key).label : original.rows[key].text
    if ((map.get(key) ?? base) === value) return
    undoStack.push({ map, key, previous: map.get(key), version: state.version })
    if (value === base) map.delete(key)
    else map.set(key, value)
    state.version = ++sequence
    state.canUndo = true
  }
  function undo() {
    const last = undoStack.pop()
    if (!last) return
    if (last.previous == null) last.map.delete(last.key)
    else last.map.set(last.key, last.previous)
    state.version = last.version
    state.canUndo = !!undoStack.length
  }
  function reset() {
    edits.clear()
    aliases.clear()
    undoStack.length = 0
    state.version = state.saved = 0
    state.canUndo = false
  }
  function read(edited, reading = state.reading) {
    return original.rows.map(row => {
      const name = edited && aliases.get(row.speaker)
      const textChanged = edited && edits.has(row.index)
      const display = reading === 'display' && row.display
      const label = name || row.label || (original.hasSpeakers && !row.failed && !row.sceneOnly ? tr('未区分', 'Unattributed') : '')
      if (!display && !textChanged && label === row.label) return row
      return { ...row, label, text: textChanged ? edits.get(row.index) : display || row.text,
        changed: textChanged, words: textChanged || display ? [] : row.words }
    })
  }
  job.document = markRaw({ ...original, hasDisplay, state, edits, aliases, change, undo, reset, read })
  return job.document
}
