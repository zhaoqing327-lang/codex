"""历史记录持久化（SQLite，标准库）。"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS generations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      REAL    NOT NULL,
    prompt          TEXT    NOT NULL,
    mode            TEXT    NOT NULL,          -- txt2img / img2img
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

_COLUMNS = (
    "id, created_at, prompt, mode, has_reference, aspect, width, height, denoise, seed, "
    "image_file, reference_file, comfy_filename, comfy_subfolder, prompt_id"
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
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        record = dict(row)
        record["has_reference"] = bool(record["has_reference"])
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
    ) -> dict[str, Any]:
        values = (
            created_at if created_at is not None else time.time(),
            prompt,
            mode,
            1 if reference_file or mode == "img2img" else 0,
            aspect,
            width,
            height,
            denoise,
            seed,
            image_file,
            reference_file,
            comfy_filename,
            comfy_subfolder,
            prompt_id,
        )
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO generations (created_at, prompt, mode, has_reference, aspect, width, "
                "height, denoise, seed, image_file, reference_file, comfy_filename, "
                "comfy_subfolder, prompt_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                values,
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

    def list(self, *, limit: int = 50, before_id: int | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if before_id is None:
                rows = self._conn.execute(
                    f"SELECT {_COLUMNS} FROM generations ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {_COLUMNS} FROM generations WHERE id < ? ORDER BY id DESC LIMIT ?",
                    (before_id, limit),
                ).fetchall()
        return [r for r in (self._row(row) for row in rows) if r is not None]

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM generations").fetchone()[0])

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
