// 与兼容层 round(seconds * 1000) 一致，恰好半毫秒时取相邻偶数。
function roundTime(value) {
  const floor = Math.floor(value)
  return value - floor === 0.5 && floor % 2 === 0 ? floor : Math.round(value)
}

export function clockText(milliseconds, precision = 3) {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return '--:--'
  const ticks = roundTime(milliseconds / 10 ** (3 - precision))
  const scale = 10 ** precision
  const seconds = Math.floor(ticks / scale)
  const time = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
  return precision ? time + '.' + String(ticks % scale).padStart(precision, '0') : time
}

function timeRange({ start, end }) {
  return '[' + clockText(start) + ' – ' + clockText(end) + '] '
}

function speech({ label, text }) {
  return (label ? label + ': ' : '') + text
}

export function renderExport(format, { rows = [], events = [], raw, partial = false, lang = 'zh' }) {
  if (format === 'json') return JSON.stringify(raw, null, 2)
  const en = lang === 'en'
  const note = partial ? [en ? '[Partial result]' : '[部分结果]'] : []
  if (format === 'txt') {
    const body = rows.length
      ? rows.map(row => (row.failed ? timeRange(row) : '') + speech(row))
      : events.map(event => timeRange(event) + event.label + (event.confidence == null ? '' : ' ' + event.confidence))
    return [...note, ...body].join('\n')
  }

  const vtt = format === 'vtt'
  const lines = vtt ? ['WEBVTT', ''] : []
  const issues = []
  let lastStart = -1
  for (const [i, row] of rows.entries()) {
    const { start, end } = row
    const text = speech(row).replace(/\r\n?/g, '\n')
    let reason
    if (start == null || end == null) reason = en ? 'Missing start or end time' : '缺少起止时间'
    else if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end < 0)
      reason = en ? 'Times must be finite and non-negative' : '时间必须是非负有限数值'
    else if (end < start) reason = en ? 'End precedes start' : '结束时间早于开始时间'
    else if (end === start) reason = en ? 'Zero duration' : '时长为零'
    else if (roundTime(end) === roundTime(start)) reason = en ? 'Zero duration after rounding to milliseconds' : '舍入到毫秒后时长为零'
    else if (start < lastStart) reason = en ? 'Start precedes the previous cue' : '开始时间早于上一段'
    else if (!row.text.trim()) reason = en ? 'Empty subtitle text' : '字幕正文为空'
    else if (text.split('\n').some(line => !line.trim())) reason = en ? 'Blank line in subtitle' : '字幕中含空行'
    if (reason) {
      issues.push({ index: i + 1, reason })
      continue
    }
    lastStart = start
    const range = clockText(start) + ' --> ' + clockText(end)
    if (!vtt) lines.push(String(i + 1))
    lines.push(vtt ? range : range.replaceAll('.', ','))
    if (i === 0) lines.push(...note)
    // WebVTT 将尖括号解析为标记，正文中的箭头也不能写成时间轴分隔符。
    lines.push(vtt ? text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;') : text, '')
  }
  if (issues.length) {
    const error = new Error(en ? 'Cannot export subtitles' : '无法导出字幕')
    error.issues = issues
    throw error
  }
  return lines.join('\n')
}

export function exportName(originalFilename, id, edited, format, reading = 'original') {
  const base = (originalFilename || '').split(/[\\/]/).pop().replace(/\.[^.]+$/, '').replace(/^[.\s]+/, '')
  const version = format === 'json' ? 'raw' : edited ? 'edited' : reading
  // 仅截短原文件名，保留完整任务号，便于区分同名上传。
  const name = [...(base || 'transcript')].slice(0, 48).join('')
  return [name, id, version].filter(Boolean).join('-').replace(/[<>:"/\\|?*\x00-\x1f\x7f]/g, '_') + '.' + format
}

export function downloadFile(filename, text, format) {
  const mime = { txt: 'text/plain', srt: 'application/x-subrip', vtt: 'text/vtt', json: 'application/json', zip: 'application/zip' }
  const url = URL.createObjectURL(text instanceof Blob ? text : new Blob([text], { type: mime[format] + ';charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}
