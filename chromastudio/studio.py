"""生成任务编排：上传参考图 → 拼装 Prompt → 排队 → 监听进度 → 取图缓存 → 写入历史。"""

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
from typing import Any

from . import workflow as wf
from .comfy import ComfyClient, ComfyUIError, ComfyUIUnavailable
from .config import AppConfig
from .errors import describe_execution_error
from .history import HistoryStore

log = logging.getLogger("chromastudio.studio")

ACTIVE_STATES = ("submitting", "queued", "running")


class StudioError(Exception):
    def __init__(self, message: str, *, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ---- 图片工具 -----------------------------------------------------------------

_IMAGE_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
    (b"GIF87a", ".gif", "image/gif"),
    (b"GIF89a", ".gif", "image/gif"),
    (b"BM", ".bmp", "image/bmp"),
)


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """根据文件头识别图片格式，返回 (扩展名, MIME)。"""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    for signature, ext, mime in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            return ext, mime
    return None


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    return None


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


# ---- 任务 -------------------------------------------------------------------------


@dataclass
class Job:
    id: str
    prompt: str
    mode: str  # txt2img / img2img
    seed: int
    aspect: str | None = None
    width: int | None = None
    height: int | None = None
    denoise: float | None = None
    reference_file: str | None = None
    status: str = "submitting"
    stage: str = "提交中"
    percent: float = 1.0
    cap: float = 2.0
    prompt_id: str | None = None
    created_at: float = field(default_factory=time.time)
    current_node: str | None = None
    outputs: dict[str, Any] = field(default_factory=dict)
    outcome: str | None = None  # success / error / cancelled
    error: str | None = None
    cancel_requested: bool = False
    cancel_requested_at: float | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": "stopping" if self.cancel_requested and self.status in ACTIVE_STATES
            else self.status,
            "stage": "正在停止" if self.cancel_requested and self.status in ACTIVE_STATES
            else self.stage,
            "percent": round(self.percent, 2),
            "cap": round(max(self.cap, self.percent), 2),
            "mode": self.mode,
            "prompt": self.prompt,
            "aspect": self.aspect,
            "width": self.width,
            "height": self.height,
            "denoise": self.denoise,
            "created_at": self.created_at,
        }


class Studio:
    """单任务生成编排器（6GB 显存一次只跑一张图）。"""

    def __init__(self, config: AppConfig, *, comfy: ComfyClient | None = None,
                 store: HistoryStore | None = None, hub: EventHub | None = None):
        self.config = config
        self.data_dir = Path(config.data_dir)
        self.images_dir = self.data_dir / "images"
        self.thumbs_dir = self.data_dir / "thumbs"
        self.refs_dir = self.data_dir / "refs"
        for directory in (self.images_dir, self.thumbs_dir, self.refs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.comfy = comfy or ComfyClient(config.comfyui_url)
        self.store = store or HistoryStore(self.data_dir / "history.sqlite3")
        self.hub = hub or EventHub()
        self.job: Job | None = None
        self.online = False
        self.poll_interval_online = 3.0
        self.poll_interval_offline = 1.0
        self.offline_grace = 20.0  # 任务进行中 ComfyUI 失联超过该秒数则判定失败
        self.cancel_grace = 10.0
        self.preview_interval = 0.25
        self._ws_task: asyncio.Task[None] | None = None
        self._job_task: asyncio.Task[None] | None = None
        self._orphans: dict[str, list[tuple[str, Any]]] = {}
        self._last_preview = 0.0

    # ---- 生命周期 ---------------------------------------------------------------
    async def start(self) -> None:
        await self.comfy.start()
        self._ws_task = asyncio.create_task(self.comfy.run_events(self), name="comfyui-ws")

    async def close(self) -> None:
        for task in (self._job_task, self._ws_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        await self.comfy.close()
        self.hub.close()
        self.store.close()

    def status(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "comfyui_url": self.config.comfyui_url,
            "job": self.job.snapshot() if self.job else None,
        }

    def _publish_job(self, job: Job) -> None:
        if self.job is job:
            self.hub.publish("job", job.snapshot())

    def _set_online(self, online: bool) -> None:
        if self.online != online:
            self.online = online
            self.hub.publish("status", {"online": online})

    # ---- WebSocket 事件处理（EventHandler 协议） ------------------------------
    async def on_connected(self) -> None:
        self._set_online(True)

    async def on_disconnected(self) -> None:
        self._set_online(False)

    async def on_event(self, event_type: str, data: Any) -> None:
        job = self.job
        if job is None or not isinstance(data, dict):
            return
        prompt_id = data.get("prompt_id")
        if prompt_id is None:
            return
        prompt_id = str(prompt_id)
        if job.prompt_id != prompt_id:
            # 旧版 ComfyUI 会忽略自定义 prompt_id：在拿到真实编号前先缓存事件
            if job.status == "submitting" and len(self._orphans) < 16:
                bucket = self._orphans.setdefault(prompt_id, [])
                if len(bucket) < 256:
                    bucket.append((event_type, data))
            return
        self._apply_event(job, event_type, data)

    async def on_binary(self, payload: bytes) -> None:
        job = self.job
        if job is None or job.status != "running" or self.hub.subscriber_count == 0:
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
        self.hub.publish("preview", {"job_id": job.id, "src": f"data:{mime};base64,{encoded}"})

    def _advance(self, job: Job, stage: wf.Stage, percent: float | None = None) -> None:
        job.stage = stage.label
        target = stage.start if percent is None else percent
        job.percent = max(job.percent, min(target, 99.5))
        job.cap = max(job.percent, stage.end)

    def _apply_event(self, job: Job, event_type: str, data: dict[str, Any]) -> None:
        if job.finished.is_set():
            return
        if event_type == "execution_start":
            job.status = "running"
            self._advance(job, wf.STAGE_PREPARING)
        elif event_type == "executing":
            node = data.get("node")
            if node is None:
                self._finish(job, "success")
                return
            job.status = "running"
            job.current_node = str(node)
            stage = wf.stage_for_node(node)
            if stage:
                self._advance(job, stage)
        elif event_type == "progress":
            node = data.get("node") or job.current_node
            if str(node) == wf.SAMPLER:
                job.status = "running"
                value, maximum = data.get("value"), data.get("max")
                percent = wf.sampling_percent(value, maximum)
                self._advance(job, wf.STAGE_SAMPLING, percent)
                try:
                    next_percent = wf.sampling_percent(float(value) + 1, maximum)
                    job.cap = max(job.percent, next_percent)
                except (TypeError, ValueError):
                    pass
        elif event_type == "executed":
            node = data.get("node")
            output = data.get("output")
            if node is not None and isinstance(output, dict):
                job.outputs[str(node)] = output
            return
        elif event_type == "execution_success":
            self._advance(job, wf.STAGE_FINISHING)
            self._finish(job, "success")
            return
        elif event_type == "execution_error":
            self._finish(job, "error", describe_execution_error(data))
            return
        elif event_type == "execution_interrupted":
            self._finish(job, "cancelled")
            return
        else:
            return
        self._publish_job(job)

    @staticmethod
    def _finish(job: Job, outcome: str, error: str | None = None) -> None:
        if job.finished.is_set():
            return
        job.outcome = outcome
        job.error = error
        job.finished.set()

    # ---- 对外接口 -------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.job is not None

    async def submit(self, *, prompt: str, aspect: str | None = None,
                     denoise: Any = None, reference: bytes | None = None) -> dict[str, Any]:
        """提交生成任务；成功进入 ComfyUI 队列后返回任务快照，进度通过事件推送。"""
        if self.job is not None:
            raise StudioError("正在生成中，请等待完成或先停止当前任务。", status=409, code="busy")

        prompt = (prompt or "").strip()
        mode = "img2img" if reference else "txt2img"
        if not prompt and mode == "txt2img":
            raise StudioError("请先输入一句画面描述。", code="empty_prompt")

        image_ext = image_mime = None
        if reference is not None:
            sniffed = sniff_image(reference)
            if not sniffed:
                raise StudioError("不支持的参考图格式，请使用 PNG / JPG / WEBP 图片。",
                                  code="bad_image")
            image_ext, image_mime = sniffed

        try:
            if mode == "txt2img":
                preset = wf.get_aspect(aspect)
                job = Job(id=uuid.uuid4().hex, prompt=prompt, mode=mode, seed=wf.random_seed(),
                          aspect=preset.key, width=preset.width, height=preset.height)
            else:
                job = Job(id=uuid.uuid4().hex, prompt=prompt, mode=mode, seed=wf.random_seed(),
                          denoise=wf.clamp_denoise(denoise))
        except ValueError as exc:
            raise StudioError(str(exc), code="bad_option") from None

        self.job = job  # 先占位，防止并发提交
        self._orphans.clear()
        try:
            image_name: str | None = None
            if reference is not None:
                digest = hashlib.sha1(reference).hexdigest()[:16]
                job.reference_file = f"{digest}{image_ext}"
                ref_path = self.refs_dir / job.reference_file
                if not ref_path.exists():
                    await asyncio.to_thread(ref_path.write_bytes, reference)
                image_name = await self.comfy.upload_image(
                    reference, f"chromastudio_ref_{digest}{image_ext}", image_mime or ""
                )
                graph = wf.build_img2img(prompt, image_name=image_name, denoise=job.denoise or
                                         wf.DENOISE_DEFAULT, models=self.config.models,
                                         defaults=self.config.defaults, seed=job.seed)
            else:
                graph = wf.build_txt2img(prompt, models=self.config.models,
                                         defaults=self.config.defaults, width=job.width or 1024,
                                         height=job.height or 1024, seed=job.seed)

            job.prompt_id = str(uuid.uuid4())
            real_id = await self.comfy.queue_prompt(graph, prompt_id=job.prompt_id)
            job.prompt_id = real_id
        except BaseException:
            if self.job is job:
                self.job = None
            self._orphans.clear()
            raise

        if job.status == "submitting":  # 新版 ComfyUI 可能已经推送了 execution_start 等事件
            job.status = "queued"
            self._advance(job, wf.STAGE_QUEUED)
        for event_type, data in self._orphans.pop(job.prompt_id, []):
            self._apply_event(job, event_type, data)
        self._orphans.clear()
        self._publish_job(job)
        self._job_task = asyncio.create_task(self._run(job), name=f"job-{job.id[:8]}")
        if job.cancel_requested:
            await self._abort_remote(job)
        return job.snapshot()

    async def cancel(self) -> dict[str, Any] | None:
        job = self.job
        if job is None:
            return None
        if not job.cancel_requested:
            job.cancel_requested = True
            job.cancel_requested_at = time.monotonic()
            self._publish_job(job)
            if job.status in ("queued", "running"):
                await self._abort_remote(job)
        return job.snapshot()

    async def _abort_remote(self, job: Job) -> None:
        if not job.prompt_id or job.finished.is_set():
            return
        try:
            running, pending = await self.comfy.get_queue()
            if job.prompt_id in pending:
                await self.comfy.delete_queued([job.prompt_id])
                self._finish(job, "cancelled")
            elif job.prompt_id in running or job.status == "running":
                await self.comfy.interrupt(job.prompt_id)
            # 两者都不在：可能刚好完成，交给轮询判定
        except ComfyUIUnavailable:
            self._finish(job, "cancelled")
        except ComfyUIError as exc:
            log.warning("停止任务失败：%s", exc.message)

    # ---- 任务执行 ---------------------------------------------------------------------
    async def _run(self, job: Job) -> None:
        try:
            await self._wait_for_outcome(job)
            if job.outcome == "success":
                job.status = "running"
                self._advance(job, wf.STAGE_FINISHING)
                self._publish_job(job)
                record = await self._collect_result(job)
                job.status = "done"
                job.percent = 100.0
                self.job = None
                self.hub.publish("done", {"job_id": job.id, "record": self.serialize(record)})
            elif job.outcome == "cancelled":
                job.status = "cancelled"
                self.job = None
                self.hub.publish("cancelled", {"job_id": job.id})
            else:
                raise ComfyUIError(job.error or "生成失败：ComfyUI 执行出错。")
        except asyncio.CancelledError:
            raise
        except ComfyUIError as exc:
            self._fail(job, exc.message)
        except Exception as exc:  # noqa: BLE001
            log.exception("生成任务异常")
            self._fail(job, f"生成失败：{exc}")
        finally:
            if self.job is job:
                self.job = None

    def _fail(self, job: Job, message: str) -> None:
        job.status = "error"
        job.error = message
        if self.job is job:
            self.job = None
        self.hub.publish("failed", {"job_id": job.id, "message": message})

    async def _wait_for_outcome(self, job: Job) -> None:
        """等待 WebSocket 事件给出结果；同时定期轮询 /history 与 /queue 兜底。"""
        assert job.prompt_id
        missing = 0
        unreachable_since: float | None = None
        while not job.finished.is_set():
            interval = self.poll_interval_online if self.online else self.poll_interval_offline
            try:
                await asyncio.wait_for(job.finished.wait(), interval)
                break
            except asyncio.TimeoutError:
                pass

            if job.cancel_requested and job.cancel_requested_at is not None:
                if time.monotonic() - job.cancel_requested_at > self.cancel_grace:
                    self._finish(job, "cancelled")
                    break

            try:
                entry = await self.comfy.get_history(job.prompt_id)
                unreachable_since = None
                if entry is not None:
                    self._apply_history(job, entry)
                    continue
                running, pending = await self.comfy.get_queue()
                if job.prompt_id in running or job.prompt_id in pending:
                    missing = 0
                    if job.prompt_id in running and job.status == "queued":
                        job.status = "running"
                        self._advance(job, wf.STAGE_PREPARING)
                        self._publish_job(job)
                    continue
                missing += 1
                if missing >= 2:
                    if job.cancel_requested:
                        self._finish(job, "cancelled")
                    else:
                        self._finish(job, "error",
                                     "任务已从 ComfyUI 队列中消失（ComfyUI 可能已重启），请重新生成。")
            except ComfyUIUnavailable:
                now = time.monotonic()
                unreachable_since = unreachable_since or now
                if job.cancel_requested:
                    self._finish(job, "cancelled")
                elif now - unreachable_since > self.offline_grace:
                    self._finish(job, "error",
                                 "与 ComfyUI 的连接已中断（可能因显存或内存不足而崩溃），请检查 ComfyUI 后重试。")
            except ComfyUIError as exc:
                log.debug("轮询任务状态失败：%s", exc.message)

    def _apply_history(self, job: Job, entry: dict[str, Any]) -> None:
        status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
        messages = status.get("messages") or []
        for message in messages:
            if not (isinstance(message, (list, tuple)) and len(message) >= 2):
                continue
            kind, data = message[0], message[1]
            if kind == "execution_error":
                self._finish(job, "error", describe_execution_error(data))
                return
            if kind == "execution_interrupted":
                self._finish(job, "cancelled")
                return
        status_str = status.get("status_str")
        if status_str == "error":
            self._finish(job, "error", "生成失败：ComfyUI 执行出错。")
        elif status.get("completed") or status_str == "success" or entry.get("outputs"):
            self._finish(job, "success")

    async def _collect_result(self, job: Job) -> dict[str, Any]:
        assert job.prompt_id
        images: list[dict[str, Any]] = []
        for attempt in range(10):
            entry = await self.comfy.get_history(job.prompt_id)
            if entry:
                images = wf.find_output_images(entry.get("outputs"))
                if images:
                    break
            await asyncio.sleep(0.2 + 0.1 * attempt)
        if not images:
            images = wf.find_output_images(job.outputs)
        if not images:
            raise ComfyUIError("ComfyUI 已完成任务，但没有返回图片。")

        image = images[0]
        filename = str(image["filename"])
        subfolder = str(image.get("subfolder") or "")
        data = await self.comfy.view(filename, subfolder, str(image.get("type") or "output"))
        ext = (sniff_image(data) or (".png", ""))[0]
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        local_name = f"{stamp}-{job.id[:8]}{ext}"
        await asyncio.to_thread((self.images_dir / local_name).write_bytes, data)
        size = png_size(data) or (job.width, job.height)

        return self.store.add(
            prompt=job.prompt,
            mode=job.mode,
            aspect=job.aspect,
            width=size[0],
            height=size[1],
            denoise=job.denoise,
            seed=job.seed,
            image_file=local_name,
            reference_file=job.reference_file,
            comfy_filename=filename,
            comfy_subfolder=subfolder,
            prompt_id=job.prompt_id,
        )

    # ---- 历史记录 -----------------------------------------------------------------------
    @staticmethod
    def serialize(record: dict[str, Any]) -> dict[str, Any]:
        image = record["image_file"]
        ref = record.get("reference_file")
        return {
            "id": record["id"],
            "prompt": record["prompt"],
            "created_at": record["created_at"],
            "mode": record["mode"],
            "has_reference": bool(record.get("has_reference")),
            "aspect": record.get("aspect"),
            "width": record.get("width"),
            "height": record.get("height"),
            "denoise": record.get("denoise"),
            "image_url": f"/api/images/{image}",
            "thumb_url": f"/api/thumbs/{image}",
            "reference_url": f"/api/refs/{ref}" if ref else None,
        }

    def list_history(self, *, limit: int = 50, before_id: int | None = None) -> dict[str, Any]:
        records = self.store.list(limit=limit + 1, before_id=before_id)
        has_more = len(records) > limit
        return {
            "items": [self.serialize(r) for r in records[:limit]],
            "has_more": has_more,
        }

    async def delete_record(self, record_id: int) -> bool:
        record = self.store.delete(record_id)
        if record is None:
            return False
        image = record["image_file"]
        targets = [self.images_dir / image, self.thumbs_dir / (Path(image).stem + ".webp")]
        ref = record.get("reference_file")
        if ref and not self.store.reference_in_use(ref):
            targets.append(self.refs_dir / ref)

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
