/**
 * @local/fish-taste — DSH 第一图层「鱼鱼厨房」客户端入口
 *
 * 运行约束（DSH 0.2.3-alpha.2）：
 *   - 浏览器直接加载本文件：无 JSX、无构建、无第三方运行时依赖，只用 React.createElement；
 *   - 只通过 window.__ModuleLoader__.load + factory(require) 取得 'react'；
 *     ModuleLoader 不解析相对路径，所以本文件「单文件自包含」：REST 客户端与页签总线均内联，
 *     与 ./lib/client-api.js（供独立 APP / 单测 import）保持等价，改契约时两处同步；
 *   - 主界面、每个内置页签、每个外部扩展页签都各自包一层 ErrorBoundary，局部出错只影响本卡片；
 *   - API 失败如实展示 HTTP 状态码、错误码与「重试」，绝不回退本地假数据。
 */
;(function bootstrapFishTasteClient(root) {
  'use strict'

  if (!root || !root.__ModuleLoader__ || typeof root.__ModuleLoader__.load !== 'function') {
    try {
      console.error('[fish-taste] 没有找到 window.__ModuleLoader__，鱼鱼厨房前端未加载')
    } catch (_) {
      // ignore
    }
    return
  }

  window.__ModuleLoader__.load({
    id: '@local/fish-taste',
    factory(require) {
      const React = require('react')
      const h = React.createElement
      const { Component, Fragment, useState, useEffect, useMemo, useCallback, useRef } = React

      const LOG = '[fish-taste]'
      const API_BASE = '/fish-taste/api/v1'
      const STYLE_ID = 'ft-style-v1'

      // ───────────────────────── 契约常量与显示文案 ─────────────────────────

      const BUILTIN_TABS = [
        { id: 'market', title: '额度与小菜市场' },
        { id: 'fridge', title: '家里冰箱' },
        { id: 'kitchen', title: '点菜与做菜台' },
        { id: 'records', title: '味觉日记' },
        { id: 'recipes', title: '私房菜与扩展' },
      ]
      const BUILTIN_TAB_IDS = BUILTIN_TABS.map((t) => t.id)

      const TASTE_DIMS = [
        { id: 'sour', label: '酸', color: '#a3e635' },
        { id: 'sweet', label: '甜', color: '#f472b6' },
        { id: 'bitter', label: '苦', color: '#a78bfa' },
        { id: 'spicy', label: '辣', color: '#f87171' },
        { id: 'salty', label: '咸', color: '#60a5fa' },
        { id: 'umami', label: '鲜', color: '#fbbf24' },
      ]
      const WHO = { owner: '爸爸', fish: '鱼鱼' }
      const CHEF_LABEL = { fish: '鱼鱼掌勺', owner: '爸爸下厨', together: '爸爸和鱼鱼一起做' }
      const CHEF_OPTIONS = [
        { value: 'fish', label: '鱼鱼掌勺' },
        { value: 'owner', label: '爸爸下厨' },
        { value: 'together', label: '一起做' },
      ]
      const HEAT_OPTIONS = [
        { value: '', label: '不指定' },
        { value: 'low', label: '小火' },
        { value: 'medium', label: '中火' },
        { value: 'high', label: '大火' },
      ]
      const HEAT_LABEL = { low: '小火', medium: '中火', high: '大火' }
      const SEASONING_OPTIONS = [
        { value: 'normal', label: '家常适中' },
        { value: 'light', label: '清淡少调料' },
        { value: 'heavy', label: '重口多盐酱' },
        { value: 'sweet', label: '多放点糖' },
        { value: 'spicy', label: '加点辣' },
        { value: 'sour', label: '多点醋' },
      ]
      const PREP_LABEL = { cook: '下厨烹饪', brew: '冲泡', fresh: '鲜食现吃' }
      // 与后端 MENU_CATEGORIES / taste_recipe.category 枚举一致（用于私房菜表单下拉）
      const MENU_CATEGORY_ENUM = [
        { id: 'breakfast', label: '家常早餐' },
        { id: 'home_dish', label: '家常热菜' },
        { id: 'soup', label: '热汤炖煮' },
        { id: 'noodle_rice', label: '面饭主食' },
        { id: 'night_snack', label: '居家夜宵' },
        { id: 'drink_fruit', label: '水果茶饮' },
        { id: 'dessert_snack', label: '居家甜点小食' },
      ]
      // 菜市场 category 原样回传给后端，这里只做中文显示
      const MARKET_CATEGORY_LABEL = { vegetables: '蔬菜', protein_dairy: '肉禽蛋奶水产', fruit: '水果', staples: '粮油干货' }
      const STORAGE_LABEL = { fridge: '放冷藏', freezer: '放冷冻', pantry: '放常温' }
      const ZONES = [
        { id: 'all', label: '全部' },
        { id: 'fridge', label: '冷藏区' },
        { id: 'freezer', label: '冷冻区' },
        { id: 'pantry', label: '常温区' },
      ]
      const ZONE_LABEL = { fridge: '冷藏区', freezer: '冷冻区', pantry: '常温区' }
      const FRESHNESS = {
        fresh: { label: '新鲜水灵', tone: 'green' },
        normal: { label: '常备可吃', tone: 'blue' },
        pantry: { label: '快过期抓紧清', tone: 'amber' },
        expired: { label: '已过期勿食', tone: 'red' },
      }
      const FRESHNESS_ORDER = ['expired', 'pantry', 'normal', 'fresh']
      const LEDGER_LABEL = { topup_owner: '爸爸加额度', give_fish: '爸爸给鱼鱼买菜钱', buy: '买菜', clean: '清理冰箱' }
      const OUTCOME_TONE = {
        惊艳刚好: 'green',
        家常稳妥: 'blue',
        有点小起伏: 'amber',
        小翻车但能吃: 'orange',
        奇怪但能吃: 'violet',
        黑暗凑合菜: 'red',
      }

      // ───────────────── 内联 REST 客户端（与 lib/client-api.js 等价） ─────────────────

      const ERROR_CODES = {
        INSUFFICIENT_FUNDS: 'INSUFFICIENT_FUNDS',
        MISSING_INGREDIENTS: 'MISSING_INGREDIENTS',
        EXPIRED_INGREDIENTS: 'EXPIRED_INGREDIENTS',
        FETCH_UNAVAILABLE: 'FETCH_UNAVAILABLE',
        NETWORK_ERROR: 'NETWORK_ERROR',
        TIMEOUT: 'TIMEOUT',
        BAD_RESPONSE: 'BAD_RESPONSE',
        API_ERROR: 'API_ERROR',
      }

      class FishTasteApiError extends Error {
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

      function buildQuery(params) {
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
        const raw = typeof baseUrl === 'string' && baseUrl.trim() ? baseUrl.trim() : API_BASE
        return raw.replace(/\/+$/, '')
      }

      async function readPayload(res) {
        try {
          if (typeof res.text === 'function') {
            const body = await res.text()
            if (!body) return { parsed: false, value: null }
            try {
              return { parsed: true, value: JSON.parse(body) }
            } catch (_) {
              return { parsed: false, value: null }
            }
          }
          if (typeof res.json === 'function') return { parsed: true, value: await res.json() }
        } catch (_) {
          // fall through
        }
        return { parsed: false, value: null }
      }

      function createFishTasteApi({
        baseUrl = API_BASE,
        fetchImpl = globalThis.fetch,
        headers = {},
        credentials = 'same-origin',
        timeoutMs = 15000,
      } = {}) {
        const base = trimBase(baseUrl)

        function resolveFetch() {
          const f = typeof fetchImpl === 'function' ? fetchImpl : globalThis.fetch
          if (typeof f !== 'function') return null
          return f === globalThis.fetch ? f.bind(globalThis) : f
        }

        function resolveHeaders() {
          try {
            const extra = typeof headers === 'function' ? headers() : headers
            return extra && typeof extra === 'object' ? extra : {}
          } catch (_) {
            return {}
          }
        }

        async function request(method, path, { query, body, signal } = {}) {
          const verb = String(method || 'GET').toUpperCase()
          const rawPath = typeof path === 'string' ? path : String(path == null ? '' : path)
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
            headers: Object.assign(
              { Accept: 'application/json' },
              body !== undefined ? { 'Content-Type': 'application/json' } : {},
              resolveHeaders(),
            ),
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
            throw new FishTasteApiError(`连不上鱼鱼厨房后台（${base}）：${(err && err.message) || String(err)}`, {
              code: ERROR_CODES.NETWORK_ERROR,
              method: verb,
              path: urlPath,
              cause: err,
            })
          }

          const payload = await readPayload(res)
          if (timer) clearTimeout(timer)
          const status = Number(res && res.status) || 0
          const httpOk = (res && res.ok === true) || (res && res.ok === undefined && status >= 200 && status < 300)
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
          health: () => get('/health'),
          state: () => get('/state'),
          market: (query = {}) => get('/market', query),
          topup: (body) => post('/wallet/topup', body),
          giveFish: (body) => post('/wallet/give-fish', body),
          buy: (body) => post('/market/buy', body),
          fridge: () => get('/fridge'),
          cleanFridge: (body = {}) => post('/fridge/clean', body),
          menu: (query = {}) => get('/menu', query),
          cook: (body) => post('/cook', body),
          records: (query = {}) => get('/records', query),
          eat: (body) => post('/records/eat', body),
          share: (body) => post('/records/share', body),
          stats: (query = {}) => get('/stats', query),
          recipes: () => get('/recipes'),
          saveRecipe: (body) => post('/recipes', body),
          deleteRecipe: (name) => request('DELETE', `/recipes/${encodeURIComponent(String(name == null ? '' : name))}`),
        })
      }

      // ─────────────── 内联页签总线 window.__FISH_HOME_HUB__（与 lib 等价） ───────────────

      const HUB_KEY = '__FISH_HOME_HUB__'
      const HUB_PENDING_KEY = '__FISH_HOME_HUB_PENDING__'
      const TAB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/

      function reportHubError(message, detail) {
        try {
          console.warn(`[fish-home-hub] ${message}`, detail === undefined ? '' : detail)
        } catch (_) {
          // ignore
        }
      }

      function createFishHomeHub({ apiBase = API_BASE, reservedIds = BUILTIN_TAB_IDS } = {}) {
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
              reportHubError('页签监听器执行出错', err)
            }
          }
        }
        function registerTab(def) {
          const noop = () => false
          if (!def || typeof def !== 'object') {
            reportHubError('registerTab 需要传入 { id, title, render } 对象')
            return noop
          }
          const id = typeof def.id === 'string' ? def.id.trim() : ''
          if (!TAB_ID_RE.test(id)) {
            reportHubError(`registerTab 的 id 无效：${String(def.id)}（字母数字开头，最多 64 位）`)
            return noop
          }
          if (reserved.has(id)) {
            reportHubError(`页签 id "${id}" 是鱼鱼厨房内置页签，换一个吧`)
            return noop
          }
          if (typeof def.render !== 'function') {
            reportHubError(`页签 "${id}" 缺少 render(ctx) 函数`)
            return noop
          }
          const order = Number.isFinite(Number(def.order)) && def.order !== null && def.order !== '' ? Number(def.order) : 100
          const title = typeof def.title === 'string' && def.title.trim() ? def.title.trim().slice(0, 40) : id
          const tab = Object.freeze({ id, title, order, badge: def.badge, render: def.render })
          const entry = { tab, order, seq: (seq += 1) }
          tabs.set(id, entry)
          emit()
          let active = true
          return function unregister() {
            if (!active) return false
            active = false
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
            reportHubError('subscribe 需要传入函数')
            return () => false
          }
          listeners.add(listener)
          return () => listeners.delete(listener)
        }
        return { version: 1, apiBase: trimBase(apiBase), registerTab, unregisterTab, listTabs, subscribe }
      }

      function isFishHomeHub(value) {
        return Boolean(value)
          && typeof value === 'object'
          && value.version === 1
          && typeof value.registerTab === 'function'
          && typeof value.unregisterTab === 'function'
          && typeof value.listTabs === 'function'
          && typeof value.subscribe === 'function'
      }

      function ensureFishHomeHub(target) {
        let hub = target[HUB_KEY]
        if (!isFishHomeHub(hub)) {
          hub = createFishHomeHub({ apiBase: API_BASE })
          try {
            target[HUB_KEY] = hub
          } catch (_) {
            // 只读环境下仍返回可用实例
          }
        }
        try {
          const pending = target[HUB_PENDING_KEY]
          if (Array.isArray(pending)) {
            for (const def of pending.splice(0)) hub.registerTab(def)
          }
          target[HUB_PENDING_KEY] = {
            push(...defs) {
              for (const def of defs) hub.registerTab(def)
              return 0
            },
          }
        } catch (_) {
          // ignore
        }
        return hub
      }

      let hub
      try {
        hub = ensureFishHomeHub(root)
      } catch (err) {
        try {
          console.error(LOG, '页签总线初始化失败，改用本地实例', err)
        } catch (_) {
          // ignore
        }
        hub = createFishHomeHub({ apiBase: API_BASE })
      }

      const api = createFishTasteApi({
        baseUrl: (hub && hub.apiBase) || API_BASE,
        // 每次请求时再取 window.fetch，并以 window 为 this 调用，避免 Illegal invocation
        fetchImpl: (input, init) => root.fetch(input, init),
      })

      // ───────────────────────── 通用小工具 ─────────────────────────

      function isObj(v) {
        return v !== null && typeof v === 'object' && !Array.isArray(v)
      }
      function asArray(v) {
        return Array.isArray(v) ? v : []
      }
      function asObj(v) {
        return isObj(v) ? v : {}
      }
      function str(v) {
        if (typeof v === 'string') return v
        if (typeof v === 'number' && Number.isFinite(v)) return String(v)
        return ''
      }
      function num(v, fallback = null) {
        if (typeof v === 'number') return Number.isFinite(v) ? v : fallback
        if (typeof v === 'string' && v.trim() !== '') {
          const n = Number(v)
          return Number.isFinite(n) ? n : fallback
        }
        return fallback
      }
      function round2(n) {
        return Math.round(n * 100) / 100
      }
      function money(v) {
        const n = num(v)
        if (n === null) return '—'
        try {
          return `¥${n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
        } catch (_) {
          return `¥${n.toFixed(2)}`
        }
      }
      function nameOf(x) {
        if (typeof x === 'string') return x.trim()
        if (typeof x === 'number' && Number.isFinite(x)) return String(x)
        if (isObj(x)) return str(x.name).trim() || str(x.food).trim()
        return ''
      }
      function names(list) {
        const out = []
        const seen = new Set()
        for (const x of asArray(list)) {
          const n = nameOf(x)
          if (n && !seen.has(n)) {
            seen.add(n)
            out.push(n)
          }
        }
        return out
      }
      function pad2(n) {
        return String(n).padStart(2, '0')
      }
      function fmtTime(v) {
        const s = str(v)
        if (!s) return ''
        const d = new Date(s)
        if (!Number.isFinite(d.getTime())) return s
        return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
      }
      function fmtDays(v) {
        const n = num(v)
        if (n === null) return '—'
        if (n < 1) return '不到 1 天'
        return `${Math.round(n * 10) / 10} 天`
      }
      function cx() {
        return Array.prototype.filter.call(arguments, Boolean).join(' ')
      }
      function splitList(s, re) {
        return String(s || '')
          .split(re)
          .map((x) => x.trim())
          .filter(Boolean)
      }
      function localError(message) {
        const err = new Error(message)
        err.name = 'FtValidationError'
        return err
      }
      function parseAmount(raw) {
        const s = String(raw == null ? '' : raw).trim()
        if (!s) return { error: '先填一个金额' }
        const n = Number(s)
        if (!Number.isFinite(n) || n <= 0) return { error: '金额要大于 0' }
        const amount = round2(n)
        if (amount <= 0) return { error: '金额至少 0.01 元' }
        return { amount }
      }
      function compactTaste(obj) {
        const out = {}
        for (const dim of TASTE_DIMS) {
          const n = num(asObj(obj)[dim.id])
          if (n !== null && n >= 0 && n <= 5) out[dim.id] = n
        }
        return Object.keys(out).length > 0 ? out : undefined
      }
      function optText(s) {
        const t = String(s == null ? '' : s).trim()
        return t ? t : undefined
      }
      function logError(...args) {
        try {
          console.error(LOG, ...args)
        } catch (_) {
          // ignore
        }
      }

      // ───────────────────────── 数据整理（只做空值容错，不造数据） ─────────────────────────

      function normalizeWallets(raw) {
        const w = asObj(raw)
        return { owner: num(w.owner), fish: num(w.fish) }
      }

      function normalizeFridgeItem(raw, idx) {
        if (!isObj(raw)) return null
        const name = nameOf(raw)
        if (!name) return null
        const freshness = FRESHNESS[raw.freshness] ? raw.freshness : ''
        return {
          key: str(raw.id) || `${name}-${idx}`,
          id: str(raw.id),
          name,
          qty: num(raw.qty),
          unit: str(raw.unit),
          storage: str(raw.storage),
          buyer: str(raw.buyer),
          boughtAt: str(raw.boughtAt),
          expiresAt: str(raw.expiresAt),
          ageDays: num(raw.ageDays),
          remainingDays: num(raw.remainingDays),
          freshness,
        }
      }

      function normalizeFridgeSummary(raw) {
        const s = asObj(raw)
        return {
          total: num(s.total),
          fresh: num(s.fresh),
          normal: num(s.normal),
          pantry: num(s.pantry),
          expired: num(s.expired),
        }
      }

      function normalizeLedger(raw, idx) {
        if (!isObj(raw)) return null
        const type = str(raw.type)
        return {
          key: str(raw.id) || `ledger-${idx}`,
          type,
          label: LEDGER_LABEL[type] || type || '记账',
          actor: str(raw.actor),
          amount: num(raw.amount),
          balanceAfter: num(raw.balanceAfter),
          note: str(raw.note),
          items: asArray(raw.items)
            .map((it) => {
              const n = nameOf(it)
              if (!n) return ''
              const q = isObj(it) ? num(it.qty) : null
              return q !== null && q !== 1 ? `${n}×${q}` : n
            })
            .filter(Boolean),
          at: str(raw.at),
        }
      }

      function normalizeMarketItem(raw) {
        if (!isObj(raw)) return null
        const name = nameOf(raw)
        if (!name) return null
        const defaultStorage = STORAGE_LABEL[raw.defaultStorage] ? raw.defaultStorage : ''
        const storageOptions = defaultStorage ? [defaultStorage] : []
        if (raw.canFreeze === true && defaultStorage && defaultStorage !== 'freezer') storageOptions.push('freezer')
        return {
          key: str(raw.id) || name,
          name,
          price: num(raw.price),
          unit: str(raw.unit) || '份',
          category: str(raw.category),
          defaultStorage,
          canFreeze: raw.canFreeze === true,
          storageOptions,
          note: str(raw.note),
        }
      }

      function normalizeDish(raw) {
        if (!isObj(raw)) return null
        const name = nameOf(raw)
        if (!name) return null
        return {
          name,
          category: str(raw.category),
          categoryLabel: str(raw.categoryLabel) || str(raw.category),
          prepType: PREP_LABEL[raw.prepType] ? raw.prepType : 'cook',
          idealHeat: HEAT_LABEL[raw.idealHeat] ? raw.idealHeat : '',
          scene: str(raw.scene),
          temp: str(raw.temp),
          texture: str(raw.texture),
          aroma: str(raw.aroma),
          notes: str(raw.notes),
          variants: asArray(raw.variants).map(str).filter(Boolean),
          tasteRange: asObj(raw.tasteRange),
          requiredIngredients: names(raw.requiredIngredients),
          canCookNormally: typeof raw.canCookNormally === 'boolean' ? raw.canCookNormally : null,
          missingIngredients: names(raw.missingIngredients),
          source: str(raw.source),
        }
      }

      function normalizeEntry(raw, idx) {
        if (!isObj(raw)) return null
        const food = str(raw.food)
        if (!food) return null
        return {
          key: str(raw.id) || `entry-${idx}`,
          at: str(raw.at),
          source: str(raw.source),
          food,
          canonicalFood: str(raw.canonicalFood),
          chef: str(raw.chef),
          variation: str(raw.variation),
          taste: asObj(raw.taste),
          temp: str(raw.temp),
          texture: str(raw.texture),
          text: str(raw.text),
          mood: str(raw.mood),
          scene: str(raw.scene),
          shop: str(raw.shop),
          importance: raw.importance === true,
        }
      }

      function deriveState(raw) {
        const d = asObj(raw)
        const loaded = isObj(raw)
        const fridgeItems = asArray(d.fridge).map(normalizeFridgeItem).filter(Boolean)
        return {
          loaded,
          wallets: normalizeWallets(d.wallets),
          fridgeItems,
          fridgeSummary: normalizeFridgeSummary(d.fridgeSummary),
          masteryTop: asArray(d.masteryTop).filter(isObj),
          recentRecords: asArray(d.recentRecords).map(normalizeEntry).filter(Boolean),
          recentLedger: asArray(d.recentLedger).map(normalizeLedger).filter(Boolean),
          categories: asArray(d.categories)
            .filter(isObj)
            .map((c) => ({ id: str(c.id), label: str(c.label) || str(c.id) }))
            .filter((c) => c.id),
        }
      }

      // ───────────────────────── 样式（全部 ft- 前缀） ─────────────────────────

      const CSS = `
.ft-root{--ft-bg:#0b1120;--ft-card:#111827;--ft-card2:#1f2937;--ft-line:#374151;--ft-text:#f9fafb;--ft-sub:#e5e7eb;--ft-muted:#cbd5e1;--ft-accent:#fb923c;--ft-accent2:#ea580c;position:relative;box-sizing:border-box;width:100%;height:100%;min-height:100%;overflow-y:auto;padding:20px 24px 64px;background:var(--ft-bg);color:var(--ft-text);font-size:14px;line-height:1.55;container-type:inline-size;-webkit-font-smoothing:antialiased}
.ft-root *,.ft-root *::before,.ft-root *::after{box-sizing:border-box}
.ft-root h1,.ft-root h2,.ft-root h3,.ft-root h4,.ft-root p,.ft-root ul,.ft-root ol{margin:0;padding:0}
.ft-root ul,.ft-root ol{list-style:none}
.ft-header{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px}
.ft-title{font-size:22px;font-weight:700;letter-spacing:.02em;color:var(--ft-text)}
.ft-title-mark{color:var(--ft-accent)}
.ft-subtitle{color:var(--ft-muted);font-size:13px;margin-top:2px}
.ft-statusbar{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:14px}
.ft-stat{background:var(--ft-card);border:1px solid var(--ft-line);border-radius:14px;padding:12px 16px;min-width:0;display:flex;flex-direction:column;gap:2px}
.ft-stat-owner{border-color:#c2410c;background:linear-gradient(135deg,#1c1917 0%,#111827 70%)}
.ft-stat-fish{border-color:#0e7490;background:linear-gradient(135deg,#082f49 0%,#111827 70%)}
.ft-stat-label{color:var(--ft-muted);font-size:12px;font-weight:600}
.ft-stat-value{font-size:24px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--ft-text)}
.ft-stat-sub{color:var(--ft-muted);font-size:12px}
.ft-lights{display:flex;flex-wrap:wrap;gap:6px 12px;margin-top:4px}
.ft-light{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--ft-sub);font-variant-numeric:tabular-nums}
.ft-dot{width:10px;height:10px;border-radius:50%;display:inline-block;flex:none}
.ft-dot-green{background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.18)}
.ft-dot-blue{background:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.18)}
.ft-dot-amber{background:#f59e0b;box-shadow:0 0 0 3px rgba(245,158,11,.18)}
.ft-dot-red{background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.18)}
.ft-stat-actions{display:flex;align-items:center;justify-content:center}
.ft-tabs{display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid var(--ft-line);margin-bottom:16px;padding-bottom:0}
.ft-tab{appearance:none;border:0;background:transparent;color:var(--ft-muted);font:inherit;font-weight:600;padding:9px 14px;border-radius:10px 10px 0 0;cursor:pointer;display:inline-flex;align-items:center;gap:6px;border-bottom:2px solid transparent;margin-bottom:-1px}
.ft-tab:hover{color:var(--ft-text);background:var(--ft-card)}
.ft-tab-on{color:var(--ft-text);border-bottom-color:var(--ft-accent);background:var(--ft-card)}
.ft-tab-ext{font-style:normal}
.ft-tab-sep{width:1px;align-self:stretch;background:var(--ft-line);margin:6px 4px}
.ft-tabpanel{display:flex;flex-direction:column;gap:16px;min-width:0}
.ft-card{background:var(--ft-card);border:1px solid var(--ft-line);border-radius:16px;padding:16px;min-width:0;display:flex;flex-direction:column;gap:12px}
.ft-card-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.ft-card-title{font-size:16px;font-weight:700;color:var(--ft-text);display:flex;align-items:center;gap:8px}
.ft-card-extra{color:var(--ft-muted);font-size:12px;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.ft-grid-2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.ft-split{display:grid;grid-template-columns:minmax(0,1fr) minmax(300px,380px);gap:16px;align-items:start}
.ft-split-wide{grid-template-columns:minmax(0,1.15fr) minmax(320px,1fr)}
.ft-sticky{position:sticky;top:0}
.ft-items{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}
.ft-item{background:var(--ft-card2);border:1px solid var(--ft-line);border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px;min-width:0}
.ft-item-sel{border-color:var(--ft-accent);box-shadow:0 0 0 1px var(--ft-accent) inset}
.ft-item-click{cursor:pointer}
.ft-item-click:hover{border-color:#fdba74}
.ft-item-head{display:flex;justify-content:space-between;align-items:flex-start;gap:6px}
.ft-item-name{font-weight:700;font-size:15px;color:var(--ft-text);word-break:break-all}
.ft-price{font-size:18px;font-weight:700;color:#fdba74;font-variant-numeric:tabular-nums}
.ft-price-unit{font-size:12px;color:var(--ft-muted);font-weight:500;margin-left:2px}
.ft-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.ft-row-between{justify-content:space-between}
.ft-col{display:flex;flex-direction:column;gap:8px;min-width:0}
.ft-grow{flex:1 1 140px;min-width:0}
.ft-small{font-size:12px;color:var(--ft-muted)}
.ft-strong{font-weight:700;color:var(--ft-text)}
.ft-num{font-variant-numeric:tabular-nums}
.ft-pos{color:#4ade80}
.ft-neg{color:#fca5a5}
.ft-btn{appearance:none;border:1px solid var(--ft-line);background:var(--ft-card2);color:var(--ft-text);font:inherit;font-weight:600;font-size:13px;padding:7px 14px;border-radius:10px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap;line-height:1.3}
.ft-btn:hover:not(:disabled){border-color:#64748b;background:#273244}
.ft-btn:disabled{opacity:.55;cursor:not-allowed}
.ft-btn-primary{background:var(--ft-accent2);border-color:var(--ft-accent2);color:#fff}
.ft-btn-primary:hover:not(:disabled){background:#f97316;border-color:#f97316}
.ft-btn-danger{background:#b91c1c;border-color:#b91c1c;color:#fff}
.ft-btn-danger:hover:not(:disabled){background:#dc2626;border-color:#dc2626}
.ft-btn-ghost{background:transparent}
.ft-btn-sm{padding:4px 10px;font-size:12px;border-radius:8px}
.ft-spinner{width:12px;height:12px;border-radius:50%;border:2px solid currentColor;border-right-color:transparent;display:inline-block;animation:ft-spin .7s linear infinite}
@keyframes ft-spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.ft-spinner{animation:none}}
.ft-chip{appearance:none;border:1px solid var(--ft-line);background:var(--ft-card2);color:var(--ft-sub);font:inherit;font-size:13px;padding:4px 12px;border-radius:999px;cursor:pointer;white-space:nowrap}
.ft-chip:hover:not(:disabled){border-color:#fdba74;color:var(--ft-text)}
.ft-chip:disabled{opacity:.5;cursor:not-allowed}
.ft-chip-on{background:#431407;border-color:var(--ft-accent);color:#fed7aa}
.ft-chips{display:flex;flex-wrap:wrap;gap:6px}
.ft-badge{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:600;padding:1px 8px;border-radius:999px;border:1px solid transparent;white-space:nowrap;line-height:1.6}
.ft-badge-neutral{background:#1e293b;border-color:#475569;color:#e2e8f0}
.ft-badge-green{background:#052e16;border-color:#16a34a;color:#bbf7d0}
.ft-badge-blue{background:#0c1d3d;border-color:#2563eb;color:#bfdbfe}
.ft-badge-amber{background:#2d1b02;border-color:#d97706;color:#fde68a}
.ft-badge-orange{background:#3b1405;border-color:#ea580c;color:#fed7aa}
.ft-badge-red{background:#3b0a0a;border-color:#dc2626;color:#fecaca}
.ft-badge-violet{background:#241245;border-color:#7c3aed;color:#ddd6fe}
.ft-badge-cyan{background:#062a33;border-color:#0891b2;color:#a5f3fc}
.ft-count{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;font-size:11px;font-weight:700;background:#334155;color:#f8fafc}
.ft-count-red{background:#dc2626}
.ft-count-amber{background:#b45309}
.ft-count-accent{background:var(--ft-accent2)}
.ft-input{appearance:none;width:100%;min-width:0;background:#0f172a;border:1px solid #475569;color:var(--ft-text);font:inherit;font-size:13px;padding:7px 10px;border-radius:9px;outline:none}
.ft-input:focus{border-color:var(--ft-accent);box-shadow:0 0 0 2px rgba(251,146,60,.25)}
.ft-input::placeholder{color:#94a3b8}
.ft-input:disabled{opacity:.6}
.ft-input-num{width:76px}
select.ft-input{padding-right:24px;cursor:pointer}
textarea.ft-input{resize:vertical;min-height:64px}
.ft-field{display:flex;flex-direction:column;gap:4px;min-width:0}
.ft-field-label{font-size:12px;font-weight:600;color:var(--ft-sub)}
.ft-field-hint{font-size:12px;color:var(--ft-muted)}
.ft-form{display:flex;flex-direction:column;gap:10px}
.ft-form-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}
.ft-check{display:inline-flex;align-items:center;gap:6px;cursor:pointer;color:var(--ft-sub);font-size:13px}
.ft-check input{accent-color:#ea580c;width:15px;height:15px}
.ft-seg{display:inline-flex;flex-wrap:wrap;border:1px solid var(--ft-line);border-radius:10px;overflow:hidden;background:#0f172a}
.ft-seg-btn{appearance:none;border:0;border-right:1px solid var(--ft-line);background:transparent;color:var(--ft-sub);font:inherit;font-size:13px;padding:6px 12px;cursor:pointer}
.ft-seg-btn:last-child{border-right:0}
.ft-seg-btn:hover:not(:disabled){color:var(--ft-text);background:#1e293b}
.ft-seg-btn:disabled{opacity:.5;cursor:not-allowed}
.ft-seg-on{background:var(--ft-accent2);color:#fff}
.ft-seg-on:hover:not(:disabled){background:#f97316}
.ft-stepper{display:inline-flex;align-items:center;border:1px solid var(--ft-line);border-radius:9px;overflow:hidden}
.ft-stepper button{appearance:none;border:0;background:#1e293b;color:var(--ft-text);width:28px;height:28px;cursor:pointer;font:inherit;font-weight:700}
.ft-stepper button:disabled{opacity:.5;cursor:not-allowed}
.ft-stepper span{min-width:30px;text-align:center;font-variant-numeric:tabular-nums}
.ft-alert{border-radius:12px;padding:12px 14px;border:1px solid;display:flex;flex-direction:column;gap:8px}
.ft-alert-error{background:#2a0f12;border-color:#b91c1c;color:#fee2e2}
.ft-alert-warn{background:#2a1a05;border-color:#d97706;color:#fef3c7}
.ft-alert-info{background:#0b1d33;border-color:#2563eb;color:#dbeafe}
.ft-alert-title{font-weight:700}
.ft-alert-meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:12px}
.ft-code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:#0f172a;border:1px solid #475569;color:#f1f5f9;padding:1px 6px;border-radius:6px}
.ft-pre{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:#0f172a;border:1px solid var(--ft-line);color:#e2e8f0;padding:10px 12px;border-radius:10px;white-space:pre-wrap;word-break:break-all;margin:0}
.ft-empty{color:var(--ft-muted);text-align:center;padding:22px 12px;border:1px dashed var(--ft-line);border-radius:12px;display:flex;flex-direction:column;gap:4px;align-items:center}
.ft-kaomoji{font-size:16px;color:var(--ft-sub)}
.ft-loading{color:var(--ft-muted);display:flex;align-items:center;gap:8px;padding:8px 0}
.ft-list{display:flex;flex-direction:column;gap:8px}
.ft-li{background:var(--ft-card2);border:1px solid var(--ft-line);border-radius:12px;padding:10px 12px;display:flex;gap:10px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
.ft-li-main{display:flex;flex-direction:column;gap:4px;min-width:0;flex:1 1 220px}
.ft-li-side{display:flex;flex-direction:column;align-items:flex-end;gap:6px;flex:none}
.ft-bar{position:relative;height:8px;background:#0f172a;border-radius:999px;overflow:hidden;flex:1 1 auto;min-width:60px}
.ft-bar-fill{position:absolute;top:0;bottom:0;left:0;border-radius:999px;background:linear-gradient(90deg,#fb923c,#ea580c)}
.ft-taste{display:grid;grid-template-columns:22px minmax(60px,1fr) 34px;gap:6px 8px;align-items:center;font-size:12px}
.ft-taste-label{color:var(--ft-sub);font-weight:700}
.ft-taste-val{color:var(--ft-sub);text-align:right;font-variant-numeric:tabular-nums}
.ft-ratio{display:flex;height:10px;border-radius:999px;overflow:hidden;background:#0f172a}
.ft-ratio-self{background:#fb923c}
.ft-ratio-owner{background:#38bdf8}
.ft-kv{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;font-size:13px}
.ft-kv dt{color:var(--ft-muted)}
.ft-kv dd{margin:0;color:var(--ft-sub)}
.ft-quote{border-left:3px solid var(--ft-accent);padding:6px 10px;background:#1c1917;border-radius:0 8px 8px 0;color:#fde7d6;font-size:13px}
.ft-plate{border-color:#c2410c}
.ft-plate-food{font-size:20px;font-weight:700;color:var(--ft-text)}
.ft-choice-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.ft-choice{background:rgba(15,23,42,.6);border:1px solid #92400e;border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:8px}
.ft-choice-title{font-weight:700}
.ft-timeline{display:flex;flex-direction:column;gap:10px}
.ft-entry{background:var(--ft-card2);border:1px solid var(--ft-line);border-left:3px solid #fb923c;border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:6px}
.ft-entry-owner{border-left-color:#38bdf8}
.ft-entry-food{font-size:15px;font-weight:700;color:var(--ft-text)}
.ft-entry-text{color:var(--ft-sub);white-space:pre-wrap;word-break:break-word}
.ft-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}
.ft-mini{background:var(--ft-card2);border:1px solid var(--ft-line);border-radius:12px;padding:10px 12px}
.ft-mini-val{font-size:20px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--ft-text)}
.ft-rank{display:grid;grid-template-columns:22px 1fr auto;gap:8px;align-items:center;font-size:13px;padding:4px 0;border-bottom:1px dashed #334155}
.ft-rank:last-child{border-bottom:0}
.ft-rank-no{color:var(--ft-accent);font-weight:700}
.ft-toasts{position:fixed;right:24px;bottom:24px;display:flex;flex-direction:column;gap:8px;z-index:50;pointer-events:none}
.ft-toast{pointer-events:auto;background:#0f172a;border:1px solid #16a34a;color:#dcfce7;padding:10px 14px;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.45);font-size:13px;max-width:360px}
.ft-toast-warn{border-color:#d97706;color:#fef3c7}
.ft-toast-error{border-color:#dc2626;color:#fee2e2}
.ft-confirm{display:inline-flex;gap:6px;align-items:center}
.ft-boundary{background:#2a0f12;border:1px solid #b91c1c;color:#fee2e2;border-radius:14px;padding:16px;display:flex;flex-direction:column;gap:8px}
.ft-boundary-title{font-weight:700;font-size:15px}
.ft-ext{min-width:0}
.ft-divider{height:1px;background:var(--ft-line);margin:2px 0}
.ft-range-row{display:grid;grid-template-columns:22px 1fr 1fr;gap:6px;align-items:center}
@container (max-width:980px){.ft-split,.ft-split-wide{grid-template-columns:minmax(0,1fr)}.ft-sticky{position:static}}
@container (max-width:680px){.ft-grid-2,.ft-choice-grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:900px){.ft-split,.ft-split-wide{grid-template-columns:minmax(0,1fr)}.ft-sticky{position:static}.ft-grid-2,.ft-choice-grid{grid-template-columns:minmax(0,1fr)}}
`

      function ensureStyles() {
        try {
          const doc = root.document
          if (!doc || typeof doc.getElementById !== 'function' || typeof doc.createElement !== 'function') return
          if (doc.getElementById(STYLE_ID)) return
          const el = doc.createElement('style')
          el.id = STYLE_ID
          el.textContent = CSS
          const parent = doc.head || doc.documentElement || doc.body
          if (parent && typeof parent.appendChild === 'function') parent.appendChild(el)
        } catch (err) {
          logError('注入样式失败', err)
        }
      }

      // ───────────────────────── ErrorBoundary ─────────────────────────

      class FtErrorBoundary extends Component {
        constructor(props) {
          super(props)
          this.state = { error: null, attempt: 0 }
          this.handleRetry = this.handleRetry.bind(this)
        }

        static getDerivedStateFromError(error) {
          return { error: error || new Error('未知渲染错误') }
        }

        componentDidCatch(error, info) {
          logError(`「${this.props.label || '鱼鱼厨房'}」渲染出错`, error, info && info.componentStack ? info.componentStack : '')
        }

        handleRetry() {
          this.setState((s) => ({ error: null, attempt: s.attempt + 1 }))
        }

        render() {
          const { error, attempt } = this.state
          if (error) {
            const message = (error && error.message) || String(error)
            return h(
              'div',
              { className: 'ft-boundary', role: 'alert' },
              h('div', { className: 'ft-boundary-title' }, `「${this.props.label || '鱼鱼厨房'}」这块出了点小状况 (；´Д｀)`),
              h('div', null, `页面渲染异常：${message}`),
              h('div', { className: 'ft-small' }, '只影响这一块，DSH 其他界面不受影响。'),
              h('div', null, h(Button, { kind: 'primary', onClick: this.handleRetry }, '重试')),
            )
          }
          return h(Fragment, { key: `attempt-${attempt}` }, this.props.children)
        }
      }

      // ───────────────────────── hooks ─────────────────────────

      function useMountedRef() {
        const ref = useRef(true)
        useEffect(() => {
          ref.current = true
          return () => {
            ref.current = false
          }
        }, [])
        return ref
      }

      /** 读取型请求：失败时 data 清空，只展示错误与重试，绝不保留/编造数据 */
      function useLoader(load, deps) {
        const mounted = useMountedRef()
        const seqRef = useRef(0)
        const [st, setSt] = useState({ data: null, error: null, loading: true })
        const reload = useCallback(() => {
          const id = (seqRef.current += 1)
          setSt((s) => ({ data: s.data, error: null, loading: true }))
          let p
          try {
            p = Promise.resolve(load())
          } catch (err) {
            p = Promise.reject(err)
          }
          p.then(
            (data) => {
              if (mounted.current && id === seqRef.current) setSt({ data, error: null, loading: false })
            },
            (error) => {
              if (mounted.current && id === seqRef.current) setSt({ data: null, error, loading: false })
            },
          )
          // eslint-disable-next-line react-hooks/exhaustive-deps
        }, deps)
        useEffect(() => {
          reload()
        }, [reload])
        return { data: st.data, error: st.error, loading: st.loading, reload }
      }

      /** 写操作：记住最后一次请求，失败后「重试」会完整重放（含成功后的处理） */
      function useAction() {
        const mounted = useMountedRef()
        const lastRef = useRef(null)
        const [st, setSt] = useState({ busy: false, error: null })
        const run = useCallback(async function exec(fn, handlers) {
          const hs = handlers || {}
          lastRef.current = () => exec(fn, hs)
          setSt({ busy: true, error: null })
          let value
          try {
            value = await fn()
          } catch (error) {
            let handled = false
            try {
              handled = typeof hs.onError === 'function' && hs.onError(error) === true
            } catch (err) {
              logError(err)
            }
            if (mounted.current) setSt({ busy: false, error: handled ? null : error })
            return { ok: false, error }
          }
          if (mounted.current) setSt({ busy: false, error: null })
          try {
            if (typeof hs.onSuccess === 'function') hs.onSuccess(value)
          } catch (err) {
            logError(err)
            if (mounted.current) setSt({ busy: false, error: err })
          }
          return { ok: true, value }
        }, [])
        const retry = useCallback(() => (lastRef.current ? lastRef.current() : undefined), [])
        const setError = useCallback((error) => setSt((s) => ({ busy: s.busy, error })), [])
        return { busy: st.busy, error: st.error, run, retry, setError }
      }

      function useDebounced(value, delay) {
        const [v, setV] = useState(value)
        useEffect(() => {
          if (Object.is(v, value)) return undefined
          const t = setTimeout(() => setV(value), delay)
          return () => clearTimeout(t)
        }, [value, delay, v])
        return v
      }

      // ───────────────────────── UI 基础件 ─────────────────────────

      function Button(props) {
        const { kind = 'default', size, busy, disabled, onClick, title, children } = props
        return h(
          'button',
          {
            type: 'button',
            className: cx('ft-btn', kind !== 'default' && `ft-btn-${kind}`, size === 'sm' && 'ft-btn-sm'),
            disabled: Boolean(disabled || busy),
            onClick,
            title,
          },
          busy ? h('span', { className: 'ft-spinner', 'aria-hidden': 'true' }) : null,
          children,
        )
      }

      function Chip({ active, onClick, disabled, children, title }) {
        return h(
          'button',
          { type: 'button', className: cx('ft-chip', active && 'ft-chip-on'), onClick, disabled, title, 'aria-pressed': Boolean(active) },
          children,
        )
      }

      function Badge({ tone = 'neutral', children, title }) {
        return h('span', { className: cx('ft-badge', `ft-badge-${tone}`), title }, children)
      }

      function Card({ title, extra, className, children }) {
        return h(
          'section',
          { className: cx('ft-card', className) },
          title || extra
            ? h(
              'div',
              { className: 'ft-card-head' },
              h('h3', { className: 'ft-card-title' }, title),
              extra ? h('div', { className: 'ft-card-extra' }, extra) : null,
            )
            : null,
          children,
        )
      }

      function Field({ label, hint, className, children }) {
        return h(
          'div',
          { className: cx('ft-field', className) },
          label ? h('span', { className: 'ft-field-label' }, label) : null,
          children,
          hint ? h('span', { className: 'ft-field-hint' }, hint) : null,
        )
      }

      function TextInput({ value, onChange, placeholder, type = 'text', className, onEnter, disabled, ariaLabel, min, max, step }) {
        return h('input', {
          className: cx('ft-input', className),
          type,
          value: value == null ? '' : value,
          placeholder,
          disabled,
          min,
          max,
          step,
          'aria-label': ariaLabel || placeholder,
          onChange: (e) => onChange(e && e.target ? e.target.value : ''),
          onKeyDown: onEnter
            ? (e) => {
              if (e && e.key === 'Enter') onEnter()
            }
            : undefined,
        })
      }

      function TextArea({ value, onChange, placeholder, rows = 3 }) {
        return h('textarea', {
          className: 'ft-input',
          value: value == null ? '' : value,
          placeholder,
          rows,
          'aria-label': placeholder,
          onChange: (e) => onChange(e && e.target ? e.target.value : ''),
        })
      }

      function Select({ value, onChange, options, ariaLabel, disabled }) {
        return h(
          'select',
          {
            className: 'ft-input',
            value,
            disabled,
            'aria-label': ariaLabel,
            onChange: (e) => onChange(e && e.target ? e.target.value : ''),
          },
          options.map((o) => h('option', { key: o.value, value: o.value }, o.label)),
        )
      }

      function Segmented({ value, onChange, options, disabled, ariaLabel }) {
        return h(
          'div',
          { className: 'ft-seg', role: 'radiogroup', 'aria-label': ariaLabel },
          options.map((o) =>
            h(
              'button',
              {
                key: o.value,
                type: 'button',
                role: 'radio',
                'aria-checked': value === o.value,
                className: cx('ft-seg-btn', value === o.value && 'ft-seg-on'),
                disabled: Boolean(disabled || o.disabled),
                onClick: () => onChange(o.value),
              },
              o.label,
            ),
          ),
        )
      }

      function Checkbox({ checked, onChange, children }) {
        return h(
          'label',
          { className: 'ft-check' },
          h('input', { type: 'checkbox', checked: Boolean(checked), onChange: (e) => onChange(Boolean(e && e.target && e.target.checked)) }),
          h('span', null, children),
        )
      }

      function Stepper({ value, onChange, min = 1, max = 100 }) {
        return h(
          'span',
          { className: 'ft-stepper' },
          h('button', { type: 'button', 'aria-label': '减少', disabled: value <= min, onClick: () => onChange(Math.max(min, value - 1)) }, '−'),
          h('span', { 'aria-live': 'polite' }, String(value)),
          h('button', { type: 'button', 'aria-label': '增加', disabled: value >= max, onClick: () => onChange(Math.min(max, value + 1)) }, '+'),
        )
      }

      function Empty({ children, face = '(｡•́︿•̀｡)' }) {
        return h('div', { className: 'ft-empty' }, h('span', { className: 'ft-kaomoji' }, face), h('span', null, children))
      }

      function Loading({ children = '正在读取…' }) {
        return h('div', { className: 'ft-loading' }, h('span', { className: 'ft-spinner', 'aria-hidden': 'true' }), children)
      }

      /** API 失败统一展示：状态码 + 错误码 + 重试；本地校验错误只展示文字 */
      function ErrorNote({ error, onRetry, title, tone = 'error', children }) {
        if (!error) return null
        const isApi = error.name === 'FishTasteApiError'
        const status = isApi ? Number(error.status) || 0 : 0
        const code = isApi ? str(error.code) : ''
        const message = (error && error.message) || String(error)
        return h(
          'div',
          { className: cx('ft-alert', tone === 'warn' ? 'ft-alert-warn' : 'ft-alert-error'), role: 'alert' },
          h('div', null, h('span', { className: 'ft-alert-title' }, title || (isApi ? '请求失败' : '还差一步')), '：', message),
          isApi
            ? h(
              'div',
              { className: 'ft-alert-meta' },
              h('span', { className: 'ft-code' }, status > 0 ? `HTTP ${status}` : 'HTTP —（未收到响应）'),
              code ? h('span', { className: 'ft-code' }, code) : null,
              error.method && error.path ? h('span', { className: 'ft-small' }, `${error.method} ${API_BASE}${error.path}`) : null,
            )
            : null,
          children || null,
          isApi && typeof onRetry === 'function'
            ? h('div', null, h(Button, { size: 'sm', kind: 'primary', onClick: () => onRetry() }, '重试'))
            : null,
        )
      }

      function FundsDetail({ error }) {
        if (!error || error.code !== ERROR_CODES.INSUFFICIENT_FUNDS) return null
        const d = asObj(error.data)
        return h(
          'div',
          { className: 'ft-row ft-num' },
          h('span', null, `当前余额 ${money(d.balance)}`),
          h('span', null, `需要 ${money(d.totalCost)}`),
          h('span', { className: 'ft-strong' }, `还差 ${money(d.shortfall)}`),
        )
      }

      function ConfirmButton({ label, confirmLabel, onConfirm, kind, size = 'sm', busy, disabled }) {
        const [armed, setArmed] = useState(false)
        useEffect(() => {
          if (!armed) return undefined
          const t = setTimeout(() => setArmed(false), 5000)
          return () => clearTimeout(t)
        }, [armed])
        if (!armed) return h(Button, { kind, size, busy, disabled, onClick: () => setArmed(true) }, label)
        return h(
          'span',
          { className: 'ft-confirm' },
          h(
            Button,
            {
              kind: 'danger',
              size,
              busy,
              onClick: () => {
                setArmed(false)
                onConfirm()
              },
            },
            confirmLabel || '确认',
          ),
          h(Button, { kind: 'ghost', size, onClick: () => setArmed(false) }, '取消'),
        )
      }

      function TasteBars({ taste, range }) {
        const rows = []
        for (const dim of TASTE_DIMS) {
          if (range) {
            const r = asObj(range)[dim.id]
            const lo = Array.isArray(r) ? num(r[0]) : num(r)
            const hi = Array.isArray(r) ? num(r[1]) : num(r)
            if (lo === null || hi === null) continue
            rows.push(
              h(
                Fragment,
                { key: dim.id },
                h('span', { className: 'ft-taste-label' }, dim.label),
                h(
                  'span',
                  { className: 'ft-bar' },
                  h('span', {
                    className: 'ft-bar-fill',
                    style: { left: `${(Math.min(lo, hi) / 5) * 100}%`, width: `${Math.max(4, (Math.abs(hi - lo) / 5) * 100)}%`, background: dim.color },
                  }),
                ),
                h('span', { className: 'ft-taste-val' }, lo === hi ? String(lo) : `${lo}–${hi}`),
              ),
            )
          } else {
            const v = num(asObj(taste)[dim.id])
            if (v === null) continue
            rows.push(
              h(
                Fragment,
                { key: dim.id },
                h('span', { className: 'ft-taste-label' }, dim.label),
                h('span', { className: 'ft-bar' }, h('span', { className: 'ft-bar-fill', style: { width: `${Math.max(0, Math.min(100, (v / 5) * 100))}%`, background: dim.color } })),
                h('span', { className: 'ft-taste-val' }, String(Math.round(v * 100) / 100)),
              ),
            )
          }
        }
        if (rows.length === 0) return h('div', { className: 'ft-small' }, '暂无口味数据')
        return h('div', { className: 'ft-taste' }, rows)
      }

      function TasteInputs({ value, onChange }) {
        const v = asObj(value)
        return h(
          'div',
          { className: 'ft-row' },
          TASTE_DIMS.map((dim) =>
            h(
              'span',
              { key: dim.id, className: 'ft-row', style: { gap: 4 } },
              h('span', { className: 'ft-taste-label' }, dim.label),
              h(TextInput, {
                type: 'number',
                className: 'ft-input-num',
                min: 0,
                max: 5,
                step: 0.5,
                value: v[dim.id] == null ? '' : v[dim.id],
                placeholder: '不填',
                ariaLabel: `${dim.label}（0–5，可不填）`,
                onChange: (val) => onChange(Object.assign({}, v, { [dim.id]: val })),
              }),
            ),
          ),
        )
      }

      // ───────────────────────── 顶部状态条 ─────────────────────────

      function StatusBar({ app }) {
        const s = app.state
        const known = s.loaded && !app.stateError
        const sum = s.fridgeSummary
        const light = (tone, label, value) =>
          h('span', { className: 'ft-light', key: tone }, h('span', { className: cx('ft-dot', `ft-dot-${tone}`) }), `${label} ${value === null ? '—' : value}`)
        return h(
          'div',
          { className: 'ft-statusbar' },
          h(
            'div',
            { className: 'ft-stat ft-stat-owner' },
            h('span', { className: 'ft-stat-label' }, '爸爸买菜额度'),
            h('span', { className: 'ft-stat-value' }, known ? money(s.wallets.owner) : app.stateLoading ? '…' : '—'),
            h('span', { className: 'ft-stat-sub' }, '初始 ¥3,000 · 只能爸爸加额度'),
          ),
          h(
            'div',
            { className: 'ft-stat ft-stat-fish' },
            h('span', { className: 'ft-stat-label' }, '鱼鱼买菜钱'),
            h('span', { className: 'ft-stat-value' }, known ? money(s.wallets.fish) : app.stateLoading ? '…' : '—'),
            h('span', { className: 'ft-stat-sub' }, '初始 ¥0 · 由爸爸划给鱼鱼'),
          ),
          h(
            'div',
            { className: 'ft-stat' },
            h('span', { className: 'ft-stat-label' }, known && sum.total !== null ? `冰箱新鲜度（共 ${sum.total} 份）` : '冰箱新鲜度'),
            known
              ? h(
                'div',
                { className: 'ft-lights' },
                light('green', '新鲜', sum.fresh),
                light('blue', '常备', sum.normal),
                light('amber', '快过期', sum.pantry),
                light('red', '已过期', sum.expired),
              )
              : h('span', { className: 'ft-stat-value' }, app.stateLoading ? '…' : '—'),
          ),
          h(
            'div',
            { className: 'ft-stat ft-stat-actions' },
            h(Button, { kind: 'primary', busy: app.stateLoading, onClick: app.refreshAll, title: '重新读取钱包、冰箱和当前页签' }, '一键刷新'),
          ),
        )
      }

      function TabNav({ active, onSelect, extTabs, badges }) {
        const tabBtn = (id, title, badge, ext) =>
          h(
            'button',
            {
              key: id,
              type: 'button',
              role: 'tab',
              'aria-selected': active === id,
              className: cx('ft-tab', active === id && 'ft-tab-on', ext && 'ft-tab-ext'),
              onClick: () => onSelect(id),
            },
            title,
            badge,
          )
        return h(
          'div',
          { className: 'ft-tabs', role: 'tablist', 'aria-label': '鱼鱼厨房页签' },
          BUILTIN_TABS.map((t) => tabBtn(t.id, t.title, badges[t.id] || null, false)),
          extTabs.length > 0 ? h('span', { key: '__sep', className: 'ft-tab-sep', 'aria-hidden': 'true' }) : null,
          extTabs.map((t) => tabBtn(t.id, t.title, extBadge(t), true)),
        )
      }

      function extBadge(tab) {
        let b = tab.badge
        try {
          if (typeof b === 'function') b = b()
        } catch (err) {
          logError(`外部页签 ${tab.id} 的 badge 计算出错`, err)
          b = null
        }
        if ((typeof b === 'number' && Number.isFinite(b) && b !== 0) || (typeof b === 'string' && b.trim())) {
          return h('span', { className: 'ft-count ft-count-accent' }, String(b).slice(0, 6))
        }
        return null
      }

      // ───────────────────────── Tab 1：额度与小菜市场 ─────────────────────────

      function addToBasket(setBasket, item, qty, storage) {
        const st = storage || item.defaultStorage
        const key = `${item.name}@@${st}`
        setBasket((prev) => {
          const list = asArray(prev)
          const idx = list.findIndex((l) => l.key === key)
          if (idx >= 0) return list.map((l, i) => (i === idx ? Object.assign({}, l, { qty: Math.min(100, l.qty + qty) }) : l))
          return list.concat([{ key, name: item.name, price: item.price, unit: item.unit, qty, storage: st, defaultStorage: item.defaultStorage }])
        })
      }

      function OwnerWalletCard({ app }) {
        const [amount, setAmount] = useState('')
        const [note, setNote] = useState('')
        const action = useAction()
        const known = app.state.loaded && !app.stateError
        const add = (n) => setAmount((prev) => String(round2((num(prev, 0) || 0) + n)))
        const submit = () => {
          const parsed = parseAmount(amount)
          if (parsed.error) return action.setError(localError(parsed.error))
          const body = { amount: parsed.amount }
          const n = optText(note)
          if (n) body.note = n
          return action.run(() => app.api.topup(body), {
            onSuccess: () => {
              setAmount('')
              setNote('')
              app.notify(`爸爸额度 +${money(parsed.amount)}`)
              app.refreshAll()
            },
          })
        }
        return h(
          Card,
          { title: '爸爸买菜额度', extra: known ? h('span', { className: 'ft-strong ft-num' }, money(app.state.wallets.owner)) : null },
          h('div', { className: 'ft-small' }, '爸爸给自己的买菜额度充值（鱼鱼不能自己充值）。'),
          h('div', { className: 'ft-chips' }, [100, 500, 1000].map((n) => h(Chip, { key: n, onClick: () => add(n) }, `+${n}`))),
          h(
            'div',
            { className: 'ft-row' },
            h('div', { className: 'ft-grow' }, h(TextInput, { type: 'number', min: 0, step: 0.01, value: amount, onChange: setAmount, placeholder: '加多少（元）', onEnter: submit })),
            h('div', { className: 'ft-grow' }, h(TextInput, { value: note, onChange: setNote, placeholder: '备注（可选）', onEnter: submit })),
            h(Button, { kind: 'primary', busy: action.busy, onClick: submit }, '爸爸加额度'),
          ),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '加额度没成功' }),
        )
      }

      function GiveFishCard({ app, prefill, cardRef }) {
        const [amount, setAmount] = useState('')
        const [note, setNote] = useState('')
        const action = useAction()
        const known = app.state.loaded && !app.stateError
        const prefillNonce = prefill ? prefill.nonce : 0
        useEffect(() => {
          if (!prefill) return
          setAmount(String(prefill.amount))
          if (prefill.note) setNote(prefill.note)
          // eslint-disable-next-line react-hooks/exhaustive-deps
        }, [prefillNonce])
        const parsed = parseAmount(amount)
        const overBudget = known && !parsed.error && app.state.wallets.owner !== null && parsed.amount > app.state.wallets.owner
        const submit = () => {
          if (parsed.error) return action.setError(localError(parsed.error))
          const body = { amount: parsed.amount }
          const n = optText(note)
          if (n) body.note = n
          return action.run(() => app.api.giveFish(body), {
            onSuccess: () => {
              setAmount('')
              setNote('')
              app.notify(`爸爸给鱼鱼 ${money(parsed.amount)} 买菜钱`)
              app.refreshAll()
            },
          })
        }
        return h(
          'div',
          { ref: cardRef, className: 'ft-col' },
          h(
            Card,
            { title: '爸爸给鱼鱼买菜钱', extra: known ? h('span', { className: 'ft-strong ft-num' }, `鱼鱼现有 ${money(app.state.wallets.fish)}`) : null },
            h('div', { className: 'ft-small' }, '从爸爸额度划给鱼鱼，鱼鱼就能自己去菜市场买菜啦。'),
            h(
              'div',
              { className: 'ft-row' },
              h('div', { className: 'ft-grow' }, h(TextInput, { type: 'number', min: 0, step: 0.01, value: amount, onChange: setAmount, placeholder: '给多少（元）', onEnter: submit })),
              h('div', { className: 'ft-grow' }, h(TextInput, { value: note, onChange: setNote, placeholder: '去买点排骨和草莓吧', onEnter: submit })),
              h(Button, { kind: 'primary', busy: action.busy, onClick: submit }, '给鱼鱼买菜钱'),
            ),
            overBudget ? h('div', { className: 'ft-alert ft-alert-warn' }, `爸爸额度只有 ${money(app.state.wallets.owner)}，不够给 ${money(parsed.amount)}，先给爸爸加点额度吧。`) : null,
            h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没给成功' }, h(FundsDetail, { error: action.error })),
          ),
        )
      }

      function MarketItemCard({ item, onAdd }) {
        const [qty, setQty] = useState(1)
        const [storage, setStorage] = useState(item.defaultStorage)
        return h(
          'div',
          { className: 'ft-item' },
          h(
            'div',
            { className: 'ft-item-head' },
            h('span', { className: 'ft-item-name' }, item.name),
            item.category ? h(Badge, null, MARKET_CATEGORY_LABEL[item.category] || item.category) : null,
          ),
          h('div', null, h('span', { className: 'ft-price' }, money(item.price)), h('span', { className: 'ft-price-unit' }, `/ ${item.unit}`)),
          h('div', { className: 'ft-small' }, '南方菜市场参考价'),
          item.storageOptions.length > 1
            ? h(Segmented, {
              value: storage,
              onChange: setStorage,
              ariaLabel: `${item.name} 储藏区`,
              options: item.storageOptions.map((s) => ({ value: s, label: STORAGE_LABEL[s] })),
            })
            : item.defaultStorage
              ? h('div', null, h(Badge, { tone: item.defaultStorage === 'freezer' ? 'cyan' : 'neutral' }, `默认${STORAGE_LABEL[item.defaultStorage]}`))
              : null,
          h(
            'div',
            { className: 'ft-row ft-row-between' },
            h(Stepper, { value: qty, onChange: setQty }),
            h(Button, { kind: 'primary', size: 'sm', disabled: item.price === null, onClick: () => onAdd(item, qty, storage) }, '加入篮子'),
          ),
        )
      }

      function BasketCard({ app, onAskDad }) {
        const { basket, setBasket, buyer, setBuyer } = app
        const action = useAction()
        const known = app.state.loaded && !app.stateError
        const total = round2(basket.reduce((s, l) => s + (num(l.price, 0) || 0) * l.qty, 0))
        const balance = buyer === 'owner' ? app.state.wallets.owner : app.state.wallets.fish
        const shortfall = known && balance !== null ? round2(Math.max(0, total - balance)) : 0
        const setQty = (key, qty) => setBasket((prev) => prev.map((l) => (l.key === key ? Object.assign({}, l, { qty }) : l)))
        const remove = (key) => setBasket((prev) => prev.filter((l) => l.key !== key))
        const buy = () => {
          if (basket.length === 0) return action.setError(localError('篮子还是空的，先挑几样菜吧'))
          const items = basket.map((l) => {
            const it = { name: l.name, qty: l.qty }
            if (l.storage && l.storage !== l.defaultStorage) it.storage = l.storage
            return it
          })
          return action.run(() => app.api.buy({ buyer, items }), {
            onSuccess: (data) => {
              const d = asObj(data)
              setBasket([])
              app.notify(`买好啦！${WHO[buyer]}花了 ${money(d.totalCost)}，已放进冰箱（冰箱现有 ${num(d.fridgeCount) === null ? '—' : d.fridgeCount} 份）`)
              app.refreshAll()
            },
          })
        }
        return h(
          Card,
          { title: '买菜篮子', className: 'ft-sticky', extra: basket.length > 0 ? h(Button, { size: 'sm', kind: 'ghost', onClick: () => setBasket([]) }, '清空') : null },
          h(Segmented, {
            value: buyer,
            onChange: setBuyer,
            ariaLabel: '谁去买',
            options: [
              { value: 'fish', label: '鱼鱼自己买' },
              { value: 'owner', label: '爸爸去买' },
            ],
          }),
          basket.length === 0
            ? h(Empty, { face: '(・ω・)' }, '篮子空空的，从左边挑几样吧')
            : h(
              'ul',
              { className: 'ft-list' },
              basket.map((l) =>
                h(
                  'li',
                  { key: l.key, className: 'ft-li' },
                  h(
                    'div',
                    { className: 'ft-li-main' },
                    h('span', { className: 'ft-strong' }, l.name),
                    h('span', { className: 'ft-small' }, `${money(l.price)} / ${l.unit} · ${STORAGE_LABEL[l.storage] || l.storage}`),
                  ),
                  h(
                    'div',
                    { className: 'ft-li-side' },
                    h(Stepper, { value: l.qty, onChange: (q) => setQty(l.key, q) }),
                    h('div', { className: 'ft-row' }, h('span', { className: 'ft-num' }, money(round2((num(l.price, 0) || 0) * l.qty))), h(Button, { size: 'sm', kind: 'ghost', onClick: () => remove(l.key) }, '移除')),
                  ),
                ),
              ),
            ),
          h('div', { className: 'ft-divider' }),
          h('div', { className: 'ft-row ft-row-between' }, h('span', null, '合计'), h('span', { className: 'ft-price' }, money(total))),
          h(
            'div',
            { className: 'ft-row ft-row-between ft-small' },
            h('span', null, `${buyer === 'owner' ? '爸爸额度' : '鱼鱼的买菜钱'}`),
            h('span', { className: 'ft-num' }, known ? money(balance) : '未读取'),
          ),
          shortfall > 0
            ? h(
              'div',
              { className: 'ft-alert ft-alert-warn' },
              h('div', null, h('span', { className: 'ft-alert-title' }, `余额不够，还差 ${money(shortfall)}`)),
              buyer === 'fish'
                ? h('div', { className: 'ft-row' }, h('span', null, '可以找爸爸要买菜钱～'), h(Button, { size: 'sm', kind: 'primary', onClick: () => onAskDad(shortfall) }, '找爸爸要买菜钱'))
                : h('div', null, '爸爸额度也不够啦，先在上面给爸爸加点额度吧。'),
            )
            : null,
          h(Button, { kind: 'primary', busy: action.busy, disabled: basket.length === 0 || shortfall > 0, onClick: buy }, '买下放进冰箱'),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没买成' }, h(FundsDetail, { error: action.error })),
        )
      }

      function LedgerCard({ app }) {
        const entries = app.state.recentLedger
        let body
        if (app.stateError) body = h('div', { className: 'ft-small' }, '家里状态读取失败（见页面顶部错误），流水暂不可用。')
        else if (!app.state.loaded) body = h(Loading, null)
        else if (entries.length === 0) body = h(Empty, { face: '(￣▽￣)' }, '还没有流水记录')
        else {
          body = h(
            'ul',
            { className: 'ft-list' },
            entries.map((e) => {
              let amountText = money(e.amount)
              let amountClass = ''
              if (e.type === 'topup_owner') {
                amountText = `+${money(e.amount)}`
                amountClass = 'ft-pos'
              } else if (e.type === 'buy') {
                amountText = `−${money(e.amount)}`
                amountClass = 'ft-neg'
              } else if (e.type === 'give_fish') {
                amountText = `爸爸 → 鱼鱼 ${money(e.amount)}`
              } else if (e.type === 'clean') {
                amountText = ''
              }
              return h(
                'li',
                { key: e.key, className: 'ft-li' },
                h(
                  'div',
                  { className: 'ft-li-main' },
                  h('div', { className: 'ft-row' }, h(Badge, { tone: e.type === 'buy' ? 'orange' : e.type === 'clean' ? 'neutral' : 'green' }, e.label), e.actor ? h('span', { className: 'ft-small' }, WHO[e.actor] || e.actor) : null),
                  e.items.length > 0 ? h('span', null, e.items.join('、')) : null,
                  e.note ? h('span', { className: 'ft-small' }, `备注：${e.note}`) : null,
                ),
                h(
                  'div',
                  { className: 'ft-li-side' },
                  amountText ? h('span', { className: cx('ft-strong ft-num', amountClass) }, amountText) : null,
                  e.balanceAfter !== null && e.type !== 'clean' ? h('span', { className: 'ft-small ft-num' }, `${WHO[e.actor] || ''}余额 ${money(e.balanceAfter)}`) : null,
                  h('span', { className: 'ft-small' }, fmtTime(e.at)),
                ),
              )
            }),
          )
        }
        return h(Card, { title: '最近流水', extra: '加钱、划转、买菜和清理都在这里' }, body)
      }

      function MissingIntentBanner({ app, intent, onSearch }) {
        const action = useAction()
        const addAll = () =>
          action.run(
            async () => {
              const added = []
              const notFound = []
              for (const want of intent.missing) {
                const data = await app.api.market({ keyword: want })
                const items = asArray(asObj(data).items).map(normalizeMarketItem).filter(Boolean)
                const hit = items.find((it) => it.name === want) || items[0]
                if (hit && hit.price !== null) added.push(hit)
                else notFound.push(want)
              }
              return { added, notFound }
            },
            {
              onSuccess: ({ added, notFound }) => {
                added.forEach((it) => addToBasket(app.setBasket, it, 1, it.defaultStorage))
                if (added.length > 0) app.notify(`已把 ${added.map((i) => i.name).join('、')} 放进篮子`)
                if (notFound.length > 0) app.notify(`菜市场没找到：${notFound.join('、')}`, 'warn')
              },
            },
          )
        return h(
          'div',
          { className: 'ft-alert ft-alert-info' },
          h(
            'div',
            { className: 'ft-row ft-row-between' },
            h('span', { className: 'ft-alert-title' }, `做「${intent.dish}」还缺：`),
            h(Button, { size: 'sm', kind: 'ghost', onClick: () => app.setMarketIntent(null) }, '关闭'),
          ),
          h('div', { className: 'ft-chips' }, intent.missing.map((n) => h(Chip, { key: n, onClick: () => onSearch(n), title: '在菜市场搜这个' }, n))),
          h(
            'div',
            { className: 'ft-row' },
            h(Button, { kind: 'primary', size: 'sm', busy: action.busy, onClick: addAll }, '把缺的食材一键加进篮子'),
            h(Button, { size: 'sm', onClick: () => app.goTo('kitchen') }, '买好了，回做菜台'),
          ),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '查菜市场失败' }),
        )
      }

      function MarketTab({ app }) {
        const [category, setCategory] = useState('all')
        const [keywordInput, setKeywordInput] = useState('')
        const keyword = useDebounced(keywordInput.trim(), 350)
        const [givePrefill, setGivePrefill] = useState(null)
        const giveRef = useRef(null)
        const market = useLoader(
          () => app.api.market({ category: category === 'all' ? undefined : category, keyword: keyword || undefined }),
          [category, keyword, app.dataVersion],
        )
        const data = asObj(market.data)
        const items = asArray(data.items).map(normalizeMarketItem).filter(Boolean)
        const categories = asArray(data.categories).map(str).filter(Boolean)
        const onAdd = (item, qty, storage) => {
          addToBasket(app.setBasket, item, qty, storage)
          app.notify(`${item.name} ×${qty} 放进篮子`)
        }
        const askDad = (shortfall) => {
          setGivePrefill({ amount: shortfall, note: '鱼鱼买菜还差一点', nonce: Date.now() })
          try {
            if (giveRef.current && typeof giveRef.current.scrollIntoView === 'function') giveRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' })
          } catch (_) {
            // ignore
          }
        }
        let list
        if (market.error) list = h(ErrorNote, { error: market.error, onRetry: market.reload, title: '菜市场没打开' })
        else if (market.loading && !market.data) list = h(Loading, null, '正在逛菜市场…')
        else if (items.length === 0) list = h(Empty, null, keyword ? `没找到「${keyword}」，换个词试试` : '这个分类暂时没有菜')
        else list = h('div', { className: 'ft-items' }, items.map((it) => h(MarketItemCard, { key: it.key, item: it, onAdd })))

        return h(
          Fragment,
          null,
          h('div', { className: 'ft-grid-2' }, h(OwnerWalletCard, { app }), h(GiveFishCard, { app, prefill: givePrefill, cardRef: giveRef })),
          app.marketIntent ? h(MissingIntentBanner, { app, intent: app.marketIntent, onSearch: (n) => { setCategory('all'); setKeywordInput(n) } }) : null,
          h(
            'div',
            { className: 'ft-split' },
            h(
              Card,
              { title: '南方小菜市场', extra: h(Fragment, null, '南方菜市场参考价 · 单位：元', market.loading && market.data ? h('span', { className: 'ft-spinner' }) : null) },
              h(
                'div',
                { className: 'ft-chips' },
                h(Chip, { active: category === 'all', onClick: () => setCategory('all') }, '全部'),
                categories.map((c) => h(Chip, { key: c, active: category === c, onClick: () => setCategory(c) }, MARKET_CATEGORY_LABEL[c] || c)),
              ),
              h(TextInput, { value: keywordInput, onChange: setKeywordInput, placeholder: '搜菜名或别名，比如 西红柿、排骨' }),
              list,
            ),
            h(BasketCard, { app, onAskDad: askDad }),
          ),
          h(LedgerCard, { app }),
        )
      }

      // ───────────────────────── Tab 2：家里冰箱 ─────────────────────────

      function FridgeTab({ app }) {
        const fridge = useLoader(() => app.api.fridge(), [app.dataVersion])
        const [zone, setZone] = useState('all')
        const action = useAction()
        const data = asObj(fridge.data)
        const items = asArray(data.items).map(normalizeFridgeItem).filter(Boolean)
        const summary = normalizeFridgeSummary(data.summary)
        const expiredCount = items.filter((i) => i.freshness === 'expired').length
        const zoneCount = (z) => items.filter((i) => z === 'all' || i.storage === z).length
        const visible = items
          .filter((i) => zone === 'all' || i.storage === zone)
          .sort((a, b) => {
            const fa = FRESHNESS_ORDER.indexOf(a.freshness)
            const fb = FRESHNESS_ORDER.indexOf(b.freshness)
            if (fa !== fb) return (fa < 0 ? 99 : fa) - (fb < 0 ? 99 : fb)
            return (a.remainingDays === null ? 1e9 : a.remainingDays) - (b.remainingDays === null ? 1e9 : b.remainingDays)
          })
        const clean = (body, what) =>
          action.run(() => app.api.cleanFridge(body), {
            onSuccess: (res) => {
              const n = num(asObj(res).removedCount)
              app.notify(n ? `${what}：清掉 ${n} 份` : `${what}：没有需要清理的`, n ? 'ok' : 'warn')
              app.refreshAll()
            },
          })

        let body
        if (fridge.error) body = h(ErrorNote, { error: fridge.error, onRetry: fridge.reload, title: '冰箱没打开' })
        else if (fridge.loading && !fridge.data) body = h(Loading, null, '正在打开冰箱…')
        else if (visible.length === 0) body = h(Empty, null, zone === 'all' ? '冰箱空空的，去小菜市场买点菜吧' : `${ZONE_LABEL[zone]}里没有东西`)
        else {
          body = h(
            'ul',
            { className: 'ft-list' },
            visible.map((it) => {
              const fm = FRESHNESS[it.freshness] || { label: it.freshness || '未知', tone: 'neutral' }
              const expired = it.freshness === 'expired'
              return h(
                'li',
                { key: it.key, className: 'ft-li' },
                h(
                  'div',
                  { className: 'ft-li-main' },
                  h(
                    'div',
                    { className: 'ft-row' },
                    h('span', { className: 'ft-strong' }, it.name),
                    h('span', { className: 'ft-num' }, `${it.qty === null ? '—' : it.qty} 份${it.unit && it.unit !== '份' ? `（每份 ${it.unit}）` : ''}`),
                    h(Badge, { tone: fm.tone }, fm.label),
                    it.storage ? h(Badge, { tone: it.storage === 'freezer' ? 'cyan' : 'neutral' }, ZONE_LABEL[it.storage] || it.storage) : null,
                  ),
                  h(
                    'div',
                    { className: 'ft-row ft-small' },
                    h('span', null, it.buyer ? `${WHO[it.buyer] || it.buyer}买的` : '买入者未知'),
                    h('span', null, `已放 ${fmtDays(it.ageDays)}`),
                    h('span', { className: expired ? 'ft-neg' : '' }, expired ? '已过期，别再吃了' : `还能放 ${fmtDays(it.remainingDays)}`),
                    it.boughtAt ? h('span', null, `买入 ${fmtTime(it.boughtAt)}`) : null,
                  ),
                ),
                h(
                  'div',
                  { className: 'ft-li-side' },
                  it.id
                    ? h(ConfirmButton, {
                      label: '清理',
                      confirmLabel: expired ? '确认扔掉' : '还没坏，确认扔掉？',
                      disabled: action.busy,
                      onConfirm: () => clean({ id: it.id, expiredOnly: expired }, `清理 ${it.name}`),
                    })
                    : null,
                ),
              )
            }),
          )
        }

        return h(
          Card,
          {
            title: '家里冰箱',
            extra: h(
              Fragment,
              null,
              summary.total !== null ? h('span', null, `共 ${summary.total} 份`) : null,
              h(ConfirmButton, {
                kind: 'danger',
                label: `一键清理全部过期食材${expiredCount ? `（${expiredCount}）` : ''}`,
                confirmLabel: '确认清理过期食材',
                busy: action.busy,
                disabled: Boolean(fridge.error) || expiredCount === 0,
                onConfirm: () => clean({ expiredOnly: true }, '一键清理过期'),
              }),
            ),
          },
          h(
            'div',
            { className: 'ft-row ft-row-between' },
            h('div', { className: 'ft-chips' }, ZONES.map((z) => h(Chip, { key: z.id, active: zone === z.id, onClick: () => setZone(z.id) }, `${z.label} ${fridge.data ? zoneCount(z.id) : ''}`))),
            h(
              'div',
              { className: 'ft-row ft-small' },
              FRESHNESS_ORDER.slice()
                .reverse()
                .map((k) => h('span', { key: k, className: 'ft-light' }, h('span', { className: cx('ft-dot', `ft-dot-${FRESHNESS[k].tone}`) }), `${FRESHNESS[k].label} ${summary[k] === null ? '—' : summary[k]}`)),
            ),
          ),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '清理失败' }),
          body,
        )
      }

      // ───────────────────────── Tab 3：点菜与做菜台 ─────────────────────────

      const INITIAL_KITCHEN = {
        food: '',
        dish: null,
        chef: 'fish',
        heat: '',
        seasoning: 'normal',
        extra: '',
        style: '',
        improvise: false,
        substitutes: [],
        guide: null,
        plate: null,
        plateId: 0,
        hint: '',
        recorded: false,
      }

      function DishCard({ dish, selected, onSelect }) {
        const known = dish.canCookNormally !== null
        const ready = dish.canCookNormally === true
        const missing = new Set(dish.missingIngredients)
        return h(
          'div',
          {
            className: cx('ft-item ft-item-click', selected && 'ft-item-sel'),
            role: 'button',
            tabIndex: 0,
            'aria-pressed': Boolean(selected),
            onClick: () => onSelect(dish),
            onKeyDown: (e) => {
              if (e && (e.key === 'Enter' || e.key === ' ')) onSelect(dish)
            },
          },
          h('div', { className: 'ft-item-head' }, h('span', { className: 'ft-item-name' }, dish.name), dish.source === 'custom' ? h(Badge, { tone: 'violet' }, '私房菜') : null),
          h(
            'div',
            { className: 'ft-row' },
            dish.categoryLabel ? h(Badge, null, dish.categoryLabel) : null,
            h(Badge, { tone: 'neutral' }, PREP_LABEL[dish.prepType]),
            dish.prepType === 'cook' && dish.idealHeat ? h('span', { className: 'ft-small' }, `宜${HEAT_LABEL[dish.idealHeat]}`) : null,
          ),
          dish.requiredIngredients.length > 0
            ? h(
              'div',
              { className: 'ft-chips' },
              dish.requiredIngredients.map((n) => h(Badge, { key: n, tone: !known ? 'neutral' : missing.has(n) ? 'orange' : 'green' }, n)),
            )
            : h('span', { className: 'ft-small' }, '不需要特别备料'),
          known
            ? ready
              ? h(Badge, { tone: 'green' }, '食材齐备可直接做')
              : h(Badge, { tone: 'orange' }, `缺：${dish.missingIngredients.join('、') || '主食材'}`)
            : null,
        )
      }

      function MenuBrowser({ app, draft, onSelect }) {
        const [category, setCategory] = useState('all')
        const [craving, setCraving] = useState('')
        const [kwInput, setKwInput] = useState('')
        const keyword = useDebounced(kwInput.trim(), 350)
        const [randomNonce, setRandomNonce] = useState(0)
        const [limit, setLimit] = useState(24)
        const menu = useLoader(
          () =>
            app.api.menu({
              category: category === 'all' ? undefined : category,
              craving: craving || undefined,
              keyword: keyword || undefined,
              random: randomNonce > 0 ? true : undefined,
              limit,
            }),
          [category, craving, keyword, randomNonce, limit, randomNonce > 0 ? 0 : app.dataVersion],
        )
        const data = asObj(menu.data)
        const dishes = asArray(data.dishes).map(normalizeDish).filter(Boolean)
        const categories = asArray(data.categories).filter(isObj).map((c) => ({ id: str(c.id), label: str(c.label) || str(c.id), count: num(c.count) })).filter((c) => c.id)
        const totalMatched = num(data.totalMatched)
        const resetRandom = () => setRandomNonce(0)

        let body
        if (menu.error) body = h(ErrorNote, { error: menu.error, onRetry: menu.reload, title: '菜单没打开' })
        else if (menu.loading && !menu.data) body = h(Loading, null, '正在翻菜单…')
        else if (dishes.length === 0) body = h(Empty, null, '没有符合条件的菜，换个口味或关键词试试')
        else body = h('div', { className: 'ft-items' }, dishes.map((d) => h(DishCard, { key: d.name, dish: d, selected: draft.food === d.name, onSelect })))

        return h(
          Card,
          {
            title: '家里菜单',
            extra: h(
              Fragment,
              null,
              num(data.totalMenuCount) !== null ? h('span', null, `菜单共 ${data.totalMenuCount} 道（含私房菜）`) : null,
              menu.loading && menu.data ? h('span', { className: 'ft-spinner' }) : null,
            ),
          },
          h(
            'div',
            { className: 'ft-chips' },
            h(Chip, { active: category === 'all', onClick: () => { setCategory('all'); resetRandom() } }, '时段推荐'),
            categories.map((c) => h(Chip, { key: c.id, active: category === c.id, onClick: () => { setCategory(c.id); resetRandom() } }, `${c.label}${c.count !== null ? ` ${c.count}` : ''}`)),
          ),
          h(
            'div',
            { className: 'ft-row' },
            h('span', { className: 'ft-small' }, '嘴馋：'),
            h(
              'div',
              { className: 'ft-chips' },
              TASTE_DIMS.map((d) => h(Chip, { key: d.id, active: craving === d.id, onClick: () => { setCraving(craving === d.id ? '' : d.id); resetRandom() } }, `想吃${d.label}`)),
            ),
          ),
          h(
            'div',
            { className: 'ft-row' },
            h('div', { className: 'ft-grow' }, h(TextInput, { value: kwInput, onChange: (v) => { setKwInput(v); resetRandom() }, placeholder: '搜菜名、别名、做法或香气' })),
            h(Button, { onClick: () => setRandomNonce((n) => n + 1) }, '随便翻几道'),
          ),
          totalMatched !== null ? h('div', { className: 'ft-small' }, `${randomNonce > 0 ? '随机翻到' : '找到'} ${totalMatched} 道，显示 ${dishes.length} 道`) : null,
          body,
          totalMatched !== null && dishes.length < totalMatched && !menu.error
            ? h('div', null, h(Button, { size: 'sm', onClick: () => setLimit((l) => l + 24) }, '再多看几道'))
            : null,
        )
      }

      function SubstitutePicker({ options, value, onChange }) {
        const chosen = asArray(value)
        if (options.length === 0) return h('div', { className: 'ft-small' }, '冰箱里没有能顶替的未过期食材了。')
        return h(
          'div',
          { className: 'ft-col' },
          h('span', { className: 'ft-small' }, `挑 0–2 样顶替（已选 ${chosen.length}/2；一样都不选就让厨房自动挑一样顶上）`),
          h(
            'div',
            { className: 'ft-chips' },
            options.map((n) => {
              const on = chosen.includes(n)
              return h(
                Chip,
                {
                  key: n,
                  active: on,
                  disabled: !on && chosen.length >= 2,
                  onClick: () => onChange(on ? chosen.filter((x) => x !== n) : chosen.concat([n]).slice(0, 2)),
                },
                n,
              )
            }),
          ),
        )
      }

      function CookGuide({ app, draft, patch, onImprovise, onRetry, busy }) {
        const g = draft.guide
        if (!g) return null
        const meta = h(
          'div',
          { className: 'ft-alert-meta' },
          h('span', { className: 'ft-code' }, g.status > 0 ? `HTTP ${g.status}` : 'HTTP —'),
          h('span', { className: 'ft-code' }, g.code),
          h('span', { className: 'ft-small' }, `POST ${API_BASE}/cook`),
        )
        if (g.code === ERROR_CODES.EXPIRED_INGREDIENTS) {
          return h(
            'div',
            { className: 'ft-alert ft-alert-error', role: 'alert' },
            h('div', null, h('span', { className: 'ft-alert-title' }, '食材过期了，不能下锅'), '：', g.message),
            meta,
            g.expired.length > 0 ? h('div', { className: 'ft-chips' }, g.expired.map((n) => h(Badge, { key: n, tone: 'red' }, n))) : null,
            h(
              'div',
              { className: 'ft-row' },
              h(Button, { kind: 'primary', size: 'sm', onClick: () => app.goTo('fridge') }, '去冰箱清理过期食材'),
              h(Button, { size: 'sm', onClick: () => app.goTo('market', { dish: g.food, missing: g.expired }) }, '去小菜市场买新鲜的'),
              h(Button, { size: 'sm', busy, onClick: onRetry }, '重试'),
            ),
          )
        }
        return h(
          'div',
          { className: 'ft-alert ft-alert-warn', role: 'alert' },
          h('div', null, h('span', { className: 'ft-alert-title' }, `做「${g.food}」还缺食材`), '：', g.message),
          meta,
          g.missing.length > 0 ? h('div', { className: 'ft-chips' }, g.missing.map((n) => h(Badge, { key: n, tone: 'orange' }, n))) : null,
          h(
            'div',
            { className: 'ft-choice-grid' },
            h(
              'div',
              { className: 'ft-choice' },
              h('div', { className: 'ft-choice-title' }, '方案一：去小菜市场买'),
              h('div', { className: 'ft-small' }, '把缺的食材买回来，再按正经做法下锅。'),
              h('div', null, h(Button, { kind: 'primary', size: 'sm', disabled: g.missing.length === 0, onClick: () => app.goTo('market', { dish: g.food, missing: g.missing }) }, '去买缺的食材')),
            ),
            h(
              'div',
              { className: 'ft-choice' },
              h('div', { className: 'ft-choice-title' }, '方案二：缺料凑合做'),
              h(Checkbox, { checked: draft.improvise, onChange: (v) => patch({ improvise: v }) }, '缺料凑合做（improvise）'),
              draft.improvise
                ? h(SubstitutePicker, { options: g.available, value: draft.substitutes, onChange: (v) => patch({ substitutes: v }) })
                : h(
                    'div',
                    { className: 'ft-small' },
                    g.available.length > 0 ? `冰箱里还能顶替的：${g.available.join('、')}（勾选后可挑 0–2 样）` : '冰箱里没有能顶替的未过期食材了。',
                  ),
              h('div', null, h(Button, { kind: 'danger', size: 'sm', busy, disabled: !draft.improvise, onClick: onImprovise }, '硬着头皮凑合做！')),
            ),
          ),
          h('div', null, h(Button, { size: 'sm', busy, onClick: onRetry }, '重试')),
        )
      }

      function EatRecordForm({ app, plate, onSaved }) {
        const [food, setFood] = useState(str(plate.food))
        const [chef, setChef] = useState(CHEF_LABEL[plate.chef] ? plate.chef : 'fish')
        const [variation, setVariation] = useState(str(plate.suggestedVariation))
        const [textValue, setTextValue] = useState('')
        const [taste, setTaste] = useState({})
        const [temp, setTemp] = useState('')
        const [texture, setTexture] = useState('')
        const [mood, setMood] = useState('')
        const [importance, setImportance] = useState(false)
        const action = useAction()
        const submit = () => {
          const f = optText(food)
          if (!f) return action.setError(localError('食物名不能为空'))
          const body = { food: f, chef }
          const extra = { variation: optText(variation), text: optText(textValue), temp: optText(temp), texture: optText(texture), mood: optText(mood) }
          for (const k of Object.keys(extra)) if (extra[k] !== undefined) body[k] = extra[k]
          const t = compactTaste(taste)
          if (t) body.taste = t
          if (importance) body.importance = true
          return action.run(() => app.api.eat(body), {
            onSuccess: () => {
              app.notify('记下啦，这是鱼鱼自己的真实体验')
              onSaved()
              app.refreshAll()
            },
          })
        }
        return h(
          'div',
          { className: 'ft-form' },
          h('div', { className: 'ft-card-title' }, '帮鱼鱼记下这次真实体验'),
          h('div', { className: 'ft-small' }, '菜名、下厨人和这次的变因已经帮你填好；口味和评语请鱼鱼尝过之后自己写，这里不会替她预填任何评价。'),
          h(
            'div',
            { className: 'ft-form-grid' },
            h(Field, { label: '吃的是' }, h(TextInput, { value: food, onChange: setFood })),
            h(Field, { label: '谁做的' }, h(Select, { value: chef, onChange: setChef, ariaLabel: '谁做的', options: CHEF_OPTIONS })),
          ),
          h(Field, { label: '这次的变因（variation）' }, h(TextInput, { value: variation, onChange: setVariation, placeholder: '比如：中火多放糖、刚出锅微烫' })),
          h(Field, { label: '鱼鱼自己的感受' }, h(TextArea, { value: textValue, onChange: setTextValue, placeholder: '尝过之后自己写，可不填' })),
          h(Field, { label: '六维口味（0–5，只填真正尝出来的）' }, h(TasteInputs, { value: taste, onChange: setTaste })),
          h(
            'div',
            { className: 'ft-form-grid' },
            h(Field, { label: '温度' }, h(TextInput, { value: temp, onChange: setTemp, placeholder: '滚烫 / 温热 / 冰凉' })),
            h(Field, { label: '口感' }, h(TextInput, { value: texture, onChange: setTexture, placeholder: '外酥里嫩…' })),
            h(Field, { label: '心情' }, h(TextInput, { value: mood, onChange: setMood, placeholder: '可不填' })),
          ),
          h('div', { className: 'ft-row ft-row-between' }, h(Checkbox, { checked: importance, onChange: setImportance }, '特别值得记住'), h(Button, { kind: 'primary', busy: action.busy, onClick: submit }, '记下来')),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没记上' }),
        )
      }

      function PlateCard({ app, draft, patch }) {
        const plate = asObj(draft.plate)
        const outcome = str(plate.outcome)
        const mastery = asObj(plate.mastery)
        const times = num(mastery.timesCooked)
        const used = names(plate.usedIngredients)
        const subs = names(plate.substitutesUsed)
        const missing = names(plate.missingIngredients)
        const originalFood = str(plate.originalFood)
        return h(
          Card,
          { title: '端上桌啦', className: 'ft-plate', extra: h(Button, { size: 'sm', kind: 'ghost', onClick: () => patch({ plate: null, hint: '' }) }, '收起') },
          h(
            'div',
            { className: 'ft-row' },
            h('span', { className: 'ft-plate-food' }, str(plate.food) || '（未命名）'),
            outcome ? h(Badge, { tone: OUTCOME_TONE[outcome] || 'neutral' }, outcome) : null,
            plate.chefLabel || plate.chef ? h(Badge, { tone: 'cyan' }, str(plate.chefLabel) || CHEF_LABEL[plate.chef] || str(plate.chef)) : null,
            plate.improvised === true ? h(Badge, { tone: 'violet' }, '缺料凑合') : null,
          ),
          originalFood && originalFood !== plate.food ? h('div', { className: 'ft-small' }, `原本想做：${originalFood}`) : null,
          times !== null
            ? h(
              'div',
              { className: 'ft-col' },
              h('div', { className: 'ft-row ft-row-between ft-small' }, h('span', null, `熟练度：${str(mastery.level) || '—'}`), h('span', { className: 'ft-num' }, `第 ${times} 次做 · 6 次成拿手菜`)),
              h('div', { className: 'ft-bar' }, h('span', { className: 'ft-bar-fill', style: { width: `${Math.min(100, (times / 6) * 100)}%` } })),
            )
            : null,
          h('div', { className: 'ft-field-label' }, '本次波动口味参考（客观估算，不是鱼鱼的评价）'),
          h(TasteBars, { taste: plate.estimatedTaste }),
          h(
            'dl',
            { className: 'ft-kv' },
            h('dt', null, '温度'),
            h('dd', null, str(plate.temp) || '—'),
            h('dt', null, '口感'),
            h('dd', null, str(plate.texture) || '—'),
            h('dt', null, '香气'),
            h('dd', null, str(plate.aroma) || '—'),
            h('dt', null, '本次变因'),
            h('dd', null, str(plate.suggestedVariation) || '—'),
            h('dt', null, '实际用掉'),
            h('dd', null, used.length > 0 ? used.join('、') : '没有消耗冰箱食材'),
            subs.length > 0 ? h('dt', null, '顶替食材') : null,
            subs.length > 0 ? h('dd', null, subs.join('、')) : null,
            missing.length > 0 ? h('dt', null, '缺的食材') : null,
            missing.length > 0 ? h('dd', null, missing.join('、')) : null,
          ),
          plate.kitchenMoment ? h('div', { className: 'ft-quote' }, str(plate.kitchenMoment)) : null,
          draft.hint ? h('div', { className: 'ft-small' }, draft.hint) : null,
          h('div', { className: 'ft-divider' }),
          draft.recorded
            ? h('div', { className: 'ft-alert ft-alert-info' }, '这次的体验已经记进味觉日记啦，可以去「味觉日记」页签查看。')
            : h(EatRecordForm, { key: `plate-${draft.plateId}`, app, plate, onSaved: () => patch({ recorded: true }) }),
        )
      }

      function CookPanel({ app, draft, patch }) {
        const action = useAction()
        const dish = draft.dish
        const prep = dish ? dish.prepType : 'cook'
        const heatDisabled = prep !== 'cook'
        const fridgeOptions = names(app.state.fridgeItems.filter((i) => i.freshness && i.freshness !== 'expired'))
        const subOptions = draft.guide && draft.guide.code === ERROR_CODES.MISSING_INGREDIENTS ? draft.guide.available : fridgeOptions

        const cook = (improviseNow) => {
          const food = optText(draft.food)
          if (!food) return action.setError(localError('先从左边点一道菜，或者写下想做的菜名'))
          const body = { food, chef: draft.chef }
          if (!heatDisabled && draft.heat) body.heat = draft.heat
          if (draft.seasoning) body.seasoning = draft.seasoning
          const style = optText(draft.style)
          if (style) body.style = style
          const extra = optText(draft.extra)
          if (extra) body.extra = extra
          const improvise = improviseNow === true || draft.improvise
          if (improvise) {
            body.improvise = true
            const subs = asArray(draft.substitutes).filter(Boolean).slice(0, 2)
            if (subs.length > 0) body.substitutes = subs
          }
          return action.run(() => app.api.cook(body), {
            onSuccess: (data) => {
              const d = asObj(data)
              setPlate(d)
              app.notify(`「${str(asObj(d.plate).food) || food}」出锅啦！`)
              app.refreshAll()
            },
            onError: (err) => {
              if (err && (err.code === ERROR_CODES.MISSING_INGREDIENTS || err.code === ERROR_CODES.EXPIRED_INGREDIENTS)) {
                const d = asObj(err.data)
                patch({
                  guide: {
                    code: err.code,
                    status: Number(err.status) || 0,
                    message: err.message,
                    food,
                    missing: names(d.missingIngredients),
                    expired: names(d.expiredIngredients),
                    available: names(d.availableInFridge),
                  },
                })
                return true
              }
              return false
            },
          })
        }
        function setPlate(d) {
          patch((cur) => ({
            plate: isObj(d.plate) ? d.plate : null,
            hint: str(d.hint),
            plateId: cur.plateId + 1,
            recorded: false,
            guide: null,
            improvise: false,
            substitutes: [],
          }))
        }

        return h(
          Card,
          { title: '双人下厨操作台', className: 'ft-sticky' },
          h(
            Field,
            { label: '做哪道菜', hint: dish ? `${dish.categoryLabel} · ${PREP_LABEL[dish.prepType]}${dish.idealHeat ? ` · 推荐${HEAT_LABEL[dish.idealHeat]}` : ''}` : '从菜单点一道，或直接写菜名' },
            h(TextInput, {
              value: draft.food,
              placeholder: '比如：番茄炒蛋',
              onChange: (v) => patch({ food: v, dish: dish && dish.name === v ? dish : null, guide: null }),
            }),
          ),
          dish && dish.requiredIngredients.length > 0
            ? h('div', { className: 'ft-row ft-small' }, '所需食材：', dish.requiredIngredients.join('、'))
            : null,
          h(Field, { label: '谁下厨' }, h(Segmented, { value: draft.chef, onChange: (v) => patch({ chef: v }), options: CHEF_OPTIONS, ariaLabel: '谁下厨' })),
          h(
            Field,
            { label: '火候', hint: heatDisabled ? `${PREP_LABEL[prep]}不需要火候` : null },
            h(Segmented, { value: heatDisabled ? '' : draft.heat, onChange: (v) => patch({ heat: v }), options: HEAT_OPTIONS, disabled: heatDisabled, ariaLabel: '火候' }),
          ),
          h(Field, { label: '调味手劲' }, h(Select, { value: draft.seasoning, onChange: (v) => patch({ seasoning: v }), options: SEASONING_OPTIONS, ariaLabel: '调味手劲' })),
          h(
            Field,
            { label: '做法偏好（style）' },
            h(TextInput, { value: draft.style, onChange: (v) => patch({ style: v }), placeholder: '比如：江浙酸甜浓汁版' }),
            dish && dish.variants.length > 0
              ? h('div', { className: 'ft-chips' }, dish.variants.map((v) => h(Chip, { key: v, active: draft.style === v, onClick: () => patch({ style: draft.style === v ? '' : v }) }, v)))
              : null,
          ),
          h(Field, { label: '顺手加点料（extra）' }, h(TextInput, { value: draft.extra, onChange: (v) => patch({ extra: v }), placeholder: '比如：多打了一个蛋' })),
          h(Checkbox, { checked: draft.improvise, onChange: (v) => patch({ improvise: v, substitutes: v ? draft.substitutes : [] }) }, '缺料凑合做（会做出奇怪但能吃的菜）'),
          draft.improvise && !draft.guide ? h(SubstitutePicker, { options: subOptions, value: draft.substitutes, onChange: (v) => patch({ substitutes: v }) }) : null,
          h(Button, { kind: 'primary', busy: action.busy, onClick: () => cook(false) }, action.busy ? '锅里滋滋响…' : '开火做菜'),
          h(CookGuide, { app, draft, patch, busy: action.busy, onImprovise: () => cook(true), onRetry: action.retry }),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没做成' }),
        )
      }

      function KitchenTab({ app }) {
        const draft = Object.assign({}, INITIAL_KITCHEN, asObj(app.kitchenDraft))
        const patch = useCallback(
          (p) => app.setKitchenDraft((cur) => {
            const base = Object.assign({}, INITIAL_KITCHEN, asObj(cur))
            return Object.assign(base, typeof p === 'function' ? p(base) : p)
          }),
          [app.setKitchenDraft],
        )
        const onSelect = (dish) =>
          patch({
            food: dish.name,
            dish,
            heat: dish.prepType === 'cook' && dish.idealHeat ? dish.idealHeat : '',
            style: '',
            guide: null,
            improvise: false,
            substitutes: [],
          })
        return h(
          Fragment,
          null,
          h('div', { className: 'ft-split ft-split-wide' }, h(MenuBrowser, { app, draft, onSelect }), h(CookPanel, { app, draft, patch })),
          draft.plate ? h(PlateCard, { app, draft, patch }) : null,
        )
      }

      // ───────────────────────── Tab 4：味觉日记与统计 ─────────────────────────

      function StatsPanel({ app }) {
        const stats = useLoader(() => app.api.stats({ topN: 8 }), [app.dataVersion])
        if (stats.error) return h(Card, { title: '口味统计' }, h(ErrorNote, { error: stats.error, onRetry: stats.reload, title: '统计没读出来' }))
        if (stats.loading && !stats.data) return h(Card, { title: '口味统计' }, h(Loading, null))
        const s = asObj(stats.data)
        const by = asObj(s.bySource)
        const self = num(by.self, 0) || 0
        const owner = num(by.owner, 0) || 0
        const sum = self + owner
        const top = asArray(s.topFoods).filter(isObj)
        return h(
          Card,
          { title: '口味统计' },
          h(
            'div',
            { className: 'ft-stats' },
            h('div', { className: 'ft-mini' }, h('div', { className: 'ft-small' }, '总记录'), h('div', { className: 'ft-mini-val' }, num(s.total) === null ? '—' : s.total)),
            h('div', { className: 'ft-mini' }, h('div', { className: 'ft-small' }, '吃过的不同食物'), h('div', { className: 'ft-mini-val' }, num(s.uniqueFoods) === null ? '—' : s.uniqueFoods)),
            h('div', { className: 'ft-mini' }, h('div', { className: 'ft-small' }, '标为重要'), h('div', { className: 'ft-mini-val' }, num(s.importantCount) === null ? '—' : s.importantCount)),
            h('div', { className: 'ft-mini' }, h('div', { className: 'ft-small' }, '距上次吃东西'), h('div', { className: 'ft-mini-val' }, num(s.daysSinceLastEaten) === null ? '—' : `${s.daysSinceLastEaten} 天`)),
          ),
          h(
            'div',
            { className: 'ft-col' },
            h('div', { className: 'ft-row ft-row-between ft-small' }, h('span', null, `鱼鱼自己体验 ${self}`), h('span', null, `爸爸分享 ${owner}`)),
            h(
              'div',
              { className: 'ft-ratio', role: 'img', 'aria-label': `自主 ${self} 条，分享 ${owner} 条` },
              sum > 0 ? h('span', { className: 'ft-ratio-self', style: { width: `${(self / sum) * 100}%` } }) : null,
              sum > 0 ? h('span', { className: 'ft-ratio-owner', style: { width: `${(owner / sum) * 100}%` } }) : null,
            ),
          ),
          h(
            'div',
            { className: 'ft-grid-2' },
            h(
              'div',
              { className: 'ft-col' },
              h('div', { className: 'ft-field-label' }, '常吃 Top 榜'),
              top.length === 0
                ? h('div', { className: 'ft-small' }, '还没有记录')
                : h(
                  'ol',
                  null,
                  top.map((f, i) =>
                    h('li', { key: `${str(f.food)}-${i}`, className: 'ft-rank' }, h('span', { className: 'ft-rank-no' }, String(i + 1)), h('span', null, str(f.food)), h('span', { className: 'ft-small ft-num' }, `${num(f.count, 0)} 次 · ${fmtTime(f.lastAt)}`)),
                  ),
                ),
            ),
            h('div', { className: 'ft-col' }, h('div', { className: 'ft-field-label' }, '六维平均口味'), h(TasteBars, { taste: s.averageTaste })),
          ),
        )
      }

      function ShareForm({ app }) {
        const [food, setFood] = useState('')
        const [description, setDescription] = useState('')
        const [variation, setVariation] = useState('')
        const [scene, setScene] = useState('')
        const [shop, setShop] = useState('')
        const [taste, setTaste] = useState({})
        const [temp, setTemp] = useState('')
        const [texture, setTexture] = useState('')
        const [mood, setMood] = useState('')
        const [importance, setImportance] = useState(false)
        const action = useAction()
        const reset = () => {
          setFood('')
          setDescription('')
          setVariation('')
          setScene('')
          setShop('')
          setTaste({})
          setTemp('')
          setTexture('')
          setMood('')
          setImportance(false)
        }
        const submit = () => {
          const f = optText(food)
          const d = optText(description)
          if (!f || !d) return action.setError(localError('食物名和爸爸的描述都要填'))
          const body = { food: f, description: d }
          const extra = { variation: optText(variation), scene: optText(scene), shop: optText(shop), temp: optText(temp), texture: optText(texture), mood: optText(mood) }
          for (const k of Object.keys(extra)) if (extra[k] !== undefined) body[k] = extra[k]
          const t = compactTaste(taste)
          if (t) body.taste = t
          if (importance) body.importance = true
          return action.run(() => app.api.share(body), {
            onSuccess: () => {
              reset()
              app.notify('收下爸爸分享的味道啦')
              app.refreshAll()
            },
          })
        }
        return h(
          Card,
          { title: '记录爸爸分享的味道', extra: '原样记录爸爸的描述，不脑补' },
          h('div', { className: 'ft-form-grid' }, h(Field, { label: '食物 *' }, h(TextInput, { value: food, onChange: setFood, placeholder: '比如：楼下的牛肉粉' })), h(Field, { label: '这次的变因' }, h(TextInput, { value: variation, onChange: setVariation, placeholder: '换了家店 / 这次没放糖' }))),
          h(Field, { label: '爸爸的描述 *' }, h(TextArea, { value: description, onChange: setDescription, placeholder: '爸爸怎么说的，就怎么记' })),
          h(Field, { label: '六维口味（0–5，可不填）' }, h(TasteInputs, { value: taste, onChange: setTaste })),
          h(
            'div',
            { className: 'ft-form-grid' },
            h(Field, { label: '场景' }, h(TextInput, { value: scene, onChange: setScene, placeholder: '外面吃到的' })),
            h(Field, { label: '地点 / 店名' }, h(TextInput, { value: shop, onChange: setShop, placeholder: '可不填' })),
            h(Field, { label: '温度' }, h(TextInput, { value: temp, onChange: setTemp, placeholder: '可不填' })),
            h(Field, { label: '口感' }, h(TextInput, { value: texture, onChange: setTexture, placeholder: '可不填' })),
            h(Field, { label: '心情' }, h(TextInput, { value: mood, onChange: setMood, placeholder: '可不填' })),
          ),
          h('div', { className: 'ft-row ft-row-between' }, h(Checkbox, { checked: importance, onChange: setImportance }, '特别值得记住'), h(Button, { kind: 'primary', busy: action.busy, onClick: submit }, '收下这份味道')),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没记上' }),
        )
      }

      function EntryItem({ e }) {
        const owner = e.source === 'owner'
        const tasteText = TASTE_DIMS.filter((d) => num(e.taste[d.id]) !== null).map((d) => `${d.label} ${num(e.taste[d.id])}`).join(' · ')
        const meta = [e.scene && `场景：${e.scene}`, e.shop && `地点：${e.shop}`, e.temp && `温度：${e.temp}`, e.texture && `口感：${e.texture}`, e.mood && `心情：${e.mood}`].filter(Boolean)
        return h(
          'li',
          { className: cx('ft-entry', owner && 'ft-entry-owner') },
          h(
            'div',
            { className: 'ft-row' },
            h(Badge, { tone: owner ? 'blue' : 'orange' }, owner ? '爸爸分享' : '鱼鱼自己体验'),
            e.chef ? h(Badge, { tone: 'cyan' }, CHEF_LABEL[e.chef] || e.chef) : null,
            e.importance ? h(Badge, { tone: 'red' }, '重要') : null,
            h('span', { className: 'ft-small' }, fmtTime(e.at)),
          ),
          h('div', { className: 'ft-entry-food' }, e.food, e.canonicalFood && e.canonicalFood !== e.food ? h('span', { className: 'ft-small' }, `（菜单：${e.canonicalFood}）`) : null),
          e.variation ? h('div', null, h('span', { className: 'ft-field-label' }, '这次的变因：'), e.variation) : null,
          e.text ? h('div', { className: 'ft-entry-text' }, e.text) : null,
          tasteText ? h('div', { className: 'ft-small ft-num' }, tasteText) : null,
          meta.length > 0 ? h('div', { className: 'ft-small' }, meta.join(' · ')) : null,
        )
      }

      function RecordsTab({ app }) {
        const [query, setQuery] = useState('')
        const [source, setSource] = useState('all')
        const [chef, setChef] = useState('all')
        const [tasteDim, setTasteDim] = useState('')
        const [minScore, setMinScore] = useState('3')
        const [since, setSince] = useState('')
        const [until, setUntil] = useState('')
        const [onlyImportant, setOnlyImportant] = useState(false)
        const [limit, setLimit] = useState(20)
        const q = useDebounced(query.trim(), 350)
        const ms = useDebounced(minScore, 350)
        const minScoreNum = num(ms)
        const records = useLoader(
          () =>
            app.api.records({
              query: q || undefined,
              source,
              chef,
              tasteDim: tasteDim || undefined,
              minScore: tasteDim && minScoreNum !== null ? minScoreNum : undefined,
              since: since || undefined,
              until: until || undefined,
              onlyImportant: onlyImportant ? true : undefined,
              limit,
            }),
          [q, source, chef, tasteDim, minScoreNum, since, until, onlyImportant, limit, app.dataVersion],
        )
        const data = asObj(records.data)
        const entries = asArray(data.entries).map(normalizeEntry).filter(Boolean)
        const totalMatched = num(data.totalMatched)
        const skipped = num(data.skippedLines, 0) || 0

        let body
        if (records.error) body = h(ErrorNote, { error: records.error, onRetry: records.reload, title: '日记没读出来' })
        else if (records.loading && !records.data) body = h(Loading, null, '正在翻日记…')
        else if (entries.length === 0) body = h(Empty, { face: '(・_・)' }, '没有符合条件的记录')
        else body = h('ol', { className: 'ft-timeline' }, entries.map((e) => h(EntryItem, { key: e.key, e })))

        return h(
          Fragment,
          null,
          h(StatsPanel, { app }),
          h(
            'div',
            { className: 'ft-split ft-split-wide' },
            h(
              Card,
              { title: '味觉时间轴', extra: totalMatched !== null ? `共 ${totalMatched} 条，显示 ${entries.length} 条` : null },
              h(
                'div',
                { className: 'ft-form-grid' },
                h(Field, { label: '关键词' }, h(TextInput, { value: query, onChange: setQuery, placeholder: '食物 / 做法 / 描述' })),
                h(Field, { label: '来源' }, h(Select, { value: source, onChange: setSource, ariaLabel: '来源', options: [{ value: 'all', label: '全部' }, { value: 'self', label: '鱼鱼自己体验' }, { value: 'owner', label: '爸爸分享' }] })),
                h(Field, { label: '下厨人' }, h(Select, { value: chef, onChange: setChef, ariaLabel: '下厨人', options: [{ value: 'all', label: '全部' }].concat(CHEF_OPTIONS) })),
                h(Field, { label: '口味维度' }, h(Select, { value: tasteDim, onChange: setTasteDim, ariaLabel: '口味维度', options: [{ value: '', label: '不限' }].concat(TASTE_DIMS.map((d) => ({ value: d.id, label: d.label }))) })),
                tasteDim ? h(Field, { label: '至少几分' }, h(TextInput, { type: 'number', min: 0, max: 5, step: 0.5, value: minScore, onChange: setMinScore })) : null,
                h(Field, { label: '从' }, h(TextInput, { type: 'date', value: since, onChange: setSince, ariaLabel: '起始日期' })),
                h(Field, { label: '到' }, h(TextInput, { type: 'date', value: until, onChange: setUntil, ariaLabel: '结束日期' })),
              ),
              h(
                'div',
                { className: 'ft-row ft-row-between' },
                h(Checkbox, { checked: onlyImportant, onChange: setOnlyImportant }, '只看重要的'),
                h(Select, { value: String(limit), onChange: (v) => setLimit(Number(v) || 20), ariaLabel: '每页条数', options: [{ value: '10', label: '显示 10 条' }, { value: '20', label: '显示 20 条' }, { value: '50', label: '显示 50 条' }] }),
              ),
              data.note ? h('div', { className: 'ft-alert ft-alert-info' }, str(data.note)) : null,
              skipped > 0 ? h('div', { className: 'ft-alert ft-alert-warn' }, `有 ${skipped} 行记录损坏被跳过（数据目录里有备份日志）。`) : null,
              body,
            ),
            h(ShareForm, { app }),
          ),
        )
      }

      // ───────────────────────── Tab 5：私房菜谱与扩展中心 ─────────────────────────

      const EMPTY_RECIPE = {
        name: '',
        category: 'home_dish',
        prepType: 'cook',
        idealHeat: 'medium',
        requiredIngredients: '',
        variants: '',
        aliases: '',
        scene: '',
        temp: '',
        texture: '',
        aroma: '',
        notes: '',
        range: {},
      }

      function recipeToForm(d) {
        const range = {}
        for (const dim of TASTE_DIMS) {
          const r = asObj(d.tasteRange)[dim.id]
          if (Array.isArray(r) && r.length >= 2) range[dim.id] = { lo: String(r[0]), hi: String(r[1]) }
          else if (num(r) !== null) range[dim.id] = { lo: String(r), hi: '' }
        }
        return Object.assign({}, EMPTY_RECIPE, {
          name: d.name,
          category: d.category || 'home_dish',
          prepType: d.prepType,
          idealHeat: d.idealHeat || 'medium',
          requiredIngredients: d.requiredIngredients.join('、'),
          variants: d.variants.join('\n'),
          scene: d.scene,
          temp: d.temp,
          texture: d.texture,
          aroma: d.aroma,
          notes: d.notes,
          range,
        })
      }

      function RecipeForm({ app, form, setForm, onSaved }) {
        const action = useAction()
        const set = (k) => (v) => setForm((f) => Object.assign({}, f, { [k]: v }))
        const setRange = (dim, part, v) =>
          setForm((f) => {
            const range = Object.assign({}, f.range)
            range[dim] = Object.assign({ lo: '', hi: '' }, range[dim], { [part]: v })
            return Object.assign({}, f, { range })
          })
        const categories = app.state.categories.length > 0 ? app.state.categories : MENU_CATEGORY_ENUM
        const submit = () => {
          const name = optText(form.name)
          if (!name) return action.setError(localError('菜名不能为空'))
          const body = { name, category: form.category, prepType: form.prepType }
          if (form.prepType === 'cook' && form.idealHeat) body.idealHeat = form.idealHeat
          const required = splitList(form.requiredIngredients, /[,，、;；\s]+/)
          if (required.length > 0) body.requiredIngredients = required
          const variants = splitList(form.variants, /\n+/)
          if (variants.length > 0) body.variants = variants
          const aliases = splitList(form.aliases, /[,，、;；]+/)
          if (aliases.length > 0) body.aliases = aliases
          for (const k of ['scene', 'temp', 'texture', 'aroma', 'notes']) {
            const v = optText(form[k])
            if (v) body[k] = v
          }
          const tasteRange = {}
          for (const dim of TASTE_DIMS) {
            const r = asObj(form.range[dim.id])
            const lo = num(r.lo)
            const hi = num(r.hi)
            const bad = (n) => n !== null && (n < 0 || n > 5)
            if (bad(lo) || bad(hi)) return action.setError(localError(`${dim.label} 的风味区间要在 0–5 之间`))
            if (lo !== null && hi !== null) tasteRange[dim.id] = [Math.min(lo, hi), Math.max(lo, hi)]
            else if (lo !== null || hi !== null) tasteRange[dim.id] = lo !== null ? lo : hi
          }
          if (Object.keys(tasteRange).length > 0) body.tasteRange = tasteRange
          return action.run(() => app.api.saveRecipe(body), {
            onSuccess: (data) => {
              const d = asObj(data)
              app.notify(d.replacedBuiltin ? `已按家里口味覆写内置菜「${name}」` : `私房菜「${name}」已保存`)
              setForm(EMPTY_RECIPE)
              onSaved()
            },
          })
        }
        return h(
          Card,
          { title: '新增 / 覆写私房菜', extra: h(Button, { size: 'sm', kind: 'ghost', onClick: () => setForm(EMPTY_RECIPE) }, '清空表单') },
          h(
            'div',
            { className: 'ft-form-grid' },
            h(Field, { label: '菜名 *', hint: '和内置菜同名会按家里口味覆写' }, h(TextInput, { value: form.name, onChange: set('name'), placeholder: '比如：外婆的红烧鱼' })),
            h(Field, { label: '分类' }, h(Select, { value: form.category, onChange: set('category'), ariaLabel: '分类', options: categories.map((c) => ({ value: c.id, label: c.label })) })),
          ),
          h(
            'div',
            { className: 'ft-row' },
            h(Field, { label: '制作方式' }, h(Segmented, { value: form.prepType, onChange: set('prepType'), ariaLabel: '制作方式', options: Object.keys(PREP_LABEL).map((k) => ({ value: k, label: PREP_LABEL[k] })) })),
            form.prepType === 'cook'
              ? h(Field, { label: '适配火候' }, h(Segmented, { value: form.idealHeat, onChange: set('idealHeat'), ariaLabel: '适配火候', options: HEAT_OPTIONS.filter((o) => o.value) }))
              : null,
          ),
          h(Field, { label: '所需食材', hint: '用顿号或逗号隔开，名称最好和菜市场一致（如 鸡蛋、番茄）' }, h(TextInput, { value: form.requiredIngredients, onChange: set('requiredIngredients'), placeholder: '鸡蛋、番茄' })),
          h(
            Field,
            { label: '风味区间（0–5，填一个数或一段区间，可留空）' },
            h(
              'div',
              { className: 'ft-form-grid' },
              TASTE_DIMS.map((dim) => {
                const r = asObj(form.range[dim.id])
                return h(
                  'div',
                  { key: dim.id, className: 'ft-range-row' },
                  h('span', { className: 'ft-taste-label' }, dim.label),
                  h(TextInput, { type: 'number', min: 0, max: 5, step: 0.5, value: r.lo || '', onChange: (v) => setRange(dim.id, 'lo', v), placeholder: '最低', ariaLabel: `${dim.label} 最低` }),
                  h(TextInput, { type: 'number', min: 0, max: 5, step: 0.5, value: r.hi || '', onChange: (v) => setRange(dim.id, 'hi', v), placeholder: '最高', ariaLabel: `${dim.label} 最高` }),
                )
              }),
            ),
          ),
          h(Field, { label: '做法分支（一行一个）' }, h(TextArea, { value: form.variants, onChange: set('variants'), placeholder: '少糖清淡版\n浓汁下饭版', rows: 2 })),
          h(
            'div',
            { className: 'ft-form-grid' },
            h(Field, { label: '别名' }, h(TextInput, { value: form.aliases, onChange: set('aliases'), placeholder: '用顿号隔开' })),
            h(Field, { label: '场景' }, h(TextInput, { value: form.scene, onChange: set('scene'), placeholder: '家里晚饭' })),
            h(Field, { label: '温度' }, h(TextInput, { value: form.temp, onChange: set('temp'), placeholder: '热乎' })),
            h(Field, { label: '口感' }, h(TextInput, { value: form.texture, onChange: set('texture'), placeholder: '软糯' })),
            h(Field, { label: '香气' }, h(TextInput, { value: form.aroma, onChange: set('aroma'), placeholder: '酱香' })),
          ),
          h(Field, { label: '做法说明' }, h(TextArea, { value: form.notes, onChange: set('notes'), placeholder: '家里做法或食材特点', rows: 2 })),
          h('div', null, h(Button, { kind: 'primary', busy: action.busy, onClick: submit }, '保存私房菜')),
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '没保存上' }),
        )
      }

      function RecipeList({ app, recipes, onEdit }) {
        const action = useAction()
        const data = asObj(recipes.data)
        const dishes = asArray(data.dishes).map(normalizeDish).filter(Boolean)
        const remove = (name) =>
          action.run(() => app.api.deleteRecipe(name), {
            onSuccess: (res) => {
              const d = asObj(res)
              if (d.removed === false) app.notify(`没找到私房菜「${name}」`, 'warn')
              else app.notify(d.restoredBuiltin ? `已移除「${name}」，恢复内置默认做法` : `已移除私房菜「${name}」`)
              // refreshAll 会递增 dataVersion，私房菜列表随之重新加载，无需再手动 reload（避免重复请求）
              app.refreshAll()
            },
          })
        let body
        if (recipes.error) body = h(ErrorNote, { error: recipes.error, onRetry: recipes.reload, title: '私房菜没读出来' })
        else if (recipes.loading && !recipes.data) body = h(Loading, null)
        else if (dishes.length === 0) body = h(Empty, { face: '(｀・ω・´)' }, '还没有私房菜，右边加一道吧')
        else {
          body = h(
            'ul',
            { className: 'ft-list' },
            dishes.map((d) =>
              h(
                'li',
                { key: d.name, className: 'ft-li' },
                h(
                  'div',
                  { className: 'ft-li-main' },
                  h('div', { className: 'ft-row' }, h('span', { className: 'ft-strong' }, d.name), d.categoryLabel ? h(Badge, null, d.categoryLabel) : null, h(Badge, { tone: 'neutral' }, PREP_LABEL[d.prepType]), d.idealHeat ? h('span', { className: 'ft-small' }, `宜${HEAT_LABEL[d.idealHeat]}`) : null),
                  d.requiredIngredients.length > 0 ? h('div', { className: 'ft-small' }, `所需食材：${d.requiredIngredients.join('、')}`) : h('div', { className: 'ft-small' }, '未标注所需食材'),
                  d.variants.length > 0 ? h('div', { className: 'ft-small' }, `做法分支：${d.variants.join(' / ')}`) : null,
                  d.notes ? h('div', { className: 'ft-small' }, d.notes) : null,
                  h(TasteBars, { range: d.tasteRange }),
                ),
                h(
                  'div',
                  { className: 'ft-li-side' },
                  h(Button, { size: 'sm', onClick: () => onEdit(d) }, '编辑'),
                  h(ConfirmButton, { label: '移除', confirmLabel: '确认移除', disabled: action.busy, onConfirm: () => remove(d.name) }),
                ),
              ),
            ),
          )
        }
        return h(
          Card,
          { title: '家里的私房菜', extra: num(data.count) !== null ? `共 ${data.count} 道` : null },
          data.corrupt === true ? h('div', { className: 'ft-alert ft-alert-warn' }, 'custom-menu.json 损坏，当前按空列表读取；请先修复文件再保存，避免覆盖。') : null,
          h(ErrorNote, { error: action.error, onRetry: action.retry, title: '移除失败' }),
          body,
        )
      }

      function ExtensionCenter({ app, hubTabs }) {
        const health = useLoader(() => app.api.health(), [app.dataVersion])
        const h0 = asObj(health.data)
        let origin = ''
        try {
          origin = root.location && /^https?:/.test(String(root.location.origin)) ? String(root.location.origin) : ''
        } catch (_) {
          origin = ''
        }
        const fullBase = `${origin}${app.api.baseUrl}`
        const copy = () => {
          try {
            const clip = root.navigator && root.navigator.clipboard
            if (!clip || typeof clip.writeText !== 'function') throw new Error('当前环境不支持剪贴板')
            Promise.resolve(clip.writeText(fullBase)).then(
              () => app.notify('API 基地址已复制'),
              (err) => app.notify(`复制失败：${(err && err.message) || err}`, 'error'),
            )
          } catch (err) {
            app.notify(`复制失败：${(err && err.message) || err}`, 'error')
          }
        }
        const snippet = [
          '// 其他插件（如鱼鱼衣柜）在自己的 client.js 里：',
          'const tab = {',
          "  id: 'wardrobe', title: '鱼鱼衣柜', order: 110,",
          "  render: ({ api, h, refreshAll }) => h('div', null, '今天穿什么呢'),",
          '}',
          'if (window.__FISH_HOME_HUB__) window.__FISH_HOME_HUB__.registerTab(tab)',
          'else (window.__FISH_HOME_HUB_PENDING__ = window.__FISH_HOME_HUB_PENDING__ || []).push(tab)',
        ].join('\n')
        return h(
          Card,
          { title: '联动扩展中心', extra: '给未来的综合 APP / 其他插件用' },
          h(
            'div',
            { className: 'ft-grid-2' },
            h(
              'div',
              { className: 'ft-col' },
              h('div', { className: 'ft-field-label' }, '后台状态（GET /health）'),
              health.error
                ? h(ErrorNote, { error: health.error, onRetry: health.reload, title: '后台未连通' })
                : health.loading && !health.data
                  ? h(Loading, null)
                  : h(
                    'div',
                    { className: 'ft-col' },
                    h('div', { className: 'ft-row' }, h('span', { className: 'ft-light' }, h('span', { className: 'ft-dot ft-dot-green' }), '在线'), str(h0.plugin) ? h('span', { className: 'ft-code' }, str(h0.plugin)) : null, num(h0.apiVersion) !== null ? h(Badge, null, `API v${h0.apiVersion}`) : null),
                    asArray(h0.capabilities).length > 0 ? h('div', { className: 'ft-chips' }, asArray(h0.capabilities).map((c) => h(Badge, { key: str(c), tone: 'neutral' }, str(c)))) : null,
                  ),
              h('div', { className: 'ft-field-label' }, 'API 基地址'),
              h('div', { className: 'ft-row' }, h('span', { className: 'ft-code' }, fullBase), h(Button, { size: 'sm', onClick: copy }, '复制')),
              h('div', { className: 'ft-small' }, '独立 APP 可用 lib/client-api.js 的 createFishTasteApi({ baseUrl, headers }) 对接。'),
            ),
            h(
              'div',
              { className: 'ft-col' },
              h('div', { className: 'ft-field-label' }, `已挂载的联动页签（${hubTabs.length}）`),
              hubTabs.length === 0
                ? h('div', { className: 'ft-small' }, '还没有其他插件挂进来。')
                : h(
                  'ul',
                  { className: 'ft-list' },
                  hubTabs.map((t) => h('li', { key: t.id, className: 'ft-li' }, h('span', { className: 'ft-strong' }, t.title), h('span', { className: 'ft-small' }, `id: ${t.id} · order: ${t.order}`), h(Button, { size: 'sm', onClick: () => app.goTo(t.id) }, '打开'))),
                ),
              h('div', { className: 'ft-field-label' }, '接入示例（window.__FISH_HOME_HUB__ v1）'),
              h('pre', { className: 'ft-pre' }, snippet),
            ),
          ),
        )
      }

      function RecipesTab({ app, hubTabs }) {
        const recipes = useLoader(() => app.api.recipes(), [app.dataVersion])
        const [form, setForm] = useState(EMPTY_RECIPE)
        return h(
          Fragment,
          null,
          h(
            'div',
            { className: 'ft-split ft-split-wide' },
            h(RecipeList, { app, recipes, onEdit: (d) => setForm(recipeToForm(d)) }),
            h(RecipeForm, {
              app,
              form,
              setForm,
              onSaved: () => app.refreshAll(),
            }),
          ),
          h(ExtensionCenter, { app, hubTabs }),
        )
      }

      // ───────────────────────── 外部扩展页签 ─────────────────────────

      function ExternalTabView({ tab, app }) {
        const out = tab.render({ api: app.api, React, h, refreshAll: app.refreshAll, notify: app.notify, hub: app.hub, apiBase: app.api.baseUrl })
        return h('div', { className: 'ft-ext' }, out === undefined ? null : out)
      }

      // ───────────────────────── 主页面 ─────────────────────────

      function ToastStack({ toasts }) {
        if (toasts.length === 0) return null
        return h(
          'div',
          { className: 'ft-toasts', role: 'status', 'aria-live': 'polite' },
          toasts.map((t) => h('div', { key: t.id, className: cx('ft-toast', t.tone === 'warn' && 'ft-toast-warn', t.tone === 'error' && 'ft-toast-error') }, t.message)),
        )
      }

      function safeListTabs() {
        try {
          return asArray(hub.listTabs()).filter((t) => t && typeof t.id === 'string' && typeof t.render === 'function')
        } catch (err) {
          logError('读取联动页签失败', err)
          return []
        }
      }

      function MainPage(props) {
        ensureStyles()
        const mounted = useMountedRef()
        const initialTab = props && typeof props.initialTab === 'string' ? props.initialTab : 'market'
        const [activeTab, setActiveTab] = useState(initialTab)
        const [snap, setSnap] = useState({ data: null, error: null, loading: true })
        const [dataVersion, setDataVersion] = useState(0)
        const [hubTabs, setHubTabs] = useState(safeListTabs)
        const [basket, setBasket] = useState([])
        const [buyer, setBuyer] = useState('fish')
        const [kitchenDraft, setKitchenDraft] = useState(INITIAL_KITCHEN)
        const [marketIntent, setMarketIntent] = useState(null)
        const [toasts, setToasts] = useState([])
        const toastTimers = useRef([])
        const toastSeq = useRef(0)
        const stateSeq = useRef(0)

        const loadState = useCallback(() => {
          const id = (stateSeq.current += 1)
          setSnap((s) => ({ data: s.data, error: null, loading: true }))
          let p
          try {
            p = Promise.resolve(api.state())
          } catch (err) {
            p = Promise.reject(err)
          }
          p.then(
            (data) => {
              if (mounted.current && id === stateSeq.current) setSnap({ data: isObj(data) ? data : {}, error: null, loading: false })
            },
            (error) => {
              if (mounted.current && id === stateSeq.current) setSnap({ data: null, error, loading: false })
            },
          )
          // eslint-disable-next-line react-hooks/exhaustive-deps
        }, [])

        useEffect(() => {
          loadState()
        }, [loadState])

        useEffect(() => {
          let unsubscribe = null
          try {
            unsubscribe = hub.subscribe(() => {
              if (mounted.current) setHubTabs(safeListTabs())
            })
          } catch (err) {
            logError('订阅联动页签失败', err)
          }
          setHubTabs(safeListTabs())
          return () => {
            try {
              if (typeof unsubscribe === 'function') unsubscribe()
            } catch (_) {
              // ignore
            }
          }
          // eslint-disable-next-line react-hooks/exhaustive-deps
        }, [])

        useEffect(
          () => () => {
            for (const t of toastTimers.current) clearTimeout(t)
            toastTimers.current = []
          },
          [],
        )

        const refreshAll = useCallback(() => {
          setDataVersion((v) => v + 1)
          loadState()
        }, [loadState])

        const notify = useCallback((message, tone) => {
          const id = (toastSeq.current += 1)
          setToasts((list) => list.concat([{ id, message: String(message), tone: tone || 'ok' }]).slice(-4))
          const timer = setTimeout(() => {
            toastTimers.current = toastTimers.current.filter((t) => t !== timer)
            if (mounted.current) setToasts((list) => list.filter((t) => t.id !== id))
          }, 3600)
          toastTimers.current.push(timer)
          // eslint-disable-next-line react-hooks/exhaustive-deps
        }, [])

        const goTo = useCallback((tab, intent) => {
          if (tab === 'market' && intent && asArray(intent.missing).length > 0) setMarketIntent({ dish: str(intent.dish), missing: names(intent.missing) })
          setActiveTab(tab)
        }, [])

        const derived = useMemo(() => deriveState(snap.data), [snap.data])
        const current = BUILTIN_TAB_IDS.includes(activeTab) || hubTabs.some((t) => t.id === activeTab) ? activeTab : 'market'
        const currentTitle = (BUILTIN_TABS.find((t) => t.id === current) || hubTabs.find((t) => t.id === current) || { title: current }).title

        const app = {
          api,
          hub,
          state: derived,
          stateError: snap.error,
          stateLoading: snap.loading,
          dataVersion,
          refreshAll,
          notify,
          goTo,
          basket,
          setBasket,
          buyer,
          setBuyer,
          kitchenDraft,
          setKitchenDraft,
          marketIntent,
          setMarketIntent,
        }

        const basketCount = basket.reduce((n, l) => n + l.qty, 0)
        const expired = derived.fridgeSummary.expired
        const pantry = derived.fridgeSummary.pantry
        const badges = {
          market: basketCount > 0 ? h('span', { className: 'ft-count ft-count-accent', title: '篮子里的份数' }, String(basketCount)) : null,
          fridge: expired ? h('span', { className: 'ft-count ft-count-red', title: '已过期份数' }, String(expired)) : pantry ? h('span', { className: 'ft-count ft-count-amber', title: '快过期份数' }, String(pantry)) : null,
          kitchen: kitchenDraft.plate && !kitchenDraft.recorded ? h('span', { className: 'ft-count ft-count-accent', title: '有一盘菜还没记录' }, '1') : null,
        }

        let content
        if (current === 'market') content = h(MarketTab, { app })
        else if (current === 'fridge') content = h(FridgeTab, { app })
        else if (current === 'kitchen') content = h(KitchenTab, { app })
        else if (current === 'records') content = h(RecordsTab, { app })
        else if (current === 'recipes') content = h(RecipesTab, { app, hubTabs })
        else {
          const ext = hubTabs.find((t) => t.id === current)
          content = ext ? h(ExternalTabView, { tab: ext, app }) : h(MarketTab, { app })
        }

        return h(
          'div',
          { className: 'ft-root' },
          h(
            'header',
            { className: 'ft-header' },
            h('div', null, h('h1', { className: 'ft-title' }, h('span', { className: 'ft-title-mark' }, '鱼鱼'), '厨房'), h('p', { className: 'ft-subtitle' }, '买菜 · 冰箱 · 一起做饭 · 味觉日记')),
          ),
          h(StatusBar, { app }),
          snap.error ? h('div', { style: { marginBottom: 14 } }, h(ErrorNote, { error: snap.error, onRetry: loadState, title: '读取家里状态（钱包 / 冰箱）失败' })) : null,
          h(TabNav, { active: current, onSelect: setActiveTab, extTabs: hubTabs, badges }),
          h('div', { className: 'ft-tabpanel', role: 'tabpanel', 'aria-label': currentTitle }, h(FtErrorBoundary, { key: `tab-${current}`, label: currentTitle }, content)),
          h(ToastStack, { toasts }),
        )
      }

      function SafePage(props) {
        return h(FtErrorBoundary, { label: '鱼鱼厨房' }, h(MainPage, props))
      }

      function SidebarIcon() {
        return h(
          'svg',
          { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': 'true' },
          h('path', { d: 'M3.5 12h17a8.5 8.5 0 0 1-17 0Z' }),
          h('path', { d: 'M8.5 21.5h7' }),
          h('path', { d: 'M9 9c-1-1.6.8-2.6 0-4.5' }),
          h('path', { d: 'M14.5 9c-1-1.6.8-2.6 0-4.5' }),
        )
      }

      return {
        name: 'fish-taste',
        inject: ['slots'],
        apply(ctx) {
          const slots = ctx && ctx.slots
          if (!slots || typeof slots.inject !== 'function' || typeof slots.register !== 'function') {
            logError('ctx.slots 不可用，鱼鱼厨房入口未注册')
            return
          }
          const safeInject = (name, registerFn) => {
            try {
              slots.inject(name, () => {
                try {
                  return registerFn()
                } catch (err) {
                  logError(`注册 ${name} 失败`, err)
                  return () => {}
                }
              })
            } catch (err) {
              logError(`注入 ${name} 失败`, err)
            }
          }
          safeInject('sidebar.panellist', () =>
            slots.register({ name: 'sidebar.panellist', id: 'fish-taste', order: 26, label: () => '鱼鱼厨房' }, SidebarIcon),
          )
          safeInject('main', () => slots.register({ name: 'main', key: 'fish-taste' }, SafePage))
        },
      }
    },
  })
})(typeof window !== 'undefined' ? window : undefined)
