"""生成任务编排：串行任务队列 → （按需）本地 VLM 改写 → 上传 → 排队 → 监听进度 → 取图 → 写历史。

* **严格串行**：同一时间只有一个任务在处理，任务内的多张图也逐张提交 ComfyUI（6GB 显存）。
* **显存铁律**：需要 VLM 改写时，先 ``POST /free`` 让 ComfyUI 卸载模型 → 拉起 llama-server →
  改写 → 关闭 llama-server 并等待其彻底退出 → 才向 ComfyUI 提交生图；任何一次提交前都会确认
  VLM 已关闭。批量生成只改写一次，各张图复用同一段英文描述。
* 任务可随时停止：排队中直接移除；改写阶段立即结束 VLM；生图阶段排队中从 ComfyUI 队列删除、
  执行中只中断自己的 prompt。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import struct
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import imaging
from . import workflow as wf
from .comfy import ComfyClient, ComfyUIError, ComfyUIUnavailable
from .config import AppConfig
from .errors import describe_execution_error
from .history import HistoryStore
from .imaging import ImagingError, png_size, sniff_image  # noqa: F401 - 兼容旧导入
from .vlm import RewriteRequest, VLMError, VLMServer

log = logging.getLogger("chromastudio.studio")

ACTIVE_STATES = ("submitting", "queued", "running")
MAX_QUEUE = 8
MAX_COUNT = 4


class StudioError(Exception):
    def __init__(self, message: str, *, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def parse_preview(payload: bytes) -> tuple[str, bytes] | None:
    """解析 ComfyUI 的二进制预览帧，返回 (MIME, 图片字节)。"""
    if len(payload) < 8:
        return None
    (event_type,) = struct.unpack(">I", payload[:4])
    if event_type == 1:  # PREVIEW_IMAGE：4 字节图片类型 + 图片
        (image_type,) = struct.unpack(">I", payload[4:8])
        mime = "image/png" if image_type == 2 else "image/jpeg"
        return mime, payload[8:]
    if event_type == 4:  # PREVIEW_IMAGE_WITH_METADATA：4 字节元数据长度 + JSON + 图片
        (meta_len,) = struct.unpack(">I", payload[4:8])
        meta_end = 8 + meta_len
        if meta_end > len(payload):
            return None
        mime = "image/jpeg"
        try:
            meta = json.loads(payload[8:meta_end].decode("utf-8"))
            mime = str(meta.get("image_type") or mime)
        except (ValueError, UnicodeDecodeError, AttributeError):
            pass
        return mime, payload[meta_end:]
    return None


# ---- 事件分发 -------------------------------------------------------------------


class EventHub:
    """把服务器事件广播给所有 SSE 订阅者。"""

    def __init__(self, queue_size: int = 256):
        self._subscribers: set[asyncio.Queue[tuple[str, Any] | None]] = set()
        self._queue_size = queue_size

    def subscribe(self) -> asyncio.Queue[tuple[str, Any] | None]:
        queue: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue(self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[tuple[str, Any] | None]) -> None:
        self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event: str, data: Any) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait((event, data))
            except asyncio.QueueFull:
                if event == "preview":
                    continue  # 预览帧可丢弃
                try:
                    queue.get_nowait()
                    queue.put_nowait((event, data))
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    def close(self) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(None)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass


# ---- 可替换的依赖（便于测试） --------------------------------------------------------


class RewriteEngine(Protocol):
    running: bool

    def availability(self) -> tuple[bool, str]: ...
    async def start(self) -> None: ...
    async def rewrite(self, request: RewriteRequest) -> str: ...
    async def stop(self) -> None: ...
    async def close(self) -> None: ...
    def kill_now(self) -> None: ...


class EngineState(Protocol):
    state: str

    def snapshot(self) -> dict[str, Any]: ...


# ---- 任务 -------------------------------------------------------------------------


@dataclass
class Run:
    """一次 ComfyUI 执行（一张图）。"""

    seed: int
    prompt_id: str | None = None
    status: str = "submitting"
    stage: str = "提交中"
    percent: float = 0.0
    cap: float = 2.0
    current_node: str | None = None
    outputs: dict[str, Any] = field(default_factory=dict)
    outcome: str | None = None  # success / error / cancelled
    error: str | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class Task:
    """用户的一次提交：一段描述 + 可选参考图 / 遮罩，生成 count 张图。"""

    id: str
    prompt: str
    mode: str  # txt2img / img2img / inpaint
    count: int = 1
    style: str = wf.DEFAULT_STYLE
    smart: bool = True
    aspect: str | None = None
    width: int | None = None
    height: int | None = None
    denoise: float | None = None
    reference: imaging.PreparedImage | None = None
    reference_file: str | None = None
    mask: imaging.PreparedMask | None = None
    mask_file: str | None = None
    resolved_prompt: str | None = None
    final_prompt: str | None = None
    rewrite: bool = False  # 本任务是否需要 VLM 改写
    variation_of: int | None = None
    status: str = "queued"  # queued / waiting / preparing / rewriting / running
    stage: str = "排队中"
    percent: float = 0.0
    cap: float = 0.5
    index: int = 0
    done_count: int = 0
    record_ids: list[int] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    cancel_requested: bool = False
    cancel_requested_at: float | None = None
    run: Run | None = None

    @property
    def offset(self) -> float:
        return wf.REWRITE_SHARE if self.rewrite else 0.0

    def overall(self, run_percent: float) -> float:
        share = (100.0 - self.offset) / max(1, self.count)
        value = self.offset + share * (self.index + max(0.0, min(100.0, run_percent)) / 100.0)
        return min(99.5, value)

    def snapshot(self, position: int | None = None) -> dict[str, Any]:
        stopping = self.cancel_requested
        return {
            "id": self.id,
            "status": "stopping" if stopping else self.status,
            "stage": "正在停止" if stopping else self.stage,
            "percent": round(self.percent, 2),
            "cap": round(max(self.cap, self.percent), 2),
            "mode": self.mode,
            "prompt": self.prompt,
            "resolved_prompt": self.resolved_prompt,
            "rewrite": self.rewrite,
            "style": self.style,
            "aspect": self.aspect,
            "width": self.width,
            "height": self.height,
            "denoise": self.denoise,
            "count": self.count,
            "index": self.index,
            "done_count": self.done_count,
            "position": position,
            "variation_of": self.variation_of,
            "created_at": self.created_at,
        }


class _TaskCancelled(Exception):
    pass


class Studio:
    """串行任务编排器。"""

    def __init__(self, config: AppConfig, *, comfy: ComfyClient | None = None,
                 store: HistoryStore | None = None, hub: EventHub | None = None,
                 vlm: RewriteEngine | None = None, engine: EngineState | None = None):
        self.config = config
        self.data_dir = Path(config.data_dir)
        self.images_dir = self.data_dir / "images"
        self.thumbs_dir = self.data_dir / "thumbs"
        self.refs_dir = self.data_dir / "refs"
        self.masks_dir = self.data_dir / "masks"
        for directory in (self.images_dir, self.thumbs_dir, self.refs_dir, self.masks_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.comfy = comfy or ComfyClient(config.comfyui_url)
        self.store = store or HistoryStore(self.data_dir / "history.sqlite3")
        self.hub = hub or EventHub()
        self.vlm: RewriteEngine = vlm or VLMServer(config.vlm)  # type: ignore[assignment]
        self.engine = engine
        self.queue: list[Task] = []
        self.current: Task | None = None
        self.online = False
        self.diagnostics: list[str] = []
        self.poll_interval_online = 3.0
        self.poll_interval_offline = 1.0
        self.offline_grace = 20.0  # 任务进行中 ComfyUI 失联超过该秒数则判定失败
        self.cancel_grace = 10.0
        self.preview_interval = 0.25
        self.engine_wait_timeout = 900.0  # 等待绘画引擎启动的最长时间
        self.vram_settle_timeout = 6.0  # /free 后等待显存真正释放的最长时间
        self.vram_settle_min = 0.6
        self._ws_task: asyncio.Task[None] | None = None
        self._worker: asyncio.Task[None] | None = None
        self._phase: asyncio.Task[Any] | None = None
        self._wakeup = asyncio.Event()
        self._online_event = asyncio.Event()
        self._orphans: dict[str, list[tuple[str, Any]]] = {}
        self._last_preview = 0.0
        self._closing = False
        self._preflight_task: asyncio.Task[None] | None = None

    # ---- 生命周期 ---------------------------------------------------------------
    async def start(self) -> None:
        await self.comfy.start()
        self._ws_task = asyncio.create_task(self.comfy.run_events(self), name="comfyui-ws")
        self._worker = asyncio.create_task(self._work_loop(), name="studio-worker")

    async def close(self) -> None:
        self._closing = True
        for task in list(self.queue):
            self._end_task(task, "cancelled")
        self.queue.clear()
        current = self.current
        if current is not None and current.run is not None and current.run.prompt_id \
                and current.status == "running":
            try:  # 应用退出：只中断自己的任务（ComfyUI 若由我们拉起，随后也会被关闭）
                await asyncio.wait_for(self.comfy.interrupt(current.run.prompt_id), 2.0)
            except (ComfyUIError, asyncio.TimeoutError):
                pass
        for task in (self._phase, self._worker, self._ws_task, self._preflight_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        try:
            await asyncio.wait_for(self.vlm.close(), 15.0)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            self.vlm.kill_now()
        await self.comfy.close()
        self.hub.close()
        self.store.close()

    # ---- 状态 -------------------------------------------------------------------------
    def vlm_status(self) -> dict[str, Any]:
        available, reason = self.vlm.availability()
        return {"available": available, "reason": reason,
                "running": bool(getattr(self.vlm, "running", False))}

    def task_snapshots(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if self.current is not None:
            items.append(self.current.snapshot(0))
        for i, task in enumerate(self.queue, start=1):
            items.append(task.snapshot(i))
        return items

    def engine_status(self) -> dict[str, Any]:
        if self.engine is None:
            return {"state": "external" if self.online else "unmanaged", "message": "",
                    "managed": False}
        return self.engine.snapshot()

    def status(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "comfyui_url": self.config.comfyui_url,
            "tasks": self.task_snapshots(),
            "engine": self.engine_status(),
            "vlm": self.vlm_status(),
            "diagnostics": list(self.diagnostics),
        }

    def publish_status(self) -> None:
        self.hub.publish("status", {"online": self.online, "engine": self.engine_status(),
                                    "vlm": self.vlm_status(),
                                    "diagnostics": list(self.diagnostics)})

    def _publish_task(self, task: Task) -> None:
        if task is self.current:
            self.hub.publish("task", task.snapshot(0))
        elif task in self.queue:
            self.hub.publish("task", task.snapshot(self.queue.index(task) + 1))

    def _publish_positions(self) -> None:
        for i, task in enumerate(self.queue, start=1):
            self.hub.publish("task", task.snapshot(i))

    def _set_online(self, online: bool) -> None:
        if self.online != online:
            self.online = online
            if online:
                self._online_event.set()
            else:
                self._online_event.clear()
            self.publish_status()

    @property
    def busy(self) -> bool:
        return self.current is not None or bool(self.queue)

    # ---- WebSocket 事件处理（EventHandler 协议） ------------------------------
    async def on_connected(self) -> None:
        self._set_online(True)
        if self._preflight_task is None or self._preflight_task.done():
            self._preflight_task = asyncio.create_task(self.preflight(), name="preflight")

    async def on_disconnected(self) -> None:
        self._set_online(False)

    async def on_event(self, event_type: str, data: Any) -> None:
        task = self.current
        run = task.run if task else None
        if task is None or run is None or not isinstance(data, dict):
            return
        prompt_id = data.get("prompt_id")
        if prompt_id is None:
            return
        prompt_id = str(prompt_id)
        if run.prompt_id != prompt_id:
            # 旧版 ComfyUI 会忽略自定义 prompt_id：在拿到真实编号前先缓存事件
            if run.status == "submitting" and len(self._orphans) < 16:
                bucket = self._orphans.setdefault(prompt_id, [])
                if len(bucket) < 256:
                    bucket.append((event_type, data))
            return
        self._apply_event(task, run, event_type, data)

    async def on_binary(self, payload: bytes) -> None:
        task = self.current
        run = task.run if task else None
        if task is None or run is None or run.status != "running" \
                or self.hub.subscriber_count == 0:
            return
        now = time.monotonic()
        if now - self._last_preview < self.preview_interval:
            return
        parsed = parse_preview(payload)
        if not parsed or not parsed[1]:
            return
        self._last_preview = now
        mime, image = parsed
        encoded = base64.b64encode(image).decode("ascii")
        self.hub.publish("preview", {"task_id": task.id, "src": f"data:{mime};base64,{encoded}"})

    # ---- 进度 ------------------------------------------------------------------------
    def _phase_stage(self, task: Task, stage: wf.Stage) -> None:
        """改写 / 等待阶段：直接以总进度表示。"""
        task.stage = stage.label
        task.percent = max(task.percent, stage.start)
        task.cap = max(task.percent, stage.end)
        self._publish_task(task)

    def _advance(self, task: Task, run: Run, stage: wf.Stage, percent: float | None = None) -> None:
        run.stage = stage.label
        target = stage.start if percent is None else percent
        run.percent = max(run.percent, min(target, 99.5))
        run.cap = max(run.percent, stage.end)
        self._sync(task, run)

    def _sync(self, task: Task, run: Run) -> None:
        task.stage = run.stage
        task.percent = max(task.percent, task.overall(run.percent))
        task.cap = max(task.percent, task.overall(run.cap))

    def _apply_event(self, task: Task, run: Run, event_type: str, data: dict[str, Any]) -> None:
        if run.finished.is_set():
            return
        if event_type == "execution_start":
            run.status = "running"
            self._advance(task, run, wf.STAGE_PREPARING)
        elif event_type == "executing":
            node = data.get("node")
            if node is None:
                self._finish(run, "success")
                return
            run.status = "running"
            run.current_node = str(node)
            stage = wf.stage_for_node(node)
            if stage:
                self._advance(task, run, stage)
        elif event_type == "progress":
            node = data.get("node") or run.current_node
            if str(node) == wf.SAMPLER:
                run.status = "running"
                value, maximum = data.get("value"), data.get("max")
                percent = wf.sampling_percent(value, maximum)
                self._advance(task, run, wf.STAGE_SAMPLING, percent)
                try:
                    next_percent = wf.sampling_percent(float(value) + 1, maximum)
                    run.cap = max(run.percent, next_percent)
                    self._sync(task, run)
                except (TypeError, ValueError):
                    pass
        elif event_type == "executed":
            node = data.get("node")
            output = data.get("output")
            if node is not None and isinstance(output, dict):
                run.outputs[str(node)] = output
            return
        elif event_type == "execution_success":
            self._advance(task, run, wf.STAGE_FINISHING)
            self._finish(run, "success")
            return
        elif event_type == "execution_error":
            self._finish(run, "error", describe_execution_error(data))
            return
        elif event_type == "execution_interrupted":
            self._finish(run, "cancelled")
            return
        else:
            return
        self._publish_task(task)

    @staticmethod
    def _finish(run: Run, outcome: str, error: str | None = None) -> None:
        if run.finished.is_set():
            return
        run.outcome = outcome
        run.error = error
        run.finished.set()

    # ---- 提交 -------------------------------------------------------------------------
    def _engine_starting(self) -> bool:
        # idle：引擎托管已创建、后台启动任务即将开始（窗口打开的瞬间）
        return self.engine is not None and self.engine.state in ("idle", "starting")

    async def submit(self, *, prompt: str, aspect: str | None = None, denoise: Any = None,
                     reference: bytes | None = None, mask: bytes | None = None,
                     style: str | None = None, count: Any = 1, smart: Any = True,
                     variation_of: Any = None) -> dict[str, Any]:
        """校验并加入串行队列，返回任务快照；进度与结果通过事件推送。"""
        if len(self.queue) + (1 if self.current else 0) >= MAX_QUEUE:
            raise StudioError(f"队列已满（最多 {MAX_QUEUE} 个任务），请等待完成后再提交。",
                              status=409, code="queue_full")
        if not self.online and not self._engine_starting():
            raise ComfyUIUnavailable(self.config.comfyui_url, "offline")
        try:
            count_value = int(str(count).strip() or 1) if count is not None else 1
        except ValueError:
            raise StudioError("生成张数无效。", code="bad_option") from None
        if not 1 <= count_value <= MAX_COUNT:
            raise StudioError(f"一次最多生成 {MAX_COUNT} 张。", code="bad_option")
        smart_flag = str(smart).strip().lower() not in ("0", "false", "no", "off", "")

        if variation_of not in (None, ""):
            task = await self._variation_task(variation_of, count_value)
        else:
            task = await self._new_task(prompt=prompt, aspect=aspect, denoise=denoise,
                                        reference=reference, mask=mask, style=style,
                                        count=count_value, smart=smart_flag)

        # 只有在 VLM 可用时才计划改写；批量生成也只改写一次
        if task.resolved_prompt is None and task.smart and self.vlm.availability()[0] \
                and (task.prompt or task.reference is not None):
            task.rewrite = True

        self.queue.append(task)
        self._publish_task(task)
        self._wakeup.set()
        return task.snapshot(len(self.queue) if self.current else 0)

    async def _new_task(self, *, prompt: str, aspect: str | None, denoise: Any,
                        reference: bytes | None, mask: bytes | None, style: str | None,
                        count: int, smart: bool) -> Task:
        prompt = (prompt or "").strip()
        if mask is not None and reference is None:
            raise StudioError("局部重绘需要先上传参考图。", code="mask_without_image")
        mode = "inpaint" if mask is not None else ("img2img" if reference else "txt2img")
        if not prompt and mode == "txt2img":
            raise StudioError("请先输入一句画面描述。", code="empty_prompt")
        try:
            style_key = wf.get_style(style).key
            if mode == "txt2img":
                preset = wf.get_aspect(aspect)
                task = Task(id=uuid.uuid4().hex, prompt=prompt, mode=mode, count=count,
                            style=style_key, smart=smart, aspect=preset.key,
                            width=preset.width, height=preset.height)
            else:
                task = Task(id=uuid.uuid4().hex, prompt=prompt, mode=mode, count=count,
                            style=style_key, smart=smart, denoise=wf.clamp_denoise(denoise, mode))
        except ValueError as exc:
            raise StudioError(str(exc), code="bad_option") from None

        if reference is not None:
            if not sniff_image(reference):
                raise StudioError("不支持的参考图格式，请使用 PNG / JPG / WEBP 图片。",
                                  code="bad_image")
            try:
                prepared = await asyncio.to_thread(imaging.prepare_reference, reference)
                if mask is not None:
                    task.mask = await asyncio.to_thread(
                        imaging.prepare_mask, mask, (prepared.width, prepared.height))
            except ImagingError as exc:
                raise StudioError(str(exc), code="bad_image" if mask is None else "bad_mask") \
                    from None
            task.reference = prepared
            await self._store_inputs(task)
        return task

    async def _store_inputs(self, task: Task) -> None:
        """参考图 / 遮罩按内容哈希保存副本（复用、再来一张、对比原图都依赖它）。"""
        if task.reference is not None:
            digest = hashlib.sha1(task.reference.data).hexdigest()[:16]
            task.reference_file = f"{digest}{task.reference.ext}"
            path = self.refs_dir / task.reference_file
            if not path.exists():
                await asyncio.to_thread(path.write_bytes, task.reference.data)
            if task.mode != "txt2img":
                task.width, task.height = (wf.scaled_size(task.reference.width,
                                                          task.reference.height)
                                           if task.reference.width else (None, None))
        if task.mask is not None:
            digest = hashlib.sha1(task.mask.data).hexdigest()[:16]
            task.mask_file = f"{digest}.png"
            path = self.masks_dir / task.mask_file
            if not path.exists():
                await asyncio.to_thread(path.write_bytes, task.mask.data)

    async def _variation_task(self, record_id: Any, count: int) -> Task:
        """「再来一张」：复用记录的改写结果、参考图、遮罩与设置，只换随机种子（不再调用 VLM）。"""
        try:
            rid = int(record_id)
        except (TypeError, ValueError):
            raise StudioError("记录编号无效。", code="bad_param") from None
        record = self.store.get(rid)
        if record is None:
            raise StudioError("记录不存在或已被删除。", status=404, code="not_found")
        mode = record["mode"]
        style = record.get("style") or wf.DEFAULT_STYLE
        task = Task(id=uuid.uuid4().hex, prompt=record["prompt"] or "", mode=mode, count=count,
                    style=style if style in wf.STYLE_PRESETS else wf.DEFAULT_STYLE,
                    smart=False, variation_of=rid)
        task.resolved_prompt = record.get("resolved_prompt")
        if mode == "txt2img":
            preset = wf.ASPECT_PRESETS.get(record.get("aspect") or "") \
                or wf.get_aspect(None)
            task.aspect, task.width, task.height = preset.key, preset.width, preset.height
            if not task.prompt and not task.resolved_prompt:
                raise StudioError("这条记录没有描述，无法再来一张。", code="empty_prompt")
            return task

        task.denoise = wf.clamp_denoise(record.get("denoise"), mode)
        ref_name = record.get("reference_file")
        ref_path = self.refs_dir / ref_name if ref_name else None
        if ref_path is None or not ref_path.is_file():
            raise StudioError("原参考图已不存在，无法再来一张。", status=404, code="missing_reference")
        data = await asyncio.to_thread(ref_path.read_bytes)
        try:
            task.reference = await asyncio.to_thread(imaging.prepare_reference, data)
            if mode == "inpaint":
                mask_name = record.get("mask_file")
                mask_path = self.masks_dir / mask_name if mask_name else None
                if mask_path is None or not mask_path.is_file():
                    raise StudioError("原涂抹区域已不存在，无法再来一张。", status=404,
                                      code="missing_mask")
                mask_data = await asyncio.to_thread(mask_path.read_bytes)
                task.mask = await asyncio.to_thread(
                    imaging.prepare_mask, mask_data,
                    (task.reference.width, task.reference.height))
        except ImagingError as exc:
            raise StudioError(str(exc), code="bad_image") from None
        await self._store_inputs(task)
        return task

    # ---- 停止 -------------------------------------------------------------------------
    async def cancel(self, task_id: str | None = None) -> list[dict[str, Any]]:
        """停止任务：不指定 task_id 时停止全部（当前任务 + 排队任务）。返回被停止的任务快照。"""
        stopped: list[dict[str, Any]] = []
        targets = [t for t in self.queue if task_id in (None, t.id)]
        for task in targets:
            self.queue.remove(task)
            stopped.append(task.snapshot())
            self._end_task(task, "cancelled")
        if targets:
            self._publish_positions()
        current = self.current
        if current is not None and task_id in (None, current.id):
            if not current.cancel_requested:
                current.cancel_requested = True
                current.cancel_requested_at = time.monotonic()
                self._publish_task(current)
                if current.status in ("waiting", "preparing", "rewriting"):
                    if self._phase is not None and not self._phase.done():
                        self._phase.cancel()
                elif current.run is not None and current.run.status in ("queued", "running"):
                    await self._abort_remote(current.run)
            stopped.append(current.snapshot(0))
        return stopped

    async def _abort_remote(self, run: Run) -> None:
        if not run.prompt_id or run.finished.is_set():
            return
        try:
            running, pending = await self.comfy.get_queue()
            if run.prompt_id in pending:
                await self.comfy.delete_queued([run.prompt_id])
                self._finish(run, "cancelled")
            elif run.prompt_id in running or run.status == "running":
                await self.comfy.interrupt(run.prompt_id)
            # 两者都不在：可能刚好完成，交给轮询判定
        except ComfyUIUnavailable:
            self._finish(run, "cancelled")
        except ComfyUIError as exc:
            log.warning("停止任务失败：%s", exc.message)

    def _end_task(self, task: Task, outcome: str, message: str | None = None) -> None:
        self.hub.publish("task_end", {"task_id": task.id, "outcome": outcome,
                                      "message": message, "done_count": task.done_count,
                                      "count": task.count, "record_ids": list(task.record_ids)})

    # ---- 工作循环 ---------------------------------------------------------------------
    async def _work_loop(self) -> None:
        while not self._closing:
            if not self.queue:
                self._wakeup.clear()
                await self._wakeup.wait()
                continue
            task = self.queue.pop(0)
            self.current = task
            self._publish_positions()
            try:
                await self._process(task)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 单个任务异常不影响后续任务
                log.exception("任务处理异常")
                self._end_task(task, "failed", "生成失败：服务内部错误，请查看日志。")
            finally:
                task.run = None
                if self.current is task:
                    self.current = None

    async def _process(self, task: Task) -> None:
        outcome, message = "done", None
        try:
            await self._run_phase(task, self._prepare(task))
            if task.rewrite:
                await self._run_phase(task, self._rewrite(task))
            task.final_prompt = wf.compose_prompt(task.resolved_prompt or task.prompt, task.style)
            uploaded = await self._run_phase(task, self._upload(task))
            for index in range(task.count):
                if task.cancel_requested:
                    raise _TaskCancelled
                task.index = index
                task.status = "running"
                run = Run(seed=wf.random_seed())
                task.run = run
                self._advance(task, run, wf.STAGE_QUEUED)
                self._publish_task(task)
                result = await self._execute(task, run, uploaded)
                if result == "cancelled":
                    raise _TaskCancelled
                task.done_count += 1
        except _TaskCancelled:
            outcome = "cancelled"
        except asyncio.CancelledError:
            if self._closing:
                raise
            outcome = "cancelled"
        except (ComfyUIError, StudioError) as exc:
            outcome, message = "failed", exc.message
        except VLMError as exc:
            outcome = "failed"
            message = exc.message
            if exc.code not in ("vlm_unavailable",):
                message += "（可在输入栏关闭「智能理解」后直接生成）"
        except ImagingError as exc:
            outcome, message = "failed", str(exc)
        if task.cancel_requested and outcome == "failed":
            outcome, message = "cancelled", None
        self._end_task(task, outcome, message)

    async def _run_phase(self, task: Task, coro: Any) -> Any:
        """在可被「停止」取消的子任务中执行准备 / 改写 / 上传阶段。"""
        if task.cancel_requested:
            coro.close()
            raise _TaskCancelled
        self._phase = asyncio.create_task(coro)
        try:
            return await self._phase
        except asyncio.CancelledError:
            if self._closing or not task.cancel_requested:
                raise
            raise _TaskCancelled from None
        finally:
            self._phase = None

    async def _prepare(self, task: Task) -> None:
        """等待绘画引擎就绪（启动初期提交的任务在此排队等待）。"""
        if self.online:
            return
        task.status = "waiting"
        self._phase_stage(task, wf.STAGE_WAIT_ENGINE)
        deadline = time.monotonic() + (self.engine_wait_timeout if self._engine_starting()
                                       else self.offline_grace)
        while not self.online:
            if self.engine is not None and self.engine.state == "failed":
                message = self.engine.snapshot().get("message") or "绘画引擎启动失败。"
                raise StudioError(message, status=503, code="engine_failed")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ComfyUIUnavailable(self.config.comfyui_url, "offline")
            try:
                await asyncio.wait_for(self._online_event.wait(), min(1.0, remaining))
            except asyncio.TimeoutError:
                if self._engine_starting():
                    deadline = max(deadline, time.monotonic() + 5)

    async def _settle_vram(self) -> None:
        """/free 是异步执行的：短暂轮询 /system_stats，直到 PyTorch 保留的显存明显下降。"""
        begin = time.monotonic()
        await asyncio.sleep(self.vram_settle_min)
        last: int | None = None
        while time.monotonic() - begin < self.vram_settle_timeout:
            reserved = await self.comfy.torch_vram_reserved()
            if reserved is None or reserved < 512 * 1024 * 1024:
                return
            if last is not None and reserved == last:
                return
            last = reserved
            await asyncio.sleep(0.5)

    async def _rewrite(self, task: Task) -> None:
        """显存铁律：/free → 启动 VLM → 改写 → 关闭 VLM 并等待彻底退出。"""
        task.status = "rewriting"
        request_image: bytes | None = None
        region: str | None = None
        if task.reference is not None:
            request_image, _ = await asyncio.to_thread(imaging.to_vlm_jpeg, task.reference.data)
            if task.mask is not None:
                region = imaging.describe_region(task.mask.bbox,
                                                 (task.mask.width, task.mask.height),
                                                 task.mask.coverage)
        request = RewriteRequest(instruction=task.prompt, mode=task.mode,
                                 image_jpeg=request_image, region=region)

        self._phase_stage(task, wf.STAGE_FREE_VRAM)
        await self.comfy.free(unload_models=True, free_memory=True)
        await self._settle_vram()
        try:
            self._phase_stage(task, wf.STAGE_VLM_START)
            await self.vlm.start()
            self._phase_stage(task, wf.STAGE_VLM_THINK_IMAGE if request_image
                              else wf.STAGE_VLM_THINK)
            text = await self.vlm.rewrite(request)
            task.resolved_prompt = text
            log.info("改写完成：%s → %s", task.prompt[:60], text[:120])
        finally:
            # 无论成功、失败还是被停止，都要关闭 VLM 并等待进程彻底退出
            self._phase_stage(task, wf.STAGE_VLM_STOP)
            await asyncio.shield(self.vlm.stop())
        self._publish_task(task)

    async def _ensure_vlm_stopped(self) -> None:
        """向 ComfyUI 提交前的最后一道保险：VLM 必须已经完全退出。"""
        await self.vlm.stop()

    async def _upload(self, task: Task) -> dict[str, str]:
        task.status = "preparing"
        names: dict[str, str] = {}
        if task.reference is not None and task.reference_file:
            names["image"] = await self.comfy.upload_image(
                task.reference.data, f"chromastudio_ref_{task.reference_file}",
                task.reference.mime)
        if task.mask is not None and task.mask_file:
            names["mask"] = await self.comfy.upload_image(
                task.mask.data, f"chromastudio_mask_{task.mask_file}", "image/png")
        return names

    def _graph(self, task: Task, run: Run, uploaded: dict[str, str]) -> dict[str, Any]:
        prompt = task.final_prompt or ""
        models, defaults = self.config.models, self.config.defaults
        if task.mode == "inpaint":
            return wf.build_inpaint(prompt, image_name=uploaded["image"],
                                    mask_name=uploaded["mask"], denoise=task.denoise or 1.0,
                                    models=models, defaults=defaults, seed=run.seed)
        if task.mode == "img2img":
            return wf.build_img2img(prompt, image_name=uploaded["image"],
                                    denoise=task.denoise or wf.DENOISE_DEFAULT,
                                    models=models, defaults=defaults, seed=run.seed)
        return wf.build_txt2img(prompt, models=models, defaults=defaults,
                                width=task.width or 1024, height=task.height or 1024,
                                seed=run.seed)

    async def _execute(self, task: Task, run: Run, uploaded: dict[str, str]) -> str:
        """提交一张图并等待结果；成功时写入历史并推送 done。返回 success / cancelled。"""
        await self._ensure_vlm_stopped()
        graph = self._graph(task, run, uploaded)
        self._orphans.clear()
        run.prompt_id = str(uuid.uuid4())
        real_id = await self.comfy.queue_prompt(graph, prompt_id=run.prompt_id)
        run.prompt_id = real_id
        if run.status == "submitting":  # 新版 ComfyUI 可能已经推送了 execution_start 等事件
            run.status = "queued"
            self._advance(task, run, wf.STAGE_QUEUED)
        for event_type, data in self._orphans.pop(run.prompt_id, []):
            self._apply_event(task, run, event_type, data)
        self._orphans.clear()
        self._publish_task(task)
        if task.cancel_requested:
            await self._abort_remote(run)

        await self._wait_for_outcome(task, run)
        if run.outcome == "cancelled":
            return "cancelled"
        if run.outcome != "success":
            raise ComfyUIError(run.error or "生成失败：ComfyUI 执行出错。")
        run.status = "running"
        self._advance(task, run, wf.STAGE_FINISHING)
        self._publish_task(task)
        record = await self._collect_result(task, run)
        task.record_ids.append(record["id"])
        self.hub.publish("done", {"task_id": task.id, "index": task.index, "count": task.count,
                                  "record": self.serialize(record)})
        return "success"

    async def _wait_for_outcome(self, task: Task, run: Run) -> None:
        """等待 WebSocket 事件给出结果；同时定期轮询 /history 与 /queue 兜底。"""
        assert run.prompt_id
        missing = 0
        unreachable_since: float | None = None
        while not run.finished.is_set():
            interval = self.poll_interval_online if self.online else self.poll_interval_offline
            try:
                await asyncio.wait_for(run.finished.wait(), interval)
                break
            except asyncio.TimeoutError:
                pass

            if task.cancel_requested and task.cancel_requested_at is not None:
                if time.monotonic() - task.cancel_requested_at > self.cancel_grace:
                    self._finish(run, "cancelled")
                    break

            try:
                entry = await self.comfy.get_history(run.prompt_id)
                unreachable_since = None
                if entry is not None:
                    self._apply_history(run, entry)
                    continue
                running, pending = await self.comfy.get_queue()
                if run.prompt_id in running or run.prompt_id in pending:
                    missing = 0
                    if run.prompt_id in running and run.status == "queued":
                        run.status = "running"
                        self._advance(task, run, wf.STAGE_PREPARING)
                        self._publish_task(task)
                    continue
                missing += 1
                if missing >= 2:
                    if task.cancel_requested:
                        self._finish(run, "cancelled")
                    else:
                        self._finish(run, "error",
                                     "任务已从 ComfyUI 队列中消失（ComfyUI 可能已重启），请重新生成。")
            except ComfyUIUnavailable:
                now = time.monotonic()
                unreachable_since = unreachable_since or now
                if task.cancel_requested:
                    self._finish(run, "cancelled")
                elif now - unreachable_since > self.offline_grace:
                    self._finish(run, "error",
                                 "与 ComfyUI 的连接已中断（可能因显存或内存不足而崩溃），请检查 ComfyUI 后重试。")
            except ComfyUIError as exc:
                log.debug("轮询任务状态失败：%s", exc.message)

    def _apply_history(self, run: Run, entry: dict[str, Any]) -> None:
        status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
        messages = status.get("messages") or []
        for message in messages:
            if not (isinstance(message, (list, tuple)) and len(message) >= 2):
                continue
            kind, data = message[0], message[1]
            if kind == "execution_error":
                self._finish(run, "error", describe_execution_error(data))
                return
            if kind == "execution_interrupted":
                self._finish(run, "cancelled")
                return
        status_str = status.get("status_str")
        if status_str == "error":
            self._finish(run, "error", "生成失败：ComfyUI 执行出错。")
        elif status.get("completed") or status_str == "success" or entry.get("outputs"):
            self._finish(run, "success")

    async def _collect_result(self, task: Task, run: Run) -> dict[str, Any]:
        assert run.prompt_id
        images: list[dict[str, Any]] = []
        for attempt in range(10):
            entry = await self.comfy.get_history(run.prompt_id)
            if entry:
                images = wf.find_output_images(entry.get("outputs"))
                if images:
                    break
            await asyncio.sleep(0.2 + 0.1 * attempt)
        if not images:
            images = wf.find_output_images(run.outputs)
        if not images:
            raise ComfyUIError("ComfyUI 已完成任务，但没有返回图片。")

        image = images[0]
        filename = str(image["filename"])
        subfolder = str(image.get("subfolder") or "")
        data = await self.comfy.view(filename, subfolder, str(image.get("type") or "output"))
        ext = (sniff_image(data) or (".png", ""))[0]
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        local_name = f"{stamp}-{task.id[:8]}-{task.index + 1}{ext}"
        await asyncio.to_thread((self.images_dir / local_name).write_bytes, data)
        size = png_size(data) or (task.width, task.height)

        return self.store.add(
            prompt=task.prompt,
            mode=task.mode,
            aspect=task.aspect,
            width=size[0],
            height=size[1],
            denoise=task.denoise,
            seed=run.seed,
            image_file=local_name,
            reference_file=task.reference_file,
            comfy_filename=filename,
            comfy_subfolder=subfolder,
            prompt_id=run.prompt_id,
            resolved_prompt=task.resolved_prompt,
            final_prompt=task.final_prompt,
            style=task.style,
            mask_file=task.mask_file,
            task_id=task.id,
        )

    # ---- 启动自检 ---------------------------------------------------------------------
    REQUIRED_NODES = ("UnetLoaderGGUF", "CLIPLoaderGGUF", "VAELoader", "CLIPTextEncode",
                      "EmptySD3LatentImage", "KSampler", "VAEDecode", "SaveImage", "LoadImage",
                      "ImageScaleToTotalPixels", "VAEEncode", "ImageToMask", "SetLatentNoiseMask",
                      "ImageCompositeMasked")

    @staticmethod
    def _options(info: dict[str, Any], name: str) -> list[str] | None:
        required = (info.get("input") or {}).get("required") or {}
        spec = required.get(name)
        if not isinstance(spec, (list, tuple)) or not spec:
            return None
        if isinstance(spec[0], list):
            return [str(x) for x in spec[0]]
        if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
            return [str(x) for x in spec[1].get("options") or []]
        return None

    async def preflight(self) -> None:
        """连上 ComfyUI 后检查节点与模型文件，把问题以中文提示展示在界面上（不阻止生成）。"""
        problems: list[str] = []
        models = self.config.models
        try:
            infos = {}
            for node in self.REQUIRED_NODES:
                infos[node] = await self.comfy.object_info(node)
            missing = [n for n in self.REQUIRED_NODES if infos[n] is None]
            gguf = [n for n in missing if n.endswith("GGUF")]
            if gguf:
                problems.append("ComfyUI 中找不到 " + "、".join(gguf)
                                + " 节点：请安装 / 更新 ComfyUI-GGUF 插件后重启 ComfyUI。")
            core = [n for n in missing if not n.endswith("GGUF")]
            if core:
                problems.append("ComfyUI 版本过旧，缺少 " + "、".join(core) + " 节点：请更新 ComfyUI。")
            checks = (("UnetLoaderGGUF", "unet_name", models.unet, "models.unet"),
                      ("CLIPLoaderGGUF", "clip_name", models.clip, "models.clip"),
                      ("VAELoader", "vae_name", models.vae, "models.vae"))
            for node, field_name, wanted, key in checks:
                info = infos.get(node)
                options = self._options(info, field_name) if info else None
                if options is not None and wanted not in options:
                    problems.append(f"ComfyUI 中找不到模型文件「{wanted}」：请检查 config.json 的 {key}。")
            clip_info = infos.get("CLIPLoaderGGUF")
            types = self._options(clip_info, "type") if clip_info else None
            if types is not None and models.clip_type not in types:
                problems.append(f"当前 ComfyUI-GGUF 不支持文本编码器类型「{models.clip_type}」：请更新插件。")
            scale = infos.get("ImageScaleToTotalPixels")
            if scale is not None:
                required = (scale.get("input") or {}).get("required") or {}
                if "resolution_steps" not in required:
                    problems.append("当前 ComfyUI 的 ImageScaleToTotalPixels 不支持 resolution_steps，"
                                    "请更新 ComfyUI。")
        except ComfyUIError:
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.debug("启动自检失败", exc_info=True)
            return
        if problems != self.diagnostics:
            self.diagnostics = problems
            for problem in problems:
                log.warning("自检：%s", problem)
            self.publish_status()

    # ---- 历史记录 -----------------------------------------------------------------------
    @staticmethod
    def serialize(record: dict[str, Any]) -> dict[str, Any]:
        image = record["image_file"]
        ref = record.get("reference_file")
        mask = record.get("mask_file")
        return {
            "id": record["id"],
            "prompt": record["prompt"],
            "resolved_prompt": record.get("resolved_prompt"),
            "final_prompt": record.get("final_prompt"),
            "created_at": record["created_at"],
            "mode": record["mode"],
            "has_reference": bool(record.get("has_reference")),
            "aspect": record.get("aspect"),
            "style": record.get("style") or wf.DEFAULT_STYLE,
            "width": record.get("width"),
            "height": record.get("height"),
            "denoise": record.get("denoise"),
            "favorite": bool(record.get("favorite")),
            "task_id": record.get("task_id"),
            "image_url": f"/api/images/{image}",
            "thumb_url": f"/api/thumbs/{image}",
            "reference_url": f"/api/refs/{ref}" if ref else None,
            "mask_url": f"/api/masks/{mask}" if mask else None,
        }

    def list_history(self, *, limit: int = 50, before_id: int | None = None,
                     favorite: bool | None = None, mode: str | None = None,
                     query: str | None = None) -> dict[str, Any]:
        records = self.store.list(limit=limit + 1, before_id=before_id, favorite=favorite,
                                  mode=mode, query=query)
        has_more = len(records) > limit
        return {
            "items": [self.serialize(r) for r in records[:limit]],
            "has_more": has_more,
            "total": self.store.count(),
            "favorites": self.store.count(favorite=True),
        }

    def set_favorite(self, record_id: int, favorite: bool) -> dict[str, Any] | None:
        record = self.store.set_favorite(record_id, favorite)
        if record is None:
            return None
        data = self.serialize(record)
        self.hub.publish("record", data)
        return data

    async def delete_record(self, record_id: int) -> bool:
        record = self.store.delete(record_id)
        if record is None:
            return False
        image = record["image_file"]
        targets = [self.images_dir / image, self.thumbs_dir / (Path(image).stem + ".webp")]
        ref = record.get("reference_file")
        if ref and not self.store.reference_in_use(ref):
            targets.append(self.refs_dir / ref)
        mask = record.get("mask_file")
        if mask and not self.store.mask_in_use(mask):
            targets.append(self.masks_dir / mask)

        def remove() -> None:
            for path in targets:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("删除文件失败 %s：%s", path, exc)

        await asyncio.to_thread(remove)
        self.hub.publish("deleted", {"id": record_id})
        return True
