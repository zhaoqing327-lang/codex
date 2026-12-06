# @local/fish-taste — 鱼鱼味觉 DSH 插件（双人下厨 + 家庭点菜模式）

为 DSH 里的陪伴角色「鱼鱼」提供**家庭点菜、双人下厨风味波动、私房菜热扩展与真实味觉记忆**（纯 Node.js ESM + JSONL/JSON，零外部依赖，零常驻服务，无商业店铺与价格交互）。

## 提供的 7 个工具

| 工具 | 作用 | 说明 |
|---|---|---|
| `taste_menu` | 家里看看吃啥 | 浏览内置 **64 道区间家常菜 + 自定义私房菜**；无参按当前时段跨多分类均衡推荐，支持分类、嘴馋口味（6 维均可命中）、关键词与随机挑选 |
| `taste_cook` | 家里做菜互动 | 选择 `chef`（`fish` 鱼鱼掌勺 / `owner` 爸爸下厨 / `together` 一起做）、火候、调味手劲、食材新鲜度与小加料，模拟真实风味波动与熟练度成长，返回端上桌的 `plate`（不写账本） |
| `taste_eat` | 吃一口并记录体验 | 记录鱼鱼的真实体验（`source: "self"`），支持带入 `chef` 与 `variation` 变因；自动归并别名并附带区间底料 `dishRef`，绝不替她编造评价 |
| `taste_share` | 收下爸爸分享的味道 | 原样记录爸爸描述的食物、味道与 `variation`（`source: "owner"`）；同名菜不同做法/食材差异互不冲突 |
| `taste_recall` | 回忆吃过的味道 | 按关键词、来源、下厨人、口味维度（搭配 `minScore`）、日期范围或重要度检索；同名多条自动附带 `note` 说明差异正常 |
| `taste_stats` | 口味偏好统计 | 统计总次数、自主/分享比例、常吃食物 Top N（别名与大小写自动归并）、六维均分、最近进食时间与间隔天数 |
| `taste_recipe` | 扩展家里私房菜 | `list` / `add` / `remove` 管理 `~/.dsh/fish-taste/custom-menu.json`，即时生效无需重启，同名可按家人口味覆写内置菜 |

## 数据存放与无损升级隔离

全部运行态数据均存放在 `C:\Users\32173\.dsh\fish-taste\`（即 `~/.dsh/fish-taste/`），与鱼鱼的会话日志、记忆卡及人设彻底隔离：
- `taste.jsonl`：已吃过的每一条味觉事件快照（单条正文上限 400 字，最多保留最新 5000 条）
- `custom-menu.json`：家里新增或定制的私房菜谱（可直接编辑或通过 `taste_recipe` 维护）
- `kitchen-state.json`：鱼鱼/爸爸下厨的菜品熟练度次数记录
- `cook-rules.json`（可选）：高级玩家可覆写 `{ "volatility": 1, "enableMastery": true }` 调整波动幅度
- `taste.corrupt.log`（按需生成）：触发超限裁剪时备份出的损坏行

## 备份与清零

- **备份**：已纳入 `D:\SnowLuma\backup-fish-memory.ps1`（同步至 `Z:\鱼鱼的记忆备份\06-fish-taste（味觉）`）。
- **清零**：直接删除 `~/.dsh/fish-taste/` 目录即可清零，不影响插件本体。
- **安装**：DSH → **Plugins → Add plugin** → 选择 `D:\dsh-plugins\fish-taste` → 重启 DSH。
