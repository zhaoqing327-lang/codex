"""历史记录持久化（SQLite，标准库）。

v2 新增：改写后的英文提示词 ``resolved_prompt``、最终提示词 ``final_prompt``、风格、遮罩文件、
收藏、所属任务；旧库启动时自动补齐列（无需手动迁移）。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS generations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      REAL    NOT NULL,
    prompt          TEXT    NOT NULL,          -- 用户输入的原始描述（通常为中文）
    mode            TEXT    NOT NULL,          -- txt2img / img2img / inpaint
    has_reference   INTEGER NOT NULL DEFAULT 0,
    aspect          TEXT,
    width           INTEGER,
    height          INTEGER,
    denoise         REAL,
    seed            INTEGER,
    image_file      TEXT    NOT NULL,          -- data/images 下的缓存文件名
    reference_file  TEXT,                      -- data/refs 下的参考图副本
    comfy_filename  TEXT,
    comfy_subfolder TEXT,
    prompt_id       TEXT
);
CREATE INDEX IF NOT EXISTS idx_generations_created ON generations(created_at DESC);
"""

# v2 起新增的列：(列名, 类型定义)
_ADDED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("resolved_prompt", "TEXT"),           # 本地 VLM 改写后的英文画面描述（未改写为 NULL）
    ("final_prompt", "TEXT"),              # 实际发给 ComfyUI 的正向提示词（含风格后缀）
    ("style", "TEXT"),
    ("mask_file", "TEXT"),                 # data/masks 下的遮罩副本（局部重绘）
    ("favorite", "INTEGER NOT NULL DEFAULT 0"),
    ("task_id", "TEXT"),
)

_COLUMNS = (
    "id, created_at, prompt, mode, has_reference, aspect, width, height, denoise, seed, "
    "image_file, reference_file, comfy_filename, comfy_subfolder, prompt_id, "
    "resolved_prompt, final_prompt, style, mask_file, favorite, task_id"
)

_INSERTABLE = (
    "created_at", "prompt", "mode", "has_reference", "aspect", "width", "height", "denoise",
    "seed", "image_file", "reference_file", "comfy_filename", "comfy_subfolder", "prompt_id",
    "resolved_prompt", "final_prompt", "style", "mask_file", "favorite", "task_id",
)


class HistoryStore:
    """线程安全的轻量 SQLite 封装；单用户本地应用，直接在事件循环中同步调用即可。"""

    def __init__(self, db_path: Path | str):
        self.path = Path(db_path)
        if str(db_path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._conn.commit()

    def _migrate(self) -> None:
        existing = {row[1] for row in self._conn.execute("PRAGMA table_info(generations)")}
        for name, decl in _ADDED_COLUMNS:
            if name not in existing:
                self._conn.execute(f"ALTER TABLE generations ADD COLUMN {name} {decl}")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_generations_favorite ON generations(favorite, id)")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        record = dict(row)
        record["has_reference"] = bool(record["has_reference"])
        record["favorite"] = bool(record.get("favorite"))
        return record

    def add(
        self,
        *,
        prompt: str,
        mode: str,
        image_file: str,
        aspect: str | None = None,
        width: int | None = None,
        height: int | None = None,
        denoise: float | None = None,
        seed: int | None = None,
        reference_file: str | None = None,
        comfy_filename: str | None = None,
        comfy_subfolder: str | None = None,
        prompt_id: str | None = None,
        created_at: float | None = None,
        resolved_prompt: str | None = None,
        final_prompt: str | None = None,
        style: str | None = None,
        mask_file: str | None = None,
        favorite: bool = False,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        values = {
            "created_at": created_at if created_at is not None else time.time(),
            "prompt": prompt,
            "mode": mode,
            "has_reference": 1 if reference_file or mode in ("img2img", "inpaint") else 0,
            "aspect": aspect,
            "width": width,
            "height": height,
            "denoise": denoise,
            "seed": seed,
            "image_file": image_file,
            "reference_file": reference_file,
            "comfy_filename": comfy_filename,
            "comfy_subfolder": comfy_subfolder,
            "prompt_id": prompt_id,
            "resolved_prompt": resolved_prompt,
            "final_prompt": final_prompt,
            "style": style,
            "mask_file": mask_file,
            "favorite": 1 if favorite else 0,
            "task_id": task_id,
        }
        placeholders = ", ".join("?" for _ in _INSERTABLE)
        with self._lock:
            cur = self._conn.execute(
                f"INSERT INTO generations ({', '.join(_INSERTABLE)}) VALUES ({placeholders})",
                tuple(values[k] for k in _INSERTABLE),
            )
            self._conn.commit()
            row = self._conn.execute(
                f"SELECT {_COLUMNS} FROM generations WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        record = self._row(row)
        assert record is not None
        return record

    def get(self, record_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_COLUMNS} FROM generations WHERE id = ?", (record_id,)
            ).fetchone()
        return self._row(row)

    def list(self, *, limit: int = 50, before_id: int | None = None,
             favorite: bool | None = None, mode: str | None = None,
             query: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        where: list[str] = []
        params: list[Any] = []
        if before_id is not None:
            where.append("id < ?")
            params.append(before_id)
        if favorite is not None:
            where.append("favorite = ?")
            params.append(1 if favorite else 0)
        if mode:
            where.append("mode = ?")
            params.append(mode)
        if query:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            where.append("(prompt LIKE ? ESCAPE '\\' OR resolved_prompt LIKE ? ESCAPE '\\')")
            params += [like, like]
        sql = f"SELECT {_COLUMNS} FROM generations"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [r for r in (self._row(row) for row in rows) if r is not None]

    def count(self, *, favorite: bool | None = None) -> int:
        sql = "SELECT COUNT(*) FROM generations"
        params: tuple[Any, ...] = ()
        if favorite is not None:
            sql += " WHERE favorite = ?"
            params = (1 if favorite else 0,)
        with self._lock:
            return int(self._conn.execute(sql, params).fetchone()[0])

    def set_favorite(self, record_id: int, favorite: bool) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute("UPDATE generations SET favorite = ? WHERE id = ?",
                                     (1 if favorite else 0, record_id))
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                f"SELECT {_COLUMNS} FROM generations WHERE id = ?", (record_id,)
            ).fetchone()
        return self._row(row)

    def delete(self, record_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_COLUMNS} FROM generations WHERE id = ?", (record_id,)
            ).fetchone()
            if row is None:
                return None
            self._conn.execute("DELETE FROM generations WHERE id = ?", (record_id,))
            self._conn.commit()
        return self._row(row)

    def reference_in_use(self, reference_file: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM generations WHERE reference_file = ? LIMIT 1", (reference_file,)
            ).fetchone()
        return row is not None

    def mask_in_use(self, mask_file: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM generations WHERE mask_file = ? LIMIT 1", (mask_file,)
            ).fetchone()
        return row is not None
