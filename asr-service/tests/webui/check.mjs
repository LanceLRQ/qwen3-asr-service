// 只解析源码和模板。不执行任何页面、发起网络请求或导入 Python 应用。
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { compile } from '@vue/compiler-dom'
import { parse, serialize } from 'parse5'
import postcss from 'postcss'

const root = new URL('../../app/web/', import.meta.url)
const assets = new URL('assets/', root)
const read = url => readFileSync(url, 'utf8')
const names = readdirSync(assets)
let templates = 0
function compileTemplate(source) {
  const { code } = compile(source, { mode: 'function', onWarn(warning) { throw warning } })
  // Vue 生产版构造 render 函数时也要经过 JS 语法解析。
  new Function('Vue', code)
  templates++
}
function script(source) {
  execFileSync(process.execPath, ['--input-type=module', '--check'], { input: source })
  for (const [, path] of source.matchAll(/(?:from\s+|import\s*\(\s*|import\s*)['"](\.[^'"]+)['"]/g)) {
    statSync(new URL(path.split('?')[0], assets))
  }
  for (const [, html] of source.matchAll(/template\s*:\s*\x60([\s\S]*?)\x60/g)) compileTemplate(html)
}
function visit(node) {
  const attrs = Object.fromEntries((node.attrs || []).map(a => [a.name, a.value]))
  if (attrs.id === 'app') compileTemplate(serialize(node))
  if (node.tagName === 'script' && !attrs.src) script(node.childNodes.map(n => n.value).join(''))
  const resource = attrs.src || attrs.href
  if (resource?.startsWith('/web-ui/assets/')) statSync(new URL(resource.slice('/web-ui/'.length), root))
  node.childNodes?.forEach(visit)
}
for (const name of names) {
  if (name.endsWith('.js')) script(read(new URL(name, assets)))
  if (name.endsWith('.css')) postcss.parse(read(new URL(name, assets)))
}
for (const name of readdirSync(root).filter(n => n.endsWith('.html'))) visit(parse(read(new URL(name, root))))
for (const dir of ['.', 'fixtures/']) {
  const base = new URL(dir, import.meta.url)
  for (const name of readdirSync(base).filter(n => n.endsWith('.mjs'))) {
    execFileSync(process.execPath, ['--check', fileURLToPath(new URL(name, base))])
  }
}

// 跟随每个入口的静态依赖，动态 import 必须保留到对应操作。
for (const [page, entry] of Object.entries({ index: 'offline', stream: 'stream', speakers: 'speakers', docs_template: 'docs' })) {
  const html = read(new URL(page + '.html', root))
  const seen = new Set()
  function collect(name) {
    if (seen.has(name)) return
    seen.add(name)
    const source = read(new URL(name, assets))
    for (const [, file] of source.matchAll(/^\s*import\s+(?:[^'"]+\s+from\s+)?['"]\.\/([^'"]+)['"]/gm)) collect(file)
  }
  for (const [, file] of html.matchAll(/src="\/web-ui\/assets\/([^/"]+\.js)"/g)) collect(file)
  assert(seen.has(entry + '.js'), page + ' must load its own entry')
  for (const file of seen) {
    assert(['common.js', 'capabilities.js', entry + '.js', ...(page === 'index' ? ['tasks.js', 'parameters.js'] : page === 'stream' ? ['session.js', 'parameters.js'] : [])].includes(file),
      page + ' eagerly loads ' + file)
  }
}
// 随包示例只解析文件头、文本时间轴、许可记录和摘要，不播放也不推理。
const wav = readFileSync(new URL('example/review.wav', assets))
const sample = JSON.parse(read(new URL('example/review.json', assets)))
const notice = read(new URL('example/README.md', assets))
assert.equal(wav.toString('ascii', 0, 4), 'RIFF')
assert.equal(wav.readUInt16LE(22), 1)
assert.equal(wav.readUInt32LE(24), 16000)
assert.equal(wav.readUInt16LE(34), 16)
assert.equal(wav.readUInt32LE(40) / 32000, sample.duration)
assert.deepEqual(sample.segments.map(s => s.speaker), ['A', 'B', 'A'])
assert(sample.segments.every((s, index) => s.start >= (sample.segments[index - 1]?.end || 0) && s.start < s.end && s.end <= sample.duration))
assert(notice.includes(createHash('sha256').update(wav).digest('hex')))

// 首屏离线波形按实际片段每 40 ms 聚合，用 36 进制保存归一化后的高度。
const offline = read(new URL('offline.js', assets))
for (const { speaker, start, end } of sample.segments) {
  let peaks = ''
  const last = Math.round(end * 16000)
  for (let first = Math.round(start * 16000); first < last; first += 640) {
    let sum = 0
    for (let i = first; i < Math.min(first + 640, last); i++) sum += wav.readInt16LE(44 + i * 2) ** 2
    peaks += Math.min(35, Math.round((sum / 640) ** 0.32 * 0.089)).toString(36)
  }
  const data = "['" + speaker + "', " + start + ", " + end + ", '" + peaks + "']"
  assert(offline.includes(data), 'Refresh sampleParts in offline.js with ' + data)
}

// 只对设计色值做 WCAG 对比度计算。实际层叠、尺寸和可见性另由浏览器检查。
function luminance(color) {
  const [r, g, b] = color.slice(1).replace(/^(.)(.)(.)$/, '$1$1$2$2$3$3').match(/../g)
    .map(s => parseInt(s, 16) / 255).map(n => n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const css = postcss.parse(read(new URL('app.css', assets)))
for (const selector of [':root', 'body.dark']) {
  const rule = css.nodes.find(node => node.selector === selector)
  const values = Object.fromEntries(rule.nodes.map(n => [n.prop.slice(2), n.value]))
  function contrast(a, b, minimum = 4.5) {
    const x = luminance(values[a]), y = luminance(values[b])
    const ratio = (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
    assert(ratio >= minimum, selector + ' ' + a + ' on ' + b + ': ' + ratio.toFixed(2))
    return ratio.toFixed(2)
  }
  const ratios = ['text', 'muted', 'accent', 'warn', 'rec'].map(key => contrast(key, 'paper'))
  ratios.push(contrast('on-accent', 'accent'), contrast('control', 'paper', 3))
  console.log('%s contrast: %s', selector, ratios.join(' / '))
}

// 版本只在发布前更新。宿主挂载时不能遍历或预读页面、样例及整个资源目录。
const versionFile = new URL('version.py', root)
const version = read(versionFile)
assert.match(version, /^WEB_UI_VERSION = "\d+\.\d+\.\d+(?:-rc\.\d+)?"$/m)
const paths = readdirSync(root).filter(name => name.endsWith('.html'))
for (const path of readdirSync(assets, { recursive: true })) {
  if (path.split(/[\\/]/).some(part => part.startsWith('.'))) continue
  const relative = 'assets/' + path.replaceAll('\\', '/')
  if (statSync(new URL(relative, root)).isFile()) paths.push(relative)
}
const digest = createHash('sha256')
for (const path of paths.sort()) {
  const bytes = readFileSync(new URL(path, root))
  digest.update(path + '\0' + bytes.length + '\0').update(bytes)
  const source = bytes.toString('utf8')
  if (path.endsWith('.html')) {
    assert(source.includes('__ASSET_VERSION__') && source.includes('__WEB_UI_VERSION__'), path)
    assert(source.includes('id="web-boot"'), path)
  }
  if (path.endsWith('.js') && !path.startsWith('assets/vendor/')) {
    assert(!source.includes('/web-ui/assets/'), 'Use import.meta.url for ' + path)
  }
}
const sha = digest.digest('hex')
const stamp = 'ASSET_VERSION = "' + sha.slice(0, 16) + '"'
assert.match(version, /^ASSET_VERSION = "[0-9a-f]{16}"$/m)
if (process.argv.includes('--stamp')) {
  writeFileSync(versionFile, version.replace(/^ASSET_VERSION = "[0-9a-f]{16}"$/m, stamp))
} else assert(version.includes(stamp), 'Asset version is stale. Run npm run stamp and review version.py.')
console.log('WebUI SHA-256: %s (%d files)', sha, paths.length)

console.log('Static WebUI check passed (%d Vue templates)', templates)
