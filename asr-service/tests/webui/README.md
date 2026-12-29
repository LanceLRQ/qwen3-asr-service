# WebUI 检查

在此目录执行 `npm ci --ignore-scripts` 后，可用 `npm run check` 做静态检查。它解析脚本和样式，编译 Vue 模板，检查资源路径与首屏静态依赖。不会导入服务模块、运行页面或访问设备。Node.js 仅供开发检查。

浏览器回归需要单独运行。先在获准的测试环境安装 Chromium（`npx playwright install chromium`），再执行 `npm test`。例如 `npm test -- loading` 只跑加载与隔离相关场景。

测试固定使用 `https://webui.invalid`，由 Playwright 截获本地资源、HTTP 和 WebSocket，页面错误视作失败。用例不启动 ASR、不访问真实声纹库。真实设备、服务与镜像验收需另行执行。

## 候选版本检查

修改 HTML 或 assets 后，在本目录执行 `npm run stamp` 更新 `app/web/version.py` 的 16 位资源版本，再运行 `npm run check` 以只读方式复核摘要。静态脚本以相对路径排序，对路径、字节长度和原始文件内容计算 SHA-256。仓库为这些文本资源固定 LF，检出到不同平台时应得到相同摘要。版本不匹配时检查失败。不要在运行中的服务器上覆盖部分文件。

浏览器脚本按功能分组。`npm test -- loading` 核对加载和凭据，`onboarding` 核对首次使用和不同屏宽，`transcript`、`export` 核对稿件，`stream` 覆盖收尾，`batch`、`speakers` 覆盖任务和声纹，`integration` 覆盖代码示例、帮助、诊断和资源版本。接入用例使用 Bash 的 `-n` 和 Python AST 检查生成文本，不执行生成的代码。

切换部署版本的验证需要独立的 UI 宿主、同源代理和隔离 ASR 服务。用同一份数据核对上一版 UI / 当前 API、当前 UI / 旧 API 和当前 UI / 当前 API，保留提交号、资源摘要、镜像 ID 与服务进程标识。具体操作见[WebUI 指南](../../../docs/webui.md)。

`integration.spec.mjs` 检查当前版本的资源路径、模块失败与重试。`batch.spec.mjs` 和 `loading.spec.mjs` 模拟无历史扩展能力的旧服务。`../unit/api/test_task_history.py` 保留旧的列表和删除请求。以上固定用例均不能证明两个真实版本可互换。

| 组合 | 独立部署验收动作 |
| --- | --- |
| 上一版 UI + 新 API | 保留旧页面，以旧的任务查询参数读取既有记录，另建一项任务，核对正常结束的实时会话和四个入口。旧授权环境中只操作隔离测试记录 |
| 新 UI + `711fe15` API | 只查旧版支持的历史窗口，确认无分页、策略探测、取消或删除请求。提交、查询、导出与实时收尾均需复核 |
| 新 UI + 新 API | 复核分页、鉴权、取消与删除意图，按 WebUI 指南独立切换并回退网页。保留原标签页触发延迟模块加载，新标签页刷新后核对所有版本化路径和服务进程号 |
