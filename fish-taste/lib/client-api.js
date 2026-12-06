/**
 * @local/fish-taste 客户端 SDK（纯 ESM，零依赖）
 *
 * - 浏览器 / Electron 渲染进程 / Tauri WebView / Node 20+ 均可直接 `import`；
 * - 不引用任何 Node 内置模块，也不硬编码 `window`：`fetch` 与 `apiBase` 均可注入；
 * - `client.js`（DSH 第一图层入口）因 DSH ModuleLoader 不解析相对路径，内联了与本文件
 *   等价的实现；改动契约时请两处同步，并跑 `node --test test/client.test.mjs`。
 *
 * 统一信封：`{ ok: boolean, version: 1, data?: any, code?: string, error?: string }`
 */

export const FISH_TASTE_API_VERSION = 1
export const DEFAULT_API_BASE = '/fish-taste/api/v1'
export const DEFAULT_TIMEOUT_MS = 15000

/** 全局页签总线挂载点：`window.__FISH_HOME_HUB__` */
export const FISH_HOME_HUB_KEY = '__FISH_HOME_HUB__'
/**
 * 早于鱼鱼厨房加载的扩展插件可以先把页签定义 push 进这个数组：
 * `(window.__FISH_HOME_HUB_PENDING__ ||= []).push({ id, title, render })`
 * 总线建立时会逐个注册；之后该数组被替换为「push 即注册」的对象。
 */
export const FISH_HOME_HUB_PENDING_KEY = '__FISH_HOME_HUB_PENDING__'
export const FISH_HOME_HUB_VERSION = 1

/** 内置 5 大页签 id，外部扩展不能占用 */
export const BUILTIN_TAB_IDS = Object.freeze(['market', 'fridge', 'kitchen', 'records', 'recipes'])

/** 与后端约定、UI 需要精准引导的错误码 */
export const ERROR_CODES = Object.freeze({
  INSUFFICIENT_FUNDS: 'INSUFFICIENT_FUNDS',
  MISSING_INGREDIENTS: 'MISSING_INGREDIENTS',
  EXPIRED_INGREDIENTS: 'EXPIRED_INGREDIENTS',
  // 以下为 SDK 自身产生的错误码
  FETCH_UNAVAILABLE: 'FETCH_UNAVAILABLE',
  NETWORK_ERROR: 'NETWORK_ERROR',
  TIMEOUT: 'TIMEOUT',
  BAD_RESPONSE: 'BAD_RESPONSE',
  API_ERROR: 'API_ERROR',
})

export class FishTasteApiError extends Error {
  constructor(message, { code = ERROR_CODES.API_ERROR, status = 0, data, method, path, cause } = {}) {
    super(message || '鱼鱼厨房请求失败')
    this.name = 'FishTasteApiError'
    this.code = code
    this.status = status
    this.data = data
    this.method = method
    this.path = path
    if (cause !== undefined) this.cause = cause
  }
}

export function isFishTasteApiError(err, code) {
  return Boolean(err) && err.name === 'FishTasteApiError' && (code === undefined || err.code === code)
}

/** 把查询参数对象转成 `?a=1&b=2`；跳过 undefined / null / 空字符串。 */
export function buildQuery(params) {
  if (!params || typeof params !== 'object') return ''
  const parts = []
  for (const key of Object.keys(params)) {
    const value = params[key]
    if (value === undefined || value === null) continue
    if (typeof value === 'string' && value.trim() === '') continue
    if (typeof value === 'number' && !Number.isFinite(value)) continue
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
  }
  return parts.length > 0 ? `?${parts.join('&')}` : ''
}

function trimBase(baseUrl) {
  const raw = typeof baseUrl === 'string' && baseUrl.trim() ? baseUrl.trim() : DEFAULT_API_BASE
  return raw.replace(/\/+$/, '')
}

async function readPayload(res) {
  try {
    if (typeof res.text === 'function') {
      const text = await res.text()
      if (!text) return { parsed: false, value: null }
      try {
        return { parsed: true, value: JSON.parse(text) }
      } catch {
        return { parsed: false, value: null }
      }
    }
    if (typeof res.json === 'function') {
      return { parsed: true, value: await res.json() }
    }
  } catch {
    // fall through
  }
  return { parsed: false, value: null }
}

/**
 * 创建鱼鱼厨房 REST 客户端。
 *
 * @param {object} [options]
 * @param {string} [options.baseUrl='/fish-taste/api/v1'] 独立 APP 可传 `http://127.0.0.1:<port>/fish-taste/api/v1`
 * @param {Function} [options.fetchImpl=globalThis.fetch]
 * @param {object|Function} [options.headers={}] 自定义鉴权头；也可传返回对象的函数（每次请求时取值）
 * @param {string} [options.credentials='same-origin'] 同源跑在 DSH 内时自动带上登录 cookie / session
 * @param {number} [options.timeoutMs=15000] 0 表示不限时
 */
export function createFishTasteApi({
  baseUrl = DEFAULT_API_BASE,
  fetchImpl = globalThis.fetch,
  headers = {},
  credentials = 'same-origin',
  timeoutMs = DEFAULT_TIMEOUT_MS,
} = {}) {
  const base = trimBase(baseUrl)

  function resolveFetch() {
    const f = typeof fetchImpl === 'function' ? fetchImpl : globalThis.fetch
    if (typeof f !== 'function') return null
    // 浏览器原生 fetch 脱离 window 调用会 Illegal invocation，这里统一绑回 globalThis
    return f === globalThis.fetch ? f.bind(globalThis) : f
  }

  function resolveHeaders() {
    try {
      const extra = typeof headers === 'function' ? headers() : headers
      return extra && typeof extra === 'object' ? extra : {}
    } catch {
      return {}
    }
  }

  async function request(method, path, { query, body, signal } = {}) {
    const verb = String(method || 'GET').toUpperCase()
    const rawPath = typeof path === 'string' ? path : String(path ?? '')
    const urlPath = `${rawPath.startsWith('/') ? '' : '/'}${rawPath}`
    const url = `${base}${urlPath}${buildQuery(query)}`
    const doFetch = resolveFetch()
    if (!doFetch) {
      throw new FishTasteApiError('当前环境没有可用的 fetch，无法连接鱼鱼厨房后台', {
        code: ERROR_CODES.FETCH_UNAVAILABLE,
        method: verb,
        path: urlPath,
      })
    }

    const init = {
      method: verb,
      credentials,
      headers: {
        Accept: 'application/json',
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...resolveHeaders(),
      },
    }
    if (body !== undefined) init.body = JSON.stringify(body)

    const controller = typeof AbortController === 'function' ? new AbortController() : null
    let timedOut = false
    let timer = null
    if (controller) {
      init.signal = controller.signal
      if (signal && typeof signal.addEventListener === 'function') {
        if (signal.aborted) controller.abort()
        else signal.addEventListener('abort', () => controller.abort(), { once: true })
      }
      if (Number.isFinite(timeoutMs) && timeoutMs > 0) {
        timer = setTimeout(() => {
          timedOut = true
          controller.abort()
        }, timeoutMs)
      }
    } else if (signal) {
      init.signal = signal
    }

    let res
    try {
      res = await doFetch(url, init)
    } catch (err) {
      if (timer) clearTimeout(timer)
      if (timedOut) {
        throw new FishTasteApiError(`鱼鱼厨房后台超过 ${Math.round(timeoutMs / 1000)} 秒没有回应`, {
          code: ERROR_CODES.TIMEOUT,
          method: verb,
          path: urlPath,
          cause: err,
        })
      }
      throw new FishTasteApiError(`连不上鱼鱼厨房后台（${base}）：${err?.message || String(err)}`, {
        code: ERROR_CODES.NETWORK_ERROR,
        method: verb,
        path: urlPath,
        cause: err,
      })
    }

    const payload = await readPayload(res)
    if (timer) clearTimeout(timer)
    const status = Number(res?.status) || 0
    const httpOk = res?.ok === true || (res?.ok === undefined && status >= 200 && status < 300)
    const env = payload.value
    const isEnvelope = payload.parsed && env && typeof env === 'object' && typeof env.ok === 'boolean'

    if (!isEnvelope) {
      throw new FishTasteApiError(
        httpOk ? '鱼鱼厨房后台返回了无法识别的数据' : `鱼鱼厨房后台请求失败（HTTP ${status}）`,
        { code: httpOk ? ERROR_CODES.BAD_RESPONSE : `HTTP_${status}`, status, method: verb, path: urlPath },
      )
    }
    if (!env.ok || !httpOk) {
      throw new FishTasteApiError(
        typeof env.error === 'string' && env.error ? env.error : `鱼鱼厨房后台请求失败（HTTP ${status}）`,
        {
          code: typeof env.code === 'string' && env.code ? env.code : (httpOk ? ERROR_CODES.API_ERROR : `HTTP_${status}`),
          status,
          data: env.data,
          method: verb,
          path: urlPath,
        },
      )
    }
    return env.data === undefined ? null : env.data
  }

  const get = (path, query) => request('GET', path, { query })
  const post = (path, body) => request('POST', path, { body: body && typeof body === 'object' ? body : {} })

  return Object.freeze({
    baseUrl: base,
    request,
    /** GET /health */
    health: () => get('/health'),
    /** GET /state → { wallets, fridge, fridgeSummary, masteryTop, recentRecords, recentLedger, categories } */
    state: () => get('/state'),
    /** GET /market?category=&keyword= */
    market: (query = {}) => get('/market', query),
    /** POST /wallet/topup { amount, note? } */
    topup: (body) => post('/wallet/topup', body),
    /** POST /wallet/give-fish { amount, note? } */
    giveFish: (body) => post('/wallet/give-fish', body),
    /** POST /market/buy { buyer: 'owner'|'fish', items: [{ name, qty?, storage? }] } */
    buy: (body) => post('/market/buy', body),
    /** GET /fridge */
    fridge: () => get('/fridge'),
    /** POST /fridge/clean { expiredOnly?, id?, name? } */
    cleanFridge: (body = {}) => post('/fridge/clean', body),
    /** GET /menu?category=&craving=&keyword=&random=&limit= */
    menu: (query = {}) => get('/menu', query),
    /** POST /cook { food, chef?, style?, heat?, seasoning?, extra?, improvise?, substitutes? } */
    cook: (body) => post('/cook', body),
    /** GET /records?query=&source=&chef=&tasteDim=&minScore=&since=&until=&onlyImportant=&limit= */
    records: (query = {}) => get('/records', query),
    /** POST /records/eat */
    eat: (body) => post('/records/eat', body),
    /** POST /records/share */
    share: (body) => post('/records/share', body),
    /** GET /stats?topN= */
    stats: (query = {}) => get('/stats', query),
    /** GET /recipes */
    recipes: () => get('/recipes'),
    /** POST /recipes */
    saveRecipe: (body) => post('/recipes', body),
    /** DELETE /recipes/:name */
    deleteRecipe: (name) => request('DELETE', `/recipes/${encodeURIComponent(String(name ?? ''))}`),
  })
}

// ───────────────────────── 页签总线 ─────────────────────────

const TAB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/

function reportHubError(onError, message, detail) {
  try {
    if (typeof onError === 'function') onError(message, detail)
    else if (typeof console !== 'undefined' && console.warn) console.warn(`[fish-home-hub] ${message}`, detail ?? '')
  } catch {
    // 报错本身不能再抛
  }
}

/**
 * 创建一个页签总线实例（不挂到全局）。
 * registerTab / subscribe 收到非法参数时不会抛异常（避免拖垮宿主），只告警并返回空操作函数。
 */
export function createFishHomeHub({ apiBase = DEFAULT_API_BASE, reservedIds = BUILTIN_TAB_IDS, onError } = {}) {
  const tabs = new Map()
  const listeners = new Set()
  const reserved = new Set(Array.isArray(reservedIds) ? reservedIds : [])
  let seq = 0

  function listTabs() {
    return Array.from(tabs.values())
      .sort((a, b) => (a.order !== b.order ? a.order - b.order : a.seq - b.seq))
      .map((entry) => entry.tab)
  }

  function emit() {
    const snapshot = listTabs()
    for (const listener of Array.from(listeners)) {
      try {
        listener(snapshot)
      } catch (err) {
        reportHubError(onError, '页签监听器执行出错', err)
      }
    }
  }

  function registerTab(def) {
    const noop = () => false
    if (!def || typeof def !== 'object') {
      reportHubError(onError, 'registerTab 需要传入 { id, title, render } 对象')
      return noop
    }
    const id = typeof def.id === 'string' ? def.id.trim() : ''
    if (!TAB_ID_RE.test(id)) {
      reportHubError(onError, `registerTab 的 id 无效：${String(def.id)}（字母数字开头，最多 64 位）`)
      return noop
    }
    if (reserved.has(id)) {
      reportHubError(onError, `页签 id "${id}" 是鱼鱼厨房内置页签，换一个吧`)
      return noop
    }
    if (typeof def.render !== 'function') {
      reportHubError(onError, `页签 "${id}" 缺少 render(ctx) 函数`)
      return noop
    }
    const order = Number.isFinite(Number(def.order)) && def.order !== null && def.order !== '' ? Number(def.order) : 100
    const title = typeof def.title === 'string' && def.title.trim() ? def.title.trim().slice(0, 40) : id
    const tab = Object.freeze({
      id,
      title,
      order,
      badge: def.badge,
      render: def.render,
    })
    const entry = { tab, order, seq: (seq += 1) }
    tabs.set(id, entry)
    emit()

    let active = true
    return function unregister() {
      if (!active) return false
      active = false
      // 同 id 被重新注册（例如扩展热重载）时，旧的 unregister 不会误删新页签
      if (tabs.get(id) !== entry) return false
      tabs.delete(id)
      emit()
      return true
    }
  }

  function unregisterTab(id) {
    const key = typeof id === 'string' ? id.trim() : ''
    if (!tabs.has(key)) return false
    tabs.delete(key)
    emit()
    return true
  }

  function subscribe(listener) {
    if (typeof listener !== 'function') {
      reportHubError(onError, 'subscribe 需要传入函数')
      return () => false
    }
    listeners.add(listener)
    return () => listeners.delete(listener)
  }

  return {
    version: FISH_HOME_HUB_VERSION,
    apiBase: trimBase(apiBase),
    registerTab,
    unregisterTab,
    listTabs,
    subscribe,
  }
}

/** 判断一个对象是否是可复用的 v1 页签总线 */
export function isFishHomeHub(value) {
  return Boolean(value)
    && typeof value === 'object'
    && value.version === FISH_HOME_HUB_VERSION
    && typeof value.registerTab === 'function'
    && typeof value.unregisterTab === 'function'
    && typeof value.listTabs === 'function'
    && typeof value.subscribe === 'function'
}

function drainPendingTabs(target, hub) {
  try {
    const pending = target[FISH_HOME_HUB_PENDING_KEY]
    if (Array.isArray(pending)) {
      for (const def of pending.splice(0)) hub.registerTab(def)
    }
    target[FISH_HOME_HUB_PENDING_KEY] = {
      push(...defs) {
        for (const def of defs) hub.registerTab(def)
        return 0
      },
    }
  } catch {
    // 目标对象不可写时忽略
  }
}

/**
 * 幂等地取得全局页签总线：若 `target.__FISH_HOME_HUB__` 已是 v1 总线则原样复用
 * （绝不覆盖其他插件已注册的页签），否则新建并挂上去。
 *
 * @param {object} [target=globalThis] 浏览器里就是 window
 */
export function ensureFishHomeHub(target = globalThis, options = {}) {
  if (!target || (typeof target !== 'object' && typeof target !== 'function')) {
    return createFishHomeHub(options)
  }
  let hub = target[FISH_HOME_HUB_KEY]
  if (!isFishHomeHub(hub)) {
    hub = createFishHomeHub(options)
    try {
      target[FISH_HOME_HUB_KEY] = hub
    } catch {
      // 只读环境下仍返回可用实例
    }
  }
  drainPendingTabs(target, hub)
  return hub
}
