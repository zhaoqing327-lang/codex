"""SQLite 历史记录。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from chromastudio.history import HistoryStore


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


if __name__ == "__main__":
    unittest.main()
