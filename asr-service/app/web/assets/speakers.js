import './common.js'

const { computed, ref, watch, nextTick, onBeforeUnmount } = Vue
const { tr, locale, docLink, apiKey, service, ready, request, loadPolicy, openKey, refreshService, fmtDate, mountApp } = window.AsrCommon

// 错误可能带有解码器日志、路径或鉴权信息，只映射公开原因。
function problem({ status, detail }) {
  if (status === 401) return 'unauthorized'
  if (status === 503 && detail === 'speaker_db_disabled') return 'disabled'
  if (status === 503 && detail === 'model_tag_mismatch') return 'mismatch'
  if (status === 404) return 'missing'
  if (status === 413) return 'size'
  if (typeof detail === 'string') {
    if (/样本数超过模板上限|模板数已达上限/.test(detail)) return 'limit'
    if (status === 400) {
      if (/有效语音不足|时长不足/.test(detail)) return 'short'
      if (/多个说话人|多说话人/.test(detail)) return 'multiple'
      if (/格式|解码/.test(detail)) return 'format'
    }
  }
  return status === 400 || status === 422 ? 'invalid' : 'failed'
}

mountApp({
  setup() {
    watch(locale, () => {
      document.title = tr('说话人管理', 'Speaker Management') + ' - Qwen3-ASR Service'
    }, { immediate: true })
    const library = ref({})
    const query = ref('')
    const source = ref('')
    const detail = ref(null)
    const sheet = ref(null)
    const draft = ref(null)
    const result = ref(null)
    const feedback = ref(null)
    const mismatch = ref(false)
    const canUpload = computed(() => service.caps?.speaker_identification === true && !mismatch.value)
    const access = computed(() => {
      if (service.checking) return 'loading'
      if (!apiKey.value) return 'key'
      if (service.auth === 'denied') return 'unauthorized'
      if (!ready.value) return 'offline'
      return library.value.error || (library.value.pending ? 'loading' : '')
    })
    const rows = computed(() => {
      const text = query.value.trim().toLowerCase()
      return (library.value.rows || []).filter(row => (!source.value || row.source === source.value)
        && [row.name, row.note, row.id].some(value => value?.toLowerCase().includes(text)))
    })
    const messages = computed(() => ({
      loading: tr('正在读取说话人库…', 'Loading speaker library…'),
      offline: tr('服务尚未就绪，请检查连接后刷新。', 'Service unavailable. Check the connection and refresh.'),
      key: tr('需要 API Key 才能访问说话人库。', 'An API key is required to access the speaker library.'),
      unauthorized: tr('鉴权失败（401），请核对 API Key。', 'Authentication failed (401). Check your API key.'),
      disabled: tr('声纹库未启用。请联系管理员启用声纹库并配置鉴权。', 'Speaker library disabled. Ask the administrator to enable it and configure authentication.'),
      mismatch: tr('声纹模型版本不一致。请联系管理员恢复兼容的模型。', 'Voiceprint model mismatch. Ask the administrator to restore a compatible model.'),
      restricted: tr('登记、追加和匹配不可用，仍可查看、改名和删除。', 'Enrollment, uploads and matching are unavailable. You can still view, rename and delete.'),
      short: tr('有效语音不足，请换用人声更长的清晰录音。', 'Too little speech. Choose a longer, clearer recording.'),
      multiple: tr('检测到多个说话人，请只保留同一人的声音。', 'Multiple speakers detected. Use recordings of one person only.'),
      format: tr('音频格式不支持或无法解码，请换用可播放的 WAV、MP3 或 FLAC。', 'Unsupported or unreadable audio. Try a playable WAV, MP3 or FLAC file.'),
      limit: tr('模板数量超过上限，请减少样本或查看已有模板。', 'Template limit reached. Use fewer samples or review existing templates.'),
      size: tr('文件过大，请选择较小的录音。', 'File too large. Choose a smaller recording.'),
      missing: tr('找不到说话人或模板，请刷新列表。', 'Speaker or template not found. Refresh the list.'),
      invalid: tr('服务未接受请求，请检查输入后重试。', 'Request rejected. Check the input and retry.'),
      failed: tr('请求失败，请检查服务后重试。', 'Request failed. Check the service and try again.'),
      uncertain: tr('无法确认操作结果，请先刷新列表核对，避免重复提交。', 'Outcome unknown. Refresh and check the library before trying again.'),
    }))
    const labels = computed(() => ({
      enroll: tr('登记到库', 'Enroll speaker'), identify: tr('匹配声纹库', 'Match voiceprint'),
      edit: tr('改名 / 备注', 'Rename / Note'), append: tr('追加模板', 'Add template'),
      remove: tr('删除说话人', 'Delete speaker'), drop: tr('删除模板', 'Delete template'),
    }))
    const flag = value => value == null ? tr('未知', 'Unknown') : value ? tr('开', 'On') : tr('关', 'Off')
    const retention = computed(() => {
      const keep = service.policy?.speaker_store_audio
      if (keep == null) return tr('样本留存策略未知，服务可能长期保存音频。', 'Audio retention unknown. The service may keep your recordings.')
      return keep ? tr('服务会保留登记和追加的音频。', 'The service keeps enrollment and additional recordings.')
        : tr('服务不保留登记和追加的音频。', 'The service does not keep enrollment or additional recordings.')
    })

    function closeDetail() {
      detail.value?.pending?.abort()
      detail.value = null
    }
    function dismiss() {
      if (draft.value?.pending) {
        draft.value.pending.abort()
        if (draft.value.kind !== 'identify') {
          result.value = { kind: 'uncertain' }
          nextTick(() => feedback.value?.focus())
        }
      }
      sheet.value?.close()
      draft.value = null
    }
    function reset() {
      library.value.pending?.abort()
      library.value = {}
      closeDetail()
      dismiss()
      query.value = source.value = ''
      result.value = null
      mismatch.value = false
    }
    async function send(state, path, init = {}) {
      const controller = state.pending = new AbortController()
      state.error = ''
      try {
        const data = await request(path, { ...init, signal: controller.signal })
        if (!controller.signal.aborted) return data
      } catch (error) {
        if (controller.signal.aborted) return
        state.error = problem(error)
        if (state.error === 'disabled') {
          reset()
          library.value.error = 'disabled'
        } else if (state.error === 'mismatch') {
          mismatch.value = true
          state.pending = null
          dismiss()
        } else if (state.error === 'failed' && init.method && state.kind !== 'identify') {
          state.error = 'uncertain'
        }
      } finally {
        state.pending = null
      }
    }
    async function load() {
      closeDetail()
      const data = await send(library.value, 'speakers')
      if (!data) return
      library.value.rows = data.speakers
      if (service.caps?.task_history?.policy) loadPolicy()
    }
    watch([() => service.credentialChange, () => service.checking, () => service.auth === 'denied'], () => {
      reset()
      if (!access.value) load()
    }, { immediate: true })
    watch([query, source], closeDetail)
    function resume(event) { if (event.persisted) refreshService() }
    window.addEventListener('pagehide', reset)
    window.addEventListener('pageshow', resume)
    onBeforeUnmount(() => {
      reset()
      window.removeEventListener('pagehide', reset)
      window.removeEventListener('pageshow', resume)
    })

    async function showDetail(row) {
      closeDetail()
      detail.value = { id: row.id }
      const data = await send(detail.value, 'speakers/' + encodeURIComponent(row.id))
      if (!data) return
      if (data.id !== row.id) { detail.value.error = 'failed'; return }
      detail.value.info = data
      row.template_count = data.templates?.length ?? row.template_count
      row.name = data.name
      row.note = data.note
    }

    // 每次打开独立表单。关闭、切换身份或重新检查服务时一并释放授权、文件和目标。
    async function open(kind, row, template) {
      if (detail.value?.pending) closeDetail()
      result.value = null
      draft.value = {
        kind, row, template, name: row?.name || '', note: row?.note || '', consent: false, files: [],
        upload: ['enroll', 'identify', 'append'].includes(kind),
        destructive: kind === 'remove' || kind === 'drop',
      }
      await nextTick()
      if (draft.value) sheet.value.showModal()
    }
    const allowed = computed(() => {
      const form = draft.value
      if (!form || form.pending || access.value || form.error === 'uncertain' || form.error === 'missing') return false
      if (['edit', 'enroll'].includes(form.kind) && !form.name.trim()) return false
      if (!form.upload) return true
      return canUpload.value && form.files.length > 0 && (form.kind === 'identify' || form.consent)
    })
    async function submit() {
      if (!allowed.value) return
      const form = draft.value
      const { kind, row, template } = form
      const name = form.name.trim(), note = form.note.trim()
      let path = row ? 'speakers/' + encodeURIComponent(row.id) : 'speakers'
      let init
      if (form.upload) {
        const body = new FormData()
        if (kind === 'enroll') {
          body.set('name', name)
          if (note) body.set('note', note)
          body.set('consent', 'true')
          for (const file of form.files) body.append('files', file)
        } else {
          path += kind === 'append' ? '/templates' : '/identify'
          body.set('file', form.files[0])
        }
        init = { method: 'POST', body }
      } else if (kind === 'edit') {
        // PATCH 中 null 表示不更新，清空备注需提交空字符串。
        init = { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, note }) }
      } else {
        if (kind === 'drop') path += '/templates/' + template.id
        init = { method: 'DELETE' }
      }
      form.consent = false
      const data = await send(form, path, init)
      if (!data || form !== draft.value) return
      dismiss()
      result.value = { kind, data, name: data.name || row?.name, id: data.speaker_id || row?.id }
      if (kind === 'append' || kind === 'drop') {
        row.template_count = data.templates ?? data.remaining
        showDetail(row)
      } else if (kind !== 'identify') {
        if (kind === 'enroll') query.value = source.value = ''
        load()
      }
      await nextTick()
      feedback.value?.focus()
    }
    return { tr, docLink, service, openKey, refreshService, fmtDate, access, library, labels, messages, flag, retention,
      rows, query, source, detail, showDetail, closeDetail, canUpload, mismatch, sheet, draft, open, dismiss,
      allowed, submit, result, feedback }
  },
  template: `
    <main class="speakers-page">
      <n-card :bordered="false" class="panel library-sheet" size="small">
        <template #header>
          <h1>{{ tr('说话人库', 'Speaker library') }}</h1>
        </template>
        <template #header-extra>
          <button class="btn library-refresh" :disabled="service.checking" @click="refreshService">
            <a-icon name="refresh" size="16"></a-icon>{{ tr('刷新', 'Refresh') }}
          </button>
        </template>
        <div class="stack" style="overflow-wrap:anywhere">
          <div v-if="result" ref="feedback" role="status" tabindex="-1" :class="result.kind === 'uncertain' ? 'notice' : 'note'">
            <template v-if="result.kind === 'uncertain'">{{ messages.uncertain }}</template>
            <template v-else-if="result.kind === 'identify'">
              <template v-if="result.data.matched">
                {{ tr('已匹配库中说话人', 'Matched existing speaker') }} · {{ result.name }} · {{ result.id }}
                <span v-if="result.data.score != null"> · {{ tr('相似度', 'Similarity') }} {{ result.data.score }}</span>
              </template>
              <template v-else>{{ tr('未匹配到说话人，未登记。', 'No match. No enrollment was made.') }}</template>
            </template>
            <template v-else-if="result.kind === 'enroll' || result.kind === 'append'">
              {{ result.kind === 'enroll' ? tr('已新建说话人', 'Speaker created') : tr('已追加模板', 'Template added') }}
              · {{ result.name }} · {{ result.id }} · {{ tr('模板', 'Templates') }} {{ result.data.templates }}
              <p v-if="result.data.quality_hint">{{ tr(result.data.quality_hint, 'Use at least three recordings from different settings for more reliable matching.') }}</p>
            </template>
            <template v-else-if="result.kind === 'drop'">
              {{ tr('已删除模板', 'Template deleted') }} #{{ result.data.template_id }} · {{ result.name }}
              · {{ tr('剩余模板', 'Remaining templates') }} {{ result.data.remaining }}
              <p v-if="result.data.hint">{{ tr(result.data.hint, 'The speaker remains. Matching still uses the last centroid. Add a sample or delete the speaker.') }}</p>
            </template>
            <template v-else>{{ result.kind === 'edit' ? tr('已保存', 'Saved') : tr('已删除说话人', 'Speaker deleted') }} · {{ result.name }} · {{ result.id }}</template>
          </div>
          <div v-if="access" class="access-state stack">
            <div class="spread access-line" role="status">
              <div class="actions"><a-icon name="key" size="18"></a-icon>{{ messages[access] }}</div>
              <button v-if="access === 'key' || access === 'unauthorized'" class="btn primary" @click="openKey">{{ tr('配置 API Key', 'Set API key') }}</button>
            </div>
            <template v-if="access !== 'loading'">
              <div class="spread access-topic">
                <div>
                  <h2>{{ tr('只区分不同说话人', 'Separate speakers') }}</h2>
                  <p class="note">{{ tr('转写时开启说话人分离，按 A、B 等标签校对，无需登记声纹。', 'Use speaker separation to review A, B and other labels without enrollment.') }}</p>
                </div>
                <a class="btn" href="/web-ui">{{ tr('文件转写', 'Transcribe') }}<a-icon name="arrow"></a-icon></a>
              </div>
              <div class="spread access-topic">
                <div>
                  <h2>{{ tr('通过声纹识别身份', 'Identify by voice') }}</h2>
                  <p class="note">{{ tr('登记前需获得本人同意，并确认样本的留存方式。', 'Check consent and sample retention before enrollment.') }}</p>
                </div>
                <a class="btn" :href="docLink('api/v2/speakers')">{{ tr('管理文档', 'Speaker guide') }}<a-icon name="arrow"></a-icon></a>
              </div>
            </template>
          </div>
          <template v-else>
            <div class="spread library-tools">
              <div class="actions">
                <input class="field" type="search" v-model="query" :placeholder="tr('姓名、备注或 ID', 'Name, note or ID')" :aria-label="tr('搜索说话人', 'Find speakers')">
                <select class="field" v-model="source" :aria-label="tr('来源', 'Source')">
                  <option value="">{{ tr('全部来源', 'All sources') }}</option>
                  <option value="auto">{{ tr('自动登记', 'Auto-enrolled') }}</option>
                  <option value="manual">{{ tr('手动登记', 'Manual') }}</option>
                </select>
              </div>
              <div class="actions">
                <button class="btn" :disabled="!canUpload" @click="open('identify')">{{ labels.identify }}</button>
                <button class="btn primary" :disabled="!canUpload" @click="open('enroll')">{{ labels.enroll }}</button>
              </div>
            </div>
            <p v-if="!canUpload" role="alert" class="notice">{{ mismatch ? messages.mismatch : '' }} {{ messages.restricted }}</p>
            <div class="note">
              <p>{{ tr('本稿改名只影响当前稿件。库中改名用于后续匹配，不改写已有稿件。', 'Renaming in a transcript affects only that draft. Library names apply to future matches.') }}</p>
              <p>{{ tr('转写时自动登记', 'Auto-enrollment during transcription') }} · {{ tr('文件', 'File') }} {{ flag(service.policy?.speaker_auto_enroll) }}
                · {{ tr('实时', 'Live') }} {{ flag(service.policy?.stream_speaker_auto_enroll) }}
                <span v-if="service.policy?.speaker_auto_enroll == null || service.policy?.stream_speaker_auto_enroll == null">
                  · {{ tr('策略未知时，转写中的声纹匹配可能产生持久记录。', 'When the policy is unknown, matching during transcription may create permanent records.') }}
                </span>
              </p>
            </div>
            <p v-if="!rows.length" class="empty-studio">{{ library.rows?.length ? tr('没有符合条件的说话人', 'No matching speakers') : tr('暂无说话人', 'No speakers yet') }}</p>
            <div v-else class="library-rows">
              <h2>{{ tr('说话人', 'Speakers') }} · {{ rows.length }}</h2>
              <article v-for="row in rows" :key="row.id" :data-speaker="row.id" class="model-row">
                <div>
                  <h2>{{ row.name }}</h2>
                  <p v-if="row.note">{{ row.note }}</p>
                  <p class="note">{{ row.source === 'auto' ? tr('自动登记', 'Auto-enrolled') : tr('手动登记', 'Manual') }}
                    · {{ tr('模板', 'Templates') }} {{ row.template_count ?? '—' }} · {{ fmtDate(row.created_at) }}</p>
                </div>
                <div class="actions">
                  <button class="btn" :aria-expanded="detail?.id === row.id" @click="detail?.id === row.id ? closeDetail() : showDetail(row)">
                    {{ detail?.id === row.id ? tr('收起', 'Collapse') : tr('详情', 'Details') }}
                  </button>
                  <button class="btn" @click="open('edit', row)">{{ labels.edit }}</button>
                  <button class="btn danger" @click="open('remove', row)">{{ tr('删除', 'Delete') }}</button>
                </div>
                <div v-if="detail?.id === row.id" class="stack" style="width:100%">
                  <p v-if="detail.pending" role="status">{{ messages.loading }}</p>
                  <p v-else-if="detail.error" role="alert">{{ messages[detail.error] }}
                    <button class="btn" @click="showDetail(row)">{{ tr('重试', 'Retry') }}</button>
                  </p>
                  <template v-else-if="detail.info">
                    <div class="spread">
                      <div class="note">ID · {{ row.id }}
                        <p v-if="detail.info.model_tag">{{ tr('声纹模型', 'Model') }} · {{ detail.info.model_tag }}</p>
                        <p>{{ tr('更新于', 'Updated') }} {{ fmtDate(detail.info.updated_at) }}</p>
                      </div>
                      <button class="btn" :disabled="!canUpload" @click="open('append', row)">{{ labels.append }}</button>
                    </div>
                    <p v-if="!detail.info.templates">{{ tr('模板详情未知', 'Template details unavailable') }}</p>
                    <p v-else-if="!detail.info.templates.length" class="notice">{{ tr('已无模板，说话人仍在库中，匹配仍使用最后一次质心。', 'No templates remain. This speaker is still in the library and matching still uses the last centroid.') }}</p>
                    <div class="spread" v-for="item in detail.info.templates" :key="item.id">
                      <span>#{{ item.id }} · {{ item.dur_sec.toFixed(1) }} s · {{ fmtDate(item.created_at) }}</span>
                      <button class="btn danger" @click="open('drop', row, item)">{{ labels.drop }}</button>
                    </div>
                  </template>
                </div>
              </article>
            </div>
          </template>
        </div>
      </n-card>
      <dialog ref="sheet" class="sheet" aria-labelledby="speaker-title" @cancel.prevent="dismiss">
        <form v-if="draft" autocomplete="off" @submit.prevent="submit">
          <h2 id="speaker-title">{{ labels[draft.kind] }}</h2>
          <p v-if="draft.row"><strong>{{ draft.row.name }}</strong> · {{ draft.row.id }} <span v-if="draft.template"> · #{{ draft.template.id }}</span></p>
          <p v-if="draft.kind === 'remove'" class="notice">{{ tr('将永久删除此说话人、全部声纹模板和留存音频，无法恢复。后续无法再匹配这条记录，历史稿件不变。', 'Permanently remove this speaker, all templates and retained audio. This cannot be undone. Future matches will exclude this record. Existing transcripts stay unchanged.') }}</p>
          <p v-if="draft.kind === 'drop'" class="notice">{{ tr('将永久删除这条模板，说话人仍保留在库中。', 'Permanently remove this template. The speaker will remain in the library.') }}</p>
          <p v-if="draft.kind === 'edit'" class="note">{{ tr('修改库中信息，适用于后续匹配。', 'Library changes apply to future matches.') }}</p>
          <template v-if="draft.kind === 'enroll' || draft.kind === 'edit'">
            <div class="field-title">
              <label for="speaker-name">{{ tr('姓名', 'Name') }}</label>
              <field-help field="speaker-name" :label="tr('姓名', 'Name')" :text="tr('输入 1–64 个字符的显示名。登记时修改姓名会清空录音和授权，请核对后重新选择。', 'Use a display name of 1–64 characters. Changing it during enrollment clears selected recordings and consent.')"></field-help>
            </div>
            <input id="speaker-name" class="field" style="width:100%" name="name" maxlength="64" v-model="draft.name" required :disabled="!!draft.pending"
                   @input="draft.consent = false; draft.files = []">
            <div class="field-title">
              <label for="speaker-note">{{ tr('备注（可选）', 'Note (optional)') }}</label>
              <field-help field="speaker-note" :label="tr('备注', 'Note')" :text="tr('最多 200 个字符，方便在库内搜索。备注会随声纹记录保存，请避免填写敏感信息。', 'Up to 200 characters to help search the library. Stored with the speaker record. Avoid sensitive details.')"></field-help>
            </div>
            <input id="speaker-note" class="field" style="width:100%" name="note" maxlength="200" v-model="draft.note" :disabled="!!draft.pending" @input="draft.consent = false">
          </template>
          <template v-if="draft.upload">
            <p class="note">{{ tr('请提供同一人的清晰录音，每份都要有足够的人声。服务会检查时长、人数和格式。', 'Use clear recordings of one person. The service checks speech duration, speaker count and format.') }}</p>
            <p v-if="draft.kind === 'identify'" class="note">{{ tr('仅上传一份已获授权的录音进行匹配，不会新建或追加声纹。', 'Upload one authorized recording to match only. No voiceprints are created or added.') }}</p>
            <p v-else class="note">{{ tr('手动登记或追加会长期保存声纹。', 'Manual enrollment and added templates persist in the library.') }} {{ retention }}</p>
            <label>{{ draft.kind === 'enroll' ? tr('单人音频（可多选，修改姓名需重选）', 'Recordings (multiple allowed, reselect after renaming)') : tr('单人音频', 'Single-speaker recording') }}
              <input class="field" type="file" :key="draft.name" :multiple="draft.kind === 'enroll'"
                     accept=".wav,.mp3,.flac,.m4a,.aac,.ogg,.wma,.amr,.opus"
                     :disabled="!!draft.pending || (draft.kind === 'enroll' && !draft.name.trim())"
                     @change="draft.files = Array.from($event.target.files); draft.consent = false">
            </label>
            <p v-if="draft.files.length" class="note">{{ draft.files.map(file => file.name).join(' · ') }}</p>
            <label v-if="draft.kind !== 'identify'">
              <input type="checkbox" name="consent" v-model="draft.consent" :disabled="!draft.files.length || !!draft.pending">
              {{ draft.kind === 'append' ? tr('确认样本属于上述说话人，且已获得本人同意追加模板。', 'This sample belongs to the speaker above and they consent to this additional template.')
                : tr('已获得本人同意，将所选录音用于登记声纹。', 'The speaker consents to enrolling their voiceprint using these recordings.') }}
            </label>
          </template>
          <p v-if="draft.error" role="alert" class="notice">{{ messages[draft.error] }}</p>
          <div class="actions">
            <button type="button" class="btn" @click="dismiss">{{ draft.pending ? tr('停止等待', 'Stop waiting') : tr('取消', 'Cancel') }}</button>
            <button type="submit" class="btn" :class="draft.destructive ? 'danger' : 'primary'" :disabled="!allowed">
              {{ draft.pending ? tr('处理中…', 'Working…') : draft.kind === 'edit' ? tr('保存', 'Save') : draft.destructive ? tr('确认删除', 'Confirm deletion') : labels[draft.kind] }}
            </button>
          </div>
        </form>
      </dialog>
    </main>`,
})
