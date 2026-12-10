# ChromaStudio 交接文档（v2.0）

> 更新日期：2026-12-10
> 仓库：`zhaoqing327-lang/codex`，分支：`claude/elegant-dijkstra-wospg7`（基于 v1 分支 `claude/quirky-feynman-ysim3b` 的 `d43dedb` 继续开发）
> 版本：`chromastudio.__version__ = "2.0.0"`

---

## 1. 本轮需求摘要

把 v1（深色极简 Web 前端 + `launch.bat`）全面升级为**统一的本地桌面应用**：

1. **纸面工作室界面**：暖象牙 / 冷压艺术纸质感，纯 CSS + 内联 SVG `feTurbulence` 噪点，零外部资源、
   断网可用；炭黑墨色文字、极细暖灰压印边框、低饱和点缀（朱砂 / 赭石 / 靛青），作品像装裱在纸上。
   **体验红线**：主界面不得出现 ComfyUI 节点、连线、CFG、采样器、种子、模型路径等专业杂项。
2. **统一桌面应用、零黑框、单窗口**：`app_launcher.pyw` + `.ico` + 桌面快捷方式安装脚本；
   `pythonw.exe` + `CREATE_NO_WINDOW`；1～2 秒内以
   `msedge --app=http://127.0.0.1:7860 --user-data-dir=./data/edge_profile --no-first-run --no-default-browser-check`
   打开窗口并显示纸面加载态；点 × 时优雅关闭 start/ComfyUI/本地 VLM（Windows 作业对象
   `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 兜底），释放全部显存。
3. **自主设计的功能**：参考 Midjourney Web、即梦 / 豆包、Krea、Firefly：创作模式、作品集、前后对比、
   画幅 / 风格快捷控件、遮罩涂抹；中文为核心；极简局部重绘画笔（未涂抹区域与原图逐像素一致）；
   批量生成必须严格串行排队、可随时停止。
4. **100% 本地离线 VLM 中文改写**：llama.cpp b13145 Vulkan `llama-server` + Qwen3-VL-4B（Q5_K_M）+
   `mmproj-F16`；**绝不让 VLM 与 ComfyUI 同时常驻显存**：`/free` → 无窗口启动 → `/health` 200 →
   chat → 立即关闭并等待彻底退出 → 再提交生图；批量只改写一次。有参考图时发送 ≤768 JPEG +
   中文指令，返回修改后整张图的完整英文描述；SQLite 同时存 `prompt` 与 `resolved_prompt`。
5. **ComfyUI 固定参数**：Chroma1-HD Q5_K_M / T5 XXL Q5_K_M（`chroma`）/ `ae.safetensors`；
   28 步、cfg 3.5、euler、beta；新负向词；保留 `ImageScaleToTotalPixels(lanczos, 1.0, 16)`；
   局部重绘遮罩 100% 像素对齐（`VAEEncode` + `SetLatentNoiseMask`）。
6. **工程**：后端只用 aiohttp + Pillow + 标准库，前端原生零构建；补全单元测试并 100% 通过。

---

## 2. 完成状态

| 项目 | 状态 |
|---|---|
| 纸面质感界面重写（`web/index.html` / `styles.css` / `app.js` / `painter.js`） | 已完成 |
| 桌面应用：`app_launcher.pyw`、`install_shortcut.bat`、图标、作业对象、关闭窗口即退出 | 已完成 |
| 三种创作模式、批量串行队列、停止、作品集、对比、收藏、搜索 | 已完成 |
| 局部重绘（画笔 + 遮罩对齐 + 合成保证遮罩外像素不变） | 已完成 |
| 本地 VLM 按需启停与改写（显存铁律） | 已完成 |
| 固定参数与 `vlm` 配置段 | 已完成 |
| 测试：231 个，全部通过（Linux，Python 3.13 与 3.11 均验证） | 已完成 |
| README.md 与本交接文档 | 已完成 |
| Windows 真机验收 | **待用户本地完成**（见第 8 节） |

---

## 3. 文件结构（ChromaStudio 部分）

```
├── app_launcher.pyw        桌面入口（pythonw，无黑框）→ chromastudio.app.run(gui=True)
├── install_shortcut.bat    桌面 / 开始菜单快捷方式（ASCII + CRLF）→ python -m chromastudio.shortcut
├── launch.bat / start.py   控制台调试入口 → chromastudio.app.run(gui=False)
├── config.example.json     含 vlm 段的配置模板
├── assets/                 chromastudio.ico（16～256 多尺寸）、chromastudio-512.png
├── tools/make_icon.py      用 Pillow 重新生成图标（纸底 + 墨色圆相 + 朱砂印）
├── chromastudio/
│   ├── app.py              启动主流程（标准库导入阶段）
│   ├── procutil.py         无黑框标志、KILL_ON_JOB_CLOSE、优雅结束、端口等待
│   ├── launcher.py         ComfyUI 子进程、HTTP 探测、Edge 应用窗口
│   ├── engine.py           绘画引擎托管（后台启动 / 状态 / 重启）
│   ├── lifecycle.py        关闭窗口即退出
│   ├── shortcut.py         快捷方式（PowerShell -EncodedCommand，中文路径安全）
│   ├── config.py           配置（新增 VLMConfig）
│   ├── workflow.py         txt2img / img2img / inpaint 图、7 画幅、9 风格、阶段进度
│   ├── imaging.py          参考图规范化、遮罩对齐、VLM JPEG、方位描述、缩略图
│   ├── vlm.py              VLMServer：availability / start / chat / rewrite / stop、clean_output
│   ├── comfy.py            ComfyUI 客户端（新增 free、object_info、torch_vram_reserved）
│   ├── studio.py           Task/Run 串行队列、显存铁律编排、预检、变体
│   ├── history.py          SQLite v2（自动从 v1 升级）
│   ├── errors.py           ComfyUI 错误中文化
│   └── server.py           REST + SSE
├── web/                    index.html、styles.css、app.js、painter.js、favicon.svg、icon-256.png
└── tests/                  fake_comfyui.py、fake_llama.py 与 11 个测试模块
```

---

## 4. 架构与实现要点

### 4.1 启动与退出（`app.py` / `procutil.py` / `launcher.py` / `lifecycle.py`）
1. 读取配置；缺 aiohttp 时改用 `comfyui_python`（桌面模式换成同目录 `pythonw.exe`）重新运行并退出自身。
2. 已有实例在运行 → 只打开窗口后退出。
3. `enable_kill_on_close()`：把**启动器自身**放进 `KILL_ON_JOB_CLOSE | BREAKAWAY_OK` 作业，之后创建的
   ComfyUI、llama-server 自动继承；启动器以任何方式结束，系统都会结束它们。加入失败时退化为给每个子进程
   单独建作业。
4. 界面服务开始监听后**立即**打开 Edge 窗口（`CREATE_BREAKAWAY_FROM_JOB`，窗口不随作业被杀），
   ComfyUI 在后台启动（`Engine`），页面显示“画室准备中”与已用时间、失败原因、日志末尾、重启按钮。
5. 关闭判定（`Lifecycle`）：
   - Edge 窗口进程退出（独立配置目录下它就是窗口的浏览器主进程）→ 立即退出；
   - 兜底：所有 SSE 连接断开 15 秒，或收到 `/api/bye` 信标后 4 秒；刷新页面会重连，不会误判；
   - 窗口进程 4 秒内就退出视为“交给了已运行的 Edge 实例”，改由页面连接判断。
6. 退出顺序（`server._on_cleanup`）：取消排队任务、中断自己的当前任务 → 关闭 VLM → 关闭自己拉起的
   ComfyUI（先 Ctrl+Break 等待 8 秒，再 terminate / kill）。

### 4.2 任务编排与显存铁律（`studio.py`）
- 每次「生成」= 一个 Task（1～4 张），全局串行；队列上限 8；可停止单个任务或全部。
- 处理流程：等待引擎就绪 →（需要时）改写 → 拼最终提示词（英文描述 + 风格后缀）→ 上传参考图 / 遮罩 →
  逐张提交（每张随机种子）。
- 改写（`_rewrite`）：`POST /free` → 轮询 `/system_stats` 等显存回落 → `vlm.start()`（等 `/health` 200）→
  `vlm.rewrite()` → `finally: vlm.stop()`（`asyncio.shield`，即使任务被停止也会关闭并等待进程退出、
  端口释放）。每次 `queue_prompt` 前再调用一次 `_ensure_vlm_stopped()` 作为最后保险。
- 批量生成只改写一次；「再来一张」复用记录里的 `resolved_prompt`，不再启动 VLM。
- VLM 未配置 / 文件缺失 → 不改写，直接用原文；运行时改写失败 → 任务失败并提示可关闭「智能理解」。
- ComfyUI 过旧不支持 `/free` → 拒绝启动 VLM（防止显存同时占用），提示更新或关闭「智能理解」。

### 4.3 VLM 请求（`vlm.py` / `imaging.py`）
- 命令行：`llama-server -m <model> --mmproj <mmproj> --host 127.0.0.1 --port 8189 -ngl 99 -c 4096 [extra_args]`，
  `CREATE_NO_WINDOW`，日志 `logs/vlm.log`。
- 端口上已有健康的 llama-server → 复用且不关闭；端口被其他程序占用 → 明确报错。
- 三套系统提示词：文生图改写 / 看图编辑（描述修改后的整张图，禁用 remove/change/add 等指令词）/
  看图描述（参考图 + 空指令）。局部重绘附加涂抹区域的英文方位（如 “the upper right of the image
  (roughly 6% of the picture area)”），不在图上画标记，避免被描述进画面。
- 图片：EXIF 摆正 → 透明铺白 → 最长边 ≤ 768 → JPEG q88 → base64 `image_url`。
- 输出清洗：去 `<think>`（含未闭合）、“Sure/Here is”前言、`Prompt:` 等标签、引号、代码块、Markdown；
  残留少量中文直接剔除，中文为主则报错；超过 1500 字符在句读处截断。
- 请求参数：`temperature 0.35`、`max_tokens 360`、`chat_template_kwargs.enable_thinking=false`。

### 4.4 局部重绘（`workflow.build_inpaint` / `imaging.prepare_mask` / `painter.js`）
- 前端画笔：矢量笔画记录 + 重放实现撤销 / 重做；画笔 / 橡皮 / 反选 / 清空 / 大小（`[` `]`）；
  导出黑底白笔 PNG（与参考图同尺寸，超过 2048 边长时等比缩小）。
- 服务端：遮罩按 EXIF 摆正后的参考图尺寸**最近邻**对齐，灰度 ≥128 才算涂抹；未涂抹像素严格为 0。
- 节点链：`LoadImage(遮罩)` → `ImageScaleToTotalPixels(nearest-exact, 1.0, 16)`（与参考图同参数，尺寸必然一致）→
  `ImageToMask(red)` → `SetLatentNoiseMask(VAEEncode(缩放后的参考图))` → `KSampler`（denoise 0.5～1.0，默认 0.9）→
  `VAEDecode` → `ImageCompositeMasked(destination=缩放后的参考图, source=解码结果, mask)` → `SaveImage`。
  最后的合成保证遮罩外像素与（缩放后的）原图逐像素一致。

### 4.5 界面（`web/`）
- 结构：顶栏（品牌 + 状态胶囊弹层：绘画引擎 / 理解引擎 / 最近问题 / 日志末尾 / 重启引擎；作品集按钮）→
  舞台（欢迎页 / 热身页 / 作品装裱视图 + 博物馆式说明卡）→ 胶片条（最近作品与进行中的任务）→
  输入栏（创作 / 改图 / 局部重绘，参考图槽、文本框、画幅 / 贴近原图 / 风格 / 张数 / 智能理解、停止、印章式生成按钮）。
- 覆盖层：作品集（瀑布流、全部 / 收藏 / 三种模式筛选、搜索、无限滚动）、灯箱、涂抹画板、拖放提示、轻提示。
- 快捷键：Enter 生成、Shift+Enter 换行、`/` 聚焦输入、← → 切换作品、G 作品集、F 收藏、Esc 关闭。
- 说明卡的「AI 理解为」只展示英文描述本身，不出现任何参数；测试按整词检查 `index.html` / `app.js` / `painter.js`
  中不出现 cfg、sampler、scheduler、seed、steps、gguf、safetensors、unet、clip、vae、lora、checkpoint、ksampler、comfy
  以及「采样」「种子」「节点」「模型路径」等词。

### 4.6 HTTP API（`server.py`）
`GET /api/status`、`GET /api/events`（SSE：hello / status / task / task_end / done / preview / record / deleted）、
`POST /api/generate`（multipart：prompt、style、count、smart、aspect 或 denoise、image、mask；或 JSON `variation_of`）、
`POST /api/stop`（可带 `task_id`）、`GET /api/history`（limit、before、favorite、mode、q）、
`DELETE /api/history/{id}`、`POST /api/history/{id}/favorite`、`GET /api/images|thumbs|refs|masks/{name}`、
`POST /api/engine/restart`、`POST /api/bye`。写操作需 `X-ChromaStudio: 1` 头（防 CSRF；`/api/bye` 信标除外），只监听本机时校验 Host（防 DNS 重绑定）。

---

## 5. 测试

```bat
C:\AI\ComfyUI\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

| 模块 | 覆盖 |
|---|---|
| `test_server` | 端到端（假 ComfyUI + 假 VLM）：三种模式、串行队列与停止、显存铁律顺序 `free → vlm_start → vlm_ready → vlm_chat → vlm_stopped → 首次提交`、批量只改写一次、VLM 不可用回退、引擎热身、离线、预检、参数校验、作品集、SSE、体验红线 |
| `test_vlm` | 命令行参数、可用性检查、多模态消息（base64 JPEG ≤768）、输出清洗、**真实子进程**启停与端口释放、启动崩溃 / 超时、外部实例复用、端口占用、HTTP 错误 |
| `test_workflow` | 节点类名与连线、固定参数、7 画幅、9 风格、denoise 限幅、局部重绘链、阶段进度 |
| `test_imaging` | 参考图规范化、EXIF 旋转、遮罩最近邻对齐（无灰边）、透明遮罩、≤768 JPEG、方位描述、缩略图、无 Pillow 降级 |
| `test_history` | v1 → v2 升级、prompt / resolved_prompt、收藏、筛选、LIKE 通配符转义 |
| `test_engine` / `test_lifecycle` | 引擎状态机、真实子进程托管；窗口进程 / 页面连接 / bye 信标退出判定 |
| `test_launcher` / `test_desktop` | Edge 参数、窗口进程追踪、pythonw 交接、`.bat` 编码、快捷方式脚本（UTF-16LE）、图标尺寸、进程标志 |
| `test_config` / `test_errors` | 配置默认值与校验（含 vlm 段）、错误中文化 |

本地结果：231 个测试全部通过（Python 3.13、3.11），`pyflakes` 无告警，`node --check` 通过；
另用 Playwright 在 1440×900 与 1280×760 下检查了热身 / 失败 / 欢迎 / 批量 / 作品 / 改图 / 涂抹 / 局部重绘 /
对比 / 作品集 / 队列 / 灯箱等界面，控制台无错误。

---

## 6. 关键决策与理由

| 决策 | 理由 |
|---|---|
| 启动器自身进作业对象，而非逐个子进程加入 | 不存在“先启动、后加入”的竞态，孙进程也能被覆盖 |
| Edge 独立配置目录 + 窗口进程监视 + SSE 兜底 | 只有独立配置目录时，启动的 msedge 进程才代表这个窗口；SSE / bye 防止 Edge 交接或异常时应用残留 |
| 遮罩与参考图走相同的 `ImageScaleToTotalPixels` | 两者源尺寸一致、参数一致 → 缩放后尺寸必然一致；`nearest-exact` 避免灰边 |
| `SetLatentNoiseMask` + `ImageCompositeMasked` | Chroma 不是专用重绘模型；最终合成从根本上保证遮罩外像素不变 |
| VLM 只在 VLM 可用时计划改写；运行失败即报错 | 不让未改写的中文悄悄送去生图（T5 对中文理解差），也不在没配置时打扰用户 |
| `/free` 不受支持时拒绝启动 VLM | 宁可提示更新，也不让两套模型同时占用 6GB 显存 |
| 改写结果随记录保存并用于「再来一张」 | 批量 / 变体不重复启动 VLM，速度快、结果一致 |
| 快捷方式用 PowerShell `-EncodedCommand` | 不依赖 pywin32；UTF-16LE 编码让中文路径安全 |

---

## 7. 额外内容

- 状态胶囊弹层：引擎与理解引擎状态、最近问题、日志末尾、一键重启引擎
- 「再来一张 / 再来一组」、以此继续改、复用描述、前后对比滑块、收藏与搜索
- 预检：连上 ComfyUI 后用 `/object_info` 检查 GGUF 节点、模型文件、`chroma` 类型与 `resolution_steps`，问题以中文显示在状态弹层（不阻止生成）
- 假 llama-server（`tests/fake_llama.py`）：记录请求要点，测试与无显卡演示两用

---

## 8. 待用户在 Windows 本地验收

云端为 Linux，以下需要在真机确认：

1. `install_shortcut.bat` 能创建桌面图标；图标显示正常；双击后**无任何黑框**。
2. 1～2 秒内弹出 Edge 独立窗口（标题栏图标为应用图标），热身页正常、ComfyUI 就绪后提示可开始创作。
3. 点 × 关闭：`logs/chromastudio.log` 显示“应用窗口已关闭，正在退出”，任务管理器中 python / ComfyUI /
   llama-server 全部消失，显存回到空闲水平。另试：任务管理器强制结束 pythonw，子进程应一并消失。
4. 理解引擎：生成时日志顺序为 `/free` → 启动 llama-server → 就绪 → 改写 → 已关闭 → 提交 ComfyUI；
   `nvidia-smi` 中两者不应同时占用显存；作品说明卡显示「AI 理解为」英文描述。
5. 真实模型下的兼容性：
   - llama-server b13145 是否接受 `chat_template_kwargs`（不接受时会忽略，或在 `logs/vlm.log` 中报错）；
   - Vulkan 后端关闭进程后显存是否立即归还（`_settle_vram` 只针对 ComfyUI 侧）；
   - `ImageScaleToTotalPixels` 的 `resolution_steps`、`ImageCompositeMasked` 在本机 ComfyUI 版本可用。
6. 局部重绘：涂抹区域外与原图逐像素一致（可在对比滑块下放大检查）；边缘融合效果是否满意
   （默认重绘强度 0.9，可用「贴近原图 ↔ 自由发挥」调整）。

---

## 9. 已知限制

- 结果图分辨率为“缩放到约 100 万像素后”的原图尺寸（防 6GB OOM），遮罩外像素与缩放后的原图一致。
- 每次需要改写的任务都要冷启动 VLM（约数秒～十几秒，取决于硬盘与显卡），这是显存铁律的代价；
  可关闭「智能理解」跳过。
- 若用户手动用同一配置目录打开了 Edge，窗口进程可能被交接，此时依靠页面连接在 4～15 秒内退出。
- 删除作品不会删除 ComfyUI `output` 中的原图。

---

## 10. 获取方式

- 分支：`claude/elegant-dijkstra-wospg7`
- 克隆：`git clone -b claude/elegant-dijkstra-wospg7 https://github.com/zhaoqing327-lang/codex.git ChromaStudio`
- 本地启动：复制 `config.example.json` 为 `config.json` 并填写路径 → 双击 `install_shortcut.bat` → 双击桌面图标。
- 未创建 PR（用户未要求）。
