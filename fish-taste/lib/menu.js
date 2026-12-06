import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  normalizeText,
  resolveDataDir,
  TASTE_DIMENSIONS,
  writeTextAtomicWithRetry,
} from './store.js'

export const MENU_CATEGORIES = [
  { id: 'breakfast', label: '家常早餐', desc: '清晨餐桌上的热粥、面饼、豆浆与蛋奶' },
  { id: 'home_dish', label: '家常热菜', desc: '家里厨房常做的下饭菜与清炒小菜' },
  { id: 'soup', label: '热汤炖煮', desc: '小火慢炖的清汤、砂锅与暖胃炖菜' },
  { id: 'noodle_rice', label: '面饭主食', desc: '一碗热面、炒饭、水饺或煲仔饭' },
  { id: 'night_snack', label: '居家夜宵', desc: '深夜厨房或冰箱翻出来的热乎小食' },
  { id: 'drink_fruit', label: '水果茶饮', desc: '家里的应季鲜果、热茶与自制饮品' },
  { id: 'dessert_snack', label: '居家甜点小食', desc: '冰箱甜品、自烤点心与糖水小食' },
]

export const VALID_PREP_TYPES = ['cook', 'brew', 'fresh']
export const VALID_HEATS = ['low', 'medium', 'high']

const CATEGORY_MAP = new Map(MENU_CATEGORIES.map((c) => [c.id, c]))

function clamp1(n) {
  return Math.round(Math.min(5, Math.max(0, n)) * 10) / 10
}

function normalizeTasteRange(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  const out = {}
  for (const dim of TASTE_DIMENSIONS) {
    const val = raw[dim]
    if (Array.isArray(val) && val.length >= 2) {
      const a = Number(val[0])
      const b = Number(val[1])
      if (Number.isFinite(a) && Number.isFinite(b)) {
        const lo = clamp1(Math.min(a, b))
        const hi = clamp1(Math.max(a, b))
        out[dim] = [lo, hi]
      }
    } else if (typeof val === 'number' && Number.isFinite(val)) {
      const mid = clamp1(val)
      const lo = clamp1(mid - 0.5)
      const hi = clamp1(mid + 0.5)
      out[dim] = [lo, hi]
    }
  }
  return out
}

function dish(
  id,
  name,
  category,
  prepType,
  idealHeat,
  scene,
  temp,
  texture,
  tasteRange,
  aroma,
  notes,
  variants,
  aliases = [],
) {
  const cat = CATEGORY_MAP.get(category)
  if (!cat) throw new Error(`未知分类: ${category}`)
  return {
    id,
    name,
    aliases,
    category,
    categoryLabel: cat.label,
    prepType,
    idealHeat: prepType === 'cook' ? idealHeat : null,
    scene,
    temp,
    texture,
    tasteRange: normalizeTasteRange(tasteRange),
    aroma,
    notes,
    variants,
    source: 'builtin',
  }
}

export const HOME_MENU = [
  // ── 1. 家常早餐 (9) ──
  dish('scallion_egg_pancake', '葱花鸡蛋饼', 'breakfast', 'cook', 'medium', '清晨餐桌', '热乎', '边沿微脆、中间软韧', { salty: [1.5, 3], umami: [2, 3.5] }, '葱香混着煎蛋油香', '平底锅少油摊熟，卷着吃带家常麦香', ['少盐清淡版', '加火腿葱香厚蛋版'], ['鸡蛋灌饼', '葱花蛋饼']),
  dish('congee_salted_egg', '白粥配咸鸭蛋', 'breakfast', 'cook', 'low', '清晨餐桌', '温热', '米汤绵滑、蛋黄起沙', { salty: [2.5, 4.5], umami: [2, 3.5] }, '稻米清香配咸蛋黄油香', '白米慢熬出米油，配半颗流油咸鸭蛋', ['稠厚米油配整颗蛋黄', '稀白粥微咸清口'], ['白粥咸鸭蛋']),
  dish('soy_milk_youtiao', '热豆浆配油条', 'breakfast', 'cook', 'medium', '清晨餐桌', '热乎', '豆浆顺滑、油条外酥内空', { sweet: [0, 2.5], salty: [1, 2.5], umami: [1.5, 3] }, '黄豆焦香与油炸面香', '油条撕段泡进微甜热豆浆里吸饱汤汁', ['加糖热豆浆配酥油条', '无糖原味豆浆泡软油条'], ['豆浆油条']),
  dish('pork_wonton', '鲜肉小馄饨', 'breakfast', 'cook', 'medium', '清晨餐桌', '滚烫', '皮薄滑溜、肉馅细嫩', { salty: [2, 3.5], umami: [3, 4.5], spicy: [0, 1.5] }, '紫菜虾皮清汤混麻油香', '加葱花和少许白胡椒粉的清汤小馄饨', ['清汤少胡椒原味', '滴几滴辣油重香版'], ['小馄饨']),
  dish('steamed_sweet_potato_milk', '蒸红薯配热牛奶', 'breakfast', 'cook', 'low', '清晨餐桌', '温热', '薯肉绵密湿润、牛奶醇滑', { sweet: [2.5, 4.5] }, '蒸红薯焦糖蜜香与奶香', '黄心红薯蒸透后带自然蜜甜，配一杯热纯牛奶', ['蜜心流汁软薯', '粉面干香红薯配热奶'], ['蒸地瓜配牛奶']),
  dish('fried_egg_toast', '煎蛋吐司', 'breakfast', 'cook', 'medium', '清晨餐桌', '温热', '吐司微焦松软、煎蛋嫩滑', { salty: [1.5, 3], umami: [2, 3.5] }, '烤面包麦香和煎蛋黄油香', '两片烤吐司夹刚煎好的鸡蛋', ['半熟溏心蛋版', '全熟煎蛋夹芝士片'], ['煎蛋面包']),
  dish('millet_pumpkin_porridge', '小米南瓜粥', 'breakfast', 'cook', 'low', '清晨餐桌', '温热', '浓稠顺滑、带细软南瓜茸', { sweet: [1.5, 3.5] }, '小米香和南瓜清甜', '老南瓜切块同小米慢熬融进粥汤', ['原味清甜不加糖', '加几颗红枣更香甜'], ['南瓜小米粥']),
  dish('chive_egg_pocket', '韭菜鸡蛋馅饼', 'breakfast', 'cook', 'medium', '清晨餐桌', '热乎', '外皮烙得金黄酥薄、内馅松嫩', { salty: [2, 3.5], umami: [2.5, 4] }, '煎韭菜与熟鸡蛋浓香', '薄皮少油烙熟，咬开带一点鲜汁', ['皮薄酥脆刚出锅', '焖软一点的家常软皮版'], ['韭菜盒子']),
  dish('steamed_egg_minced_pork', '肉末蒸蛋', 'breakfast', 'cook', 'low', '清晨餐桌', '热乎', '蛋羹嫩滑、肉末细碎', { salty: [2, 3.5], umami: [3, 4.5] }, '酱油葱花热油激出的鲜香', '温水打蛋过筛蒸嫩，面上一勺炒香猪肉末', ['少酱油清鲜嫩滑版', '肉末炒得微焦浓香版'], ['肉末水蒸蛋']),

  // ── 2. 家常热菜 (11，含新增苦瓜炒蛋) ──
  dish('tomato_scrambled_eggs', '番茄炒蛋', 'home_dish', 'cook', 'medium', '家常正餐', '热乎', '鸡蛋蓬松吸汁、番茄软烂出沙', { sour: [1.5, 3.5], sweet: [0, 3.5], salty: [1.5, 3], umami: [2.5, 4] }, '茄汁酸香与炒蛋焦香', '熟透番茄炒出红汁裹着滑嫩炒蛋', ['北方咸鲜不放糖版', '江浙酸甜浓汁拌饭版'], ['西红柿炒鸡蛋', '西红柿炒蛋']),
  dish('shredded_potato_pepper', '青椒土豆丝', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '爽脆不绵、微带汁水', { sour: [0.5, 3], spicy: [0.5, 2.5], salty: [2, 3.5] }, '蒜片炝锅和青椒清香', '土豆丝泡水去淀粉后大火快炒，加少许醋提脆', ['大火爽脆微酸辣口', '火小一点偏绵软咸香口'], ['酸辣土豆丝', '青椒炒土豆丝']),
  dish('braised_pork_belly', '红烧肉', 'home_dish', 'cook', 'low', '家常正餐', '热乎', '肥而不腻、瘦肉酥烂', { sweet: [1.5, 4], salty: [2.5, 4], umami: [3, 4.5] }, '冰糖糖色配八角桂皮酱香', '五花肉切方块小火焖收汁，油亮红润', ['偏甜浓油赤酱版', '咸香干辣家常炖版'], ['家常红烧肉']),
  dish('sweet_sour_ribs', '糖醋排骨', 'home_dish', 'cook', 'medium', '家常正餐', '热乎', '外挂浓汁微粘、肉质紧实脱骨', { sour: [2.5, 4], sweet: [3, 4.5], salty: [1.5, 3], umami: [2.5, 3.5] }, '米醋与冰糖收汁酸甜焦香', '肋排煎香后加陈醋冰糖焖煮收浓，撒白芝麻', ['醋香突出解腻版', '焦糖甜口挂汁版'], ['糖醋小排']),
  dish('garlic_water_spinach', '蒜蓉空心菜', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '菜梗脆嫩、菜叶油润软滑', { salty: [1.5, 3], umami: [2, 3.5] }, '猛火拍蒜爆香与青菜清香', '简单清炒保持翠绿，蒜香足不涩口', ['蒜蓉清炒原味', '加点腐乳汁咸鲜版'], ['清炒空心菜']),
  dish('mapo_tofu', '麻婆豆腐', 'home_dish', 'cook', 'medium', '家常正餐', '滚烫', '豆腐嫩滑易碎、芡汁浓稠挂勺', { spicy: [2.5, 4.5], salty: [2.5, 4], umami: [3, 4] }, '豆瓣红油配现磨花椒麻香', '嫩豆腐加肉末与豆瓣酱烧透勾芡', ['家常微麻辣少油版', '重花椒热辣下饭版'], ['麻辣豆腐']),
  dish('cola_chicken_wings', '可乐鸡翅', 'home_dish', 'cook', 'medium', '家常正餐', '热乎', '鸡皮软糯微粘、翅肉嫩滑多汁', { sweet: [2.5, 4.5], salty: [2, 3.5], umami: [2.5, 3.5] }, '焦糖酱香混淡淡可乐甜香', '鸡中翅两面煎黄后倒可乐生抽收浓糖汁', ['蜜汁浓甜收干版', '加姜片多生抽微咸版'], ['可乐鸡中翅']),
  dish('yuxiang_pork_shreds', '鱼香肉丝', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '肉丝滑嫩、木耳脆、笋丝爽口', { sour: [2, 3.5], sweet: [2, 3.5], spicy: [1.5, 3.5], salty: [2.5, 3.5], umami: [3, 4] }, '泡椒姜蒜葱醋复合成香', '咸甜酸辣兼备的家常小炒', ['酸甜多一点温和版', '泡椒多一点开胃辣版'], ['鱼香肉丝盖饭']),
  dish('steamed_sea_bass', '清蒸鲈鱼', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '鱼肉雪白蒜瓣状、嫩滑鲜甜', { salty: [1.5, 3], umami: [3.5, 5] }, '姜葱热油淋蒸鱼豉油清鲜香', '整鱼清蒸不过火，鱼肉蘸底盘甜鲜豉油汁', ['清淡少豉油原鲜口', '葱油多淋一点浓香口'], ['葱油清蒸鲈鱼']),
  dish('broccoli_shrimp', '西蓝花炒虾仁', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '虾仁Q弹脆嫩、西蓝花爽脆挂汁', { salty: [1.5, 3], umami: [3, 4.5] }, '淡淡蒜香和海鲜清鲜味', '焯水西蓝花与去线虾仁快炒，清爽不油腻', ['少盐减脂清爽版', '勾薄芡浓郁挂汁版'], ['虾仁西蓝花']),
  dish('bitter_melon_eggs', '苦瓜炒蛋', 'home_dish', 'cook', 'high', '家常正餐', '热乎', '苦瓜脆中带软、鸡蛋吸味回甘', { bitter: [2.5, 4], salty: [1.5, 3], umami: [2, 3.5] }, '热油爆香豆豉蒜片混苦瓜青草香', '苦瓜去白瓤盐腌挤水后大火快炒，清苦回甘', ['盐杀水充分微苦回甘版', '切厚片原汁明显清苦版'], ['苦瓜煎蛋']),

  // ── 3. 热汤炖煮 (8) ──
  dish('corn_pork_rib_soup', '玉米排骨汤', 'soup', 'cook', 'low', '家常正餐', '滚烫', '汤清润不腻、排骨软嫩、玉米甜脆', { sweet: [1.5, 3], salty: [1.5, 2.5], umami: [3.5, 4.5] }, '甜玉米胡萝卜与骨汤清甜肉香', '少盐慢炖两小时，汤水清亮顺喉', ['清淡微甜少盐版', '炖得久一点骨香浓厚版'], ['玉米胡萝卜排骨汤']),
  dish('seaweed_egg_drop_soup', '紫菜蛋花汤', 'soup', 'cook', 'medium', '家常正餐', '滚烫', '蛋花薄软、紫菜滑润', { salty: [1.5, 3], umami: [2.5, 4] }, '紫菜海味混香油与白胡椒', '快手家常清汤，开锅淋蛋液出薄花', ['清淡鲜口版', '多加白胡椒暖胃版'], ['紫菜汤']),
  dish('winter_melon_meatball_soup', '冬瓜丸子汤', 'soup', 'cook', 'low', '家常正餐', '滚烫', '冬瓜半透明软烂、肉丸紧实弹牙', { salty: [1.5, 3], umami: [3, 4.5] }, '姜丝肉汤与冬瓜清爽草木香', '手打猪肉丸配去皮冬瓜片炖煮，清淡解腻', ['冬瓜脆一点微鲜版', '炖透冬瓜化口汤浓版'], ['冬瓜肉丸汤']),
  dish('tomato_beef_brisket_pot', '番茄牛腩煲', 'soup', 'cook', 'low', '家常正餐', '滚烫', '牛腩软烂带筋膜韧感、汤汁浓厚', { sour: [2, 3.5], sweet: [1.5, 3], salty: [2, 3.5], umami: [3.5, 5] }, '番茄炖融后的浓酸甜与牛肉脂香', '番茄炒酱后与牛腩土豆砂锅慢炖，汤汁拌饭浓稠', ['多放番茄偏酸开胃版', '偏咸浓肉汤挂汁版'], ['西红柿牛腩']),
  dish('yam_black_chicken_soup', '山药乌鸡汤', 'soup', 'cook', 'low', '家常正餐', '滚烫', '山药粉糯、鸡肉酥软、汤面微油', { salty: [1, 2.5], sweet: [0.5, 2], umami: [3.5, 5] }, '红枣枸杞与老鸡汤温和醇香', '铁棍山药滚刀块同乌鸡慢熬，温润不燥', ['少油清炖原味', '加红枣桂圆微甜滋补版'], ['山药鸡汤']),
  dish('mushroom_tofu_soup', '菌菇豆腐汤', 'soup', 'cook', 'low', '家常正餐', '滚烫', '菌菇韧滑、豆腐水嫩', { salty: [1.5, 2.5], umami: [3.5, 5] }, '香菇杏鲍菇煎香后的菌鲜', '多种鲜菇先微煎再冲热水炖嫩豆腐', ['纯菌菇清鲜版', '加鸡蛋煎汤奶白浓郁版'], ['鲜菇豆腐汤']),
  dish('pickled_cabbage_pork_pot', '酸菜白肉锅', 'soup', 'cook', 'low', '家常正餐', '滚烫', '酸菜脆爽、白肉薄片软滑不腻', { sour: [3, 4.5], salty: [2, 3.5], umami: [3, 4.5] }, '发酵酸菜开胃酸香与骨汤肉香', '酸菜丝与薄切五花肉、粉丝同炖，酸香解馋', ['东北酸爽脆口版', '多涮几次偏柔和暖胃版'], ['酸菜白肉炖粉条']),
  dish('radish_lamb_soup', '萝卜羊肉汤', 'soup', 'cook', 'low', '家常正餐', '滚烫', '白萝卜清甜化渣、羊肉软香不膻', { spicy: [0.5, 2], salty: [1.5, 3], umami: [3.5, 5] }, '白胡椒粉、香菜和羊汤暖香', '清汤慢炖羊腩与白萝卜，喝一口浑身暖起来', ['原味清汤多萝卜甘甜', '多撒白胡椒暖辣版'], ['白萝卜炖羊肉']),

  // ── 4. 面饭主食 (9) ──
  dish('yangchun_noodles', '阳春面', 'noodle_rice', 'cook', 'medium', '家常正餐', '滚烫', '细面柔韧顺滑、汤清味正', { salty: [1.5, 3], umami: [2.5, 4] }, '猪油酱油高汤和青蒜叶碎暖香', '素白细面卧在清澈鲜汤里，简单舒服', ['猪油葱花浓香版', '清淡少油素汤面'], ['清汤光面']),
  dish('tomato_egg_noodles', '西红柿鸡蛋面', 'noodle_rice', 'cook', 'medium', '家常正餐', '滚烫', '面条挂满番茄汁、蛋块松软', { sour: [1.5, 3.5], sweet: [0.5, 3], salty: [2, 3], umami: [2.5, 4] }, '热番茄鸡蛋卤浇面家常酸香', '番茄鸡蛋炒出厚汁再加水煮面，连汤带面吃完', ['酸爽多汁汤面版', '浓卤少汤拌面版'], ['番茄鸡蛋面']),
  dish('scallion_oil_noodles', '葱油拌面', 'noodle_rice', 'cook', 'medium', '家常正餐', '温热', '碱水面筋道弹牙、拌油润泽', { sweet: [0.5, 2.5], salty: [2.5, 4], umami: [2, 3.5] }, '小葱慢熬焦香配生抽老抽酱香', '现熬葱油拌进沥干面条里，香气直接扑鼻', ['葱熬焦香微甜海派版', '少糖咸鲜酱香版'], ['家常葱油面']),
  dish('egg_fried_rice', '蛋炒饭', 'noodle_rice', 'cook', 'high', '家常正餐', '热乎', '米饭粒粒分明干爽、碎蛋裹金', { salty: [1.5, 3], umami: [2, 3.5] }, '隔夜米饭铁锅焦香与葱花香', '家常金包银蛋炒饭，可配胡萝卜丁火腿粒', ['干爽锅气颗粒感版', '偏湿润软糯加酱油版'], ['葱花蛋炒饭']),
  dish('claypot_rice_sausage', '腊肠煲仔饭', 'noodle_rice', 'cook', 'low', '家常正餐', '滚烫', '上层米饭油润、锅底带脆锅巴', { sweet: [1, 3], salty: [2.5, 4], umami: [3, 4.5] }, '广式腊肠酒香油脂渗入豉油焦香', '砂锅焖熟后沿锅边淋一圈甜鲜煲仔酱油', ['锅巴厚实焦脆版', '少锅巴软香油润版'], ['广式腊肠饭']),
  dish('pork_cabbage_dumplings', '手工猪肉白菜水饺', 'noodle_rice', 'cook', 'medium', '家常正餐', '热乎', '饺子皮微韧有嚼劲、菜肉馅多汁', { salty: [2, 3.5], umami: [3, 4.5], sour: [0, 2.5] }, '白菜鲜汁混五花肉馅与蒜泥香醋', '手工擀皮白胖水饺，可蘸陈醋香油', ['不蘸醋原味鲜汁版', '蘸蒜泥辣油陈醋版'], ['猪肉白菜饺子']),
  dish('sesame_cold_noodles', '芝麻酱凉面', 'noodle_rice', 'cook', 'medium', '午后餐桌', '微凉', '过凉水面条爽滑劲道、麻酱浓稠', { sour: [1, 2.5], sweet: [0.5, 2], spicy: [0, 3], salty: [2, 3.5], umami: [2.5, 3.5] }, '烘培芝麻酱坚果香混黄瓜丝清香', '纯芝麻酱温水泄开加蒜水生抽陈醋，配脆黄瓜丝', ['醇厚麻酱不辣版', '加一勺油泼辣子重香版'], ['麻酱凉面']),
  dish('braised_beef_rice', '牛肉卤肉饭', 'noodle_rice', 'cook', 'low', '家常正餐', '热乎', '碎肉肥瘦相间软糯、卤汁浓稠', { sweet: [1.5, 3.5], salty: [2.5, 4], umami: [3, 4.5] }, '洋葱酥、八角与老抽慢炖浓厚卤香', '肉燥卤汁浇在白米饭上，可配半颗卤蛋', ['偏甜葱酥台式风味', '偏咸酱香家常卤汁版'], ['家常卤肉饭']),
  dish('seafood_geda_soup', '海鲜疙瘩汤', 'noodle_rice', 'cook', 'medium', '家常正餐', '滚烫', '小面疙瘩软滑有咬头、汤底稠润', { sour: [0.5, 2], salty: [1.5, 3], umami: [3.5, 5] }, '番茄底汤混鲜虾花蛤鲜香', '面粉拨成小颗粒下锅煮熟，甩进蛋花青菜碎', ['清汤少番茄突出海鲜鲜', '浓稠番茄酸鲜暖胃版'], ['番茄海鲜疙瘩汤']),

  // ── 5. 居家夜宵 (8) ──
  dish('instant_noodle_poached_egg', '煮泡面加荷包蛋', 'night_snack', 'cook', 'high', '深夜厨房', '滚烫', '泡面卷曲弹韧、溏心蛋黄流进汤', { spicy: [0.5, 3.5], salty: [2.5, 4.5], umami: [3, 4.5] }, '夜半锅气升腾的复合香料与煎蛋香', '加两片青菜和半熟荷包蛋，连汤喝都很暖', ['海鲜/鲜汤不辣版', '辣味调料包全放重口版'], ['煮泡面', '深夜煮泡面']),
  dish('roasted_sweet_potato', '烤红薯', 'night_snack', 'cook', 'low', '深夜厨房', '滚烫', '外皮微焦起皱、内里绵软如蜜泥', { sweet: [3, 5] }, '烤出焦糖蜜汁的浓郁甜香', '烤箱或空气炸锅慢烤到流糖汁，暖烘烘的', ['烤足火候流蜜糖心版', '略干粉糯带焦皮版'], ['烤地瓜']),
  dish('microwave_cheese_corn', '微波芝士玉米', 'night_snack', 'cook', 'medium', '深夜厨房', '热乎', '玉米粒脆甜爆汁、芝士拉丝绵密', { sweet: [2, 4], salty: [1.5, 3], umami: [2, 3.5] }, '甜玉米粒裹奶酪融化咸香奶味', '碗底玉米粒拌一点炼乳和马苏里拉碎叮两分钟', ['纯芝士咸香拉丝版', '加炼乳奶甜拉丝版'], ['芝士焗玉米']),
  dish('pan_fried_dumplings', '煎饺', 'night_snack', 'cook', 'medium', '深夜厨房', '热乎', '底部焦脆金黄、上层饺皮柔韧', { salty: [2, 3.5], umami: [2.5, 4] }, '焦化面粉冰花香混煎肉馅香', '水饺平底锅少油加水焖煎到底部酥脆', ['冰花脆底多汁版', '边角微焦硬脆版'], ['冰花煎饺']),
  dish('air_fryer_chicken_wings', '空气炸锅鸡翅中', 'night_snack', 'cook', 'high', '深夜厨房', '热乎', '表皮干香微脆、里肉嫩烫冒汁', { sweet: [1, 2.5], spicy: [1, 3], salty: [2.5, 4], umami: [2.5, 4] }, '蒜香烤粉与烤鸡皮油脂香', '提前腌入味空气炸锅烤二十分钟', ['蜜汁微甜少辣版', '黑椒蒜香重咸香版'], ['烤鸡翅中']),
  dish('hot_milk_oatmeal', '热牛奶泡燕麦', 'night_snack', 'brew', null, '深夜厨房', '温热', '燕麦吸奶软糯糊稠、带轻微嚼感', { sweet: [0.5, 2.5], umami: [1, 2] }, '温和谷物麦香与热牛奶醇香', '睡前垫肚子的清淡热宵夜，可加葡萄干', ['无糖纯燕麦奶香版', '加一勺蜂蜜葡萄干微甜版'], ['牛奶燕麦粥']),
  dish('scallion_hand_grabbed_cake', '葱油手抓饼', 'night_snack', 'cook', 'medium', '深夜厨房', '热乎', '千层酥脆掉渣、中间柔韧', { salty: [2, 3.5], umami: [1.5, 3] }, '酥层与烘烤葱花麦香', '平底锅小火煎到两面起酥，可夹蛋或生菜', ['原味干脆掉渣版', '夹煎蛋刷酱软香版'], ['手抓饼']),
  dish('braised_duck_neck_edamame', '卤鸭脖配毛豆', 'night_snack', 'fresh', null, '客厅茶几', '微凉', '鸭脖肉丝紧实耐啃、毛豆仁脆嫩', { spicy: [2, 4.5], salty: [2.5, 4], umami: [2.5, 4] }, '八角花椒辣椒卤透的麻香卤味', '坐在客厅边看剧边慢慢啃的居家卤味夜宵', ['五香微辣毛豆清甜版', '重辣卤汁越啃越麻版'], ['鸭脖毛豆']),

  // ── 6. 水果茶饮 (10，含手冲黑咖啡、清泡绿茶) ──
  dish('chilled_watermelon', '冰镇西瓜', 'drink_fruit', 'fresh', null, '客厅茶几', '冰凉', '果肉沙脆多汁、冰爽解渴', { sweet: [2.5, 4.5] }, '清冽瓜果清甜香', '冰箱冰镇切块用叉子插着吃', ['中间沙甜心部多汁', '靠瓜皮处微淡清脆'], ['冰西瓜']),
  dish('honey_lemon_water', '蜂蜜柠檬水', 'drink_fruit', 'brew', null, '客厅茶几', '冰凉', '清冽水润不粘喉', { sour: [2, 3.5], sweet: [2, 4], bitter: [0, 1.5] }, '柠檬皮精油清香混百花蜜甜香', '去籽黄柠檬片加蜂蜜温水化开再加冰', ['柠檬泡久带一点皮微苦清酸', '多蜂蜜顺滑酸甜版'], ['柠檬蜂蜜水']),
  dish('red_date_longan_tea', '热红枣桂圆茶', 'drink_fruit', 'brew', null, '书桌旁边', '热乎', '茶汤顺滑带果肉甜软', { sweet: [2.5, 4] }, '干红枣与桂圆肉煮出的温热甘香', '红枣去核剪开配干桂圆肉热水焖泡', ['清泡淡淡枣甜', '多焖一会浓甜温润版'], ['红枣桂圆茶']),
  dish('rock_sugar_pear_water', '冰糖雪梨水', 'drink_fruit', 'cook', 'low', '客厅茶几', '温热', '梨块绵软水润、汤水清甜顺喉', { sweet: [2.5, 4] }, '炖熟雪梨的清润果香', '雪梨切块加老冰糖小火炖二十来分钟', ['少冰糖清润版', '多冰糖甜润炖烂版'], ['炖雪梨']),
  dish('osmanthus_oolong_tea', '桂花乌龙茶', 'drink_fruit', 'brew', null, '书桌旁边', '温热', '茶汤清亮回甘、入口轻盈', { bitter: [1, 2.5], sweet: [0.5, 1.5] }, '干桂花淡香拼半发酵乌龙茶韵', '泡开后满杯桂花淡香，配点心刚好解腻', ['头泡清香回甘', '泡浓了茶涩感稍明显'], ['热桂花乌龙']),
  dish('fresh_strawberries', '洗好的脆甜草莓', 'drink_fruit', 'fresh', null, '客厅茶几', '微凉', '外果肉脆甜细腻、果汁充沛', { sour: [1, 3], sweet: [2.5, 4.5] }, '鲜草莓特有的清新莓果甜香', '盐水泡洗干净沥水装进小玻璃碗', ['熟透软香浓甜', '偏生带点脆酸'], ['新鲜草莓']),
  dish('mango_milkshake', '鲜榨芒果奶昔', 'drink_fruit', 'fresh', null, '客厅茶几', '冰凉', '绵密浓稠、顺滑挂杯', { sweet: [3, 4.5], sour: [0, 1.5] }, '熟透芒果浓郁果香混奶香', '大块芒果肉加纯牛奶搅拌打匀', ['奶香偏重滑润版', '芒果浓稠微带果酸版'], ['芒果牛奶']),
  dish('warm_soy_milk', '温热原味豆浆', 'drink_fruit', 'brew', null, '清晨餐桌', '温热', '细腻浓醇、留淡淡豆皮香', { sweet: [0, 1.5], umami: [1.5, 2.5] }, '黄豆熬煮后的朴实植物醇香', '没加太多糖的纯豆浆，温温喝着踏实', ['纯无糖浓豆香', '微糖顺口版'], ['原味热豆浆']),
  dish('pour_over_black_coffee', '手冲黑咖啡', 'drink_fruit', 'brew', null, '书桌旁边', '温热', '汤感干净顺滑、余韵微回甘', { bitter: [2.5, 4.5], sour: [0.5, 2.5] }, '烘焙咖啡豆坚果焦香或果酸香', '手冲壶热水画圈萃取的黑咖啡，不加糖奶', ['中深烘醇厚偏苦回甘', '浅烘放温带明显果酸'], ['黑咖啡', '手冲咖啡', '美式咖啡']),
  dish('green_tea', '清泡绿茶', 'drink_fruit', 'brew', null, '书桌旁边', '温热', '茶汤清冽鲜爽、带细微涩感', { bitter: [1.5, 3.5], umami: [1.5, 3], sweet: [0, 1.5] }, '嫩芽炒青后的清鲜豆香或栗香', '85度左右热水冲泡绿茶，解腻提神', ['水温偏低鲜甜少苦', '焖久一点清苦回甘强'], ['绿茶', '热绿茶']),

  // ── 7. 居家甜点小食 (9，含黑巧小方) ──
  dish('mango_pancake', '芒果班戟', 'dessert_snack', 'fresh', null, '客厅茶几', '冰凉', '蛋皮柔软微韧、奶油绵轻、芒果多汁', { sweet: [3, 4.5] }, '蛋奶皮香裹熟甜芒果和淡奶油', '从冰箱拿出来的甜点小食，一口咬到果肉', ['冰凉偏硬冰淇淋感', '回温后奶油软化版'], ['芒果班戟卷']),
  dish('caramel_pudding', '焦糖布丁', 'dessert_snack', 'fresh', null, '客厅茶几', '微凉', '布丁体细腻如丝绒、挂微苦焦糖汁', { sweet: [3, 4.5], bitter: [0.5, 2] }, '香草蛋奶香和烤焦糖浆微焦苦甜香', '用小勺挖一勺带焦糖底汁一起入口', ['焦糖熬得深微苦不腻', '浅焦糖偏纯甜蛋奶香'], ['焦糖鸡蛋布丁']),
  dish('red_bean_double_skin_milk', '红豆双皮奶', 'dessert_snack', 'cook', 'low', '客厅茶几', '温热', '奶冻嫩滑有奶皮韧感、红豆沙粒绵软', { sweet: [2.5, 4] }, '牛奶醇厚奶香配蜜红豆香', '奶面凝着薄奶皮，搭绵密蜜红豆吃', ['热吃奶皮香软', '冷藏冰镇更弹滑'], ['双皮奶']),
  dish('osmanthus_jiuniang_tangyuan', '桂花酒酿圆子', 'dessert_snack', 'cook', 'medium', '深夜厨房', '热乎', '小圆子软糯Q弹、酒酿米粒微醺清甜', { sour: [0.5, 2], sweet: [2.5, 4] }, '米酒酵香混干桂花幽香', '小锅煮浮糯米小圆子，关火前下酒酿与桂花', ['多酒酿微酸酵香浓', '少酒酿甜口顺滑'], ['酒酿小圆子']),
  dish('strawberry_daifuku', '草莓大福', 'dessert_snack', 'fresh', null, '客厅茶几', '微凉', '糯米皮软糯拉丝、红豆沙细绵、草莓爆汁', { sour: [1, 2.5], sweet: [3, 4.5] }, '熟糯米粉清香配鲜草莓果酸甜香', '薄豆沙裹住整颗新鲜草莓，酸甜中和', ['冷藏糯皮微韧', '室温软糯拉丝'], ['草莓糯米糍']),
  dish('egg_tart', '原味蛋挞', 'dessert_snack', 'cook', 'medium', '午后餐桌', '热乎', '挞皮千层酥脆、内馅嫩滑带焦糖斑', { sweet: [2.5, 4] }, '烘烤黄油酥皮与淡奶油蛋奶香', '烤好放温一点最酥，中心像热嫩炖奶', ['刚烤好酥脆烫口', '放凉后内馅紧实浓甜'], ['烤蛋挞']),
  dish('mini_cheese_cake', '芝士小蛋糕', 'dessert_snack', 'fresh', null, '书桌旁边', '室温', '绵密湿润、入口像云朵一样化开', { sour: [0.5, 2], sweet: [2.5, 4], salty: [0.5, 1.5] }, '奶油奶酪乳脂酸香与蛋糕蛋香', '轻乳酪口感不厚重，配茶刚好', ['冷藏微紧致芝士香浓', '室温蓬松绵软'], ['轻乳酪小蛋糕']),
  dish('condensed_milk_toast', '烤吐司配炼乳', 'dessert_snack', 'cook', 'medium', '客厅茶几', '热乎', '吐司表皮酥脆、里面松软吸满甜炼乳', { sweet: [3, 4.5] }, '烤白面包焦香混浓缩奶甜香', '厚片吐司划十字格烤黄，趁热挤甜炼乳', ['表皮微焦咔嚓酥脆', '烤得浅一点松软奶香'], ['炼乳烤面包']),
  dish('dark_chocolate_square', '黑巧小方', 'dessert_snack', 'fresh', null, '书桌旁边', '室温', '入口脆硬、随体温化开后丝滑醇苦', { bitter: [2.5, 4.5], sweet: [0.5, 2.5] }, '深烘焙可可脂微苦焦香', '70%–85% 可可含量的小块黑巧克力，含化慢慢回甘', ['72% 可可微甜易接受', '85% 可可浓苦醇厚'], ['黑巧克力', '黑巧']),
]

function customMenuPath(options = {}) {
  return join(resolveDataDir(options.dataDir), 'custom-menu.json')
}

function toPublicDish(item) {
  return {
    name: item.name,
    category: item.category,
    categoryLabel: item.categoryLabel,
    prepType: item.prepType,
    idealHeat: item.idealHeat,
    scene: item.scene,
    temp: item.temp,
    texture: item.texture,
    tasteRange: item.tasteRange,
    aroma: item.aroma,
    notes: item.notes,
    variants: Array.isArray(item.variants) ? [...item.variants] : [],
    source: item.source || 'builtin',
  }
}

function sanitizeCustomDish(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const nameInfo = normalizeText(raw.name, 60)
  if (!nameInfo.text) return null
  const category = CATEGORY_MAP.has(raw.category) ? raw.category : 'home_dish'
  const cat = CATEGORY_MAP.get(category)
  const prepType = VALID_PREP_TYPES.includes(raw.prepType) ? raw.prepType : 'cook'
  const idealHeat = prepType === 'cook'
    ? (VALID_HEATS.includes(raw.idealHeat) ? raw.idealHeat : 'medium')
    : null

  const scene = normalizeText(raw.scene, 60).text || '家常餐桌'
  const temp = normalizeText(raw.temp, 30).text || (prepType === 'fresh' ? '微凉' : '热乎')
  const texture = normalizeText(raw.texture, 60).text || '家常口感'
  const aroma = normalizeText(raw.aroma, 60).text || '家常香气'
  const notes = normalizeText(raw.notes, 160).text || '家里自定义常做菜品'
  const aliases = Array.isArray(raw.aliases)
    ? raw.aliases.map((a) => normalizeText(a, 40).text).filter(Boolean).slice(0, 6)
    : []
  const variants = Array.isArray(raw.variants)
    ? raw.variants.map((v) => normalizeText(v, 50).text).filter(Boolean).slice(0, 5)
    : []

  return {
    id: `custom_${nameInfo.text.toLowerCase()}`,
    name: nameInfo.text,
    aliases,
    category,
    categoryLabel: cat.label,
    prepType,
    idealHeat,
    scene,
    temp,
    texture,
    tasteRange: normalizeTasteRange(raw.tasteRange),
    aroma,
    notes,
    variants,
    source: 'custom',
  }
}

/**
 * 读取用户自定义私房菜谱（~/.dsh/fish-taste/custom-menu.json），损坏 JSON 自动降级不崩。
 */
export function loadCustomDishes(options = {}) {
  const filePath = customMenuPath(options)
  if (!existsSync(filePath)) {
    return { dishes: [], corrupt: false }
  }
  try {
    const raw = readFileSync(filePath, 'utf8')
    const parsed = JSON.parse(raw)
    const arr = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.dishes) ? parsed.dishes : [])
    const dishes = arr.map(sanitizeCustomDish).filter(Boolean)
    return { dishes, corrupt: false }
  } catch {
    return { dishes: [], corrupt: true }
  }
}

/**
 * 返回内置菜谱与自定义私房菜合并后的全量列表（同名自定义覆盖内置）。
 */
export function getMergedMenu(options = {}) {
  const { dishes: customDishes } = loadCustomDishes(options)
  const customByName = new Map(customDishes.map((d) => [d.name.trim().toLowerCase(), d]))
  const merged = []
  const usedCustom = new Set()

  for (const builtin of HOME_MENU) {
    const key = builtin.name.trim().toLowerCase()
    const override = customByName.get(key)
    if (override) {
      merged.push(override)
      usedCustom.add(key)
    } else {
      merged.push(builtin)
    }
  }
  for (const custom of customDishes) {
    const key = custom.name.trim().toLowerCase()
    if (!usedCustom.has(key)) {
      merged.push(custom)
    }
  }
  return merged
}

export function listCustomDishes(options = {}) {
  const { dishes, corrupt } = loadCustomDishes(options)
  return {
    count: dishes.length,
    corrupt,
    dishes: dishes.map(toPublicDish),
  }
}

/**
 * 新增或更新一道家庭私房菜到 custom-menu.json，立即生效，无需重启。
 */
export function saveCustomDish(input, options = {}) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new Error('菜品信息必须是对象')
  }
  if (input.category !== undefined && !CATEGORY_MAP.has(input.category)) {
    throw new Error(`category 无效：${input.category}`)
  }
  if (input.prepType !== undefined && !VALID_PREP_TYPES.includes(input.prepType)) {
    throw new Error(`prepType 必须是 cook、brew 或 fresh`)
  }
  if (input.idealHeat !== undefined && input.idealHeat !== null && !VALID_HEATS.includes(input.idealHeat)) {
    throw new Error(`idealHeat 必须是 low、medium 或 high`)
  }

  const dishObj = sanitizeCustomDish(input)
  if (!dishObj) {
    throw new Error('name（菜品名称）不能为空')
  }

  const dataDir = resolveDataDir(options.dataDir)
  mkdirSync(dataDir, { recursive: true })
  const filePath = join(dataDir, 'custom-menu.json')

  const { dishes: existing } = loadCustomDishes(options)
  const targetKey = dishObj.name.trim().toLowerCase()
  const idx = existing.findIndex((d) => d.name.trim().toLowerCase() === targetKey)
  const updated = idx >= 0
    ? existing.map((d, i) => (i === idx ? dishObj : d))
    : [...existing, dishObj]

  writeTextAtomicWithRetry(filePath, `${JSON.stringify({ version: 1, dishes: updated }, null, 2)}\n`)
  const replacedBuiltin = HOME_MENU.some((b) => b.name.trim().toLowerCase() === targetKey)

  return {
    saved: toPublicDish(dishObj),
    replacedBuiltin,
    totalCustomCount: updated.length,
  }
}

/**
 * 删除一道自定义私房菜（若是覆写内置菜，删除后自动恢复内置默认配置）。
 */
export function removeCustomDish(name, options = {}) {
  const targetKey = typeof name === 'string' ? name.trim().toLowerCase() : ''
  if (!targetKey) {
    throw new Error('name（要移除的菜品名称）不能为空')
  }
  const { dishes: existing } = loadCustomDishes(options)
  const kept = existing.filter((d) => {
    if (d.name.trim().toLowerCase() === targetKey) return false
    if ((d.aliases || []).some((a) => String(a).trim().toLowerCase() === targetKey)) return false
    return true
  })

  if (kept.length === existing.length) {
    return { removed: false, restoredBuiltin: false, totalCustomCount: existing.length }
  }

  const dataDir = resolveDataDir(options.dataDir)
  mkdirSync(dataDir, { recursive: true })
  writeTextAtomicWithRetry(join(dataDir, 'custom-menu.json'), `${JSON.stringify({ version: 1, dishes: kept }, null, 2)}\n`)
  const restoredBuiltin = HOME_MENU.some((b) => b.name.trim().toLowerCase() === targetKey)

  return {
    removed: true,
    restoredBuiltin,
    totalCustomCount: kept.length,
  }
}

/**
 * 按食物名（或常见别名）查找合并后的家庭菜单菜品；未命中返回 null。
 */
export function findDishByName(foodName, options = {}) {
  if (typeof foodName !== 'string') return null
  const key = foodName.trim().toLowerCase()
  if (!key) return null
  const menu = getMergedMenu(options)
  for (const item of menu) {
    if (item.name.trim().toLowerCase() === key) {
      return toPublicDish(item)
    }
  }
  for (const item of menu) {
    if ((item.aliases || []).some((a) => String(a).trim().toLowerCase() === key)) {
      return toPublicDish(item)
    }
  }
  return null
}

function shuffleCopy(list) {
  const arr = list.slice()
  for (let i = arr.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[arr[i], arr[j]] = [arr[j], arr[i]]
  }
  return arr
}

function categoryOrderForHour(hour) {
  if (hour >= 5 && hour < 11) {
    return ['breakfast', 'drink_fruit', 'noodle_rice', 'soup', 'home_dish', 'dessert_snack', 'night_snack']
  }
  if (hour >= 11 && hour < 21) {
    return ['home_dish', 'soup', 'noodle_rice', 'drink_fruit', 'dessert_snack', 'breakfast', 'night_snack']
  }
  return ['night_snack', 'soup', 'noodle_rice', 'drink_fruit', 'dessert_snack', 'home_dish', 'breakfast']
}

function roundRobinByCategory(items, hour) {
  const buckets = new Map()
  for (const catId of categoryOrderForHour(hour)) {
    buckets.set(catId, [])
  }
  for (const item of items) {
    if (!buckets.has(item.category)) buckets.set(item.category, [])
    buckets.get(item.category).push(item)
  }
  const ordered = []
  let progressed = true
  while (progressed) {
    progressed = false
    for (const bucket of buckets.values()) {
      if (bucket.length > 0) {
        ordered.push(bucket.shift())
        progressed = true
      }
    }
  }
  return ordered
}

/**
 * 浏览/点菜：无参默认按当前时段跨多分类均衡出菜，支持分类、嘴馋口味（区间上限>=2.5）、关键词或随机翻菜。
 */
export function browseMenu(params = {}, options = {}) {
  const menu = getMergedMenu(options)
  const category = typeof params.category === 'string' && params.category.trim()
    ? params.category.trim()
    : 'all'
  if (category !== 'all' && !CATEGORY_MAP.has(category)) {
    throw new Error(`category 无效：${category}`)
  }

  const craving = typeof params.craving === 'string' && params.craving.trim()
    ? params.craving.trim()
    : undefined
  if (craving && !TASTE_DIMENSIONS.includes(craving)) {
    throw new Error(`craving 无效：${craving}`)
  }

  const tokens = typeof params.keyword === 'string' && params.keyword.trim()
    ? params.keyword.trim().toLowerCase().split(/\s+/).filter(Boolean)
    : []

  const rawLimit = params.limit === undefined ? 8 : Number(params.limit)
  const limit = Number.isFinite(rawLimit)
    ? Math.min(Math.max(menu.length, 1), Math.max(1, Math.trunc(rawLimit)))
    : 8

  let filtered = menu.filter((item) => {
    if (category !== 'all' && item.category !== category) return false
    if (craving) {
      const range = item.tasteRange?.[craving]
      if (!Array.isArray(range) || Number(range[1]) < 2.5) return false
    }
    if (tokens.length > 0) {
      const haystack = [
        item.name,
        ...(item.aliases || []),
        item.categoryLabel,
        item.scene,
        item.temp,
        item.texture,
        item.aroma,
        item.notes,
        ...(item.variants || []),
      ]
        .join(' ')
        .toLowerCase()
      for (const token of tokens) {
        if (!haystack.includes(token)) return false
      }
    }
    return true
  })

  if (params.random === true) {
    filtered = shuffleCopy(filtered)
  } else if (category === 'all' && !craving && tokens.length === 0) {
    const now = options.now instanceof Date ? options.now : new Date()
    filtered = roundRobinByCategory(filtered, now.getHours())
  }

  const sliced = filtered.slice(0, limit)
  const categories = MENU_CATEGORIES.map((c) => ({
    id: c.id,
    label: c.label,
    desc: c.desc,
    count: menu.filter((item) => item.category === c.id).length,
  }))

  return {
    totalMenuCount: menu.length,
    categories,
    totalMatched: filtered.length,
    returned: sliced.length,
    dishes: sliced.map(toPublicDish),
  }
}
