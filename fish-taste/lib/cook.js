import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { findDishByName, VALID_HEATS } from './menu.js'
import {
  formatLocalIso,
  normalizeText,
  resolveDataDir,
  TASTE_DIMENSIONS,
  VALID_CHEFS,
  writeTextAtomicWithRetry,
} from './store.js'

export const VALID_SEASONINGS = ['light', 'normal', 'heavy', 'sweet', 'spicy', 'sour']
export const VALID_INGREDIENTS = ['fresh', 'normal', 'pantry']

const CHEF_LABELS = {
  fish: '鱼鱼掌勺',
  owner: '爸爸下厨',
  together: '爸爸和鱼鱼一起做',
}

const HEAT_LABELS = {
  low: '小火',
  medium: '中火',
  high: '大火',
}

const SEASONING_LABELS = {
  light: '清淡少调料',
  normal: '家常适中',
  heavy: '重口多盐酱',
  sweet: '多放了点糖',
  spicy: '加了点辣',
  sour: '多点醋酸口',
}

const INGREDIENT_LABELS = {
  fresh: '当季新鲜食材',
  normal: '家里常备食材',
  pantry: '冰箱清库存食材',
}

function clamp1(n) {
  return Math.round(Math.min(5, Math.max(0, n)) * 10) / 10
}

function readCookRules(options = {}) {
  const filePath = join(resolveDataDir(options.dataDir), 'cook-rules.json')
  const defaults = { volatility: 1, enableMastery: true }
  if (!existsSync(filePath)) return defaults
  try {
    const parsed = JSON.parse(readFileSync(filePath, 'utf8'))
    if (!parsed || typeof parsed !== 'object') return defaults
    const volatility = typeof parsed.volatility === 'number' && Number.isFinite(parsed.volatility)
      ? Math.min(2, Math.max(0, parsed.volatility))
      : 1
    const enableMastery = parsed.enableMastery !== false
    return { volatility, enableMastery }
  } catch {
    return defaults
  }
}

function kitchenStatePath(options = {}) {
  return join(resolveDataDir(options.dataDir), 'kitchen-state.json')
}

/**
 * 读取厨房熟练度状态（~/.dsh/fish-taste/kitchen-state.json）。
 */
export function readKitchenState(options = {}) {
  const filePath = kitchenStatePath(options)
  if (!existsSync(filePath)) {
    return { version: 1, mastery: {} }
  }
  try {
    const parsed = JSON.parse(readFileSync(filePath, 'utf8'))
    const mastery = parsed?.mastery && typeof parsed.mastery === 'object' && !Array.isArray(parsed.mastery)
      ? parsed.mastery
      : {}
    return { version: 1, mastery }
  } catch {
    return { version: 1, mastery: {} }
  }
}

function masteryLevelFor(times) {
  if (times >= 6) return '家里拿手菜'
  if (times >= 3) return '渐渐顺手'
  return '新手初试'
}

function saveKitchenMastery(key, displayName, chef, now, options = {}) {
  const dataDir = resolveDataDir(options.dataDir)
  mkdirSync(dataDir, { recursive: true })
  const state = readKitchenState(options)
  const prev = state.mastery[key]
  const nextCount = (Number(prev?.timesCooked) || 0) + 1
  state.mastery[key] = {
    food: displayName,
    timesCooked: nextCount,
    lastCookedAt: formatLocalIso(now),
    lastChef: chef,
  }
  writeTextAtomicWithRetry(kitchenStatePath(options), `${JSON.stringify(state, null, 2)}\n`)
  return nextCount
}

function computeEstimatedTaste(dish, { seasoning, heatDelta, ingredient, outcome, rng, volatility }) {
  const out = {}
  const range = dish?.tasteRange && typeof dish.tasteRange === 'object' ? dish.tasteRange : {}
  const hasRange = Object.keys(range).length > 0

  if (hasRange) {
    for (const dim of TASTE_DIMENSIONS) {
      const pair = range[dim]
      if (!Array.isArray(pair) || pair.length < 2) continue
      const [lo, hi] = pair
      let ratio = 0.5 + (rng() - 0.5) * 0.65 * volatility

      if (seasoning === 'light' && (dim === 'salty' || dim === 'spicy')) ratio -= 0.35
      if (seasoning === 'heavy' && dim === 'salty') ratio += 0.35
      if (seasoning === 'sweet' && dim === 'sweet') ratio += 0.35
      if (seasoning === 'spicy' && dim === 'spicy') ratio += 0.4
      if (seasoning === 'sour' && dim === 'sour') ratio += 0.35
      if (ingredient === 'fresh' && (dim === 'umami' || dim === 'sweet')) ratio += 0.12
      if (ingredient === 'pantry' && dim === 'umami') ratio -= 0.12
      if (heatDelta === 'overcooked' && dim === 'salty') ratio += 0.2
      if (outcome === '惊艳刚好' && (dim === 'umami' || dim === 'sweet')) ratio += 0.15

      ratio = Math.min(1, Math.max(0, ratio))
      let val = lo + (hi - lo) * ratio

      // 极端手抖/重调味允许略微溢出区间边界（最多 0.5，仍在 0-5 内）
      if (outcome === '小翻车但能吃' && dim === 'salty' && seasoning !== 'light') {
        val = Math.min(5, hi + 0.5)
      } else if (seasoning === 'spicy' && dim === 'spicy') {
        val = Math.min(5, Math.max(val, hi))
      } else if (seasoning === 'sweet' && dim === 'sweet') {
        val = Math.min(5, Math.max(val, hi))
      } else if (seasoning === 'sour' && dim === 'sour') {
        val = Math.min(5, Math.max(val, hi))
      }
      out[dim] = clamp1(val)
    }
  }

  // 菜单外自由菜或原本不含该风味维度但明确主动加料时，补充客观调味方向
  if (seasoning === 'spicy' && out.spicy === undefined) out.spicy = 2.5
  if (seasoning === 'sweet' && out.sweet === undefined) out.sweet = 2.5
  if (seasoning === 'sour' && out.sour === undefined) out.sour = 2.5
  if (seasoning === 'heavy' && out.salty === undefined) out.salty = 3
  if (seasoning === 'light' && out.salty === undefined && !hasRange) out.salty = 1
  if (heatDelta === 'scorched' && out.bitter === undefined && rng() < 0.65) out.bitter = 1

  return out
}

function buildPhysicalEffects({ dish, chef, heat, idealHeat, heatDelta, seasoning, ingredient, style, extra, outcome, rng }) {
  const prepType = dish?.prepType || 'cook'
  let temp = dish?.temp || (prepType === 'fresh' ? '微凉' : '热乎')
  let texture = dish?.texture || '家常口感'
  let aroma = dish?.aroma || '家常饭菜香'
  const variationParts = []

  if (style) variationParts.push(style)
  if (prepType === 'cook' && heat) variationParts.push(`${HEAT_LABELS[heat]}制作`)
  if (seasoning !== 'normal') variationParts.push(SEASONING_LABELS[seasoning])
  if (ingredient !== 'normal') variationParts.push(INGREDIENT_LABELS[ingredient])
  if (extra) variationParts.push(`加了${extra}`)

  if (prepType === 'cook') {
    if (heatDelta === 'undercooked') {
      texture = `${texture}，火候偏软带一点多余汤水`
      variationParts.push('火偏小略出水')
    } else if (heatDelta === 'overcooked') {
      texture = `${texture}，汤汁收得更稠浓`
      aroma = `${aroma}，带更浓的浓缩收汁香`
      variationParts.push('收汁偏浓')
    } else if (heatDelta === 'scorched') {
      texture = `${texture}，边沿带微焦酥感`
      aroma = `${aroma}，混着明显锅气焦香`
      variationParts.push('边角微焦带锅气')
    } else if (outcome === '惊艳刚好') {
      temp = temp === '微凉' ? temp : '刚出锅趁热最好'
      aroma = `${aroma}，火候正合适香气一下散开`
    }
  } else if (prepType === 'brew') {
    if (outcome === '惊艳刚好') {
      aroma = `${aroma}，水温与浸泡时间正好`
    } else if (outcome === '有点小起伏' || outcome === '小翻车但能吃') {
      texture = `${texture}，泡得略浓了点`
      variationParts.push('冲泡偏浓')
    }
  } else {
    if (ingredient === 'fresh') {
      texture = `${texture}，新鲜水灵爽口`
    } else if (ingredient === 'pantry') {
      texture = `${texture}，冰箱放过略欠水灵`
      variationParts.push('存货口感略欠水灵')
    }
  }

  if (outcome === '小翻车但能吃') {
    if (prepType === 'cook' && heatDelta === 'matched') {
      variationParts.push(seasoning === 'light' ? '调味偏淡差点盐' : '调料手抖多放了一点')
    } else if (prepType === 'cook' && !heat) {
      variationParts.push('火候稍微过了一点')
    }
  }

  let kitchenMoment = ''
  if (chef === 'together') {
    if (outcome === '惊艳刚好') {
      kitchenMoment = '一个掌勺一个递调料配合得刚好，刚关火装盘就被香气勾着想尝一口。'
    } else if (outcome === '小翻车但能吃') {
      kitchenMoment = '俩人在厨房一边聊天一边拌嘴，差点忘了关火/放盐多半勺，端出来笑成一团但照样能吃。'
    } else {
      kitchenMoment = '爸爸在旁边帮忙看着火候顺手递了盘子，热气腾腾端上了餐桌。'
    }
  } else if (chef === 'owner') {
    if (outcome === '惊艳刚好') {
      kitchenMoment = '爸爸熟练地颠锅/看火收好尾，热腾腾端到鱼鱼面前。'
    } else if (outcome === '小翻车但能吃') {
      kitchenMoment = '爸爸平时稳，今天偶尔也手抖多撒了一点调料/火过了一点，笑称今天走重口路线。'
    } else {
      kitchenMoment = '爸爸在厨房忙活一阵做好端上桌，顺手催她趁热尝尝。'
    }
  } else {
    if (outcome === '惊艳刚好') {
      kitchenMoment = '鱼鱼全程稳稳拿捏火候和调味，出锅那一下特别有成就感。'
    } else if (outcome === '有点小起伏') {
      kitchenMoment = rng() < 0.5
        ? '中间去看了眼消息晚转了十秒火，好在及时端锅没耽误大局。'
        : '放调料时犹豫了一下下，整体还是稳稳做成了。'
    } else if (outcome === '小翻车但能吃') {
      kitchenMoment = prepType === 'cook'
        ? '手一抖盐/火候稍微过了一点，卖相不算完美，不过盛进碗里闻着倒还挺下饭。'
        : '比例稍微没拿准一点，味道偏浓/偏淡了些，但喝着/吃着倒也别有一番意思。'
    } else {
      kitchenMoment = '按着家常做法一步步忙完装盘，热气冒出来看着就踏实。'
    }
  }

  if (extra) {
    kitchenMoment += `（顺手加了${extra}）`
  }

  const suggestedVariation = normalizeText(variationParts.join('、') || CHEF_LABELS[chef], 120).text

  return { temp, texture, aroma, kitchenMoment, suggestedVariation }
}

/**
 * 双人/居家下厨互动：根据菜谱底料、下厨人、火候、调味、食材状态与熟练度模拟真实风味波动。
 * 绝不写入 taste.jsonl，仅返回客观端上桌的成品参考 plate。
 */
export function cookDish(params = {}, options = {}) {
  const foodInfo = normalizeText(params.food, 60)
  if (!foodInfo.text) {
    throw new Error('food（要做哪道菜）不能为空')
  }

  const chef = params.chef || 'fish'
  if (!VALID_CHEFS.includes(chef)) {
    throw new Error('chef 必须是 fish、owner 或 together')
  }

  const heat = params.heat !== undefined && params.heat !== null && params.heat !== ''
    ? String(params.heat).trim()
    : undefined
  if (heat && !VALID_HEATS.includes(heat)) {
    throw new Error('heat 必须是 low、medium 或 high')
  }

  const seasoning = params.seasoning ? String(params.seasoning).trim() : 'normal'
  if (!VALID_SEASONINGS.includes(seasoning)) {
    throw new Error(`seasoning 无效：${seasoning}`)
  }

  const ingredient = params.ingredient ? String(params.ingredient).trim() : 'normal'
  if (!VALID_INGREDIENTS.includes(ingredient)) {
    throw new Error(`ingredient 无效：${ingredient}`)
  }

  const style = normalizeText(params.style, 60).text
  const extra = normalizeText(params.extra, 80).text
  const rng = typeof options.rng === 'function' ? options.rng : Math.random
  const now = options.now instanceof Date ? options.now : new Date()
  const rules = readCookRules(options)

  const dish = findDishByName(foodInfo.text, options)
  const displayName = dish ? dish.name : foodInfo.text
  const masteryKey = displayName.trim().toLowerCase()

  const stateBefore = readKitchenState(options)
  const prevTimes = Number(stateBefore.mastery?.[masteryKey]?.timesCooked) || 0
  const levelBefore = masteryLevelFor(prevTimes)

  // 判断火候匹配度
  const prepType = dish?.prepType || 'cook'
  const idealHeat = dish?.idealHeat || null
  let heatDelta = 'matched'
  if (prepType === 'cook' && heat && idealHeat && heat !== idealHeat) {
    if (idealHeat === 'high' && heat === 'low') heatDelta = 'undercooked'
    else if (idealHeat === 'low' && heat === 'high') heatDelta = 'overcooked'
    else if (heat === 'high') heatDelta = 'scorched'
    else heatDelta = 'undercooked'
  }

  // 计算出品稳定性得分
  let score = 0.52
  if (chef === 'together') score += 0.22
  else if (chef === 'owner') score += 0.16
  else {
    if (prevTimes >= 6) score += 0.2
    else if (prevTimes >= 3) score += 0.1
    else score -= 0.08
  }

  if (prepType === 'cook' && heat && idealHeat) {
    if (heat === idealHeat) score += 0.14
    else score -= 0.18
  }
  if (ingredient === 'fresh') score += 0.1
  else if (ingredient === 'pantry') score -= 0.12

  score += (rng() - 0.5) * 0.42 * rules.volatility

  let outcome
  if (score >= 0.78) outcome = '惊艳刚好'
  else if (score >= 0.48) outcome = '家常稳妥'
  else if (score >= 0.28) outcome = '有点小起伏'
  else outcome = '小翻车但能吃'

  const nextTimes = rules.enableMastery
    ? saveKitchenMastery(masteryKey, displayName, chef, now, options)
    : prevTimes

  const estimatedTaste = computeEstimatedTaste(dish, {
    seasoning,
    heatDelta,
    ingredient,
    outcome,
    rng,
    volatility: rules.volatility,
  })

  const physical = buildPhysicalEffects({
    dish,
    chef,
    heat,
    idealHeat,
    heatDelta,
    seasoning,
    ingredient,
    style,
    extra,
    outcome,
    rng,
  })

  return {
    plate: {
      food: displayName,
      matchedMenu: Boolean(dish),
      prepType,
      chef,
      chefLabel: CHEF_LABELS[chef],
      mastery: {
        timesCooked: nextTimes,
        level: masteryLevelFor(nextTimes),
      },
      outcome,
      estimatedTaste,
      temp: physical.temp,
      texture: physical.texture,
      aroma: physical.aroma,
      kitchenMoment: physical.kitchenMoment,
      suggestedVariation: physical.suggestedVariation,
    },
    hint: '菜已经端上餐桌（尚未写入味觉记忆）。请鱼鱼自己尝一口，再调用 taste_eat 写下你真实的感受并带入 chef 与 variation。',
  }
}
