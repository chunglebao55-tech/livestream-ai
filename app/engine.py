"""Core loop: receive live events, decide what to say, generate speech, send to the UI."""
from __future__ import annotations

import asyncio
import sys
import os
import re
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import customers, history, sessions
from . import ai as ai_mod
from .ai import ENABLED_PROVIDERS, PROVIDERS, AIResponder, describe_error
from .audio import AudioOut, decode, envelope, sfx_path
from .avatar_real import AvatarReal, audio_dir, speech_key
from .avatar_tools import AvatarTools
from .config import Settings
from .facebook_source import FacebookSource
from .overlay import OverlayServer, image_url
from .tiktok_source import TikTokSource
from .web_source import WebSource
from .tts import bind_settings, is_vietnamese, set_local, synthesize
from .voice_local import VoiceLocal
from .program import Program

QUESTION_HINTS = (
    "?", "không", "ko", "k ", "khong", "bao nhiêu", "bn", "giá", "gia", "sao", "gì", "gi ",
    "nào", "nao", "size", "ship", "còn", "con hang", "có ", "co ", "mấy", "may ", "ở đâu", "đâu",
    "khi nào", "bao lâu", "được không", "dc ko", "đc ko", "mua", "đặt", "order",
)


def _fold(text: str) -> str:
    """Lowercase and strip Vietnamese accents for loose keyword matching."""
    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


STUDIO = "TikTok LIVE Studio"


@dataclass
class Job:
    kind: str  # comment | gift | follow | join | manual | promo
    name: str = ""
    text: str = ""
    reply: str | None = None  # prebuilt text (skip AI)
    created: float = 0.0
    who: str = ""  # Live đôi: "B" = người phụ live (giọng 2, avatar không nhép)


def stock_of(p: dict | None) -> int | None:
    """Số hàng còn lại; None = sản phẩm không theo dõi tồn kho."""
    v = (p or {}).get("stock")
    if v is None or v == "":
        return None
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return None


def sold_out(p: dict | None) -> bool:
    return stock_of(p) == 0


_QTY = re.compile(r"(?:^|\D)(\d{1,2})\s*(?:cai|chiec|bo|doi|sp|hop|san pham|ao|quan|goi|chai|lo|tui|cuon|set)\b")


GENERIC_JOIN = {"khach", "khach facebook", "khach test", "ban", "user", ""}


def order_qty(folded: str) -> int:
    """'chốt 2 cái' -> 2. Không ghi số lượng -> 1 (tối đa 20 cho an toàn)."""
    m = _QTY.search(folded)
    return min(20, max(1, int(m.group(1)))) if m else 1


class Engine:
    def __init__(self, settings: Settings, emit: Callable[[str, dict], None]) -> None:
        self.settings = settings
        self._emit = emit
        self.ai = AIResponder()
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="engine", daemon=True)
        self.queue: asyncio.Queue[Job] | None = None
        self.source: TikTokSource | None = None
        self.facebook: FacebookSource | None = None
        self.web: WebSource | None = None
        self.paused = False
        self.recent: deque[str] = deque(maxlen=20)
        self.stats = {"comments": 0, "replies": 0, "likes": 0, "gifts": 0, "follows": 0, "viewers": 0, "orders": 0,
                      "pins": 0}
        self._last_pin_name: str | None = None
        self.audio = AudioOut(settings)
        self.avatar_real = AvatarReal(settings, self.log)
        self.avatar_tools = AvatarTools(settings, self.avatar_real, self.log)
        self.voice_local = VoiceLocal(settings, self.log)
        set_local(self.voice_local)
        bind_settings(settings)
        self.program = Program(self)
        self.overlay = OverlayServer()
        # Phiên live (cho báo cáo) + khách quen
        self.session = self._new_session()
        self._known_names = history.known_names()
        self._buyers: dict[str, dict] = {}
        self.reload_customers()
        self._greeted: set[str] = set()
        self._last_activity = time.monotonic()
        self._last_comment = time.monotonic()  # chỉ bình luận thật của khách (không tính lúc bot nói)
        self.engage_log: deque = deque(maxlen=40)  # các lần mồi / shop đăng: {at, t, text, how, replies, ok}
        self._eng = {"live_since": 0.0, "last": 0.0, "i": -1, "sp": {}}
        self.posters: dict[str, WebSource] = {}  # mỗi sàn 1 cửa sổ nick shop riêng để đăng bình luận song song
        self._chan_last: dict[str, dict] = {}
        self._started = threading.Event()
        # Live tự động + ghim sản phẩm
        self.auto_on = False
        self._busy = False
        self._last_speech_end = time.monotonic()
        self.pin_index = 0
        self._pin_started = time.monotonic()
        self._line_counter = 0
        self._product_line_idx: dict[str, int] = {}
        self._general_idx = 0
        # Bảng "trước khi live": tình trạng thật lần gần nhất của từng dịch vụ
        self.source_state: dict[str, str] = {}
        self.ai_health: dict | None = None  # {"ok", "at", "error"}
        self.tts_health: dict | None = None
        self._cur_pipe: dict | None = None  # bình luận đang xử lý: đi qua từng khâu
        self.flash: dict | None = None  # flash sale đang chạy: {name, price, old, until, minutes, orders, warned}
        self.gift: dict | None = None  # minigame quay số đang mở
        self.gift_last: dict | None = None  # kết quả lần quay gần nhất (cho bảng điều khiển)
        from .reply_cache import ReplyCache
        self.reply_cache = ReplyCache()
        self.last_pipe: dict | None = None

    # ---------- đường đi của bình luận ----------
    PIPE_STAGES = (("recv", "Nhận bình luận"), ("ai", "AI viết câu trả lời"), ("voice", "Đọc thành tiếng"),
                   ("out", "Phát lên live"))

    def _pipe_begin(self, job: Job) -> None:
        now = time.monotonic()
        self._cur_pipe = {"name": job.name, "text": job.text, "reply": "", "t0": job.created or now,
                          "stages": {k: {"label": lb, "state": "wait"} for k, lb in self.PIPE_STAGES},
                          "time": time.strftime("%H:%M:%S")}
        st = self._cur_pipe["stages"]["recv"]
        st.update(state="done", ms=int((now - self._cur_pipe["t0"]) * 1000),
                  note="chờ trong hàng" if now - self._cur_pipe["t0"] > 0.5 else "")
        self._pipe_emit()

    def _pipe(self, stage: str, state: str, note: str = "") -> None:
        p = self._cur_pipe
        if not p:
            return
        st = p["stages"][stage]
        now = time.monotonic()
        if state == "run":
            st["t"] = now
            if stage == "out":
                p["first_sound_ms"] = int((now - p["t0"]) * 1000)  # khách chờ bao lâu mới nghe trả lời
        elif "t" in st and state in ("done", "error"):
            st["ms"] = int((now - st["t"]) * 1000)
        st["state"] = state
        if note:
            st["note"] = note
        self._pipe_emit()

    def _pipe_emit(self) -> None:
        p = self._cur_pipe
        if not p:
            return
        out = {"name": p["name"], "text": p["text"], "reply": p["reply"], "time": p["time"],
               "first_sound_ms": p.get("first_sound_ms"),
               "stages": [{"id": k, **{x: v for x, v in s.items() if x != "t"}} for k, s in p["stages"].items()]}
        self.last_pipe = out
        self.emit("pipe", out)

    def _pipe_end(self) -> None:
        p = self._cur_pipe
        if p:
            for st in p["stages"].values():
                if st["state"] in ("wait", "run"):
                    st["state"] = "skip" if st["state"] == "wait" else "done"
            self._pipe_emit()
        self._cur_pipe = None

    # ---------- lifecycle ----------
    def start(self) -> None:
        self._thread.start()
        self._started.wait(5)
        self.apply_overlay()

    def apply_overlay(self) -> dict:
        """Start/stop the OBS overlay server to match settings; returns its info."""
        s = self.settings.all()
        try:
            if s["overlay_enabled"] and not self.overlay.running:
                self.overlay.start(int(s["overlay_port"] or 17890))
                self._emit_pin()
            if self.overlay.running:
                self.emit("avatar", {"idle": image_url(s.get("avatar_idle", "")),
                                     "talk": image_url(s.get("avatar_talk", "")),
                                     "bounce": int(s.get("avatar_bounce", 60))})
                self.emit("clock", {"on": bool(s.get("clock_enabled")), "style": s.get("clock_style") or "classic",
                                    "size": s.get("clock_size") or "m", "align": s.get("clock_align") or "left"})
            elif not s["overlay_enabled"] and self.overlay.running:
                self.overlay.stop()
        except Exception as exc:  # noqa: BLE001
            self.log(f"Overlay: {exc}", "error")
        return self.overlay_info()

    def overlay_info(self) -> dict:
        if not self.overlay.running:
            return {"running": False}
        base = f"http://127.0.0.1:{self.overlay.port}/overlay"
        return {"running": True, "port": self.overlay.port,
                "urls": {**{w: f"{base}?w={w}" for w in ("all", "product", "subtitle", "alerts", "avatar", "clock", "video",
                                                          "giveaway")},
                         "avatarlive": f"{base}?w=avatarlive&port={int(self.settings.get('avatar_real_port') or 17891)}"}}

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.queue = asyncio.Queue()
        self.source = TikTokSource(self._handler_for("tiktok"))
        self.facebook = FacebookSource(self._handler_for("facebook"))
        self.web = WebSource(self._handler_for("web"), self.settings)
        self.loop.create_task(self._worker())
        self.loop.create_task(self._auto_loop())
        self.loop.create_task(self._warmup())
        self.loop.create_task(self._captcha_watch())
        if sys.platform == "win32":
            self.loop.create_task(self._studio_watch())
        self._started.set()
        self.loop.run_forever()

    async def _warmup(self) -> None:
        """Bật sẵn dịch vụ giọng offline lúc mở app để câu đầu tiên không phải chờ ~15 giây."""
        try:
            s = self.settings.all()
            if s.get("tts_enabled", True) and self.voice_local.status().get("installed"):
                await synthesize("xin chào", s["voice"])
        except Exception:  # noqa: BLE001 - chưa cài gói giọng / lỗi lúc mở app: báo ở mục kiểm tra trước live
            pass
        try:  # AI chạy trên máy (Ollama): nạp model vào GPU trước, lần đầu có thể mất vài chục giây
            s = self.settings.all()
            if "compat" in self.ai.tiers(s):
                from .ai import ollama_warmup
                await ollama_warmup(s)
        except Exception:  # noqa: BLE001 - Ollama chưa chạy: lỗi sẽ hiện khi trả lời bình luận
            pass

    def call(self, coro):
        """Run a coroutine on the engine loop from another thread."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def emit(self, kind: str, data: dict) -> None:
        if kind == "source" and data.get("platform"):
            self.source_state[data["platform"]] = data.get("state") or ""
        if kind == "pipe":  # chỉ cho bảng điều khiển, không đẩy lên overlay
            try:
                self._emit(kind, data)
            except Exception:  # noqa: BLE001
                pass
            return
        self.overlay.publish(kind, data)
        try:
            self._emit(kind, data)
        except Exception:  # noqa: BLE001 - UI may be closing
            pass

    def log(self, message: str, level: str = "info") -> None:
        self.emit("log", {"level": level, "message": message, "time": time.strftime("%H:%M:%S")})

    # ---------- public API (called from UI threads) ----------
    def stop_sources(self, keep: str = "") -> None:
        """Chỉ live 1 sàn: ngắt mọi nguồn bình luận khác `keep` (tiktok | facebook | web)."""
        if keep != "tiktok" and self.source and self.source.running:
            self.disconnect()
        if keep != "facebook" and self.facebook and getattr(self.facebook, "running", False):
            self.disconnect_facebook()
        if keep != "web" and self.web and self.web.running:
            self.web_stop()

    def connect(self, username: str) -> None:
        self.stop_sources("tiktok")
        self.settings.update({"tiktok_username": username})
        self.log(f"Đang kết nối tới live của @{username.lstrip('@')}...")
        self.emit("status", {"state": "connecting"})
        self.emit("source", {"platform": "tiktok", "state": "connecting"})
        self.call(self.source.start(username))

    def disconnect(self) -> None:
        self.call(self.source.stop())
        self.emit("status", {"state": "disconnected"})
        self.emit("source", {"platform": "tiktok", "state": "disconnected"})

    # Facebook (Graph API)
    def connect_facebook(self, token: str, live: str) -> None:
        self.stop_sources("facebook")
        self.settings.update({"fb_page_token": token, "fb_live": live})
        self.log("Đang kết nối Facebook Live...")
        self.emit("source", {"platform": "facebook", "state": "connecting"})
        self.call(self.facebook.start(token, live))

    def disconnect_facebook(self) -> None:
        self.call(self.facebook.stop())

    # Web (trình duyệt riêng)
    def web_open_account(self, url: str, account: str):
        self.settings.update({"browser_account": account or ""})

        async def run():
            await self._free_profile(account or "")
            await self.web.open_browser(url, account or "")
        return self.call(run()).result(timeout=45)

    async def _free_profile(self, account: str) -> None:
        """Một hồ sơ trình duyệt chỉ mở được ở một cửa sổ: cửa sổ kênh nào đang giữ thì đóng nó trước."""
        for plat, w in list(self.posters.items()):
            if w.browser_open and (w.profile or "") == account:
                await w.close_browser()
                self.posters.pop(plat, None)

    # ---------- kênh đăng bình luận của shop (mỗi sàn 1 nick shop, đúng tên shop) ----------
    CHANNELS = ("tiktok", "shopee", "facebook")

    def _web_for(self, plat: str) -> WebSource | None:
        from .platform_login import account_of
        acc = account_of(plat)
        if self.web.browser_open and (self.web.profile or "") == acc:
            return self.web
        w = self.posters.get(plat)
        return w if w and w.browser_open else None

    def channel_open(self, plat: str, kind: str = "live") -> str:
        """Mở cửa sổ nick shop của sàn (trang đăng nhập hoặc trang live). Trả link đã mở."""
        from .platform_login import account_of, live_url, login_url
        if plat not in self.CHANNELS:
            raise RuntimeError("Sàn không hợp lệ.")
        s = self.settings.all()
        url = login_url(s, plat) if kind == "login" else live_url(s, plat)
        acc = account_of(plat)

        async def run():
            if self.web.browser_open and (self.web.profile or "") == acc:
                await self.web.open_browser(url, acc)  # cửa sổ chính đang là nick này: mở thêm tab
                return
            w = self.posters.get(plat)
            if not w:
                async def _ignore(kind: str, data: dict) -> None:
                    return None
                w = self.posters[plat] = WebSource(_ignore, self.settings)
            await w.open_browser(url, acc)
        self.call(run()).result(timeout=45)
        self.emit("engage", self.engage_state())
        return url

    def channel_close(self, plat: str) -> None:
        w = self.posters.pop(plat, None)
        if w and w.browser_open:
            self.call(w.close_browser()).result(timeout=20)
        self.emit("engage", self.engage_state())

    def channels_close_all(self) -> None:
        for plat in list(self.posters):
            try:
                self.channel_close(plat)
            except Exception:  # noqa: BLE001
                pass

    def channel_teach(self, plat: str) -> dict | None:
        """Dạy ô bình luận trên cửa sổ live của kênh (tab trang live đang mở)."""
        w = self._web_for(plat)
        if not w:
            raise RuntimeError("Chưa mở cửa sổ live của kênh này. Bấm 🌐 Mở trang live trước.")

        async def run():
            tabs = [t for t in await w.tabs() if t["url"].startswith("http")]
            if not tabs:
                raise RuntimeError("Cửa sổ chưa mở trang live nào.")
            return await w.teach_box(tabs[-1]["id"])
        return self.call(run()).result(timeout=320)

    def channel_state(self) -> list[dict]:
        s = self.settings.all()
        on = s.get("shop_channels") or {}
        info = s.get("login_info") or {}
        boxes = set((s.get("reply_selectors") or {}).keys())
        out = []
        for plat in self.CHANNELS:
            w = self._web_for(plat)
            li = info.get(plat) or {}
            out.append({"plat": plat, "on": bool(on.get(plat)), "open": bool(w),
                        "main": bool(w is self.web), "logged": li.get("logged"), "name": li.get("name") or "",
                        "box": any(plat in h for h in boxes),
                        "last": self._chan_last.get(plat)})
        return out

    def _channel_targets(self) -> list[str]:
        on = self.settings.get("shop_channels") or {}
        return [p for p in self.CHANNELS if on.get(p)]

    async def _post_one(self, plat: str, text: str) -> dict:
        names = {"tiktok": "TikTok", "shopee": "Shopee", "facebook": "Facebook"}
        w = self._web_for(plat)
        if not w:
            res = {"ok": False, "error": f"Chưa mở cửa sổ live {names[plat]}"}
        else:
            try:
                res = await w.post_text(text)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
        self._chan_last[plat] = {"t": time.strftime("%H:%M:%S"), "ok": bool(res.get("ok")),
                                 "error": "" if res.get("ok") else (res.get("error") or "lỗi")}
        return res

    def login_check(self, plat: str) -> dict:
        from .platform_login import account_of, domain_of
        s = self.settings.all()
        w = self.posters.get(plat)
        src = w if w and w.browser_open else self.web  # cửa sổ kênh đang giữ hồ sơ thì hỏi thẳng nó
        res = self.call(src.login_status(account_of(plat), plat, domain_of(s, plat))).result(timeout=60)
        info = dict(s.get("login_info") or {})
        info[plat] = {**res, "at": time.time()}
        self.settings.update({"login_info": info})
        return res

    def web_close(self):
        return self.call(self.web.close_browser()).result(timeout=15)

    def web_teach_box(self, tab_id: str) -> dict | None:
        return self.call(self.web.teach_box(tab_id)).result(timeout=320)

    def web_post(self, text: str) -> dict:
        return self.call(self.web.post_text(text)).result(timeout=30)

    def cart_fetch(self) -> dict:
        """Lấy sản phẩm của giỏ live sàn đang chọn bằng trình duyệt đã đăng nhập của sàn đó (giữ thứ tự giỏ)."""
        from .platform_login import account_of, cart_url
        s = self.settings.all()
        plat = s.get("live_platform") or "tiktok"
        url = cart_url(s, plat)
        if not url:
            raise RuntimeError("Sàn này không có giỏ live — thêm sản phẩm bằng tay hoặc từ link.")

        async def run():
            await self._free_profile(account_of(plat))
            res = await self.web.grab_cart(url, account_of(plat))
            if res["login"]:
                raise RuntimeError("Sàn đòi đăng nhập — đăng nhập trong cửa sổ trình duyệt vừa mở (hoặc ở trang Tài khoản sàn) rồi bấm lại.")
            items, how = res["products"], "data"
            if not items and len(res["page_text"]) > 80:
                from .ai import provider_ready
                if not any(provider_ready(s, p) for p in ENABLED_PROVIDERS):
                    raise RuntimeError("Không đọc được dữ liệu giỏ từ trang này. Kiểm tra lại link trang giỏ live, "
                                       "hoặc bật AI (trang Nguồn AI) để app đọc chữ trên trang.")
                items, how = await self.ai.extract_products(s, res["page_text"]), "ai"
            return {"products": items, "url": res["url"], "how": how}
        return self.call(run()).result(timeout=180)

    def web_import_products(self, tab_id: str) -> list[dict]:
        async def run():
            text = await self.web.tab_text(tab_id)
            if len(text) < 40:
                raise RuntimeError("Trang trống — mở trang giỏ hàng/danh sách sản phẩm rồi thử lại.")
            return await self.ai.extract_products(self.settings.all(), text)
        return self.call(run()).result(timeout=240)

    def _post_reply_text(self, s: dict, name: str, reply: str) -> None:
        """Gõ câu trả lời thành chữ vào ô bình luận của trang live (nếu bật), giãn cách để không bị coi là spam."""
        if not s.get("post_reply_text") or not self.web.browser_open:
            return
        now = time.monotonic()
        if now - getattr(self, "_last_post", 0) < float(s.get("post_reply_gap_sec") or 10):
            return
        self._last_post = now
        text = " ".join((reply or "").split())
        if s.get("post_reply_mention", True) and name and not text.startswith("@"):
            text = f"@{name} {text}"
        mx = int(s.get("post_reply_max") or 150)
        if len(text) > mx:
            cut = text[:mx].rsplit(" ", 1)[0]
            text = cut.rstrip(",.;:") + "…"

        async def run():
            try:
                res = await self.web.post_text(text)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
            if res.get("ok"):
                self.stats["posted"] = self.stats.get("posted", 0) + 1
            else:
                self.log(f"Gõ trả lời lên trang live: {res.get('error')}", "warn")
                if res.get("captcha"):
                    self._captcha_alert(res.get("host") or "trang live", res.get("tab", ""))
        asyncio.ensure_future(run(), loop=self.loop)

    def _captcha_alert(self, host: str, tab_id: str = "", front=None, detail: str = "") -> None:
        last = getattr(self, "_captcha_at", {})
        if time.monotonic() - last.get(host, -1e9) < 60:
            return
        last[host] = time.monotonic()
        self._captcha_at = last
        self.captcha_hosts = getattr(self, "captcha_hosts", set()) | {host}
        msg = detail or f"{host} đang yêu cầu xác minh (captcha). Hãy giải trên cửa sổ trình duyệt của app — live vẫn chạy tiếp."
        self.log(f"⚠ {msg}", "warn")
        self.emit("alert", {"kind": "captcha", "host": host, "message": msg})
        s = self.settings.all()
        if s.get("captcha_front", True):
            if front is not None:
                try:
                    front()
                except Exception:  # noqa: BLE001
                    pass
            elif tab_id:
                asyncio.ensure_future(self.web.bring_front(tab_id), loop=self.loop)
        self._notify_phone(s, f"⚠ LiveMate: {msg}")

    def _notify_phone(self, s: dict, text: str) -> None:
        tok, chat = (s.get("telegram_bot_token") or "").strip(), (s.get("telegram_chat_id") or "").strip()
        if not (tok and chat):
            return

        async def run():
            try:
                import httpx
                async with httpx.AsyncClient(timeout=10) as c:
                    r = await c.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={"chat_id": chat, "text": text})
                    if r.status_code != 200:
                        self.log(f"Gửi Telegram lỗi ({r.status_code}) — kiểm tra token và chat id.", "warn")
            except Exception as exc:  # noqa: BLE001
                self.log(f"Gửi Telegram lỗi: {exc}", "warn")
        asyncio.ensure_future(run(), loop=self.loop)

    async def _studio_watch(self) -> None:
        """Theo dõi cửa sổ TikTok LIVE Studio (2 giây/lần): hiện cửa sổ xác minh -> kêu, đưa lên trên, báo điện thoại."""
        from . import studio_watch as sw
        w = sw.StudioWatcher()
        self.studio_watcher = w
        active: dict[int, dict] = {}
        while True:
            await asyncio.sleep(2)
            try:
                if not self.settings.get("studio_watch", True) or (self.settings.get("live_platform") or "tiktok") != "tiktok":
                    continue
                running, sus = await asyncio.to_thread(w.poll)
                self.studio_running = running
                cur = {x["hwnd"]: x for x in sus}
                for hwnd, x in cur.items():
                    if hwnd in active:
                        continue
                    active[hwnd] = x
                    what = f"cửa sổ xác minh “{x['title']}”" if x["why"] == "title" else \
                        f"một hộp thoại mới{(' “' + x['title'] + '”') if x['title'] else ''} (có thể là captcha)"
                    getattr(self, "_captcha_at", {}).pop(STUDIO, None)
                    self._captcha_alert(STUDIO, front=lambda h=hwnd: sw.raise_window(h),
                                        detail=f"TikTok LIVE Studio vừa hiện {what}. Hãy giải trên LIVE Studio — "
                                               "app vẫn chạy live.")
                if active and not cur:
                    active.clear()
                    if STUDIO in getattr(self, "captcha_hosts", set()):
                        self.captcha_hosts.discard(STUDIO)
                        self.log("✓ TikTok LIVE Studio: cửa sổ xác minh đã đóng, chạy tiếp bình thường.", "success")
                        self.emit("alert", {"kind": "captcha_ok", "host": STUDIO, "message": "LIVE Studio đã qua xác minh."})
                else:
                    for h in [h for h in active if h not in cur]:
                        active.pop(h)
            except Exception:  # noqa: BLE001
                pass

    def studio_ignore(self) -> None:
        """Hộp thoại vừa báo không phải captcha -> bỏ qua."""
        w = getattr(self, "studio_watcher", None)
        if not w:
            return
        from . import studio_watch as sw
        for x in sw.studio_windows():
            w.ignore(x["hwnd"])

    def test_phone(self) -> None:
        self._notify_phone(self.settings.all(), "✅ LiveMate: báo về điện thoại đã hoạt động.")

    async def _captcha_watch(self) -> None:
        while True:
            await asyncio.sleep(8)
            try:
                if not (self.settings.get("captcha_alert", True) and self.web and self.web.browser_open):
                    continue
                hits = await self.web.captcha_tabs()
                for h in hits:
                    self._captcha_alert(h["host"], h["id"])
                now_hosts = {h["host"] for h in hits} | {STUDIO}  # LIVE Studio do vòng _studio_watch tự xóa
                for host in list(getattr(self, "captcha_hosts", set()) - now_hosts):  # đã giải xong
                    self.captcha_hosts.discard(host)
                    getattr(self, "_captcha_at", {}).pop(host, None)
                    self.log(f"✓ {host}: đã qua xác minh, chạy tiếp bình thường.", "success")
                    self.emit("alert", {"kind": "captcha_ok", "host": host, "message": f"{host} đã qua xác minh."})
            except Exception:  # noqa: BLE001
                pass

    def web_open(self, url: str):
        self.settings.update({"web_url": url})
        return self.call(self.web.open_browser(url)).result(timeout=20)

    def web_tabs(self) -> list[dict]:
        return self.call(self.web.tabs()).result(timeout=10)

    def web_teach(self, tab_id: str) -> dict | None:
        return self.call(self.web.teach(tab_id)).result(timeout=320)

    def web_start(self, tab_id: str) -> None:
        self.stop_sources("web")
        self.emit("source", {"platform": "web", "state": "connecting"})
        self.call(self.web.start(tab_id))

    def web_stop(self) -> None:
        self.call(self.web.stop())

    def simulate_comment(self, name: str, text: str) -> None:
        self.call(self._on_live_event("comment", {"name": name or "Khách test", "text": text, "platform": "test"}))

    def _handler_for(self, source: str):
        async def handle(kind: str, data: dict) -> None:
            data = {**data, "source": source}
            data.setdefault("platform", source)
            await self._on_live_event(kind, data)
        return handle

    def speak(self, text: str) -> None:
        self.call(self._enqueue(Job("manual", text=text, reply=text), force=True))

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.log("Đã tạm dừng AI trả lời." if paused else "AI tiếp tục trả lời.")

    def clear_queue(self) -> None:
        async def _clear():
            n = 0
            while not self.queue.empty():
                self.queue.get_nowait()
                n += 1
            self.emit("queue", {"size": 0})
            self.log(f"Đã xóa {n} mục trong hàng đợi.")
        self.call(_clear())

    def skip_speech(self) -> None:
        self.audio.stop("speech")
        self.avatar_real.skip()

    def stop_sfx(self) -> None:
        self.audio.stop("sfx")

    def test_voice(self, text: str) -> None:
        async def _t():
            try:
                await self._say(text)
            except Exception as exc:  # noqa: BLE001
                self.tts_health = {"ok": False, "at": time.time(), "error": str(exc)[:200]}
                self.log(f"Lỗi giọng đọc: {exc}", "error")
        self.call(_t())

    def preview_voice(self, text: str, voice: str, pitch: int, rate: int) -> None:
        """Nghe thử giọng đang thiết kế (giọng gốc + cao độ + tốc độ) mà không đổi cài đặt."""
        async def _t():
            try:
                mp3 = await synthesize(text, voice, rate, self.settings.all().get("volume", 100), pitch=pitch)
                if mp3:
                    samples, sr = decode(mp3)
                    await asyncio.to_thread(self.audio.play, samples, sr, "speech")
            except Exception as exc:  # noqa: BLE001
                self.log(f"Lỗi nghe thử giọng: {exc}", "error")
        self.call(_t())

    def set_auto(self, on: bool) -> None:
        def _set():
            self.auto_on = on
            if on:
                now = time.monotonic()
                self._timers = {"time": now, "join": now, "deal": now}
                products = self._products()
                if not products:
                    self.log("Chưa có sản phẩm nào. Live tự động sẽ chỉ đọc câu chung.", "warn")
                self.pin_index = min(self.pin_index, max(0, len(products) - 1))
                self._pin_started = time.monotonic()
                self._last_speech_end = 0  # nói ngay câu đầu tiên
                self._emit_pin()
            self.emit("auto", {"on": on})
            self.log("Đã bật live tự động." if on else "Đã tắt live tự động.", "success" if on else "info")
        self.loop.call_soon_threadsafe(_set)

    def move_pin(self, step: int = 0, index: int | None = None, platform: bool = True) -> None:
        def _move():
            products = self._products()
            if not products:
                return
            self.pin_index = (index if index is not None else self.pin_index + step) % len(products)
            self._pin_started = time.monotonic()
            self._product_line_idx.pop(products[self.pin_index]["name"], None)
            self._emit_pin()
            self.log(f"Đang ghim: {products[self.pin_index]['name']}")
            if platform:
                self._platform_pin(products[self.pin_index])
        self.loop.call_soon_threadsafe(_move)

    def _platform_pin(self, product: dict) -> None:
        """If enabled, click the pin button on the platform's live manager page (runs on the loop)."""
        if not self.settings.get("auto_pin_platform") or not self.web.browser_open or self.settings.get("live_no_cart"):
            return
        name = (product.get("platform_name") or product.get("name") or "").strip()

        async def run():
            try:
                res = await self.web.pin(name)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
            if res.get("ok"):
                self.log(f"Đã bấm Ghim trên sàn: {res.get('matched', name)}", "success")
            else:
                self.log(f"Ghim trên sàn: {res.get('error')}", "warn")
        asyncio.ensure_future(run(), loop=self.loop)

    def teach_pin(self, tab_id: str) -> dict | None:
        return self.call(self.web.teach_pin(tab_id)).result(timeout=320)

    def test_platform_pin(self) -> dict:
        p = self._pinned()
        if not p:
            return {"ok": False, "error": "Chưa có sản phẩm."}
        return self.call(self.web.pin((p.get("platform_name") or p["name"]).strip())).result(timeout=30)

    def product_from(self, url: str, text: str) -> dict:
        """Blocking: read a product page (or pasted text) and let the AI fill name/price/desc/script."""
        async def run():
            page = text
            if url:
                page = (await self.web.page_text(url)) + ("\n\nGhi chú thêm của người bán:\n" + text if text else "")
            if not page.strip():
                raise RuntimeError("Nhập link sản phẩm hoặc dán mô tả.")
            data = await self.ai.extract_product(self.settings.all(), page, url)
            m = re.search(r"^IMAGE: (https?://\S+)", page, re.M)
            if data is not None:
                data["image"] = m.group(1) if m else ""
            if not data or not data.get("found"):
                raise RuntimeError("Không đọc được thông tin sản phẩm (trang yêu cầu đăng nhập/captcha?). "
                                   "Hãy mở Trình duyệt của app, đăng nhập, rồi thử lại, hoặc dán mô tả.")
            return data
        return self.call(run()).result(timeout=180)

    def faq(self) -> dict:
        questions, total = history.recent_questions()
        if not questions:
            return {"groups": [], "total": 0}
        groups = self.call(self.ai.summarize_faq(self.settings.all(), questions)).result(timeout=180)
        return {"groups": groups, "total": total}

    # ---------- phiên live & báo cáo ----------
    @staticmethod
    def _new_session() -> dict:
        return {"started": time.time(), "commenters": {}, "orders": [], "gifts": [], "returning": [],
                "peak_viewers": 0, "timeline": {}, "saved_min": -1, "flashes": [], "giveaways": []}

    # cột trong từng phút của timeline: bình luận, AI đáp, chốt đơn, người xem (cao nhất), quà
    _TL = {"c": 0, "r": 1, "o": 2, "v": 3, "g": 4}

    def _tl(self, field: str, n: int = 1) -> None:
        ses = self.session
        minute = int((time.time() - ses["started"]) // 60)
        b = ses["timeline"].setdefault(minute, [0, 0, 0, 0, 0])
        i = self._TL[field]
        b[i] = max(b[i], n) if field == "v" else b[i] + n
        if minute != ses["saved_min"]:  # tự lưu mỗi phút một lần: app tắt đột ngột cũng không mất buổi live
            ses["saved_min"] = minute
            self.save_session()

    def save_session(self) -> None:
        """Lưu buổi hiện tại vào Lịch sử live (bỏ qua buổi trống)."""
        st = self.stats
        if not (st["comments"] or st["orders"] or self.session["peak_viewers"]):
            return
        try:
            sessions.save(self.session_report())
        except Exception as exc:  # noqa: BLE001 - lưu lịch sử không được làm hỏng buổi live
            self.log(f"Không lưu được lịch sử buổi live: {exc}", "warn")

    def new_session(self) -> None:
        self.save_session()
        prev = int(self.session["started"])
        self.session = self._new_session()
        if int(self.session["started"]) <= prev:  # id buổi = giây bắt đầu: không được trùng buổi trước
            self.session["started"] = prev + 1.0
        self.stats.update({k: 0 for k in self.stats})
        self._greeted.clear()
        self._known_names = history.known_names()
        self.reload_customers()
        self.emit("stats", self.stats)
        self.log("Đã bắt đầu phiên live mới (số liệu báo cáo được đặt lại).", "success")

    def reload_customers(self) -> None:
        """Đọc lại khách đã mua ở các buổi trước + nhãn VIP/bom (không tính buổi đang chạy)."""
        try:
            self._buyers = customers.index(exclude=str(int(self.session["started"])))
        except Exception as exc:  # noqa: BLE001 - lỗi đọc file khách không được chặn buổi live
            self._buyers = {}
            self.log(f"Không đọc được danh sách khách hàng: {exc}", "warn")

    def session_report(self) -> dict:
        ses = self.session
        mins = int((time.time() - ses["started"]) // 60)
        top = sorted(ses["commenters"].items(), key=lambda kv: kv[1], reverse=True)[:10]
        gifters: dict[str, int] = {}
        for g in ses["gifts"]:
            gifters[g["name"]] = gifters.get(g["name"], 0) + max(1, g["diamonds"])
        products: dict[str, int] = {}
        for o in ses["orders"]:
            if o["product"]:
                products[o["product"]] = products.get(o["product"], 0) + (o.get("qty") or 1)
        tl = dict(list(ses["timeline"].items()))
        last = max(tl, default=-1)
        timeline = [dict(zip(("m", *self._TL), [m, *tl.get(m, [0, 0, 0, 0, 0])])) for m in range(last + 1)]
        return {
            "id": str(int(ses["started"])),
            "ts": int(ses["started"]),
            "platform": self.settings.get("live_platform") or "tiktok",
            "timeline": timeline,
            "started": time.strftime("%H:%M %d/%m/%Y", time.localtime(ses["started"])),
            "duration_min": mins,
            "stats": dict(self.stats),
            "peak_viewers": ses["peak_viewers"],
            "unique_commenters": len(ses["commenters"]),
            "top_commenters": top,
            "orders": ses["orders"],
            "orders_by_product": sorted(products.items(), key=lambda kv: kv[1], reverse=True),
            "top_gifters": sorted(gifters.items(), key=lambda kv: kv[1], reverse=True)[:10],
            "returning": ses["returning"],
            "flashes": list(ses.get("flashes") or []),
            "giveaways": list(ses.get("giveaways") or []),
            "engage": list(ses.get("engage") or []),
            "questions": history.questions_since(ses["started"])[-60:],
        }

    def review_session(self, report: dict) -> str:
        """Blocking: AI comments on the session and suggests improvements."""
        return self.call(self.ai.review_session(self.settings.all(), report)).result(timeout=180) or ""

    def refresh_pin(self) -> None:
        self.loop.call_soon_threadsafe(self._emit_pin)

    def product_kit(self, product: dict) -> dict:
        """Blocking (UI thread): AI viết thông tin bán hàng + câu ưu đãi + 15 hỏi–đáp cho 1 sản phẩm."""
        return self.call(self.ai.product_kit(self.settings.all(), product)).result(timeout=180)

    def generate_script(self, product: dict) -> list[str]:
        """Blocking call from a UI thread: ask the AI to write script lines for one product."""
        return self.call(self.ai.generate_script(self.settings.all(), product)).result(timeout=120)

    def test_ai(self) -> None:
        async def _t():
            s = self.settings.all()
            try:
                reply = await self.ai.reply_comment(s, "Khách test", "Shop ơi giá bao nhiêu vậy?", [])
                self.ai_health = {"ok": True, "at": time.time()}
                self.log(f"Kết nối AI OK. Trả lời thử: {reply or '(bỏ qua)'}", "success")
            except Exception as exc:  # noqa: BLE001
                self.ai_health = {"ok": False, "at": time.time(), "error": describe_error(exc)}
                self.log(describe_error(exc), "error")
        self.call(_t())

    # ---------- live events ----------
    async def _on_live_event(self, kind: str, data: dict) -> None:
        s = self.settings.all()
        src = data.get("source", "tiktok")
        label = {"tiktok": "TikTok", "facebook": "Facebook", "web": data.get("platform", "web").capitalize()}.get(src, src)
        if kind == "connected":
            if src == "tiktok":
                self.emit("status", {"state": "connected", "username": data.get("username")})
            self.emit("source", {"platform": src, "state": "connected", "label": data.get("username")})
            extra = f" ({data['count']} bình luận đang hiện trên trang)" if "count" in data else ""
            self.log(f"{label}: đã kết nối {data.get('username')}{extra}.", "success")
        elif kind in ("disconnected", "live_end"):
            if src == "tiktok":
                self.emit("status", {"state": "disconnected"})
            self.emit("source", {"platform": src, "state": "disconnected"})
            if kind == "live_end":
                self.log(f"{label}: buổi live đã kết thúc.", "warn")
                self.save_session()
        elif kind == "error":
            if src == "tiktok":
                self.emit("status", {"state": "disconnected"})
            self.emit("source", {"platform": src, "state": "disconnected"})
            self.log(data["message"], "error")
        elif kind == "viewers":
            if data.get("count") is not None:
                self.stats["viewers"] = data["count"]
                self.session["peak_viewers"] = max(self.session["peak_viewers"], data["count"] or 0)
                self._tl("v", data["count"] or 0)
                self.emit("stats", self.stats)
        elif kind == "like":
            self.stats["likes"] = data.get("total") or self.stats["likes"] + (data.get("count") or 1)
            self.emit("stats", self.stats)
        elif kind == "comment":
            await self._handle_comment(s, data["name"], data["text"], data.get("platform", "tiktok"))
        elif kind == "gift":
            self.stats["gifts"] += 1
            self._tl("g")
            self.emit("stats", self.stats)
            label = f"{data['gift']} x{data['count']}" if data.get("count", 1) > 1 else data["gift"]
            self.emit("event", {"type": "gift", "name": data["name"], "text": label})
            self.session["gifts"].append({"name": data["name"], "gift": label, "diamonds": data.get("diamonds") or 0,
                                          "time": time.strftime("%H:%M")})
            big = (data.get("diamonds") or 0) >= int(s.get("big_gift_diamonds") or 99)
            self.play_sfx(s["sfx_gift_big"] if big else s["sfx_gift"])
            if s["thank_gifts"]:
                text = s["gift_template"].format(name=data["name"], gift=data["gift"], count=data.get("count", 1))
                await self._enqueue(Job("gift", data["name"], label, reply=text, who=self._greeter(s)))
        elif kind == "follow":
            self.stats["follows"] += 1
            self.emit("stats", self.stats)
            self.emit("event", {"type": "follow", "name": data["name"], "text": "đã follow"})
            self.play_sfx(s["sfx_follow"])
            if s["thank_follows"]:
                await self._enqueue(Job("follow", data["name"], reply=s["follow_template"].format(name=data["name"]),
                                        who=self._greeter(s)))
        elif kind == "join":
            if float(s.get("join_thanks_min") or 0) > 0:  # gom tên, cảm ơn theo nhịp (đỡ ồn hơn chào từng người)
                self._joined = ([n for n in getattr(self, "_joined", []) if n != data["name"]] + [data["name"]])[-20:]
            elif s["welcome_joins"]:
                await self._enqueue(Job("join", data["name"], reply=s["join_template"].format(name=data["name"]),
                                        who=self._greeter(s)))

    async def _handle_comment(self, s: dict, name: str, text: str, platform: str = "tiktok") -> None:
        text = (text or "").strip()
        if not text:
            return
        ignore = {_fold(x.strip()) for x in (s.get("ignore_users") or "").split(",") if x.strip()}
        if ignore and _fold(name or "") in ignore:
            return
        self.stats["comments"] += 1
        self._tl("c")
        self.emit("stats", self.stats)
        buyer = self._buyers.get(customers.key(name)) or {}
        regular = name in self._known_names or buyer.get("orders", 0) > 0
        self.emit("comment", {"name": name, "text": text, "platform": platform, "regular": regular,
                              "tag": buyer.get("tag", ""), "bought": buyer.get("orders", 0),
                              "time": time.strftime("%H:%M:%S")})
        self.recent.append(f"{name}: {text}")
        self._last_activity = time.monotonic()
        self.session["commenters"][name] = self.session["commenters"].get(name, 0) + 1
        self._last_comment = time.monotonic()
        last = self.engage_log[-1] if self.engage_log else None
        if last and last["how"] != "shop" and time.time() - last["at"] <= 60 and name not in last["who"]:
            last["who"].append(name)  # khách bình luận trong 1 phút sau câu mồi: tính là mồi có tác dụng
            last["replies"] = len(last["who"])
        if regular and name not in self._greeted:
            self._greeted.add(name)
            self.session["returning"].append(name)
            if s.get("welcome_back"):
                last = buyer.get("last_product", "") if buyer.get("tag") != "bom" else ""
                tmpl = (s.get("welcome_buyer_template") or "") if last else ""
                greet = (tmpl or s.get("welcome_back_template") or "").replace("{name}", name).replace("{last}", last)
                if greet:
                    await self._enqueue(Job("welcome", name, reply=greet))

        folded = _fold(text)
        blocked = [w.strip() for w in (s.get("blocked_words") or "").split(",") if w.strip()]
        if any(_fold(w) in folded for w in blocked):
            return
        if self.gift and self._gift_join(name, platform, folded, buyer):
            return  # bình luận chỉ để tham gia minigame: không cần AI trả lời
        is_order = self._is_order(s, folded)
        is_question = not is_order and any(_fold(h) in folded + " " for h in QUESTION_HINTS)
        history.log_comment(platform, name, text, is_question)
        if is_order:
            self.stats["orders"] += 1
            self._tl("o")
            self.emit("stats", self.stats)
            bom = buyer.get("tag") == "bom"
            self.emit("event", {"type": "order", "name": name,
                                "text": f"chốt đơn: {text}" + (" ⚠ KHÁCH TỪNG BOM HÀNG" if bom else "")})
            if bom:
                note = buyer.get("note") or ""
                self.log(f"⚠ {name} (đã đánh dấu BOM HÀNG{': ' + note if note else ''}) vừa chốt đơn "
                         "— gọi xác nhận/cọc trước khi gửi hàng.", "warn")
            from .qa import order_items
            items = order_items(text, self._products())  # khách chốt theo mã: đúng món, đúng số lượng
            if not items:  # không nhắc mã: hiểu là món đang ghim
                pinned = self._pinned()
                items = [(pinned, order_qty(folded))] if pinned else [({}, order_qty(folded))]
            for prod, qty in items:
                self.session["orders"].append({"name": name, "text": text, "platform": platform,
                                               "product": prod.get("name", ""), "qty": qty,
                                               "time": time.strftime("%H:%M"), **({"flag": "bom"} if bom else {})})
                if self.flash and prod.get("name") == self.flash["name"]:
                    self.flash["orders"] += qty
                if prod.get("name"):
                    self._take_stock(prod["name"], qty, name)
            self.play_sfx(s["sfx_order"])
            if s["thank_orders"]:
                await self._enqueue(Job("order", name, text, reply=s["order_template"].replace("{name}", name),
                                        who=self._greeter(s)), force=True)
            return
        rule_answer = self._match_rule(s, folded, name)
        if rule_answer:
            await self._enqueue(Job("comment", name, text, reply=rule_answer))
            return
        qa_answer = self._qa_answer(s, text, name)
        if qa_answer:  # câu hỏi đã có trong hỏi–đáp của shop: đọc ngay, không gọi AI
            await self._enqueue(Job("comment", name, text, reply=qa_answer))
            return
        prod_name = (self._qa_product(text) or {}).get("name", "")
        # hỏi còn/hết hàng khi shop có theo dõi kho: không dùng câu cũ đã lưu (số tồn có thể đã đổi)
        asks_stock = re.search(r"(^|\W)(con|het)($|\W)", folded) and any(
            stock_of(p) is not None for p in self._products())
        hit = None if asks_stock else self.reply_cache.lookup(text, prod_name)
        if hit:  # AI đã trả lời câu giống hệt trước đó: đọc lại, không gọi AI
            await self._enqueue(Job("comment", name, text, reply=hit["a"].replace("{ten}", name)))
            return
        if is_question:
            self.reply_cache.miss(text, prod_name)
        if self.paused or not s["ai_enabled"]:
            return
        if s["reply_mode"] == "questions" and not is_question:
            return
        await self._enqueue(Job("comment", name, text))

    @staticmethod
    def _is_order(s: dict, folded: str) -> bool:
        keys = [_fold(k.strip()) for k in (s.get("order_keywords") or "").split(",") if k.strip()]
        return any(re.search(rf"(^|\W){re.escape(k)}($|\W)", folded) for k in keys)

    @staticmethod
    def _match_rule(s: dict, folded: str, name: str) -> str | None:
        for rule in s.get("rules") or []:
            answer = (rule.get("answer") or "").strip()
            keys = [_fold(k.strip()) for k in (rule.get("keywords") or "").split(",") if k.strip()]
            if answer and keys and any(re.search(rf"(^|\W){re.escape(k)}($|\W)", folded) for k in keys):
                return answer.replace("{name}", name)
        return None

    async def _enqueue(self, job: Job, force: bool = False) -> None:
        job.created = time.monotonic()
        max_q = int(self.settings.get("max_queue") or 15)
        if not force and self.queue.qsize() >= max_q:
            return
        await self.queue.put(job)
        self.emit("queue", {"size": self.queue.qsize()})

    # ---------- worker ----------
    async def _worker(self) -> None:
        while True:
            job = await self.queue.get()
            self._busy = True
            self.emit("queue", {"size": self.queue.qsize()})
            try:
                await self._process(job)
            except Exception as exc:  # noqa: BLE001
                self.log(f"Lỗi xử lý: {exc}", "error")
            finally:
                self._last_speech_end = time.monotonic()
                self._busy = False
            cooldown = float(self.settings.get("cooldown_sec") or 0)
            if cooldown > 0 and job.kind != "script":
                await asyncio.sleep(cooldown)

    async def _process(self, job: Job) -> None:
        if job.kind != "comment":
            return await self._process_job(job)
        self._pipe_begin(job)
        try:
            await self._process_job(job)
        except Exception:
            self._pipe("out", "error")
            raise
        finally:
            self._pipe_end()

    async def _process_job(self, job: Job) -> None:
        s = self.settings.all()
        # Drop stale comments (older than 90s) so replies stay relevant.
        if job.kind == "comment" and job.reply is None and time.monotonic() - job.created > 90:
            self._pipe("ai", "skip", "bỏ qua: bình luận đã cũ hơn 90 giây")
            return
        reply = job.reply
        if reply is not None:
            self._pipe("ai", "skip", "trả lời nhanh theo từ khóa")
        if reply is None:
            self._pipe("ai", "run")
            if self.paused and job.kind != "manual":
                return
            pinned = self._pinned_label()
            try:
                if job.kind == "script":
                    reply = await self.ai.rewrite(s, job.text, pinned) or job.text
                else:
                    reply = await self.ai.reply_comment(s, job.name, job.text, list(self.recent), pinned,
                                                        refs=self._qa_refs(s, job.text))
                self.ai_health = {"ok": True, "at": time.time()}
                self._pipe("ai", "done")
            except Exception as exc:  # noqa: BLE001
                self.ai_health = {"ok": False, "at": time.time(), "error": describe_error(exc)}
                self._pipe("ai", "error", describe_error(exc)[:120])
                self.log(describe_error(exc), "error")
                if job.kind != "script":
                    return
                reply = job.text  # kịch bản vẫn đọc câu gốc khi AI lỗi
            if not reply:
                self._pipe("ai", "skip", "AI chọn không trả lời")
                return
        if self._cur_pipe:
            self._cur_pipe["reply"] = reply
        if job.kind == "comment" and reply and job.text:
            self._post_reply_text(s, job.name, reply)
        if job.kind == "comment" and job.reply is None and reply and job.text:
            tpl = reply.replace(job.name, "{ten}") if job.name else reply  # đổi tên khách -> {ten} để dùng lại
            self.reply_cache.add(job.text, tpl, (self._qa_product(job.text) or {}).get("name", ""))
        if job.kind != "script":
            self.stats["replies"] += 1
            self._tl("r")
            self.emit("stats", self.stats)
        self.emit("reply", {"kind": job.kind, "name": job.name, "question": job.text, "text": reply,
                            "time": time.strftime("%H:%M:%S")})
        self._last_activity = time.monotonic()
        if s["tts_enabled"]:
            spoken = reply
            cohost_reads = False
            if job.kind == "comment" and job.text and self._duo(s):
                mode = s.get("duo_read_comments") or "off"
                self._duo_flip = not getattr(self, "_duo_flip", False)
                cohost_reads = mode == "always" or (mode == "alternate" and self._duo_flip)
            if cohost_reads:
                call = (s.get("duo_call_host") or "").strip()
                try:
                    await self._say(f"{call.capitalize() + ' ơi, ' if call else ''}bạn {job.name} hỏi: {job.text}", who="B")
                except Exception:  # noqa: BLE001
                    pass
            elif s.get("read_comment_before_reply") and job.kind == "comment" and job.text:
                spoken = f"{job.name} hỏi: {job.text}. {reply}"
            try:
                await self._say(spoken, filler=job.kind == "comment" and not cohost_reads, who=job.who)
            except Exception as exc:  # noqa: BLE001
                self.tts_health = {"ok": False, "at": time.time(), "error": str(exc)[:200]}
                self._pipe("voice", "error", str(exc)[:120])
                self.log(f"Lỗi giọng đọc: {exc}", "error")
        else:
            self._pipe("voice", "skip", "đang tắt giọng đọc")

    async def _say(self, text: str, filler: bool = False, who: str = "") -> None:
        s = self.settings.all()
        voice = s["voice"]
        cohost = who == "B" and bool(s.get("voice2"))
        if cohost:
            voice = s["voice2"]
        elif (s.get("reply_language") or "vi") != "vi" and not is_vietnamese(text):
            fv = s.get("foreign_voice") or ""
            voice = fv if fv.startswith("vieneu:") else voice  # câu tiếng nước ngoài: giọng riêng nếu đã chọn
        self._pipe("voice", "run", "giọng offline")
        mp3 = await synthesize(text, voice, s["rate"], s["volume"])
        if not mp3:
            self.tts_health = {"ok": False, "at": time.time(), "error": "Không đọc được câu (kiểm tra gói giọng offline)."}
            self._pipe("voice", "error", "không đọc được câu")
            return
        self.tts_health = {"ok": True, "at": time.time()}
        self._pipe("voice", "done")
        samples, sr = decode(mp3)
        if cohost:  # người phụ live: chỉ phát tiếng, avatar người dẫn vẫn nghỉ (không nhép theo giọng người khác)
            await asyncio.to_thread(self.audio.play, samples, sr, "speech")
            return
        self.emit("speaking", {"on": True, "env": envelope(samples, sr), "frame_ms": 50})
        try:
            if s.get("avatar_real_enabled") and self.avatar_real.running:
                # avatar người thật tự phát tiếng + hình cho khớp; câu đã dựng sẵn (cùng khóa) phát ngay
                key = speech_key(text, voice, s["rate"], s["volume"])
                wav = audio_dir() / f"{key}.wav"
                if not wav.exists():
                    await asyncio.to_thread(_write_wav, wav, samples, sr)
                if filler:
                    await self._avatar_filler(key, len(samples) / sr)
                if self._cur_pipe:
                    pre = (await asyncio.to_thread(self.avatar_real.cached, key)).get("cached")
                    self._pipe("out", "run", "avatar · câu đã dựng sẵn" if pre else "avatar đang dựng hình (có câu đệm)")
                if await asyncio.to_thread(self.avatar_real.say, str(wav), key):
                    self._pipe("out", "done")
                    return
                self.log("Avatar người thật không phản hồi — phát tiếng thường.", "error")
            self._pipe("out", "run", "phát tiếng (avatar 2D trên overlay)")
            await asyncio.to_thread(self.audio.play, samples, sr, "speech")
            self._pipe("out", "done")
        finally:
            self.emit("speaking", {"on": False})

    async def _avatar_filler(self, key: str, seconds: float) -> None:
        """Câu trả lời chưa dựng sẵn và card dựng chậm -> nói trước 1 câu đệm (đã dựng sẵn) trong lúc chờ."""
        info = await asyncio.to_thread(self.avatar_real.cached, key)
        if info.get("cached"):
            return
        gen = float(info.get("gen_fps") or 0)
        wait = seconds * max(0.0, 1 - gen / 25) * 1.1 if gen else seconds
        if wait < 2.5:
            return
        s = self.settings.all()
        fillers = [f for f in s.get("avatar_fillers") or [] if f.strip()]
        if not fillers:
            return
        self._filler_i = (getattr(self, "_filler_i", -1) + 1) % len(fillers)
        text = fillers[self._filler_i]
        fkey = speech_key(text, s["voice"], s["rate"], s["volume"])
        if not (await asyncio.to_thread(self.avatar_real.cached, fkey)).get("cached"):
            return  # chưa dựng sẵn câu đệm (bấm "Dựng sẵn kịch bản")
        await asyncio.to_thread(self.avatar_real.say_nowait, str(audio_dir() / f"{fkey}.wav"), fkey)

    def script_lines(self) -> list[str]:
        """Mọi câu kịch bản live tự động có thể đọc (để dựng sẵn cho avatar người thật)."""
        s = self.settings.all()
        out: list[str] = []
        prods = self._products()
        general = [ln.strip() for ln in s.get("general_lines") or [] if ln.strip()]
        for p in prods:
            lines = [ln.strip() for ln in (p.get("script") or "").splitlines() if ln.strip()]
            if not lines:
                lines = [f"Sản phẩm shop đang giới thiệu là {p['name']}"
                         + (f", giá chỉ {p['price']}" if p.get("price") else "")
                         + (f". {p['desc']}" if p.get("desc") else "") + ". Bạn nào quan tâm bình luận ngay cho shop nha."]
            out += [self._fill(ln, p) for ln in lines] + [self._fill(g, p) for g in general]
        if not prods:
            out += [self._fill(g, None) for g in general]
        out += [f.strip() for f in s.get("avatar_fillers") or [] if f.strip()]  # câu đệm cũng dựng sẵn
        seen, uniq = set(), []
        for ln in out:
            if ln and ln not in seen:
                seen.add(ln)
                uniq.append(ln)
        return uniq

    def prerender_script(self) -> dict:
        """Đọc sẵn (TTS) mọi câu kịch bản và gửi cho avatar dựng trước khi rảnh -> lúc live phát ngay."""
        if not self.avatar_real.running:
            return {"ok": False, "error": "Avatar người thật chưa chạy."}
        lines = self.script_lines()
        if not lines:
            return {"ok": False, "error": "Chưa có câu kịch bản nào (thêm sản phẩm hoặc câu nói xen kẽ trước)."}

        async def _run():
            s = self.settings.all()
            items = []
            failed = 0
            for text in lines:
                key = speech_key(text, s["voice"], s["rate"], s["volume"])
                wav = audio_dir() / f"{key}.wav"
                if not wav.exists():
                    try:
                        mp3 = await synthesize(text, s["voice"], s["rate"], s["volume"])
                    except Exception:  # noqa: BLE001 - bỏ câu lỗi, làm tiếp câu khác
                        failed += 1
                        continue
                    if not mp3:
                        continue
                    samples, sr = decode(mp3)
                    await asyncio.to_thread(_write_wav, wav, samples, sr)
                    await asyncio.sleep(0.3)  # đừng gọi dồn dịch vụ giọng đọc
                items.append({"audio": str(wav), "key": key})
            if failed:
                self.log(f"{failed} câu chưa đọc được (lỗi giọng đọc offline) — bấm Dựng sẵn lần nữa sau.", "error")
            r = await asyncio.to_thread(self.avatar_real.prerender, items)
            self.log(f"Đã gửi {len(items)} câu kịch bản cho avatar dựng sẵn (hàng chờ {r.get('queue')}).", "success")

        self.call(_run())
        if self.settings.get("auto_ai_rewrite"):
            if True:
                self.log("Lưu ý: đang bật 'AI diễn đạt lại' nên câu đọc mỗi lần khác nhau — không dùng được bản dựng sẵn.",
                         "error")
        return {"ok": True, "count": len(lines)}

    # ---------- hiệu ứng âm thanh ----------
    def play_sfx(self, sfx_id: str, force: bool = False) -> None:
        """Fire-and-forget: plays on its own channel, on top of speech."""
        s = self.settings.all()
        if not sfx_id or (not force and not s["sfx_enabled"]):
            return
        path = sfx_path(sfx_id)
        if path is None:
            self.log(f"Không tìm thấy âm thanh: {sfx_id}", "warn")
            return
        gain = max(0, min(200, int(s.get("sfx_volume", 70)))) / 100

        def run():
            try:
                samples, sr = decode(path)
                self.audio.play(samples, sr, "sfx", gain)
            except Exception as exc:  # noqa: BLE001
                self.log(f"Lỗi phát hiệu ứng: {exc}", "error")

        threading.Thread(target=run, name="sfx", daemon=True).start()

    # ---------- live tự động ----------
    @staticmethod
    def _duo(s: dict) -> bool:
        return bool(s.get("program_duo") and s.get("voice2"))

    def _greeter(self, s: dict) -> str:
        return "B" if self._duo(s) and s.get("duo_greets") else ""

    def _avatar_rotate(self, s: dict) -> None:
        """Xoay vòng video avatar (đổi trang phục/góc quay) theo thời gian hoặc theo sản phẩm đang ghim."""
        mode = s.get("avatar_rotate") or "off"
        meta, cur = s.get("avatar_meta") or {}, s.get("avatar_real_unet") or ""
        vip = {u for u in ((m or {}).get("unet") for m in meta.values()) if u}
        # chỉ xoay giữa các video dùng CÙNG mô hình đang nạp (avatar độc quyền có mô hình riêng, đổi phải khởi động lại)
        vids = [v for v in s.get("avatar_videos") or [] if v
                and ((meta.get(v) or {}).get("unet") == cur if cur in vip else not (meta.get(v) or {}).get("unet"))]
        if mode == "off" or len(vids) < 2 or not self.avatar_real.running:
            return
        now = time.monotonic()
        if not hasattr(self, "_rot"):
            self._rot = {"at": now, "i": 0, "pin": self.pin_index}
        r = self._rot
        due = False
        if mode == "time" and now - r["at"] >= max(1.0, float(s.get("avatar_rotate_min") or 20)) * 60:
            due = True
        if mode == "product" and r["pin"] != self.pin_index:
            r["pin"] = self.pin_index
            due = True
        if not due:
            return
        r["at"] = now
        r["i"] = (self.pin_index if mode == "product" else r["i"] + 1) % len(vids)
        res = self.avatar_real.switch(vids[r["i"]])
        if res.get("error"):
            self.log(f"Đổi video avatar: {res['error']}", "warn")
        else:
            self.log(f"Đổi video avatar → {os.path.basename(vids[r['i']])}")

    def _timed_jobs(self, s: dict) -> list[Job]:
        """Việc theo nhịp giữa các đoạn: đọc giờ, cảm ơn người vào, người phụ xin deal."""
        import random
        now = time.monotonic()
        t = getattr(self, "_timers", None)
        if t is None:
            t = self._timers = {"time": now, "join": now, "deal": now}
        n_time, n_join, n_deal = (float(s.get(k) or 0) for k in ("time_announce_min", "join_thanks_min", "duo_deal_min"))
        if n_time > 0 and now - t["time"] >= n_time * 60:
            t["time"] = now
            lt = time.localtime()
            h, m = lt.tm_hour, lt.tm_min
            buoi = "sáng" if h < 11 else "trưa" if h < 13 else "chiều" if h < 18 else "tối" if h < 23 else "khuya"
            hh = h if h <= 12 else h - 12
            clock = f"{hh} giờ" + (f" {m} phút" if m else "") + f" {buoi}"
            text = random.choice([
                f"Bây giờ là {clock}, cảm ơn cả nhà vẫn đang xem live cùng shop nha.",
                f"Đã {clock} rồi, bạn nào mới vào thì thả tim và bấm theo dõi shop nha.",
                f"Live đang chạy lúc {clock}, cả nhà cần tư vấn gì cứ bình luận cho shop nha.",
            ])
            return [Job("promo", reply=text)]
        joined = getattr(self, "_joined", [])
        if n_join > 0 and joined and now - t["join"] >= n_join * 60:
            t["join"] = now
            who = " và ".join(joined[-2:])
            self._joined = []
            text = random.choice([
                f"Cảm ơn {who} vừa vào live nha, thả tim ủng hộ shop nhé!",
                f"Chào mừng {who} đã ghé live, xem sản phẩm trong giỏ hàng nha!",
            ])
            return [Job("join", reply=text, who=self._greeter(s))]
        if n_deal > 0 and self._duo(s) and now - t["deal"] >= n_deal * 60:
            t["deal"] = now
            from .policy import clean_text
            p = self._pinned() or {}
            name = p.get("name") or "sản phẩm này"
            call = (s.get("duo_call_host") or "").strip()
            hey = f"{call.capitalize()} ơi, " if call else ""
            ask = random.choice([
                f"{hey}nhiều bạn đang hỏi {name} có ưu đãi gì không, xin thêm deal cho mọi người đi!",
                f"{hey}cả nhà chờ deal của {name} nãy giờ đó, có gì tốt cho mọi người không?",
            ])
            offers = [x.strip() for x in (p.get("offers") or "").splitlines() if x.strip()]
            if offers:
                ans = "Có luôn nha cả nhà: " + random.choice(offers)
            else:
                ans = ("Giá trong giỏ hàng đã là giá tốt cho buổi live rồi, cả nhà bấm giỏ hàng"
                       + (" và lấy mã giảm giá bên dưới" if s.get("duo_real_coupon") else "") + " để chốt liền nha.")
            return [Job("promo", reply=clean_text(s, ask) or ask, who="B"), Job("promo", reply=clean_text(s, ans) or ans)]
        return []

    def _product_video(self, s: dict) -> None:
        """Tới lượt thì chiếu video sản phẩm đang ghim trên overlay (mỗi lần 10 giây, mỗi lần một đoạn khác)."""
        p = self._pinned()
        if not (p and p.get("video") and s.get("product_video_enabled") and self.overlay.running):
            return
        st = getattr(self, "_vid", None)
        if not st or st["pin"] != self._pin_started:
            st = self._vid = {"pin": self._pin_started, "n": 0}
        times = max(1, int(p.get("video_times") or 1))
        va = p.get("video_after_min")
        after = max(0.0, float(1 if va in (None, "") else va)) * 60
        if st["n"] >= times:
            return
        gap = max(60.0, (self._pin_seconds(p) - after) / times)
        if time.monotonic() - self._pin_started < after + st["n"] * gap:
            return
        url = self.overlay.media_url(p["video"])
        if not url:
            self.log(f"Không mở được video sản phẩm: {p['video']}", "error")
            st["n"] = times
            return
        offs = getattr(self, "_vid_offset", {})
        start = offs.get(p["name"], 0)
        offs[p["name"]] = start + 10
        self._vid_offset = offs
        st["n"] += 1
        self.emit("pvideo", {"url": url, "start": start, "dur": 10, "name": p["name"]})
        self.log(f"Chiếu video sản phẩm {p['name']} (lần {st['n']}/{times}).")

    def _qa_product(self, text: str) -> dict | None:
        from .qa import product_by_code
        return product_by_code(text, self._products()) or self._pinned()

    def _qa_answer(self, s: dict, text: str, name: str) -> str | None:
        from .policy import clean_text
        from .qa import best_match
        p = self._qa_product(text)
        sc, it = best_match(text, (p or {}).get("qa") or [])
        if sc < float(s.get("qa_direct_min") or 0.6):
            sc2, it2 = best_match(text, s.get("qa_general") or [])
            sc, it = (sc2, it2) if sc2 > sc else (sc, it)
        if not it or sc < float(s.get("qa_direct_min") or 0.6):
            return None
        ans = it["a"].replace("{ten}", name).replace("{name}", name)
        return clean_text(s, ans)

    def _qa_refs(self, s: dict, text: str) -> str:
        """Tài liệu đưa kèm cho AI khi trả lời: sản phẩm khách nhắc mã + hỏi–đáp gần giống nhất."""
        from .qa import product_by_code, top_matches
        out = []
        coded = product_by_code(text, self._products())
        if coded:
            out.append(f"Khách đang hỏi về sản phẩm: {coded['name']}"
                       + (f" (giá {coded['price']})" if coded.get("price") else "") + ".")
        p = coded or self._pinned()
        refs = top_matches(text, (p or {}).get("qa") or [], 5) + top_matches(text, s.get("qa_general") or [], 4)
        if refs:
            out.append("Hỏi–đáp có sẵn của shop (ưu tiên dùng đúng ý này):\n"
                       + "\n".join(f"- Hỏi: {r['q']} | Đáp: {r['a']}" for r in refs))
        return "\n".join(out)

    # ---------- flash sale ----------
    def flash_start(self, index: int, price: str, minutes: float, announce: bool = True) -> dict:
        """Blocking (UI): bắt đầu flash sale cho sản phẩm thứ index."""
        products = self._products()
        if not (0 <= index < len(products)):
            return {"ok": False, "error": "Chọn sản phẩm."}
        price = (price or "").strip()
        if not price:
            return {"ok": False, "error": "Nhập giá flash sale."}
        minutes = max(0.5, min(180.0, float(minutes or 5)))
        p = products[index]
        if sold_out(p):
            return {"ok": False, "error": f"{p['name']} đã hết hàng."}

        def _go():
            if self.flash:
                self._flash_end("replaced", say=False)
            self.flash = {"name": p["name"], "price": price, "old": p.get("price", ""), "minutes": minutes,
                          "until": time.time() + minutes * 60, "started": time.time(), "orders": 0,
                          "warned": minutes * 60 <= 90}
            ai_mod.FLASH.clear()
            ai_mod.FLASH.update({k: self.flash[k] for k in ("name", "price", "old", "until")})
            self.move_pin(0, index)  # ghim món sale (emit pinned kèm flash)
            self.log(f"⚡ Flash sale: {p['name']} giá {price} trong {minutes:g} phút.", "success")
            if announce:
                old = f", giá gốc {p['price']}" if p.get("price") else ""
                m = f"{minutes:g}".replace(".", ",")
                self._flash_say(f"Flash sale bắt đầu rồi cả nhà ơi! {p['name']} giảm còn {price}{old}, "
                                f"chỉ trong {m} phút thôi, bình luận chốt ngay nha!")
            self.flash["announce"] = announce
        self.loop.call_soon_threadsafe(_go)
        return {"ok": True}

    def flash_stop(self) -> None:
        self.loop.call_soon_threadsafe(lambda: self._flash_end("stopped"))

    def flash_state(self) -> dict | None:
        f = self.flash
        return {k: f[k] for k in ("name", "price", "old", "until", "orders", "minutes")} if f else None

    def _flash_say(self, text: str) -> None:
        asyncio.ensure_future(self._enqueue(Job("promo", reply=text), force=True), loop=self.loop)

    def _flash_tick(self) -> None:
        f = self.flash
        if not f:
            return
        left = f["until"] - time.time()
        if left <= 0:
            self._flash_end("timeout")
        elif left <= 60 and not f["warned"]:
            f["warned"] = True
            if f.get("announce", True):
                self._flash_say(f"Chỉ còn 1 phút flash sale {f['name']} giá {f['price']} thôi nha, "
                                "ai chưa chốt thì nhanh tay bình luận liền!")

    def _flash_end(self, why: str, say: bool = True) -> None:
        f, self.flash = self.flash, None
        ai_mod.FLASH.clear()
        if not f:
            return
        self.session.setdefault("flashes", []).append({
            "name": f["name"], "price": f["price"], "old": f["old"], "orders": f["orders"],
            "start": time.strftime("%H:%M", time.localtime(f["started"])),
            "minutes": round((time.time() - f["started"]) / 60, 1), "why": why})
        reason = {"timeout": "hết giờ", "sold_out": "hết hàng", "stopped": "dừng tay", "replaced": "đổi món"}.get(why, why)
        self.log(f"⚡ Flash sale {f['name']} kết thúc ({reason}): chốt được {f['orders']} sản phẩm.", "success")
        if say and f.get("announce", True):
            self._flash_say(f"Flash sale {f['name']} đã hết hàng rồi, cảm ơn cả nhà đã ủng hộ nha!" if why == "sold_out"
                            else f"Flash sale {f['name']} đã kết thúc, cảm ơn cả nhà đã ủng hộ nha!")
        self._emit_pin()

    # ---------- minigame quay số ----------
    def giveaway_start(self, prize: str, keyword: str, minutes: float, winners: int = 1,
                       announce: bool = True, skip_bom: bool = True) -> dict:
        """Blocking (UI): mở minigame, khách bình luận từ khóa để tham gia, hết giờ tự quay."""
        prize = " ".join((prize or "").split())[:120]
        if not prize:
            return {"ok": False, "error": "Nhập phần quà."}
        keyword = " ".join((keyword or "").split())[:40]
        minutes = max(0.5, min(60.0, float(minutes or 3)))
        winners = max(1, min(20, int(winners or 1)))

        def _go():
            if self.gift:
                self._gift_end("replaced", say=False)
            self.gift = {"prize": prize, "keyword": keyword, "kw": _fold(keyword).strip(), "winners": winners,
                         "minutes": minutes, "started": time.time(), "until": time.time() + minutes * 60,
                         "entrants": {}, "announce": announce, "skip_bom": skip_bom, "skipped": 0,
                         "warned": minutes * 60 <= 45}
            ai_mod.GIVEAWAY.clear()
            ai_mod.GIVEAWAY.update({"prize": prize, "keyword": keyword, "winners": winners,
                                    "until": self.gift["until"]})
            self.log(f"🎁 Minigame: {prize} ({winners} người trúng), "
                     f"{'bình luận “' + keyword + '”' if keyword else 'bình luận bất kỳ'} để tham gia, quay sau {minutes:g} phút.",
                     "success")
            self._gift_emit("open")
            if announce:
                how = f"bình luận {keyword}" if keyword else "bình luận bất kỳ"
                m = f"{minutes:g}".replace(".", ",")
                n = f"{winners} bạn may mắn" if winners > 1 else "một bạn may mắn"
                self._flash_say(f"Minigame bắt đầu rồi cả nhà ơi! {how.capitalize()} để tham gia quay số, "
                                f"{n} sẽ nhận {prize}. {m} phút nữa shop quay nha!")
        self.loop.call_soon_threadsafe(_go)
        return {"ok": True}

    def giveaway_draw(self) -> None:
        self.loop.call_soon_threadsafe(self._gift_draw)

    def giveaway_cancel(self) -> None:
        self.loop.call_soon_threadsafe(lambda: self._gift_end("cancelled"))

    def giveaway_state(self) -> dict | None:
        g = self.gift
        if g:
            return {"phase": "open", "prize": g["prize"], "keyword": g["keyword"], "winners": g["winners"],
                    "until": g["until"], "count": len(g["entrants"])}
        return dict(self.gift_last) if self.gift_last else None

    def _gift_emit(self, phase: str, **extra) -> None:
        g = self.gift or {}
        self.emit("giveaway", {"phase": phase, "prize": g.get("prize", extra.pop("prize", "")),
                               "keyword": g.get("keyword", ""), "winners": g.get("winners", 0),
                               "until": g.get("until", 0), "count": len(g.get("entrants") or {}),
                               "at": time.time(), **extra})

    def _gift_join(self, name: str, platform: str, folded: str, buyer: dict) -> bool:
        """Ghi nhận người tham gia. True = bình luận chỉ là từ khóa (bỏ qua AI)."""
        g = self.gift
        if time.time() >= g["until"]:
            return False
        kw = g["kw"]
        if kw and not re.search(r"(^|\W)" + re.escape(kw) + r"($|\W)", folded):
            return False
        k = customers.key(name)
        if k and k not in g["entrants"] and _fold(name).strip() not in GENERIC_JOIN:
            if g["skip_bom"] and buyer.get("tag") == "bom":
                g["skipped"] += 1
            else:
                g["entrants"][k] = {"name": " ".join(name.split()), "platform": platform}
                n = len(g["entrants"])
                if n <= 3 or n % 5 == 0 or time.time() - g.get("emitted", 0) > 2:
                    g["emitted"] = time.time()
                    self._gift_emit("open")
        return bool(kw) and len(folded.strip()) <= len(kw) + 4

    def _gift_tick(self) -> None:
        g = self.gift
        if not g:
            return
        left = g["until"] - time.time()
        if left <= 0:
            self._gift_draw()
        elif left <= 30 and not g["warned"]:
            g["warned"] = True
            if g["announce"]:
                how = f"bình luận {g['keyword']}" if g["keyword"] else "bình luận"
                self._flash_say(f"Còn 30 giây nữa là quay số trúng {g['prize']} rồi, ai chưa {how} thì nhanh tay nha!")

    def _gift_draw(self) -> None:
        g = self.gift
        if not g:
            return
        import secrets
        rng = secrets.SystemRandom()  # ngẫu nhiên thật, không đoán trước được
        pool = list(g["entrants"].values())
        picked = rng.sample(pool, min(g["winners"], len(pool))) if pool else []
        names = [p["name"] for p in picked]
        reel = [p["name"] for p in rng.sample(pool, min(40, len(pool)))]
        self._gift_end("drawn", say=False, winners=picked)
        self.emit("giveaway", {"phase": "draw", "prize": g["prize"], "winners": names, "reel": reel,
                               "count": len(pool), "at": time.time()})
        if not names:
            self.log(f"🎁 Minigame {g['prize']}: không có ai tham gia.", "warn")
            if g["announce"]:
                self._flash_say(f"Minigame {g['prize']} chưa có bạn nào tham gia, lần sau cả nhà nhớ bình luận nha!")
            return
        self.log(f"🏆 Trúng {g['prize']}: {', '.join(names)} (trong {len(pool)} người tham gia).", "success")
        if g["announce"]:
            text = (f"Chúc mừng {', '.join(names)} đã trúng {g['prize']}! "
                    "Shop sẽ nhắn tin để gửi quà nha, cảm ơn cả nhà đã tham gia!")
            self.loop.call_later(4.5, lambda: self._flash_say(text))  # đợi màn hình quay tên xong mới đọc

    def _gift_end(self, why: str, say: bool = True, winners: list | None = None) -> None:
        g, self.gift = self.gift, None
        ai_mod.GIVEAWAY.clear()
        if not g:
            return
        rec = {"prize": g["prize"], "keyword": g["keyword"], "count": len(g["entrants"]),
               "winners": [w["name"] for w in winners or []],
               "winner_platforms": [w["platform"] for w in winners or []],
               "start": time.strftime("%H:%M", time.localtime(g["started"])), "why": why, "skipped": g["skipped"]}
        self.session.setdefault("giveaways", []).append(rec)
        self.gift_last = {"phase": why, "prize": g["prize"], "winners": rec["winners"], "count": rec["count"],
                          "at": time.time()}
        if why != "drawn":
            self.emit("giveaway", {"phase": why, "prize": g["prize"], "at": time.time()})
            self.log(f"🎁 Đã hủy minigame {g['prize']}.", "info")
            if say and g["announce"] and why == "cancelled":
                self._flash_say(f"Minigame {g['prize']} tạm dừng nha cả nhà, shop sẽ tổ chức lại sau!")

    # ---------- mồi tương tác ----------
    def is_live(self) -> bool:
        return self.auto_on or any(v == "connected" for v in self.source_state.values())

    def _engage_line(self, s: dict) -> str:
        import random
        lines = [ln.strip() for ln in s.get("engage_lines") or [] if ln.strip()]
        p = self._pinned()
        if not p:  # chưa có sản phẩm ghim: bỏ các câu cần tên sản phẩm
            lines = [ln for ln in lines if "{product}" not in ln and "{name}" not in ln and "{price}" not in ln] or lines
        if not lines:
            return ""
        e = self._eng
        if len(lines) > 1:  # không lặp lại câu vừa nói
            choices = [i for i in range(len(lines)) if i != e["i"]]
            e["i"] = random.choice(choices)
        else:
            e["i"] = 0
        return " ".join(self._fill(lines[e["i"]], p).split())

    def _engage_tick(self) -> None:
        s = self.settings.all()
        live = self.is_live()
        e = self._eng
        now = time.monotonic()
        if not live:
            e["live_since"] = 0.0
            return
        if not e["live_since"]:
            e["live_since"] = now
            e["sp"] = {}
        # bình luận của shop theo lịch
        if s.get("shop_posts_on") and self.web.browser_open:
            for i, p in enumerate(s.get("shop_posts") or []):
                text = " ".join((p.get("text") or "").split())
                every = max(1.0, float(p.get("every") or 10))
                if not (p.get("on") and text):
                    continue
                key = f"{i}:{text}"
                if now - e["sp"].get(key, e["live_since"]) >= every * 60:
                    if self._shop_post(text, "shop"):
                        e["sp"][key] = now
                    break  # mỗi giây tối đa một bình luận
        # live vắng: hỏi khách một câu
        if not s.get("engage_on"):
            return
        quiet = max(20.0, float(s.get("engage_quiet_sec") or 90))
        gap = max(0.5, float(s.get("engage_gap_min") or 3)) * 60
        since = max(self._last_comment, e["live_since"], e["last"])
        if now - since < quiet or now - e["last"] < gap:
            return
        if self.queue is None or self.queue.qsize() > 0 or self.gift:
            return
        self.engage_now(_from_loop=True)

    def engage_now(self, _from_loop: bool = False) -> dict:
        """Mồi ngay một câu (UI bấm tay hoặc vòng tự động khi live vắng)."""
        s = self.settings.all()
        text = self._engage_line(s)
        if not text:
            return {"ok": False, "error": "Chưa có câu mồi nào. Thêm câu ở mục Mồi tương tác."}
        self._eng["last"] = time.monotonic()
        how = "voice+post" if s.get("engage_post") and self._can_post() else "voice"
        self.engage_log.append({"at": time.time(), "t": time.strftime("%H:%M:%S"), "text": text, "how": how,
                                "replies": 0, "who": [], "ok": True})
        self.session.setdefault("engage", []).append({"t": time.strftime("%H:%M"), "text": text})
        job = Job("promo", reply=text)
        if _from_loop:
            asyncio.ensure_future(self._enqueue(job, force=True), loop=self.loop)
        else:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._enqueue(job, force=True)))
        if how == "voice+post":
            self._shop_post(text, "engage", log_entry=False)
        self.log(f"📣 Mồi tương tác: {text}")
        self.emit("engage", self.engage_state())
        return {"ok": True, "text": text}

    def _shop_post(self, text: str, how: str, log_entry: bool = True, manual: bool = False) -> bool:
        """Nick shop gõ một bình luận vào khung chat trang live. False = chưa tới lượt (giãn cách chống spam)."""
        s = self.settings.all()
        now = time.monotonic()
        gap = 3.0 if manual else float(s.get("post_reply_gap_sec") or 10)
        if now - getattr(self, "_last_post", -1e9) < gap:
            return False
        self._last_post = now
        entry = {"at": time.time(), "t": time.strftime("%H:%M:%S"), "text": text, "how": "shop",
                 "replies": 0, "who": [], "ok": None}
        if log_entry:
            self.engage_log.append(entry)

        targets = self._channel_targets()

        async def run():
            if targets:  # đăng song song trên cửa sổ nick shop của từng sàn đã bật
                results = await asyncio.gather(*(self._post_one(p, text) for p in targets))
                entry["chan"] = {p: ("ok" if r.get("ok") else (r.get("error") or "lỗi")) for p, r in zip(targets, results)}
            else:
                try:
                    results = [await self.web.post_text(text)]
                except Exception as exc:  # noqa: BLE001
                    results = [{"ok": False, "error": str(exc)}]
            good = [r for r in results if r.get("ok")]
            bad = [r for r in results if not r.get("ok")]
            entry["ok"] = bool(good)
            self.stats["posted"] = self.stats.get("posted", 0) + len(good)
            if bad:
                entry["error"] = "; ".join(dict.fromkeys(r.get("error") or "lỗi" for r in bad))
                self.log(f"Bình luận của shop: {entry['error']}", "warn")
                for r in bad:
                    if r.get("captcha"):
                        self._captcha_alert(r.get("host") or "trang live", r.get("tab", ""))
            self.emit("engage", self.engage_state())
        if self._in_loop():
            asyncio.ensure_future(run(), loop=self.loop)
        else:  # gọi từ luồng giao diện
            asyncio.run_coroutine_threadsafe(run(), self.loop)
        return True

    def _in_loop(self) -> bool:
        try:
            return asyncio.get_running_loop() is self.loop
        except RuntimeError:
            return False

    def _can_post(self) -> bool:
        targets = self._channel_targets()
        return any(self._web_for(p) for p in targets) if targets else self.web.browser_open

    def shop_post_now(self, text: str) -> dict:
        text = " ".join((text or "").split())[:300]
        if not text:
            return {"ok": False, "error": "Nhập nội dung bình luận."}
        if self._channel_targets() and not self._can_post():
            return {"ok": False, "error": "Chưa mở cửa sổ live của kênh nào đã bật. Bấm 🌐 Mở trang live ở mục Tài khoản shop."}
        if not self._channel_targets() and not self.web.browser_open:
            return {"ok": False, "error": "Trình duyệt của app chưa mở. Mở trang live bằng nick shop ở Điều khiển live."}
        if not (self.settings.get("reply_selectors") or {}):
            return {"ok": False, "error": "Chưa dạy ô bình luận. Vào Hỏi đáp › Gõ trả lời lên trang live để dạy."}
        if not self._shop_post(text, "shop", manual=True):
            return {"ok": False, "error": "Vừa gõ xong, đợi vài giây rồi gửi tiếp (tránh bị sàn coi là spam)."}
        return {"ok": True}

    def engage_state(self) -> dict:
        s = self.settings.all()
        return {"live": self.is_live(), "browser": bool(self._can_post()), "channels": self.channel_state(),
                "box": bool(s.get("reply_selectors")),
                "quiet": int(time.monotonic() - self._last_comment),
                "log": [{k: v for k, v in x.items() if k != "who"} for x in reversed(self.engage_log)]}

    def engage_ai_lines(self) -> list[str]:
        """Blocking (UI): AI viết thêm câu mồi cho sản phẩm đang ghim."""
        return self.call(self.ai.engage_lines(self.settings.all(), self._pinned() or {})).result(timeout=120)

    def _take_stock(self, name: str, qty: int, who: str = "") -> None:
        """Trừ kho sản phẩm vừa được chốt; hết hàng thì báo và (nếu đang tự chuyển ghim) chuyển sang món còn hàng."""
        products = self.settings.get("products") or []
        for p in products:
            if (p.get("name") or "").strip() == name.strip():
                left = stock_of(p)
                if left is None:
                    return
                if qty > left:
                    self.log(f"⚠ {who or 'Khách'} chốt {qty} {name} nhưng kho chỉ còn {left}. Nhớ báo khách!", "warn")
                new = max(0, left - qty)
                p["stock"] = new
                break
        else:
            return
        self.settings.update({"products": products})
        self.emit("stock", {"name": name, "stock": new})
        low = int(self.settings.get("stock_low") or 3)
        if new == 0:
            self.log(f"📦 {name}: ĐÃ HẾT HÀNG. AI sẽ báo khách hết hàng và không mời mua món này nữa.", "warn")
            if self.flash and self.flash["name"] == name:
                self._flash_end("sold_out")
            p = self._pinned()
            if self.auto_on and p and p.get("name") == name:
                nxt = self._next_in_stock()
                if nxt is not None:
                    self.move_pin(0, nxt)
        elif new <= low < new + qty:
            self.log(f"📦 {name}: chỉ còn {new} sản phẩm.", "warn")
        self._emit_pin()

    def _next_in_stock(self) -> int | None:
        """Vị trí sản phẩm còn hàng kế tiếp sau món đang ghim (None = không còn món nào khác)."""
        products = self._products()
        for k in range(1, len(products)):
            i = (self.pin_index + k) % len(products)
            if not sold_out(products[i]):
                return i
        return None

    def _products(self) -> list[dict]:
        return [p for p in self.settings.get("products") or [] if (p.get("name") or "").strip()]

    def _pinned(self) -> dict | None:
        products = self._products()
        if not products:
            return None
        self.pin_index %= len(products)
        return products[self.pin_index]

    def _pinned_label(self) -> str | None:
        p = self._pinned() if self.auto_on else None
        if not p:
            return None
        left = stock_of(p)
        note = " (ĐÃ HẾT HÀNG)" if left == 0 else (f" (chỉ còn {left})" if left is not None
                                                   and left <= int(self.settings.get("stock_low") or 3) else "")
        fl = ai_mod.flash_for(p["name"])
        if fl:
            return p["name"] + f" (ĐANG FLASH SALE giá {fl['price']}, còn khoảng {max(1, round((fl['until'] - time.time()) / 60))} phút)" + note
        return p["name"] + (f" (giá {p['price']})" if p.get("price") else "") + note

    def _pin_seconds(self, p: dict) -> int:
        minutes = p.get("pin_minutes") or self.settings.get("default_pin_minutes") or 5
        return max(30, int(float(minutes) * 60))

    def _emit_pin(self) -> None:
        p = self._pinned()
        if not p:
            self.emit("pinned", {"name": None})
            return
        if self.auto_on and p["name"] != self._last_pin_name:  # mỗi lần đổi sản phẩm đang ghim khi live = 1 lượt
            self._last_pin_name = p["name"]
            self.stats["pins"] += 1
            self.emit("stats", self.stats)
        remaining = self._pin_seconds(p) - (time.monotonic() - self._pin_started)
        self.emit("pinned", {
            "index": self.pin_index, "total": len(self._products()), "name": p["name"],
            "price": p.get("price", ""), "image": image_url(p.get("image", "")), "remaining": max(0, int(remaining)),
            "rotation": bool(self.settings.get("rotation_enabled")),
            "stock": stock_of(p), "stock_low": int(self.settings.get("stock_low") or 3),
            "flash": ({k: self.flash[k] for k in ("price", "old", "until")}
                      if self.flash and self.flash["name"] == p["name"] else None),
        })

    @staticmethod
    def _fill(line: str, p: dict | None) -> str:
        p = p or {}
        fl = ai_mod.flash_for(p.get("name", ""))
        return (line.replace("{name}", p.get("name", "")).replace("{product}", p.get("name", ""))
                .replace("{price}", fl["price"] if fl else p.get("price", "")).replace("{stock}", str(stock_of(p) if stock_of(p) is not None else "")))

    def _next_script_line(self, s: dict) -> str | None:
        p = self._pinned()
        general = [ln.strip() for ln in s.get("general_lines") or [] if ln.strip()]
        every = int(s.get("general_every") or 0)
        self._line_counter += 1
        if sold_out(p):  # hết hàng: không đọc kịch bản mời mua món này nữa
            if not general:
                return None
            line = general[self._general_idx % len(general)]
            self._general_idx += 1
            return self._fill(line, None)
        use_general = general and (p is None or (every > 0 and self._line_counter % (every + 1) == 0))
        if use_general:
            line = general[self._general_idx % len(general)]
            self._general_idx += 1
            return self._fill(line, p)
        if p is None:
            return None
        lines = [ln.strip() for ln in (p.get("script") or "").splitlines() if ln.strip()]
        if not lines:
            lines = [f"Sản phẩm shop đang giới thiệu là {p['name']}"
                     + (f", giá chỉ {p['price']}" if p.get("price") else "")
                     + (f". {p['desc']}" if p.get("desc") else "") + ". Bạn nào quan tâm bình luận ngay cho shop nha."]
        i = self._product_line_idx.get(p["name"], 0)
        self._product_line_idx[p["name"]] = i + 1
        return self._fill(lines[i % len(lines)], p)

    async def _auto_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.program.tick()  # cả lúc chưa live: chuẩn bị trước các đoạn kịch bản
            except Exception as exc:  # noqa: BLE001
                self.log(f"Lỗi kịch bản tự làm mới: {exc}", "error")
            self._flash_tick()
            self._gift_tick()
            try:
                self._engage_tick()
            except Exception as exc:  # noqa: BLE001 - mồi tương tác không được làm dừng vòng live
                self.log(f"Mồi tương tác: {exc}", "warn")
            if not self.auto_on:
                continue
            s = self.settings.all()
            p = self._pinned()
            if p and s["rotation_enabled"] and len(self._products()) > 1 and not self.flash:
                if time.monotonic() - self._pin_started >= self._pin_seconds(p):
                    nxt = self._next_in_stock()
                    self.pin_index = nxt if nxt is not None else (self.pin_index + 1) % len(self._products())
                    self._pin_started = time.monotonic()
                    new = self._pinned()
                    self._product_line_idx.pop(new["name"], None)
                    self._emit_pin()
                    self.log(f"Chuyển ghim sang: {new['name']}")
                    self._platform_pin(new)
            self._product_video(s)
            self._avatar_rotate(s)
            if self.paused or self._busy or self.queue.qsize() > 0:
                continue
            program = s.get("program_enabled")
            if not (program and self.program.in_segment()) and \
                    time.monotonic() - self._last_speech_end >= max(1, float(s["auto_gap_sec"])) / 2:
                extra = self._timed_jobs(s)
                if extra:
                    for jb in extra:
                        await self._enqueue(jb, force=True)
                    continue
            # trong 1 đoạn kịch bản: nói liền mạch (nghỉ 0.3 giây giữa các câu); hết đoạn mới nghỉ theo cài đặt
            gap = 0.3 if program and self.program.in_segment() else max(1, float(s["auto_gap_sec"]))
            if time.monotonic() - self._last_speech_end < gap:
                continue
            if program:
                line = self.program.next_line()
                if line:  # đã dựng sẵn: đọc nguyên văn
                    await self._enqueue(Job("script", text=line["text"], reply=line["text"], who=line.get("who", "")),
                                        force=True)
                    continue
                if self.program.task is not None and not self.program.task.done():
                    continue  # đang chuẩn bị đoạn đầu -> avatar ở trạng thái nghỉ, chờ
                # chưa có đoạn nào (AI lỗi / chưa có khóa AI): đọc kịch bản thường để live không im lặng
            line = self._next_script_line(s)
            if not line:
                continue
            rewrite = s["auto_ai_rewrite"] and s["ai_enabled"]
            await self._enqueue(Job("script", text=line, reply=None if rewrite else line), force=True)


def _write_wav(path, samples, sr) -> None:
    import soundfile as sf
    tmp = path.with_suffix(".tmp.wav")
    sf.write(str(tmp), samples, sr)
    tmp.replace(path)
