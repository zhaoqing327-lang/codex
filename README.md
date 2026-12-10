# ChromaStudio

纸面质感的本地 AI 画室：一个独立的桌面窗口，写下中文想法即可作画。底层是本机 ComfyUI
（Chroma1-HD GGUF）与本地离线多模态模型（llama.cpp `llama-server` + Qwen3-VL），
**全程离线、零外部资源、不弹任何命令行窗口**。

- **三种创作方式**：创作（文生图）、改图（参考图 + 一句话修改）、局部重绘（涂抹区域 + 一句话；
  未涂抹的像素与原图逐像素一致）
- **中文为核心**：「智能理解」开启时，本地 VLM 把中文描述 / 修图指令改写成 Chroma 擅长的英文画面描述；
  改图与局部重绘时 VLM 会真正“看图”再描述结果
- **一次多张**：1～4 张按序串行生成（同一任务只改写一次、复用结果），可随时停止
- **轻量快捷控件**：画幅（7 种）、风格（9 种）、张数、贴近原图 ↔ 自由发挥
- **作品集**：收藏、按模式筛选、中英文搜索；大图浏览、前后对比滑块、再来一张 / 以此继续改 / 复用描述
- **体验红线**：主界面不出现节点、连线、CFG、采样器、种子、模型路径等任何专业参数

> 本仓库中的 `fish-taste/`、`reference/` 与 `README-前端开发指导（给ClaudeCode）.md`
> 属于另一个项目，与 ChromaStudio 无关，可忽略。

## 运行前提

- Windows 10/11，Microsoft Edge（系统自带），已能正常运行的 ComfyUI（含 `ComfyUI-GGUF` 节点）
- ComfyUI 模型（**本应用不会下载任何模型，也不会改动 PyTorch**）：

| 模型 | 默认文件名 | 目录 |
|---|---|---|
| 扩散模型 | `Chroma1-HD-Q5_K_M.gguf` | `ComfyUI/models/unet`（或 `diffusion_models`） |
| 文本编码器 | `t5-v1_1-xxl-encoder-Q5_K_M.gguf` | `ComfyUI/models/clip`（或 `text_encoders`） |
| VAE | `ae.safetensors` | `ComfyUI/models/vae` |

- 本地理解引擎（可选，用于中文改写与看图）：llama.cpp `llama-server.exe`（已验证 b13145 Vulkan 版）、
  `Huihui-Qwen3-VL-4B-Instruct-abliterated-Q5_K_M.gguf` 与 `mmproj-F16.gguf`
- Python 依赖只有 `aiohttp` + `Pillow`，**ComfyUI 的虚拟环境已自带**，无需额外安装

## 快速开始

1. 把仓库放到本地，例如 `Z:\ChromaStudio`。
2. 复制 `config.example.json` 为 `config.json`（首次运行也会自动生成），改成你本机的路径：

   ```json
   "comfyui_dir": "C:/AI/ComfyUI",
   "comfyui_python": "C:/AI/ComfyUI/.venv/Scripts/python.exe",
   "vlm": {
     "server_bin": "Z:/ChromaStudio/vlm/bin/llama-server.exe",
     "model": "Z:/ChromaStudio/vlm/models/Huihui-Qwen3-VL-4B-Instruct-abliterated-Q5_K_M.gguf",
     "mmproj": "Z:/ChromaStudio/vlm/models/mmproj-F16.gguf"
   }
   ```

   路径请用正斜杠 `/`，或写成双反斜杠 `C:\\AI\\ComfyUI`。
3. 双击 **`install_shortcut.bat`**：在桌面与开始菜单创建「ChromaStudio」快捷方式
   （目标为 ComfyUI 虚拟环境的 `pythonw.exe` + `app_launcher.pyw`，图标 `assets/chromastudio.ico`）。
   删除快捷方式：`install_shortcut.bat --remove`。
4. 以后双击桌面图标即可：
   - 1～2 秒内弹出无地址栏的 Edge 独立窗口（独立配置目录 `data/edge_profile`），
     引擎热身期间显示纸面加载动画与已用时间；
   - ComfyUI 未运行时在后台无窗口启动（日志 `logs/comfyui.log`），已在运行则直接复用；
   - **点击窗口右上角 × 即退出**：依次停止任务 → 关闭本地理解引擎 → 关闭由本应用拉起的 ComfyUI，
     显存全部归还。启动器所在的 Windows 作业对象（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）兜底：
     即使启动器被任务管理器强制结束，子进程也会被系统一并结束。

调试时可用控制台模式（能看到日志）：

```bat
launch.bat                                                  :: 双击即可，等同下一行
C:\AI\ComfyUI\.venv\Scripts\python.exe start.py             :: 完整启动（关闭窗口即退出）
C:\AI\ComfyUI\.venv\Scripts\python.exe start.py --keep-running  :: 关闭窗口后保持后台运行
C:\AI\ComfyUI\.venv\Scripts\python.exe start.py --no-browser    :: 不打开窗口（Ctrl+C 退出）
C:\AI\ComfyUI\.venv\Scripts\python.exe -m chromastudio       :: 只启动界面服务
```

启动器本身只依赖标准库：用来运行它的 Python 缺少 aiohttp 时，会自动改用 `comfyui_python`
重新运行（桌面模式下使用同目录的 `pythonw.exe`）。桌面模式的运行日志在 `logs/chromastudio.log`，
无法启动时会弹出系统对话框说明原因。

## 本地理解引擎与显存铁律

6GB 显存放不下 ComfyUI 与 VLM 两套模型，因此 **VLM 与 ComfyUI 绝不同时常驻显存**。
每个需要改写的任务按以下顺序执行（批量生成只改写一次）：

1. `POST {comfyui}/free {"unload_models": true, "free_memory": true}`，并等待 `/system_stats`
   显示显存已释放；
2. 无窗口启动 `llama-server -m <model> --mmproj <mmproj> --host 127.0.0.1 --port 8189 -ngl 99 -c 4096`；
3. 轮询 `GET /health` 直到 200；
4. `POST /v1/chat/completions`（OpenAI 兼容格式）：
   - 有参考图：参考图摆正方向、缩放到最长边 ≤ 768 后转 JPEG，以 base64 `image_url` 连同中文指令发送，
     要求返回“修改完成后的整张图”的完整英文描述；局部重绘时还会告知涂抹区域的方位；
   - 无参考图：把中文描述改写成生动的 Chroma1-HD 英文画面描述；
   - 回复经清洗：去掉 `<think>`、前缀、引号、Markdown 与残留中文；
5. 拿到英文描述后**立即关闭 llama-server 并等待进程彻底退出、端口释放**；
6. 再把任务提交给 ComfyUI。每次提交 ComfyUI 前都会再次确认 VLM 已关闭。

原始输入（`prompt`）与改写结果（`resolved_prompt`）都会写入 SQLite，并在作品说明卡的
「AI 理解为」中展示。VLM 未配置或文件缺失时自动直接使用原文（状态胶囊会说明原因）；
运行中改写失败时任务会停下并提示原因，不会把未改写的中文悄悄送去生图。
也可以在输入栏关闭「智能理解」，直接使用原文（适合已经写好英文描述的情况）。

## 配置说明（config.json）

| 字段 | 默认值 | 说明 |
|---|---|---|
| `comfyui_url` | `http://127.0.0.1:8188` | ComfyUI 地址 |
| `comfyui_dir` | 空 | ComfyUI 根目录（含 `main.py`；也可填便携版根目录）。留空则不自动启动 |
| `comfyui_python` | 空 | ComfyUI 的 `python.exe`。留空时在 `comfyui_dir` 下自动查找 `.venv` / `venv` / `python_embeded` |
| `comfyui_extra_args` | `[]` | 自动启动 ComfyUI 时追加的参数，如 `["--preview-method", "latent2rgb"]` |
| `app_host` / `app_port` | `127.0.0.1` / `7860` | 界面服务监听地址 |
| `models.unet` / `clip` / `clip_type` / `vae` | 见上表，`clip_type` 为 `chroma` | 模型文件名 |
| `defaults.steps` / `cfg` / `sampler_name` / `scheduler` | `28` / `3.5` / `euler` / `beta` | 采样参数 |
| `defaults.negative_prompt` | `low quality, ugly, unfinished, ...` | 固定负向提示词 |
| `vlm.enabled` | `true` | 是否启用本地理解引擎 |
| `vlm.url` | `http://127.0.0.1:8189` | llama-server 监听地址 |
| `vlm.server_bin` / `model` / `mmproj` | 空 | `llama-server.exe`、主模型、视觉投影模型的路径 |
| `vlm.gpu_layers` / `ctx_size` | `99` / `4096` | 对应 `-ngl` / `-c` |
| `vlm.extra_args` | `[]` | 追加给 llama-server 的参数 |
| `vlm.startup_timeout` | `180` | 等待 `/health` 的最长秒数 |

只需写想修改的字段，其余自动使用默认值；配置有误时会给出中文提示（含行号与修改建议）。

## 工作原理

```
Edge 应用窗口（web/，零构建）──REST + SSE──▶ ChromaStudio（chromastudio/，aiohttp）
                                              ├─HTTP + WebSocket──▶ ComfyUI（Chroma1-HD）
                                              └─按需启停──────────▶ llama-server（Qwen3-VL）
```

- **创作（文生图）**：`UnetLoaderGGUF` / `CLIPLoaderGGUF(type=chroma)` / `VAELoader` →
  `CLIPTextEncode`（正向 = 英文描述 + 风格后缀，负向 = 固定负向词）→ `EmptySD3LatentImage`（所选画幅）→
  `KSampler`（28 步，cfg 3.5，euler / beta，denoise 1.0）→ `VAEDecode` → `SaveImage`
- **改图**：`LoadImage` → `ImageScaleToTotalPixels(lanczos, 1.0MP, resolution_steps=16)` →
  `VAEEncode` → `KSampler`（denoise = 「贴近原图 ↔ 自由发挥」，0.35～0.90，默认 0.65）
- **局部重绘**：遮罩先在服务端按 EXIF 摆正后的参考图尺寸用最近邻对齐（未涂抹像素严格为 0），
  再走与参考图**完全相同**的 `ImageScaleToTotalPixels`（`nearest-exact`）→ `ImageToMask(red)` →
  `SetLatentNoiseMask`（作用于 `VAEEncode` 的结果）→ `KSampler`（denoise 0.5～1.0，默认 0.9）→
  `VAEDecode` → `ImageCompositeMasked`（以缩放后的原图为底、遮罩为界合成）→ `SaveImage`。
  最后一步的合成保证遮罩外的像素与原图逐像素一致
- 任务队列严格串行（最多 8 个任务、每个任务最多 4 张），「停止」可停当前任务或全部；
  进度经 WebSocket 换算后以 SSE 推送，同时轮询 `/history`、`/queue` 兜底
- 结果缓存在 `data/images/`，参考图与遮罩副本在 `data/refs/`、`data/masks/`，记录在
  `data/history.sqlite3`（旧版数据库首次启动时自动升级）。删除作品**不会**删除 ComfyUI `output`
  目录中的原始文件

## 文件结构

```
├── app_launcher.pyw        桌面启动器（pythonw 无黑框；致命错误弹出对话框）
├── install_shortcut.bat    创建 / 删除桌面与开始菜单快捷方式（ASCII + CRLF）
├── launch.bat              控制台调试启动（ASCII + CRLF）
├── start.py                控制台启动器
├── config.example.json     配置模板（复制为 config.json，后者已被 .gitignore 忽略）
├── assets/                 应用图标 chromastudio.ico（16～256）与 512px 源图
├── chromastudio/
│   ├── app.py              启动主流程：配置 → 作业对象 → 服务 → Edge 窗口 → 关闭时清理
│   ├── procutil.py         CREATE_NO_WINDOW、KILL_ON_JOB_CLOSE 作业对象、优雅结束进程（标准库）
│   ├── launcher.py         ComfyUI 进程、端口探测、Edge 应用窗口（标准库）
│   ├── engine.py           绘画引擎托管：后台拉起、热身状态、意外退出、一键重启
│   ├── lifecycle.py        关闭窗口即退出（窗口进程 / 页面连接 / bye 信标）
│   ├── shortcut.py         快捷方式（PowerShell + WScript.Shell）
│   ├── config.py           配置加载与校验（标准库）
│   ├── workflow.py         三种模式的 Prompt JSON、画幅 / 风格预设、进度映射（标准库）
│   ├── imaging.py          参考图规范化、遮罩对齐、VLM 输入缩放、缩略图（Pillow）
│   ├── vlm.py              本地理解引擎：按需启停、多模态请求、输出清洗
│   ├── comfy.py            ComfyUI HTTP / WebSocket 客户端（含 /free、显存查询）
│   ├── studio.py           任务编排：串行队列 → 改写（显存铁律）→ 上传 → 生图 → 历史
│   ├── history.py          SQLite 作品记录（v2：改写结果、风格、遮罩、收藏）
│   ├── errors.py           ComfyUI 错误 → 中文提示
│   └── server.py           Web 服务：静态页、REST API、SSE
├── web/                    零构建前端：index.html / styles.css / app.js / painter.js / 图标
├── tools/make_icon.py      重新生成应用图标
├── tests/                  单元与端到端测试（含假 ComfyUI、假 llama-server）
├── data/                   运行时生成：作品库、图片缓存、Edge 独立配置目录
└── logs/                   运行时生成：chromastudio.log / comfyui.log / vlm.log
```

## 测试

使用 ComfyUI 的 Python 即可运行（不需要 GPU、模型或 pytest）：

```bat
C:\AI\ComfyUI\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

覆盖：VLM 启停顺序与显存铁律（`/free` → 启动 → `/health` → 改写 → 关闭并等待退出 → 才提交生图；
批量只改写一次）、真实子进程的 llama-server 启停与端口释放、多模态请求（base64 JPEG ≤ 768）与输出清洗、
局部重绘节点链与遮罩像素对齐（含 EXIF 旋转、尺寸不一致）、串行队列与停止、作品集筛选 / 收藏 / 搜索、
旧数据库升级、引擎托管与关闭窗口即退出、快捷方式脚本与图标、`.bat` 编码、配置校验，
以及主界面不出现专业参数的“体验红线”检查。

没有显卡时也可以体验界面（假 ComfyUI + 假理解引擎）：

```bat
python -m tests.fake_comfyui --port 8188 --full-size
python start.py --no-comfyui
```

把 `vlm.server_bin` 指向任意存在的文件并改用 `python tests/fake_llama.py ...` 手动运行在 8189 端口，
即可演示“AI 理解为”（端口上已有健康的服务时会直接复用、不会关闭它）。

## 常见问题

- **窗口一直显示“画室准备中”**：点状态胶囊查看引擎状态与日志末尾；常见原因是 `comfyui_dir` /
  `comfyui_python` 路径不对，或 ComfyUI 启动报错（见 `logs/comfyui.log`）。
- **提示「找不到模型文件」**：检查文件是否在上表目录、文件名是否与 `config.json` 的 `models` 完全一致。
- **提示「找不到节点 UnetLoaderGGUF / CLIPLoaderGGUF」**：安装或更新 ComfyUI-GGUF 后重启 ComfyUI。
- **「智能理解」不可用**：状态胶囊会说明原因（未配置路径 / 文件不存在 / 端口被占用）；详见 `logs/vlm.log`。
- **提示「显存不足」**：关闭其他占用显卡的程序；改图与局部重绘的参考图会先缩放到约 100 万像素。
- **端口被占用**：修改 `app_port`；ChromaStudio 已在运行时再次启动会直接打开已有窗口。
- **没有弹出窗口**：手动访问 `http://127.0.0.1:7860`；也可在控制台用 `start.py --no-browser` 排查。
