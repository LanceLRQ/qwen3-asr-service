// 枚举允许复制的字段，即使旧服务回传额外的任务、目录、上游或凭据也不参与拼装。
const { service, tr, docLink, openKey } = window.AsrCommon
const { ref, computed, watch } = Vue
const version = /^(?:v?\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?|dev)$/

function diagnosticData() {
  const { health, caps, failures, checkedAt } = service
  const { webVersion, assetVersion } = document.documentElement.dataset
  const report = {}
  if (version.test(webVersion)) report.web_ui = webVersion
  if (/^[0-9a-f]{16}$/.test(assetVersion)) report.assets = assetVersion
  if (typeof health?.version === 'string' && version.test(health.version)) report.service = health.version
  const mode = caps?.mode || health?.mode
  if (['standard', 'remote', 'vllm'].includes(mode)) report.mode = mode
  for (const key of ['offline_api', 'word_timestamps', 'speaker_labels', 'speaker_identification', 'audio_tagging', 'scene']) {
    if (typeof caps?.[key] === 'boolean') report[key] = caps[key]
  }
  for (const key of ['enabled', 'partial_results', 'word_timestamps', 'speaker_labels', 'speaker_identification']) {
    if (typeof caps?.stream?.[key] === 'boolean') report['stream_' + key] = caps.stream[key]
  }
  for (const key of ['openai', 'dashscope', 'realtime']) {
    if (typeof caps?.compat?.[key] === 'boolean') report['compat_' + key] = caps.compat[key]
  }
  if (checkedAt) report.checked_at = checkedAt
  if (failures.length) report.errors = [...failures]
  return JSON.stringify(report, null, 2)
}

export default {
  inheritAttrs: false,
  setup() {
    const data = computed(diagnosticData)
    const notice = ref(''), preview = ref(null)
    const microphone = !!(window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode)
    const actions = computed(() => {
      const hints = []
      if (!service.health) hints.push(tr('未连上服务。检查同源 /v2/ 代理，恢复后重新检查。', 'Service unreachable. Check the /v2/ proxy and retry.'))
      else if (service.health.status !== 'ready') hints.push(tr('服务尚未就绪，请稍后重新检查。', 'The service is not ready. Check again shortly.'))
      if (service.auth === 'denied') hints.push(tr('访问被拒绝，请更新 API Key。', 'Access denied. Update your API key.'))
      if (service.caps?.stream?.enabled === false) hints.push(tr('实时未启用。可使用文件转写，或请管理员检查实时开关。', 'Live mode is off. Use files or ask the administrator to check streaming.'))
      if (service.caps?.word_timestamps === false) hints.push(tr('未提供词时间。可按句校对，管理员可核对对齐能力。', 'Word timing unavailable. Review segments or check alignment support.'))
      if (service.failures.some(code => ['UPSTREAM', 'HTTP_502', 'HTTP_504'].includes(code))) {
        hints.push(tr('最近有上游请求失败。请核对网关日志和远端服务状态。', 'An upstream request failed. Check gateway logs and the remote service.'))
      }
      if (!microphone || service.failures.includes('MICROPHONE')) hints.push(tr('录音受限。检查 HTTPS、站点权限和输入设备，也可使用文件模拟。', 'Check HTTPS, microphone permissions and devices, or simulate with a file.'))
      return hints
    })
    watch(data, () => { notice.value = '' })
    async function copy() {
      try {
        await navigator.clipboard.writeText(data.value)
        notice.value = tr('已复制诊断', 'Diagnostics copied')
      } catch {
        preview.value?.focus()
        preview.value?.select()
        notice.value = tr('请手动复制选中的内容。', 'Copy the selected text manually.')
      }
    }
    let attempts = 0
    async function save() {
      try {
        const { downloadFile } = await (attempts ?
          import('./export.js?retry=' + attempts) : import('./export.js'))
        downloadFile('webui-diagnostics.json', data.value, 'json')
        notice.value = ''
      } catch {
        attempts++
        notice.value = tr('下载失败，请重试或复制诊断。', 'Download failed. Retry or copy the diagnostics.')
      }
    }
    return { service, tr, data, docLink, openKey, actions, notice, copy, preview, save }
  },
  template: `
    <div class="diagnostics">
      <p v-for="hint in actions" :key="hint" class="note">{{ hint }}</p>
      <div class="actions">
        <button v-if="service.auth === 'denied'" class="btn" @click="openKey">{{ tr('更新密钥', 'Update key') }}</button>
        <a :href="docLink('configuration')">{{ tr('配置', 'Configuration') }}</a>
        <a :href="docLink('troubleshooting')">{{ tr('故障排查', 'Troubleshooting') }}</a>
      </div>
      <p>{{ tr('本页最近失败', 'Recent failures on this page') }} · {{ service.failures.join(' · ') || tr('无', 'None') }}</p>
      <textarea id="diagnostic-json" class="field" readonly :value="data" rows="8" ref="preview" spellcheck="false"
        :aria-label="tr('诊断内容', 'Diagnostic report')"></textarea>
      <div class="actions">
        <button id="copy-diagnostics" class="btn" @click="copy">{{ tr('复制诊断', 'Copy diagnostics') }}</button>
        <button id="save-diagnostics" class="btn" @click="save">{{ tr('下载 JSON', 'Save JSON') }}</button>
      </div>
      <p role="status" v-if="notice">{{ notice }}</p>
    </div>`,
}
