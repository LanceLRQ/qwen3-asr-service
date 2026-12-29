import './common.js'

const { docLink, locale, setLang, langChosen, tr, mountApp } = window.AsrCommon
const { docLang, docAlt } = document.body.dataset
const topics = [
  ['第一次转写', 'First transcription', 'first-transcription'],
  ['为什么没有词时间', 'Why are word timestamps missing?', 'why-are-word-timestamps-missing'],
  ['实时为什么停顿后才出字', 'Why does text appear after a pause?', 'why-does-text-appear-after-a-pause'],
  ['如何接入', 'API integration', 'api-integration'],
]
function alternate() {
  const link = new URL('/web-ui/docs/' + docAlt, location.origin)
  const topic = topics.find(([zh, , en]) => [zh, en].some(name =>
    location.hash === '#' + encodeURIComponent(name)))
  link.hash = topic ? (locale.value === 'zh' ? topic[0] : topic[2]) : location.hash
  return link.href
}

// 宿主在中性入口默认返回英文 README，不能用它覆盖已选择的语言。
if (docLang !== locale.value && docAlt && (location.pathname === '/web-ui/docs' || !langChosen())) {
  location.replace(alternate())
} else {
  if (docLang !== locale.value) setLang(docLang)
  Vue.watch(locale, value => { if (value !== docLang && docAlt) location.assign(alternate()) })
  mountApp({
    setup() {
      const home = /\/docs(?:\/readme(?:_zh)?)?\/?$/.test(location.pathname)
      return { topics, tr, docLink, home }
    },
    template: `
      <section v-if="home" class="help-start stack">
        <h2 class="panel-title"><a-icon name="docs" size="18"></a-icon>{{ tr('快速帮助', 'Quick help') }}</h2>
        <nav class="help-topics" :aria-label="tr('快速帮助', 'Quick help')">
          <a v-for="[zh, en, hash] in topics" :key="hash" :href="docLink('webui') + '#' + tr(zh, hash)">
            {{ tr(zh, en) }} <a-icon name="arrow"></a-icon>
          </a>
        </nav>
        <div class="actions">
          <a class="btn primary" href="/web-ui">{{ tr('文件转写', 'Transcribe') }}</a>
          <a class="btn quiet" :href="docLink('deployment') + '#web-ui'">{{ tr('部署', 'Deployment') }}</a>
          <a class="btn quiet" :href="docLink('configuration')">{{ tr('配置', 'Configuration') }}</a>
        </div>
        <tool-panel kind="examples" source="file"></tool-panel>
      </section>`,
  })
}
