# ChromaStudio 交接文档

> 更新日期：2026-12-10
> 仓库：`zhaoqing327-lang/codex`，分支：`claude/quirky-feynman-ysim3b`
> 功能提交：`4caa845 feat(chromastudio): add minimal local AI image studio on top of ComfyUI`（本文档随后单独提交）

---

## 1. 任务背景与需求摘要

在仓库根目录开发一个极简、现代、全中文的本地 AI 生图前端 **ChromaStudio**，底层直接调用本机 ComfyUI API，拉取到 Windows 本地后一键运行。

### 1.1 目标环境
- Windows 11 x64，RTX 3060 6GB 显存，16GB 内存
- 本机已装 ComfyUI（Python 3.13 + PyTorch CUDA + `ComfyUI-GGUF` 节点）与 Chroma1-HD 模型
- **应用不得下载任何模型、不得重装 PyTorch**

### 1.2 界面要求（最高优先级）
- 参考豆包 / Midjourney Web / Linear 深色审美；主界面**不出现**节点、模型路径、VAE、CLIP、CFG、采样器、种子等专业术语
- 只有两部分：
  - 上方：高清大图预览 + 简洁历史画廊（查看大图、保存原图、删除记录、一键复用提示词）
  - 底部悬浮输入栏：「上传参考图」（拖拽 / Ctrl+V / 点击，缩略图带 `×`）、一句话输入框（Enter 发送、Shift+Enter 换行、中英文）、「生成」按钮（生成中变「停止」→ `/interrupt`，实时进度条与百分比）
- 只保留 2 个快捷胶囊：
  - 画幅：`1:1 (1024×1024)` / `竖图 2:3 (832×1216)` / `横图 3:2 (1216×832)`，仅文生图生效，上传参考图后跟随参考图比例
  - 仅有参考图时显示「贴近原图 ↔ 自由发挥」滑块 → `denoise`，默认 0.65，范围 0.35 ~ 0.90

### 1.3 ComfyUI API 契约（严格执行）
- 后端代理到 `comfyui_url`；WebSocket `ws://.../ws?clientId=...` 监听 `progress` / `executing` / `executed` / `execution_error`，向前端推送进度（本项目用 SSE）
- 完成后经 `/history/{prompt_id}` + `/view?filename=&subfolder=&type=output` 取图缓存；历史（提示词、时间、是否参考图、图片文件名）持久化到 SQLite
- **文生图**：`UnetLoaderGGUF(unet_name)` / `CLIPLoaderGGUF(clip_name, type=chroma)` / `VAELoader(vae_name)` → `CLIPTextEncode`（正向输入 + 固定负向）→ `EmptySD3LatentImage(width, height, batch_size=1)` → `KSampler(随机 seed, 25 步, cfg 4.0, euler, beta, denoise 1.0)` → `VAEDecode` → `SaveImage(filename_prefix="ChromaStudio")`
- **图生图**：先 `POST /upload/image` 取 `name`；`LoadImage(image=name)` → `ImageScaleToTotalPixels(lanczos, megapixels 1.0, resolution_steps 16)`（必须保留，防 6GB OOM）→ `VAEEncode` 替代 `EmptySD3LatentImage`；`KSampler.denoise` = 滑块值

### 1.4 交付要求
- Python 后端（优先复用 ComfyUI 虚拟环境的 aiohttp），零构建原生 HTML/CSS/JS 前端
- `config.example.json`（`config.json` 被 `.gitignore` 忽略）
- `start.py` + ASCII/CRLF 的 `launch.bat`：必要时后台拉起 ComfyUI 并等待就绪 → 启动 `127.0.0.1:7860` → 返回 200 后 `msedge --app=...` 打开 → 退出时优雅关闭自己拉起的 ComfyUI
- 单元测试（Prompt JSON、配置加载、接口错误处理）+ 中文 README

---

## 2. 完成状态

| 项目 | 状态 |
|---|---|
| 后端（配置、Prompt 拼装、ComfyUI 客户端、任务编排、历史、Web 服务） | 已完成 |
| 前端（深色极简 UI，全部交互） | 已完成 |
| 启动器 `start.py` / `launch.bat` | 已完成 |
| 单元 + 端到端测试（88 个） | 全部通过 |
| README.md（中文） | 已完成 |
| 推送到远端分支 | 已完成 |
| Windows 真机验收 | **待用户本地完成**（见第 8 节） |

所有需求均已实现，未删减。额外增加的内容见第 7 节。

---

## 3. 文件结构

```
仓库根目录
├── launch.bat              Windows 一键启动（纯 ASCII + CRLF）
├── start.py                启动器（仅标准库）
├── config.example.json     配置模板（路径用正斜杠）
├── requirements.txt        aiohttp>=3.9、Pillow>=9.0（ComfyUI 环境自带）
├── README.md               中文使用说明
├── .gitignore              忽略 config.json、data/、logs/、__pycache__ 等
├── .gitattributes          *.bat -text（保证 CRLF 原样存储）
├── chromastudio/
│   ├── __init__.py         版本 1.0.0
│   ├── __main__.py         python -m chromastudio：只启动 Web 服务
│   ├── config.py           配置加载与校验（标准库）
│   ├── workflow.py         Prompt JSON 拼装、画幅预设、进度阶段映射（标准库）
│   ├── errors.py           ComfyUI 错误 → 中文提示（标准库）
│   ├── comfy.py            ComfyUI HTTP / WebSocket 客户端（aiohttp）
│   ├── studio.py           任务编排、事件分发、历史读写
│   ├── history.py          SQLite 历史记录
│   ├── server.py           aiohttp Web 服务：静态页、REST、SSE
│   └── launcher.py         ComfyUI 进程管理、端口探测、Edge 窗口（标准库）
├── web/
│   ├── index.html          页面结构 + 内联 SVG 图标
│   ├── styles.css          深色主题样式
│   ├── app.js              前端逻辑（原生 JS，IIFE）
│   └── favicon.svg
├── tests/
│   ├── fake_comfyui.py     假 ComfyUI 服务器（测试 + 无 GPU 演示）
│   ├── test_workflow.py    Prompt JSON（19）
│   ├── test_config.py      配置（14）
│   ├── test_errors.py      错误翻译（7）
│   ├── test_history.py     SQLite（4）
│   ├── test_launcher.py    启动器 / launch.bat（17）
│   └── test_server.py      端到端接口（27）
└── docs/ChromaStudio-交接文档.md   本文档
```

运行时生成（已忽略）：`data/history.sqlite3`、`data/images/`、`data/thumbs/`、`data/refs/`、`logs/comfyui.log`。

仓库中的 `fish-taste/`、`reference/`、`README-前端开发指导（给ClaudeCode）.md` 属于另一个项目，**未作任何修改**。

---

## 4. 架构与实现细节

```
浏览器 (web/) ──REST + SSE──▶ ChromaStudio (aiohttp) ──HTTP + WebSocket──▶ ComfyUI
```

### 4.1 配置 `chromastudio/config.py`
- 查找顺序：显式路径 → 环境变量 `CHROMASTUDIO_CONFIG` → 根目录 `config.json` → 内置默认值
- 用户配置与默认值深度合并，只写需要改的字段即可
- 字段：`comfyui_url`、`comfyui_dir`、`comfyui_python`、`comfyui_extra_args`（新增）、`app_host`、`app_port`、`models{unet, clip, clip_type, vae}`、`defaults{steps, cfg, sampler_name, scheduler, negative_prompt}`
- 校验错误汇总后一次性抛出 `ConfigError`（中文）；JSON 语法错误给出行列号
- 友好提示：Windows 路径单反斜杠（`Invalid \escape`）、末尾多余逗号、路径中被 JSON 转义的 `\n` `\t` 等
- 兼容记事本的 UTF-8 BOM；路径支持 `~` 和环境变量展开

### 4.2 Prompt 拼装 `chromastudio/workflow.py`
- 节点编号固定为数字字符串：`1` UNet、`2` CLIP、`3` VAE、`4` 正向、`5` 负向、`6` EmptySD3LatentImage、`7` KSampler、`8` VAEDecode、`9` SaveImage、`10` LoadImage、`11` ImageScaleToTotalPixels、`12` VAEEncode
- `build_txt2img()` / `build_img2img()` 严格按第 1.3 节契约拼装
- `clamp_denoise()`：空值 → 0.65，限制在 [0.35, 0.90]，拒绝 NaN / Inf / 布尔 / 非数字
- seed：`SystemRandom` 取 `0 ~ 2^53-1`（前端 JS 可无损表示）
- `ASPECT_PRESETS`：`1:1` / `2:3` / `3:2`
- 进度阶段：排队 2% → 准备 3% → 加载模型 4~9% → 理解描述 / 处理参考图 9~11% → 绘制 12~94%（按 KSampler 步数线性）→ 生成图像 95% → 保存 97~99% → 完成 100%

### 4.3 ComfyUI 客户端 `chromastudio/comfy.py`
- `upload_image`：multipart 字段 `image`、`type=input`、`overwrite=true`，返回值带子目录拼接
- `queue_prompt`：附带客户端生成的 `prompt_id`（新版 ComfyUI 采用，旧版忽略）；400 响应交给 `errors.describe_prompt_error`
- `get_queue` / `delete_queued` / `interrupt(prompt_id)` / `get_history` / `view`
- `run_events`：常驻 WebSocket，断线自动重连（1s 起，退避到 5s），heartbeat 20s，不限消息大小；文本事件 → `on_event`，二进制预览帧 → `on_binary`
- 连接失败统一抛 `ComfyUIUnavailable`（503，中文提示）

### 4.4 任务编排 `chromastudio/studio.py`
- **同一时间只跑一个任务**（6GB 显存），并发提交返回 409
- 提交流程：先占位防并发 → 参考图按 sha1 去重另存到 `data/refs/` → 上传为 `chromastudio_ref_<sha1>.<ext>` → 拼装 → 排队 → 推送任务快照 → 后台 `_run`
- 事件处理：`execution_start` / `executing`（`node=None` 视为完成）/ `progress`（只认 KSampler 节点）/ `executed`（记录输出）/ `execution_success` / `execution_error` / `execution_interrupted`
- 旧版 ComfyUI 兼容：拿到真实 prompt_id 前的事件先缓存（orphans），拿到后回放
- 兜底轮询：在线每 3s、离线每 1s 查 `/history`、`/queue`；连续两次在两处都找不到 → 报「任务已从 ComfyUI 队列中消失」；任务中 ComfyUI 失联超过 20s → 报「连接已中断（可能显存 / 内存不足崩溃）」
- 停止：排队中 → `POST /queue {"delete": [...]}`；执行中 → `POST /interrupt {"prompt_id": ...}`（不误停别人的任务）；10s 内无回音则强制标记已停止
- 完成：重试读取 `/history`（处理 `execution_success` 先于写历史的竞态）→ `/view` 取图 → 存到 `data/images/<时间>-<任务ID前8位>.png` → 从 PNG 头解析真实宽高 → 写 SQLite → 推送 `done`
- 预览帧：解析二进制类型 1（PREVIEW_IMAGE）与 4（带元数据），节流后以 data URL 推送
- 删除记录：删 DB 行、缓存图、缩略图；参考图在无其他记录引用时才删；**不删** ComfyUI `output` 原文件

### 4.5 错误翻译 `chromastudio/errors.py`
- 缺节点（新格式 `missing_node_type` 与旧格式 `Cannot execute because node X does not exist`）→ 提示安装 / 更新 ComfyUI-GGUF
- `value_not_in_list` 的 `unet_name` / `clip_name` / `vae_name` → 「找不到模型文件 xxx」，并指出目录与 `config.json` 字段
- `clip_type`、采样器、调度器不支持；`resolution_steps` 不支持（ComfyUI 过旧）；参考图无法读取
- 执行期 OOM（`out of memory`、`Allocation on device` 等）→ 「显存不足」

### 4.6 Web 服务 `chromastudio/server.py`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | `web/index.html` |
| GET | `/static/*` | 前端静态资源（no-cache） |
| GET | `/api/status` | 元数据（画幅、denoise 范围、版本）+ 在线状态 + 当前任务 |
| GET | `/api/events` | SSE：`hello` / `status` / `job` / `preview` / `done` / `failed` / `cancelled` / `deleted`，15s 心跳 |
| POST | `/api/generate` | multipart（也接受 urlencoded / JSON）：`prompt`、`aspect`、`denoise`、`image`；成功 202 |
| POST | `/api/stop` | 停止当前任务 |
| GET | `/api/history?limit=&before=` | 分页，返回 `items` + `has_more` |
| DELETE | `/api/history/{id}` | 删除记录 |
| GET | `/api/images/{name}` | 原图（`?download=1` 附件下载） |
| GET | `/api/thumbs/{name}` | Pillow 懒生成 480px WEBP 缩略图，失败退回原图 |
| GET | `/api/refs/{name}` | 参考图副本（用于「复用」） |

- 安全：修改类请求必须带头 `X-ChromaStudio: 1`（防 CSRF）；监听回环地址时校验 Host（防 DNS 重绑定）；文件名白名单（防路径穿越）
- 限制：参考图 30MB；提示词 4000 字；文生图必须有提示词，图生图允许空提示词
- 统一 JSON 错误格式 `{"error": {"code", "message"}}`，消息为中文
- `serve()` 端口占用时抛 `PortInUse`

### 4.7 启动器 `start.py` + `chromastudio/launcher.py`
- `start.py` 只依赖标准库；首次运行自动复制 `config.example.json` → `config.json`
- 当前 Python 缺 aiohttp 时，自动用 `comfyui_python` 重新运行自己（环境变量 `CHROMASTUDIO_HANDOFF` 防循环）
- 若 7860 上已有 ChromaStudio → 直接打开窗口后退出
- ComfyUI：已在运行就复用；非本机地址或未配置 `comfyui_dir` 则跳过；否则后台执行 `python main.py --listen 127.0.0.1 --port 8188 [extra_args]`
  - `comfyui_dir` 兼容便携版根目录（自动找 `ComfyUI/main.py`）
  - `comfyui_python` 未配置时自动查找 `.venv` / `venv` / `python_embeded`
  - 日志写 `logs/comfyui.log`（超过 5MB 轮转），子进程设 `PYTHONIOENCODING=utf-8`
  - 默认最多等待 180s 就绪；进程提前退出会打印日志末尾；超时则先打开界面，就绪后自动连上
- 打开窗口：先等首页返回 200 → Edge 路径（Program Files / LocalAppData / 注册表 App Paths / PATH）`--app=URL` → `cmd /c start msedge` → Chromium → 默认浏览器
- 退出：Ctrl+C、SIGTERM、Ctrl+Break 都走正常流程，只关闭自己拉起的 ComfyUI
  - Windows：子进程用 `CREATE_NEW_PROCESS_GROUP`，关闭时先发 `CTRL_BREAK_EVENT`，15s 后 `terminate`，再 `kill`
  - Windows：子进程加入 `KILL_ON_JOB_CLOSE` 作业对象，启动器被强杀时 ComfyUI 也会退出
  - Linux / macOS：新会话 + `SIGINT` 进程组
- 本机探测不走系统代理（防全局代理拦截 127.0.0.1）
- CLI：`--config`、`--no-browser`、`--no-comfyui`、`--comfyui-timeout`

### 4.8 `launch.bat`
- 纯 ASCII + CRLF（`.gitattributes` 的 `*.bat -text` 保证原样存储）
- 选择 Python：`config.json` 的 `comfyui_python`（PowerShell 读取并 Resolve-Path）→ `py -3` → `python`（用 `-c "import sys"` 排除 Microsoft Store 占位程序）
- 非 0 退出时 `pause` 方便看错误

### 4.9 前端 `web/`
- 深色（底色 `#0a0a0c`），主题渐变色（粉→紫→蓝→绿）用于品牌标志与进度条；系统字体栈（Segoe UI / 微软雅黑），无外部资源
- 顶栏：品牌 + 连接状态（已就绪 / ComfyUI 未连接 / 服务未连接）
- 舞台：用容器查询单位按比例自适应；生成中显示流动渐变背景、大号百分比、阶段文字、底部进度条，有预览帧时叠加模糊预览；完成后图片「模糊 → 清晰」出现
- 舞台悬浮操作：查看大图、保存原图、复用提示词、删除（二次点击确认，3 秒失效）
- 画廊：横向缩略图条，按 key 复用 DOM 防闪烁，滚轮横向滚动，滚到末尾加载更多（每页 60），参考图生成的带角标，生成中占位显示环形进度
- 大图：←/→ 切换、Esc 关闭、点击背景关闭、可保存 / 复用 / 删除
- 输入栏：自动增高（最多约 6 行）；输入法选词时按 Enter 不发送；发送后像聊天一样清空，**失败或停止时自动恢复**提示词与参考图
- 参考图：点击 / 拖拽（全屏遮罩）/ 粘贴；非 PNG / JPG / WEBP / BMP / GIF 格式在浏览器内转 PNG；30MB 上限
- 画幅菜单、滑块位置存在 localStorage
- 进度动画：长时间无事件（如首次加载模型）时向当前阶段上限缓慢爬升，避免卡住感
- 保存原图：优先 `showSaveFilePicker`（另存为对话框），否则普通下载
- 复用：填回提示词；文生图恢复画幅，图生图恢复参考图与滑块值
- 刷新页面或多窗口时，通过 SSE `hello` 恢复正在进行的任务进度
- 输入框占位提示「英文描述效果更佳」（Chroma 的 T5 编码器主要理解英文）

---

## 5. 测试与验证

### 5.1 自动化测试
```bat
:: Windows，用 ComfyUI 的 Python，无需 GPU、无需 pytest
C:\AI\ComfyUI\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```
结果：**88 个全部通过**（unittest 与 pytest 均通过，ResourceWarning 已清除，pyflakes 无告警，`node --check web/app.js` 通过）。

覆盖要点：
- Prompt JSON：节点类名集合、每条连线、模型名、采样参数、`EmptySD3LatentImage` 尺寸、`ImageScaleToTotalPixels` 三个参数、denoise 限幅、随机 seed、可 JSON 序列化
- 配置：默认值、示例文件与默认值一致、深度合并、错误汇总、JSON 行号、反斜杠 / 逗号提示、BOM、环境变量
- 启动器：真实拉起一个假 ComfyUI 进程 → 就绪 → 优雅关闭；启动崩溃时打印日志；跳过逻辑；代理绕过；Edge 参数；`launch.bat` 纯 ASCII + CRLF
- 端到端（假 ComfyUI）：文生图 / 图生图全流程、进度单调、旧版 ComfyUI 兼容、预览转发、删除、409 忙、停止运行中任务、停止排队任务（不误停他人）、缺模型、显存不足、任务丢失、ComfyUI 离线 503、参数校验、CSRF / Host / 路径安全、分页、SSE 流、WebSocket 重连

### 5.2 手动验证（云端 Linux）
- Playwright 驱动真实浏览器跑完整 UI 流程，**控制台零错误**：生成、停止并恢复输入、参考图、画幅跟随、大图、复用、删除确认、粘贴图片、离线状态、1000×680 小窗口
- `start.py` 自动拉起假 ComfyUI → Ctrl+C / SIGTERM 退出，退出码 0，ComfyUI 子进程无残留；日志中文正常
- 已向用户发送 4 张 UI 截图（空状态 / 生成中 / 完成 / 参考图模式）

### 5.3 无显卡演示
```bat
python -m tests.fake_comfyui --port 8188 --full-size
python start.py
```

---

## 6. 关键决策与理由

| 决策 | 理由 |
|---|---|
| 放在仓库根目录 | 用户明确要求；与 `fish-taste/` 互不影响 |
| aiohttp + 零构建前端 | ComfyUI 环境自带 aiohttp / Pillow，免安装、免构建 |
| SSE 而非 WebSocket 推送前端 | 单向推送足够，浏览器自动重连，实现简单 |
| 单任务 | 6GB 显存，ComfyUI 本身也是串行 |
| 提交在请求内同步完成 | 缺模型、缺节点等错误可直接以 HTTP 错误返回并恢复输入 |
| WebSocket + 轮询双保险 | 防止漏事件、ComfyUI 重启或崩溃时任务卡死 |
| 客户端生成 prompt_id + 事件缓存回放 | 兼容新旧版 ComfyUI，避免事件早于响应到达 |
| 参考图按 sha1 命名并上传 | ComfyUI input 目录去重，便于「复用」 |
| 不删除 ComfyUI output 文件 | 那是用户的原始存档，更安全 |
| 节点编号用数字字符串 | 与 ComfyUI 网页端导出格式一致，兼容性最好 |
| 不加 `--disable-auto-launch` 等额外参数 | 旧版 ComfyUI 不认识会启动失败；需要时用 `comfyui_extra_args` |
| 配置示例用正斜杠 | 避免 JSON 反斜杠转义陷阱 |

---

## 7. 超出需求的额外内容

- `comfyui_extra_args` 配置项（如 `["--preview-method", "latent2rgb"]` 开启实时预览，仅在 ChromaStudio 拉起 ComfyUI 时生效）
- 生成中的实时预览帧显示（需 ComfyUI 开启预览）
- Pillow 缩略图、`showSaveFilePicker` 另存为
- 重复启动时直接打开已有窗口
- Windows 作业对象兜底、代理绕过、便携版 / venv 自动识别
- CSRF / Host / 路径穿越防护
- 假 ComfyUI 服务器（测试 + 无 GPU 演示）
- 图生图允许空提示词（基于参考图自由变化）

---

## 8. 待用户在 Windows 本地验收

云端为 Linux，以下部分**无法实际运行**，需在本机确认：

1. `launch.bat` 能找到 Python 并启动（PowerShell 读取 `comfyui_python`）
2. Edge `--app` 独立窗口能否正常弹出
3. 自动拉起 ComfyUI；Ctrl+C 退出时 ComfyUI 是否被 `CTRL_BREAK_EVENT` 关闭；直接关闭黑色窗口时是否一并退出（作业对象兜底）
4. 与真实 ComfyUI-GGUF + Chroma1-HD 模型联调：
   - `CLIPLoaderGGUF` 的 `type` 是否支持 `chroma`
   - `ImageScaleToTotalPixels` 是否支持 `resolution_steps`（旧版会被忽略，不报错）
   - 若参数不兼容，界面会弹出中文错误，按提示调整或反馈错误内容
5. 6GB 显存下 1MP 生成与图生图是否稳定；首次加载模型的进度体验

---

## 9. 已知限制

- T5 编码器对中文理解有限，建议英文描述
- 刷新期间若错过 `failed` 事件，不会弹出错误提示（历史会自动刷新）
- Edge 窗口不随启动窗口关闭（关闭后界面显示「服务未连接」）
- 按 Ctrl+C 退出后，cmd 可能询问「终止批处理操作吗」，属正常现象
- 删除记录不删 ComfyUI `output` 原图

---

## 10. 获取方式

- 分支：`claude/quirky-feynman-ysim3b`
- 打包下载（需登录 GitHub，私有仓库）：
  https://github.com/zhaoqing327-lang/codex/archive/refs/heads/claude/quirky-feynman-ysim3b.zip
- 网页浏览：https://github.com/zhaoqing327-lang/codex/tree/claude/quirky-feynman-ysim3b
- 克隆：`git clone -b claude/quirky-feynman-ysim3b https://github.com/zhaoqing327-lang/codex.git ChromaStudio`
- 会话中另行发送过只含 ChromaStudio 的 `ChromaStudio.zip`（不含 fish-taste）

### 本地启动三步
1. 复制 `config.example.json` 为 `config.json`（首次运行也会自动生成）
2. 修改 `comfyui_dir`、`comfyui_python` 为本机路径（用 `/`）
3. 双击 `launch.bat`

---

## 11. 后续可选方向（未做）

- 关闭 Edge 窗口时自动退出整个应用（需独立 Edge 配置目录，有首次运行界面风险，未实现）
- 中文提示词自动翻译（需本地翻译模型，与「不下载模型」要求冲突）
- 多任务队列、批量生成
- 未创建 PR（用户未要求）
