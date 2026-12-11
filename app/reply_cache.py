"""Câu trả lời đã lưu: câu hỏi chưa có trong hỏi–đáp thì AI trả lời một lần, lần sau khách hỏi giống thì đọc lại ngay
(không gọi AI). Tự xóa sau N giờ không dùng, trừ mục được đánh dấu Giữ.
Kèm thống kê "câu hỏi chưa có trong hỏi–đáp" để người bán chép sang bảng hỏi–đáp chung.
"""
from __future__ import annotations

import json
import threading
import time
import uuid

from .config import config_dir
from .qa import fold, score

KEEP_HOURS = 48
MIN_SCORE = 0.8


def _path():
    return config_dir() / "reply_cache.json"


class ReplyCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: list[dict] = []
        self.misses: dict[str, dict] = {}
        try:
            d = json.loads(_path().read_text(encoding="utf-8"))
            self.items, self.misses = d.get("items", []), d.get("misses", {})
        except Exception:  # noqa: BLE001
            pass
        self._expire()

    def _save(self) -> None:
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": self.items, "misses": self.misses}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path())

    def _expire(self) -> None:
        cut = time.time() - KEEP_HOURS * 3600
        self.items = [x for x in self.items if x.get("keep") or (x.get("last") or x["created"]) >= cut]
        if len(self.misses) > 300:  # giữ 300 câu hỏi nhiều nhất
            top = sorted(self.misses.items(), key=lambda kv: -kv[1]["n"])[:300]
            self.misses = dict(top)

    def lookup(self, comment: str, product: str) -> dict | None:
        with self._lock:
            best, hit = 0.0, None
            for x in self.items:
                if x.get("product", "") not in ("", product):
                    continue
                sc = score(x["q"], comment)
                if sc > best:
                    best, hit = sc, x
            if hit and best >= MIN_SCORE:
                hit["plays"] = hit.get("plays", 0) + 1
                hit["last"] = time.time()
                self._save()
                return hit
            return None

    def add(self, question: str, answer: str, product: str) -> None:
        if not question or not answer:
            return
        with self._lock:
            self._expire()
            for x in self.items:
                if x.get("product", "") == product and score(x["q"], question) >= 0.95:
                    return
            self.items.insert(0, {"id": uuid.uuid4().hex[:10], "q": question, "a": answer, "product": product,
                                  "created": time.time(), "last": time.time(), "plays": 0, "keep": False})
            self.items = self.items[:500]
            self._save()

    def miss(self, question: str, product: str) -> None:
        """Câu hỏi không có trong hỏi–đáp/quy tắc (đếm để gợi ý bổ sung)."""
        k = " ".join(fold(question).split())[:120]
        if not k:
            return
        with self._lock:
            m = self.misses.get(k) or {"q": question, "n": 0, "product": product}
            m["n"] += 1
            m["last"] = time.time()
            self.misses[k] = m
            self._save()

    # ---------- giao diện ----------
    def listing(self) -> dict:
        with self._lock:
            self._expire()
            now = time.time()
            items = [{**x, "expires_h": None if x.get("keep") else
                      max(0, round((KEEP_HOURS * 3600 - (now - (x.get("last") or x["created"]))) / 3600, 1))}
                     for x in self.items]
            misses = sorted(({"key": k, **v} for k, v in self.misses.items()), key=lambda x: -x["n"])[:60]
            return {"items": items, "misses": misses}

    def update(self, iid: str, answer: str | None = None, keep: bool | None = None) -> dict:
        with self._lock:
            for x in self.items:
                if x["id"] == iid:
                    if answer is not None:
                        x["a"] = answer.strip()
                    if keep is not None:
                        x["keep"] = bool(keep)
                    self._save()
                    return {"ok": True, "item": x}
        return {"ok": False, "error": "Không thấy mục này."}

    def delete(self, iid: str) -> dict:
        with self._lock:
            self.items = [x for x in self.items if x["id"] != iid]
            self._save()
        return {"ok": True}

    def drop_miss(self, key: str) -> dict:
        with self._lock:
            self.misses.pop(key, None)
            self._save()
        return {"ok": True}

    def answer_for(self, question: str) -> str:
        """Câu trả lời đã lưu gần giống nhất (để chép sang hỏi–đáp chung)."""
        with self._lock:
            ranked = sorted(self.items, key=lambda x: -score(x["q"], question))
            return ranked[0]["a"] if ranked and score(ranked[0]["q"], question) >= 0.6 else ""
