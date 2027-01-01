// 只在批量导出时加载。单个无压缩 ZIP 避免浏览器拦截连续下载，文件名按 UTF-8 写入。
const retry = new URL(import.meta.url).search
const [{ documentFor }, { renderExport, exportName, downloadFile }] = await Promise.all([
  import('./manuscript.js' + retry), import('./export.js' + retry),
])

function archive(files) {
  const body = [], directory = []
  let offset = 0, size = 0
  const encoder = new TextEncoder()
  for (const file of files) {
    const name = encoder.encode(file.name)
    const data = encoder.encode(file.content)
    let checksum = -1
    for (const byte of data) {
      checksum ^= byte
      for (let i = 0; i < 8; i++) checksum = (checksum >>> 1) ^ ((checksum & 1) ? 0xedb88320 : 0)
    }
    const entry = new DataView(new ArrayBuffer(30))
    entry.setUint32(0, 0x04034b50, true)
    entry.setUint16(4, 20, true)
    entry.setUint16(6, 0x800, true)
    entry.setUint16(12, 33, true)
    entry.setUint32(14, ~checksum, true)
    entry.setUint32(18, data.byteLength, true)
    entry.setUint32(22, data.byteLength, true)
    entry.setUint16(26, name.byteLength, true)
    const index = new DataView(new ArrayBuffer(46))
    index.setUint32(0, 0x02014b50, true)
    index.setUint16(4, 20, true)
    new Uint8Array(index.buffer, 6, 26).set(new Uint8Array(entry.buffer, 4))
    index.setUint32(42, offset, true)
    body.push(entry, name, data)
    directory.push(index, name)
    offset += entry.byteLength + name.byteLength + data.byteLength
    size += index.byteLength + name.byteLength
    if (name.byteLength >= 65535 || offset + size >= 0xffffffff) throw new RangeError('ZIP32')
  }
  if (files.length >= 65535) throw new RangeError('ZIP32')
  const end = new DataView(new ArrayBuffer(22))
  end.setUint32(0, 0x06054b50, true)
  end.setUint16(8, files.length, true)
  end.setUint16(10, files.length, true)
  end.setUint32(12, size, true)
  end.setUint32(16, offset, true)
  return new Blob([...body, ...directory, end], { type: 'application/zip' })
}

export function exportBatch(jobs, format, lang) {
  const files = [], skipped = []
  const { tr } = window.AsrCommon
  for (const job of jobs) {
    const id = job.id || 'local-' + job.local
    let name = exportName(job.file.name, id, false, format)
    if (job.status !== 'completed' || !job.data?.result) {
      skipped.push([name, tr('无成功结果', 'No successful result')])
      continue
    }
    try {
      const doc = documentFor(job)
      if (doc.state.reading === 'display') name = exportName(job.file.name, id, false, format, 'display')
      if ((format === 'srt' || format === 'vtt') && !doc.rows.length) {
        skipped.push([name, tr('没有可用的字幕', 'No subtitle cues')])
        continue
      }
      const content = renderExport(format, { rows: doc.read(false), raw: doc.raw, events: doc.events, lang })
      files.push({ name, content })
    } catch (error) {
      skipped.push([name, error.issues?.[0]?.reason || tr('生成文件失败', 'Could not generate file')])
    }
  }
  if (files.length) downloadFile('transcripts-' + format + '.zip', archive(files), 'zip')
  return { count: files.length, skipped }
}
