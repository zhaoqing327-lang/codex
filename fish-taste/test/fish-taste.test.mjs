import assert from 'node:assert/strict'
import test from 'node:test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply, createToolDefinitions, name as pluginName } from '../index.js'
import { HOME_MENU, MENU_CATEGORIES, browseMenu, findDishByName } from '../lib/menu.js'
import { readKitchenState } from '../lib/cook.js'
import {
  appendRecord,
  computeStats,
  isValidDateStr,
  normalizeTaste,
  recallRecords,
  resolveDataDir,
} from '../lib/store.js'

const PLUGIN_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function makeTempDir(prefix = 'fish-taste-test-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix))
}

function assertStrictSchema(schema, where = 'schema') {
  assert.ok(schema && typeof schema === 'object', `${where} 必须是对象`)
  assert.notEqual(schema.type, 'integer', `${where} 不应使用 integer`)

  if (schema.type === 'object') {
    assert.equal(schema.additionalProperties, false, `${where} 必须显式设置 additionalProperties: false`)
    for (const [key, sub] of Object.entries(schema.properties || {})) {
      assert.match(key, /^[a-zA-Z0-9_.-]{1,64}$/, `${where} 属性键 "${key}" 必须符合英文标识符规范`)
      assertStrictSchema(sub, `${where}.properties.${key}`)
    }
  }
  if (schema.type === 'array' && schema.items) {
    assertStrictSchema(schema.items, `${where}.items`)
  }
  if (Array.isArray(schema.anyOf)) {
    schema.anyOf.forEach((branch, idx) => assertStrictSchema(branch, `${where}.anyOf[${idx}]`))
  }
}

function mountTools(options = {}) {
  const tools = new Map()
  for (const def of createToolDefinitions(options)) {
    tools.set(def.name, def)
  }
  return tools
}

test('1. 包清单、显示资源、DETAIL 与 7 工具兼容性声明全部合规', () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(PLUGIN_ROOT, 'package.json'), 'utf8'))
  assert.equal(pkg.name, '@local/fish-taste')
  assert.equal(pkg.type, 'module')
  assert.equal(pkg.icon, './icon.svg')
  assert.equal(pkg.engines?.dsh, '^0.2.3-alpha.2')
  assert.deepEqual(pkg.dsh?.bundle?.patch, ['./cordis.patch.yml'])
  assert.equal(pkg.exports?.['./docs/*'], './docs/*')

  for (const rel of [
    'index.js',
    'lib/store.js',
    'lib/menu.js',
    'lib/cook.js',
    'cordis.patch.yml',
    'surfcore.compat.json',
    'locale/zh.json',
    'locale/en.json',
    'icon.svg',
    'docs/DETAIL.md',
    'docs/feature.svg',
    'README.md',
  ]) {
    assert.ok(fs.existsSync(path.join(PLUGIN_ROOT, rel)), `缺少文件：${rel}`)
  }

  const iconStat = fs.statSync(path.join(PLUGIN_ROOT, 'icon.svg'))
  assert.ok(iconStat.size > 0 && iconStat.size <= 256 * 1024)
  const featureSvg = fs.readFileSync(path.join(PLUGIN_ROOT, 'docs/feature.svg'), 'utf8')
  assert.ok(featureSvg.includes('640') && featureSvg.includes('300'))

  const detailLines = fs.readFileSync(path.join(PLUGIN_ROOT, 'docs/DETAIL.md'), 'utf8')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
  assert.ok(detailLines.length >= 2 && detailLines[0].includes('feature.svg'))

  const compat = JSON.parse(fs.readFileSync(path.join(PLUGIN_ROOT, 'surfcore.compat.json'), 'utf8'))
  assert.deepEqual(
    compat.tools.map((t) => t.name),
    ['taste_menu', 'taste_cook', 'taste_eat', 'taste_share', 'taste_recall', 'taste_stats', 'taste_recipe'],
  )
})

test('2. 64 道家庭区间菜谱完整性：0 商业词、区间合法、无参按时段多分类均衡、6 维 craving（含 bitter）均命中', () => {
  assert.equal(MENU_CATEGORIES.length, 7)
  assert.equal(HOME_MENU.length, 64)

  const ids = new Set()
  const names = new Set()
  const forbiddenCommercialRe = /[￥¥]|价格|元\/|店铺|外卖|下单|配送/

  for (const item of HOME_MENU) {
    assert.ok(item.id && !ids.has(item.id))
    assert.ok(item.name && !names.has(item.name))
    ids.add(item.id)
    names.add(item.name)

    assert.ok(['cook', 'brew', 'fresh'].includes(item.prepType))
    if (item.prepType === 'cook') {
      assert.ok(['low', 'medium', 'high'].includes(item.idealHeat))
    } else {
      assert.equal(item.idealHeat, null)
    }
    assert.ok(Array.isArray(item.variants) && item.variants.length >= 2, `${item.name} 至少含 2 个做法分支`)

    for (const field of ['scene', 'temp', 'texture', 'aroma', 'notes']) {
      assert.ok(typeof item[field] === 'string' && item[field].trim().length > 0)
      assert.equal(forbiddenCommercialRe.test(item[field]), false)
    }

    const entries = Object.entries(item.tasteRange || {})
    assert.ok(entries.length > 0)
    for (const [, pair] of entries) {
      assert.ok(Array.isArray(pair) && pair.length === 2)
      assert.ok(pair[0] >= 0 && pair[1] <= 5 && pair[0] <= pair[1])
    }
  }

  // 验证 6 个维度 craving 均有命中（重点确认 bitter 不再为 0）
  for (const dim of ['sour', 'sweet', 'bitter', 'spicy', 'salty', 'umami']) {
    const res = browseMenu({ craving: dim, limit: 64 })
    assert.ok(res.totalMatched > 0, `craving=${dim} 命中数不能为 0`)
  }

  // 验证无参浏览在晚饭时段不会只出早餐，应跨多分类均衡返回
  const eveningMenu = browseMenu({}, { now: new Date('2026-12-07T19:00:00+08:00') })
  const cats = new Set(eveningMenu.dishes.map((d) => d.category))
  assert.ok(cats.size >= 4, `无参默认浏览应跨多分类均衡输出，实际分类: ${[...cats].join(',')}`)
  assert.equal(eveningMenu.dishes[0].category, 'home_dish')
})

test('3. 7 工具 Schema 严格合法，支持 effect 卸载清理、无 effect 降级与注册异常回滚', () => {
  const dir = makeTempDir()
  try {
    assert.equal(pluginName, 'fish-taste')
    const activeTools = new Set()
    const cleanups = []
    apply(
      {
        inject(deps, cb) {
          assert.deepEqual(deps, ['tools'])
          cb({
            tools: {
              register(def) {
                assertStrictSchema(def.parameters, `${def.name}.parameters`)
                assertStrictSchema(def.output.schema, `${def.name}.output.schema`)
                const rendered = def.output.render({}, { ok: true })
                assert.equal(JSON.parse(rendered[0].text).ok, true)
                activeTools.add(def.name)
                return () => activeTools.delete(def.name)
              },
            },
            effect(fn) {
              cleanups.push(fn())
            },
          })
        },
      },
      { dataDir: dir },
    )
    assert.deepEqual(
      [...activeTools],
      ['taste_menu', 'taste_cook', 'taste_eat', 'taste_share', 'taste_recall', 'taste_stats', 'taste_recipe'],
    )
    cleanups.forEach((dispose) => dispose())
    assert.equal(activeTools.size, 0)

    const fallbackTools = []
    apply({ inject: (_d, cb) => cb({ tools: { register: (def) => fallbackTools.push(def.name) } }) }, { dataDir: dir })
    assert.equal(fallbackTools.length, 7)

    const rolledBack = []
    let count = 0
    assert.throws(
      () =>
        apply(
          {
            inject(_d, cb) {
              cb({
                tools: {
                  register(def) {
                    count += 1
                    if (count === 3) throw new Error('模拟注册失败')
                    return () => rolledBack.push(def.name)
                  },
                },
              })
            },
          },
          { dataDir: dir },
        ),
      /模拟注册失败/,
    )
    assert.deepEqual(rolledBack, ['taste_cook', 'taste_menu'])
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

test('4. 双人做菜波动（taste_cook）、熟练度成长与私房菜热扩展（taste_recipe）', async () => {
  const dir = makeTempDir()
  try {
    // 4a. 确定性 rng 覆盖：小翻车但能吃（fish 新手 + 错误火候 + pantry + 低 rng）
    const toolsLow = mountTools({ dataDir: dir, rng: () => 0.05 })
    const flopRes = await toolsLow.get('taste_cook').execute({
      food: '青椒土豆丝',
      chef: 'fish',
      heat: 'low',
      ingredient: 'pantry',
      seasoning: 'heavy',
      extra: '多抓了一把青椒',
    })
    assert.equal(flopRes.ok, true)
    assert.equal(flopRes.plate.outcome, '小翻车但能吃')
    assert.equal(flopRes.plate.chef, 'fish')
    assert.equal(flopRes.plate.mastery.timesCooked, 1)
    assert.equal(flopRes.plate.mastery.level, '新手初试')
    assert.ok(flopRes.plate.texture.includes('偏软'))
    assert.ok(flopRes.plate.kitchenMoment.includes('多抓了一把青椒'))
    // taste_cook 绝对不写入 taste.jsonl
    assert.equal(fs.existsSync(path.join(dir, 'taste.jsonl')), false)

    // 4b. together 一起做 + 对火候 + fresh + 高 rng → 惊艳刚好
    const toolsHigh = mountTools({ dataDir: dir, rng: () => 0.95 })
    const coopRes = await toolsHigh.get('taste_cook').execute({
      food: '西红柿炒鸡蛋',
      chef: 'together',
      heat: 'medium',
      ingredient: 'fresh',
      seasoning: 'sweet',
    })
    assert.equal(coopRes.ok, true)
    assert.equal(coopRes.plate.food, '番茄炒蛋')
    assert.equal(coopRes.plate.outcome, '惊艳刚好')
    assert.equal(coopRes.plate.chef, 'together')
    assert.ok(coopRes.plate.estimatedTaste.sweet >= 2)

    // 4c. owner 爸爸下厨 + 连续下厨升级熟练度到 渐渐顺手(>=3) / 家里拿手菜(>=6)
    const ownerRes = await toolsHigh.get('taste_cook').execute({ food: '番茄炒蛋', chef: 'owner' })
    assert.equal(ownerRes.ok, true)
    assert.equal(ownerRes.plate.chef, 'owner')
    assert.equal(ownerRes.plate.mastery.timesCooked, 2)
    for (let i = 0; i < 4; i += 1) {
      await toolsHigh.get('taste_cook').execute({ food: '番茄炒蛋', chef: 'fish' })
    }
    const state = readKitchenState({ dataDir: dir })
    assert.equal(state.mastery['番茄炒蛋'].timesCooked, 6)
    const masterRes = await toolsHigh.get('taste_cook').execute({ food: '番茄炒蛋', chef: 'fish' })
    assert.equal(masterRes.plate.mastery.level, '家里拿手菜')

    // 4d. 菜单外自由菜品也能下厨
    const freeCook = await toolsHigh.get('taste_cook').execute({
      food: '奶奶秘制腌萝卜',
      chef: 'owner',
      seasoning: 'sour',
    })
    assert.equal(freeCook.ok, true)
    assert.equal(freeCook.plate.matchedMenu, false)
    assert.equal(freeCook.plate.estimatedTaste.sour, 2.5)

    // 4e. taste_recipe 添加新菜、覆写内置菜、删除恢复内置菜（热生效）
    const addCustom = await toolsHigh.get('taste_recipe').execute({
      action: 'add',
      name: '爸爸的紫苏煎黄瓜',
      category: 'home_dish',
      prepType: 'cook',
      idealHeat: 'medium',
      tasteRange: { salty: [2, 3], umami: [3, 4] },
      variants: ['紫苏叶切碎焖香版'],
    })
    assert.equal(addCustom.ok, true)
    assert.equal(addCustom.replacedBuiltin, false)
    assert.equal(findDishByName('爸爸的紫苏煎黄瓜', { dataDir: dir })?.source, 'custom')

    const overrideBuiltin = await toolsHigh.get('taste_recipe').execute({
      action: 'add',
      name: '番茄炒蛋',
      category: 'home_dish',
      tasteRange: { sour: [1, 2], sweet: [3, 4.5] },
      notes: '家里习惯偏甜口版本',
    })
    assert.equal(overrideBuiltin.ok, true)
    assert.equal(overrideBuiltin.replacedBuiltin, true)
    assert.equal(findDishByName('番茄炒蛋', { dataDir: dir })?.notes, '家里习惯偏甜口版本')

    const listRes = await toolsHigh.get('taste_recipe').execute({ action: 'list' })
    assert.equal(listRes.count, 2)

    const rmRes = await toolsHigh.get('taste_recipe').execute({ action: 'remove', name: '番茄炒蛋' })
    assert.equal(rmRes.ok, true)
    assert.equal(rmRes.removed, true)
    assert.equal(rmRes.restoredBuiltin, true)
    assert.equal(findDishByName('番茄炒蛋', { dataDir: dir })?.source, 'builtin')
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

test('5. 第一项别名归并 + 第二项零回归同菜异味（variation + recall note）+ 全边界检验', async () => {
  const dir = makeTempDir()
  const prevDshHome = process.env.DSH_HOME
  try {
    process.env.DSH_HOME = path.join(dir, 'custom-dsh-home')
    assert.equal(resolveDataDir(), path.join(dir, 'custom-dsh-home', 'fish-taste'))

    const tools = mountTools({ dataDir: dir, dedupWindowMs: 15000 })

    // 别名「西红柿炒鸡蛋」与标准名「番茄炒蛋」入库后统计归并、互查可命中
    const eatAlias = await tools.get('taste_eat').execute({
      food: '西红柿炒鸡蛋',
      chef: 'together',
      variation: '中火多放糖、刚出锅',
      text: '今天和爸爸一起做的甜口番茄炒蛋，特别下饭。',
      taste: { sour: 2, sweet: 3.5, umami: 4 },
      importance: true,
    })
    assert.equal(eatAlias.ok, true)
    assert.equal(eatAlias.entry.canonicalFood, '番茄炒蛋')
    assert.equal(eatAlias.entry.chef, 'together')
    assert.equal(eatAlias.dishRef.name, '番茄炒蛋')
    assert.ok(eatAlias.memoryHint.includes('memory_card_append'))

    // 第二项：爸爸分享同一道菜，但因做法/食材不同味道完全不同（不触发防抖，完整共存）
    const share1 = await tools.get('taste_share').execute({
      food: '番茄炒蛋',
      variation: '单位食堂咸鲜不放糖版本',
      description: '爸爸中午吃的番茄炒蛋完全没放糖，偏咸带一点蒜香。',
      taste: { salty: 3.5, sour: 1.5 },
    })
    assert.equal(share1.ok, true)
    assert.equal(share1.entry.source, 'owner')

    const share2 = await tools.get('taste_share').execute({
      food: '番茄炒蛋',
      variation: '晚饭用熟透老番茄做的',
      description: '晚上换了很熟的番茄，不用放糖就很酸甜浓稠。',
      taste: { sour: 3.5, sweet: 2.5 },
    })
    assert.equal(share2.ok, true)
    assert.equal(share2.deduplicated, false)

    // recall 查“番茄”命中全部 3 条（含别名“西红柿炒鸡蛋”），且附带同名异味不冲突 note
    const recallMulti = await tools.get('taste_recall').execute({ query: '番茄' })
    assert.equal(recallMulti.totalMatched, 3)
    assert.ok(typeof recallMulti.note === 'string' && recallMulti.note.includes('不'))

    // 按 chef 筛选
    const recallTogether = await tools.get('taste_recall').execute({ chef: 'together' })
    assert.equal(recallTogether.totalMatched, 1)
    assert.equal(recallTogether.entries[0].food, '西红柿炒鸡蛋')

    // taste_stats 将“西红柿炒鸡蛋”与两次“番茄炒蛋”归并为 1 道菜计 3 次
    const stats = await tools.get('taste_stats').execute({ topN: 5 })
    assert.equal(stats.total, 3)
    assert.deepEqual(stats.bySource, { self: 1, owner: 2 })
    assert.equal(stats.uniqueFoods, 1)
    assert.equal(stats.topFoods[0].food, '番茄炒蛋')
    assert.equal(stats.topFoods[0].count, 3)

    // 验证日期、UTC 跨日、坏行转存、截断与删目录清零
    assert.equal(isValidDateStr('2026-12-07'), true)
    assert.equal(isValidDateStr('2026-02-31'), false)
    assert.deepEqual(normalizeTaste({ 甜: 4.5, 酸: -2 }), { sweet: 4.5, sour: 0 })

    const utcDate = new Date('2026-12-05T20:00:00.000Z')
    const pad = (n) => String(n).padStart(2, '0')
    const expectedLocalDay = `${utcDate.getFullYear()}-${pad(utcDate.getMonth() + 1)}-${pad(utcDate.getDate())}`
    fs.appendFileSync(
      path.join(dir, 'taste.jsonl'),
      JSON.stringify({
        id: 'ts_utc_test',
        at: '2026-12-05T20:00:00.000Z',
        source: 'self',
        food: '夜宵关东煮',
        text: '萝卜很入味',
        importance: false,
      }) + '\n',
      'utf8',
    )
    const utcRecall = recallRecords({ since: expectedLocalDay, until: expectedLocalDay }, { dataDir: dir })
    assert.ok(utcRecall.entries.some((e) => e.id === 'ts_utc_test'))

    fs.appendFileSync(path.join(dir, 'taste.jsonl'), '{corrupt-line\n', 'utf8')
    const trimmed = appendRecord(
      { source: 'self', food: '抹茶冰淇淋', variation: 'v'.repeat(130), text: '清甜不腻' },
      { dataDir: dir, maxEntries: 3, dedupWindowMs: 0 },
    )
    assert.equal(trimmed.totalCount, 3)
    assert.equal(trimmed.truncated, true)
    assert.ok(trimmed.truncatedFields.includes('variation'))
    assert.ok(fs.readFileSync(path.join(dir, 'taste.corrupt.log'), 'utf8').includes('{corrupt-line'))

    fs.rmSync(dir, { recursive: true, force: true })
    const wiped = await tools.get('taste_recall').execute({})
    assert.equal(wiped.ok, true)
    assert.deepEqual(wiped.entries, [])
  } finally {
    if (prevDshHome === undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME = prevDshHome
    fs.rmSync(dir, { recursive: true, force: true })
  }
})
