"""Kịch bản tự làm mới (thư viện đoạn kịch bản dựng sẵn) cho live tự động.

Mỗi "đoạn" = 1 kịch bản AI viết liền mạch (~1–5 phút) cho sản phẩm đang ghim, tách thành từng câu:
  viết (AI, tránh lặp các đoạn vừa phát) -> đọc (TTS) -> dựng avatar (nếu bật) -> sẵn sàng -> phát lần lượt từng câu.
Từng câu là 1 clip riêng nên bình luận chen vào được giữa các câu, chuyển câu không chớp đen (avatar luôn phát vòng nghỉ).

Máy dựng chậm hơn thời gian thật (vd RTX 3050: ~7 khung/giây so với 25 khung/giây khi phát) KHÔNG THỂ dựng kịp đoạn
mới cho cả buổi, nên giữ một thư viện: ưu tiên đoạn mới chưa phát; chưa có thì phát lại đoạn phát lâu nhất rồi
(không phải đoạn vừa phát); đoạn mới dựng xong được ưu tiên; thư viện đầy thì xóa đoạn cũ nhất (cả clip avatar).
Bắt đầu viết đoạn tiếp khi lượng nội dung MỚI còn lại ≤ X phút (X tối thiểu 2 phút).
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path

from .ai import SEGMENT_ANGLES
from .audio import decode
from .avatar_real import audio_dir, speech_key
from .config import config_dir
from .tts import synthesize

MIN_REFRESH_MIN = 2.0


def _path() -> Path:
    return config_dir() / "program.json"


class Program:
    def __init__(self, engine):
        self.e = engine
        self.segments: list[dict] = []
        self.cur: dict | None = None  # đoạn đang phát
        self.idx = 0  # câu tiếp theo trong đoạn đang phát
        self.task: asyncio.Task | None = None  # đang viết/đọc 1 đoạn
        self.want_ready = 0  # chuẩn bị trước: số đoạn mới cần có sẵn
        self.plan: list[str] = []  # tên sản phẩm cần viết đoạn (Tạo kịch bản cho sản phẩm X, N phút)
        self.last_error = ""
        self._angle = 0
        self._sent: set[str] = set()  # đoạn đã gửi avatar dựng (trong phiên avatar này)
        self._fails = 0
        self._retry_at = 0.0
        self._load()

    # ---------- lưu ----------
    def _load(self):
        try:
            self.segments = json.loads(_path().read_text(encoding="utf-8")).get("segments", [])
        except Exception:  # noqa: BLE001
            self.segments = []
        for g in self.segments:
            if g.get("status") in ("writing", "voice"):  # app tắt giữa chừng
                g["status"] = "error"

    def _save(self):
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps({"segments": self.segments}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path())

    # ---------- cấu hình ----------
    def _s(self) -> dict:
        return self.e.settings.all()

    def enabled(self) -> bool:
        return bool(self._s().get("program_enabled"))

    @staticmethod
    def _duo(s: dict) -> bool:
        return bool(s.get("program_duo") and s.get("voice2"))

    def _voice_sig(self, s: dict) -> str:
        from .tts import replacement_sig
        duo = f"|duo:{s['voice2']}" if self._duo(s) else ""
        return f"{s['voice']}|{s['rate']}|{s['volume']}{duo}|{replacement_sig()}"

    def _product_name(self) -> str:
        p = self.e._pinned()
        return p["name"] if p else ""

    def _usable(self, g: dict, s: dict) -> bool:
        return g.get("voice_sig") == self._voice_sig(s) and g.get("product") == self._product_name()

    # ---------- chọn câu để phát ----------
    def next_line(self) -> dict | None:
        """Câu tiếp theo để đọc {"text", "who"} (None = chưa có đoạn nào dùng được)."""
        s = self._s()
        if self.cur is not None and self.cur in self.segments and self._usable(self.cur, s) \
                and self.idx < len(self.cur["lines"]):
            line = self.cur["lines"][self.idx]
            self.idx += 1
            return {"text": line["text"], "who": line.get("who", "A")}
        if self.cur is not None:  # vừa phát xong 1 đoạn
            self.cur["plays"] = self.cur.get("plays", 0) + 1
            self.cur["last_played"] = time.time()
            self._save()
        ready = [g for g in self.segments if g.get("status") == "ready" and self._usable(g, s)]
        if not ready:
            self.cur = None
            return None
        fresh = sorted((g for g in ready if not g.get("plays")), key=lambda g: g["created"])
        if fresh:
            nxt = fresh[0]
        else:  # hết đoạn mới: phát lại đoạn phát lâu nhất rồi, tránh đoạn vừa phát
            pool = [g for g in ready if g is not self.cur] or ready
            nxt = min(pool, key=lambda g: g.get("last_played") or 0)
            self.e.log(f"Chưa kịp dựng đoạn mới — phát lại đoạn cũ ({len(ready)} đoạn trong thư viện).")
        self.cur, self.idx = nxt, 1
        self.e.log(f"Kịch bản: bắt đầu đoạn mới ({len(nxt['lines'])} câu, ~{nxt['dur']:.0f} giây"
                   + (", phát lại" if nxt.get("plays") else "") + ").")
        return {"text": nxt["lines"][0]["text"], "who": nxt["lines"][0].get("who", "A")}

    def in_segment(self) -> bool:
        return self.cur is not None and self.idx < len(self.cur["lines"])

    # ---------- nội dung mới còn lại ----------
    def fresh_seconds(self, s: dict) -> float:
        left = 0.0
        if self.cur is not None and self.cur in self.segments and not self.cur.get("plays"):
            left += sum(ln["dur"] for ln in self.cur["lines"][self.idx:])
        left += sum(g["dur"] for g in self.segments
                    if g is not self.cur and g.get("status") == "ready" and not g.get("plays") and self._usable(g, s))
        return left

    # ---------- tạo đoạn mới ----------
    async def tick(self):
        """Gọi mỗi giây từ vòng live tự động: cập nhật trạng thái dựng, quyết định viết đoạn mới, dọn thư viện."""
        if not self.enabled():
            return
        s = self._s()
        await self._sync_avatar(s)
        if self.task is not None and not self.task.done():
            return
        if self.plan and time.monotonic() >= self._retry_at:  # kế hoạch theo sản phẩm do người dùng đặt
            name = self.plan.pop(0)
            prod = next((p for p in self.e._products() if p["name"] == name), None)
            if prod:
                self.task = asyncio.ensure_future(self._make(s, prod))
            return
        x = max(MIN_REFRESH_MIN, float(s.get("program_refresh_min") or 2)) * 60
        pending = [g for g in self.segments if g.get("status") in ("writing", "voice", "render") and self._usable(g, s)]
        if pending:
            return  # mỗi lúc chỉ chuẩn bị 1 đoạn (card dựng tuần tự)
        fresh_ready = [g for g in self.segments if g.get("status") == "ready" and not g.get("plays")
                       and self._usable(g, s) and g is not self.cur]
        # không chuẩn bị nhiều hơn số đoạn được giữ (nếu không sẽ viết rồi xóa mãi)
        # avatar đang bật = sắp live -> luôn có sẵn ít nhất 2 đoạn dựng trước (mọi máy như nhau)
        base = 2 if self.e.avatar_real.running else 0
        want = min(max(self.want_ready, base), max(2, int(s.get("program_keep") or 6)))
        need = (self.e.auto_on and self.fresh_seconds(s) <= x) or len(fresh_ready) < want
        if need and time.monotonic() >= self._retry_at:
            self.task = asyncio.ensure_future(self._make(s))

    async def _make(self, s: dict, product: dict | None = None):
        p = product or self.e._pinned()
        sec = int(min(300, max(45, float(s.get("program_segment_sec") or 120))))
        g = {"id": uuid.uuid4().hex[:10], "product": p["name"] if p else "", "created": time.time(), "status": "writing",
             "voice_sig": self._voice_sig(s), "lines": [], "dur": 0.0, "plays": 0}
        self.segments.append(g)
        try:
            recent = [" ".join(ln["text"] for ln in x["lines"])
                      for x in sorted(self.segments, key=lambda x: x["created"])
                      if x is not g and x.get("product") == g["product"] and x["lines"]][-3:]
            angle = SEGMENT_ANGLES[self._angle % len(SEGMENT_ANGLES)]
            self._angle += 1
            texts = await self.e.ai.generate_segment(s, p, recent, sec, angle, duo=self._duo(s))
            if not texts:
                raise RuntimeError("AI không viết được kịch bản (kiểm tra khóa AI).")
            g["status"] = "voice"
            for who, t in texts:
                voice = s["voice2"] if who == "B" and self._duo(s) else s["voice"]
                if (s.get("reply_language") or "vi") not in ("vi", "auto"):  # live tiếng nước ngoài
                    voice = s.get("foreign_voice") or voice
                key = speech_key(t, voice, s["rate"], s["volume"])
                wav = audio_dir() / f"{key}.wav"
                if not wav.exists():
                    data = await synthesize(t, voice, s["rate"], s["volume"])
                    samples, sr = decode(data)
                    from .engine import _write_wav  # noqa: PLC0415 - tránh vòng import engine <-> program
                    await asyncio.to_thread(_write_wav, wav, samples, sr)
                    dur = len(samples) / sr
                else:
                    samples, sr = decode(wav)
                    dur = len(samples) / sr
                g["lines"].append({"text": t, "key": key, "wav": str(wav), "dur": round(dur, 2), "who": who})
            g["dur"] = round(sum(ln["dur"] for ln in g["lines"]), 1)
            g["status"] = "render" if self.e.avatar_real.running else "ready"
            self.e.log(f"Đã viết đoạn kịch bản mới ({len(texts)} câu, ~{g['dur']:.0f} giây)"
                       + (" — đang dựng avatar." if g["status"] == "render" else "."), "success")
            self.last_error = ""
            self._fails = 0
        except Exception as exc:  # noqa: BLE001
            g["status"] = "error"
            self.last_error = str(exc)
            self._fails += 1
            wait = min(600, 30 * 2 ** (self._fails - 1))  # lỗi mạng/khóa AI: giãn dần 30s, 60s, 2 phút... tối đa 10 phút
            self._retry_at = time.monotonic() + wait
            self.e.log(f"Lỗi tạo đoạn kịch bản: {exc} — thử lại sau {wait} giây.", "error")
        finally:
            self._cleanup(s)
            self._save()

    async def _sync_avatar(self, s: dict):
        """Avatar đang chạy: gửi đoạn chưa dựng cho avatar dựng sẵn; đoạn dựng xong -> sẵn sàng."""
        av = self.e.avatar_real
        if not av.running:
            for g in self.segments:  # tắt avatar: đọc tiếng là đủ
                if g.get("status") == "render":
                    g["status"] = "ready"
            self._sent.clear()
            return
        for g in self.segments:
            if g.get("status") in ("ready", "render") and self._usable(g, s) and g["id"] not in self._sent:
                if g.get("status") == "ready" and g.get("rendered"):
                    self._sent.add(g["id"])
                    continue
                g["status"] = "render"
                await asyncio.to_thread(av.prerender, [{"audio": ln["wav"], "key": ln["key"]} for ln in g["lines"]
                                                       if ln.get("who", "A") != "B"])  # phụ live: chỉ phát tiếng
                self._sent.add(g["id"])
        rendering = [g for g in self.segments if g.get("status") == "render"]
        if rendering:
            keys = [ln["key"] for g in rendering for ln in g["lines"] if ln.get("who", "A") != "B"]
            done = await asyncio.to_thread(av.cached_many, keys)
            for g in rendering:
                if all(done.get(ln["key"]) for ln in g["lines"] if ln.get("who", "A") != "B"):
                    g["status"], g["rendered"] = "ready", True
                    self.e.log(f"Avatar đã dựng xong đoạn kịch bản (~{g['dur']:.0f} giây).", "success")
                    self._save()

    def _cleanup(self, s: dict):
        """Giữ tối đa `program_keep` đoạn MỖI sản phẩm (ghim xoay vòng thì đoạn của sản phẩm khác vẫn còn để dùng lại).
        Xóa trước: đoạn lỗi cũ, đoạn đọc bằng giọng/tốc độ cũ; rồi đoạn đã phát lâu nhất; đoạn chưa phát xóa sau cùng."""
        keep = max(2, int(s.get("program_keep") or 6))
        sig = self._voice_sig(s)
        for g in list(self.segments):
            if g is self.cur or g.get("status") in ("writing", "voice"):
                continue
            if (g.get("status") == "error" and time.time() - g["created"] > 600) or \
                    (g.get("status") != "error" and g.get("voice_sig") != sig):
                self._forget(g)
        for prod in {g.get("product") for g in self.segments}:
            ready = [g for g in self.segments if g.get("product") == prod and g.get("status") in ("ready", "render")]
            victims = sorted((g for g in ready if g is not self.cur and not g.get("manual")),
                             key=lambda g: (0 if g.get("plays") else 1, g.get("last_played") or g["created"]))
            for g in victims[:max(0, len(ready) - keep)]:
                self._forget(g)

    def _forget(self, g: dict):
        self.segments.remove(g)
        keys = [ln["key"] for ln in g["lines"]]
        others = {ln["key"] for x in self.segments for ln in x["lines"]}
        keys = [k for k in keys if k not in others]
        if self.e.avatar_real.running and keys:
            try:
                self.e.avatar_real.forget(keys)
            except Exception:  # noqa: BLE001
                pass
        for ln in g["lines"]:
            if ln["key"] in keys:
                Path(ln["wav"]).unlink(missing_ok=True)

    # ---------- kịch bản thủ công / file âm thanh có sẵn ----------
    async def add_manual(self, s: dict, text: str, product_name: str, audio_path: str | None = None) -> dict:
        """Lời gõ tay (mỗi dòng 1 câu, không qua AI) hoặc 1 file âm thanh có sẵn -> 1 đoạn trong thư viện."""
        import hashlib
        from .engine import _write_wav  # noqa: PLC0415
        g = {"id": uuid.uuid4().hex[:10], "product": product_name or "", "created": time.time(), "status": "voice",
             "voice_sig": self._voice_sig(s), "lines": [], "dur": 0.0, "plays": 0, "manual": True}
        self.segments.append(g)
        try:
            if audio_path:
                src = Path(audio_path)
                key = "file_" + hashlib.sha1(src.read_bytes()).hexdigest()[:16]
                wav = audio_dir() / f"{key}.wav"
                if not wav.exists():
                    try:
                        samples, sr = decode(src)
                    except Exception as exc:  # noqa: BLE001
                        raise RuntimeError("Không đọc được file âm thanh này — dùng .wav, .mp3, .flac hoặc .ogg.") from exc
                    await asyncio.to_thread(_write_wav, wav, samples, sr)
                samples, sr = decode(wav)
                g["lines"].append({"text": f"[file] {src.name}", "key": key, "wav": str(wav),
                                   "dur": round(len(samples) / sr, 2), "who": "A"})
            else:
                for t in [ln.strip() for ln in (text or "").splitlines() if ln.strip()]:
                    key = speech_key(t, s["voice"], s["rate"], s["volume"])
                    wav = audio_dir() / f"{key}.wav"
                    if not wav.exists():
                        data = await synthesize(t, s["voice"], s["rate"], s["volume"])
                        samples, sr = decode(data)
                        await asyncio.to_thread(_write_wav, wav, samples, sr)
                    samples, sr = decode(wav)
                    g["lines"].append({"text": t, "key": key, "wav": str(wav), "dur": round(len(samples) / sr, 2),
                                       "who": "A"})
            if not g["lines"]:
                raise RuntimeError("Chưa có câu nào.")
            g["dur"] = round(sum(ln["dur"] for ln in g["lines"]), 1)
            g["status"] = "render" if self.e.avatar_real.running else "ready"
            self.e.log(f"Đã thêm đoạn thủ công ({len(g['lines'])} câu, ~{g['dur']:.0f} giây).", "success")
            return {"ok": True, "id": g["id"], "dur": g["dur"]}
        except Exception as exc:  # noqa: BLE001
            self.segments.remove(g)
            return {"ok": False, "error": str(exc)}
        finally:
            self._save()

    def plan_product(self, name: str, minutes: float) -> dict:
        s = self._s()
        sec = int(min(300, max(45, float(s.get("program_segment_sec") or 120))))
        n = max(1, min(20, round(float(minutes) * 60 / sec)))
        self.plan += [name] * n
        return {"ok": True, "segments": n, "queued": len(self.plan)}

    def requeue(self, gid: str) -> dict:
        """Đưa đoạn đã đọc về đầu hàng chờ (phát sớm như đoạn mới)."""
        g = next((x for x in self.segments if x["id"] == gid), None)
        if not g:
            return {"ok": False, "error": "Không thấy đoạn này."}
        fresh = [x["created"] for x in self.segments if not x.get("plays") and x is not g]
        g["plays"] = 0
        g["created"] = (min(fresh) - 1) if fresh else time.time()
        self._save()
        return {"ok": True}

    def delete(self, gid: str) -> dict:
        g = next((x for x in self.segments if x["id"] == gid), None)
        if not g or g is self.cur or g.get("status") in ("writing", "voice"):
            return {"ok": False, "error": "Đoạn đang phát hoặc đang tạo — chờ xong rồi xóa."}
        self._forget(g)
        self._save()
        return {"ok": True}

    def clear_played(self) -> dict:
        n = 0
        for g in list(self.segments):
            if g.get("plays") and g is not self.cur:
                self._forget(g)
                n += 1
        self._save()
        return {"ok": True, "removed": n}

    # ---------- điều khiển từ giao diện ----------
    def prepare(self, n: int) -> dict:
        keep = max(2, int(self._s().get("program_keep") or 6))
        self.want_ready = max(0, min(keep, int(n)))
        return {"ok": True, "want": self.want_ready}

    def clear(self) -> dict:
        for g in list(self.segments):
            if g is not self.cur and g.get("status") not in ("writing", "voice"):
                self._forget(g)
        self.want_ready = 0
        self._save()
        return {"ok": True}

    def status(self) -> dict:
        s = self._s()
        gen_fps = 0.0
        if self.e.avatar_real.running:
            try:
                gen_fps = float(self.e.avatar_real.status().get("gen_fps") or 0)
            except Exception:  # noqa: BLE001
                pass
        segs = []
        for g in sorted(self.segments, key=lambda g: g["created"], reverse=True):
            segs.append({"id": g["id"], "status": g.get("status"), "lines": len(g["lines"]), "dur": g.get("dur", 0),
                         "plays": g.get("plays", 0), "product": g.get("product"), "usable": self._usable(g, s),
                         "current": g is self.cur, "preview": (g["lines"][0]["text"] if g["lines"] else "")[:90],
                         "manual": bool(g.get("manual")), "duo": any(ln.get("who") == "B" for ln in g["lines"]),
                         "text": "\n".join(("[Phụ] " if ln.get("who") == "B" else "") + ln["text"]
                                           for ln in g["lines"])[:1500]})
        sec = float(s.get("program_segment_sec") or 120)
        render_min = sec * 25 / gen_fps / 60 if gen_fps else None  # phút để dựng 1 đoạn
        return {"enabled": self.enabled(), "segments": segs, "busy": self.task is not None and not self.task.done(),
                "fresh_sec": round(self.fresh_seconds(s)), "want_ready": self.want_ready, "error": self.last_error,
                "plan": list(self.plan),
                "gen_fps": round(gen_fps, 1) or None,
                "render_min_per_segment": round(render_min, 1) if render_min else None,
                "keeps_up": (gen_fps >= 25) if gen_fps else None}
