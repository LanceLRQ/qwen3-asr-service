import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })
test('首次文件页没有后台任务、样本音频或跨页模块', async ({ page, fixture }) => {
  await page.goto(url)
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  for (const endpoint of ['/v2/health', '/v2/capabilities']) {
    expect(fixture.calls.filter(x => x === endpoint)).toHaveLength(1)
  }
  expect(fixture.calls.filter(x => /speakers|stream|pcm-worklet|example|transcript|export\.js|\/v2\/tasks|\/v2\/asr/.test(x))).toEqual([])
})

test('实时未开时不访问设备或 WS，顶层分人不泄漏到实时', async ({ page, fixture }) => {
  fixture.caps.speaker_identification = true
  await page.addInitScript(() => {
    window.actions = []
    navigator.mediaDevices.getUserMedia = () => { window.actions.push('mic') }
    window.WebSocket = class { constructor() { window.actions.push('ws') } }
  })
  await page.goto(url + '/stream')
  await expect(page.locator('#micStart')).toBeDisabled()
  expect(await page.evaluate(() => window.actions)).toEqual([])
  expect(fixture.calls.some(x => /recorder|file-stream|pcm-worklet/.test(x))).toBeFalsy()
})

test('显式保存密钥，默认仅当前标签页有效', async ({ page, fixture }) => {
  await page.goto(url)
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await page.locator('#access-key').fill('sample-only')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_api_key'))).toBe('sample-only')
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('sample-only')
  expect(fixture.calls.some(x => x.includes('sample-only'))).toBeFalsy()
})

test('旧值不会直接使用，迁移、记住和撤销各自清理旧值', async ({ page, fixture }) => {
  await page.addInitScript(() => localStorage.setItem('asr_api_key', 'legacy-fixture'))
  await page.goto(url)
  await page.getByText('移到本标签页').click()
  expect(await page.evaluate(() => localStorage.getItem('asr_api_key'))).toBeNull()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_api_key'))).toBe('legacy-fixture')
  for (const keep of [true, false]) {
    await page.getByRole('button', { name: 'API Key', exact: true }).click()
    await page.getByRole('checkbox', { name: '在此设备记住密钥' }).setChecked(keep)
    await page.getByRole('button', { name: '保存', exact: true }).click()
    expect(await page.evaluate(() => localStorage.getItem('asr_remembered_key'))).toBe(keep ? 'legacy-fixture' : null)
  }
  expect(fixture.calls.some(x => x.includes('legacy-fixture'))).toBeFalsy()
})

async function saveKey(page, key, remember) {
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await page.locator('#access-key').fill(key)
  await page.getByRole('checkbox', { name: '在此设备记住密钥' }).setChecked(remember)
  await page.getByRole('button', { name: '保存', exact: true }).click()
}

for (const recovery of ['storage', 'reload', 'pageshow']) {
  for (const clear of [false, true]) {
    test('另一标签页' + (clear ? '清除' : '替换') + '记忆密钥后，' + recovery + ' 不重查原编号', async ({ page, fixture }) => {
      if (recovery !== 'storage') {
        // 模拟休眠中的页面未收到跨页通知，恢复时必须独立核对。
        await page.addInitScript(() => window.addEventListener('storage', event => event.stopImmediatePropagation(), true))
      }
      fixture.respond = path => {
        if (path === '/v2/asr') return { json: { task_id: 'private-id' } }
        if (path === '/v2/tasks/private-id') return { json: {
          task_id: 'private-id', status: 'completed', result: { full_text: '旧稿件' },
        } }
      }
      await page.goto(url)
      await saveKey(page, 'sample-only', true)
      await page.locator('#audio-input').setInputFiles(audio)
      await page.locator('#submit-file').click()
      await expect(page.locator('.reader')).toContainText('旧稿件')
      const version = await page.evaluate(() => sessionStorage.getItem('asr_recent_version'))
      expect(version).toBeTruthy()
      expect(version).not.toContain('sample-only')
      const other = await page.context().newPage()
      await other.goto(url)
      if (clear) {
        await other.getByRole('button', { name: 'API Key', exact: true }).click()
        await other.getByRole('button', { name: '清除', exact: true }).click()
      } else await saveKey(other, 'new-fixture-key', true)
      if (recovery === 'reload') await page.reload()
      if (recovery === 'pageshow') await page.evaluate(() => {
        window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))
      })
      await expect(page.locator('.svc-host.ok')).toBeVisible()
      await expect(page.locator('.recent, .reader')).toHaveCount(0)
      await page.getByRole('button', { name: 'API Key', exact: true }).click()
      await expect(page.locator('#access-key')).toHaveValue(clear ? '' : 'new-fixture-key')
      expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBeNull()
      await page.reload()
      await expect(page.locator('.svc-host.ok')).toBeVisible()
      expect(fixture.calls.filter(path => path === '/v2/tasks/private-id')).toHaveLength(1)
      expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
    })
  }
}

test('另一页换密钥时保留上传回执，暂停后续文件，切换后不沿用旧编号', async ({ page, fixture }) => {
  let release
  const gate = new Promise(resolve => { release = resolve })
  const requests = []
  fixture.respond = async (path, request) => {
    if (!['/v2/asr', '/v2/tasks/accepted'].includes(path)) return
    requests.push([path, request.headers().authorization === 'Bearer sample-only'])
    if (path === '/v2/asr') {
      await gate
      return { json: { task_id: 'accepted' } }
    }
    return { json: { task_id: 'accepted', status: 'completed', result: { full_text: '原任务完成' } } }
  }
  await page.goto(url)
  await saveKey(page, 'sample-only', true)
  const version = await page.evaluate(() => sessionStorage.getItem('asr_recent_version'))
  await page.locator('#audio-input').setInputFiles([audio, { ...audio, name: 'waiting.wav' }])
  await page.locator('#submit-file').click()
  await expect.poll(() => requests.length).toBe(1)
  const other = await page.context().newPage()
  await other.goto(url)
  await saveKey(other, 'new-fixture-key', true)
  await page.bringToFront()
  await expect(page.locator('#sync-key')).toBeDisabled()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent_version'))).toBe(version)
  release()
  await expect(page.locator('.reader')).toContainText('原任务完成')
  await expect(page.locator('.resume')).toBeDisabled()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBe('["accepted"]')
  await page.locator('#sync-key').click()
  await expect(page.locator('.reader, .recent, #sync-key')).toHaveCount(0)
  await expect(page.locator('.batch-row')).toHaveCount(1)
  await expect(page.locator('.batch-row')).toContainText('waiting.wav')
  await expect(page.locator('#submit-file')).toBeEnabled()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBeNull()
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await expect(page.locator('#access-key')).toHaveValue('new-fixture-key')
  expect(requests).toEqual([['/v2/asr', true], ['/v2/tasks/accepted', true]])
})

test('另一页清除设备密钥后，拒绝丢弃草稿不清除原稿，不重新保存旧密钥', async ({ page, fixture }) => {
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'edited' } }
    if (path === '/v2/tasks/edited') return { json: {
      task_id: 'edited', status: 'completed', result: { segments: [{ text: '初稿', start: 0, end: 1 }] },
    } }
  }
  await page.goto(url)
  await saveKey(page, 'sample-only', true)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await page.locator('.reader .line-text').first().press('F2')
  await page.locator('#line-edit').fill('保留校对')
  await page.locator('#save-edit').click()
  await expect(page.locator('.reader')).toContainText('本页草稿')
  const other = await page.context().newPage()
  await other.goto(url)
  await other.getByRole('button', { name: 'API Key', exact: true }).click()
  await other.getByRole('button', { name: '清除', exact: true }).click()
  await page.bringToFront()
  await expect(page.locator('#sync-key')).toBeEnabled()
  page.once('dialog', dialog => dialog.dismiss())
  await page.locator('#sync-key').click()
  await expect(page.locator('.reader')).toContainText('保留校对')
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBe('["edited"]')
  expect(await page.evaluate(() => localStorage.getItem('asr_remembered_key'))).toBeNull()
  expect(await page.evaluate(() => sessionStorage.getItem('asr_api_key'))).toBeNull()
  page.once('dialog', dialog => dialog.accept())
  await page.locator('#sync-key').click()
  await expect(page.locator('.reader, .recent, #sync-key, .has-key')).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  expect(fixture.calls.filter(path => path === '/v2/tasks/edited')).toHaveLength(1)
})

test('独立标签页继续使用自己的密钥和编号，清除时不影响另一页的设备密钥', async ({ page, fixture }) => {
  const authorized = []
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') return { json: { task_id: 'tab-id' } }
    if (path === '/v2/tasks/tab-id') {
      authorized.push(req.headers().authorization === 'Bearer sample-only')
      return { json: { task_id: 'tab-id', status: 'completed', result: { full_text: '本页稿件' } } }
    }
  }
  await page.goto(url)
  await saveKey(page, 'sample-only', false)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toContainText('本页稿件')
  const other = await page.context().newPage()
  await other.goto(url)
  await saveKey(other, 'new-fixture-key', true)
  await page.reload()
  await expect(page.locator('.reader')).toContainText('本页稿件')
  expect(authorized).toEqual([true, true])
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await expect(page.locator('#access-key')).toHaveValue('sample-only')
  await expect(page.getByRole('checkbox', { name: '在此设备记住密钥' })).not.toBeChecked()
  await page.getByRole('button', { name: '清除', exact: true }).click()
  await page.reload()
  await expect(page.locator('.svc-host.ok')).toBeVisible()
  await expect(page.locator('.has-key, .recent')).toHaveCount(0)
  expect(await other.evaluate(() => localStorage.getItem('asr_remembered_key'))).toBe('new-fixture-key')
})

test('查询连续失败两次后恢复，不会重新上传', async ({ page, fixture }) => {
  let queries = 0
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'abc' } }
    if (path === '/v2/tasks/abc') {
      if (++queries <= 2) return { status: 503, json: {} }
      return { json: { task_id: 'abc', status: 'completed', result: { segments: [{ text: '原任务已完成' }] } } }
    }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.getByText('原任务已完成').first()).toBeVisible({ timeout: 12000 })
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
  expect(queries).toBe(3)
})

test('刷新恢复归档任务时历史库暂不可读，保留原编号并可立即重查', async ({ page, fixture }) => {
  let unavailable = false
  fixture.respond = path => {
    if (path === '/v2/asr') return { json: { task_id: 'archive' } }
    if (path === '/v2/tasks/archive') return unavailable ? { status: 503, json: { detail: '任务历史暂不可用' } } :
      { json: { task_id: 'archive', status: 'completed', result: { full_text: '归档原稿' } } }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('.reader')).toContainText('归档原稿')
  unavailable = true
  await page.reload()
  await expect(page).toHaveURL(url + '?task=archive')
  await expect(page.locator('.result-panel')).toContainText('已保留任务号')
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent'))).toBe('["archive"]')
  unavailable = false
  await page.getByRole('button', { name: '重新查询' }).click()
  await expect(page.locator('.reader')).toContainText('归档原稿')
  expect(fixture.calls.filter(path => path === '/v2/asr')).toHaveLength(1)
  expect(fixture.calls.filter(path => path.startsWith('/v2/tasks')).every(path => path === '/v2/tasks/archive')).toBe(true)
})

test('鉴权失败保留选择，不在输入密钥时自动上传', async ({ page, fixture }) => {
  fixture.respond = path => path === '/v2/asr' ? { status: 401, json: {} } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('#access-key')).toBeVisible()
  await page.locator('#access-key').fill('credential-fixture')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('main')).toContainText(audio.name)
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
})

for (const closed of ['cancelled', 'already_completed', 'not_found']) {
  test('取消响应 ' + closed + ' 后按详情展示，不能宣称删除', async ({ page, fixture }) => {
    fixture.caps.task_history = { intent: true }
    let acted = false
    fixture.respond = (path, request) => {
      if (path === '/v2/asr') return { json: { task_id: 'cancel-id' } }
      if (path !== '/v2/tasks/cancel-id') return
      if (request.method() === 'DELETE') {
        acted = true
        return { json: { status: closed } }
      }
      const status = acted ? closed.replace('already_', '') : 'processing'
      return { json: { status, task_id: 'cancel-id', progress: 0.4,
        result: acted && status !== 'not_found' ? { segments: [{ text: '已收到的内容' }] } : null } }
    }
    await page.goto(url)
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#submit-file').click()
    await page.getByRole('button', { name: '取消任务', exact: true }).first().click()
    await expect(page.locator('main')).toContainText(closed === 'not_found' ? '已过期' : '已收到的内容')
    await expect(page.locator('main')).not.toContainText('已删除')
    if (closed === 'cancelled') await expect(page.locator('main')).toContainText('部分结果')
  })
}

test('响应丢失，没有编号时只引导核对，不伪造任务', async ({ page, fixture }) => {
  fixture.respond = path => path === '/v2/asr' ? { status: 502, body: 'Proxy not available' } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('main')).toContainText('先核对服务任务')
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
  expect(fixture.calls.some(x => x.startsWith('/v2/tasks'))).toBeFalsy()
})

test('同名文件倒序返回，各自的任务和稿件互不覆盖', async ({ page, fixture }) => {
  let release
  const first = new Promise(resolve => { release = resolve })
  let count = 0
  fixture.respond = async path => {
    if (path === '/v2/asr') {
      const id = ++count
      if (id === 1) await first
      return { json: { task_id: String(id) } }
    }
    if (path.startsWith('/v2/tasks/')) {
      const id = path.split('/').pop()
      return { json: { task_id: id, status: 'completed', result: { segments: [{ text: '内容' + id }] } } }
    }
  }
  await page.goto(url)
  for (let n = 1; n <= 2; n++) {
    await page.locator('#audio-input').setInputFiles(audio)
    await page.locator('#submit-file').click()
    await expect.poll(() => count).toBe(n)
  }
  await expect(page.locator('main')).toContainText('内容2')
  release()
  await expect.poll(() => fixture.calls.includes('/v2/tasks/1')).toBe(true)
  await expect(page.locator('main')).not.toContainText('内容1')
  await page.locator('.recent button').last().click()
  await expect(page.locator('main')).toContainText('内容1')
  expect(count).toBe(2)
})

test('已有编号的查询 401 更新密钥后只重查原任务', async ({ page, fixture }) => {
  fixture.respond = (path, req) => {
    if (path === '/v2/asr') return { json: { task_id: 'submitted' } }
    if (path === '/v2/tasks/submitted') {
      if (!req.headers().authorization) return { status: 401, json: {} }
      return { json: { task_id: 'submitted', status: 'completed', result: { segments: [{ text: '恢复原任务' }] } } }
    }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await page.locator('#access-key').fill('new-fixture-key')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('main')).toContainText('恢复原任务')
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
  expect(fixture.calls.filter(x => x === '/v2/tasks/submitted')).toHaveLength(2)
})

test('队列已满后保留文件，重新设置不会直接提交', async ({ page, fixture }) => {
  fixture.respond = path => path === '/v2/asr' ? { status: 503, json: { detail: '任务队列已满' } } : null
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await expect(page.locator('main')).toContainText('队列已满')
  await page.getByRole('button', { name: '保留文件，重新设置' }).click()
  await expect(page.locator('#submit-file')).toBeEnabled()
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
})

test('刷新本页保留会话密钥，关闭后独立新标签页不继承', async ({ page, fixture }) => {
  await page.goto(url)
  await page.getByRole('button', { name: 'API Key', exact: true }).click()
  await page.locator('#access-key').fill('sample-only')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await page.reload()
  await expect(page.locator('.has-key')).toHaveCount(1)
  const context = page.context()
  await page.close()
  const next = await context.newPage()
  await next.goto(url)
  await expect(next.locator('.svc-host.ok')).toBeVisible()
  await expect(next.locator('.has-key')).toHaveCount(0)
  expect(fixture.calls.some(x => x.startsWith('/v2/tasks'))).toBeFalsy()
})

test('列表先于 POST 返回同一编号时，终态和详情仍属于同一个任务', async ({ page, fixture }) => {
  let release
  const waiting = new Promise(resolve => { release = resolve })
  const row = { task_id: 'racing', status: 'processing', wav_name: 'sample.wav' }
  fixture.respond = async path => {
    if (path === '/v2/asr') {
      await waiting
      return { json: { task_id: row.task_id } }
    }
    if (path === '/v2/tasks') return { json: { tasks: [row], total: 1 } }
    if (path === '/v2/tasks/racing') return { json: { ...row, status: 'completed', result: { segments: [{ text: '唯一任务' }] } } }
  }
  await page.goto(url)
  await page.locator('#audio-input').setInputFiles(audio)
  await page.locator('#submit-file').click()
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await expect(page.locator('.task-row').first()).toContainText('处理中')
  release()
  await expect(page.locator('.task-row').first()).toContainText('已完成')
  await page.locator('.task-row').first().click()
  await expect(page.locator('main')).toContainText('唯一任务')
  expect(fixture.calls.filter(x => x === '/v2/asr')).toHaveLength(1)
})

test('从服务任务打开另一项后，标签页恢复能看到上一项终态', async ({ page, fixture }) => {
  const rows = [
    { task_id: 'one', wav_name: 'first.wav', status: 'processing' },
    { task_id: 'two', wav_name: 'next.wav', status: 'completed' },
  ]
  fixture.respond = path => {
    if (path === '/v2/tasks') return { json: { tasks: rows, total: 2 } }
    const row = rows.find(item => path === '/v2/tasks/' + item.task_id)
    if (row) return { json: { ...row, result: row.status === 'completed' ? { segments: [{ text: '正文' + row.task_id }] } : null } }
  }
  await page.goto(url)
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await page.locator('.task-row').filter({ hasText: 'first.wav' }).click()
  await expect(page.getByRole('button', { name: '取消任务', exact: true }).first()).toBeDisabled()
  await expect(page.locator('main')).toContainText('仅能查询进度')
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await page.locator('.task-row').filter({ hasText: 'next.wav' }).click()
  await expect(page.locator('main')).toContainText('正文two')
  rows[0].status = 'completed'
  await page.evaluate(() => {
    for (const hidden of [true, false]) {
      Object.defineProperty(document, 'hidden', { configurable: true, value: hidden })
      document.dispatchEvent(new Event('visibilitychange'))
    }
  })
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  const first = page.locator('.task-row').filter({ hasText: 'first.wav' })
  await expect(first).toContainText('已完成')
  await first.click()
  await expect(page.locator('main')).toContainText('正文one')
})

test('共享历史详情重新鉴权后只查原编号，不存成本页最近提交', async ({ page, fixture }) => {
  fixture.respond = (path, req) => {
    if (path === '/v2/tasks') return { json: { total: 1, tasks: [{ task_id: 'shared', status: 'completed', wav_name: 'meeting.wav' }] } }
    if (path === '/v2/tasks/shared') {
      if (!req.headers().authorization) return { status: 401, json: {} }
      return { json: { task_id: 'shared', status: 'completed', result: { segments: [{ text: '共享稿件' }] } } }
    }
  }
  await page.goto(url)
  await page.getByRole('button', { name: '服务任务', exact: true }).click()
  await page.locator('.task-row').first().click()
  await page.locator('#access-key').fill('new-fixture-key')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.locator('main')).toContainText('共享稿件')
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent') || '')).not.toContain('shared')
  expect(fixture.calls.filter(x => x === '/v2/tasks/shared')).toHaveLength(2)
  expect(fixture.calls).not.toContain('/v2/asr')
})

test('独立任务页支持前进后退，链接刷新只查询原编号，任务过期后留在原地址', async ({ page, fixture }) => {
  const row = { task_id: 'old-001', wav_name: '资料.wav', status: 'completed' }
  let missing = false
  fixture.respond = path => {
    if (path === '/v2/tasks') return { json: { total: 1, tasks: [row] } }
    if (path === '/v2/tasks/old-001') return missing ? { status: 404, json: {} } :
      { json: { ...row, result: { segments: [{ text: '链接稿件' }] } } }
  }
  const detail = url + '?task=old-001'
  await page.goto(url + '/tasks')
  await expect(page.locator('.task-row')).toHaveAttribute('href', '/web-ui?task=old-001')
  await expect(page.locator('.drop,.result-panel')).toHaveCount(0)
  await page.locator('#history-query').fill('资料')
  await page.locator('#history-query').press('Enter')
  await page.locator('.task-row').click()
  await expect(page).toHaveURL(detail)
  await expect(page.locator('.history')).toHaveCount(0)
  await expect(page.locator('.reader')).toContainText('链接稿件')
  await page.goBack()
  await expect(page).toHaveURL(url + '/tasks')
  await expect(page.locator('#history-query')).toHaveValue('资料')
  await page.goForward()
  await expect(page.locator('.reader')).toContainText('链接稿件')
  await page.reload()
  await expect(page).toHaveURL(detail)
  await expect(page.locator('.reader')).toContainText('链接稿件')
  expect(fixture.calls.filter(path => path === '/v2/tasks/old-001')).toHaveLength(2)
  expect(await page.evaluate(() => sessionStorage.getItem('asr_recent') || '')).not.toContain(row.task_id)
  missing = true
  await page.reload()
  await expect(page.locator('.result-panel')).toContainText('任务不存在或已过期')
  await expect(page).toHaveURL(detail)
  expect(fixture.calls).not.toContain('/v2/asr')
})

test('从外部打开含特殊字符的任务地址，异常路径不会被当成查询接口', async ({ page, fixture }) => {
  const id = 'session +#?&'
  fixture.respond = path => {
    if (path === '/v2/tasks/' + encodeURIComponent(id)) return { json: { task_id: id, status: 'not_found' } }
  }
  for (const task of [id, '..', 'x/y']) {
    await page.goto(url + '?task=' + encodeURIComponent(task))
    await expect(page.locator('.result-panel')).toContainText('任务不存在或已过期')
    await expect(page.locator('.drop')).toHaveCount(0)
  }
  expect(fixture.calls.filter(path => path.startsWith('/v2/tasks'))).toEqual(['/v2/tasks/' + encodeURIComponent(id)])
})
