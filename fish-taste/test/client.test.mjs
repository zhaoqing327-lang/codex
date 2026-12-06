/**
 * 鱼鱼厨房前端离线测试（零依赖：Mock React / window.__ModuleLoader__ / slots / fetch）
 *
 *   node --test ./fish-taste/test/client.test.mjs
 *
 * - client.js 以 `new Function('window', 'console', src)` 方式在假 window 中执行，模拟 DSH 渲染进程；
 * - 用一个极简 React（hooks + class + ErrorBoundary 语义）把组件渲染成纯对象树并模拟点击/输入；
 * - Mock 后端按第 5 节契约校验路径、方法、参数名（未知参数直接 400），用来防止字段改名或多传。
 * Mock fetch 只存在于本测试文件中，client.js 本身没有任何假数据回退。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  BUILTIN_TAB_IDS,
  DEFAULT_API_BASE,
  ERROR_CODES,
  FISH_HOME_HUB_KEY,
  FISH_HOME_HUB_PENDING_KEY,
  FishTasteApiError,
  buildQuery,
  createFishHomeHub,
  createFishTasteApi,
  ensureFishHomeHub,
  isFishHomeHub,
  isFishTasteApiError,
} from '../lib/client-api.js'

const PLUGIN_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const CLIENT_PATH = path.join(PLUGIN_ROOT, 'client.js')
const CLIENT_API_PATH = path.join(PLUGIN_ROOT, 'lib', 'client-api.js')
const CLIENT_SRC = fs.readFileSync(CLIENT_PATH, 'utf8')
const CLIENT_API_SRC = fs.readFileSync(CLIENT_API_PATH, 'utf8')
const PREFIX = '/fish-taste/api/v1'

const tick = () => new Promise((resolve) => setTimeout(resolve, 0))
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1')
}

// ───────────────────────── 极简 React ─────────────────────────

function createMiniReact() {
  const Fragment = Symbol.for('mini.fragment')
  let currentFrame = null
  let faultInjector = null

  class Component {
    constructor(props) {
      this.props = props
      this.state = {}
    }

    setState(update) {
      const next = typeof update === 'function' ? update(this.state, this.props) : update
      if (next === null || next === undefined) return
      this.state = Object.assign({}, this.state, next)
      if (this.__root && !this.__dead) this.__root.markDirty()
    }
  }

  function createElement(type, props, ...children) {
    if (faultInjector && faultInjector(type, props || {})) throw new Error('测试注入的渲染故障')
    if (type === undefined || type === null) throw new Error('createElement: type is invalid')
    const p = Object.assign({}, props || {})
    const key = p.key === undefined ? null : p.key
    delete p.key
    if (children.length === 1) p.children = children[0]
    else if (children.length > 1) p.children = children
    return { $$typeof: 'mini.element', type, key, props: p }
  }

  function slot() {
    if (!currentFrame) throw new Error('Invalid hook call: hooks can only be called inside a function component')
    const i = currentFrame.hookIndex
    currentFrame.hookIndex += 1
    return { frame: currentFrame, i }
  }
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((x, k) => !Object.is(x, b[k]))

  function useState(initial) {
    const { frame, i } = slot()
    if (!(i in frame.hooks)) frame.hooks[i] = { value: typeof initial === 'function' ? initial() : initial }
    const s = frame.hooks[i]
    if (!s.set) {
      s.set = (update) => {
        const next = typeof update === 'function' ? update(s.value) : update
        if (Object.is(next, s.value)) return
        s.value = next
        if (!frame.dead) frame.root.markDirty()
      }
    }
    return [s.value, s.set]
  }
  function useEffect(fn, deps) {
    const { frame, i } = slot()
    const s = frame.hooks[i] || (frame.hooks[i] = { kind: 'effect', hasRun: false })
    if (!s.hasRun || deps === undefined || changed(s.deps, deps)) frame.root.pendingEffects.push({ frame, s, fn, deps })
  }
  function useMemo(fn, deps) {
    const { frame, i } = slot()
    const s = frame.hooks[i] || (frame.hooks[i] = { has: false })
    if (!s.has || changed(s.deps, deps)) {
      s.value = fn()
      s.deps = deps
      s.has = true
    }
    return s.value
  }
  const useCallback = (fn, deps) => useMemo(() => fn, deps)
  function useRef(initial) {
    const { frame, i } = slot()
    if (!(i in frame.hooks)) frame.hooks[i] = { current: initial }
    return frame.hooks[i]
  }

  function typeName(type) {
    if (typeof type === 'string') return type
    if (type === Fragment) return '#frag'
    return type.name || 'Anonymous'
  }

  function createRoot() {
    const root = {
      frames: new Map(),
      visited: new Set(),
      pendingEffects: [],
      dirty: false,
      tree: null,
      element: null,
      components: new Set(),
      caught: [],
      renders: 0,
    }
    root.markDirty = () => {
      root.dirty = true
    }

    function unmountFrame(p, frame) {
      frame.dead = true
      if (frame.instance) {
        frame.instance.__dead = true
        if (typeof frame.instance.componentWillUnmount === 'function') frame.instance.componentWillUnmount()
      }
      for (const s of frame.hooks) {
        if (s && s.kind === 'effect' && typeof s.cleanup === 'function') s.cleanup()
      }
      root.frames.delete(p)
    }

    function getFrame(p, type) {
      let frame = root.frames.get(p)
      if (frame && frame.type !== type) {
        unmountFrame(p, frame)
        frame = null
      }
      if (!frame) {
        frame = { type, hooks: [], hookIndex: 0, root, dead: false, instance: null }
        root.frames.set(p, frame)
      }
      return frame
    }

    function renderChildren(children, p) {
      const list = Array.isArray(children) ? children : [children]
      const out = []
      list.forEach((c, i) => {
        const seg = c && c.$$typeof === 'mini.element' && c.key !== null ? `k${String(c.key)}` : `i${i}`
        const r = renderNode(c, `${p}/${seg}`)
        if (Array.isArray(r)) out.push(...r)
        else if (r !== null) out.push(r)
      })
      return out
    }

    function renderNode(node, p) {
      if (node === null || node === undefined || typeof node === 'boolean') return null
      if (typeof node === 'string' || typeof node === 'number') return String(node)
      if (Array.isArray(node)) return renderChildren(node, p)
      if (!node || node.$$typeof !== 'mini.element') throw new Error('Objects are not valid as a React child')
      const { type, props } = node
      const ep = `${p}:${typeName(type)}`
      if (type === Fragment) return renderChildren(props.children, ep)
      if (typeof type === 'string') {
        const rest = Object.assign({}, props)
        delete rest.children
        return { type, props: rest, children: renderChildren(props.children, ep) }
      }
      if (typeof type !== 'function') throw new Error(`Element type is invalid: ${String(type)}`)
      root.visited.add(ep)
      root.components.add(type)
      const frame = getFrame(ep, type)
      if (type.prototype instanceof Component) {
        let inst = frame.instance
        if (!inst) {
          inst = new type(props)
          inst.__root = root
          frame.instance = inst
        } else {
          inst.props = props
        }
        const inner = () => renderNode(inst.render(), `${ep}/r`)
        if (typeof type.getDerivedStateFromError !== 'function') return inner()
        const effectMark = root.pendingEffects.length
        const visitedBefore = new Set(root.visited)
        try {
          return inner()
        } catch (err) {
          root.pendingEffects.length = effectMark
          for (const v of Array.from(root.visited)) if (!visitedBefore.has(v)) root.visited.delete(v)
          inst.state = Object.assign({}, inst.state, type.getDerivedStateFromError(err))
          root.caught.push(err)
          if (typeof inst.componentDidCatch === 'function') inst.componentDidCatch(err, { componentStack: '\n    at (mini)' })
          return inner()
        }
      }
      frame.hookIndex = 0
      const prev = currentFrame
      currentFrame = frame
      let out
      try {
        out = type(props)
      } finally {
        currentFrame = prev
      }
      return renderNode(out, `${ep}/r`)
    }

    root.flush = () => {
      root.dirty = false
      root.visited = new Set()
      root.pendingEffects = []
      root.renders += 1
      root.tree = renderNode(root.element, 'root')
      for (const [p, frame] of Array.from(root.frames)) if (!root.visited.has(p)) unmountFrame(p, frame)
      const effects = root.pendingEffects
      root.pendingEffects = []
      for (const e of effects) {
        if (e.frame.dead) continue
        if (typeof e.s.cleanup === 'function') e.s.cleanup()
        const r = e.fn()
        e.s.cleanup = typeof r === 'function' ? r : undefined
        e.s.deps = e.deps
        e.s.hasRun = true
      }
      return root.tree
    }
    root.render = (element) => {
      root.element = element
      return root.flush()
    }
    root.settle = async (maxRounds = 60) => {
      for (let i = 0; i < maxRounds; i += 1) {
        await tick()
        if (!root.dirty) {
          await tick()
          if (!root.dirty) return root.tree
        }
        root.flush()
      }
      throw new Error('mini react: render did not settle')
    }
    root.unmount = () => {
      for (const [p, frame] of Array.from(root.frames)) unmountFrame(p, frame)
      root.tree = null
    }
    return root
  }

  return {
    createElement,
    Fragment,
    Component,
    useState,
    useEffect,
    useMemo,
    useCallback,
    useRef,
    __createRoot: createRoot,
    __setFault(fn) {
      faultInjector = fn
    },
  }
}

// ───────────────────────── 渲染树查询与交互 ─────────────────────────

function walk(node, fn) {
  if (node === null || node === undefined || typeof node === 'string') return
  if (Array.isArray(node)) {
    node.forEach((n) => walk(n, fn))
    return
  }
  fn(node)
  node.children.forEach((c) => walk(c, fn))
}
function textOf(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string') return node
  if (Array.isArray(node)) return node.map(textOf).join('')
  return node.children.map(textOf).join('')
}
function findAll(tree, pred) {
  const out = []
  walk(tree, (n) => {
    if (pred(n)) out.push(n)
  })
  return out
}
function hasClass(node, cls) {
  return typeof node.props.className === 'string' && node.props.className.split(/\s+/).includes(cls)
}
function byClass(tree, cls) {
  return findAll(tree, (n) => hasClass(n, cls))
}
function button(tree, label, { exact = false } = {}) {
  const hits = findAll(tree, (n) => n.type === 'button' && (exact ? textOf(n).trim() === label : textOf(n).includes(label)))
  assert.ok(hits.length > 0, `找不到按钮「${label}」\n页面文本：${textOf(tree).slice(0, 600)}`)
  return hits[0]
}
function inputByPlaceholder(tree, placeholder) {
  const hits = findAll(tree, (n) => (n.type === 'input' || n.type === 'textarea') && n.props.placeholder === placeholder)
  assert.ok(hits.length > 0, `找不到输入框「${placeholder}」`)
  return hits[0]
}
function selectByLabel(tree, label) {
  const hits = findAll(tree, (n) => n.type === 'select' && n.props['aria-label'] === label)
  assert.ok(hits.length > 0, `找不到下拉「${label}」`)
  return hits[0]
}
function click(node) {
  assert.ok(!node.props.disabled, `按钮「${textOf(node)}」是禁用状态`)
  node.props.onClick({ preventDefault() {}, stopPropagation() {} })
}
function change(node, value) {
  node.props.onChange({ target: { value, checked: value } })
}

// ───────────────────────── Mock 后端（按第 5 节契约 + 后端严格参数校验） ─────────────────────────

const NOW_ISO = '2026-12-07T12:00:00.000Z'

const MENU_CATEGORIES = [
  { id: 'breakfast', label: '家常早餐', desc: '', count: 9 },
  { id: 'home_dish', label: '家常热菜', desc: '', count: 11 },
  { id: 'soup', label: '热汤炖煮', desc: '', count: 8 },
  { id: 'noodle_rice', label: '面饭主食', desc: '', count: 9 },
  { id: 'night_snack', label: '居家夜宵', desc: '', count: 8 },
  { id: 'drink_fruit', label: '水果茶饮', desc: '', count: 10 },
  { id: 'dessert_snack', label: '居家甜点小食', desc: '', count: 9 },
]

function fridgeItem(id, name, extra) {
  return Object.assign(
    {
      id,
      name,
      aliases: [],
      category: 'protein_dairy',
      shelfCategory: 'egg_dairy',
      price: 8,
      unit: '份',
      defaultStorage: 'fridge',
      canFreeze: false,
      note: '中国南方菜市场参考价，单位：元；模拟家用份量，以包装及实际食品状态为准。',
      marketId: `market_${id}`,
      qty: 1,
      storage: 'fridge',
      buyer: 'owner',
      boughtAt: '2026-12-06T12:00:00.000Z',
      expiresAt: '2026-12-20T12:00:00.000Z',
      ageDays: 1,
      remainingDays: 13,
      freshness: 'fresh',
    },
    extra,
  )
}

function createFixtures() {
  return {
    wallets: { owner: 3000, fish: 0 },
    fridge: [
      fridgeItem('egg', '鸡蛋', { unit: '盒·8个', qty: 2 }),
      fridgeItem('rib', '排骨', { shelfCategory: 'meat', canFreeze: true, storage: 'freezer', buyer: 'fish', ageDays: 3.4, remainingDays: 41.6 }),
      fridgeItem('berry', '草莓', { category: 'fruit', shelfCategory: 'delicate_fruit', ageDays: 5.2, remainingDays: 0, freshness: 'expired' }),
      fridgeItem('noodle', '面条挂面', { category: 'staples', shelfCategory: 'pantry_dry', defaultStorage: 'pantry', storage: 'pantry', ageDays: 40, remainingDays: 140, freshness: 'normal' }),
    ],
    summary: { total: 5, fresh: 3, normal: 1, pantry: 0, expired: 1 },
    ledger: [
      { id: 'l3', at: NOW_ISO, type: 'buy', actor: 'fish', amount: 16, balanceAfter: 34, items: [{ name: '草莓', qty: 1, storage: 'fridge' }] },
      { id: 'l2', at: NOW_ISO, type: 'give_fish', actor: 'owner', amount: 50, balanceAfter: 2950, note: '去买点排骨和草莓吧' },
      { id: 'l1', at: NOW_ISO, type: 'topup_owner', actor: 'owner', amount: 100, balanceAfter: 3100 },
    ],
    marketItems: [
      { id: 'market_17', name: '鸡蛋', aliases: [], category: 'protein_dairy', shelfCategory: 'egg_dairy', price: 8, unit: '盒·8个', defaultStorage: 'fridge', canFreeze: false, note: '中国南方菜市场参考价，单位：元。' },
      { id: 'market_21', name: '排骨', aliases: [], category: 'protein_dairy', shelfCategory: 'meat', price: 22, unit: '份', defaultStorage: 'fridge', canFreeze: true, note: '中国南方菜市场参考价，单位：元。' },
      { id: 'market_6', name: '番茄', aliases: ['西红柿'], category: 'vegetables', shelfCategory: 'root_veg', price: 5, unit: '份·3个', defaultStorage: 'fridge', canFreeze: false, note: '中国南方菜市场参考价，单位：元。' },
      { id: 'market_47', name: '手工水饺', aliases: ['水饺'], category: 'staples', shelfCategory: 'pantry_dry', price: 14, unit: '份', defaultStorage: 'freezer', canFreeze: true, note: '中国南方菜市场参考价，单位：元。' },
    ],
    dishes: [
      {
        requiredIngredients: ['番茄', '鸡蛋'],
        name: '番茄炒蛋',
        category: 'home_dish',
        categoryLabel: '家常热菜',
        prepType: 'cook',
        idealHeat: 'medium',
        scene: '家常正餐',
        temp: '热乎',
        texture: '鸡蛋蓬松吸汁',
        tasteRange: { sour: [1.5, 3.5], sweet: [0, 3.5] },
        aroma: '茄汁酸香',
        notes: '',
        variants: ['北方咸鲜不放糖版', '江浙酸甜浓汁拌饭版'],
        source: 'builtin',
        canCookNormally: false,
        missingIngredients: ['番茄'],
      },
      {
        requiredIngredients: ['鸡蛋'],
        name: '煎蛋吐司',
        category: 'breakfast',
        categoryLabel: '家常早餐',
        prepType: 'cook',
        idealHeat: 'medium',
        scene: '清晨餐桌',
        temp: '温热',
        texture: '',
        tasteRange: {},
        aroma: '',
        notes: '',
        variants: [],
        source: 'builtin',
        canCookNormally: true,
        missingIngredients: [],
      },
      {
        requiredIngredients: ['绿茶'],
        name: '清泡绿茶',
        category: 'drink_fruit',
        categoryLabel: '水果茶饮',
        prepType: 'brew',
        idealHeat: null,
        scene: '午后',
        temp: '温热',
        texture: '',
        tasteRange: { bitter: [1, 2.5] },
        aroma: '',
        notes: '',
        variants: [],
        source: 'builtin',
        canCookNormally: false,
        missingIngredients: ['绿茶'],
      },
    ],
    records: [
      { id: 'r1', at: '2026-12-06T19:20:00+08:00', source: 'self', food: '番茄炒蛋', canonicalFood: '番茄炒蛋', chef: 'together', variation: '中火多放糖', taste: { sweet: 3, sour: 2 }, text: '酸甜刚好', importance: true },
      { id: 'r2', at: '2026-12-05T12:00:00+08:00', source: 'owner', food: '牛肉粉', variation: '换了家店', text: '汤很鲜', importance: false },
    ],
    stats: {
      total: 2,
      bySource: { self: 1, owner: 1 },
      uniqueFoods: 2,
      topFoods: [{ food: '番茄炒蛋', count: 1, lastAt: '2026-12-06T19:20:00+08:00' }],
      averageTaste: { sweet: 3, sour: 2 },
      lastEaten: null,
      daysSinceLastEaten: 0,
      importantCount: 1,
      skippedLines: 0,
    },
    recipes: {
      count: 1,
      corrupt: false,
      dishes: [
        {
          requiredIngredients: ['鲜鲈鱼'],
          name: '外婆的红烧鱼',
          category: 'home_dish',
          categoryLabel: '家常热菜',
          prepType: 'cook',
          idealHeat: 'low',
          scene: '家里晚饭',
          temp: '热乎',
          texture: '软嫩',
          tasteRange: { salty: [2, 3.5], umami: [3, 4] },
          aroma: '酱香',
          notes: '外婆的做法',
          variants: ['少糖版'],
          source: 'custom',
        },
      ],
    },
    plate: {
      food: '番茄炒蛋',
      originalFood: '番茄炒蛋',
      improvised: false,
      usedIngredients: ['番茄', '鸡蛋'],
      missingIngredients: [],
      substitutesUsed: [],
      matchedMenu: true,
      prepType: 'cook',
      chef: 'together',
      chefLabel: '爸爸和鱼鱼一起做',
      mastery: { timesCooked: 3, level: '渐渐顺手' },
      outcome: '惊艳刚好',
      estimatedTaste: { sour: 2.5, sweet: 1.8 },
      temp: '刚出锅趁热最好',
      texture: '鸡蛋蓬松吸汁',
      aroma: '茄汁酸香',
      kitchenMoment: '一个掌勺一个递调料配合得刚好。',
      suggestedVariation: '中火制作',
    },
  }
}

const QUERY_FIELDS = {
  'GET /health': [],
  'GET /state': [],
  'GET /market': ['category', 'keyword'],
  'GET /fridge': [],
  'GET /menu': ['category', 'craving', 'keyword', 'random', 'limit'],
  'GET /records': ['query', 'source', 'chef', 'tasteDim', 'minScore', 'since', 'until', 'onlyImportant', 'limit'],
  'GET /stats': ['topN'],
  'GET /recipes': [],
}
const BODY_FIELDS = {
  'POST /wallet/topup': ['amount', 'note'],
  'POST /wallet/give-fish': ['amount', 'note'],
  'POST /market/buy': ['buyer', 'items'],
  'POST /fridge/clean': ['expiredOnly', 'id', 'name'],
  'POST /cook': ['food', 'chef', 'style', 'heat', 'seasoning', 'extra', 'improvise', 'substitutes'],
  'POST /records/eat': ['food', 'text', 'chef', 'variation', 'scene', 'shop', 'temp', 'texture', 'mood', 'taste', 'importance'],
  'POST /records/share': ['food', 'description', 'variation', 'scene', 'shop', 'temp', 'texture', 'mood', 'taste', 'importance'],
  'POST /recipes': ['action', 'name', 'category', 'prepType', 'idealHeat', 'scene', 'temp', 'texture', 'aroma', 'notes', 'tasteRange', 'variants', 'aliases', 'requiredIngredients'],
  'DELETE /recipes/:name': [],
}
const BOOLEAN_QUERY = new Set(['random', 'onlyImportant'])
const INT_QUERY = new Set(['limit', 'topN'])

function createBackend(overrides = {}) {
  const fx = createFixtures()
  const calls = []
  const ok = (data) => [200, { ok: true, version: 1, data }]
  const fail = (status, code, error, data) => [status, Object.assign({ ok: false, version: 1, code, error }, data ? { data } : {})]

  const routes = {
    'GET /health': () => ok({ plugin: '@local/fish-taste', apiVersion: 1, capabilities: ['market', 'wallet', 'fridge', 'cook', 'improvise', 'records', 'recipes'] }),
    'GET /state': () =>
      ok({
        wallets: fx.wallets,
        fridge: fx.fridge,
        fridgeSummary: fx.summary,
        masteryTop: [{ food: '番茄炒蛋', timesCooked: 3, lastCookedAt: NOW_ISO, lastChef: 'together' }],
        recentRecords: fx.records,
        recentLedger: fx.ledger,
        categories: MENU_CATEGORIES,
      }),
    'GET /market': ({ query }) =>
      ok({
        categories: ['vegetables', 'protein_dairy', 'fruit', 'staples'],
        items: fx.marketItems.filter((i) => (!query.category || query.category === 'all' || i.category === query.category) && (!query.keyword || [i.name, ...i.aliases].join(' ').includes(query.keyword))),
        wallets: fx.wallets,
      }),
    'POST /wallet/topup': ({ body }) => {
      fx.wallets = { owner: fx.wallets.owner + body.amount, fish: fx.wallets.fish }
      return ok({ wallets: fx.wallets, ledgerEntry: { id: 'x', at: NOW_ISO, type: 'topup_owner', actor: 'owner', amount: body.amount, balanceAfter: fx.wallets.owner } })
    },
    'POST /wallet/give-fish': ({ body }) => {
      if (body.amount > fx.wallets.owner) return fail(400, 'INSUFFICIENT_FUNDS', '买菜额度不足，请爸爸充值或给鱼鱼划转额度', { balance: fx.wallets.owner, totalCost: body.amount, shortfall: body.amount - fx.wallets.owner })
      fx.wallets = { owner: fx.wallets.owner - body.amount, fish: fx.wallets.fish + body.amount }
      return ok({ wallets: fx.wallets, ledgerEntry: { id: 'y', at: NOW_ISO, type: 'give_fish', actor: 'owner', amount: body.amount, balanceAfter: fx.wallets.owner } })
    },
    'POST /market/buy': ({ body }) => {
      const totalCost = body.items.reduce((s, it) => s + fx.marketItems.find((m) => m.name === it.name).price * (it.qty || 1), 0)
      const balance = fx.wallets[body.buyer]
      if (balance < totalCost) return fail(400, 'INSUFFICIENT_FUNDS', '买菜额度不足，请爸爸充值或给鱼鱼划转额度', { balance, totalCost, shortfall: totalCost - balance })
      fx.wallets = Object.assign({}, fx.wallets, { [body.buyer]: balance - totalCost })
      return ok({ wallets: fx.wallets, bought: [], totalCost, fridgeCount: 7 })
    },
    'GET /fridge': () => ok({ items: fx.fridge, summary: fx.summary }),
    'POST /fridge/clean': () => ok({ removedCount: 1, items: fx.fridge, summary: fx.summary }),
    'GET /menu': () => ok({ totalMenuCount: 65, categories: MENU_CATEGORIES, totalMatched: fx.dishes.length, returned: fx.dishes.length, dishes: fx.dishes }),
    'POST /cook': () => ok({ plate: fx.plate, hint: '菜已经端上餐桌（尚未写入味觉记忆）。' }),
    'GET /records': () => ok({ totalMatched: fx.records.length, returned: fx.records.length, entries: fx.records, skippedLines: 0 }),
    'POST /records/eat': ({ body }) => ok({ entry: { id: 'r9', at: NOW_ISO, source: 'self', food: body.food, importance: false }, totalCount: 3, truncated: false, truncatedFields: [], deduplicated: false }),
    'POST /records/share': ({ body }) => ok({ entry: { id: 'r10', at: NOW_ISO, source: 'owner', food: body.food, importance: false }, totalCount: 3, truncated: false, truncatedFields: [], deduplicated: false }),
    'GET /stats': () => ok(fx.stats),
    'GET /recipes': () => ok(fx.recipes),
    'POST /recipes': ({ body }) => ok({ action: 'add', saved: body, replacedBuiltin: false, totalCustomCount: 2 }),
    'DELETE /recipes/:name': ({ params }) => ok({ action: 'remove', removed: true, restoredBuiltin: false, totalCustomCount: 0, echoed: params.name }),
  }

  async function fetchImpl(url, init = {}) {
    const u = new URL(url, 'http://127.0.0.1:5140')
    const method = String(init.method || 'GET').toUpperCase()
    assert.ok(u.pathname.startsWith(PREFIX), `请求必须落在 ${PREFIX}：${url}`)
    const route = u.pathname.slice(PREFIX.length)
    let key = `${method} ${route}`
    const params = {}
    if (method === 'DELETE' && route.startsWith('/recipes/')) {
      key = 'DELETE /recipes/:name'
      params.name = decodeURIComponent(route.slice('/recipes/'.length))
    }
    const query = {}
    for (const [k, v] of u.searchParams) query[k] = v
    const body = init.body === undefined ? undefined : JSON.parse(init.body)
    const call = { method, route, key, query, body, init, url, params }
    calls.push(call)

    const respond = (status, payload) => ({
      ok: status >= 200 && status < 300,
      status,
      text: async () => (typeof payload === 'string' ? payload : JSON.stringify(payload)),
    })

    // 契约校验：与 lib/http-api.js 一样拒绝未知参数
    if (QUERY_FIELDS[key]) {
      for (const k of Object.keys(query)) {
        if (!QUERY_FIELDS[key].includes(k)) return respond(...fail(400, 'INVALID_INPUT', `未知或重复查询参数：${k}`))
        if (BOOLEAN_QUERY.has(k) && !['true', 'false'].includes(query[k])) return respond(...fail(400, 'INVALID_INPUT', `${k} 必须是 true 或 false`))
        if (INT_QUERY.has(k) && !(Number.isInteger(Number(query[k])) && Number(query[k]) >= 1)) return respond(...fail(400, 'INVALID_INPUT', `${k} 必须是正整数`))
      }
      assert.equal(body, undefined, `${key} 不应带请求体`)
    }
    if (BODY_FIELDS[key]) {
      const b = body === undefined ? {} : body
      for (const k of Object.keys(b)) {
        if (!BODY_FIELDS[key].includes(k)) return respond(...fail(400, 'INVALID_INPUT', `未知参数：${k}`))
        if (b[k] === null) return respond(...fail(400, 'INVALID_INPUT', `${k} 类型不正确`))
      }
      if (body !== undefined) assert.equal(init.headers['Content-Type'], 'application/json')
    }

    const handler = overrides[key] || routes[key]
    if (!handler) return respond(...fail(404, 'NOT_FOUND', '接口或请求方法不存在'))
    const result = await handler({ query, body, params, fx, ok, fail, call })
    return respond(...result)
  }

  return { fetch: fetchImpl, calls, fx, ok, fail, last: (key) => calls.filter((c) => c.key === key).pop() }
}

// ───────────────────────── 在假 window 中加载 client.js ─────────────────────────

function createMockDocument() {
  const byId = new Map()
  const head = {
    children: [],
    appendChild(el) {
      this.children.push(el)
      if (el.id) byId.set(el.id, el)
      return el
    },
  }
  return { head, getElementById: (id) => byId.get(id) || null, createElement: (tag) => ({ tagName: String(tag).toUpperCase(), id: '', textContent: '' }) }
}

function loadClient({ backend = createBackend(), fetchImpl, win: presetWin = {}, withLoader = true } = {}) {
  const React = createMiniReact()
  const logs = { error: [], warn: [] }
  const fakeConsole = {
    log() {},
    info() {},
    debug() {},
    error: (...args) => logs.error.push(args),
    warn: (...args) => logs.warn.push(args),
  }
  const win = Object.assign(
    {
      fetch: fetchImpl || backend.fetch,
      document: createMockDocument(),
      location: { origin: 'http://127.0.0.1:5140' },
      navigator: {},
    },
    presetWin,
  )
  const loaded = []
  if (withLoader) win.__ModuleLoader__ = { load: (def) => loaded.push(def) }
  new Function('window', 'console', CLIENT_SRC)(win, fakeConsole)
  if (!withLoader) return { win, logs, loaded }

  assert.equal(loaded.length, 1, 'client.js 应调用一次 window.__ModuleLoader__.load')
  const def = loaded[0]
  const required = []
  const plugin = def.factory((name) => {
    required.push(name)
    if (name === 'react') return React
    throw new Error(`client.js 只能 require('react')，却请求了：${name}`)
  })

  const registrations = []
  const injected = []
  const ctx = {
    slots: {
      inject(name, fn) {
        const disposer = fn()
        injected.push({ name, disposer })
        return disposer
      },
      register(meta, Comp) {
        const rec = { meta, Comp, disposed: false }
        registrations.push(rec)
        return () => {
          rec.disposed = true
        }
      },
    },
  }
  plugin.apply(ctx)
  const main = registrations.find((r) => r.meta.name === 'main')
  const sidebar = registrations.find((r) => r.meta.name === 'sidebar.panellist')

  async function mount(props = {}) {
    const root = React.__createRoot()
    root.render(React.createElement(main.Comp, props))
    await root.settle()
    return root
  }

  return { React, win, logs, def, plugin, required, registrations, injected, main, sidebar, backend, mount, hub: win.__FISH_HOME_HUB__ }
}

async function openTab(root, title) {
  click(button(root.tree, title, { exact: false }))
  root.flush()
  await root.settle()
  return root.tree
}

function assertNoBoundary(tree, where) {
  const fallback = byClass(tree, 'ft-boundary')
  assert.equal(fallback.length, 0, `${where} 不应触发 ErrorBoundary：${fallback.map(textOf).join(' | ')}`)
}

function assertFtClassNames(tree) {
  walk(tree, (n) => {
    if (typeof n.props.className === 'string' && n.props.className.trim()) {
      for (const token of n.props.className.trim().split(/\s+/)) {
        assert.ok(token.startsWith('ft-'), `className "${token}" 必须以 ft- 开头`)
      }
    }
  })
}

// ═════════════════════════ 1. 静态契约 ═════════════════════════

test('静态契约：client.js 无 JSX / 无 import 导出 / 只 require react / 无 Node 内置 / 单文件自包含', () => {
  assert.ok(CLIENT_SRC.includes('window.__ModuleLoader__.load'), '必须通过 window.__ModuleLoader__.load 注册')
  assert.match(CLIENT_SRC, /id:\s*'@local\/fish-taste'/)
  assert.ok(CLIENT_SRC.includes('getDerivedStateFromError') && CLIENT_SRC.includes('componentDidCatch'))
  const code = stripComments(CLIENT_SRC)
  assert.doesNotMatch(code, /^\s*import\s/m, '不允许 import 语句')
  assert.doesNotMatch(code, /\bimport\s*\(/, '不允许动态 import()')
  assert.doesNotMatch(code, /^\s*export\s/m, '不允许 export 语句')
  assert.doesNotMatch(code, /node:[a-z]/, '不允许 Node 内置模块')
  assert.doesNotMatch(code, /require\(\s*['"]\.{1,2}\//, '不允许相对路径 require')
  const requires = [...code.matchAll(/\brequire\(\s*['"]([^'"]+)['"]\s*\)/g)].map((m) => m[1])
  assert.deepEqual([...new Set(requires)], ['react'], '只允许 require("react")')
  // JSX：标签式写法 <div ...> / <Comp /> / </div> / 片段 <>
  assert.doesNotMatch(code, /(^|[=(,:?]|return)\s*<\s*[A-Za-z][\w.]*(\s[^<>]*)?\/?>/m, '不允许 JSX 标签')
  assert.doesNotMatch(code, /<\/[A-Za-z][\w.]*>/, '不允许 JSX 闭合标签')
  assert.doesNotMatch(code, /(^|[=(,]|return)\s*<>/m, '不允许 JSX 片段')
  assert.doesNotMatch(code, /from\s+['"]react['"]/, '不允许 import React from "react"')
})

test('静态契约：lib/client-api.js 纯 ESM、无 Node 内置、不硬编码 window', () => {
  const code = stripComments(CLIENT_API_SRC)
  assert.doesNotMatch(code, /node:[a-z]/)
  assert.doesNotMatch(code, /\brequire\(/)
  assert.doesNotMatch(code, /^\s*import\s/m, 'SDK 不应再依赖其他模块')
  assert.doesNotMatch(code, /\bwindow\b/, 'SDK 不应硬编码 window，统一用 globalThis / 注入参数')
  assert.match(code, /export function createFishTasteApi\(/)
  assert.match(code, /export class FishTasteApiError extends Error/)
})

test('静态契约：client.js 内联 SDK 覆盖第 5 节全部 15 组路径', () => {
  for (const p of ['/health', '/state', '/market', '/wallet/topup', '/wallet/give-fish', '/market/buy', '/fridge', '/fridge/clean', '/menu', '/cook', '/records', '/records/eat', '/records/share', '/stats', '/recipes']) {
    assert.ok(CLIENT_SRC.includes(`'${p}'`), `client.js 缺少路径 ${p}`)
    assert.ok(CLIENT_API_SRC.includes(`'${p}'`), `client-api.js 缺少路径 ${p}`)
  }
  assert.ok(CLIENT_SRC.includes("`/recipes/${encodeURIComponent("))
  assert.ok(CLIENT_API_SRC.includes("`/recipes/${encodeURIComponent("))
  for (const code of ['INSUFFICIENT_FUNDS', 'MISSING_INGREDIENTS', 'EXPIRED_INGREDIENTS']) {
    assert.ok(CLIENT_SRC.includes(code) && CLIENT_API_SRC.includes(code), `缺少错误码 ${code}`)
  }
})

// ═════════════════════════ 2. ModuleLoader / slots ═════════════════════════

test('ModuleLoader：factory 只 require react，返回 { name, inject: [slots], apply }', () => {
  const c = loadClient()
  assert.equal(c.def.id, '@local/fish-taste')
  assert.equal(typeof c.def.factory, 'function')
  assert.deepEqual(c.required, ['react'])
  assert.equal(c.plugin.name, 'fish-taste')
  assert.deepEqual(c.plugin.inject, ['slots'])
  assert.equal(typeof c.plugin.apply, 'function')
})

test('slots：注册 sidebar.panellist（order 26 / 鱼鱼厨房）与 main（key fish-taste），disposer 可卸载', () => {
  const c = loadClient()
  assert.deepEqual(c.injected.map((i) => i.name), ['sidebar.panellist', 'main'])
  const sb = c.sidebar.meta
  assert.equal(sb.id, 'fish-taste')
  assert.equal(sb.order, 26)
  assert.equal(typeof sb.label, 'function')
  assert.equal(sb.label(), '鱼鱼厨房')
  assert.equal(c.main.meta.key, 'fish-taste')
  for (const i of c.injected) assert.equal(typeof i.disposer, 'function', `${i.name} 的 inject 回调必须返回 disposer`)
  c.injected.forEach((i) => i.disposer())
  assert.ok(c.registrations.every((r) => r.disposed), '调用 disposer 后两个注册都应被卸载')
  // 侧边栏图标是纯 SVG
  const root = c.React.__createRoot()
  const tree = root.render(c.React.createElement(c.sidebar.Comp))
  assert.equal(tree.type, 'svg')
})

test('slots：宿主 slots 缺失或 register 抛错时 apply 不抛异常（不拖垮 DSH 启动）', () => {
  const c = loadClient()
  assert.doesNotThrow(() => c.plugin.apply({}))
  assert.doesNotThrow(() => c.plugin.apply({ slots: { inject() { throw new Error('boom') }, register() {} } }))
  let disposer
  assert.doesNotThrow(() =>
    c.plugin.apply({
      slots: {
        inject(_name, fn) {
          disposer = fn()
        },
        register() {
          throw new Error('register boom')
        },
      },
    }),
  )
  assert.equal(typeof disposer, 'function', 'register 失败时也返回空 disposer')
  assert.ok(c.logs.error.length >= 3, '失败应记录 console.error')
})

test('bootstrap：没有 window.__ModuleLoader__ 时只记日志不抛错', () => {
  const r = loadClient({ withLoader: false })
  assert.equal(r.loaded.length, 0)
  assert.ok(r.logs.error.some((a) => String(a[0]).includes('__ModuleLoader__')))
})

// ═════════════════════════ 3. 页签总线（client.js 内联版） ═════════════════════════

test('Hub：client.js 在 window 上建立幂等 v1 单例，复用已有总线且不覆盖已注册页签', () => {
  const pre = createFishHomeHub()
  pre.registerTab({ id: 'wardrobe', title: '鱼鱼衣柜', render: () => null })
  const c = loadClient({ win: { [FISH_HOME_HUB_KEY]: pre } })
  assert.equal(c.win[FISH_HOME_HUB_KEY], pre, '已有 v1 总线必须原样复用')
  assert.deepEqual(pre.listTabs().map((t) => t.id), ['wardrobe'])

  const fresh = loadClient({ win: { [FISH_HOME_HUB_KEY]: { version: 0, junk: true } } })
  assert.ok(isFishHomeHub(fresh.win[FISH_HOME_HUB_KEY]), '无效的旧值会被替换成 v1 总线')
  assert.equal(fresh.win[FISH_HOME_HUB_KEY].apiBase, DEFAULT_API_BASE)
  assert.equal(fresh.win[FISH_HOME_HUB_KEY].version, 1)
})

test('Hub：先于鱼鱼厨房加载的插件可以通过 __FISH_HOME_HUB_PENDING__ 排队注册', () => {
  const pending = [{ id: 'schedule', title: '日常日程', order: 120, render: () => null }]
  const c = loadClient({ win: { [FISH_HOME_HUB_PENDING_KEY]: pending } })
  assert.deepEqual(c.hub.listTabs().map((t) => t.id), ['schedule'])
  c.win[FISH_HOME_HUB_PENDING_KEY].push({ id: 'room', title: '房间布置', order: 110, render: () => null })
  assert.deepEqual(c.hub.listTabs().map((t) => t.id), ['room', 'schedule'], '之后 push 即注册，并按 order 排序')
})

// ═════════════════════════ 4. 主页面渲染（Mock React + Mock fetch） ═════════════════════════

test('主页面：读取 /state，顶部显示双钱包与冰箱红绿灯，样式只注入一次且全部 ft- 前缀', async () => {
  const c = loadClient()
  const root = await c.mount()
  const t = textOf(root.tree)
  assert.ok(t.includes('鱼鱼厨房'))
  assert.ok(t.includes('爸爸买菜额度') && t.includes('¥3,000.00'))
  assert.ok(t.includes('鱼鱼买菜钱') && t.includes('¥0.00'))
  assert.ok(t.includes('新鲜 3') && t.includes('已过期 1'))
  const stateCall = c.backend.last('GET /state')
  assert.ok(stateCall, '应请求 GET /state')
  assert.equal(stateCall.url, `${PREFIX}/state`)
  assert.equal(stateCall.init.credentials, 'same-origin')
  assert.equal(stateCall.init.headers.Accept, 'application/json')
  // 样式
  const styles = c.win.document.head.children
  assert.equal(styles.length, 1)
  assert.equal(styles[0].id, 'ft-style-v1')
  const selectors = [...styles[0].textContent.matchAll(/\.(-?[_a-zA-Z][\w-]*)/g)].map((m) => m[1])
  assert.ok(selectors.length > 50)
  for (const s of selectors) assert.ok(s.startsWith('ft-'), `CSS 类 .${s} 必须以 ft- 开头`)
  root.flush()
  await root.settle()
  assert.equal(c.win.document.head.children.length, 1, '重复渲染不重复注入样式')
  assertFtClassNames(root.tree)
  assertNoBoundary(root.tree, '首屏')
  root.unmount()
})

test('主页面：5 个内置页签都能渲染，并请求各自契约路径', async () => {
  const c = loadClient()
  const root = await c.mount()
  assert.ok(c.backend.last('GET /market'), '默认页签是小菜市场')
  const expectations = [
    ['家里冰箱', ['GET /fridge'], '冷藏区'],
    ['点菜与做菜台', ['GET /menu'], '番茄炒蛋'],
    ['味觉日记', ['GET /records', 'GET /stats'], '牛肉粉'],
    ['私房菜与扩展', ['GET /recipes', 'GET /health'], '外婆的红烧鱼'],
    ['额度与小菜市场', ['GET /market'], '南方菜市场参考价'],
  ]
  for (const [title, keys, expectText] of expectations) {
    const before = c.backend.calls.length
    const tree = await openTab(root, title)
    assertNoBoundary(tree, title)
    assertFtClassNames(tree)
    const newKeys = c.backend.calls.slice(before).map((x) => x.key)
    for (const k of keys) assert.ok(newKeys.includes(k), `${title} 应请求 ${k}，实际：${newKeys.join(', ')}`)
    assert.ok(textOf(tree).includes(expectText), `${title} 应显示「${expectText}」`)
  }
  const menuCall = c.backend.last('GET /menu')
  assert.deepEqual(menuCall.query, { limit: '24' }, '默认按时段推荐，不带多余参数')
  const recordsCall = c.backend.last('GET /records')
  assert.deepEqual(recordsCall.query, { source: 'all', chef: 'all', limit: '20' })
  assert.deepEqual(c.backend.last('GET /stats').query, { topN: '8' })
  root.unmount()
})

test('API 失败：/state 500 时如实显示状态码、错误码与重试，不显示任何假余额', async () => {
  let fail = true
  const backend = createBackend({
    'GET /state': ({ ok, fail: f, fx }) =>
      fail ? f(500, 'INTERNAL_ERROR', '服务暂时无法读写，请稍后再试') : ok({ wallets: fx.wallets, fridge: [], fridgeSummary: fx.summary, masteryTop: [], recentRecords: [], recentLedger: [], categories: MENU_CATEGORIES }),
  })
  const c = loadClient({ backend })
  const root = await c.mount()
  let t = textOf(root.tree)
  assert.ok(t.includes('读取家里状态（钱包 / 冰箱）失败'))
  assert.ok(t.includes('HTTP 500'), '必须展示 HTTP 状态码')
  assert.ok(t.includes('INTERNAL_ERROR'), '必须展示错误码')
  assert.ok(t.includes('服务暂时无法读写'), '必须展示后端错误信息')
  assert.ok(!t.includes('¥3,000.00'), '失败时绝不显示默认/假余额')
  const statCards = byClass(root.tree, 'ft-stat-value').map(textOf)
  assert.deepEqual(statCards.slice(0, 2), ['—', '—'])
  const banner = byClass(root.tree, 'ft-alert-error')[0]
  const stateCalls = () => c.backend.calls.filter((x) => x.key === 'GET /state').length
  const n = stateCalls()
  fail = false
  click(button(banner, '重试'))
  root.flush()
  await root.settle()
  assert.equal(stateCalls(), n + 1, '点击重试会重新请求 /state')
  t = textOf(root.tree)
  assert.ok(t.includes('¥3,000.00'), '重试成功后显示真实余额')
  assert.ok(!t.includes('INTERNAL_ERROR'))
  root.unmount()
})

test('API 失败：网络断开时显示 NETWORK_ERROR 与「未收到响应」，并提供重试', async () => {
  const c = loadClient({
    fetchImpl: async () => {
      throw new TypeError('Failed to fetch')
    },
  })
  const root = await c.mount()
  const t = textOf(root.tree)
  assert.ok(t.includes('NETWORK_ERROR'))
  assert.ok(t.includes('HTTP —（未收到响应）'))
  assert.ok(t.includes('Failed to fetch'))
  assert.ok(findAll(root.tree, (n) => n.type === 'button' && textOf(n) === '重试').length >= 2, '状态条和菜市场都应有重试按钮')
  assertNoBoundary(root.tree, '网络失败')
  root.unmount()
})

test('容错：后端返回空值/怪数据时各页签都不白屏（只容错，不补假数据）', async () => {
  const weird = createBackend({
    'GET /state': ({ ok }) => ok({ wallets: 'oops', fridge: [null, 5, { name: 1 }, { id: 'z' }], fridgeSummary: null, masteryTop: 'x', recentRecords: [null], recentLedger: [{}, null, 'x'], categories: 3 }),
    'GET /market': ({ ok }) => ok({ categories: [null, 7], items: [null, {}, { name: '神秘菜' }], wallets: null }),
    'GET /fridge': ({ ok }) => ok({ items: [{ name: '怪东西', freshness: 'weird', qty: 'a' }, null], summary: 'nope' }),
    'GET /menu': ({ ok }) => ok({ dishes: [null, {}, { name: '怪菜', requiredIngredients: 'nope', variants: 'x', missingIngredients: [1, null] }], categories: [null] }),
    'GET /records': ({ ok }) => ok({ entries: [null, { food: '' }, { food: '某样东西', taste: 'x' }] }),
    'GET /stats': ({ ok }) => ok(null),
    'GET /recipes': ({ ok }) => ok({ dishes: 'x' }),
    'GET /health': ({ ok }) => ok(null),
  })
  const c = loadClient({ backend: weird })
  const root = await c.mount()
  assertNoBoundary(root.tree, '怪数据首屏')
  assert.ok(textOf(root.tree).includes('神秘菜'))
  assert.ok(!textOf(root.tree).includes('¥3,000.00'), '钱包字段无效时不能编造余额')
  for (const title of ['家里冰箱', '点菜与做菜台', '味觉日记', '私房菜与扩展']) {
    const tree = await openTab(root, title)
    assertNoBoundary(tree, `怪数据 ${title}`)
  }
  root.unmount()
})

// ═════════════════════════ 5. Tab 1：额度与小菜市场 ═════════════════════════

test('小菜市场：加额度 / 给鱼鱼买菜钱 走正确接口与字段', async () => {
  const c = loadClient()
  const root = await c.mount()
  click(button(root.tree, '+500'))
  click(button(root.tree, '+100'))
  root.flush()
  change(inputByPlaceholder(root.tree, '备注（可选）'), '月初加额度')
  root.flush()
  click(button(root.tree, '爸爸加额度'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /wallet/topup').body, { amount: 600, note: '月初加额度' })
  assert.ok(textOf(root.tree).includes('¥3,600.00'), '成功后刷新 /state')

  change(inputByPlaceholder(root.tree, '给多少（元）'), '200')
  change(inputByPlaceholder(root.tree, '去买点排骨和草莓吧'), '去买点排骨和草莓吧')
  root.flush()
  click(button(root.tree, '给鱼鱼买菜钱'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /wallet/give-fish').body, { amount: 200, note: '去买点排骨和草莓吧' })
  assert.ok(textOf(root.tree).includes('¥200.00'))
  root.unmount()
})

test('小菜市场：本地金额校验不发请求', async () => {
  const c = loadClient()
  const root = await c.mount()
  const n = c.backend.calls.length
  click(button(root.tree, '爸爸加额度'))
  root.flush()
  assert.ok(textOf(root.tree).includes('先填一个金额'))
  assert.equal(c.backend.calls.length, n)
  root.unmount()
})

test('小菜市场：篮子结算——余额不足时引导找爸爸，换爸爸去买后按契约 POST /market/buy', async () => {
  const c = loadClient()
  const root = await c.mount()
  // 排骨：切到「放冷冻」后加入 2 份
  const ribCard = byClass(root.tree, 'ft-item').find((n) => textOf(n).includes('排骨'))
  click(button(ribCard, '放冷冻'))
  root.flush()
  const ribCard2 = byClass(root.tree, 'ft-item').find((n) => textOf(n).includes('排骨'))
  click(button(ribCard2, '+'))
  root.flush()
  click(button(byClass(root.tree, 'ft-item').find((n) => textOf(n).includes('排骨')), '加入篮子'))
  // 鸡蛋：默认冷藏 1 份
  click(button(byClass(root.tree, 'ft-item').find((n) => textOf(n).includes('鸡蛋')), '加入篮子'))
  root.flush()
  let t = textOf(root.tree)
  assert.ok(t.includes('¥52.00'), '合计 22×2 + 8 = 52')
  assert.ok(t.includes('余额不够，还差 ¥52.00'), '鱼鱼 0 元时显示差额')
  assert.ok(button(root.tree, '买下放进冰箱').props.disabled, '余额不足时不能下单')
  // 找爸爸要买菜钱 → 预填划转金额
  click(button(root.tree, '找爸爸要买菜钱'))
  root.flush()
  await root.settle()
  assert.equal(inputByPlaceholder(root.tree, '给多少（元）').props.value, '52')
  // 换成爸爸去买
  click(button(root.tree, '爸爸去买'))
  root.flush()
  click(button(root.tree, '买下放进冰箱'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /market/buy').body, {
    buyer: 'owner',
    items: [
      { name: '排骨', qty: 2, storage: 'freezer' },
      { name: '鸡蛋', qty: 1 },
    ],
  })
  t = textOf(root.tree)
  assert.ok(t.includes('篮子空空的'), '买完清空篮子')
  assert.ok(t.includes('¥2,948.00'), '刷新后爸爸额度扣款')
  root.unmount()
})

test('小菜市场：INSUFFICIENT_FUNDS 显示 400 + 错误码 + 余额/需要/差额，重试会重放同一请求', async () => {
  const backend = createBackend({
    'POST /market/buy': ({ fail }) => fail(400, 'INSUFFICIENT_FUNDS', '买菜额度不足，请爸爸充值或给鱼鱼划转额度', { balance: 10, totalCost: 22, shortfall: 12 }),
  })
  const c = loadClient({ backend })
  const root = await c.mount()
  click(button(root.tree, '爸爸去买'))
  root.flush()
  click(button(byClass(root.tree, 'ft-item').find((n) => textOf(n).includes('排骨')), '加入篮子'))
  root.flush()
  click(button(root.tree, '买下放进冰箱'))
  await root.settle()
  const t = textOf(root.tree)
  assert.ok(t.includes('HTTP 400') && t.includes('INSUFFICIENT_FUNDS'))
  assert.ok(t.includes('当前余额 ¥10.00') && t.includes('需要 ¥22.00') && t.includes('还差 ¥12.00'))
  const buys = () => c.backend.calls.filter((x) => x.key === 'POST /market/buy')
  assert.equal(buys().length, 1)
  click(button(byClass(root.tree, 'ft-alert-error').find((n) => textOf(n).includes('INSUFFICIENT_FUNDS')), '重试'))
  await root.settle()
  assert.equal(buys().length, 2)
  assert.deepEqual(buys()[1].body, buys()[0].body, '重试重放同一请求')
  root.unmount()
})

// ═════════════════════════ 6. Tab 2：家里冰箱 ═════════════════════════

test('家里冰箱：分区过滤、新鲜度徽章、一键清理过期与单项清理参数', async () => {
  const c = loadClient()
  const root = await c.mount()
  let tree = await openTab(root, '家里冰箱')
  let t = textOf(tree)
  for (const s of ['新鲜水灵', '常备可吃', '已过期勿食', '爸爸买的', '鱼鱼买的', '冷冻区', '常温区']) assert.ok(t.includes(s), `应显示 ${s}`)
  // 过期的排在最前
  const firstItem = byClass(tree, 'ft-li')[0]
  assert.ok(textOf(firstItem).includes('草莓'))
  // 分区
  click(button(tree, '冷冻区 1', { exact: true }))
  root.flush()
  t = textOf(root.tree)
  assert.ok(t.includes('排骨') && !t.includes('面条挂面'))
  click(button(root.tree, '全部 4', { exact: true }))
  root.flush()
  // 一键清理过期（二次确认）
  click(button(root.tree, '一键清理全部过期食材'))
  root.flush()
  click(button(root.tree, '确认清理过期食材'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /fridge/clean').body, { expiredOnly: true })
  // 单项清理未过期食材 → expiredOnly:false + id
  const eggRow = byClass(root.tree, 'ft-li').find((n) => textOf(n).includes('鸡蛋'))
  click(button(eggRow, '清理', { exact: true }))
  root.flush()
  click(button(root.tree, '还没坏，确认扔掉？'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /fridge/clean').body, { id: 'egg', expiredOnly: false })
  root.unmount()
})

// ═════════════════════════ 7. Tab 3：点菜与做菜台 ═════════════════════════

test('做菜台：菜单显示齐备/缺料角标，冲泡类禁用火候', async () => {
  const c = loadClient()
  const root = await c.mount()
  const tree = await openTab(root, '点菜与做菜台')
  const t = textOf(tree)
  assert.ok(t.includes('食材齐备可直接做'))
  assert.ok(t.includes('缺：番茄'))
  assert.ok(t.includes('菜单共 65 道'))
  click(byClass(tree, 'ft-item').find((n) => textOf(n).includes('清泡绿茶')))
  root.flush()
  assert.ok(textOf(root.tree).includes('冲泡不需要火候'))
  const heatSeg = findAll(root.tree, (n) => n.props.role === 'radiogroup' && n.props['aria-label'] === '火候')[0]
  assert.ok(heatSeg.children.every((b) => b.props.disabled), '冲泡类火候按钮全部禁用')
  root.unmount()
})

test('做菜台：409 MISSING_INGREDIENTS → 两种方案；凑合做带 improvise/substitutes；成品卡 + 真实体验表单不预填评价', async () => {
  let improvised = false
  const backend = createBackend({
    'POST /cook': ({ body, ok, fail, fx }) => {
      if (!body.improvise) {
        return fail(409, 'MISSING_INGREDIENTS', '缺少主食材，请去菜市场购买或找爸爸要买菜额度：番茄', { missingIngredients: ['番茄'], availableInFridge: ['鸡蛋', '排骨', '面条挂面'], wallets: fx.wallets })
      }
      improvised = true
      return ok({
        plate: Object.assign({}, fx.plate, {
          food: '排骨乱炖（缺番茄凑合）',
          originalFood: '番茄炒蛋',
          improvised: true,
          usedIngredients: ['鸡蛋', '排骨'],
          missingIngredients: ['番茄'],
          substitutesUsed: ['排骨'],
          outcome: '奇怪但能吃',
          chef: 'fish',
          chefLabel: '鱼鱼掌勺',
          suggestedVariation: '缺番茄，改用现有食材充分熟制',
        }),
        hint: '菜已经端上餐桌（尚未写入味觉记忆）。',
      })
    },
  })
  const c = loadClient({ backend })
  const root = await c.mount()
  let tree = await openTab(root, '点菜与做菜台')
  click(byClass(tree, 'ft-item').find((n) => textOf(n).includes('番茄炒蛋')))
  root.flush()
  assert.equal(inputByPlaceholder(root.tree, '比如：番茄炒蛋').props.value, '番茄炒蛋')
  click(button(root.tree, '开火做菜'))
  await root.settle()
  let t = textOf(root.tree)
  assert.deepEqual(c.backend.last('POST /cook').body, { food: '番茄炒蛋', chef: 'fish', heat: 'medium', seasoning: 'normal' })
  assert.ok(t.includes('HTTP 409') && t.includes('MISSING_INGREDIENTS'), '引导面板也要展示状态码与错误码')
  assert.ok(t.includes('方案一：去小菜市场买') && t.includes('方案二：缺料凑合做'))
  assert.ok(t.includes('排骨') && t.includes('面条挂面'), '可选顶替食材来自 availableInFridge')
  // 方案二：勾选凑合做并挑一样顶替
  const guide = byClass(root.tree, 'ft-alert-warn').find((n) => textOf(n).includes('方案二'))
  const box = findAll(guide, (n) => n.type === 'input' && n.props.type === 'checkbox')[0]
  change(box, true)
  root.flush()
  const guide2 = byClass(root.tree, 'ft-alert-warn').find((n) => textOf(n).includes('方案二'))
  click(button(guide2, '排骨'))
  root.flush()
  click(button(root.tree, '硬着头皮凑合做！'))
  await root.settle()
  assert.ok(improvised)
  assert.deepEqual(c.backend.last('POST /cook').body, { food: '番茄炒蛋', chef: 'fish', heat: 'medium', seasoning: 'normal', improvise: true, substitutes: ['排骨'] })
  t = textOf(root.tree)
  assert.ok(t.includes('排骨乱炖（缺番茄凑合）') && t.includes('奇怪但能吃') && t.includes('缺料凑合'))
  assert.ok(t.includes('原本想做：番茄炒蛋'))
  assert.ok(t.includes('实际用掉') && t.includes('鸡蛋、排骨'))
  assert.ok(t.includes('顶替食材'))
  assert.ok(t.includes('帮鱼鱼记下这次真实体验'))
  // 表单预填 food / chef / variation，评价与口味留空
  assert.equal(inputByPlaceholder(root.tree, '比如：中火多放糖、刚出锅微烫').props.value, '缺番茄，改用现有食材充分熟制')
  assert.equal(inputByPlaceholder(root.tree, '尝过之后自己写，可不填').props.value, '')
  const tasteInputs = findAll(root.tree, (n) => n.type === 'input' && n.props.placeholder === '不填')
  assert.equal(tasteInputs.length, 6)
  assert.ok(tasteInputs.every((n) => n.props.value === ''), '六维口味绝不预填')
  click(button(root.tree, '记下来'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /records/eat').body, { food: '排骨乱炖（缺番茄凑合）', chef: 'fish', variation: '缺番茄，改用现有食材充分熟制' })
  assert.ok(textOf(root.tree).includes('已经记进味觉日记'))
  root.unmount()
})

test('做菜台：方案一跳到小菜市场并带上缺料清单，可一键加入篮子', async () => {
  const backend = createBackend({
    'POST /cook': ({ fail }) => fail(409, 'MISSING_INGREDIENTS', '缺少主食材：番茄', { missingIngredients: ['番茄'], availableInFridge: ['鸡蛋'] }),
  })
  const c = loadClient({ backend })
  const root = await c.mount()
  const tree = await openTab(root, '点菜与做菜台')
  click(byClass(tree, 'ft-item').find((n) => textOf(n).includes('番茄炒蛋')))
  root.flush()
  click(button(root.tree, '开火做菜'))
  await root.settle()
  click(button(root.tree, '去买缺的食材'))
  root.flush()
  await root.settle()
  let t = textOf(root.tree)
  assert.ok(t.includes('做「番茄炒蛋」还缺：'))
  click(button(root.tree, '把缺的食材一键加进篮子'))
  await root.settle()
  assert.deepEqual(c.backend.last('GET /market').query, { keyword: '番茄' })
  t = textOf(root.tree)
  const basket = byClass(root.tree, 'ft-card').find((n) => textOf(n).includes('买菜篮子'))
  assert.ok(textOf(basket).includes('番茄'), '番茄已进篮子')
  // 回到做菜台，草稿还在
  click(button(root.tree, '买好了，回做菜台'))
  root.flush()
  await root.settle()
  assert.equal(inputByPlaceholder(root.tree, '比如：番茄炒蛋').props.value, '番茄炒蛋', '跨页签保留做菜草稿')
  root.unmount()
})

test('做菜台：409 EXPIRED_INGREDIENTS → 引导清理冰箱或买新鲜的', async () => {
  const backend = createBackend({
    'POST /cook': ({ fail }) => fail(409, 'EXPIRED_INGREDIENTS', '主食材已过期，请先清理再购买：鸡蛋', { expiredIngredients: ['鸡蛋'] }),
  })
  const c = loadClient({ backend })
  const root = await c.mount()
  const tree = await openTab(root, '点菜与做菜台')
  click(byClass(tree, 'ft-item').find((n) => textOf(n).includes('煎蛋吐司')))
  root.flush()
  click(button(root.tree, '开火做菜'))
  await root.settle()
  const t = textOf(root.tree)
  assert.ok(t.includes('食材过期了，不能下锅') && t.includes('EXPIRED_INGREDIENTS') && t.includes('HTTP 409'))
  click(button(root.tree, '去冰箱清理过期食材'))
  root.flush()
  await root.settle()
  assert.ok(byClass(root.tree, 'ft-tab-on').some((n) => textOf(n).includes('家里冰箱')))
  root.unmount()
})

// ═════════════════════════ 8. Tab 4：味觉日记 ═════════════════════════

test('味觉日记：时间轴区分来源并完整显示 variation 与 chef；分享表单不带 chef 字段', async () => {
  const c = loadClient()
  const root = await c.mount()
  let tree = await openTab(root, '味觉日记')
  let t = textOf(tree)
  assert.ok(t.includes('鱼鱼自己体验') && t.includes('爸爸分享'))
  assert.ok(t.includes('中火多放糖') && t.includes('换了家店'))
  assert.ok(t.includes('爸爸和鱼鱼一起做'))
  assert.ok(t.includes('常吃 Top 榜') && t.includes('六维平均口味'))
  // 筛选：来源
  change(selectByLabel(tree, '来源'), 'owner')
  root.flush()
  await root.settle()
  assert.equal(c.backend.last('GET /records').query.source, 'owner')
  // 分享表单
  change(inputByPlaceholder(root.tree, '比如：楼下的牛肉粉'), '楼下的牛肉粉')
  change(inputByPlaceholder(root.tree, '爸爸怎么说的，就怎么记'), '汤头很鲜，粉很滑')
  change(inputByPlaceholder(root.tree, '换了家店 / 这次没放糖'), '换了家店')
  root.flush()
  const shareCard = byClass(root.tree, 'ft-card').find((n) => textOf(n).includes('记录爸爸分享的味道'))
  const umami = findAll(shareCard, (n) => n.type === 'input' && n.props['aria-label'] === '鲜（0–5，可不填）')[0]
  change(umami, '4.5')
  root.flush()
  click(button(root.tree, '收下这份味道'))
  await root.settle()
  const body = c.backend.last('POST /records/share').body
  assert.deepEqual(body, { food: '楼下的牛肉粉', description: '汤头很鲜，粉很滑', variation: '换了家店', taste: { umami: 4.5 } })
  assert.ok(!('chef' in body), 'records/share 契约没有 chef 字段')
  root.unmount()
})

// ═════════════════════════ 9. Tab 5：私房菜与扩展中心 ═════════════════════════

test('私房菜：保存带 requiredIngredients / tasteRange，删除对菜名 encodeURIComponent', async () => {
  const c = loadClient()
  const root = await c.mount()
  let tree = await openTab(root, '私房菜与扩展')
  assert.ok(textOf(tree).includes('API 基地址') && textOf(tree).includes(`http://127.0.0.1:5140${PREFIX}`))
  assert.ok(textOf(tree).includes('@local/fish-taste') && textOf(tree).includes('API v1'))
  change(inputByPlaceholder(tree, '比如：外婆的红烧鱼'), '妈妈的可乐鸡翅')
  change(inputByPlaceholder(root.tree, '鸡蛋、番茄'), '鸡翅中、 可乐')
  root.flush()
  const sweetLo = findAll(root.tree, (n) => n.type === 'input' && n.props['aria-label'] === '甜 最低')[0]
  const sweetHi = findAll(root.tree, (n) => n.type === 'input' && n.props['aria-label'] === '甜 最高')[0]
  change(sweetLo, '4')
  change(sweetHi, '2.5')
  root.flush()
  click(button(root.tree, '保存私房菜'))
  await root.settle()
  assert.deepEqual(c.backend.last('POST /recipes').body, {
    name: '妈妈的可乐鸡翅',
    category: 'home_dish',
    prepType: 'cook',
    idealHeat: 'medium',
    requiredIngredients: ['鸡翅中', '可乐'],
    tasteRange: { sweet: [2.5, 4] },
  })
  // 删除
  const row = byClass(root.tree, 'ft-li').find((n) => textOf(n).includes('外婆的红烧鱼'))
  click(button(row, '移除'))
  root.flush()
  click(button(root.tree, '确认移除'))
  await root.settle()
  const del = c.backend.last('DELETE /recipes/:name')
  assert.equal(del.route, `/recipes/${encodeURIComponent('外婆的红烧鱼')}`)
  assert.equal(del.params.name, '外婆的红烧鱼')
  assert.equal(del.body, undefined)
  root.unmount()
})

// ═════════════════════════ 10. ErrorBoundary ═════════════════════════

test('ErrorBoundary：子组件抛错只在卡片内显示友好错误与「重试」，componentDidCatch 记录日志', async () => {
  const c = loadClient()
  const page = await c.mount()
  const Boundary = [...page.components].find((C) => typeof C.getDerivedStateFromError === 'function')
  page.unmount()
  assert.ok(Boundary, '应存在带 getDerivedStateFromError 的 ErrorBoundary 组件')
  const { createElement: h } = c.React
  let shouldThrow = true
  function Bomb() {
    if (shouldThrow) throw new Error('炸了')
    return h('div', { className: 'ft-ok' }, '恢复正常')
  }
  const root = c.React.__createRoot()
  assert.doesNotThrow(() => root.render(h('div', { className: 'ft-shell' }, h('span', null, '外面的内容'), h(Boundary, { label: '测试卡片' }, h(Bomb)))))
  let t = textOf(root.tree)
  assert.ok(t.includes('外面的内容'), '兄弟节点不受影响')
  assert.ok(t.includes('「测试卡片」这块出了点小状况'))
  assert.ok(t.includes('页面渲染异常：炸了'))
  assert.ok(c.logs.error.some((a) => a.some((x) => x instanceof Error && x.message === '炸了')), 'componentDidCatch 记录了错误')
  shouldThrow = false
  click(button(root.tree, '重试'))
  root.flush()
  t = textOf(root.tree)
  assert.ok(t.includes('恢复正常') && !t.includes('出了点小状况'), '重试后重新挂载子树')
  root.unmount()
})

test('ErrorBoundary：主界面内部渲染出错由 SafePage 兜住，不向宿主抛出（不白屏）', async () => {
  const c = loadClient()
  c.React.__setFault((type, props) => type === 'div' && props.className === 'ft-tabs')
  const root = c.React.__createRoot()
  assert.doesNotThrow(() => root.render(c.React.createElement(c.main.Comp, {})))
  await root.settle()
  const t = textOf(root.tree)
  assert.ok(t.includes('「鱼鱼厨房」这块出了点小状况'))
  assert.ok(t.includes('测试注入的渲染故障'))
  c.React.__setFault(null)
  click(button(root.tree, '重试'))
  root.flush()
  await root.settle()
  assert.ok(textOf(root.tree).includes('爸爸买菜额度'), '故障消除后重试即可恢复')
  root.unmount()
})

test('ErrorBoundary：外部扩展页签各自隔离——抛错只影响自己，ctx 提供 { api, React, h, refreshAll }', async () => {
  const c = loadClient()
  let ctxSeen = null
  const unregisterGood = c.hub.registerTab({
    id: 'wardrobe',
    title: '鱼鱼衣柜',
    order: 110,
    badge: () => 3,
    render(ctx) {
      ctxSeen = ctx
      return ctx.h('div', { className: 'ft-ext-wardrobe' }, '今天穿什么呢')
    },
  })
  c.hub.registerTab({
    id: 'broken',
    title: '坏掉的插件',
    order: 90,
    render() {
      throw new Error('扩展插件自己的 bug')
    },
  })
  const root = await c.mount()
  let tabs = findAll(root.tree, (n) => n.props.role === 'tab').map(textOf)
  assert.deepEqual(tabs.slice(5), ['坏掉的插件', '鱼鱼衣柜3'], '外部页签按 order 排在内置页签之后，并显示 badge')
  let tree = await openTab(root, '坏掉的插件')
  let t = textOf(tree)
  assert.ok(t.includes('「坏掉的插件」这块出了点小状况') && t.includes('扩展插件自己的 bug'))
  assert.ok(t.includes('爸爸买菜额度') && t.includes('鱼鱼衣柜'), '顶部状态条与导航仍然正常')
  tree = await openTab(root, '鱼鱼衣柜')
  assert.ok(textOf(tree).includes('今天穿什么呢'))
  assertNoBoundary(tree, '正常的外部页签')
  assert.ok(ctxSeen)
  for (const k of ['api', 'React', 'h', 'refreshAll']) assert.ok(ctxSeen[k], `ctx.${k} 必须提供`)
  assert.equal(ctxSeen.React, c.React)
  // ctx.api 就是内联 SDK：请求带 same-origin 并解析信封
  const health = await ctxSeen.api.health()
  assert.equal(health.plugin, '@local/fish-taste')
  assert.equal(c.backend.last('GET /health').init.credentials, 'same-origin')
  // 注销当前页签 → 自动回到小菜市场
  unregisterGood()
  root.flush()
  await root.settle()
  assert.ok(byClass(root.tree, 'ft-tab-on').some((n) => textOf(n).includes('额度与小菜市场')))
  tabs = findAll(root.tree, (n) => n.props.role === 'tab').map(textOf)
  assert.ok(!tabs.includes('鱼鱼衣柜3'))
  root.unmount()
})

// ═════════════════════════ 11. lib/client-api.js ═════════════════════════

function recordingFetch(handler) {
  const calls = []
  const f = async (url, init) => {
    calls.push({ url, init })
    const [status, payload] = handler ? handler(url, init) : [200, { ok: true, version: 1, data: { echo: url } }]
    return { ok: status >= 200 && status < 300, status, text: async () => (typeof payload === 'string' ? payload : JSON.stringify(payload)) }
  }
  f.calls = calls
  return f
}

test('client-api：15 组接口的方法、路径与参数逐字对齐第 5 节', async () => {
  const fetchImpl = recordingFetch()
  const api = createFishTasteApi({ fetchImpl })
  const cases = [
    [() => api.health(), 'GET', '/health', undefined],
    [() => api.state(), 'GET', '/state', undefined],
    [() => api.market({ category: 'fruit', keyword: '草莓' }), 'GET', `/market?category=fruit&keyword=${encodeURIComponent('草莓')}`, undefined],
    [() => api.topup({ amount: 100, note: '加额度' }), 'POST', '/wallet/topup', { amount: 100, note: '加额度' }],
    [() => api.giveFish({ amount: 50 }), 'POST', '/wallet/give-fish', { amount: 50 }],
    [() => api.buy({ buyer: 'fish', items: [{ name: '排骨', qty: 1, storage: 'freezer' }] }), 'POST', '/market/buy', { buyer: 'fish', items: [{ name: '排骨', qty: 1, storage: 'freezer' }] }],
    [() => api.fridge(), 'GET', '/fridge', undefined],
    [() => api.cleanFridge({ expiredOnly: true }), 'POST', '/fridge/clean', { expiredOnly: true }],
    [() => api.menu({ category: 'soup', craving: 'bitter', keyword: '', random: true, limit: 8 }), 'GET', '/menu?category=soup&craving=bitter&random=true&limit=8', undefined],
    [() => api.cook({ food: '番茄炒蛋', chef: 'together', improvise: true, substitutes: ['鸡蛋'] }), 'POST', '/cook', { food: '番茄炒蛋', chef: 'together', improvise: true, substitutes: ['鸡蛋'] }],
    [() => api.records({ query: '番茄', source: 'self', chef: 'all', tasteDim: 'sweet', minScore: 3, since: '2026-12-01', until: undefined, onlyImportant: false, limit: 10 }), 'GET', `/records?query=${encodeURIComponent('番茄')}&source=self&chef=all&tasteDim=sweet&minScore=3&since=2026-12-01&onlyImportant=false&limit=10`, undefined],
    [() => api.eat({ food: '番茄炒蛋', chef: 'fish' }), 'POST', '/records/eat', { food: '番茄炒蛋', chef: 'fish' }],
    [() => api.share({ food: '牛肉粉', description: '鲜' }), 'POST', '/records/share', { food: '牛肉粉', description: '鲜' }],
    [() => api.stats({ topN: 5 }), 'GET', '/stats?topN=5', undefined],
    [() => api.recipes(), 'GET', '/recipes', undefined],
    [() => api.saveRecipe({ name: '私房菜', requiredIngredients: ['鸡蛋'] }), 'POST', '/recipes', { name: '私房菜', requiredIngredients: ['鸡蛋'] }],
    [() => api.deleteRecipe('外婆的 红烧鱼/特制'), 'DELETE', `/recipes/${encodeURIComponent('外婆的 红烧鱼/特制')}`, undefined],
  ]
  for (const [invoke, method, pathWithQuery, body] of cases) {
    await invoke()
    const call = fetchImpl.calls.pop()
    assert.equal(call.url, `${PREFIX}${pathWithQuery}`)
    assert.equal(call.init.method, method)
    assert.equal(call.init.credentials, 'same-origin')
    assert.equal(call.init.headers.Accept, 'application/json')
    if (body === undefined) {
      assert.equal(call.init.body, undefined)
      assert.equal(call.init.headers['Content-Type'], undefined)
    } else {
      assert.deepEqual(JSON.parse(call.init.body), body)
      assert.equal(call.init.headers['Content-Type'], 'application/json')
    }
  }
})

test('client-api：独立 APP 模式可自定义 baseUrl 与鉴权 headers（对象或函数）', async () => {
  const fetchImpl = recordingFetch()
  let token = 't1'
  const api = createFishTasteApi({ baseUrl: 'http://127.0.0.1:5140/fish-taste/api/v1/', fetchImpl, headers: () => ({ Authorization: `Bearer ${token}` }) })
  assert.equal(api.baseUrl, 'http://127.0.0.1:5140/fish-taste/api/v1')
  await api.state()
  token = 't2'
  await api.state()
  assert.equal(fetchImpl.calls[0].url, 'http://127.0.0.1:5140/fish-taste/api/v1/state')
  assert.equal(fetchImpl.calls[0].init.headers.Authorization, 'Bearer t1')
  assert.equal(fetchImpl.calls[1].init.headers.Authorization, 'Bearer t2')
  const api2 = createFishTasteApi({ fetchImpl, headers: { 'X-App': 'fish-home' }, credentials: 'include' })
  await api2.health()
  assert.equal(fetchImpl.calls[2].init.headers['X-App'], 'fish-home')
  assert.equal(fetchImpl.calls[2].init.credentials, 'include')
})

test('client-api：统一解析信封，失败抛出带 code / status / data 的 FishTasteApiError', async () => {
  const responses = {
    '/ok': [200, { ok: true, version: 1, data: { a: 1 } }],
    '/nodata': [200, { ok: true, version: 1 }],
    '/funds': [400, { ok: false, version: 1, code: 'INSUFFICIENT_FUNDS', error: '买菜额度不足', data: { balance: 0, totalCost: 22, shortfall: 22 } }],
    '/missing': [409, { ok: false, version: 1, code: 'MISSING_INGREDIENTS', error: '缺少主食材：番茄', data: { missingIngredients: ['番茄'], availableInFridge: ['鸡蛋'] } }],
    '/okfalse': [200, { ok: false, version: 1, error: '奇怪的失败' }],
    '/html': [502, '<html>Bad Gateway</html>'],
    '/notenv': [200, { hello: 'world' }],
    '/empty': [204, ''],
  }
  const fetchImpl = recordingFetch((url) => responses[url.slice(PREFIX.length)])
  const api = createFishTasteApi({ fetchImpl })
  assert.deepEqual(await api.request('GET', '/ok'), { a: 1 })
  assert.equal(await api.request('GET', '/nodata'), null)

  const expectErr = async (p, check) => {
    await assert.rejects(p, (err) => {
      assert.ok(err instanceof FishTasteApiError)
      assert.ok(isFishTasteApiError(err))
      check(err)
      return true
    })
  }
  await expectErr(api.request('GET', '/funds'), (e) => {
    assert.equal(e.code, ERROR_CODES.INSUFFICIENT_FUNDS)
    assert.equal(e.status, 400)
    assert.deepEqual(e.data, { balance: 0, totalCost: 22, shortfall: 22 })
    assert.equal(e.message, '买菜额度不足')
    assert.ok(isFishTasteApiError(e, 'INSUFFICIENT_FUNDS'))
  })
  await expectErr(api.request('POST', '/missing', { body: {} }), (e) => {
    assert.equal(e.code, 'MISSING_INGREDIENTS')
    assert.equal(e.status, 409)
    assert.equal(e.method, 'POST')
    assert.equal(e.path, '/missing')
    assert.deepEqual(e.data.availableInFridge, ['鸡蛋'])
  })
  await expectErr(api.request('GET', '/okfalse'), (e) => {
    assert.equal(e.code, 'API_ERROR')
    assert.equal(e.status, 200)
  })
  await expectErr(api.request('GET', '/html'), (e) => {
    assert.equal(e.code, 'HTTP_502')
    assert.equal(e.status, 502)
  })
  await expectErr(api.request('GET', '/notenv'), (e) => assert.equal(e.code, 'BAD_RESPONSE'))
  await expectErr(api.request('GET', '/empty'), (e) => assert.equal(e.code, 'BAD_RESPONSE'))
})

test('client-api：网络错误 / 超时 / 无 fetch 都转成结构化错误', async () => {
  const down = createFishTasteApi({
    fetchImpl: async () => {
      throw new TypeError('Failed to fetch')
    },
  })
  await assert.rejects(down.state(), (e) => e.code === 'NETWORK_ERROR' && e.status === 0 && /Failed to fetch/.test(e.message))

  const hang = createFishTasteApi({
    timeoutMs: 30,
    fetchImpl: (_url, init) =>
      new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => reject(new Error('aborted')))
      }),
  })
  await assert.rejects(hang.state(), (e) => e.code === 'TIMEOUT')

  const savedFetch = globalThis.fetch
  try {
    globalThis.fetch = undefined
    const none = createFishTasteApi({ fetchImpl: null })
    await assert.rejects(none.state(), (e) => e.code === 'FETCH_UNAVAILABLE')
  } finally {
    globalThis.fetch = savedFetch
  }
})

test('client-api：buildQuery 跳过空值并正确编码', () => {
  assert.equal(buildQuery({}), '')
  assert.equal(buildQuery(null), '')
  assert.equal(buildQuery({ a: undefined, b: null, c: '', d: '  ', e: NaN }), '')
  assert.equal(buildQuery({ keyword: '西红柿 鸡蛋', random: true, limit: 0 }), `?keyword=${encodeURIComponent('西红柿 鸡蛋')}&random=true&limit=0`)
})

test('client-api：createFishHomeHub 注册 / 排序 / 订阅 / 注销语义', () => {
  const problems = []
  const hub = createFishHomeHub({ onError: (msg) => problems.push(msg) })
  assert.equal(hub.version, 1)
  assert.equal(hub.apiBase, DEFAULT_API_BASE)
  const seen = []
  const unsubscribe = hub.subscribe((tabs) => seen.push(tabs.map((t) => t.id)))
  const offA = hub.registerTab({ id: 'a', title: 'A', order: 200, render: () => null })
  hub.registerTab({ id: 'b', title: 'B', render: () => null })
  hub.registerTab({ id: 'c', title: 'C', order: 50, badge: 2, render: () => null })
  assert.deepEqual(hub.listTabs().map((t) => t.id), ['c', 'b', 'a'], '按 order 升序（默认 100）')
  assert.equal(hub.listTabs()[1].order, 100)
  assert.equal(hub.listTabs()[0].badge, 2)
  assert.ok(Object.isFrozen(hub.listTabs()[0]))
  // 同 id 重新注册（热重载）替换旧页签，旧的 unregister 不会误删新的
  const offA2 = hub.registerTab({ id: 'a', title: 'A2', order: 10, render: () => null })
  assert.equal(offA(), false)
  assert.deepEqual(hub.listTabs().map((t) => `${t.id}:${t.title}`), ['a:A2', 'c:C', 'b:B'])
  assert.equal(offA2(), true)
  assert.equal(offA2(), false, 'unregister 幂等')
  assert.equal(hub.unregisterTab('c'), true)
  assert.equal(hub.unregisterTab('nope'), false)
  assert.deepEqual(hub.listTabs().map((t) => t.id), ['b'])
  assert.deepEqual(seen.at(-1), ['b'], '每次增减都通知订阅者')
  // 非法参数：不抛异常，只告警
  for (const bad of [null, {}, { id: 'market', render: () => null }, { id: 'x' }, { id: '../x', render: () => null }]) {
    let off
    assert.doesNotThrow(() => {
      off = hub.registerTab(bad)
    })
    assert.equal(typeof off, 'function')
    assert.equal(off(), false)
  }
  assert.equal(problems.length, 5)
  assert.ok(problems.some((m) => m.includes('内置页签')))
  for (const id of BUILTIN_TAB_IDS) assert.equal(hub.registerTab({ id, render: () => null })(), false, `内置 id ${id} 不可占用`)
  // 某个监听器出错不影响其他监听器
  const got = []
  hub.subscribe(() => {
    throw new Error('坏监听器')
  })
  hub.subscribe(() => got.push(1))
  hub.registerTab({ id: 'd', render: () => null })
  assert.equal(got.length, 1)
  unsubscribe()
  const before = seen.length
  hub.unregisterTab('d')
  assert.equal(seen.length, before, '取消订阅后不再通知')
  assert.equal(typeof hub.subscribe('not a function'), 'function')
})

test('client-api：ensureFishHomeHub 幂等复用、替换无效值、排空 pending 队列', () => {
  const target = {}
  const hub1 = ensureFishHomeHub(target)
  const hub2 = ensureFishHomeHub(target)
  assert.equal(hub1, hub2)
  assert.equal(target[FISH_HOME_HUB_KEY], hub1)
  hub1.registerTab({ id: 'keep', render: () => null })
  assert.deepEqual(ensureFishHomeHub(target).listTabs().map((t) => t.id), ['keep'], '复用时不覆盖已注册页签')

  const t2 = { [FISH_HOME_HUB_KEY]: { version: 2, registerTab() {} }, [FISH_HOME_HUB_PENDING_KEY]: [{ id: 'early', render: () => null }] }
  const hub3 = ensureFishHomeHub(t2, { apiBase: 'http://127.0.0.1:9/fish-taste/api/v1/' })
  assert.ok(isFishHomeHub(hub3))
  assert.equal(hub3.apiBase, 'http://127.0.0.1:9/fish-taste/api/v1')
  assert.deepEqual(hub3.listTabs().map((t) => t.id), ['early'])
  t2[FISH_HOME_HUB_PENDING_KEY].push({ id: 'late', order: 1, render: () => null })
  assert.deepEqual(hub3.listTabs().map((t) => t.id), ['late', 'early'])

  // 与 client.js 共存：client.js 创建的 window 总线能被 SDK 直接复用
  const c = loadClient()
  assert.equal(ensureFishHomeHub(c.win), c.hub)
})

test('等价性：client.js 内联 SDK 与 lib/client-api.js 对同一组调用发出完全相同的请求', async () => {
  const c = loadClient()
  const page = await c.mount()
  page.unmount()
  let inlineApi = null
  c.hub.registerTab({
    id: 'probe',
    render(ctx) {
      inlineApi = ctx.api
      return null
    },
  })
  const root = await c.mount({ initialTab: 'probe' })
  root.unmount()
  assert.ok(inlineApi, '外部页签 ctx 中拿到内联 SDK')

  const inlineFetch = recordingFetch()
  const libFetch = recordingFetch()
  c.win.fetch = inlineFetch
  const libApi = createFishTasteApi({ fetchImpl: libFetch })
  const script = (api) => [
    api.health(),
    api.state(),
    api.market({ category: 'fruit', keyword: '草莓' }),
    api.topup({ amount: 1, note: 'n' }),
    api.giveFish({ amount: 2 }),
    api.buy({ buyer: 'fish', items: [{ name: '鸡蛋' }] }),
    api.fridge(),
    api.cleanFridge({ id: 'x', expiredOnly: false }),
    api.menu({ random: true, limit: 3 }),
    api.cook({ food: '番茄炒蛋' }),
    api.records({ source: 'owner', limit: 5 }),
    api.eat({ food: 'a' }),
    api.share({ food: 'b', description: 'c' }),
    api.stats({ topN: 3 }),
    api.recipes(),
    api.saveRecipe({ name: 'd' }),
    api.deleteRecipe('外婆 菜'),
  ]
  await Promise.all(script(inlineApi))
  await Promise.all(script(libApi))
  const simplify = (calls) => calls.map(({ url, init }) => ({ url, method: init.method, credentials: init.credentials, headers: init.headers, body: init.body }))
  assert.equal(inlineFetch.calls.length, 17)
  assert.deepEqual(simplify(inlineFetch.calls), simplify(libFetch.calls))
})
