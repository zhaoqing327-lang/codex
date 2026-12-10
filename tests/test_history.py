"""SQLite 历史记录。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from chromastudio.history import SCHEMA_VERSION, HistoryStore

# v1（上一版本）的表结构：升级后旧记录必须原样保留
V1_SCHEMA = """
CREATE TABLE generations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      REAL    NOT NULL,
    prompt          TEXT    NOT NULL,
    mode            TEXT    NOT NULL,
    has_reference   INTEGER NOT NULL DEFAULT 0,
    aspect          TEXT,
    width           INTEGER,
    height          INTEGER,
    denoise         REAL,
    seed            INTEGER,
    image_file      TEXT    NOT NULL,
    reference_file  TEXT,
    comfy_filename  TEXT,
    comfy_subfolder TEXT,
    prompt_id       TEXT
);
"""


class HistoryStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = HistoryStore(Path(self.tmp.name) / "sub" / "history.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def add(self, i: int, **kw):
        return self.store.add(prompt=f"p{i}", mode=kw.pop("mode", "txt2img"),
                              image_file=f"img{i}.png", created_at=1000.0 + i, **kw)

    def test_add_and_get(self) -> None:
        rec = self.add(1, aspect="2:3", width=832, height=1216, seed=5)
        self.assertEqual(rec["prompt"], "p1")
        self.assertFalse(rec["has_reference"])
        self.assertEqual((rec["width"], rec["height"], rec["seed"]), (832, 1216, 5))
        self.assertEqual(self.store.get(rec["id"]), rec)
        ref = self.add(2, mode="img2img", reference_file="abc.png", denoise=0.6)
        self.assertTrue(ref["has_reference"])
        self.assertEqual(ref["denoise"], 0.6)

    def test_list_newest_first_with_pagination(self) -> None:
        ids = [self.add(i)["id"] for i in range(5)]
        page = self.store.list(limit=2)
        self.assertEqual([r["id"] for r in page], ids[::-1][:2])
        page2 = self.store.list(limit=2, before_id=page[-1]["id"])
        self.assertEqual([r["id"] for r in page2], ids[::-1][2:4])
        self.assertEqual(self.store.count(), 5)

    def test_delete_and_reference_usage(self) -> None:
        a = self.add(1, mode="img2img", reference_file="r.png")
        b = self.add(2, mode="img2img", reference_file="r.png")
        self.assertTrue(self.store.reference_in_use("r.png"))
        self.assertEqual(self.store.delete(a["id"])["id"], a["id"])
        self.assertIsNone(self.store.delete(a["id"]))
        self.assertTrue(self.store.reference_in_use("r.png"))
        self.store.delete(b["id"])
        self.assertFalse(self.store.reference_in_use("r.png"))

    def test_persistence(self) -> None:
        path = Path(self.tmp.name) / "p.sqlite3"
        store = HistoryStore(path)
        store.add(prompt="keep", mode="txt2img", image_file="k.png")
        store.close()
        reopened = HistoryStore(path)
        self.assertEqual(reopened.list()[0]["prompt"], "keep")
        reopened.close()

    def test_prompt_and_resolved_prompt_are_both_stored(self) -> None:
        rec = self.add(1, resolved_prompt="a red fox in fresh snow, golden hour",
                       final_prompt="a red fox in fresh snow, golden hour, watercolor",
                       style="watercolor", task_id="t1")
        again = self.store.get(rec["id"])
        self.assertEqual(again["prompt"], "p1")
        self.assertEqual(again["resolved_prompt"], "a red fox in fresh snow, golden hour")
        self.assertTrue(again["final_prompt"].endswith("watercolor"))
        self.assertEqual((again["style"], again["task_id"]), ("watercolor", "t1"))
        self.assertFalse(again["favorite"])
        self.assertIsNone(self.add(2)["resolved_prompt"])  # 未改写（VLM 不可用）时为空

    def test_inpaint_record_and_mask_usage(self) -> None:
        rec = self.add(1, mode="inpaint", reference_file="r.png", mask_file="m.png",
                       denoise=0.9)
        self.assertTrue(rec["has_reference"])
        self.assertTrue(self.store.mask_in_use("m.png"))
        self.assertFalse(self.store.mask_in_use("other.png"))
        self.store.delete(rec["id"])
        self.assertFalse(self.store.mask_in_use("m.png"))

    def test_favorite_toggle_and_count(self) -> None:
        a = self.add(1)
        self.add(2)
        self.assertTrue(self.store.set_favorite(a["id"], True)["favorite"])
        self.assertEqual(self.store.count(favorite=True), 1)
        self.assertEqual(self.store.count(favorite=False), 1)
        self.assertEqual([r["id"] for r in self.store.list(favorite=True)], [a["id"]])
        self.assertFalse(self.store.set_favorite(a["id"], False)["favorite"])
        self.assertEqual(self.store.count(favorite=True), 0)
        self.assertIsNone(self.store.set_favorite(999, True))

    def test_filters_by_mode_and_query(self) -> None:
        self.store.add(prompt="雪地里的红狐狸", mode="txt2img", image_file="a.png",
                       resolved_prompt="a red fox standing in deep snow")
        self.store.add(prompt="把天空改成黄昏", mode="img2img", image_file="b.png",
                       reference_file="r.png", resolved_prompt="a harbor at dusk")
        self.store.add(prompt="100% 纯色_背景", mode="inpaint", image_file="c.png",
                       reference_file="r.png", mask_file="m.png")
        self.assertEqual([r["image_file"] for r in self.store.list(mode="img2img")], ["b.png"])
        self.assertEqual([r["image_file"] for r in self.store.list(query="狐狸")], ["a.png"])
        # 同时检索英文改写结果，大小写不敏感
        self.assertEqual([r["image_file"] for r in self.store.list(query="FOX")], ["a.png"])
        # LIKE 通配符按字面匹配
        self.assertEqual([r["image_file"] for r in self.store.list(query="100%")], ["c.png"])
        self.assertEqual([r["image_file"] for r in self.store.list(query="色_背")], ["c.png"])
        self.assertEqual(self.store.list(query="%"), self.store.list(query="100%"))
        self.assertEqual(self.store.list(mode="inpaint", query="狐狸"), [])

    def test_migrates_v1_database(self) -> None:
        path = Path(self.tmp.name) / "v1.sqlite3"
        conn = sqlite3.connect(path)
        conn.executescript(V1_SCHEMA)
        conn.execute("INSERT INTO generations (created_at, prompt, mode, has_reference, "
                     "image_file, seed) VALUES (1.0, '旧记录', 'txt2img', 0, 'old.png', 42)")
        conn.execute("PRAGMA user_version=1")
        conn.commit()
        conn.close()

        store = HistoryStore(path)
        old = store.list()[0]
        self.assertEqual((old["prompt"], old["image_file"], old["seed"]), ("旧记录", "old.png", 42))
        self.assertIsNone(old["resolved_prompt"])
        self.assertFalse(old["favorite"])
        new = store.add(prompt="新记录", mode="inpaint", image_file="n.png", mask_file="m.png",
                        reference_file="r.png", resolved_prompt="new")
        self.assertEqual(store.get(new["id"])["mask_file"], "m.png")
        store.set_favorite(old["id"], True)
        store.close()

        conn = sqlite3.connect(path)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        conn.close()
        reopened = HistoryStore(path)  # 再次打开不会重复迁移
        self.assertEqual(reopened.count(), 2)
        self.assertEqual(reopened.count(favorite=True), 1)
        reopened.close()


if __name__ == "__main__":
    unittest.main()
