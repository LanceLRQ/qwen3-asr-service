import './common.js'

const { docLink, locale, setLang, langChosen, tr, mountApp } = window.AsrCommon
const { docLang, docAlt } = document.body.dataset
// 复用当前语言 README 的两段纯文本，离线全文来自随包的 SKILL.md。
const snippets = Array.from(document.querySelectorAll('.markdown-body pre code.language-text'), el => el.textContent.trim())
const skillUrl = snippets.find(text => text.startsWith('https://') && text.endsWith('/skills/qwen3-asr-service/SKILL.md'))
const skillPrompt = skillUrl && snippets.find(text => text !== skillUrl && text.includes(skillUrl))
const skillText = document.getElementById('project-skill').content.textContent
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
  const agent = ['#' + encodeURIComponent('交给-ai-agent'), '#use-an-ai-agent']
  link.hash = agent.includes(location.hash) ? agent[locale.value === 'zh' ? 0 : 1] :
    topic ? (locale.value === 'zh' ? topic[0] : topic[2]) : location.hash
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
      const { ref, computed, onMounted, onBeforeUnmount, nextTick } = Vue
      const hash = ref(location.hash)
      const panel = computed(() => !home || (hash.value && hash.value !== '#examples') ? 'article' :
        hash.value === '#examples' ? 'examples' : 'start')
      const pages = [
        ['start', '#', tr('快速帮助', 'Quick help')],
        ['examples', '#examples', tr('接入示例', 'Examples')],
        ['article', '#project', tr('项目说明', 'Overview')],
      ]
      const endpoints = [
        [tr('文件转写', 'Transcribe a file'), 'POST', '/v2/asr', 'transcription'],
        [tr('查询任务', 'Get a task'), 'GET', '/v2/tasks/{task_id}', 'tasks'],
        [tr('实时转写', 'Live transcription'), 'WS', '/v2/asr/stream', 'transcription', '实时转写', 'real-time-transcription'],
        [tr('声音事件', 'Sound events'), 'POST', '/v2/audio/tag', 'transcription', '音频标注', 'audio-tagging'],
      ]
      const source = ref('file')
      const skillFields = [
        ['url', tr('地址', 'URL'), skillUrl],
        ['prompt', tr('指令', 'Prompt'), skillPrompt],
        ['text', tr('全文', 'Full text'), skillText],
      ].filter(([, , value]) => value)
      const packaged = document.body.dataset.skillPackage === '1'
      const skillMode = ref('url')
      const purpose = ref('install')
      const requests = [
        ['install', tr('安装与验收', 'Install and verify'), skillPrompt],
        ['batch', tr('批量转写', 'Batch transcription'), tr(
          '预览指定目录的录音，再逐个转写，区分说话人。续查已有任务，导出 TXT、SRT 和批次报告。',
          'Preview my recording folder, then transcribe with speaker labels. Resume existing tasks and export TXT, SRT and a batch report.')],
        ['speakers', tr('声纹管理', 'Voiceprints'), tr(
          '列出自动登记且还未命名的声纹和样本数量。只读，不登记、不改名、不删除。',
          'List unnamed auto-enrolled voiceprints and their sample counts. Do not enroll, rename or delete anyone.')],
        ['events', tr('声音事件', 'Sound events'), tr(
          '找出录音里的掌声和笑声，导出时间、置信度和总时长。无需转写。',
          'Locate applause and laughter. Export timestamps, confidence and total duration. Skip speech transcription.')],
        ['video', tr('视频字幕', 'Video subtitles'), tr(
          '检查视频音轨，多音轨时先让我选择。仅上传提取的音频，保留时间偏移，生成 SRT 和 VTT，保留原视频。',
          'Inspect the video and let me choose if it has multiple audio tracks. Upload only the extracted audio. Preserve its offset and the original video. Export SRT and VTT.')],
        ['history', tr('历史任务', 'Task history'), tr(
          '查找昨天失败的任务，按原因汇总并列出可以重试的文件。先不要重新提交或删除。',
          'Find yesterday’s failed tasks, summarize causes and list files available to retry. Do not resubmit or delete them.')],
      ]
      const skill = computed(() => skillFields.find(([id]) => id === skillMode.value))
      const skillContent = computed(() => {
        if (skill.value?.[0] !== 'prompt' || purpose.value === 'install') return skill.value?.[2]
        const instruction = requests.find(([id]) => id === purpose.value)[2]
        return tr('用 $qwen3-asr-service 连接我指定的已有服务。', 'Use $qwen3-asr-service with my existing server. ') + instruction
      })
      const skillInput = ref(null)
      const copied = ref('')
      let copyTimer
      async function copySkill() {
        const input = skillInput.value
        const value = input.value
        const clipboard = navigator.clipboard
        let ok = clipboard && await clipboard.writeText(value).then(() => true, () => false)
        if (input !== skillInput.value || input.value !== value) return
        if (!ok) {
          input.focus({ preventScroll: true })
          input.select()
          if (!clipboard) ok = document.execCommand?.('copy')
        }
        clearTimeout(copyTimer)
        copied.value = ok ? tr('已复制', 'Copied') : tr('请手动复制选中的内容。', 'Copy the selection manually.')
        if (ok) copyTimer = setTimeout(() => { copied.value = '' }, 2200)
      }
      const content = ref(null)
      const directory = ref(null)
      const chapters = ref([])
      const query = ref('')
      const empty = ref(false)
      const compact = matchMedia('(max-width: 960px)')
      const mobile = ref(compact.matches)
      function layout() {
        mobile.value = compact.matches
        query.value = ''
      }
      function search() {
        const term = query.value.trim().toLocaleLowerCase()
        const links = directory.value.querySelectorAll('a')
        for (const link of links) link.hidden = !link.textContent.toLocaleLowerCase().includes(term)
        empty.value = !Array.from(links).some(link => !link.hidden)
      }
      function jump(anchor) {
        if (hash.value === anchor) locate()
        else location.hash = anchor
      }
      function locate() {
        hash.value = location.hash
        nextTick(() => {
          const target = content.value.querySelector(':target')
          if (target) target.scrollIntoView()
          else if (panel.value !== 'article' || !hash.value || hash.value === '#project') content.value.scrollTop = 0
        })
      }
      onMounted(() => {
        chapters.value = Array.from(content.value.querySelectorAll('h2[id],h3[id]'), heading => ({
          hash: '#' + encodeURIComponent(heading.id), label: heading.textContent,
        }))
        compact.addEventListener('change', layout)
        window.addEventListener('hashchange', locate)
        locate()
      })
      onBeforeUnmount(() => {
        clearTimeout(copyTimer)
        compact.removeEventListener('change', layout)
        window.removeEventListener('hashchange', locate)
      })
      return { tr, topics, docLink, home, panel, pages, endpoints, source, content, directory, mobile, jump, query, empty, search, chapters, hash,
        skillUrl, skillFields, skillMode, skill, skillInput, copySkill, copied, packaged, requests, purpose, skillContent }
    },
    template: `
      <div class="docs-layout">
        <main class="docs-content">
          <header class="docs-heading spread">
            <h1 v-if="home">{{ tr('帮助与接入', 'Help & integration') }}</h1>
            <a v-else class="btn quiet" :href="docLink('readme')"><a-icon name="back"></a-icon>{{ tr('快速帮助', 'Quick help') }}</a>
            <button v-if="mobile" class="btn docs-menu" @click="directory.showModal()" aria-haspopup="dialog">
              <a-icon name="list"></a-icon>{{ tr('目录', 'Docs') }}</button>
          </header>
          <div v-if="home || chapters.length" class="docs-tools spread">
            <nav v-if="home" class="help-tabs actions" :aria-label="tr('帮助与接入', 'Help & integration')">
              <a v-for="[id, url, name] in pages" :key="id" :href="url" :aria-current="panel === id ? 'page' : null">{{ name }}</a>
            </nav>
            <select class="field" v-if="panel === 'article' && chapters.length" :aria-label="tr('跳转章节', 'Jump to section')"
              :value="chapters.some(c => c.hash === hash) ? hash : ''" @change="jump($event.target.value)">
              <option disabled value="">{{ tr('跳转章节', 'Jump to section') }}</option>
              <option v-for="item in chapters" :key="item.hash" :value="item.hash">{{ item.label }}</option>
            </select>
          </div>
          <div ref="content" class="docs-scroll">
            <section v-if="home && panel !== 'examples' && skill" class="help-skill" aria-label="Agent Skill">
              <div class="spread">
                <h2><a :href="skillUrl" target="_blank" rel="noopener noreferrer">Agent Skill <a-icon name="arrow"></a-icon></a></h2>
                <div class="json-mode" role="group" :aria-label="tr('选择复制内容', 'Choose what to copy')">
                  <button v-for="[id, label] in skillFields" :key="id" :aria-pressed="skillMode === id"
                    @click="skillMode = id; copied = ''">{{ label }}</button>
                </div>
                <button class="btn" @click="copySkill" :aria-label="tr('复制', 'Copy ') + skill[1]">
                  <a-icon name="copy"></a-icon>{{ tr('复制', 'Copy') }}
                </button>
              </div>
              <select v-if="skillMode === 'prompt'" class="field" v-model="purpose" @change="copied = ''"
                :aria-label="tr('指令用途', 'Prompt for')">
                <option v-for="[id, label] in requests" :key="id" :value="id">{{ label }}</option>
              </select>
              <textarea readonly class="field" ref="skillInput" :key="skillMode" :aria-label="'Agent Skill · ' + skill[1]"
                :rows="skillMode === 'url' ? (mobile ? 4 : 2) : skillMode === 'prompt' ? 5 : 10" :value="skillContent"></textarea>
              <div v-if="packaged" class="actions">
                <a :href="docLink('skill')">{{ tr('日常使用指南', 'Usage guide') }}</a>
                <a href="/web-ui/skill.zip" download="qwen3-asr-service.zip">{{ tr('下载完整 Skill（ZIP）', 'Download skill (ZIP)') }}</a>
              </div>
              <span role="status" class="note">{{ copied }}</span>
            </section>
            <div v-if="panel === 'start'" class="help-start">
              <section>
                <div class="spread">
                  <h2>{{ tr('转写指南', 'Transcription guide') }}</h2>
                  <a class="btn primary" href="/web-ui"><a-icon name="offline"></a-icon>{{ tr('文件转写', 'Transcribe') }}</a>
                </div>
                <nav class="help-topics" :aria-label="tr('快速帮助', 'Quick help')">
                  <a v-for="([zh, en, anchor], index) in topics" :key="anchor" :href="docLink('webui') + '#' + tr(zh, anchor)">
                    <a-icon :name="['play','history','mic','api'][index]" size="18"></a-icon>
                    <span>{{ tr(zh, en) }}</span><a-icon name="arrow"></a-icon>
                  </a>
                </nav>
              </section>
              <section>
                <div class="spread">
                  <h2>{{ tr('常用接口', 'Common endpoints') }}</h2>
                  <a class="btn quiet" :href="docLink('api/v2')">API v2 <a-icon name="arrow"></a-icon></a>
                </div>
                <a class="endpoint" v-for="[label, method, path, slug, zh, en] in endpoints" :key="path"
                  :href="docLink('api/v2/' + slug) + (zh ? '#' + tr(zh, en) : '')">
                  <strong>{{ method }}</strong><code>{{ path }}</code><span>{{ label }}</span><a-icon name="arrow"></a-icon>
                </a>
              </section>
              <nav class="guide-links actions">
                <a class="btn" :href="docLink('deployment') + '#web-ui'"><a-icon name="chip"></a-icon>{{ tr('部署', 'Deployment') }}</a>
                <a class="btn" :href="docLink('configuration')"><a-icon name="sliders"></a-icon>{{ tr('配置', 'Configuration') }}</a>
                <a class="btn" :href="docLink('troubleshooting')">{{ tr('调优与排错', 'Troubleshooting') }}</a>
              </nav>
            </div>
            <div v-else-if="panel === 'examples'" class="help-examples">
              <label class="actions">{{ tr('接入方式', 'Use case') }}
                <select class="field" v-model="source">
                  <option value="file">{{ tr('文件转写', 'File transcription') }}</option>
                  <option value="live">{{ tr('实时转写', 'Live transcription') }}</option>
                  <option value="events">{{ tr('声音事件', 'Sound events') }}</option>
                </select>
              </label>
              <tool-panel kind="examples" :key="source" :source="source" open></tool-panel>
            </div>
            <div v-show="panel === 'article'"><slot></slot></div>
          </div>
        </main>
        <component :is="mobile ? 'dialog' : 'aside'" class="docs-index" ref="directory" aria-labelledby="docs-title"
          @click.self="mobile && directory.close()">
          <header class="spread">
            <h2 id="docs-title">{{ tr('文档目录', 'Documentation') }}</h2>
            <button v-if="mobile" class="iconbtn" :aria-label="tr('关闭', 'Close')" @click="directory.close()"><a-icon name="close"></a-icon></button>
          </header>
          <div class="reader-search actions">
            <a-icon name="search"></a-icon>
            <input type="search" class="field" v-model="query" @input="search" :aria-label="tr('搜索文档标题', 'Find a document')"
              :placeholder="tr('搜索文档标题', 'Find a document')">
          </div>
          <p v-if="empty && query" role="status" class="note">{{ tr('没有匹配的文档', 'No matching documents') }}</p>
          <slot name="navigation"></slot>
        </component>
      </div>`,
  })
}
