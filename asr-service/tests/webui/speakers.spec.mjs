import { test, expect, url, audio } from './fixtures/mock.mjs'

test.use({ locale: 'zh-CN' })
const base = '/v2/speakers'
const key = 'credential-fixture'
const leak = 'Authorization: Bearer credential-fixture /private/service'
const sample = { ...audio, name: 'second.wav' }
const button = (scope, name) => scope.getByRole('button', { name, exact: true })
const speaker = (page, id) => page.locator('[data-speaker="' + id + '"]')
const fail = (status, detail) => ({ status, json: { detail } })

// 固定摘要与详情分别返回，只有用例明确提供的操作才有成功回执。
function library(fixture) {
  fixture.caps.speaker_identification = true
  const date = '2026-10-01T10:00:00'
  const records = [
    { id: 'alpha', name: '张岚', source: 'manual', note: '研发', created_at: date,
      templates: [{ id: 7, dur_sec: 6.22, created_at: date }] },
    { id: 'beta', name: '说话人_02', source: 'auto', note: '', created_at: date, templates: [] },
  ]
  const api = { records, calls: [], writes: [] }
  fixture.respond = async (path, req) => {
    if (!path.startsWith(base) && path !== '/v2/policy') return
    const call = { path, method: req.method(), auth: req.headers().authorization, body: req.postDataBuffer()?.toString() }
    api.calls.push(call)
    if (call.method !== 'GET') api.writes.push(call)
    const reply = await api.respond?.(call)
    if (reply) return reply
    if (call.method !== 'GET') return fail(405, 'unexpected write')
    if (path === base) return { json: { total: records.length,
      speakers: records.map(({ templates, ...row }) => ({ ...row, template_count: templates.length })) } }
    const row = records.find(r => path === base + '/' + r.id)
    return row ? { json: { ...row, model_tag: 'voice-v1', updated_at: date } } : fail(404, 'missing')
  }
  return api
}

async function visit(page) {
  await page.addInitScript(value => sessionStorage.setItem('asr_api_key', value), key)
  await page.goto(url + '/speakers')
}

function form(page) {
  const dialog = page.locator('main dialog')
  return { dialog, name: dialog.locator('[name=name]'), note: dialog.locator('[name=note]'),
    files: dialog.locator('[type=file]'), consent: dialog.locator('[name=consent]'),
    submit: dialog.locator('[type=submit]'), cancel: dialog.locator('.actions [type=button]') }
}

test('无凭据不取库和策略，授权后本地搜索与来源筛选，详情仅按用户选择读取', async ({ page, fixture }) => {
  const api = library(fixture)
  fixture.caps.task_history = { policy: true }
  api.respond = ({ path }) => path === '/v2/policy' && { json: {
    task_persistence: true, speaker_auto_enroll: true, stream_speaker_auto_enroll: false, speaker_store_audio: true,
  } }
  await page.goto(url + '/speakers')
  await expect(button(page, '配置 API Key')).toBeVisible()
  expect(api.calls).toEqual([])
  await button(page, '配置 API Key').click()
  await page.locator('#access-key').fill(key)
  await button(page.getByRole('dialog'), '保存').click()
  await expect(page.locator('main')).toContainText('文件 开 · 实时 关')
  const search = page.getByRole('searchbox')
  for (const text of ['张', '研发', 'ALPHA']) {
    await search.fill(text)
    await expect(speaker(page, 'alpha')).toBeVisible()
    await expect(speaker(page, 'beta')).toHaveCount(0)
  }
  await search.clear()
  await page.getByRole('combobox').selectOption('auto')
  await expect(speaker(page, 'alpha')).toHaveCount(0)
  await expect(speaker(page, 'beta')).toContainText('模板 0')
  await page.getByRole('combobox').selectOption('manual')
  expect(api.calls.map(call => [call.path, call.auth])).toEqual([['/v2/policy', undefined], [base, 'Bearer ' + key]])
  const row = speaker(page, 'alpha')
  await button(row, '详情').click()
  await expect(row).toContainText('voice-v1')
  await expect(row).toContainText('#7 · 6.2 s')
  await button(row, '收起').click()
  await button(page, '登记到库').click()
  await expect(form(page).dialog).toContainText('会保留登记和追加的音频')
  expect(api.calls.map(call => call.path)).toEqual(['/v2/policy', base, base + '/alpha'])
  expect(api.calls.slice(1).every(call => call.auth === 'Bearer ' + key)).toBe(true)
  expect(fixture.calls.filter(path => /worklet|recorder|stream\.js|\.wav|\/tasks|\/asr/.test(path))).toEqual([])
})

test('多样本登记逐次同意，拒绝时保留表单，修改姓名或文件使原授权失效', async ({ page, fixture }) => {
  const api = library(fixture)
  api.respond = ({ method }) => {
    if (method !== 'POST') return
    if (api.writes.length === 1) return fail(400, '登记样本有效语音不足（1.2s < 3s）' + leak)
    api.records.push({ id: 'gamma', name: '陈易', source: 'manual', templates: [{}, {}] })
    return { status: 201, json: { speaker_id: 'gamma', name: '陈易', templates: 2, quality_hint: '建议补充不同场景的样本' } }
  }
  await visit(page)
  await expect(page.locator('main')).toContainText('可能产生持久记录')
  await button(page, '登记到库').click()
  const { dialog, name, note, files, consent, submit } = form(page)
  await expect(dialog).toContainText('样本留存策略未知')
  await expect(consent).not.toBeChecked()
  await name.fill('旧姓名')
  await files.setInputFiles(sample)
  await consent.check()
  await name.fill('陈易')
  await expect(files).toHaveValue('')
  await expect(consent).not.toBeChecked()
  await note.fill(' 设计 ')
  await files.setInputFiles([audio, sample])
  await expect(submit).toBeDisabled()
  await dialog.locator('form').evaluate(node => node.requestSubmit())
  expect(api.writes).toEqual([])
  await consent.check()
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('有效语音不足')
  await expect(dialog).not.toContainText(key)
  await expect(name).toHaveValue('陈易')
  await expect(note).toHaveValue(' 设计 ')
  expect(await files.evaluate(node => node.files.length)).toBe(2)
  await expect(consent).not.toBeChecked()
  await consent.check()
  await files.setInputFiles([sample, audio])
  await expect(consent).not.toBeChecked()
  await expect(submit).toBeDisabled()
  await consent.check()
  await submit.click()
  await expect(page.locator('main')).toContainText('已新建说话人')
  await expect(page.locator('main')).toContainText('建议补充不同场景的样本')
  await expect(speaker(page, 'gamma')).toBeVisible()
  expect(api.writes).toHaveLength(2)
  for (const call of api.writes) {
    expect(call).toMatchObject({ method: 'POST', path: base, auth: 'Bearer ' + key })
    expect(call.body).toContain('name="name"\r\n\r\n陈易')
    expect(call.body).toContain('name="note"\r\n\r\n设计')
    expect(call.body).toContain('name="consent"\r\n\r\ntrue')
    expect(call.body.match(/name="files"; filename="/g)).toHaveLength(2)
  }
  expect(api.calls.some(call => call.path === '/v2/policy')).toBe(false)
  await button(page, '登记到库').click()
  await expect(name).toHaveValue('')
  await expect(files).toHaveValue('')
  await expect(consent).not.toBeChecked()
})

test('单文件匹配只发 file，区分质量拒绝、未匹配、已匹配及相似度零', async ({ page, fixture }) => {
  const api = library(fixture)
  const replies = [fail(400, '识别样本含多个说话人' + leak), fail(400, '音频格式转换失败: ' + leak),
    fail(413, leak), { json: { matched: false } }, { json: { matched: true, name: '张岚', speaker_id: 'alpha', score: 0 } }]
  api.respond = ({ method }) => method === 'POST' && replies.shift()
  await visit(page)
  const { dialog, files, submit } = form(page)
  await button(page, '匹配声纹库').click()
  await expect(dialog).toContainText('不会新建或追加声纹')
  await files.setInputFiles(audio)
  expect(api.writes).toHaveLength(0)
  for (const issue of ['多个说话人', '无法解码', '文件过大']) {
    await submit.click()
    await expect(dialog.getByRole('alert')).toContainText(issue)
    await expect(dialog).not.toContainText(key)
  }
  await submit.click()
  await expect(page.locator('main')).toContainText('未匹配到说话人，未登记')
  await button(page, '匹配声纹库').click()
  await expect(files).toHaveValue('')
  await files.setInputFiles(sample)
  await submit.click()
  await expect(page.locator('main')).toContainText('已匹配库中说话人 · 张岚 · alpha · 相似度 0')
  expect(api.writes).toHaveLength(5)
  for (const call of api.writes) {
    expect(call.path).toBe(base + '/identify')
    expect(call.body.match(/(?:^|; )name="[^"]+"/g)).toEqual(['; name="file"'])
  }
})

test('取消追加不传样本，换人重新选择与授权，失败重试后只更新目标模板', async ({ page, fixture }) => {
  const api = library(fixture)
  api.respond = ({ method }) => {
    if (method !== 'POST') return
    if (api.writes.length === 1) return fail(400, '追加样本有效语音不足')
    api.records[1].templates.push({ id: 9, dur_sec: 8.2, created_at: '2026-10-02' })
    return { status: 201, json: { speaker_id: 'beta', templates: 1 } }
  }
  await visit(page)
  const { dialog, files, consent, submit } = form(page)
  for (const id of ['alpha', 'beta']) {
    const row = speaker(page, id)
    await button(row, '详情').click()
    await button(row, '追加模板').click()
    await expect(dialog).toContainText(id)
    await expect(files).toHaveValue('')
    await expect(consent).not.toBeChecked()
    await files.setInputFiles(id === 'alpha' ? audio : sample)
    await expect(submit).toBeDisabled()
    await consent.check()
    if (id === 'alpha') await page.keyboard.press('Escape')
  }
  expect(api.writes).toEqual([])
  await submit.click()
  await expect(dialog).toContainText('有效语音不足')
  await expect(consent).not.toBeChecked()
  await expect(submit).toBeDisabled()
  await consent.check()
  await submit.click()
  await expect(page.locator('main')).toContainText('已追加模板')
  await expect(speaker(page, 'beta')).toContainText('#9 · 8.2 s')
  expect(api.writes).toHaveLength(2)
  for (const call of api.writes) {
    expect(call.path).toBe(base + '/beta/templates')
    expect(call.body).toContain('name="file"; filename="second.wav"')
    expect(call.body).not.toMatch(/sample\.wav|name="files"|name="consent"/)
  }
  await button(speaker(page, 'beta'), '追加模板').click()
  await expect(files).toHaveValue('')
  await expect(consent).not.toBeChecked()
})

test('改名与清空备注只 PATCH 选中对象，硬删除需确认目标与后果，取消不写库', async ({ page, fixture }) => {
  const api = library(fixture)
  api.respond = ({ method, body }) => {
    if (method === 'PATCH') return { json: Object.assign(api.records[0], JSON.parse(body)) }
    if (method === 'DELETE') {
      api.records.shift()
      return { json: { speaker_id: 'alpha', deleted: true } }
    }
  }
  await visit(page)
  const row = speaker(page, 'alpha')
  const { dialog, name, note, submit, cancel } = form(page)
  await button(row, '改名 / 备注').click()
  await name.fill('  ')
  await expect(submit).toBeDisabled()
  await name.fill(' 张新 ')
  await note.clear()
  await submit.click()
  await expect(row).toContainText('张新')
  expect(JSON.parse(api.writes[0].body)).toEqual({ name: '张新', note: '' })
  await button(row, '删除').click()
  await expect(dialog).toContainText('张新 · alpha')
  await expect(dialog).toContainText('全部声纹模板和留存音频，无法恢复')
  await cancel.click()
  expect(api.writes.map(call => call.method)).toEqual(['PATCH'])
  await button(row, '删除').click()
  await button(dialog, '确认删除').click()
  await expect(page.locator('main')).toContainText('已删除说话人')
  await expect(row).toHaveCount(0)
  await expect(speaker(page, 'beta')).toBeVisible()
  expect(api.writes.map(call => [call.method, call.path])).toEqual([['PATCH', base + '/alpha'], ['DELETE', base + '/alpha']])
})

for (const explicit of [false, true]) {
  test((explicit ? '服务明确报告模型失配' : '服务未声明可识别') + '时仍可查看并删除最后一个模板', async ({ page, fixture }) => {
    const api = library(fixture)
    fixture.caps.speaker_identification = explicit
    api.respond = ({ method }) => {
      if (method === 'POST') return fail(503, 'model_tag_mismatch')
      if (method === 'DELETE') {
        api.records[0].templates = []
        return { json: { speaker_id: 'alpha', template_id: 7, remaining: 0, hint: '请补充样本或删除说话人' } }
      }
    }
    await visit(page)
    const row = speaker(page, 'alpha')
    const { files, dialog, submit, cancel } = form(page)
    if (explicit) {
      await button(page, '匹配声纹库').click()
      await files.setInputFiles(sample)
      await submit.click()
      await expect(page.locator('main')).toContainText('声纹模型版本不一致')
    } else {
      await expect(page.locator('main')).toContainText('登记、追加和匹配不可用')
      await expect(page.locator('main')).not.toContainText('声纹模型版本不一致')
    }
    await expect(button(page, '匹配声纹库')).toBeDisabled()
    await expect(button(page, '登记到库')).toBeDisabled()
    await button(row, '详情').click()
    await expect(button(row, '追加模板')).toBeDisabled()
    await button(row, '删除模板').click()
    await expect(dialog).toContainText('张岚 · alpha · #7')
    await cancel.click()
    expect(api.writes.filter(call => call.method === 'DELETE')).toHaveLength(0)
    await button(row, '删除模板').click()
    await submit.click()
    await expect(page.locator('main')).toContainText('请补充样本或删除说话人')
    await expect(row).toContainText('模板 0')
    await expect(row).toContainText('说话人仍在库中')
    await expect(button(row, '删除')).toBeEnabled()
    await expect(button(row, '改名 / 备注')).toBeEnabled()
    expect(api.writes.at(-1)).toMatchObject({ method: 'DELETE', path: base + '/alpha/templates/7' })
    expect(api.writes.filter(call => call.method === 'POST')).toHaveLength(Number(explicit))
  })
}

test('登记鉴权过期时清空旧库与授权，换凭据仅重查新库，不重放上传', async ({ page, fixture }) => {
  const api = library(fixture)
  api.respond = ({ method }) => method === 'POST' && fail(401, leak)
  await visit(page)
  const { name, files, consent, submit } = form(page)
  await button(page, '登记到库').click()
  await name.fill('旧数据')
  await files.setInputFiles(audio)
  await consent.check()
  await submit.click()
  await expect(page.locator('main')).toContainText('鉴权失败（401）')
  await expect(speaker(page, 'alpha')).toHaveCount(0)
  await expect(page.locator('main')).not.toContainText(key)
  api.records.shift()
  await page.locator('#access-key').fill('new-fixture-key')
  await button(page.getByRole('dialog'), '保存').click()
  await expect(speaker(page, 'beta')).toBeVisible()
  await expect(speaker(page, 'alpha')).toHaveCount(0)
  await button(page, '登记到库').click()
  await expect(files).toHaveValue('')
  await expect(name).toHaveValue('')
  await expect(consent).not.toBeChecked()
  expect(api.calls.at(-1).auth).toBe('Bearer new-fixture-key')
  expect(api.writes).toHaveLength(1)
  expect(api.writes[0].body).not.toContain('name="note"')
})

test('未启用、普通故障与恢复分开处理，错误不回显服务详情', async ({ page, fixture }) => {
  const api = library(fixture)
  const errors = [fail(503, 'speaker_db_disabled'), fail(503, leak)]
  api.respond = () => errors.shift()
  await visit(page)
  await expect(page.locator('main')).toContainText('声纹库未启用')
  await button(page, '刷新').click()
  await expect(page.locator('main')).toContainText('请求失败')
  await expect(page.locator('main')).not.toContainText(key)
  await button(page, '刷新').click()
  await expect(speaker(page, 'alpha')).toBeVisible()
  expect(api.writes).toEqual([])
})

test('策略逐项区分未知与关闭，详情重试后若声纹库停用则收起表单与旧列表', async ({ page, fixture }) => {
  const api = library(fixture)
  fixture.caps.task_history = { policy: true }
  let missing = true
  api.respond = ({ path, method }) => {
    if (path === '/v2/policy') return { json: {
      speaker_auto_enroll: null, stream_speaker_auto_enroll: true, speaker_store_audio: false,
    } }
    if (path === base + '/alpha' && missing) return fail(404, leak)
    if (method === 'POST') return fail(503, 'speaker_db_disabled')
  }
  await visit(page)
  await expect(page.locator('main')).toContainText('文件 未知 · 实时 开')
  const row = speaker(page, 'alpha')
  await button(row, '详情').click()
  await expect(row).toContainText('找不到说话人或模板')
  await expect(row).not.toContainText(key)
  missing = false
  await button(row, '重试').click()
  await button(row, '追加模板').click()
  const { dialog, files, consent, submit } = form(page)
  await expect(dialog).toContainText('不保留登记和追加的音频')
  await files.setInputFiles(audio)
  await consent.check()
  await submit.click()
  await expect(page.locator('main')).toContainText('声纹库未启用')
  await expect(dialog).not.toBeVisible()
  await expect(row).toHaveCount(0)
  expect(api.writes).toHaveLength(1)
})

test('迟到详情不覆盖选中对象，上传等待中禁止重复提交且停止等待后需核对结果', async ({ page, fixture }) => {
  const api = library(fixture)
  let detailDone, uploadDone
  const detail = new Promise(resolve => { detailDone = resolve })
  const upload = new Promise(resolve => { uploadDone = resolve })
  api.respond = ({ path, method }) => {
    if (method === 'POST') return upload
    if (path === base + '/alpha') return detail
  }
  await visit(page)
  await button(speaker(page, 'alpha'), '详情').click()
  await expect.poll(() => api.calls.at(-1).path).toBe(base + '/alpha')
  await button(speaker(page, 'beta'), '详情').click()
  await expect(speaker(page, 'beta')).toContainText('已无模板')
  detailDone({ json: api.records[0] })
  await button(speaker(page, 'beta'), '追加模板').click()
  const { dialog, files, consent, submit, cancel } = form(page)
  await files.setInputFiles(audio)
  await consent.check()
  await submit.click()
  await expect.poll(() => api.writes.length).toBe(1)
  await expect(submit).toBeDisabled()
  await dialog.locator('form').evaluate(node => node.requestSubmit())
  await cancel.click()
  uploadDone({ status: 201, json: { speaker_id: 'beta', templates: 1 } })
  await expect(page.locator('main')).toContainText('无法确认操作结果')
  await expect(speaker(page, 'beta')).toContainText('已无模板')
  expect(api.writes).toHaveLength(1)
  expect(api.writes[0].path).toBe(base + '/beta/templates')
})

test('英文窄屏可操作详情和确认窗，保留旧刷新入口', async ({ page, fixture }) => {
  const api = library(fixture)
  api.records[0].name = 'LongName'.repeat(20)
  await page.setViewportSize({ width: 360, height: 700 })
  await page.addInitScript(() => localStorage.setItem('asr_lang', 'en'))
  await visit(page)
  const row = speaker(page, 'alpha')
  await expect(page.locator('.library-refresh')).toHaveText('Refresh')
  await button(row, 'Details').click()
  await button(row, 'Add template').click()
  const { dialog, cancel } = form(page)
  await expect(dialog).toContainText('Audio retention unknown')
  await expect(cancel).toHaveText('Cancel')
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  await cancel.click()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  expect(api.writes).toHaveLength(0)
})

test('切换试听样本及时释放旧 URL，不上传，改名和取消均清空试听', async ({ page, fixture }) => {
  const api = library(fixture)
  await visit(page)
  await page.evaluate(() => {
    const revoke = URL.revokeObjectURL
    window.revoked = []
    URL.revokeObjectURL = value => { window.revoked.push(value); revoke(value) }
  })
  await button(page, '登记到库').click()
  const { name, files, cancel, consent, dialog } = form(page)
  await name.fill('试听')
  await files.setInputFiles([audio, sample])
  const player = dialog.locator('audio')
  const first = await player.getAttribute('src')
  expect(first).toMatch(/^blob:/)
  await dialog.getByRole('combobox', { name: '试听样本' }).selectOption('1')
  const second = await player.getAttribute('src')
  expect(second).not.toBe(first)
  await consent.check()
  await name.fill('其他人')
  await expect(player).toHaveCount(0)
  await expect(consent).not.toBeChecked()
  await files.setInputFiles(audio)
  const third = await player.getAttribute('src')
  await cancel.click()
  await expect(player).toHaveCount(0)
  expect(await page.evaluate(() => window.revoked)).toEqual([first, second, third])
  expect(api.writes).toEqual([])
})

test('大库按页渲染，跨页检索只查本地，桌面详情固定，手机在选中行展开', async ({ page, fixture }) => {
  const api = library(fixture)
  for (let i = 2; i < 115; i++) api.records.push({ ...api.records[0], name: '讲者' + i, id: 'id-' + i })
  await page.setViewportSize({ width: 1440, height: 800 })
  await visit(page)
  const list = page.locator('.library-rows'), panel = page.locator('.voice-detail')
  await expect(list.locator('article')).toHaveCount(50)
  await button(speaker(page, 'alpha'), '详情').click()
  await expect(panel).toContainText('6.2 s')
  const initial = await panel.boundingBox()
  expect(initial.x).toBeGreaterThan((await list.boundingBox()).x + (await list.boundingBox()).width)
  await list.evaluate(el => { el.scrollTop = el.scrollHeight })
  await expect(panel).toBeInViewport()
  expect((await panel.boundingBox()).y).toBe(initial.y)
  await button(page, '下一页').click()
  await expect(panel).toHaveCount(0)
  await expect(speaker(page, 'id-50')).toBeInViewport()
  await page.getByRole('searchbox').fill('讲者114')
  await expect(list.locator('article')).toHaveCount(1)
  await expect(speaker(page, 'id-114')).toBeVisible()
  expect(api.calls.map(call => call.path)).toEqual([base, base + '/alpha'])
  await page.getByRole('searchbox').clear()
  await page.setViewportSize({ width: 360, height: 720 })
  const row = speaker(page, 'id-45')
  await button(row, '详情').click()
  await expect(panel).toBeInViewport()
  await expect(button(row, '追加模板')).toBeInViewport()
  expect(await list.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  await button(row, '关闭详情').click()
  await expect(button(row, '详情')).toBeFocused()
  expect(api.writes).toEqual([])
})
