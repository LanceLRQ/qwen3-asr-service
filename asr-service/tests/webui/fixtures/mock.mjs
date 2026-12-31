import { readFileSync } from 'node:fs'
import { test as base, expect } from '@playwright/test'

export const url = 'https://webui.invalid/web-ui'
export const caps = {
  mode: 'standard', languages_auto: true, offline_api: true, word_timestamps: false,
  speaker_labels: true, speaker_identification: false, audio_tagging: false, scene: false,
  features: { punctuation: { native: true, auxiliary: null, can_disable: false } },
  stream: { enabled: false }, defaults: { max_segment: 5 }, compat: {},
}
export const audio = { name: 'sample.wav', mimeType: 'audio/wav', buffer: Buffer.from('stub') }
const web = new URL('../../../app/web/', import.meta.url)
const versions = readFileSync(new URL('version.py', web), 'utf8')
const stamp = versions.match(/^ASSET_VERSION = "([a-f0-9]+)"/m)[1]
const uiVersion = versions.match(/^WEB_UI_VERSION = "([^"]+)"/m)[1]
const prefix = '/web-ui/assets/v/' + stamp + '/'
const render = html => html.replace('__WEB_UI_VERSION__', uiVersion).replace('__ASSET_VERSION__', stamp)
  .replaceAll('/web-ui/assets/', prefix)
const pages = { '/web-ui': 'index.html', '/web-ui/tasks': 'index.html', '/web-ui/stream': 'stream.html', '/web-ui/speakers': 'speakers.html' }

// 所有页面、资源、API 和 WS 均拦截。只读固定样本，无需服务或硬件。
export const test = base.extend({
  fixture: async ({ page }, use) => {
    const errors = []
    const fixture = { calls: [], caps: structuredClone(caps), respond: () => null }
    page.on('pageerror', error => errors.push(error.message))
    let leaked = false
    await page.context().routeWebSocket(/.*/, socket => socket.close())
    await page.context().route('**/*', async route => {
      const u = new URL(route.request().url())
      leaked ||= /(?:sample-only|legacy-fixture|credential-fixture|new-fixture-key)/.test(u.href)
      const path = u.pathname
      if (u.origin !== new URL(url).origin) return route.abort()
      fixture.calls.push(path)
      if (path in pages) {
        const body = readFileSync(new URL(pages[path], web), 'utf8')
          .replace('__HAS_EXAMPLE__', fixture.example === false ? '0' : '1')
        return route.fulfill({ body: render(body), contentType: 'text/html' })
      }
      if (path.startsWith('/web-ui/assets/')) {
        if (path.startsWith('/web-ui/assets/v/') && !path.startsWith(prefix)) return route.fulfill({ status: 404 })
        const asset = path.replace(prefix, '/web-ui/assets/')
        let body = readFileSync(new URL(asset.slice(8), web))
        if (fixture.crlfSnippets && asset.startsWith('/web-ui/assets/snippets/')) {
          body = body.toString('utf8').replace(/\r?\n/g, '\r\n')
        }
        return route.fulfill({ body,
          contentType: path.endsWith('.css') ? 'text/css' : path.endsWith('.js') ? 'text/javascript' :
            path.endsWith('.woff2') ? 'font/woff2' : path.endsWith('.wav') ? 'audio/wav' : path.endsWith('.txt') ? 'text/plain' : 'application/json' })
      }
      if (path.startsWith('/web-ui/docs')) {
        const slug = path.slice('/web-ui/docs/'.length) || 'readme'
        const en = slug === 'readme' || slug.endsWith('_en')
        const alt = slug === 'readme' ? 'readme_zh' : slug === 'readme_zh' ? 'readme' :
          en ? slug.slice(0, -3) : slug + '_en'
        const navigation = (en ? ['Home', 'Deployment guide', 'Configuration', 'Troubleshooting', 'Transcription', 'Speaker management'] :
          ['项目主页', '部署指南', '配置文档', '调优与排错', '转写', '说话人管理'])
          .map(title => '<a href="#guide">' + title + '</a>').join('')
        const article = en ? '<h1 id="guide">Qwen3-ASR Service</h1><p>Choose an audio file and review the transcript.</p>' :
          '<h1 id="guide">Qwen3-ASR 服务</h1><p>选择录音并检查转写稿。</p>'
        const home = slug === 'readme' || slug === 'readme_zh'
        const address = 'https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md'
        const snippets = home ? [address, (en ? 'Use ' : '请使用 ') + address]
          .map(text => '<pre><code class="language-text">' + text + '\n</code></pre>').join('') : ''
        const body = readFileSync(new URL('docs_template.html', web), 'utf8')
          .replace('__DOC_LANG__', en ? 'en' : 'zh').replace('__DOC_ALT_SLUG__', alt)
          .replace('__SKILL_PACKAGE__', fixture.skillPackage ? '1' : '0')
          .replace('__DOC_SKILL__', home ? fixture.skill ?? '' : '')
          .replace('__DOC_NAV__', navigation).replace('__DOC_BODY__', article + snippets + '<pre><code>curl -H "Authorization: Bearer $ASR_API_KEY" http://localhost:8765/v2/tasks</code></pre>')
        return route.fulfill({ body: render(body), contentType: 'text/html' })
      }
      const custom = await fixture.respond(path, route.request(), u)
      if (custom) return route.fulfill(custom)
      if (path === '/v2/health') return route.fulfill({ json: { status: 'ready', mode: fixture.caps.mode, capabilities: fixture.caps } })
      if (path === '/v2/capabilities') return route.fulfill({ json: fixture.caps })
      return route.fulfill({ status: 404, json: { detail: 'No fixture' } })
    })
    await use(fixture)
    expect(leaked).toBe(false)
    expect(errors).toEqual([])
  },
})
export { expect }
