# ChromaStudio

极简、全中文的本地 AI 生图前端。界面只有「大图预览 + 历史画廊」和底部一条输入栏，
底层直接调用本机 ComfyUI API（Chroma1-HD GGUF 模型），所有模型与采样参数都在
`config.json` 中静默设定。

- 一句话生成：Enter 发送，Shift+Enter 换行（中文输入法选词时按 Enter 不会误发送）
- 参考图：点击「参考图」、拖拽图片到窗口任意位置，或直接 Ctrl+V 粘贴
- 两个快捷胶囊：画幅比例（1:1 / 竖图 2:3 / 横图 3:2）；上传参考图后自动「跟随参考图」，
  并出现「贴近原图 ↔ 自由发挥」滑块
- 生成中按钮变为「停止」，实时进度条与百分比；历史可查看大图、保存原图、删除、一键复用

> 本仓库中的 `fish-taste/`、`reference/` 与 `README-前端开发指导（给ClaudeCode）.md`
> 属于另一个项目，与 ChromaStudio 无关，可忽略。

## 运行前提

- Windows 11，已安装可正常运行的 ComfyUI（含 `ComfyUI-GGUF` 节点）
- 以下模型已放在 ComfyUI 对应目录（**本应用不会下载任何模型，也不会改动 PyTorch**）：

| 模型 | 默认文件名 | 目录 |
|---|---|---|
| 扩散模型 | `Chroma1-HD-Q5_K_M.gguf` | `ComfyUI/models/unet`（或 `diffusion_models`） |
| 文本编码器 | `t5-v1_1-xxl-encoder-Q5_K_M.gguf` | `ComfyUI/models/clip`（或 `text_encoders`） |
| VAE | `ae.safetensors` | `ComfyUI/models/vae` |

- Python 依赖只有 `aiohttp`（可选 `Pillow` 用于画廊缩略图），**ComfyUI 的虚拟环境已自带**，
  无需额外安装。

## 快速开始

1. 拉取仓库到本地，例如 `D:\ChromaStudio`。
2. 复制 `config.example.json` 为 `config.json`（首次运行时也会自动生成），把两处路径改成你本机的：

   ```json
   "comfyui_dir": "C:/AI/ComfyUI",
   "comfyui_python": "C:/AI/ComfyUI/.venv/Scripts/python.exe",
   ```

   路径请用正斜杠 `/`，或写成双反斜杠 `C:\\AI\\ComfyUI`。
3. 双击 `launch.bat`：
   - ComfyUI 未运行时，会在后台执行 `main.py --listen 127.0.0.1 --port 8188` 并等待就绪
     （日志写入 `logs/comfyui.log`）；已在运行则直接复用；
   - 启动界面服务 `http://127.0.0.1:7860`，返回 200 后用 `msedge --app=...` 打开无地址栏的独立窗口；
   - 关闭黑色启动窗口或按 Ctrl+C 退出，**只会关闭由 ChromaStudio 自己拉起的 ComfyUI**。

也可以在命令行运行：

```bat
C:\AI\ComfyUI\.venv\Scripts\python.exe start.py            :: 完整启动
C:\AI\ComfyUI\.venv\Scripts\python.exe start.py --no-browser :: 不自动打开窗口
C:\AI\ComfyUI\.venv\Scripts\python.exe -m chromastudio      :: 只启动界面服务
```

`start.py` 本身只依赖标准库：如果用来运行它的 Python 缺少 aiohttp，会自动改用
`comfyui_python` 重新运行。`launch.bat` 选择 Python 的顺序为：`config.json` 中的
`comfyui_python` → `py -3` → `python`。

## 配置说明（config.json）

| 字段 | 默认值 | 说明 |
|---|---|---|
| `comfyui_url` | `http://127.0.0.1:8188` | ComfyUI 地址 |
| `comfyui_dir` | 空 | ComfyUI 根目录（含 `main.py`；也可填便携版根目录）。留空则不自动启动 |
| `comfyui_python` | 空 | ComfyUI 的 `python.exe`。留空时会在 `comfyui_dir` 下自动查找 `.venv` / `venv` / `python_embeded` |
| `comfyui_extra_args` | `[]` | 自动启动 ComfyUI 时追加的参数，如 `["--preview-method", "latent2rgb"]` |
| `app_host` / `app_port` | `127.0.0.1` / `7860` | 界面服务监听地址 |
| `models.unet` / `clip` / `clip_type` / `vae` | 见上表，`clip_type` 为 `chroma` | 模型文件名 |
| `defaults.steps` / `cfg` / `sampler_name` / `scheduler` | `25` / `4.0` / `euler` / `beta` | 采样参数 |
| `defaults.negative_prompt` | `low quality, blurry, ...` | 固定负向提示词 |

只需写想修改的字段，其余自动使用默认值；配置有误时启动窗口会给出中文提示（含行号）。

## 工作原理

```
浏览器（web/）──REST + SSE──▶ ChromaStudio 服务（chromastudio/，aiohttp）──HTTP + WebSocket──▶ ComfyUI
```

- **文生图**（未上传参考图）：`UnetLoaderGGUF` / `CLIPLoaderGGUF(type=chroma)` / `VAELoader` →
  `CLIPTextEncode`（正向 = 输入，负向 = 默认负向词）→ `EmptySD3LatentImage`（所选画幅，batch 1）→
  `KSampler`（随机 seed，25 步，cfg 4.0，euler / beta，denoise 1.0）→ `VAEDecode` →
  `SaveImage(filename_prefix="ChromaStudio")`
- **图生图**（上传了参考图）：先 `POST /upload/image` 取得 `name`，再
  `LoadImage` → `ImageScaleToTotalPixels(lanczos, 1.0MP, resolution_steps=16)`（防 6GB 显存 OOM）→
  `VAEEncode` 替代 `EmptySD3LatentImage`；`KSampler.denoise` = 滑块值（默认 0.65，范围 0.35 ~ 0.90）
- 通过 `ws://.../ws?clientId=...` 监听 `progress` / `executing` / `executed` / `execution_error` /
  `execution_interrupted`，换算成总进度后以 SSE 推送给界面；同时定期轮询 `/history`、`/queue` 兜底
- 完成后用 `/history/{prompt_id}` + `/view` 取回图片，缓存到 `data/images/`，并把提示词、时间、
  是否参考图、文件名等写入 `data/history.sqlite3`
- 「停止」：任务还在排队时从队列删除；正在执行时调用 `/interrupt`（只停止自己的任务）
- 若 ComfyUI 以 `--preview-method latent2rgb` / `auto` 启动，生成过程中还会显示模糊的实时预览

删除历史记录只会删除 ChromaStudio 的记录与缓存（`data/`），**不会删除** ComfyUI `output`
目录中的原始文件。

## 文件结构

```
├── launch.bat              Windows 一键启动（ASCII + CRLF）
├── start.py                启动器：拉起 / 关闭 ComfyUI、启动服务、打开 Edge 应用窗口
├── config.example.json     配置模板（复制为 config.json，后者已被 .gitignore 忽略）
├── requirements.txt        aiohttp / Pillow（ComfyUI 环境已自带）
├── chromastudio/
│   ├── config.py           配置加载与校验（标准库）
│   ├── workflow.py         文生图 / 图生图 Prompt JSON 拼装、画幅与进度映射（标准库）
│   ├── errors.py           ComfyUI 错误 → 中文提示（缺模型、缺 GGUF 节点、显存不足等）
│   ├── comfy.py            ComfyUI HTTP / WebSocket 客户端
│   ├── studio.py           任务编排：上传 → 排队 → 进度 → 取图 → 历史
│   ├── history.py          SQLite 历史记录
│   ├── server.py           Web 服务：静态页、REST API、SSE
│   └── launcher.py         ComfyUI 进程管理、端口探测、Edge 窗口（标准库）
├── web/                    零构建前端：index.html / styles.css / app.js / favicon.svg
├── tests/                  单元测试与端到端测试（含假 ComfyUI 服务器）
├── data/                   运行时生成：历史数据库、图片缓存、缩略图、参考图副本
└── logs/                   运行时生成：comfyui.log
```

## 测试

使用 ComfyUI 的 Python 即可运行（不需要 GPU，也不需要 pytest）：

```bat
C:\AI\ComfyUI\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

覆盖：文生图 / 图生图 Prompt JSON（节点类名、输入连线、`ImageScaleToTotalPixels` 参数、
denoise 限幅）、配置加载与错误提示、历史记录、启动器（拉起 / 就绪 / 优雅关闭）、
`launch.bat` 编码，以及基于假 ComfyUI 的接口端到端测试（生成、进度推送、停止、
排队删除、缺模型、显存不足、ComfyUI 离线、参数校验与安全校验）。

没有显卡时也可以用假 ComfyUI 体验界面：

```bat
python -m tests.fake_comfyui --port 8188 --full-size
python start.py
```

## 常见问题

- **提示「找不到模型文件」**：检查文件是否在上表目录，文件名是否与 `config.json` 的 `models` 完全一致。
- **提示「找不到节点 UnetLoaderGGUF / CLIPLoaderGGUF」**：安装或更新 ComfyUI-GGUF 后重启 ComfyUI。
- **提示「显存不足」**：关闭其他占用显卡的程序；图生图时参考图会先缩放到约 100 万像素。
- **中文描述效果一般**：Chroma 使用的 T5 文本编码器主要理解英文，建议用英文描述画面。
- **端口被占用**：修改 `app_port`；如果 ChromaStudio 已在运行，再次启动会直接打开已有窗口。
- **没有弹出 Edge 窗口**：手动访问 `http://127.0.0.1:7860`；也可用 `--no-browser` 启动。
