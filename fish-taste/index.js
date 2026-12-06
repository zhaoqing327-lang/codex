import { appendRecord, computeStats, recallRecords } from './lib/store.js'
import {
  browseMenu,
  findDishByName,
  listCustomDishes,
  MENU_CATEGORIES,
  removeCustomDish,
  saveCustomDish,
} from './lib/menu.js'
import { cookDish } from './lib/cook.js'

export const name = 'fish-taste'

const TASTE_PARAM_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  description: '六维口味评分（0–5，可选，只填真正尝出来的维度，不要编造）',
  properties: {
    sour: { type: 'number', description: '酸度（0–5）' },
    sweet: { type: 'number', description: '甜度（0–5）' },
    bitter: { type: 'number', description: '苦度（0–5）' },
    spicy: { type: 'number', description: '辣度（0–5）' },
    salty: { type: 'number', description: '咸度（0–5）' },
    umami: { type: 'number', description: '鲜度（0–5）' },
  },
}

const TASTE_RANGE_PARAM_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  description: '各维度风味合理区间（例如 { "sweet": [1, 3], "sour": [2, 4] }，每维传两个 0–5 数字或单值）',
  properties: {
    sour: { type: 'array', items: { type: 'number' }, description: '酸度区间 [min, max]' },
    sweet: { type: 'array', items: { type: 'number' }, description: '甜度区间 [min, max]' },
    bitter: { type: 'array', items: { type: 'number' }, description: '苦度区间 [min, max]' },
    spicy: { type: 'array', items: { type: 'number' }, description: '辣度区间 [min, max]' },
    salty: { type: 'array', items: { type: 'number' }, description: '咸度区间 [min, max]' },
    umami: { type: 'array', items: { type: 'number' }, description: '鲜度区间 [min, max]' },
  },
}

const TASTE_OUT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    sour: { type: 'number' },
    sweet: { type: 'number' },
    bitter: { type: 'number' },
    spicy: { type: 'number' },
    salty: { type: 'number' },
    umami: { type: 'number' },
  },
}

const TASTE_RANGE_OUT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    sour: { type: 'array', items: { type: 'number' } },
    sweet: { type: 'array', items: { type: 'number' } },
    bitter: { type: 'array', items: { type: 'number' } },
    spicy: { type: 'array', items: { type: 'number' } },
    salty: { type: 'array', items: { type: 'number' } },
    umami: { type: 'array', items: { type: 'number' } },
  },
}

const DISH_REF_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    name: { type: 'string' },
    category: { type: 'string' },
    categoryLabel: { type: 'string' },
    prepType: { type: 'string', enum: ['cook', 'brew', 'fresh'] },
    idealHeat: { anyOf: [{ type: 'string', enum: ['low', 'medium', 'high'] }, { type: 'null' }] },
    scene: { type: 'string' },
    temp: { type: 'string' },
    texture: { type: 'string' },
    tasteRange: TASTE_RANGE_OUT_SCHEMA,
    aroma: { type: 'string' },
    notes: { type: 'string' },
    variants: { type: 'array', items: { type: 'string' } },
    source: { type: 'string', enum: ['builtin', 'custom'] },
  },
  required: [
    'name',
    'category',
    'categoryLabel',
    'prepType',
    'idealHeat',
    'scene',
    'temp',
    'texture',
    'tasteRange',
    'aroma',
    'notes',
    'variants',
    'source',
  ],
}

const ENTRY_OUT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    id: { type: 'string' },
    at: { type: 'string' },
    source: { type: 'string', enum: ['self', 'owner'] },
    food: { type: 'string' },
    canonicalFood: { type: 'string' },
    shop: { type: 'string' },
    scene: { type: 'string' },
    chef: { type: 'string', enum: ['fish', 'owner', 'together'] },
    variation: { type: 'string' },
    taste: TASTE_OUT_SCHEMA,
    temp: { type: 'string' },
    texture: { type: 'string' },
    text: { type: 'string' },
    mood: { type: 'string' },
    importance: { type: 'boolean' },
  },
  required: ['id', 'at', 'source', 'food', 'importance'],
}

const MEMORY_HINT = '这条你标了重要，如果觉得值得长期放进档案，可以顺手用小本子（memory_card_append / diary_append）记一笔。'

function renderJson(_args, value) {
  return [{ type: 'text', text: JSON.stringify(value ?? { ok: false, error: 'empty' }) }]
}

const MENU_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      totalMenuCount: { type: 'number' },
      categories: {
        type: 'array',
        items: {
          type: 'object',
          additionalProperties: false,
          properties: {
            id: { type: 'string' },
            label: { type: 'string' },
            desc: { type: 'string' },
            count: { type: 'number' },
          },
          required: ['id', 'label', 'desc', 'count'],
        },
      },
      totalMatched: { type: 'number' },
      returned: { type: 'number' },
      dishes: { type: 'array', items: DISH_REF_SCHEMA },
    },
    required: ['ok'],
  },
  render: renderJson,
}

const COOK_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      plate: {
        type: 'object',
        additionalProperties: false,
        properties: {
          food: { type: 'string' },
          matchedMenu: { type: 'boolean' },
          prepType: { type: 'string', enum: ['cook', 'brew', 'fresh'] },
          chef: { type: 'string', enum: ['fish', 'owner', 'together'] },
          chefLabel: { type: 'string' },
          mastery: {
            type: 'object',
            additionalProperties: false,
            properties: {
              timesCooked: { type: 'number' },
              level: { type: 'string' },
            },
            required: ['timesCooked', 'level'],
          },
          outcome: { type: 'string' },
          estimatedTaste: TASTE_OUT_SCHEMA,
          temp: { type: 'string' },
          texture: { type: 'string' },
          aroma: { type: 'string' },
          kitchenMoment: { type: 'string' },
          suggestedVariation: { type: 'string' },
        },
        required: [
          'food',
          'matchedMenu',
          'prepType',
          'chef',
          'chefLabel',
          'mastery',
          'outcome',
          'estimatedTaste',
          'temp',
          'texture',
          'aroma',
          'kitchenMoment',
          'suggestedVariation',
        ],
      },
      hint: { type: 'string' },
    },
    required: ['ok'],
  },
  render: renderJson,
}

const WRITE_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      entry: ENTRY_OUT_SCHEMA,
      dishRef: DISH_REF_SCHEMA,
      totalCount: { type: 'number' },
      truncated: { type: 'boolean' },
      truncatedFields: { type: 'array', items: { type: 'string' } },
      deduplicated: { type: 'boolean' },
      memoryHint: { type: 'string' },
    },
    required: ['ok'],
  },
  render: renderJson,
}

const RECALL_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      totalMatched: { type: 'number' },
      returned: { type: 'number' },
      entries: { type: 'array', items: ENTRY_OUT_SCHEMA },
      skippedLines: { type: 'number' },
      appliedTasteFilter: {
        type: 'object',
        additionalProperties: false,
        properties: {
          dim: { type: 'string' },
          minScore: { type: 'number' },
        },
        required: ['dim', 'minScore'],
      },
      note: { type: 'string' },
    },
    required: ['ok'],
  },
  render: renderJson,
}

const STATS_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      total: { type: 'number' },
      bySource: {
        type: 'object',
        additionalProperties: false,
        properties: {
          self: { type: 'number' },
          owner: { type: 'number' },
        },
        required: ['self', 'owner'],
      },
      uniqueFoods: { type: 'number' },
      topFoods: {
        type: 'array',
        items: {
          type: 'object',
          additionalProperties: false,
          properties: {
            food: { type: 'string' },
            count: { type: 'number' },
            lastAt: { type: 'string' },
          },
          required: ['food', 'count', 'lastAt'],
        },
      },
      averageTaste: TASTE_OUT_SCHEMA,
      lastEaten: { anyOf: [ENTRY_OUT_SCHEMA, { type: 'null' }] },
      daysSinceLastEaten: { anyOf: [{ type: 'number' }, { type: 'null' }] },
      importantCount: { type: 'number' },
      skippedLines: { type: 'number' },
    },
    required: ['ok'],
  },
  render: renderJson,
}

const RECIPE_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    properties: {
      ok: { type: 'boolean' },
      error: { type: 'string' },
      action: { type: 'string', enum: ['list', 'add', 'remove'] },
      count: { type: 'number' },
      corrupt: { type: 'boolean' },
      dishes: { type: 'array', items: DISH_REF_SCHEMA },
      saved: DISH_REF_SCHEMA,
      replacedBuiltin: { type: 'boolean' },
      totalCustomCount: { type: 'number' },
      removed: { type: 'boolean' },
      restoredBuiltin: { type: 'boolean' },
    },
    required: ['ok'],
  },
  render: renderJson,
}

function asObj(args) {
  return args && typeof args === 'object' && !Array.isArray(args) ? args : {}
}

/**
 * 构建 7 个味觉工具定义（支持通过 options 覆盖存储路径与随机源以便测试）。
 */
export function createToolDefinitions(options = {}) {
  const storeOpts = {
    ...(typeof options.dataDir === 'string' && options.dataDir.trim() ? { dataDir: options.dataDir.trim() } : {}),
    ...(Number.isInteger(options.maxEntries) ? { maxEntries: options.maxEntries } : {}),
    ...(typeof options.dedupWindowMs === 'number' ? { dedupWindowMs: options.dedupWindowMs } : {}),
    ...(options.now instanceof Date ? { now: options.now } : {}),
    ...(typeof options.rng === 'function' ? { rng: options.rng } : {}),
  }

  return [
    {
      name: 'taste_menu',
      description:
        '家庭点菜菜单（内置 64 道家常食物 + 家里自定义私房菜，无商业店铺）：想自己或和爸爸一起做饭吃时，先看看家里今天有什么可吃的。' +
        '无参调用按当前时段跨多分类均衡推荐，也支持按居家分类、嘴馋口味、关键词或随机翻菜挑选，返回风味区间（tasteRange）与常见居家做法分支（variants）。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          category: {
            type: 'string',
            enum: ['all', ...MENU_CATEGORIES.map((c) => c.id)],
            description: '居家分类：all（全部）、breakfast（家常早餐）、home_dish（家常热菜）、soup（热汤炖煮）、noodle_rice（面饭主食）、night_snack（居家夜宵）、drink_fruit（水果茶饮）、dessert_snack（居家甜点小食）',
          },
          craving: {
            type: 'string',
            enum: ['sour', 'sweet', 'bitter', 'spicy', 'salty', 'umami'],
            description: '按嘴馋口味挑选（该风味区间上限 >= 2.5 分的菜品）',
          },
          keyword: { type: 'string', description: '按菜名、别名、做法分支或香气搜索（支持空格分词）' },
          random: { type: 'boolean', description: '是否随机翻几道看看（默认 false）' },
          limit: { type: 'number', description: '最多返回几道菜（默认 8）' },
        },
        required: [],
      },
      output: MENU_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const res = browseMenu(
            {
              category: a.category,
              craving: a.craving,
              keyword: a.keyword,
              random: a.random === true,
              limit: a.limit,
            },
            storeOpts,
          )
          return { ok: true, ...res }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_cook',
      description:
        '在家里厨房做菜/备餐互动（不直接写入长期味觉账本）：支持选择下厨人（fish 鱼鱼掌勺 / owner 爸爸下厨 / together 一起做）、火候、调味手劲、食材新鲜度与小加料。' +
        '根据菜谱风味区间与熟练度模拟真实的厨房起伏（惊艳刚好 / 家常稳妥 / 有点小起伏 / 小翻车但能吃），返回端上桌的客观成品状态 plate；尝过后再调用 taste_eat 写下你自己的真实评价。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          food: { type: 'string', description: '要做或要准备的食物名（必填，支持内置菜单、私房菜或任意家常菜）' },
          chef: {
            type: 'string',
            enum: ['fish', 'owner', 'together'],
            description: '下厨人：fish（鱼鱼自己做，默认）、owner（爸爸在家做给鱼鱼吃）、together（爸爸和鱼鱼一起做）',
          },
          style: { type: 'string', description: '偏好的做法或流派，如“北方咸鲜版”“少糖浓汁”（可选）' },
          heat: {
            type: 'string',
            enum: ['low', 'medium', 'high'],
            description: '火候：low（小火慢炖）、medium（中火稳妥）、high（大火快炒）（可选）',
          },
          seasoning: {
            type: 'string',
            enum: ['light', 'normal', 'heavy', 'sweet', 'spicy', 'sour'],
            description: '调味手劲：light（清淡）、normal（常规）、heavy（偏重口）、sweet（多糖）、spicy（加辣）、sour（多醋）',
          },
          ingredient: {
            type: 'string',
            enum: ['fresh', 'normal', 'pantry'],
            description: '食材状态：fresh（当季新鲜）、normal（日常常备）、pantry（冰箱清库存）',
          },
          extra: { type: 'string', description: '顺手加的小配料，如“多打了一个蛋”“撒了一撮葱花”（可选）' },
        },
        required: ['food'],
      },
      output: COOK_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const res = cookDish(
            {
              food: a.food,
              chef: a.chef,
              style: a.style,
              heat: a.heat,
              seasoning: a.seasoning,
              ingredient: a.ingredient,
              extra: a.extra,
            },
            storeOpts,
          )
          return { ok: true, ...res }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_eat',
      description:
        '你自己“吃一口”并记录这次真实的味觉体验（source=self）。' +
        '既可以接在 taste_menu → taste_cook 之后写下这次下厨尝到的真实感受（带入 chef 与 variation），也可以直接吃水果/零食或家里现做的任何菜；' +
        '若命中菜谱会返回区间底料 dishRef 并自动归并别名，但插件绝不替你编造评价或评分。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          food: { type: 'string', description: '吃到的食物名称（必填，不超过 60 字）' },
          text: { type: 'string', description: '你自己真实的感官描述与口味评价（可选，不超过 400 字）' },
          chef: {
            type: 'string',
            enum: ['fish', 'owner', 'together'],
            description: '是谁做的这顿（可选：fish / owner / together）',
          },
          variation: {
            type: 'string',
            description: '本次做法、火候、食材或冷热状态变因（如“中火多放糖、刚出锅微烫”，可选，不超过 120 字）',
          },
          scene: { type: 'string', description: '居家吃饭场景，如家里晚饭、清晨餐桌、深夜厨房、客厅茶几（可选）' },
          shop: { type: 'string', description: '可选备注地点（家里吃饭不用填；偶尔外食再写）' },
          taste: TASTE_PARAM_SCHEMA,
          temp: { type: 'string', description: '温度感受，如滚烫、温热、冰凉（可选）' },
          texture: { type: 'string', description: '口感质地，如外酥里嫩、软糯弹牙（可选）' },
          mood: { type: 'string', description: '吃的时候的心情（可选）' },
          importance: { type: 'boolean', description: '是否特别值得记住（默认 false）' },
        },
        required: ['food'],
      },
      output: WRITE_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const dishRef = findDishByName(a.food, storeOpts)
          const res = appendRecord(
            {
              source: 'self',
              food: a.food,
              canonicalFood: dishRef?.name,
              text: a.text,
              chef: a.chef,
              variation: a.variation,
              shop: a.shop,
              scene: a.scene,
              taste: a.taste,
              temp: a.temp,
              texture: a.texture,
              mood: a.mood,
              importance: a.importance === true,
            },
            storeOpts,
          )
          return {
            ok: true,
            entry: res.entry,
            ...(dishRef ? { dishRef } : {}),
            totalCount: res.totalCount,
            truncated: res.truncated,
            truncatedFields: res.truncatedFields,
            deduplicated: res.deduplicated,
            ...(res.entry.importance ? { memoryHint: MEMORY_HINT } : {}),
          }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_share',
      description:
        '收下爸爸（owner）分享给你的味道（source=owner），原样记录他描述的食物、本次烹饪/食材变因与口感，不篡改、不脑补未说出口的味道。' +
        '同名菜在不同次烹饪或不同食材状态下出现不同味道属于正常独立体验，不会覆盖或冲突。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          food: { type: 'string', description: '爸爸分享的食物名称（必填，不超过 60 字）' },
          description: { type: 'string', description: '爸爸描述的味道与体验原文（必填，不超过 400 字）' },
          variation: {
            type: 'string',
            description: '这次味道产生差异的具体原因，如“换了家店”“这次没放糖”“放凉了”（可选，不超过 120 字）',
          },
          scene: { type: 'string', description: '分享场景，比如爸爸外面吃到的、家里刚做的（可选）' },
          shop: { type: 'string', description: '地点或店名（可选）' },
          taste: TASTE_PARAM_SCHEMA,
          temp: { type: 'string', description: '温度感受（可选）' },
          texture: { type: 'string', description: '口感描述（可选）' },
          mood: { type: 'string', description: '当时的情绪或回应心情（可选）' },
          importance: { type: 'boolean', description: '是否特别值得记住（默认 false）' },
        },
        required: ['food', 'description'],
      },
      output: WRITE_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const dishRef = findDishByName(a.food, storeOpts)
          const res = appendRecord(
            {
              source: 'owner',
              food: a.food,
              canonicalFood: dishRef?.name,
              text: a.description,
              variation: a.variation,
              shop: a.shop,
              scene: a.scene,
              taste: a.taste,
              temp: a.temp,
              texture: a.texture,
              mood: a.mood,
              importance: a.importance === true,
            },
            storeOpts,
          )
          return {
            ok: true,
            entry: res.entry,
            totalCount: res.totalCount,
            truncated: res.truncated,
            truncatedFields: res.truncatedFields,
            deduplicated: res.deduplicated,
            ...(res.entry.importance ? { memoryHint: MEMORY_HINT } : {}),
          }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_recall',
      description:
        '回忆吃过的味道（按食物名/做法变因/描述关键词、来源、下厨人、口味维度、日期范围或重要度筛选）。' +
        '只返回真实记录；没有就返回空列表，绝不编造。同名食物的多条不同味道记录代表不同时间的真实体验，互不冲突。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          query: { type: 'string', description: '关键词（支持空格分词多词匹配食物/别名/做法变因/场景/描述/口感/心情）' },
          source: {
            type: 'string',
            enum: ['all', 'self', 'owner'],
            description: '来源筛选：all（全部）、self（自己体验）、owner（爸爸分享），默认 all',
          },
          chef: {
            type: 'string',
            enum: ['all', 'fish', 'owner', 'together'],
            description: '按当时下厨人筛选：all（全部）、fish、owner、together，默认 all',
          },
          tasteDim: {
            type: 'string',
            enum: ['sour', 'sweet', 'bitter', 'spicy', 'salty', 'umami'],
            description: '按口味维度筛选（需配合 minScore，默认筛选评分 >= 3）',
          },
          minScore: {
            type: 'number',
            description: '搭配 tasteDim 使用的最低分门槛（0–5，默认 3）',
          },
          since: { type: 'string', description: '起始日期 YYYY-MM-DD（含）' },
          until: { type: 'string', description: '结束日期 YYYY-MM-DD（含）' },
          onlyImportant: { type: 'boolean', description: '是否只看标为重要的记录（默认 false）' },
          limit: { type: 'number', description: '最多返回条数（1–50，默认 10）' },
        },
        required: [],
      },
      output: RECALL_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const res = recallRecords(
            {
              query: a.query,
              source: a.source,
              chef: a.chef,
              tasteDim: a.tasteDim,
              minScore: a.minScore,
              since: a.since,
              until: a.until,
              onlyImportant: a.onlyImportant === true,
              limit: a.limit,
            },
            storeOpts,
          )
          return { ok: true, ...res }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_stats',
      description: '查看味觉生活统计：总次数、自己吃与爸爸分享比例、最常吃的食物 Top N（别名自动归并）、六维平均口味、最近进食时间与间隔天数。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          topN: { type: 'number', description: '返回前几名常吃食物（1–20，默认 5）' },
        },
        required: [],
      },
      output: STATS_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          const stats = computeStats({ topN: a.topN }, storeOpts)
          return { ok: true, ...stats }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
    {
      name: 'taste_recipe',
      description:
        '扩展/管理家里私房菜谱（存在 ~/.dsh/fish-taste/custom-menu.json，立即生效，不损伤鱼鱼已有味觉记录与人设）：' +
        '支持列出当前私房菜（list）、添加或按家人口味覆写菜品（add）、以及移除私房菜（remove）。',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          action: {
            type: 'string',
            enum: ['list', 'add', 'remove'],
            description: '操作类型：list（查看自定义菜谱）、add（添加或覆写一道菜）、remove（移除自定义菜）',
          },
          name: { type: 'string', description: '菜品名称（add 与 remove 时必填，不超过 60 字）' },
          category: {
            type: 'string',
            enum: MENU_CATEGORIES.map((c) => c.id),
            description: '居家分类（add 时可选，默认 home_dish）',
          },
          prepType: {
            type: 'string',
            enum: ['cook', 'brew', 'fresh'],
            description: '制作方式：cook（下厨烹饪，默认）、brew（冲泡）、fresh（鲜食/现吃）',
          },
          idealHeat: {
            type: 'string',
            enum: ['low', 'medium', 'high'],
            description: '烹饪适配火候（prepType=cook 时有效，默认 medium）',
          },
          scene: { type: 'string', description: '常见居家场景，如“家里晚饭”（可选）' },
          temp: { type: 'string', description: '常规温度，如“热乎”“冰凉”（可选）' },
          texture: { type: 'string', description: '常规口感（可选）' },
          aroma: { type: 'string', description: '常规香气（可选）' },
          notes: { type: 'string', description: '家里做法或食材特点说明（可选）' },
          tasteRange: TASTE_RANGE_PARAM_SCHEMA,
          variants: { type: 'array', items: { type: 'string' }, description: '常见居家做法分支列表（可选）' },
          aliases: { type: 'array', items: { type: 'string' }, description: '常见别名列表（可选）' },
        },
        required: ['action'],
      },
      output: RECIPE_OUTPUT,
      async execute(args) {
        try {
          const a = asObj(args)
          if (a.action === 'list') {
            const res = listCustomDishes(storeOpts)
            return { ok: true, action: 'list', ...res }
          }
          if (a.action === 'add') {
            const res = saveCustomDish(
              {
                name: a.name,
                category: a.category,
                prepType: a.prepType,
                idealHeat: a.idealHeat,
                scene: a.scene,
                temp: a.temp,
                texture: a.texture,
                aroma: a.aroma,
                notes: a.notes,
                tasteRange: a.tasteRange,
                variants: a.variants,
                aliases: a.aliases,
              },
              storeOpts,
            )
            return { ok: true, action: 'add', ...res }
          }
          if (a.action === 'remove') {
            const res = removeCustomDish(a.name, storeOpts)
            return { ok: true, action: 'remove', ...res }
          }
          return { ok: false, error: `未知 action：${String(a.action)}` }
        } catch (err) {
          return { ok: false, error: err?.message || String(err) }
        }
      },
    },
  ]
}

export function apply(ctx, config = {}) {
  const cfg = config && typeof config === 'object' ? config : {}
  const defs = createToolDefinitions({
    dataDir: cfg.dataDir,
    maxEntries: cfg.maxEntries,
    dedupWindowMs: cfg.dedupWindowMs,
  })

  ctx.inject(['tools'], (toolsCtx) => {
    const tools = toolsCtx?.tools
    if (!tools || typeof tools.register !== 'function') return

    const registerAll = () => {
      const disposers = []
      try {
        for (const def of defs) {
          disposers.push(tools.register(def))
        }
      } catch (err) {
        for (let i = disposers.length - 1; i >= 0; i -= 1) {
          try { if (typeof disposers[i] === 'function') disposers[i]() } catch {}
        }
        throw err
      }
      return () => {
        for (let i = disposers.length - 1; i >= 0; i -= 1) {
          try { if (typeof disposers[i] === 'function') disposers[i]() } catch {}
        }
      }
    }

    if (typeof toolsCtx.effect === 'function') toolsCtx.effect(registerAll)
    else registerAll()
  })
}
