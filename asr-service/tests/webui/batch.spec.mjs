import { readFileSync } from 'node:fs'
import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })

const files = [audio, { ...audio, name: '中间.wav' }, { ...audio, buffer: Buffer.from('last') }]
const result = task_id => ({ task_id, status: 'completed',
  result: { segments: [{ text: '内容 ' + task_id, start: 0, end: 1 }] } })
const extended = { paged: true, intent: true, policy: true }

test('三个文件相同首尾名，失败项单独重试，ZIP 保留成功稿和跳过清单', async ({ page, fixture }) => {
  let serial = 0
  const posts = []
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') {
      posts.push(req.postDataBuffer().toString())
      return { json: { task_id: 'job-' + ++serial } }
    }
    if (path.startsWith('/v2/tasks/')) {
      const id = path.split('/').pop()
      const row = result(id)
      if (id === 'job-2') return { json: { task_id: id, status: 'failed', error: 'service restarted' } }
      if (id === 'job-4') row.result.segments[0].start = null
      return { json: row }
    }
  }
  Object.assign(fixture.caps, { word_timestamps: true, speaker_identification: true })
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files)
  await expect(page.locator('.batch-row')).toHaveCount(3)
  expect(posts).toHaveLength(0)
  await page.locator('[name=language]').fill('zh')
  await page.locator('#advanced summary').click()
  await page.locator('[name=withWords]').selectOption({ label: '关闭' })
  await page.locator('#identify-speakers').check()
  await page.locator('[name=speaker_id_margin]').fill('0')
  await page.locator('#submit-file').click()
  await expect(page.locator('[data-local="3"]')).toContainText('已完成')
  await expect(page.locator('[data-local="2"]')).toContainText('失败')
  await page.locator('[data-local="2"] .file-row').click()
  await expect(page.locator('main')).toContainText('服务重启')
  await page.locator('[data-local="2"] .retry').click()
  expect(posts).toHaveLength(3)
  await expect(page.locator('[name=language]')).toHaveValue('zh')
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
  await page.locator('[data-local="1"] .file-row').click()
  await page.locator('[data-local="4"] .file-row').click()
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await expect(page.locator('[name=speaker_id_margin]')).toHaveValue('0')
  await page.locator('#identify-speakers').uncheck()
  await page.locator('#submit-file').click()
  await expect(page.locator('[data-local="4"]')).toContainText('已完成')
  expect(posts).toHaveLength(4)
  for (const post of posts) {
    expect(post).toMatch(/name="with_words"\r\n\r\nfalse/)
    expect(post).toMatch(/name="language"\r\n\r\nzh/)
  }
  expect(posts.slice(0, 3).every(post => post.includes('name="speaker_id_margin"\r\n\r\n0'))).toBe(true)
  expect(posts[3]).not.toMatch(/identify_speakers|speaker_id/)
  expect(posts.filter(post => post.includes('filename="sample.wav"'))).toHaveLength(2)
  expect(posts.filter(post => post.includes('\r\nlast\r\n'))).toHaveLength(1)
  expect(fixture.calls.some(path => path.includes('bundle.js'))).toBeFalsy()
  await page.getByText('选中成功项').click()
  await page.getByLabel('原稿格式').selectOption('srt')
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#batch-export').click()])
  const zip = readFileSync(await download.path())
  expect(zip.readUInt32LE(zip.length - 22)).toBe(0x06054b50)
  expect(zip.readUInt16LE(zip.length - 12)).toBe(2)
  let pos = zip.readUInt32LE(zip.length - 6)
  for (const id of ['job-1', 'job-3']) {
    expect(zip.readUInt32LE(pos)).toBe(0x02014b50)
    const offset = zip.readUInt32LE(pos + 42)
    const size = zip.readUInt32LE(pos + 24)
    const length = zip.readUInt16LE(pos + 28)
    expect(zip.readUInt32LE(offset)).toBe(0x04034b50)
    const start = offset + 30 + length
    expect(zip.toString('utf8', offset + 30, start)).toBe('sample-' + id + '-original.srt')
    expect(zip.toString('utf8', start, start + size)).toContain('内容 ' + id)
    pos += 46 + length
  }
  await expect(page.locator('#batch-report')).toContainText('未导出 1')
  await expect(page.locator('#batch-report')).toContainText('job-4')
})

test('批量导出的 export.js 首次丢失，重试仍用原来的选中项和稿件', async ({ page, fixture }) => {
  let submitted = 0
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'retry-' + ++submitted } }
    if (path.startsWith('/v2/tasks/')) return { json: result(path.split('/').pop()) }
  }
  await page.route('**/export.js', route => route.abort(), { times: 1 })
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files.slice(0, 2))
  await page.locator('#submit-file').click()
  await expect(page.locator('.batch-row').filter({ hasText: '已完成' })).toHaveCount(2)
  await page.getByText('选中成功项').click()
  await page.locator('#batch-export').click()
  await expect(page.locator('#batch-report')).toContainText('打包失败')
  const [download] = await Promise.all([
    page.waitForEvent('download'), page.waitForRequest(/\/export\.js\?retry=1$/), page.locator('#batch-export').click(),
  ])
  const zip = readFileSync(await download.path())
  expect(zip.readUInt16LE(zip.length - 12)).toBe(2)
  await expect(page.locator('#batch-report')).toContainText('已打包 2')
  expect(submitted).toBe(2)
})

test('串行上传时可暂停和移除未送出项，无额外请求', async ({ page, fixture }) => {
  let release, count = 0
  const latch = new Promise(resolve => { release = resolve })
  fixture.respond = async path => {
    if (path === '/v2/asr') {
      if (++count === 1) await latch
      return { json: { task_id: 'queue-' + count } }
    }
    if (path.startsWith('/v2/tasks/')) return { json: result(path.split('/').pop()) }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files)
  await page.locator('#submit-file').click()
  await expect.poll(() => count).toBe(1)
  await page.locator('.batch .pause').click()
  await page.locator('[data-local="2"] .remove').click()
  release()
  await expect(page.locator('[data-local="1"]')).toContainText('已完成')
  expect(count).toBe(1)
  await page.locator('.batch .resume').click()
  await expect(page.locator('[data-local="3"]')).toContainText('已完成')
  expect(count).toBe(2)
})

for (const status of [401, 503, 502]) {
  test('收到 ' + status + ' 后暂停后续发送，不自动重传', async ({ page, fixture }) => {
    let submissions = 0
    fixture.respond = path => {
      if (path === '/v2/asr') {
        submissions++
        return { status, json: { detail: 'queue full' } }
      }
    }
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles(files)
    await page.locator('#submit-file').click()
    if (status === 401) {
      await page.locator('#access-key').fill('sample-only')
      await page.getByRole('button', { name: '保存', exact: true }).click()
      await expect(page.locator('.batch-row')).toHaveCount(3)
      await expect(page.locator('.batch-row').filter({ hasText: '待提交' })).toHaveCount(3)
      await expect(page.locator('#submit-file')).toBeEnabled()
    } else {
      await expect(page.locator('.batch .resume')).toBeVisible()
      await expect(page.locator('[data-local="2"]')).toContainText('等待上传')
      if (status === 502) await expect(page.locator('[data-local="1"] .retry')).toHaveCount(0)
    }
    expect(submissions).toBe(1)
  })
}

test('已提交项只取消目标，后续刷新查询原有任务号', async ({ page, fixture }) => {
  const intents = []
  let submissions = 0
  fixture.caps.task_history = extended
  fixture.respond = (path, req, u) => {
    if (path === '/v2/asr') return { json: { task_id: 'cancel-' + ++submissions } }
    if (path.startsWith('/v2/tasks/')) {
      const id = path.split('/').pop()
      if (req.method() === 'DELETE') {
        intents.push([id, u.searchParams.get('intent')])
        return { json: { status: 'cancelled' } }
      }
      return { json: id === 'cancel-2' ? { task_id: id, status: intents.length ? 'cancelled' : 'processing' } : result(id) }
    }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files)
  await page.locator('#submit-file').click()
  await expect(page.locator('[data-local="3"]')).toContainText('已完成')
  await page.locator('[data-local="2"]').getByText('取消', { exact: true }).click()
  await expect(page.locator('[data-local="2"]')).toContainText('已取消')
  expect(intents).toEqual([['cancel-2', 'cancel']])
  await page.reload()
  await expect(page.locator('.recent button')).toHaveCount(3)
  await expect(page.locator('.recent button').filter({ hasText: '已取消' })).toHaveCount(1)
  expect(submissions).toBe(3)
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBe('["cancel-3","cancel-2","cancel-1"]')
})

test('新版按游标翻页和按文件名筛选，只有明确可删的归档项显示删除入口', async ({ page, fixture }) => {
  const rows = Array.from({ length: 51 }, (_, index) =>
    ({ task_id: 'shared-' + index, wav_name: index === 50 ? '末条.wav' : '录音.wav', status: 'completed', can_delete: index === 50 }))
  const pages = [], deletes = []
  fixture.caps.task_history = extended
  fixture.respond = (path, req, u) => {
    if (path === '/v2/policy') return { json: { task_persistence: true, task_retention_days: 7 } }
    if (path === '/v2/tasks') {
      const q = Object.fromEntries(u.searchParams)
      pages.push(q)
      const all = rows.filter(item => !q.filename || item.wav_name.includes(q.filename))
      const tasks = all.slice(q.cursor ? 50 : 0, q.cursor ? 100 : 50)
      return { json: { tasks, total: tasks.length, next_cursor: all.length > 50 && !q.cursor ? 'time|49' : null } }
    }
    if (req.method() === 'DELETE') {
      deletes.push([path, u.searchParams.get('intent')])
      if (deletes.length === 1) return { status: 409, json: {} }
      rows.pop()
      return { json: { status: 'deleted' } }
    }
  }
  await page.goto(url)
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  expect(pages).toHaveLength(0)
  expect(fixture.calls).not.toContain('/v2/policy')
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await expect(page.locator('.task-row')).toHaveCount(50)
  expect(pages[0]).toEqual({ history: 'true', limit: '50', paged: 'true' })
  await expect(page.locator('.delete-history')).toHaveCount(0)
  await expect(page.locator('.history')).toContainText('超过 7 天')
  await page.locator('#history-next').click()
  await expect(page.locator('.task-row')).toHaveCount(1)
  expect(pages[1].cursor).toBe('time|49')
  await expect(page.locator('#history-next')).toBeDisabled()
  await page.locator('#history-prev').click()
  await expect(page.locator('.task-row')).toHaveCount(50)
  await page.locator('#history-query').fill('末条')
  await page.locator('#history-query').press('Enter')
  await expect(page.locator('.task-row')).toHaveCount(1)
  expect(pages.at(-1).filename).toBe('末条')
  expect(pages.at(-1).cursor).toBeUndefined()
  page.once('dialog', d => d.dismiss())
  await page.locator('.delete-history').click()
  expect(deletes).toEqual([])
  for (const message of ['当前状态不能删除', '已删除服务历史']) {
    page.once('dialog', d => d.accept())
    await page.locator('.delete-history').click()
    await expect(page.locator('.history')).toContainText(message)
  }
  expect(deletes).toEqual(Array(2).fill(['/v2/tasks/shared-50', 'delete']))
  await expect(page.locator('.task-row')).toHaveCount(0)
})

test('711fe15 只检索已加载文件，无删除和分页，历史不存入本页任务', async ({ page, fixture }) => {
  const pages = []
  const tasks = Array.from({ length: 50 }, (_, i) => ({ task_id: 'old-' + i, status: 'completed', wav_name: '旧音频-' + i + '.wav' }))
  fixture.respond = (path, _, u) => {
    if (path === '/v2/tasks') {
      pages.push(u.search)
      return { json: { tasks, total: 200 } }
    }
    if (path === '/v2/tasks/old-17') return { json: result('old-17') }
  }
  await page.goto(url)
  await page.getByText('服务任务', { exact: true }).click()
  await expect(page.locator('#history-count')).toContainText('已加载 50 条')
  await expect(page.locator('#history-next, .delete-history')).toHaveCount(0)
  await expect(page.locator('.history')).toContainText('保留期未知')
  await page.locator('#history-query').fill('-17.')
  await page.locator('#history-query').press('Enter')
  await expect(page.locator('.task-row')).toHaveCount(1)
  expect(pages).toEqual(['?history=true&limit=50'])
  await page.locator('.task-row').click()
  await expect(page.locator('.reader')).toContainText('内容 old-17')
  await page.locator('.import-trigger').click()
  await expect(page.getByRole('dialog')).toContainText('无法精确复跑')
  await page.keyboard.press('Escape')
  await expect(page.locator('.recent')).toHaveCount(0)
  expect(fixture.calls).not.toContain('/v2/policy')
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await page.locator('#access-key').fill('new-fixture-key')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('.reader, .task-row')).toHaveCount(0)
})

test('无持久化的运行中任务刷新后只重查，过期编号移除，不承诺重启恢复', async ({ page, fixture }) => {
  let ready = false
  const row = { task_id: 'in-memory', wav_name: '临时.wav', status: 'processing' }
  fixture.caps.task_history = extended
  fixture.respond = path => {
    if (path === '/v2/policy') return { json: { task_persistence: false, task_retention_days: null } }
    if (path === '/v2/asr') return { json: { task_id: row.task_id } }
    if (path === '/v2/tasks/in-memory') return { json: ready ? { ...row, status: 'not_found' } : row }
    if (path === '/v2/tasks') return { json: { tasks: [], next_cursor: null } }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('.transfer-panel [role=status]')).toHaveText('处理中')
  await expect(page.locator('.recent')).toHaveCount(0)
  ready = true
  await page.reload()
  await expect(page).toHaveURL(url + '?task=in-memory')
  await expect(page.locator('.result-panel')).toContainText('任务不存在或已过期')
  await page.getByText('服务任务', { exact: true }).click()
  await expect(page.locator('.history')).toContainText('重启后无法恢复')
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBe('[]')
  expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
})

test('预填的场景和热词随本批草稿保留，移除最后一项后不随新文件提交', async ({ page, fixture }) => {
  Object.assign(fixture.caps.features, { context: { native: true }, hotwords: { auxiliary: 'context' } })
  let payload
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') {
      payload = req.postDataBuffer().toString()
      return { json: { task_id: 'next' } }
    }
    if (path === '/v2/tasks/next') return { json: result('next') }
  }
  await page.goto(url)
  await page.locator('#enhancements summary').click()
  await page.locator('#context').fill('电力调度')
  await page.locator('#hotwords').fill('芦汀线\n差动保护')
  await page.locator('#audio-input').setInputFiles(files.slice(0, 2))
  await page.locator('[data-local="1"] .remove').click()
  await expect(page.locator('#context')).toHaveValue('电力调度')
  await expect(page.locator('#hotwords')).toHaveValue('芦汀线\n差动保护')
  await page.locator('[data-local="2"] .remove').click()
  await page.locator('#audio-input').setInputFiles({ ...audio, name: 'next.wav' })
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toBeVisible()
  expect(payload).toContain('filename="next.wav"')
  expect(payload).not.toMatch(/name="(context|hotwords)"/)
})

test('跨批次切换保留各自设置，声纹匹配意愿不能带入另一批', async ({ page, fixture }) => {
  fixture.caps.speaker_identification = true
  let payload
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') {
      payload = req.postDataBuffer().toString()
      return { json: { task_id: 'first' } }
    }
    if (path === '/v2/tasks/first') return { json: result('first') }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files[0])
  await page.locator('[name=language]').fill('zh')
  await page.locator('#audio-input').setInputFiles(files[1])
  await page.locator('[name=language]').fill('en')
  await page.locator('#advanced summary').click()
  await page.locator('#identify-speakers').check()
  await page.locator('[data-local="1"] .file-row').click()
  await expect(page.locator('[name=language]')).toHaveValue('zh')
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toBeVisible()
  expect(payload).not.toContain('identify_speakers')
  await page.locator('[data-local="2"] .file-row').click()
  await expect(page.locator('[name=language]')).toHaveValue('en')
  await expect(page.locator('#identify-speakers')).not.toBeChecked()
})

test('密钥清除后保留三份选择，不能复制一份 401 失败的文件', async ({ page, fixture }) => {
  fixture.respond = path => path === '/v2/asr' ? { status: 401, json: {} } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(files)
  await page.locator('#submit-file').click()
  await expect(page.locator('#access-key')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByText('保留文件，重新设置')).toHaveCount(0)
  await page.getByText('更新密钥', { exact: true }).click()
  await page.getByRole('button', { name: '清除', exact: true }).click()
  await expect(page.locator('.batch-row').filter({ hasText: '待提交' })).toHaveCount(3)
  expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
})

test('后退缓存恢复先核对新密钥，不回显旧历史或继续旧查询', async ({ page, fixture }) => {
  fixture.respond = path => {
    if (path === '/v2/tasks') return { json: { tasks: [{ task_id: 'prior', wav_name: 'old.wav', status: 'completed' }] } }
    if (path === '/v2/tasks/prior') return { json: result('prior') }
  }
  await page.goto(url)
  await page.getByText('服务任务', { exact: true }).click()
  await page.locator('.task-row').click()
  await expect(page.locator('.reader')).toContainText('内容 prior')
  await page.evaluate(() => {
    sessionStorage.setItem('asr_api_key', 'new-fixture-key')
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))
  })
  await expect(page.locator('.reader,.task-row')).toHaveCount(0)
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await expect(page.locator('#access-key')).toHaveValue('new-fixture-key')
  expect(fixture.calls.filter(path => path === '/v2/tasks')).toHaveLength(1)
})

for (const dirty of [false, true]) {
  test(dirty ? '删除服务历史须明确提醒未导出修改' : '归档已删时迟到详情不会恢复正文', async ({ page, fixture }) => {
    fixture.caps.task_history = { ...extended, policy: false }
    let release, deleted = false
    const gate = new Promise(resolve => { release = resolve })
    const row = { task_id: 'archive', status: 'completed', can_delete: true }
    fixture.respond = async (path, req) => {
      if (path === '/v2/tasks') return { json: { tasks: deleted ? [] : [row], next_cursor: null } }
      if (path === '/v2/tasks/archive') {
        if (req.method() === 'DELETE') {
          deleted = true
          return { json: { status: 'deleted' } }
        }
        if (!dirty) await gate
        return { json: result(row.task_id) }
      }
    }
    await page.goto(url)
    await page.getByRole('button', { name: '服务任务', exact: true }).click()
    await page.locator('.task-row').click()
    await expect.poll(() => fixture.calls.includes('/v2/tasks/archive')).toBe(true)
    if (dirty) {
      await page.locator('.reader .line-text').first().press('F2')
      await page.locator('#line-edit').fill('我的校对')
      await page.locator('#save-edit').click()
      await page.getByRole('button', { name: '服务任务', exact: true }).click()
      let message
      page.once('dialog', d => { message = d.message(); return d.dismiss() })
      await page.locator('.delete-history').click()
      expect(message).toContain('尚未导出')
      expect(deleted).toBe(false)
      await page.locator('.task-row').click()
      await expect(page.locator('.reader')).toContainText('我的校对')
    } else {
      await page.getByRole('button', { name: '服务任务', exact: true }).click()
      page.once('dialog', d => d.accept())
      await page.locator('.delete-history').click()
      await expect(page.locator('.task-row')).toHaveCount(0)
      const done = page.waitForResponse(res => res.url().endsWith('/tasks/archive') && res.request().method() === 'GET')
      release()
      await (await done).finished()
      await page.getByRole('button', { name: '返回文件转写' }).click()
      await expect(page.locator('.result-panel')).toContainText('已过期')
      await expect(page.locator('.reader')).toHaveCount(0)
    }
  })
}
