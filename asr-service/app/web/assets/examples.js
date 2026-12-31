// 示例仅使用前端在提交时冻结的选项，不读取任务正文、文件名、凭据或上游地址。
const { computed, ref, watch, onBeforeUnmount } = Vue
const { tr, service, docLink } = window.AsrCommon

const allowed = new Set([
  'language', 'scene_preset', 'diarize', 'with_punc', 'with_words', 'with_itn', 'max_segment', 'with_scene',
  'identify_speakers', 'return_speaker_id', 'speaker_id_threshold', 'speaker_id_margin',
  'noise_filter', 'energy_floor_dbfs', 'snr_min_db', 'max_end_silence_ms', 'max_segment_sec', 'chunk_size_sec',
  'speaker_min_seg_ms', 'speaker_max', 'speaker_threshold',
])

function snippet(source, format, route, entries) {
  if (format === 'curl') {
    // --form-string 令 @、< 和 ; 保持字面含义。单引号按 Bash 规则逐段转义。
    const fields = entries.map(([key, value]) =>
      "  --form-string '" + key + '=' + String(value).replaceAll("'", "'\"'\"'") + "'").join('\n')
    if (route !== 'asr') source = source.split('# Poll task')[0] + 'jq . <<< "$post"\n'
    return source.replace('route=asr', 'route=' + route).replace('  # Form fields', () => fields)
  }
  const options = Object.fromEntries(entries.map(([key, value]) =>
    [key, format === 'ws' ? value : String(value)]))
  // 双层 JSON 引用生成 Python 字符串，禁止把用户文本作为模板或表达式处理。
  const literal = JSON.stringify(JSON.stringify(options))
  if (route !== 'asr') source = source.replace(/    # Poll task[\s\S]+?    # Print result\n/, '')
  return source.replace('route = "asr"', 'route = "' + route + '"')
    .replace('json.loads("{}")', () => 'json.loads(' + literal + ')')
}

export default {
  props: { source: String, options: Object },
  setup(props) {
    const live = props.source === 'live'
    const tag = props.source === 'events'
    const sync = ref(false)
    const format = ref(live ? 'ws' : 'curl')
    const route = computed(() => live ? 'asr/stream' : tag ? 'audio/tag' : sync.value ? 'asr/sync' : 'asr')
    const customPreset = props.options?.scene_preset != null &&
      !['balanced', 'live', 'music'].includes(props.options.scene_preset)
    const entries = Object.entries(props.options || {}).filter(([key, value]) => {
      if (!allowed.has(key)) return false
      if (key === 'scene_preset') return !customPreset
      if (key === 'language') return typeof value === 'string'
      return typeof value === 'boolean' || Number.isFinite(value)
    })
    const template = ref(''), failed = ref(false), copyState = ref('')
    const code = computed(() => template.value && snippet(template.value, format.value, route.value, entries))
    const input = ref(null)
    let request
    async function load() {
      request?.abort()
      const controller = request = new AbortController()
      template.value = copyState.value = ''
      failed.value = false
      const file = { curl: 'curl.sh.txt', python: 'http.py.txt', ws: 'stream.py.txt' }[format.value]
      const timeout = setTimeout(() => controller.abort(), 10000)
      try {
        const response = await fetch(new URL('./snippets/' + file, import.meta.url), { signal: controller.signal })
        if (!response.ok) throw new Error('Unavailable')
        const text = (await response.text()).replace(/\r\n?/g, '\n')
        if (!text.includes(file === 'curl.sh.txt' ? '# Form fields' : 'json.loads("{}")')) throw new Error('Wrong asset')
        if (request === controller) template.value = text
      } catch {
        if (request === controller) failed.value = true
      } finally {
        clearTimeout(timeout)
      }
    }
    function cancel() {
      request?.abort()
      request = null
    }
    function resume(event) {
      if (event.persisted && !template.value && !failed.value) load()
    }
    watch(format, load, { immediate: true })
    watch(code, () => { copyState.value = '' })
    window.addEventListener('pagehide', cancel)
    window.addEventListener('pageshow', resume)
    onBeforeUnmount(() => {
      window.removeEventListener('pagehide', cancel)
      window.removeEventListener('pageshow', resume)
      cancel()
    })
    async function copy() {
      const text = code.value
      try {
        await navigator.clipboard.writeText(text)
        if (text === code.value) copyState.value = tr('已复制', 'Copied')
      } catch {
        if (text !== code.value) return
        input.value?.focus()
        input.value?.select()
        copyState.value = tr('请手动复制选中的内容。', 'Copy the selected text manually.')
      }
    }
    return { tr, service, docLink, customPreset, live, tag, sync, route, format, code, failed, load, copy, copyState, input }
  },
  template: `
    <div class="examples stack">
      <div class="spread">
        <strong>{{ live ? 'WS' : 'POST' }} /v2/{{ route }}</strong>
        <div v-if="!live" class="actions">
          <label v-if="!tag"><input id="sync-example" type="checkbox" v-model="sync"> {{ tr('改用同步', 'Use sync') }}</label>
          <select class="field" v-model="format" :aria-label="tr('示例语言', 'Example language')">
            <option value="curl">cURL · Bash + jq</option>
            <option value="python">Python · httpx</option>
          </select>
        </div>
      </div>
      <p v-if="!options" class="note">{{ tr('通用示例，未保存原参数。', 'Generic example. No request snapshot is available.') }}</p>
      <p v-if="customPreset" class="note">{{ tr('自定义场景名未写入示例，请核实后补充。', 'Review and add the custom scene preset separately.') }}</p>
      <p v-if="options?.context || options?.hotwords" class="note">{{ tr('示例已省略场景提示和热词，请按需补充。', 'The example omits context and hotwords. Add them as needed.') }}</p>
      <p v-if="options?.identify_speakers" class="notice">{{ tr('示例含声纹匹配，可能自动登记。再次提交前请确认授权。', 'Voiceprint matching may auto-enroll speakers. Check consent before sending audio again.') }}</p>
      <button v-if="failed" class="btn" @click="load">{{ tr('重试读取示例', 'Retry loading example') }}</button>
      <template v-else-if="code">
        <textarea id="request-code" class="field" rows="10" wrap="off" spellcheck="false" ref="input" readonly :value="code"
          :aria-label="tr('接入代码', 'Integration code')"></textarea>
        <div class="actions">
          <button class="btn" id="copy-code" @click="copy">{{ tr('复制代码', 'Copy code') }}</button>
          <span role="status">{{ copyState }}</span>
          <a :href="docLink('api/v2/transcription')">{{ tr('协议文档', 'Protocol') }}</a>
        </div>
      </template>
      <p v-else role="status">{{ tr('正在读取示例…', 'Loading example…') }}</p>
      <details class="example-help">
        <summary>{{ tr('运行说明与兼容接口', 'Usage and compatible APIs') }}</summary>
        <p v-if="live">{{ tr('Python 3.11+ 和 websockets 16，使用 16 kHz 单声道 PCM16 WAV。只输出定稿，等待正常结束。', 'Python 3.11+ and websockets 16. Use a mono 16 kHz PCM16 WAV. Print finals and wait for a normal close.') }}</p>
        <p v-else-if="tag">{{ tr('只标注声音事件，无转写任务或历史。', 'Sound events only. No task or transcript history.') }}</p>
        <p v-else>{{ sync ? tr('同步返回结果，没有任务号或历史。', 'Synchronous result. No task ID or history.') :
          tr('提交一次，按任务号查询到终态。', 'Submit once and poll the task ID until it finishes.') }}</p>
        <p class="note">{{ tr('用 ASR_URL 指定服务根地址，ASR_AUDIO 指定音频路径。需要鉴权时设置 ASR_API_KEY。', 'Set ASR_URL to the service origin, ASR_AUDIO to the file path and ASR_API_KEY if authentication is required.') }}</p>
        <p v-if="!live && !tag" class="note">{{ tr('HTTP 客户端连接已运行的服务。Python 的 open_offline 会在调用进程内加载模型。', 'HTTP clients use an existing service. Python open_offline loads models in the caller process.') }}
          <a :href="docLink('development')">{{ tr('开发指南', 'Development') }}</a></p>
        <p v-if="service.caps?.compat?.openai === true" class="note"><a :href="docLink('api/compat/openai')">OpenAI</a>
          · {{ tr('转写返回 text 或 verbose_json，不能直接按原生任务号读取。', 'Transcription returns text or verbose_json, not a native task ID.') }}</p>
        <p v-if="service.caps?.compat?.dashscope === true" class="note"><a :href="docLink('api/compat/dashscope')">DashScope</a>
          · {{ tr('文件模式使用 output.task_id 和 output.task_status，按兼容接口取结果。', 'File mode uses output.task_id and output.task_status with its own result endpoint.') }}</p>
      </details>
    </div>`,
}
