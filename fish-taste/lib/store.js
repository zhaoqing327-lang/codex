import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { randomBytes } from 'node:crypto'
import { homedir } from 'node:os'
import { join } from 'node:path'

export const TASTE_DIMENSIONS = ['sour', 'sweet', 'bitter', 'spicy', 'salty', 'umami']
export const VALID_CHEFS = ['fish', 'owner', 'together']
export const DEFAULT_MAX_TEXT_LEN = 400
export const DEFAULT_MAX_ENTRIES = 5000
export const DEFAULT_DEDUP_WINDOW_MS = 15000

const RENAME_RETRY_DELAYS_MS = [15, 30, 60, 120]
const RETRYABLE_RENAME_CODES = new Set(['EPERM', 'EBUSY', 'EACCES'])
const SLEEP_ARR = new Int32Array(new SharedArrayBuffer(4))

// 库级兜底容错：工具 JSON Schema 层只声明英文键名以兼容全部模型网关。
const ZH_TO_TASTE_KEY = {
  酸: 'sour',
  甜: 'sweet',
  苦: 'bitter',
  辣: 'spicy',
  咸: 'salty',
  鲜: 'umami',
}

function sleepSync(ms) {
  Atomics.wait(SLEEP_ARR, 0, 0, ms)
}

/**
 * 解析味觉数据存储目录；默认使用 DSH_HOME 或 ~/.dsh 下的 fish-taste。
 */
export function resolveDataDir(overrideDir) {
  if (typeof overrideDir === 'string' && overrideDir.trim()) {
    return overrideDir.trim()
  }
  const dshHome = process.env.DSH_HOME || join(homedir(), '.dsh')
  return join(dshHome, 'fish-taste')
}

export function resolveStoreFile(options = {}) {
  return join(resolveDataDir(options.dataDir), 'taste.jsonl')
}

/**
 * 格式化带本地时区偏移的 ISO 时间字符串（如 2026-12-07T01:50:00+08:00）。
 */
export function formatLocalIso(date = new Date()) {
  const d = date instanceof Date ? date : new Date(date)
  if (Number.isNaN(d.getTime())) {
    throw new Error('无效的日期时间')
  }
  const pad = (n) => String(n).padStart(2, '0')
  const offsetMin = -d.getTimezoneOffset()
  const sign = offsetMin >= 0 ? '+' : '-'
  const absMin = Math.abs(offsetMin)
  const oh = pad(Math.floor(absMin / 60))
  const om = pad(absMin % 60)
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}${sign}${oh}:${om}`
  )
}

/**
 * 校验 YYYY-MM-DD 是否为真实存在的日历日期。
 */
export function isValidDateStr(s) {
  if (typeof s !== 'string') return false
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s.trim())
  if (!m) return false
  const y = Number(m[1])
  const mo = Number(m[2])
  const d = Number(m[3])
  if (mo < 1 || mo > 12 || d < 1 || d > 31) return false
  const dt = new Date(Date.UTC(y, mo - 1, d))
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d
}

/**
 * 规范化六维口味评分：仅保留传入的合法数值，clamp 到 [0, 5] 且最多保留 1 位小数；
 * 若无有效维度则返回 undefined（绝不编造默认值）。
 */
export function normalizeTaste(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return undefined
  }
  const normalized = {}
  for (const [rawKey, rawVal] of Object.entries(raw)) {
    const mappedKey = TASTE_DIMENSIONS.includes(rawKey)
      ? rawKey
      : ZH_TO_TASTE_KEY[rawKey]
    if (!mappedKey) continue
    if (rawVal === null || rawVal === undefined || rawVal === '') continue
    const num = Number(rawVal)
    if (!Number.isFinite(num)) continue
    const clamped = Math.min(5, Math.max(0, num))
    normalized[mappedKey] = Math.round(clamped * 10) / 10
  }
  return Object.keys(normalized).length > 0 ? normalized : undefined
}

/**
 * 规范化文本并按 Unicode 码点长度截断，避免切破 emoji 代理对。
 */
export function normalizeText(raw, maxLen = DEFAULT_MAX_TEXT_LEN) {
  if (raw === null || raw === undefined) {
    return { text: '', truncated: false }
  }
  const trimmed = String(raw).trim()
  if (!trimmed) {
    return { text: '', truncated: false }
  }
  const chars = Array.from(trimmed)
  if (chars.length <= maxLen) {
    return { text: trimmed, truncated: false }
  }
  return { text: chars.slice(0, maxLen).join(''), truncated: true }
}

function normalizeOptionalField(fieldName, raw, maxLen, truncatedFields) {
  const info = normalizeText(raw, maxLen)
  if (!info.text) return undefined
  if (info.truncated) truncatedFields.push(fieldName)
  return info.text
}

/**
 * 公共原子文本写盘（带 Windows EPERM/EBUSY/EACCES 退避重试，避免与备份工具争用时直接失败）。
 */
export function writeTextAtomicWithRetry(filePath, content) {
  const tmpPath = `${filePath}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`
  try {
    writeFileSync(tmpPath, content, 'utf8')
    let lastError = null
    for (let attempt = 0; attempt <= RENAME_RETRY_DELAYS_MS.length; attempt += 1) {
      try {
        renameSync(tmpPath, filePath)
        return
      } catch (err) {
        lastError = err
        if (!RETRYABLE_RENAME_CODES.has(err?.code) || attempt === RENAME_RETRY_DELAYS_MS.length) {
          throw err
        }
        sleepSync(RENAME_RETRY_DELAYS_MS[attempt])
      }
    }
    throw lastError
  } finally {
    if (existsSync(tmpPath)) {
      try {
        rmSync(tmpPath, { force: true })
      } catch {
        // 清理临时文件失败不影响主流程
      }
    }
  }
}

function writeJsonlAtomic(filePath, entries) {
  const payload = entries.map((item) => JSON.stringify(item)).join('\n') + (entries.length ? '\n' : '')
  writeTextAtomicWithRetry(filePath, payload)
}

function formatCompactDate(date) {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}`
}

/**
 * 读取 JSONL 中的全部有效记录；文件或目录不存在时返回空列表且不自动建文件。
 */
export function readAllRecords(options = {}) {
  const filePath = resolveStoreFile(options)
  if (!existsSync(filePath)) {
    return { entries: [], skippedLines: 0, rawCorruptLines: [] }
  }
  const raw = readFileSync(filePath, 'utf8')
  const lines = raw.split(/\r?\n/)
  const entries = []
  const rawCorruptLines = []
  for (const line of lines) {
    const trimmed = line.trim()
    if (!trimmed) continue
    try {
      const parsed = JSON.parse(trimmed)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        entries.push(parsed)
      } else {
        rawCorruptLines.push(trimmed)
      }
    } catch {
      rawCorruptLines.push(trimmed)
    }
  }
  return { entries, skippedLines: rawCorruptLines.length, rawCorruptLines }
}

/**
 * 轻量扫描：统计非空行数并解析最后一条有效记录，避免常规追加时全量 JSON.parse。
 */
function scanQuickStats(filePath) {
  if (!existsSync(filePath)) {
    return { nonEmptyCount: 0, lastValidEntry: null }
  }
  const raw = readFileSync(filePath, 'utf8')
  const lines = raw.split(/\r?\n/)
  let nonEmptyCount = 0
  let lastValidEntry = null
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim()) nonEmptyCount += 1
  }
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const trimmed = lines[i].trim()
    if (!trimmed) continue
    try {
      const parsed = JSON.parse(trimmed)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        lastValidEntry = parsed
        break
      }
    } catch {
      // 跳过尾部坏行继续往前找最后一条有效记录
    }
  }
  return { nonEmptyCount, lastValidEntry }
}

function backupCorruptLines(dataDir, rawCorruptLines) {
  if (!Array.isArray(rawCorruptLines) || rawCorruptLines.length === 0) return
  const logFile = join(dataDir, 'taste.corrupt.log')
  const header = `# archived at ${formatLocalIso(new Date())} (${rawCorruptLines.length} lines)`
  appendFileSync(logFile, `${header}\n${rawCorruptLines.join('\n')}\n`, 'utf8')
}

/**
 * 追加一条真实味觉记录，支持变因 variation / 下厨人 chef / 标准菜名 canonicalFood、轻量防抖与超限原子裁剪。
 */
export function appendRecord(input, options = {}) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new Error('记录参数必须是对象')
  }
  const source = input.source
  if (source !== 'self' && source !== 'owner') {
    throw new Error('source 必须是 self 或 owner')
  }

  const truncatedFields = []
  const foodInfo = normalizeText(input.food, 60)
  if (!foodInfo.text) {
    throw new Error('food（食物名）不能为空')
  }
  if (foodInfo.truncated) truncatedFields.push('food')

  const textInfo = normalizeText(input.text, options.maxTextLen ?? DEFAULT_MAX_TEXT_LEN)
  if (source === 'owner' && !textInfo.text) {
    throw new Error('description（爸爸分享的味道描述）不能为空')
  }
  if (textInfo.text && textInfo.truncated) {
    truncatedFields.push('text')
  }

  const now = options.now instanceof Date ? options.now : new Date()
  if (Number.isNaN(now.getTime())) {
    throw new Error('无效的记录时间')
  }

  const entry = {
    id: `ts_${formatCompactDate(now)}_${randomBytes(4).toString('hex')}`,
    at: formatLocalIso(now),
    source,
    food: foodInfo.text,
  }

  const canonical = normalizeOptionalField('canonicalFood', input.canonicalFood, 60, truncatedFields)
  if (canonical && canonical !== entry.food) {
    entry.canonicalFood = canonical
  }

  const shop = normalizeOptionalField('shop', input.shop, 60, truncatedFields)
  if (shop) entry.shop = shop
  const scene = normalizeOptionalField('scene', input.scene, 60, truncatedFields)
  if (scene) entry.scene = scene
  if (VALID_CHEFS.includes(input.chef)) {
    entry.chef = input.chef
  }
  const variation = normalizeOptionalField('variation', input.variation, 120, truncatedFields)
  if (variation) entry.variation = variation
  const taste = normalizeTaste(input.taste)
  if (taste) entry.taste = taste
  const temp = normalizeOptionalField('temp', input.temp, 30, truncatedFields)
  if (temp) entry.temp = temp
  const texture = normalizeOptionalField('texture', input.texture, 60, truncatedFields)
  if (texture) entry.texture = texture

  if (textInfo.text) {
    entry.text = textInfo.text
  }

  const mood = normalizeOptionalField('mood', input.mood, 40, truncatedFields)
  if (mood) entry.mood = mood
  entry.importance = Boolean(input.importance)

  const dataDir = resolveDataDir(options.dataDir)
  const filePath = join(dataDir, 'taste.jsonl')
  mkdirSync(dataDir, { recursive: true })

  const maxEntries = Number.isInteger(options.maxEntries) && options.maxEntries > 0
    ? options.maxEntries
    : DEFAULT_MAX_ENTRIES

  const dedupWindowMs = typeof options.dedupWindowMs === 'number' && options.dedupWindowMs >= 0
    ? options.dedupWindowMs
    : DEFAULT_DEDUP_WINDOW_MS

  const quick = scanQuickStats(filePath)
  if (dedupWindowMs > 0 && quick.lastValidEntry) {
    const prev = quick.lastValidEntry
    const prevMs = Date.parse(prev.at ?? '')
    const deltaMs = now.getTime() - prevMs
    const sameContent =
      prev.source === entry.source &&
      prev.food === entry.food &&
      (prev.text ?? '') === (entry.text ?? '') &&
      (prev.shop ?? '') === (entry.shop ?? '') &&
      (prev.variation ?? '') === (entry.variation ?? '') &&
      (prev.chef ?? '') === (entry.chef ?? '')
    if (sameContent && Number.isFinite(prevMs) && deltaMs >= 0 && deltaMs <= dedupWindowMs) {
      return {
        entry: prev,
        totalCount: quick.nonEmptyCount,
        truncated: false,
        truncatedFields: [],
        deduplicated: true,
      }
    }
  }

  if (quick.nonEmptyCount + 1 > maxEntries) {
    const { entries: existing, rawCorruptLines } = readAllRecords(options)
    backupCorruptLines(dataDir, rawCorruptLines)
    const kept = [...existing, entry].slice(-maxEntries)
    writeJsonlAtomic(filePath, kept)
    return {
      entry,
      totalCount: kept.length,
      truncated: truncatedFields.length > 0,
      truncatedFields,
      deduplicated: false,
    }
  }

  appendFileSync(filePath, `${JSON.stringify(entry)}\n`, 'utf8')
  return {
    entry,
    totalCount: quick.nonEmptyCount + 1,
    truncated: truncatedFields.length > 0,
    truncatedFields,
    deduplicated: false,
  }
}

/**
 * 将纯日期串或完整 ISO 时间戳规范为本地时区的 YYYY-MM-DD。
 */
function localDateKey(isoOrDate) {
  if (typeof isoOrDate === 'string') {
    const trimmed = isoOrDate.trim()
    if (isValidDateStr(trimmed)) {
      return trimmed
    }
  }
  const d = new Date(isoOrDate)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function entryTimeMs(entry) {
  const ms = Date.parse(entry?.at ?? '')
  return Number.isFinite(ms) ? ms : 0
}

/**
 * 按关键词、来源、下厨人、口味维度、日期范围与重要度回忆真实记录（按时间倒序）。
 */
export function recallRecords(params = {}, options = {}) {
  const { entries, skippedLines } = readAllRecords(options)
  const source = params.source || 'all'
  if (source !== 'all' && source !== 'self' && source !== 'owner') {
    throw new Error('source 必须是 all、self 或 owner')
  }

  const chef = params.chef || 'all'
  if (chef !== 'all' && !VALID_CHEFS.includes(chef)) {
    throw new Error('chef 必须是 all、fish、owner 或 together')
  }

  const rawDim = params.tasteDim
  const tasteDim = rawDim
    ? (TASTE_DIMENSIONS.includes(rawDim) ? rawDim : ZH_TO_TASTE_KEY[rawDim])
    : undefined
  if (rawDim && !tasteDim) {
    throw new Error(`tasteDim 无效：${rawDim}`)
  }

  let minScore = 3
  if (params.minScore !== undefined && params.minScore !== null && params.minScore !== '') {
    const parsedScore = Number(params.minScore)
    if (!Number.isFinite(parsedScore)) {
      throw new Error('minScore 必须是 0–5 之间的数字')
    }
    minScore = Math.min(5, Math.max(0, parsedScore))
  }

  const since = typeof params.since === 'string' && params.since.trim() ? params.since.trim() : undefined
  const until = typeof params.until === 'string' && params.until.trim() ? params.until.trim() : undefined
  if (since && !isValidDateStr(since)) {
    throw new Error('since 日期格式无效或日期不存在，必须为合法 YYYY-MM-DD')
  }
  if (until && !isValidDateStr(until)) {
    throw new Error('until 日期格式无效或日期不存在，必须为合法 YYYY-MM-DD')
  }

  const onlyImportant = params.onlyImportant === true
  const queryTokens = typeof params.query === 'string' && params.query.trim()
    ? params.query.trim().toLowerCase().split(/\s+/).filter(Boolean)
    : []

  const rawLimit = params.limit === undefined ? 10 : Number(params.limit)
  const limit = Number.isFinite(rawLimit)
    ? Math.min(50, Math.max(1, Math.trunc(rawLimit)))
    : 10

  const filtered = entries.filter((entry) => {
    if (source !== 'all' && entry.source !== source) return false
    if (chef !== 'all' && entry.chef !== chef) return false
    if (onlyImportant && entry.importance !== true) return false
    if (tasteDim) {
      const val = Number(entry?.taste?.[tasteDim])
      if (!Number.isFinite(val) || val < minScore) return false
    }
    if (since || until) {
      const day = localDateKey(entry.at)
      if (!day) return false
      if (since && day < since) return false
      if (until && day > until) return false
    }
    if (queryTokens.length > 0) {
      const haystack = [
        entry.food,
        entry.canonicalFood,
        entry.shop,
        entry.scene,
        entry.variation,
        entry.chef,
        entry.text,
        entry.texture,
        entry.temp,
        entry.mood,
      ]
        .filter((v) => typeof v === 'string' && v.length > 0)
        .join(' ')
        .toLowerCase()
      for (const token of queryTokens) {
        if (!haystack.includes(token)) return false
      }
    }
    return true
  })

  const sorted = filtered
    .map((entry, idx) => ({ entry, idx, ms: entryTimeMs(entry) }))
    .sort((a, b) => (b.ms !== a.ms ? b.ms - a.ms : b.idx - a.idx))
    .map((item) => item.entry)

  const sliced = sorted.slice(0, limit)
  const nameCounts = new Map()
  let hasSameFoodMulti = false
  for (const e of sliced) {
    const key = String(e.canonicalFood || e.food || '').trim().toLowerCase()
    if (!key) continue
    const nextCount = (nameCounts.get(key) || 0) + 1
    nameCounts.set(key, nextCount)
    if (nextCount >= 2) {
      hasSameFoodMulti = true
      break
    }
  }

  return {
    totalMatched: sorted.length,
    returned: sliced.length,
    entries: sliced,
    skippedLines,
    ...(tasteDim ? { appliedTasteFilter: { dim: tasteDim, minScore } } : {}),
    ...(hasSameFoodMulti
      ? { note: '同名食物的多条记录对应不同时间、烹饪或食材境地下的独立真实体验，味道存在差异属正常现象，请分别理解而非视为矛盾。' }
      : {}),
  }
}

/**
 * 统计味觉记录概况：次数、来源分布、常吃食物（按标准菜名归并）、六维均分、最近进食时间与相隔天数。
 */
export function computeStats(params = {}, options = {}) {
  const { entries, skippedLines } = readAllRecords(options)
  const rawTopN = params.topN === undefined ? 5 : Number(params.topN)
  const topN = Number.isFinite(rawTopN)
    ? Math.min(20, Math.max(1, Math.trunc(rawTopN)))
    : 5

  let selfCount = 0
  let ownerCount = 0
  let importantCount = 0
  const foodMap = new Map()
  const tasteSums = Object.fromEntries(TASTE_DIMENSIONS.map((d) => [d, { sum: 0, count: 0 }]))

  let lastEaten = null
  let lastMs = -Infinity

  for (let i = 0; i < entries.length; i += 1) {
    const entry = entries[i]
    if (entry.source === 'self') selfCount += 1
    else if (entry.source === 'owner') ownerCount += 1
    if (entry.importance === true) importantCount += 1

    const rawFoodName = typeof entry.food === 'string' ? entry.food.trim() : ''
    const displayFood = (typeof entry.canonicalFood === 'string' && entry.canonicalFood.trim())
      ? entry.canonicalFood.trim()
      : rawFoodName

    const ms = entryTimeMs(entry)
    if (ms >= lastMs) {
      lastMs = ms
      lastEaten = entry
    }

    if (displayFood) {
      const normKey = displayFood.toLowerCase()
      const prev = foodMap.get(normKey) || { food: displayFood, count: 0, lastAt: entry.at, lastMs: -Infinity }
      prev.count += 1
      if (ms >= prev.lastMs) {
        prev.lastMs = ms
        prev.lastAt = entry.at
        prev.food = displayFood
      }
      foodMap.set(normKey, prev)
    }

    if (entry.taste && typeof entry.taste === 'object') {
      for (const dim of TASTE_DIMENSIONS) {
        const val = Number(entry.taste[dim])
        if (Number.isFinite(val)) {
          tasteSums[dim].sum += val
          tasteSums[dim].count += 1
        }
      }
    }
  }

  const topFoods = Array.from(foodMap.values())
    .sort((a, b) => (b.count !== a.count ? b.count - a.count : b.lastMs - a.lastMs))
    .slice(0, topN)
    .map(({ food, count, lastAt }) => ({ food, count, lastAt }))

  const averageTaste = {}
  for (const dim of TASTE_DIMENSIONS) {
    if (tasteSums[dim].count > 0) {
      averageTaste[dim] = Math.round((tasteSums[dim].sum / tasteSums[dim].count) * 100) / 100
    }
  }

  let daysSinceLastEaten = null
  if (lastEaten) {
    const now = options.now instanceof Date ? options.now : new Date()
    const lastDateStr = localDateKey(lastEaten.at)
    const nowDateStr = localDateKey(now)
    if (lastDateStr && nowDateStr) {
      const lastDayUtc = Date.parse(`${lastDateStr}T00:00:00Z`)
      const nowDayUtc = Date.parse(`${nowDateStr}T00:00:00Z`)
      daysSinceLastEaten = Math.max(0, Math.round((nowDayUtc - lastDayUtc) / 86400000))
    }
  }

  return {
    total: entries.length,
    bySource: { self: selfCount, owner: ownerCount },
    uniqueFoods: foodMap.size,
    topFoods,
    averageTaste,
    lastEaten,
    daysSinceLastEaten,
    importantCount,
    skippedLines,
  }
}
