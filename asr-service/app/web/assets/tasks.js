import './common.js'

const { reactive, ref, computed, watch, onMounted, onBeforeUnmount, markRaw } = Vue
const { tr, taskPage, apiKey, service, request, ready, loadPolicy, recordFailure } = window.AsrCommon

export const active = job => ['pending', 'processing'].includes(job?.status)
export function statusText(job) {
  if (job.status === 'uploading' && job.transfer?.sent) return job.path === 'audio/tag'
    ? tr('解析声音事件', 'Analyzing sound events') : tr('等待服务确认', 'Awaiting confirmation')
  if (job.cancelling) return tr('取消中', 'Cancelling')
  const labels = {
    waiting: tr('等待上传', 'Waiting'), draft: tr('待提交', 'Not sent'), uploading: tr('上传中', 'Uploading'),
    checking: tr('查询中', 'Checking'), pending: tr('排队中', 'Queued'),
    processing: tr('处理中', 'Processing'), completed: tr('已完成', 'Completed'),
    failed: tr('失败', 'Failed'), cancelled: tr('已取消', 'Cancelled'),
    not_found: tr('任务不存在或已过期', 'Task missing or expired'),
    uncertain: tr('提交结果未知', 'Submission unconfirmed'),
  }
  return labels[job.status] || tr('状态未知', 'Unknown status')
}

export function explain(error) {
  switch (error?.status) {
    case 401: return tr('请填写有效 API Key 后重试。', 'Provide a valid API key and retry.')
    case 413: return tr('文件太大，请缩短音频或减小文件。', 'File too large. Shorten or compress the recording.')
    case 400: case 422: return tr('请检查音频格式和参数范围。', 'Check the audio format and request settings.')
    case 429: return tr('服务繁忙，请稍后再试。', 'Service busy. Retry later.')
    case 503: return /队列已满|queue.*full/i.test(error.detail)
      ? tr('队列已满，请等现有任务结束后再试。', 'Queue full. Wait for active tasks to finish.')
      : tr('服务尚未就绪，请检查状态后重试。', 'Check that the service is ready before retrying.')
    default: return tr('服务请求失败，请检查连接。', 'Request failed. Check the connection.')
  }
}

function isUpstreamFailure(data) {
  return typeof data?.error === 'string' && data.error.startsWith('远端 ASR ')
}

export function taskNote(job) {
  if (job.issue === 'uncertain') return tr('未收到任务号，请先核对服务任务，避免重复提交。', 'No task ID received. Check service tasks before resubmitting.')
  if (job.issue === 'query') return tr('查询中断，已保留任务号。恢复后只查询原任务。', 'Could not check status. Only the original ID will be queried.')
  if (job.issue === 'cancel') return tr('取消未确认，正在核对最终状态。', 'Cancellation unconfirmed. Checking final status.')
  if (job.issue) return explain(job.issue)
  if (job.status === 'cancelled') return job.data?.result?.segments?.length
    ? tr('已取消，以下为部分结果。', 'Cancelled. These are partial results.')
    : tr('已取消，没有可用片段。', 'Cancelled with no usable segments.')
  if (job.status === 'failed' && isUpstreamFailure(job.data)) {
    return tr('上游识别失败，请检查远端服务后重试。', 'Upstream transcription failed. Check the remote service and retry.')
  }
  if (job.status === 'failed') return job.data?.error === 'service restarted'
    ? tr('服务重启中止了任务，需重新提交。', 'Service restarted. Submit again to retry.')
    : tr('转写失败，请检查音频及上游服务。', 'Transcription failed. Check the audio and upstream service.')
  return ''
}

// 同名文件用本地编号区分。收到 task_id 后，历史列表与当前稿件指向同一个任务对象。
export function useTasks() {
  const recent = reactive([])
  const batches = reactive([])
  const history = reactive({ open: taskPage, rows: [], loading: false, issue: null, filter: '', search: '',
    filename: '', cursor: '', previous: [], next: '', notice: '' })
  const current = ref(null)
  const canUpload = computed(() => ready.value && service.auth !== 'denied' && !service.keyPending)
  const byId = new Map()
  const timers = new Map()
  let sequence = 0
  let generation = 0
  let listVersion = 0
  let listTimer
  const create = values => reactive({
    local: ++sequence, id: '', status: 'draft', issue: null, data: null, ...values,
  })
  function remember() {
    const jobs = recent.filter(job => job.id && job.status !== 'not_found')
    const ids = jobs.filter((job, index) => index < 20 || active(job) || job.status === 'checking').map(job => job.id)
    sessionStorage.setItem('asr_recent', JSON.stringify(ids))
  }
  function choose(file) {
    current.value = create({ file, name: file.name })
    return current.value
  }
  // 一次选择对应一批。每一批串行上传，轮询已获编号的任务不占上传队列。
  function chooseFiles(files, draft) {
    const batch = reactive({ rows: [], running: false, paused: false, reason: '', draft })
    for (const file of files) batch.rows.push(create({ file, name: file.name, batch }))
    batches.unshift(batch)
    current.value = batch.rows[0]
    return current.value
  }
  function remove(job) {
    if (!['draft', 'waiting'].includes(job.status)) return
    const batch = job.batch
    batch.rows.splice(batch.rows.indexOf(job), 1)
    if (current.value === job) current.value = batch.rows[0] || null
    if (!batch.rows.length) batches.splice(batches.indexOf(batch), 1)
  }
  function enqueue(job, purpose, path, options) {
    const batch = job.batch
    if (batch.running || job.status !== 'draft') return
    for (const row of batch.rows) {
      if (row.status !== 'draft') continue
      Object.assign(row, { purpose, path, options: Object.freeze({ ...options }), status: 'waiting' })
    }
    runBatch(batch)
  }
  async function runBatch(batch) {
    if (batch.running || !canUpload.value) return
    const version = generation
    batch.running = true
    batch.paused = false
    batch.reason = ''
    for (const job of batch.rows) {
      if (batch.paused || version !== generation) break
      if (job.status !== 'waiting') continue
      if (!canUpload.value) {
        batch.paused = true
        batch.reason = 'service'
        break
      }
      await submit(job, job.path, job.options)
      if (job.status === 'uncertain' || [401, 403, 429, 503].includes(job.issue?.status)) {
        batch.paused = true
        batch.reason = job.status === 'uncertain' ? 'uncertain' : 'service'
      }
    }
    batch.running = false
  }
  function pauseQueue() {
    for (const batch of batches) if (batch.running) batch.paused = true
  }

  function schedule(job, delay) {
    clearTimeout(timers.get(job))
    timers.delete(job)
    if (document.hidden || !job.id) return
    timers.set(job, setTimeout(() => poll(job), delay))
  }
  async function poll(job) {
    if (job.querying || job.deleting || !job.id || byId.get(job.id) !== job) return
    clearTimeout(timers.get(job))
    timers.delete(job)
    const version = generation
    job.querying = true
    try {
      const data = await request('tasks/' + encodeURIComponent(job.id), { signal: AbortSignal.timeout(20000) })
      if (version !== generation || byId.get(job.id) !== job) return
      if (data.task_id !== job.id) throw new Error('Wrong task')
      job.data = markRaw(data)
      job.issue = null
      job.status = data.status
      if (data.status === 'failed') recordFailure(isUpstreamFailure(data) ? 'UPSTREAM' : 'TASK_FAILED')
      job.progress = data.progress
      job.name = job.file?.name || data.wav_name || job.name
      if (data.status === 'not_found') job.canDelete = false
      if (active(job)) schedule(job, 1800)
      else job.cancelling = false
      if (job.status === 'not_found') remember()
    } catch (error) {
      if (version !== generation || byId.get(job.id) !== job) return
      if (error.status === 404) {
        Object.assign(job, { status: 'not_found', issue: null, data: null, canDelete: false })
        remember()
        return
      }
      if (error.status === 401) pauseQueue()
      job.issue = error.status === 401 ? error : 'query'
      if (error.status !== 401) schedule(job, 3500)
    } finally {
      job.querying = false
    }
  }
  async function submit(job, path, options) {
    if (!job.file || !['draft', 'waiting'].includes(job.status)) return
    const version = generation
    const body = new FormData()
    body.set('file', job.file)
    job.options = Object.freeze({ ...options })
    job.path = path
    for (const [key, value] of Object.entries(options)) {
      if (key === 'hotwords') value.forEach(word => body.append(key, word))
      else body.set(key, String(value))
    }
    job.status = 'uploading'
    if (path === 'asr') recent.unshift(job)
    // 进度事件计量整个 multipart 请求体，包含表单字段，不能用文件大小作分母。
    job.transfer = { loaded: null, total: null, rate: null, sent: false, seconds: 0, samples: [] }
    const transfer = job.transfer
    const start = performance.now()
    let last = start, bytes = 0
    const timer = setInterval(() => {
      const now = performance.now()
      transfer.seconds = (now - start) / 1000
      if (now - last > 1500) transfer.rate = null
    }, 500)
    function report(event) {
      transfer.loaded = event.loaded
      if (event.lengthComputable && event.total > 0) transfer.total = event.total
      const now = performance.now()
      if (now - last >= 400) {
        transfer.rate = (event.loaded - bytes) * 1000 / (now - last)
        transfer.samples.push(transfer.rate)
        if (transfer.samples.length > 32) transfer.samples.shift()
        last = now
        bytes = event.loaded
      }
      if (event.type === 'load') {
        clearInterval(timer)
        transfer.sent = true
        transfer.seconds = (now - start) / 1000
        transfer.rate = now - start >= 100 ? event.loaded / transfer.seconds : null
      }
    }
    try {
      const data = await request(path, { method: 'POST', body }, report)
      if (version !== generation) return
      if (path === 'audio/tag') {
        job.data = markRaw({ result: data, status: 'completed' })
        job.status = 'completed'
        return
      }
      if (!data.task_id) throw new Error('Missing task ID')
      job.id = data.task_id
      job.status = 'pending'
      // 历史可能先看见编号。上传响应到达时统一改指向携带原文件的本地任务。
      const earlier = byId.get(job.id)
      if (earlier) {
        clearTimeout(timers.get(earlier))
        timers.delete(earlier)
        job.created = earlier.created
        history.rows = history.rows.map(row => row === earlier ? job : row)
        if (current.value === earlier) current.value = job
      }
      byId.set(job.id, job)
      poll(job)
      remember()
    } catch (error) {
      if (version !== generation || job.id) return
      const uncertain = path === 'asr' && ![400, 401, 403, 413, 422, 429, 503].includes(error.status)
      if ([401, 403, 429, 503].includes(error.status)) pauseQueue()
      job.status = uncertain ? 'uncertain' : 'failed'
      job.issue = uncertain ? 'uncertain' : error
    } finally {
      clearInterval(timer)
      if (!transfer.sent) transfer.rate = null
    }
  }
  const canCancel = computed(() => service.caps?.task_history?.intent === true)
  async function cancel(job) {
    if (!canCancel.value || !active(job) || job.cancelling || job.querying) return
    const version = generation
    job.cancelling = true
    // 无操作意图的旧 DELETE 会误删刚归档的任务。新版先复查，再以明确意图请求取消。
    await poll(job)
    if (version !== generation || !canCancel.value || !active(job) || job.issue) {
      job.cancelling = false
      return
    }
    try {
      const { status } = await request('tasks/' + encodeURIComponent(job.id) + '?intent=cancel', { method: 'DELETE' })
      if (version !== generation) return
      job.cancelling = status === 'cancelled'
    } catch {
      job.cancelling = false
      job.issue = 'cancel'
    }
    // DELETE 的 cancelled 只代表请求获准，仍从详情读取终态及取消前交付的片段。
    if (version === generation) await poll(job)
  }
  function openJob(job) {
    if (job.deleting) return
    history.open = false
    current.value = job
    if (job.id && (!job.data || active(job) || job.issue)) poll(job)
  }
  // 旧服务只有已加载窗口。新版将筛选条件和游标一并交给服务端。
  const paged = computed(() => service.caps?.task_history?.paged === true)
  const rows = computed(() => {
    if (paged.value || !history.filename) return history.rows
    const needle = history.filename.toLowerCase()
    return history.rows.filter(row => row.name?.toLowerCase().includes(needle))
  })
  function firstPage() {
    history.previous = []
    history.cursor = history.next = ''
    history.rows = []
    history.filename = history.search.trim()
    history.notice = ''
    loadHistory()
  }
  function searchHistory() {
    if (paged.value) firstPage()
    else history.filename = history.search.trim()
  }
  function changePage(next) {
    if (history.loading || (next ? !history.next : !history.previous.length)) return
    if (next) {
      history.previous.push(history.cursor)
      history.cursor = history.next
    } else history.cursor = history.previous.pop()
    history.rows = []
    history.next = ''
    loadHistory()
  }
  async function removeHistory(job, dirty) {
    if (!job.canDelete || job.deleting || active(job) || service.caps?.task_history?.intent !== true) return
    if (!window.confirm(tr('永久删除这条服务历史及结果？其他用户也将无法查看。', 'Permanently delete this shared task and its result for everyone?') +
        (dirty ? tr('\n本页尚未导出的校对也会丢失。', '\nUnsaved edits on this page will also be lost.') : '') +
        '\n' + (job.name || '') + '\n' + job.id)) return
    job.deleting = true
    const version = generation
    history.notice = ''
    try {
      const reply = await request('tasks/' + encodeURIComponent(job.id) + '?intent=delete', { method: 'DELETE' })
      if (version !== generation) return
      if (reply.status === 'deleted' || reply.status === 'not_found') {
        history.notice = reply.status === 'deleted' ? tr('已删除服务历史。', 'History deleted.') :
          tr('记录已不存在。', 'Record no longer exists.')
        // 已完成删除的任务不能再被删除前发出的详情请求写回。
        clearTimeout(timers.get(job))
        timers.delete(job)
        byId.delete(job.id)
        job.selected = false
        job.status = 'not_found'
        job.canDelete = false
        job.data = null
        job.document = null
        job.issue = null
        remember()
      } else history.notice = tr('状态已改变，未删除。', 'State changed. Nothing deleted.')
    } catch (error) {
      if (version !== generation) return
      history.notice = error.status === 409 ? tr('当前状态不能删除。', 'Cannot delete in this state.') :
        tr('删除未确认，请刷新核对。', 'Deletion unconfirmed. Refresh to check.')
    } finally {
      job.deleting = false
    }
    if (version === generation) loadHistory()
  }

  async function loadHistory() {
    clearTimeout(listTimer)
    const version = ++listVersion
    history.loading = false
    if (!history.open || document.hidden) return
    history.loading = true
    try {
      const query = new URLSearchParams({ history: 'true', limit: '50' })
      if (history.filter) query.set('status', history.filter)
      if (paged.value) {
        query.set('paged', 'true')
        if (history.cursor) query.set('cursor', history.cursor)
        if (history.filename) query.set('filename', history.filename)
      }
      const data = await request('tasks?' + query, { signal: AbortSignal.timeout(20000) })
      if (version !== listVersion) return
      history.issue = null
      history.next = paged.value ? data.next_cursor || '' : ''
      history.rows = data.tasks.map(row => {
        let job = byId.get(row.task_id)
        if (!job) {
          job = create({ id: row.task_id, name: row.wav_name })
          byId.set(job.id, job)
        }
        if (!job.querying && (!job.data || active(job))) {
          if (job.data && !active(row)) {
            // 列表先看到终态，不能拿上次的处理中详情当作最终结果。
            if (job === current.value || recent.includes(job)) poll(job)
            else job.data = null
          }
          if (!job.querying) Object.assign(job, { status: row.status, progress: row.progress })
        }
        job.created = row.created_at
        job.name ||= row.wav_name
        job.canDelete = paged.value && service.caps.task_history.intent === true && row.can_delete === true && !active(row)
        return job
      })
    } catch (error) {
      if (version === listVersion) history.issue = error
    } finally {
      if (version === listVersion) {
        history.loading = false
        if (!history.issue && history.rows.some(active)) listTimer = setTimeout(loadHistory, 4000)
      }
    }
  }
  function pause() {
    ++listVersion
    clearTimeout(listTimer)
    timers.forEach(handle => clearTimeout(handle))
    timers.clear()
  }
  function visibility() {
    pause()
    if (document.hidden) return
    loadHistory()
    for (const job of byId.values()) {
      if ((job === current.value || recent.includes(job)) && (active(job) || job.issue === 'query' || job.status === 'checking')) poll(job)
    }
  }
  watch(taskPage, open => {
    if (open) loadPolicy()
    loadHistory()
  }, { immediate: true })
  watch([() => history.filter, paged], firstPage)
  watch(() => service.auth === 'denied' || service.keyPending, blocked => { if (blocked) pauseQueue() }, { flush: 'sync' })
  function restore(id) {
    const job = create({ id, status: 'checking' })
    byId.set(id, job)
    recent.push(job)
    poll(job)
    return job
  }
  watch(() => service.credentialChange, () => {
    ++generation
    pause()
    // 过期凭据恢复时只带回待查编号，清空旧结果。主动切换身份不沿用任务。
    const previous = current.value
    const resume = apiKey.value && service.auth === 'denied'
    const ids = resume ? recent.filter(job => job.id && (job.issue?.status === 401 ||
      job.status === 'checking' || active(job))).map(job => job.id) : []
    // 先触发当前批次的同步草稿保存，再提取用途。旧参数和匹配意愿不跨凭据。
    current.value = null
    const pending = []
    for (const batch of batches) {
      const jobs = batch.rows.filter(job => ['draft', 'waiting'].includes(job.status) ||
        (job.issue?.status === 401 && !job.id))
      if (!jobs.length) continue
      const { purpose, path } = jobs[0].status === 'draft' ? batch.draft || {} : jobs[0]
      pending.push({ files: jobs.map(job => job.file), draft: { purpose, path } })
    }
    if (previous?.file && !previous.batch && !previous.id && previous.issue?.status === 401) pending.unshift({ files: [previous.file] })
    byId.clear()
    recent.length = 0
    batches.length = 0
    for (const { files, draft } of pending.reverse()) chooseFiles(files, draft)
    for (const id of ids) {
      const job = restore(id)
      if (id === previous?.id) {
        job.file = previous.file
        current.value = job
      }
    }
    // 用户已打开的共享历史可以重查，不能因此计入本标签页提交的任务。
    if (resume && previous?.id && !ids.includes(previous.id) &&
        (previous.issue?.status === 401 || previous.querying)) {
      const job = create({ id: previous.id, status: 'checking' })
      byId.set(job.id, job)
      current.value = job
      poll(job)
    }
    if (ids.length) remember()
    Object.assign(history, { rows: [], issue: null, loading: false, filter: '', search: '',
      filename: '', cursor: '', previous: [], next: '', notice: '' })
    if (history.open) loadHistory()
  }, { flush: 'sync' })
  // 只将服务端编号写入地址。共享链接不加入本标签页的提交历史。
  const taskUrl = id => id ? '/web-ui?task=' + encodeURIComponent(id) : '/web-ui'
  const taskScope = () => sessionStorage.getItem('asr_task_scope')
  function readLocation() {
    history.open = location.pathname === '/web-ui/tasks'
    if (history.open) return
    const id = new URLSearchParams(location.search).get('task')
    if (!id) {
      if (current.value?.id) current.value = null
      return
    }
    if (window.history.state && window.history.state.taskScope !== taskScope()) {
      window.history.replaceState(null, '', taskUrl())
      current.value = null
      return
    }
    window.history.replaceState({ taskScope: taskScope() }, '', taskUrl(id))
    if (id === '.' || id === '..' || /[\/\\]/.test(id)) {
      current.value = create({ id, status: 'not_found' })
      return
    }
    if (!byId.has(id)) byId.set(id, create({ id, status: 'checking' }))
    openJob(byId.get(id))
  }
  watch([taskPage, () => current.value?.id, () => service.credentialChange], ([queue, id, version], [, , previous]) => {
    const url = queue ? '/web-ui/tasks' : taskUrl(id)
    const state = !queue && id ? { taskScope: taskScope() } : null
    if (version !== previous) window.history.replaceState(state, '', url)
    else if (url !== location.pathname + location.search) window.history.pushState(state, '', url)
  })
  function resumePage(event) {
    if (event.persisted) visibility()
  }
  onMounted(() => {
    const ids = JSON.parse(sessionStorage.getItem('asr_recent') || '[]')
    ids.forEach(restore)
    readLocation()
    window.addEventListener('popstate', readLocation)
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', pause)
    window.addEventListener('pageshow', resumePage)
  })
  onBeforeUnmount(() => {
    ++generation
    pause()
    document.removeEventListener('visibilitychange', visibility)
    window.removeEventListener('pagehide', pause)
    window.removeEventListener('pageshow', resumePage)
    window.removeEventListener('popstate', readLocation)
  })
  return { current, recent, history, taskUrl, choose, openJob, submit, canUpload, poll, cancel, canCancel, loadHistory, rows, paged,
    batches, chooseFiles, enqueue, runBatch, remove, searchHistory, changePage, removeHistory }
}
