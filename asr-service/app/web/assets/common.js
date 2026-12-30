/* Web UI 公共模块（无构建 ES 模块）：应用栏根组件工厂 + 共享 API Key + 内联图标 + 时间格式化。
 * 依赖全局 Vue / naive（vendor 脚本先加载）。
 */
window.AsrCommon = (function () {
  'use strict';
  const { ref, reactive, computed, watch, onMounted, h, createApp } = Vue;

  /* 秒 → mm:ss.ss（分段时间戳） */
  function fmtTime(s) {
    if (s == null) return '--:--.--';
    const ticks = Math.round(s * 100);
    const m = Math.floor(ticks / 6000);
    const sec = ticks % 6000 / 100;
    return String(m).padStart(2, '0') + ':' + sec.toFixed(2).padStart(5, '0');
  }

  /* 毫秒 → mm:ss.ss（实时 final 时间戳） */
  function fmtMs(ms) {
    return ms == null ? '--:--.--' : fmtTime(ms / 1000);
  }

  function popup(dialog, trigger) {
    const box = trigger.getBoundingClientRect();
    dialog.showModal();
    const left = Math.max(8, Math.min(box.right - dialog.offsetWidth, innerWidth - dialog.offsetWidth - 8));
    const top = box.bottom + 6 + dialog.offsetHeight <= innerHeight ? box.bottom + 6 : Math.max(8, box.top - dialog.offsetHeight - 6);
    dialog.style.setProperty('--left', left + 'px');
    dialog.style.setProperty('--top', top + 'px');
  }

  const sceneNames = { silence: '静音', speech: '语音', singing: '歌唱', music: '音乐', other: '其他' };
  function sceneLabel(label) {
    return Object.hasOwn(sceneNames, label) ? tr(sceneNames[label], label[0].toUpperCase() + label.slice(1)) : label;
  }
  function sceneCls(label) {
    const key = (label || '').toLowerCase();
    if (Object.hasOwn(sceneNames, key)) return 'scene-' + key;
    // 同一自定义事件在各页保持同色，不依赖出现顺序。
    let hash = 0;
    for (const char of key) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
    return 'scene-extra-' + hash % 4;
  }

  /* ISO 时间 → "YYYY-MM-DD HH:MM:SS" */
  function fmtDate(iso) {
    return iso ? iso.replace('T', ' ').substring(0, 19) : '--';
  }

  /* 字节数 → "x.xx MB"（文件大小展示） */
  function fmtBytes(n) {
    return (n / 1024 / 1024).toFixed(2) + ' MB';
  }

  /* 说话人徽标取色：标签字母 → 固定 8 色板下标（app.css .spk-0 ~ .spk-7，同标签恒同色） */
  function spkIdx(label) { return ((label.charCodeAt(0) - 65) % 8 + 8) % 8; }

  /* —— i18n：双态 zh/en；初始 = localStorage 显式选择 > 浏览器语言自动检测 —— */
  const locale = ref(localStorage.getItem('asr_lang')
    || ((navigator.language || '').toLowerCase().startsWith('zh') ? 'zh' : 'en'));
  watch(locale, v => { document.documentElement.lang = v === 'zh' ? 'zh-CN' : 'en'; }, { immediate: true });
  /* 仅显式切换才落 localStorage——保留"从未选择过"状态供文档页按浏览器语言跳版本 */
  function setLang(v) { locale.value = v; localStorage.setItem('asr_lang', v); }
  function langChosen() { return localStorage.getItem('asr_lang') != null; }
  /* 文案工厂：各页字典就近定义；t() 内读 locale.value，模板/computed 随切换自动重渲染。
   * 占位符 {0}/{1} 按位替换；缺词回退中文再回退 key（漏译可见、不报错）。 */
  function makeT(dict) {
    return (key, ...args) => {
      let s = (dict[locale.value] || {})[key];
      if (s == null) s = (dict.zh || {})[key];
      if (s == null) return key;
      return args.length ? s.replace(/\{(\d+)\}/g, (m, i) => (args[i] != null ? String(args[i]) : m)) : s;
    };
  }

  /* 应用栏共享文案 */
  const COMMON_M = {
    zh: {
      'nav.offline': '文件转写', 'nav.tasks': '任务队列', 'nav.stream': '实时转写', 'nav.speakers': '说话人库', 'nav.api': 'API v2', 'nav.docs': '帮助与接入',
      'key.hint': '服务密钥（未启用鉴权时可留空）',
      'theme.auto': '主题：跟随系统', 'theme.light': '主题：浅色', 'theme.dark': '主题：深色',
      'lang.title': '切换语言 / Switch language',
      'svc.checking': '服务状态检测中…', 'svc.ready': '服务就绪', 'svc.notReady': '服务未就绪：', 'svc.unreachable': '服务不可达',
      'model.title': '模型信息', 'model.mode': '运行模式', 'model.device': '设备', 'model.modelSize': '模型规格',
      'model.asrBackend': 'ASR 后端', 'model.vadBackend': 'VAD 后端', 'model.puncBackend': '标点后端',
      'model.align': '词级对齐', 'model.punc': '标点恢复', 'model.speaker': '说话人分离', 'model.speakerDb': '声纹库',
      'model.configFile': '配置文件', 'model.on': '开', 'model.off': '关', 'model.none': '未加载',
      'model.unavailable': '服务信息暂不可用',
    },
    en: {
      'nav.offline': 'Transcribe', 'nav.tasks': 'Task queue', 'nav.stream': 'Live', 'nav.speakers': 'Speakers', 'nav.api': 'API v2', 'nav.docs': 'Help & API',
      'key.hint': 'Service key (optional if access is public)',
      'theme.auto': 'Theme: system', 'theme.light': 'Theme: light', 'theme.dark': 'Theme: dark',
      'lang.title': '切换语言 / Switch language',
      'svc.checking': 'Checking service…', 'svc.ready': 'Service ready', 'svc.notReady': 'Service not ready: ', 'svc.unreachable': 'Service unreachable',
      'model.title': 'Model info', 'model.mode': 'Mode', 'model.device': 'Device', 'model.modelSize': 'Model size',
      'model.asrBackend': 'ASR backend', 'model.vadBackend': 'VAD backend', 'model.puncBackend': 'Punc backend',
      'model.align': 'Word align', 'model.punc': 'Punctuation', 'model.speaker': 'Diarization', 'model.speakerDb': 'Voiceprint DB',
      'model.configFile': 'Config file', 'model.on': 'on', 'model.off': 'off', 'model.none': 'none',
      'model.unavailable': 'Service info unavailable',
    },
  };
  const ct = makeT(COMMON_M);

  const tr = (zh, en) => locale.value === 'zh' ? zh : en;
  function docLink(slug) {
    const en = locale.value === 'en';
    return '/web-ui/docs/' + (slug === 'readme' ? (en ? 'readme' : 'readme_zh') : slug + (en ? '_en' : ''));
  }
  const taskPage = ref(location.pathname === '/web-ui/tasks');
  const service = reactive({ checking: true, failures: [], health: null, caps: null, checkedAt: null, auth: 'unknown', credentialChange: 0 });
  // 错误记录只存在于当前页面。未知字符串、错误正文与请求路径一律不记录。
  const failureCodes = new Set(['NETWORK', 'UPSTREAM', 'MICROPHONE', 'CAPABILITIES', 'TASK_FAILED',
    'speaker_db_disabled', 'model_tag_mismatch', 'invalid_config', 'enroll_failed', 'backlog_overflow',
    'session_timeout', 'frame_too_large', 'feed_failed', 'params_ignored', 'auxiliary_failed', 'internal']);
  function recordFailure(code) {
    if (Number.isInteger(code) && code >= 400 && code <= 599) code = 'HTTP_' + code;
    else if ([1006, 1008, 1011, 1013].includes(code)) code = 'WS_' + code;
    else if (!failureCodes.has(code)) return;
    if (service.failures[0] !== code) service.failures.unshift(code);
    if (service.failures.length > 5) service.failures.pop();
  }
  const ready = computed(() => !service.checking && service.health?.status === 'ready');
  const keyDialog = ref(null);
  const legacy = ref(!!localStorage.getItem('asr_api_key'));
  const remembered = 'asr_remembered_key';
  const rememberedVersion = 'asr_remembered_version';
  // 本页单独清除密钥时保留空串，避免刷新后接管另一标签页记住的身份。
  const storedKey = () => sessionStorage.getItem('asr_api_key') ?? localStorage.getItem(remembered) ?? '';
  const apiKey = ref(storedKey());
  const isRemembered = () => !!apiKey.value && apiKey.value === localStorage.getItem(remembered);
  const rememberKey = ref(isRemembered());
  // 设备凭据只用随机版本关联本标签页的最近编号，不保存任何密钥派生值。
  const storedVersion = () => sessionStorage.getItem('asr_api_key') !== null || !localStorage.getItem(remembered)
    ? '' : localStorage.getItem(rememberedVersion) || 'legacy';
  let keyVersion = storedVersion();
  function clearRecent() {
    sessionStorage.removeItem('asr_recent');
    // 浏览器的前进、后退记录也随本标签页的凭据失效，不在地址中存储任何凭据。
    sessionStorage.setItem('asr_task_scope', crypto.getRandomValues(new Uint32Array(2)).join('-'));
  }
  function bindRecent(version) {
    keyVersion = version;
    if (version) sessionStorage.setItem('asr_recent_version', version);
    else sessionStorage.removeItem('asr_recent_version');
  }
  if (keyVersion !== (sessionStorage.getItem('asr_recent_version') || '')) {
    clearRecent();
    bindRecent(keyVersion);
  }
  function allowKeyChange(external) {
    service.keyBlocked = false;
    return window.dispatchEvent(new CustomEvent('asr-key-change', { cancelable: true, detail: { external } }));
  }
  function syncStoredKey(external) {
    if (external && service.keyPending) return;
    const key = storedKey();
    const version = storedVersion();
    if (key === apiKey.value && version === keyVersion) {
      service.keyPending = false;
      rememberKey.value = isRemembered();
      return;
    }
    // 上传回执和未保存草稿仍属原身份。暂缓切换时不改编号绑定，也不回写已撤销的密钥。
    if (!allowKeyChange(external)) {
      service.keyPending = true;
      rememberKey.value = isRemembered();
      return;
    }
    service.keyPending = false;
    clearRecent();
    bindRecent(version);
    resetPolicy();
    service.auth = 'unknown';
    apiKey.value = key;
    service.credentialChange++;
  }
  // 后退缓存恢复时，先核对凭据，再让各页恢复任务和设备状态。
  window.addEventListener('pageshow', event => { if (event.persisted) syncStoredKey(true); }, { capture: true });
  window.addEventListener('storage', event => {
    if (event.key === null || event.key === remembered || event.key === rememberedVersion) syncStoredKey(true);
  });
  function authHeaders() {
    return apiKey.value ? { Authorization: 'Bearer ' + apiKey.value } : {};
  }
  const keyState = ref('');
  // /health 和 /capabilities 是公开的。只有先确认匿名请求被拒，才能判定服务验证过密钥。
  // 草稿不走业务 request，避免 401 改变当前身份、暂停队列或重开对话框。
  async function probeKey(value, signal) {
    if (!service.caps) return { state: 'unavailable' };
    if (service.caps.task_history?.policy !== true) return { state: 'unsupported' };
    const get = headers => fetch('/v2/policy', {
      headers, signal, redirect: 'error', cache: 'no-store', credentials: 'omit',
    });
    try {
      let response = await get({});
      const required = response.status === 401;
      if (required) {
        response = await get({ Authorization: 'Bearer ' + value });
        if (response.status === 401) return { state: 'invalid' };
      }
      if (response.status === 403) return { state: 'forbidden' };
      if (response.ok) {
        const policy = await response.json();
        if (typeof policy?.task_persistence === 'boolean') return { state: required ? 'verified' : 'public', policy };
      }
    } catch {
      // 离线、超时、重定向和代理错误页都不能说明凭据无效。
    }
    return { state: 'unavailable' };
  }
  function saveKey(value, remember, result = {}) {
    const next = value.trim();
    const changed = !next || next !== apiKey.value || service.auth === 'denied';
    if (changed && !allowKeyChange(false)) return;
    localStorage.removeItem('asr_api_key');
    legacy.value = false;
    const deviceKey = localStorage.getItem(remembered);
    if (next && remember) {
      if (deviceKey !== next) {
        localStorage.setItem(remembered, next);
        localStorage.setItem(rememberedVersion, crypto.getRandomValues(new Uint32Array(2)).join('-'));
      }
    } else if (deviceKey && deviceKey === apiKey.value) {
      localStorage.removeItem(remembered);
      localStorage.removeItem(rememberedVersion);
    }
    if (!remember && (next || localStorage.getItem(remembered))) sessionStorage.setItem('asr_api_key', next);
    else sessionStorage.removeItem('asr_api_key');
    bindRecent(storedVersion());
    if (service.keyPending) service.auth = 'unknown';
    service.keyPending = service.keyBlocked = false;
    if (changed) {
      clearRecent();
      apiKey.value = next;
      resetPolicy();
      service.credentialChange++;
    }
    service.auth = 'unknown';
    keyState.value = result.state || '';
    if (result.policy) service.policy = result.policy;
    keyDialog.value?.close();
  }
  function openKey() {
    if (keyDialog.value && !keyDialog.value.open) keyDialog.value.showModal();
  }
  function reportAuth(status) {
    if (status === 401) {
      service.auth = 'denied';
      keyState.value = apiKey.value ? 'invalid' : '';
      openKey();
    } else if (status >= 200 && status < 300) service.auth = 'ok';
  }

  // fetch 没有上传字节事件。仅在需要传输进度时换用 XHR，响应沿用同一套鉴权和错误处理。
  function upload(url, body, headers, onUpload) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', url);
      for (const [key, value] of Object.entries(headers)) xhr.setRequestHeader(key, value);
      xhr.upload.addEventListener('progress', onUpload);
      xhr.upload.addEventListener('load', onUpload);
      xhr.addEventListener('load', () => resolve(new Response(xhr.responseText || null, { status: xhr.status })));
      xhr.addEventListener('error', () => reject(new TypeError('Upload failed')));
      xhr.addEventListener('abort', () => reject(new DOMException('Upload aborted', 'AbortError')));
      xhr.send(body);
    });
  }

  // 只有业务请求可以更新授权状态。绝不将请求头、URL 或异常正文直接呈现给用户。
  async function request(path, init = {}, onUpload) {
    const credential = apiKey.value;
    const headers = { ...authHeaders(), ...init.headers };
    const url = '/v2/' + path;
    const response = await (onUpload ? upload(url, init.body, headers, onUpload)
      : fetch(url, { ...init, headers, cache: 'no-store' })).catch(error => {
      if (credential === apiKey.value && error.name !== 'AbortError') recordFailure('NETWORK');
      throw error;
    });
    if (apiKey.value !== credential) throw new DOMException('Credential changed', 'AbortError');
    if (response.status === 401) reportAuth(401);
    const data = await response.json().catch(() => null);
    if (apiKey.value !== credential) throw new DOMException('Credential changed', 'AbortError');
    if (!response.ok || !data) {
      recordFailure(response.status);
      if (typeof data?.detail === 'string') recordFailure(data.detail);
      throw Object.assign(new Error('HTTP ' + response.status), { status: response.status, detail: data?.detail });
    }
    reportAuth(response.status);
    return data;
  }

  let checking;
  // 面板可复用当前密钥验证时取回的策略。公共能力探测始终不带凭据。
  let policyRequest;
  async function loadPolicy() {
    if (service.caps?.task_history?.policy !== true || service.policy || service.policyLoading) return;
    const version = service.credentialChange;
    const flight = policyRequest = new AbortController();
    service.policyLoading = true;
    service.policyFailed = false;
    const timer = setTimeout(() => flight.abort(), 15000);
    try {
      const data = await request('policy', { signal: flight.signal });
      if (version === service.credentialChange && flight === policyRequest) service.policy = data;
    } catch {
      if (flight === policyRequest) service.policyFailed = true;
    } finally {
      clearTimeout(timer);
      if (flight === policyRequest) service.policyLoading = false;
    }
  }
  function resetPolicy() {
    policyRequest?.abort();
    policyRequest = null;
    service.policy = null;
    service.policyLoading = service.policyFailed = false;
  }

  async function refreshService() {
    if (checking) return checking;
    resetPolicy();
    service.checking = true;
    const get = async name => {
      const response = await fetch('/v2/' + name, { cache: 'no-store', signal: AbortSignal.timeout(10000) });
      if (!response.ok) recordFailure(response.status);
      if (response.ok || (name === 'health' && response.status === 503)) return response.json();
      return null;
    };
    checking = Promise.allSettled([get('health'), get('capabilities')]);
    const [health, caps] = await checking;
    service.health = health.value || null;
    service.caps = caps.value || null;
    if (!service.health) recordFailure('NETWORK');
    else if (!service.caps) recordFailure('CAPABILITIES');
    service.checkedAt = new Date().toISOString();
    service.checking = false;
    checking = null;
  }

  /* —— 内联 SVG 图标（feather 风格 stroke 路径，'|' 分隔多条 path）—— */
  const ICONS = {
    panel: 'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z|M9 4v16|M16 9l-3 3 3 3',
    offline: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z|M14 2v6h6|M8 14v1m3-4v7m3-5v3m3-2v1',
    speakers: 'M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2|M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0z|M16 4a3 3 0 0 1 0 6m2 5a5 5 0 0 1 4 5v1',
    docs: 'M12 6C9 4 5 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1z|M12 6v14',
    api: 'M7 7l-5 5 5 5|M17 7l5 5-5 5|M14 3l-4 18',
    sliders: 'M3 7h3m4 0h11M3 17h11m4 0h3|M10 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0z|M18 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z',
    history: 'M3 12a9 9 0 1 1 2.6 6.4|M3 5v7h6|M12 7v5l3 2',
    pause: 'M8 5v14M16 5v14',
    sort: 'M6 20V4M2 8l4-4 4 4M13 6h9M13 12h6M13 18h3',
    filter: 'M3 5h18M6 12h12M10 19h4',
    trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
    edit: 'M15 5l4 4|M4 20l5-1L21 7a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15z',
    menu: 'M3 6h18|M3 12h18|M3 18h18',
    close: 'M6 6l12 12|M6 18L18 6',
    arrow: 'M4 12h16|M14 6l6 6-6 6',
    back: 'M20 12H4|M10 6l-6 6 6 6',
    logo: 'M3 10v4|M7 7v10|M11 3v18|M15 8v8|M19 6v12',
    upload: 'M12 16V4|M8 8l4-4 4 4|M4 20h16',
    download: 'M12 4v12|M8 12l4 4 4-4|M4 20h16',
    search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0z|M16 16l5 5',
    volume: 'M3 9h4l5-5v16l-5-5H3z|M16 8a6 6 0 0 1 0 8|M19 5a10 10 0 0 1 0 14',
    mute: 'M3 9h4l5-5v16l-5-5H3z|M16 9l6 6m0-6-6 6',
    copy: 'M9 8h11v13H9z|M15 5V3H4v13h2',
    play: 'M6 4l14 8-14 8V4z',
    stop: 'M7 7h10v10H7z',
    mic: 'M12 2a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0V5a3 3 0 0 1 3-3z|M19 11a7 7 0 0 1-14 0|M12 18v4|M8 22h8',
    file: 'M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z|M13 2v7h7',
    doc: 'M4 6h16|M4 12h16|M4 18h10',
    check: 'M4 12l5 5L20 6',
    list: 'M8 6h13|M8 12h13|M8 18h13|M3.5 6h.01|M3.5 12h.01|M3.5 18h.01',
    refresh: 'M23 4v6h-6|M20.49 15a9 9 0 1 1-2.12-9.36L23 10',
    key: 'M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4',
    sun: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10z|M12 1v2|M12 21v2|M4.22 4.22l1.42 1.42|M18.36 18.36l1.42 1.42|M1 12h2|M21 12h2|M4.22 19.78l1.42-1.42|M18.36 5.64l1.42-1.42',
    moon: 'M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z',
    auto: 'M2 5h20v12H2z|M8 21h8|M12 17v4',
    chev: 'M6 9l6 6 6-6',
    chip: 'M5 5h14v14H5z|M9 9h6v6H9z|M9 2v3|M15 2v3|M9 19v3|M15 19v3|M2 9h3|M2 15h3|M19 9h3|M19 15h3',
    info: 'M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20z|M12 8v5|M12 16h.01',
  };
  const AIcon = {
    name: 'AIcon',
    props: { name: { type: String, required: true }, size: { type: [Number, String], default: 16 } },
    setup(props) {
      return () => h('svg', {
        'aria-hidden': 'true', viewBox: '0 0 24 24', width: props.size, height: props.size,
        fill: 'none', stroke: 'currentColor', 'stroke-width': 1.7,
        'stroke-linecap': 'round', 'stroke-linejoin': 'round',
        style: 'flex-shrink:0;vertical-align:-2px;',
      }, (ICONS[props.name] || '').split('|').map(d => h('path', { d })));
    },
  };

  const themeMode = ref(localStorage.getItem('asr_theme') || 'light');
  // 接入和诊断都可单独失败或重试。展开之前不加载面板及其依赖。
  const ToolPanel = {
    props: { kind: String, source: String, options: Object },
    setup(props) {
      const Body = Vue.shallowRef(null);
      const failed = ref(false), expanded = ref(false), loading = ref(false);
      let attempt = 0;
      async function load() {
        if (Body.value || loading.value) return;
        loading.value = true;
        failed.value = false;
        const suffix = attempt ? '?retry=' + attempt : '';
        try {
          const module = await (props.kind === 'diagnostics' ? import('./diagnostics.js' + suffix) : import('./examples.js' + suffix));
          Body.value = module.default;
        } catch {
          attempt++;
          failed.value = true;
        } finally {
          loading.value = false;
        }
      }
      return { tr, Body, failed, loading, expanded, load };
    },
    template: `
      <details class="tool-panel" :data-panel="kind" @toggle="expanded = $event.target.open; expanded && load()">
        <summary>{{ kind === 'diagnostics' ? tr('诊断与最近失败', 'Diagnostics and recent failures') :
          tr('接入示例', 'Integration examples') }}</summary>
        <component v-if="expanded && Body" :is="Body" :source="source" :options="options"></component>
        <button v-else-if="failed" class="btn" @click="load">{{ tr('加载失败，点击重试', 'Load failed. Try again') }}</button>
        <p v-else-if="loading" role="status">{{ tr('载入中…', 'Loading…') }}</p>
      </details>`,
  };

  // 浮层按视口定位，保持在原对话框内，避免跨滚动列裁剪或被模态层遮挡。
  let closeHelp;
  const FieldHelp = {
    props: { field: String, label: String, text: String },
    setup() {
      const trigger = ref(null), tip = ref(null);
      let pinned = false, leaveTimer, anchor;
      function close() {
        clearTimeout(leaveTimer);
        pinned = false;
        if (closeHelp === close) closeHelp = null;
        if (tip.value) tip.value.hidden = true;
        document.removeEventListener('keydown', dismiss);
        document.removeEventListener('pointerdown', dismiss);
        document.removeEventListener('scroll', dismiss, true);
        window.removeEventListener('resize', close);
      }
      function dismiss(event) {
        if (event.type === 'scroll' && trigger.value.getBoundingClientRect().top === anchor) return;
        if (event.type === 'keydown') {
          if (event.key !== 'Escape') return;
          event.preventDefault();
        } else if (trigger.value.contains(event.target) || tip.value.contains(event.target)) return;
        close();
      }
      function show() {
        clearTimeout(leaveTimer);
        if (closeHelp !== close) closeHelp?.();
        closeHelp = close;
        const box = trigger.value.getBoundingClientRect();
        anchor = box.top;
        const el = tip.value;
        el.hidden = false;
        const left = Math.min(box.left, innerWidth - el.offsetWidth - 12);
        const above = box.top - el.offsetHeight - 6;
        el.style.left = Math.max(12, left) + 'px';
        el.style.top = Math.max(8, above >= 8 ? above : Math.min(box.bottom + 6, innerHeight - el.offsetHeight - 8)) + 'px';
        document.addEventListener('keydown', dismiss);
        document.addEventListener('pointerdown', dismiss);
        document.addEventListener('scroll', dismiss, true);
        window.addEventListener('resize', close);
      }
      function leave() {
        if (!pinned && document.activeElement !== trigger.value) leaveTimer = setTimeout(close, 160);
      }
      function toggle() {
        if (pinned) return close();
        pinned = true;
        show();
      }
      Vue.onBeforeUnmount(close);
      return { tr, trigger, tip, show, leave, close, toggle };
    },
    template: `
      <span class="field-help" @pointerenter="$event.pointerType === 'mouse' && show()" @pointerleave="leave">
        <button ref="trigger" type="button" :aria-label="label + tr('说明', ' help')" :aria-describedby="'tip-' + field"
          :data-help="field" @click.prevent="toggle" @focus="show" @blur="close">
          <span aria-hidden="true">?</span>
        </button>
        <span ref="tip" role="tooltip" :id="'tip-' + field" hidden><strong>{{ label }}</strong>{{ text }}</span>
      </span>`,
  };

  // 回听按钮和分项开关互相独立。虚拟列表复用行时，不能把展开状态带给另一条事件。
  const SceneEntry = {
    props: { scores: Object, label: String, field: String },
    emits: ['resize'],
    setup(props, { emit }) {
      const opened = Vue.shallowRef(null);
      const expanded = computed(() => !!props.scores && opened.value === props.scores);
      function toggle(event) {
        opened.value = expanded.value ? null : props.scores;
        const entry = event.currentTarget.parentElement;
        Vue.nextTick(() => {
          if (expanded.value) entry.scrollIntoView({ block: 'nearest', inline: 'nearest' });
          emit('resize');
        });
      }
      return { tr, sceneLabel, expanded, toggle };
    },
    template: `
      <div class="scene-entry">
        <slot></slot>
        <button v-if="scores && Object.keys(scores).length" type="button" class="score-toggle"
          :aria-label="sceneLabel(label) + tr('分项得分', ' category scores')" :title="tr('分项得分', 'Category scores')"
          :aria-expanded="expanded" @click="toggle"><a-icon name="chev" size="15"></a-icon></button>
        <div v-if="expanded" class="event-scores">
          <div class="score-title">{{ tr('分项得分', 'Category scores') }}
            <field-help :field="field" :label="tr('分项得分', 'Category scores')"
              :text="tr('各类声音分别计分，可以同时出现，合计不一定是 100%。主标签由服务按场景规则判定。',
                'Categories are scored independently and can overlap. They need not add up to 100%. The service applies scene rules to choose the main label.')"></field-help>
          </div>
          <div class="score-line" v-for="(score, key) in scores" :key="key">
            <span>{{ sceneLabel(key) }}</span>
            <span class="score-track" aria-hidden="true"><i :style="{ width: Math.min(100, score * 100) + '%' }"></i></span>
            <span>{{ Math.round(score * 100) }}%</span>
          </div>
        </div>
      </div>`,
  };

  const AppBar = {
    setup() {
      const draft = ref(apiKey.value);
      const statusDialog = ref(null);
      const themeIcon = computed(() => ({ auto: 'auto', light: 'sun', dark: 'moon' }[themeMode.value]));
      const themeLabel = computed(() => ct('theme.' + themeMode.value));
      function cycleTheme() {
        const order = ['auto', 'light', 'dark'];
        themeMode.value = order[(order.indexOf(themeMode.value) + 1) % order.length];
        localStorage.setItem('asr_theme', themeMode.value);
      }
      const draftState = ref('');
      const keyMessage = state => ({
        checking: tr('正在验证…', 'Checking…'),
        verified: tr('密钥已验证', 'Key verified'),
        invalid: tr('密钥无效', 'Invalid key'),
        public: tr('无需密钥', 'Key not required'),
        forbidden: tr('访问被拒绝', 'Access denied'),
        unavailable: tr('暂时无法验证', 'Cannot verify now'),
        unsupported: tr('未验证', 'Unverified'),
      })[state];
      let draftCheck;
      function cancelCheck() {
        draftCheck?.abort();
        draftCheck = null;
        draftState.value = '';
      }
      function resetDraft() {
        cancelCheck();
        draft.value = apiKey.value;
        rememberKey.value = isRemembered();
      }
      watch(draft, cancelCheck, { flush: 'sync' });
      watch(() => service.credentialChange, () => {
        service.failures.length = 0;
        keyState.value = '';
        resetDraft();
      }, { flush: 'sync' });
      // 首次加载、设备密钥跨页同步和重新连接都要复验。保存时已验证的结果可直接复用。
      watch([() => service.checking, () => service.credentialChange], async ([busy], _, cleanup) => {
        if (busy) { keyState.value = ''; return; }
        if (!apiKey.value || keyState.value) return;
        const check = new AbortController();
        const timer = setTimeout(() => check.abort(), 8000);
        let current = true;
        cleanup(() => { current = false; check.abort(); });
        keyState.value = 'checking';
        const result = await probeKey(apiKey.value, check.signal);
        clearTimeout(timer);
        if (!current || keyState.value !== 'checking') return;
        keyState.value = result.state;
        if (result.policy) service.policy = result.policy;
      });
      async function verify(save = false) {
        const value = draft.value.trim();
        if (!value) return saveKey('', false);
        cancelCheck();
        const check = draftCheck = new AbortController();
        draftState.value = 'checking';
        const timer = setTimeout(() => check.abort(), 8000);
        const result = await probeKey(value, check.signal);
        clearTimeout(timer);
        if (draftState.value !== 'checking' || check !== draftCheck || !keyDialog.value.open) return;
        draftState.value = result.state;
        if (value === apiKey.value) keyState.value = result.state;
        if (save && ['verified', 'public', 'unsupported'].includes(result.state)) saveKey(value, rememberKey.value, result);
      }
      function migrate() {
        draft.value = localStorage.getItem('asr_api_key') || '';
        rememberKey.value = false;
        verify(true);
      }
      const compact = ref(localStorage.getItem('asr_sidebar') === 'collapsed');
      watch(compact, value => localStorage.setItem('asr_sidebar', value ? 'collapsed' : 'open'));
      const languageOpen = ref(false);
      const languageButton = ref(null);
      function closeLanguage() {
        languageOpen.value = false;
        languageButton.value.focus();
      }
      const version = document.documentElement.dataset.webVersion;
      const menu = ref(false);
      const menuButton = ref(null);
      function collapse() {
        if (!menu.value) return;
        menu.value = false;
        menuButton.value.focus();
      }
      const files = ['/web-ui', '/web-ui/tasks'].includes(location.pathname);
      const active = computed(() => files ? (taskPage.value ? 'tasks' : 'offline') :
        location.pathname.startsWith('/web-ui/docs/api/v2') ? 'api' : location.pathname.split('/')[2]);
      function switchPage(event, id) {
        if (!files || !['offline', 'tasks'].includes(id) || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        if (id === 'offline' && !taskPage.value) return;
        event.preventDefault();
        taskPage.value = id === 'tasks';
      }
      const links = computed(() => ({
        offline: '/web-ui', tasks: '/web-ui/tasks', stream: '/web-ui/stream', speakers: '/web-ui/speakers',
        docs: docLink('readme'), api: docLink('api/v2'),
      }));
      const svcClass = computed(() => service.checking ? '' : ready.value ? 'ok' : service.health ? 'warn' : 'off');
      const status = computed(() => service.checking ? ct('svc.checking') : ready.value ? ct('svc.ready') :
        service.health ? tr('服务未就绪', 'Service not ready') : ct('svc.unreachable'));
      const auth = computed(() => keyMessage(keyState.value) || (service.auth === 'denied' ? tr('需要有效密钥', 'Valid key required') :
        service.auth === 'ok' ? tr('业务请求已获准', 'Request accepted') :
        apiKey.value ? tr('已填写，尚未验证', 'Key not verified') : tr('尚未验证', 'Not checked')));
      const shownState = computed(() => draftState.value || (draft.value === apiKey.value ? keyState.value : ''));
      const features = computed(() => {
        const c = service.caps;
        if (!c) return [];
        const available = value => value === true ? tr('可用', 'Available') :
          value === false ? tr('当前服务未提供', 'Not offered') : tr('未确认', 'Unknown');
        return [
          [tr('要求 API Key', 'Key required'), keyState.value === 'public' ? tr('否', 'No') :
            ['verified', 'invalid'].includes(keyState.value) || service.auth === 'denied' ? tr('是', 'Yes') :
            service.auth === 'ok' && !apiKey.value ? tr('本次无需', 'No, for last request') : tr('未确认', 'Unknown')],
          [ct('nav.offline'), available(c.offline_api)],
          [tr('词时间', 'Word timestamps'), available(c.word_timestamps)],
          [tr('区分说话人', 'Separate speakers'), available(c.speaker_labels)],
          [tr('声音事件', 'Sound events'), available(c.audio_tagging)],
          [ct('nav.stream'), c.stream?.enabled ?
            (c.stream.partial_results ? tr('边说边出字', 'Partial results') : tr('停顿后出整句', 'After pauses')) : available(c.stream?.enabled)],
        ];
      });
      const rows = computed(() => {
        const health = service.health;
        if (!health) return [];
        return [['mode', 'mode'], ['device', 'device'], ['modelSize', 'model_size'], ['asrBackend', 'asr_backend'],
          ['vadBackend', 'vad_backend'], ['puncBackend', 'punc_backend'], ['align', 'align_enabled'],
          ['punc', 'punc_enabled'], ['speaker', 'speaker_enabled'], ['speakerDb', 'speaker_db_enabled']]
          .filter(([, key]) => typeof health[key] === 'boolean' || (typeof health[key] === 'string' &&
            /^(standard|remote|vllm|cuda(?::\d+)?|cpu|mps|npu|qwen_asr|openvino|onnx|pytorch|disabled|\d+(?:\.\d+)?b)$/i.test(health[key])))
          .map(([label, key]) => [ct('model.' + label), typeof health[key] === 'boolean' ?
            ct(health[key] ? 'model.on' : 'model.off') : health[key]]);
      });
      onMounted(() => {
        refreshService();
        if (legacy.value) openKey();
      });
      return { tr, t: ct, locale, features, compact, version, menu, menuButton, collapse, setLang, languageOpen, languageButton, closeLanguage, active, links, switchPage, cycleTheme, themeIcon, themeLabel,
        keyDialog, apiKey, openKey, draft, remember: rememberKey, resetDraft, legacy, saveKey,
        migrate, verify, keyState, keyMessage, draftState, shownState,
        statusDialog, status, auth, svcClass, service, refreshService, rows };
    },
    template: `
      <div class="appbar-inner" :class="{ compact }" @keydown.esc="collapse" @focusout="!$event.currentTarget.contains($event.relatedTarget) && (menu = false)">
        <button ref="menuButton" class="iconbtn mobile-menu" aria-controls="main-nav" :aria-expanded="menu"
                :aria-label="tr('导航菜单', 'Navigation menu')" @click="menu = !menu">
          <a-icon :name="menu ? 'close' : 'menu'" size="21"></a-icon>
        </button>
        <div class="brand">
          <button class="iconbtn rail-toggle" :title="compact ? tr('展开侧栏', 'Expand sidebar') : tr('收起侧栏', 'Collapse sidebar')"
            :aria-label="tr('切换侧栏', 'Toggle sidebar')" aria-controls="main-nav" :aria-expanded="!compact" @click="compact = !compact">
            <a-icon name="logo" size="26"></a-icon><a-icon name="panel" size="22"></a-icon>
          </button>
          <a href="/web-ui" aria-label="Qwen3-ASR"><a-icon name="logo" size="26"></a-icon><span>Qwen3-ASR</span></a>
        </div>
        <nav id="main-nav" @click="menu = false" class="appnav" :class="{ expanded: menu }" :aria-label="tr('主导航', 'Main navigation')">
          <span class="nav-caption">{{ tr('工作台', 'Workspace') }}</span>
          <a v-for="(href, id) in links" :key="id" :href="href" @click="switchPage($event, id)" :class="{ active: id === active }" :title="t('nav.' + id)"
             :aria-label="t('nav.' + id)" :aria-current="id === active ? 'page' : null">
            <a-icon :name="id === 'stream' ? 'mic' : id === 'tasks' ? 'history' : id" size="18"></a-icon><span>{{ t('nav.' + id) }}</span>
          </a>
          <span class="nav-version">WebUI · {{ version }}</span>
        </nav>
        <div class="section-path">
          <span>{{ t('nav.' + active) }}</span>
        </div>
        <div class="appbar-right">
          <button class="iconbtn svc-host" :class="svcClass" :title="status" :aria-label="status"
                  @click="statusDialog.showModal()">
            <span class="svc-badge"></span><span class="status-label">{{ status }}</span><a-icon name="chev" size="14"></a-icon>
          </button>
          <button class="iconbtn key-button" :class="{ 'has-key': apiKey }" :data-state="keyState" :title="'API Key · ' + auth" aria-label="API Key" aria-describedby="key-status" @click="openKey">
            <a-icon name="key"></a-icon>
            <a-icon v-if="keyState" class="key-mark" :name="keyState === 'verified' ? 'check' :
              keyState === 'invalid' || keyState === 'forbidden' ? 'close' : 'info'" size="12"></a-icon>
            <span id="key-status" aria-live="polite">{{ keyMessage(keyState) }}</span>
          </button>
          <div class="language-menu" @keydown.esc.stop="closeLanguage"
               @focusout="!$event.currentTarget.contains($event.relatedTarget) && (languageOpen = false)">
            <button class="iconbtn lang-btn" ref="languageButton" :title="t('lang.title')" :aria-label="t('lang.title')"
              :aria-expanded="languageOpen" aria-controls="ui-languages" @click="languageOpen = !languageOpen">
              {{ locale === 'zh' ? '中' : 'EN' }}<a-icon name="chev" size="12"></a-icon>
            </button>
            <div v-show="languageOpen" id="ui-languages">
              <button v-for="(label, code) in { zh: '简体中文', en: 'English' }" :key="code" :lang="code"
                :aria-pressed="locale === code" @click="setLang(code); closeLanguage()">
                {{ label }}<a-icon v-if="locale === code" name="check"></a-icon>
              </button>
            </div>
          </div>
          <button class="iconbtn" :title="themeLabel" :aria-label="themeLabel" @click="cycleTheme"><a-icon :name="themeIcon"></a-icon></button>
        </div>
        <dialog ref="statusDialog" class="sheet" aria-labelledby="service-title">
          <h2 id="service-title" aria-live="polite">{{ status }}</h2>
          <p v-if="service.checkedAt">{{ tr('最近检查', 'Last checked') }} · {{ service.checkedAt }}</p>
          <div class="model-row"><span>API Key</span><strong>{{ auth }}</strong></div>
          <p v-if="!service.caps">{{ tr('暂时无法确认服务能力，请检查同源 API 连接。', 'Capabilities unknown. Check your API connection.') }}</p>
          <div v-for="[name, value] in features" :key="name" class="model-row"><span>{{ name }}</span><strong>{{ value }}</strong></div>
          <details v-if="rows.length">
            <summary>{{ t('model.title') }}</summary>
            <div v-for="[key, value] in rows" :key="key" class="model-row"><span class="k">{{ key }}</span><span class="v">{{ value }}</span></div>
          </details>
          <tool-panel kind="diagnostics"></tool-panel>
          <div class="actions">
            <button class="btn" :disabled="service.checking" @click="refreshService">{{ tr('重新检查', 'Check again') }}</button>
            <button class="btn" @click="statusDialog.close()">{{ tr('关闭', 'Close') }}</button>
          </div>
        </dialog>
        <dialog ref="keyDialog" class="sheet" aria-labelledby="key-title" @close="resetDraft">
          <form @submit.prevent="verify(true)" autocomplete="off">
            <h2 id="key-title">API Key</h2>
            <template v-if="legacy">
              <p>{{ tr('发现旧版保存的密钥。可移入当前标签页，或清除旧值。', 'An older key is stored. Move it to this tab or clear it.') }}</p>
              <button type="button" class="btn" @click="migrate">{{ tr('移到本标签页', 'Move to this tab') }}</button>
            </template>
            <label for="access-key">{{ t('key.hint') }}</label>
            <div class="verify-line">
              <input id="access-key" v-model="draft" type="password" autocomplete="off" autofocus aria-describedby="key-feedback"
                :aria-invalid="shownState === 'invalid'">
              <button type="button" class="btn" @click="verify()" :disabled="!draft.trim() || service.checking || draftState === 'checking'">
                {{ tr('验证密钥', 'Verify key') }}</button>
            </div>
            <p role="status" id="key-feedback" :data-state="shownState">
              {{ keyMessage(shownState) || (draft === apiKey ? auth : tr('保存时自动验证', 'Checked when you save')) }}
              <span v-if="shownState === 'invalid'">{{ tr('，请检查后重试。', '· Check the value and try again.') }}</span>
              <span v-if="shownState === 'public'">{{ tr('，此服务允许匿名访问，无法判断密钥是否正确。', '· Anonymous access is enabled. Key validity is unknown.') }}</span>
              <span v-if="shownState === 'unsupported'">{{ tr('，当前服务未提供验证接口。', '· This service has no verification endpoint.') }}</span>
              <span v-if="shownState === 'forbidden'">{{ tr('，请核对服务访问权限。', '· Check service permissions.') }}</span>
              <span v-if="shownState === 'unavailable'">{{ tr('，请检查连接后重试。', '· Check the connection and retry.') }}</span>
            </p>
            <p class="note">{{ tr('任务按当前站点隔离。更换同域代理后端前，请清除密钥和本页任务记录。', 'Tasks belong to this site. Clear the key and tab history before switching a proxy to another service.') }}</p>
            <p v-if="service.keyBlocked" role="alert">{{ tr('请等当前上传返回，再更新密钥。', 'Wait for the current upload before changing keys.') }}</p>
            <label><input v-model="remember" type="checkbox"> {{ tr('在此设备记住密钥', 'Remember on this device') }}</label>
            <p>{{ remember ? tr('密钥将以明文保存在浏览器，请勿在共享设备使用。', 'Stored in this browser as plain text. Avoid shared devices.') :
              tr('默认仅本标签页有效。', 'Only used in this tab by default.') }}</p>
            <div class="actions">
              <button type="button" class="btn" @click="saveKey('', false)">{{ tr('清除', 'Clear') }}</button>
              <button type="button" class="btn" @click="keyDialog.close()">{{ tr('关闭', 'Close') }}</button>
              <button class="btn primary" type="submit" :disabled="service.checking || draftState === 'checking'">{{ tr('保存', 'Save') }}</button>
            </div>
          </form>
        </dialog>
      </div>`,
  };

  function mountApp(AppBody) {
    const app = createApp({
      components: AppBody ? { 'app-body': AppBody } : {},
      setup() {
        const osTheme = naive.useOsTheme();
        const isDark = computed(() => (themeMode.value === 'auto' ? osTheme.value === 'dark' : themeMode.value === 'dark'));
        const theme = computed(() => (isDark.value ? naive.darkTheme : null));
        watch(isDark, v => document.body.classList.toggle('dark', v), { immediate: true });
        const themeOverrides = computed(() => ({
          common: {
            primaryColor: isDark.value ? '#82d3df' : '#1b6c80',
            primaryColorHover: isDark.value ? '#abe3ec' : '#134f61',
            primaryColorPressed: isDark.value ? '#63bdcc' : '#123f50',
            primaryColorSuppl: isDark.value ? '#82d3df' : '#1b6c80',
            borderRadius: '6px', fontSize: '14px', fontSizeSmall: '14px', fontSizeTiny: '13px',
            fontFamily: '"IBM Plex Sans", -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif',
            textColorBase: isDark.value ? '#f2f3f3' : '#131416',
            textColor1: isDark.value ? '#f2f3f3' : '#131416', textColor2: isDark.value ? '#f2f3f3' : '#131416',
            textColor3: isDark.value ? '#b6babc' : '#5d5f60', cardColor: isDark.value ? '#1b1c1d' : '#fff',
            bodyColor: isDark.value ? '#111213' : '#f2f5f6',
          },
        }));
        const naiveLocale = computed(() => (locale.value === 'zh' ? naive.zhCN : naive.enUS));
        const naiveDateLocale = computed(() => (locale.value === 'zh' ? naive.dateZhCN : naive.dateEnUS));
        return { theme, themeOverrides, naiveLocale, naiveDateLocale };
      },
    });
    app.use(naive);
    app.component('a-icon', AIcon);
    app.component('field-help', FieldHelp);
    app.component('scene-entry', SceneEntry);
    app.component('app-bar', AppBar);
    app.component('tool-panel', ToolPanel);
    app.mount('#app');
    document.getElementById('web-boot')?.remove();
  }

  return { taskPage, docLink, popup, sceneLabel, sceneCls, recordFailure, fmtTime, fmtMs, fmtDate, fmtBytes, spkIdx, apiKey, authHeaders, mountApp, tr,
    service, ready, refreshService, openKey, syncStoredKey, reportAuth, request, loadPolicy, locale, setLang, langChosen, makeT };
})();
