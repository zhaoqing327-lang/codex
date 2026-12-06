# 鱼鱼味觉插件（`@local/fish-taste`）前端开发指导（交由 Claude Code 云端执行）

> **角色定位**：你是本次任务的**前端与扩展架构负责人（Claude Code）**，与负责后端的 Codex **并行开发**。
> **运行环境适配**：你当前处于 **Linux 云端工作区**（非本机 Windows）。本交付包已包含完整且**严格脱敏**的 `./fish-taste` 源码与 `./reference/dsh-client-skeleton.js`（本机 DSH `0.2.3-alpha.2` 客户端骨架，**绝不包含**任何用户隐私、会话或 `surfcore` 内部文件）。
> **最终复查方**：Antigravity（你在云端完成修改、跑通前端测试后输出代码/下载包，由用户转交本机 Antigravity 统一复查、与后端联调并运行整仓体检）。

---

## 1. 现状与本次前端交付目标

后端（Codex）正在并行实现南方小菜市场（爸爸初始 3000 元 / 鱼鱼 0 元与父女划转）、分品类保鲜冰箱、严格带料做菜、缺料凑合奇怪食品以及 `/fish-taste/api/v1/*` 本地 HTTP API。
你的任务是在 **DSH 桌面版第一图层**（左侧导航栏像「星汐」「游戏学习」那样独立入口，右侧完整操作主页面）交付一个**安全、无白屏风险、好看好用、且预留了未来自制综合 APP/多功能聚合接入口**的前端模块：

1. **`./fish-taste/client.js`**：DSH 客户端入口（**单文件自包含**纯浏览器 JS，无 JSX，无构建步骤）。
2. **`./fish-taste/lib/client-api.js`**：纯浏览器 ESM 客户端 API SDK 与页签总线，供未来独立 APP（Electron/Tauri/Web）与 Node 单测直接导入复用。
3. **`./fish-taste/package.json`（按精确范围补丁）**：仅添加客户端声明字段，**严禁破坏后端与插件打包配置**。
4. **`./fish-taste/test/client.test.mjs`**：离线客户端测试（静态无 JSX / 无禁止 import / 单文件自包含校验、Mock `React` / `window.__ModuleLoader__` / `slots` 注册与卸载、React `ErrorBoundary` 异常兜底验证、`client-api.js` 对接 Mock `fetch`、以及 `window.__FISH_HOME_HUB__` 总线测试）。

---

## 2. 文件所有权与绝对红线（必读）

### 2.1 文件所有权矩阵（防止与后端 Codex 冲突）

| 相对路径 | 归属 | 你的职责 |
|---|---|---|
| `./fish-taste/client.js` | **Claude Code 独占** | 新建：DSH 第一图层界面「鱼鱼厨房」，单文件自包含，含 5 大内置页签 + 外部页签插槽 + React `ErrorBoundary` |
| `./fish-taste/lib/client-api.js` | **Claude Code 独占** | 新建：`/fish-taste/api/v1/*` ESM REST 客户端 SDK + `createFishHomeHub`（供未来独立 APP 与测试复用） |
| `./fish-taste/test/client.test.mjs` | **Claude Code 独占** | 新建：客户端静态校验与 Mock 运行时单元测试 |
| `./fish-taste/package.json` | **仅改客户端字段** | 按第 3.1 节精确补齐 `./client`、`./client-api`、`files` 与 `dsh.client`，**不得修改** `name`、`version`、`icon`、`engines`、`dsh.bundle` |
| `./fish-taste/cordis.patch.yml` | **严禁修改** | **绝对不能新增第二条 Loader 行！** 否则触发 `COMPAT_CLIENT_MULTI_SOURCE` 致命错误导致 DSH 启动失败 |
| `./fish-taste/index.js`、`./fish-taste/lib/store.js`、`menu.js`、`cook.js`、`surfcore.compat.json` | **Codex 独占** | **Claude Code 严禁修改任何后端文件！** |

### 2.2 DSH `0.2.3-alpha.2` 客户端插件硬铁律（含重要防踩坑修订）

1. **禁止构建工具与 JSX**：DSH 直接把 `client.js` 提供给浏览器渲染进程，**绝对不能**出现 JSX（`<Div />`）、TypeScript 语法或 `import React from 'react'`。
2. **`client.js` 必须单文件自包含（关键防断链！）**：
   - DSH 宿主通过 `/plugins/@local/fish-taste/client.js` 加载入口，通过 `window.__ModuleLoader__.load({ id: '@local/fish-taste', factory(require) { ... } })` 运行，其 `require` **只提供声明在 `external` 里的模块（`require('react')`）**，**不会**去解析 `./lib/client-api.js` 相对路径！
   - 因此：**`client.js` 内部严禁 `import ... from './lib/client-api.js'` 或 `require('./lib/client-api.js')`！** 请把 HTTP 请求封装和 `window.__FISH_HOME_HUB__` 初始化逻辑直接内联在 `client.js` 中；同时单独编写一份纯 ESM 的 `./fish-taste/lib/client-api.js` 供独立 APP 和单元测试 `import`。
3. **禁止第三方运行时依赖与 Node 内置模块**：纯手写原生 `React.createElement` + 内联样式 / `<style>` 注入（样式类名前缀统一 `ft-`，避免污染 DSH 全局样式）；`client.js` 与 `lib/client-api.js` 均禁止出现 `node:fs`、`node:path` 等 Node 内置模块。
4. **强制 React `ErrorBoundary`**：参考 `./reference/dsh-client-skeleton.js` 的 `PanelErrorBoundary`，主界面与每个外部扩展页签必须各自包一层 `ErrorBoundary`；内部出错只在本卡片内显示友好错误与“重试”按钮，**绝不允许抛未捕获异常导致整个 DSH 主窗口白屏**（`renderer boot failed`）。
5. **`sidebar.panellist` + `main` 注册规范**：
   - `order` 设为 `26`（避开星汐 `20` 与游戏学习 `24`）；
   - `id: 'fish-taste'`、`key: 'fish-taste'`、侧边栏标题 `'鱼鱼厨房'`；
   - 返回注册 disposer。

---

## 3. `package.json` 与接入口精确规范

### 3.1 `./fish-taste/package.json` 必须修改成如下精确形态

仅在现有 `package.json` 基础上增加客户端条目（其余字段原样保留）：
- `"exports"` 增加：
  - `"./client": "./client.js"`
  - `"./client-api": "./lib/client-api.js"`
- `"files"` 追加：
  - `"client.js"`（`"lib"` 已在 `files` 内，涵盖 `lib/client-api.js`）
- `"dsh"` 增加 `"client"` 块：
  ```json
  "dsh": {
    "bundle": {
      "patch": [
        "./cordis.patch.yml"
      ]
    },
    "client": {
      "platform": "web",
      "inject": [
        "slots"
      ],
      "external": [
        "react"
      ]
    }
  }
  ```

### 3.2 未来自制 APP / 多功能聚合接入口

1. **API 客户端工厂（`lib/client-api.js` 导出，同时在 `client.js` 内联等价实现）**：
   - `createFishTasteApi({ baseUrl = '/fish-taste/api/v1', fetchImpl = globalThis.fetch, headers = {} } = {})`；
   - 默认附带 `credentials: 'same-origin'`，独立 APP 模式下允许自定义 `baseUrl`（例如 `http://127.0.0.1:<port>/fish-taste/api/v1`）与自定义 `headers`；
   - 统一解析 `{ ok, version, data, code, error }` 信封，非 `ok` 时抛出携带 `code`、`status`、`data` 的 `FishTasteApiError`。
2. **多模块页签总线（`window.__FISH_HOME_HUB__`）**：
   - 幂等全局单例（若已存在且 `version === 1` 则复用，不覆盖外部插件已注册的页签）：
     ```js
     {
       version: 1,
       apiBase: '/fish-taste/api/v1',
       registerTab({ id, title, order = 100, badge?, render(ctx) }), // 返回 unregister 函数
       unregisterTab(id),
       listTabs(), // 按 order 升序
       subscribe(listener) // 页签增减时通知 UI 重渲染
     }
     ```
   - 每个外部页签渲染时都单独包在独立 `ErrorBoundary` 中，传入 `{ api, React, h, refreshAll }`。

---

## 4. 界面 UI 与 5 大页签交互设计

视觉风格：适配 DSH 深色工作台（高对比度深色玻璃卡片 `#111827` / `#1f2937` + 暖橙琥珀点缀 `#fb923c` / `#ea580c`，文字清晰，禁用灰底灰字）。顶部常驻双钱包状态条：**爸爸买菜额度（初始 ¥3000）** + **鱼鱼买菜钱（初始 ¥0）** + 冰箱新鲜度摘要 + 刷新按钮。

### Tab 1：额度与小菜市场（`market`）
- 爸爸额度卡片：显示余额，快捷“爸爸加额度”表单（`+100` / `+500` / `+1000` + 备注）→ `POST /wallet/topup`。
- “爸爸给鱼鱼买菜钱”卡片：输入金额与备注（如“去买排骨和草莓”）→ `POST /wallet/give-fish`。
- 南方小菜市场：分类筛选 + 关键词搜索；卡片显示菜名、南方参考价（`¥xx / 份`）、品类、冷藏/冷冻切换（`canFreeze === true` 时可选）、数量，支持加入买菜篮子选择买菜人（`fish` / `owner`）结算 → `POST /market/buy`；遇到 `INSUFFICIENT_FUNDS` 展示清晰差额引导。
- 最近流水（`recentLedger`）：展示充值、划转与买菜明细。

### Tab 2：家里冰箱（`fridge`）
- 按全部 / 冷藏区 / 冷冻区 / 常温区过滤，彩色状态徽章：`fresh`（绿·新鲜）、`normal`（蓝·常备）、`pantry`（琥珀·快过期抓紧清）、`expired`（红·已过期勿食）。
- 显示数量、买入者、已放天数 `ageDays`、剩余天数 `remainingDays`；支持“一键清理过期食材”与单项清理 → `POST /fridge/clean`。

### Tab 3：点菜与厨房做菜台（`kitchen`）
- 左侧/上方：家里菜单（64 道 + 私房菜），支持分类/嘴馋/关键词/随机翻菜；显示 `requiredIngredients` 与实时“食材齐备”或“缺：xxx”角标。
- 右侧/下方：双人下厨台（下厨人 `fish` / `owner` / `together`、火候、调味、小加料 `extra`、做法偏好 `style`），点击“开火做菜” → `POST /cook`：
  - 若返回 `409 MISSING_INGREDIENTS`：展示交互引导——去小菜市场购买所缺食材，或勾选“缺料凑合做（`improvise: true`）”从 `availableInFridge`（冰箱现有未过期食材）中挑 0–2 样顶替食材凑合下锅！
  - 展示端上桌的 `plate` 成品卡（含 `惊艳刚好`/`家常稳妥`/`有点小起伏`/`小翻车但能吃`/`奇怪但能吃`/`黑暗凑合菜` 档位、熟练度、波动口味参考、温湿度口感香气、`kitchenMoment`、实际用掉/顶替食材）；
  - 底部提供“帮鱼鱼记下这次真实体验”快捷表单（预填 `food`/`chef`/`variation`，**绝不**替她预填主观好评），提交调 `POST /records/eat`。

### Tab 4：味觉日记与统计（`records`）
- 味觉时间轴（区分 `鱼鱼自己体验` 与 `爸爸分享`，完整展示 `variation` 与 `chef`，支持关键词/来源/下厨人/日期筛选 `GET /records`）。
- 快捷“记录爸爸分享的味道”表单 → `POST /records/share`。
- 统计卡（`GET /stats`）：总记录、自主/分享比例、常吃 Top 榜、六维平均条形图。

### Tab 5：私房菜谱与扩展中心（`recipes`）
- 自定义私房菜列表 + 新增/覆写表单（含可选 `requiredIngredients`）+ 删除按钮（`GET/POST/DELETE /recipes`）。
- 扩展中心卡片：展示 `GET /health` 状态、API 基地址，以及 `window.__FISH_HOME_HUB__` 已挂载的外部联动页签。

---

## 5. 与后端锁定的 `/fish-taste/api/v1/*` 契约（必须 100% 逐字对齐）

统一响应信封：`{ ok: boolean, version: 1, data?: any, code?: string, error?: string }`

1. `GET /fish-taste/api/v1/health`
2. `GET /fish-taste/api/v1/state` → `{ wallets: { owner, fish }, fridge, fridgeSummary, masteryTop, recentRecords, recentLedger, categories }`
3. `GET /fish-taste/api/v1/market?category=&keyword=` → `{ categories, items, wallets }`
4. `POST /fish-taste/api/v1/wallet/topup` `{ amount, note? }` → `{ wallets, ledgerEntry }`
5. `POST /fish-taste/api/v1/wallet/give-fish` `{ amount, note? }` → `{ wallets, ledgerEntry }`
6. `POST /fish-taste/api/v1/market/buy` `{ buyer: "owner"|"fish", items: [{ name, qty?, storage? }] }` → `{ wallets, bought, totalCost, fridgeCount }`（`400 INSUFFICIENT_FUNDS` 含 `data: { balance, totalCost, shortfall }`）
7. `GET /fish-taste/api/v1/fridge` → `{ items, summary }`
8. `POST /fish-taste/api/v1/fridge/clean` `{ expiredOnly?, id?, name? }` → `{ removedCount, items, summary }`
9. `GET /fish-taste/api/v1/menu?category=&craving=&keyword=&random=&limit=` → `{ totalMenuCount, categories, totalMatched, returned, dishes }`
10. `POST /fish-taste/api/v1/cook` `{ food, chef?, style?, heat?, seasoning?, extra?, improvise?, substitutes? }` → `{ plate, hint }`（`409 MISSING_INGREDIENTS` 含 `data: { missingIngredients, availableInFridge }` / `409 EXPIRED_INGREDIENTS`）
11. `GET /fish-taste/api/v1/records?query=&source=&chef=&tasteDim=&minScore=&since=&until=&onlyImportant=&limit=` → `{ totalMatched, returned, entries, skippedLines, appliedTasteFilter?, note? }`
12. `POST /fish-taste/api/v1/records/eat`
13. `POST /fish-taste/api/v1/records/share`
14. `GET /fish-taste/api/v1/stats?topN=`
15. `GET /fish-taste/api/v1/recipes` / `POST /fish-taste/api/v1/recipes` / `DELETE /fish-taste/api/v1/recipes/:name`（菜名需 `encodeURIComponent`）

---

## 6. Linux 云端环境自测命令（Bash）

全部前端文件与 `package.json` 补丁完成后，在云端工作区根目录逐条执行以下命令（全部必须 Exit Code = 0）：

```bash
# 1. JS 语法与静态规则检查（无 JSX、无 Node 内置模块、client.js 单文件自包含、含 ErrorBoundary 与 ModuleLoader）
node --check ./fish-taste/client.js
node --check ./fish-taste/lib/client-api.js
node -e "const fs=require('fs'); const c=fs.readFileSync('./fish-taste/client.js','utf8'); if(!c.includes('window.__ModuleLoader__.load')) throw new Error('missing ModuleLoader'); if(!c.includes('componentDidCatch') || !c.includes('getDerivedStateFromError')) throw new Error('missing ErrorBoundary'); if(/\bfrom\s+['\"]node:/.test(c) || /require\(['\"]node:/.test(c)) throw new Error('node builtin in client.js'); if(/require\(['\"]\.\//.test(c) || /\bimport\s+.*['\"]\.\//.test(c)) throw new Error('client.js must be self-contained without relative imports'); const api=fs.readFileSync('./fish-taste/lib/client-api.js','utf8'); if(/\bfrom\s+['\"]node:/.test(api)) throw new Error('node builtin in client-api.js'); console.log('Client static contract OK');"

# 2. 校验 package.json 补丁完整且未破坏后端字段
node -e "const fs=require('fs'); const p=JSON.parse(fs.readFileSync('./fish-taste/package.json','utf8')); if(p.engines?.dsh!=='^0.2.3-alpha.2') throw new Error('engines.dsh broken'); if(p.icon!=='./icon.svg') throw new Error('icon broken'); if(!Array.isArray(p.dsh?.bundle?.patch)||p.dsh.bundle.patch.length!==1) throw new Error('bundle patch broken'); if(p.exports?.['./client']!=='./client.js') throw new Error('missing exports ./client'); if(p.exports?.['./client-api']!=='./lib/client-api.js') throw new Error('missing exports ./client-api'); if(p.dsh?.client?.platform!=='web') throw new Error('missing dsh.client'); if(!p.files?.includes('client.js')) throw new Error('client.js missing in files'); console.log('package.json contract OK');"

# 3. 运行前端客户端单元测试（含 Mock React / slots / ErrorBoundary / fetch API / Hub 总线）
node --test ./fish-taste/test/client.test.mjs
```

---

## 7. 交付与汇报格式（交由 Antigravity 复查）

完成上述开发与自测后，请输出一份简洁、实事求是的交付摘要（确保修改后的 `./fish-taste/client.js`、`./fish-taste/lib/client-api.js`、`./fish-taste/test/client.test.mjs`、`./fish-taste/package.json` 完整保留供用户下载传回本机）：
1. 新建与修改的完整文件清单（确认未触碰任何后端文件与 `cordis.patch.yml`）；
2. 第 6 节全部 3 步命令的实际退出码与 `client.test.mjs` 的 `pass/fail` 数字；
3. 说明 `client.js` 单文件自包含、`ErrorBoundary` 异常兜底与 `window.__FISH_HOME_HUB__` 总线的验证情况；
4. 明确标注“尚未在活的 DSH Electron 窗口做实机 UI 渲染，且 SurfCore 兼容性扫描将由本机 Antigravity 统一执行”，严禁隐瞒未验证项。
