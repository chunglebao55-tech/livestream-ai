"""LiveMate - desktop entry point."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import webview

from app import __version__, audio, license, updater
from app.ai import describe_error
from app.overlay import IMAGE_TYPES, images_dir
from app.config import Settings
from app.engine import Engine
from app.tts import VOICES
from app import voice_local
from app import vcam


def resource_path(rel: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base / rel)


class Api:
    """Methods callable from JavaScript as window.pywebview.api.<name>()."""

    def __init__(self, settings: Settings, engine: Engine, window_ref: dict) -> None:
        self._settings = settings
        self._engine = engine
        self._window_ref = window_ref
        self._update_info: dict | None = None
        self._updating = False

    # ---------- cập nhật ----------
    def check_update(self):
        info = updater.check()
        if info.get("available"):
            self._update_info = info
        return {k: info.get(k) for k in ("available", "current", "latest", "notes", "error")}

    def start_update(self):
        if self._updating or not self._update_info:
            return {"ok": False, "error": "Không có bản cập nhật để cài."}
        self._updating = True
        info = self._update_info
        emit = self._engine.emit

        def work():
            try:
                path = updater.download(info, lambda d, t: emit("update_progress", {"done": d, "total": t}))
                emit("update_progress", {"stage": "install"})
                updater.run_installer(path)
            except Exception as exc:  # noqa: BLE001
                self._updating = False
                emit("update_error", {"message": str(exc)})
                return
            time.sleep(1.5)
            w = self._window_ref.get("w")
            if w is not None:
                w.destroy()

        threading.Thread(target=work, name="updater", daemon=True).start()
        return {"ok": True}

    def init(self):
        s = self._settings.all()
        return {"version": __version__, "settings": s, "voices": self.voices(), "foreign_voices": [{"id": "", "label": "Dùng giọng chính"}] + self.voices(), "stats": self._engine.stats,
                "sfx": audio.list_sfx(), "devices": audio.output_devices(), "cable": audio.find_cable(),
                "license": self.license_status()}

    # ---------- bản quyền ----------
    def license_status(self):
        cfg = updater.release_config()
        st = license.status(self._settings, int(cfg.get("trial_days", 3)))
        st["contact"] = cfg.get("contact", "")
        return st

    def activate(self, key: str):
        try:
            data = license.verify(key)
        except license.LicenseError as exc:
            return {"ok": False, "error": str(exc)}
        self._settings.update({"license_key": "".join(key.split())})
        return {"ok": True, "name": data.get("n", ""), "status": self.license_status()}

    def _locked(self) -> dict | None:
        if self.license_status()["state"] == "locked":
            return {"ok": False, "error": "App chưa được kích hoạt. Vào trang Giấy phép để nhập key."}
        return None

    def save_settings(self, values: dict):
        values = {k: v for k, v in (values or {}).items() if k not in ("license_key", "trial_started")}
        result = self._settings.update(values)
        self._engine.refresh_pin()
        self._engine.apply_overlay()
        self._engine.avatar_real.configure(result.get("output_main") or "", result.get("output_monitor") or "",
                                           int(result.get("volume") or 100))
        return result

    # ---------- avatar người thật ----------
    def avatar_real_status(self):
        st = self._engine.avatar_real.status()
        fps = float(st.get("gen_fps") or 0)
        if st.get("running") and fps > 0 and abs(fps - float(self._settings.get("avatar_gen_fps") or 0)) > 0.5:
            self._settings.update({"avatar_gen_fps": round(fps, 1)})  # nhớ tốc độ dựng thật để xếp hạng máy
        return st

    # ---------- bảng "trước khi live" ----------
    def policy_suggestions(self):
        from app.policy import SUGGESTED
        return [{"term": t, "better": b} for t, b in SUGGESTED]

    def policy_classify(self, rows: list):
        from app.policy import classify
        return [classify(str((r or {}).get("better") or "")) for r in rows or []]

    def readiness(self):
        """Từng việc cần xong trước khi live: trạng thái thật + nút sửa nhanh (action) hoặc trang cần mở (goto)."""
        e, s = self._engine, self._settings.all()
        items = []

        def add(key, label, state, detail, action=None, action_label="", goto=None, required=True):
            items.append({"id": key, "label": label, "state": state, "detail": detail, "action": action,
                          "action_label": action_label, "goto": goto, "required": required})

        def ago(h):
            sec = int(time.time() - (h or {}).get("at", time.time()))
            return "vừa xong" if sec < 60 else f"{sec // 60} phút trước" if sec < 3600 else f"{sec // 3600} giờ trước"

        prods = [p for p in s.get("products") or [] if (p.get("name") or "").strip()]
        add("products", "Sản phẩm để bán", "ok" if prods else "bad",
            f"{len(prods)} sản phẩm, đang ghim: {(e._pinned() or {}).get('name', '—')}" if prods
            else "Chưa có sản phẩm — thêm ít nhất 1 sản phẩm (tên, giá, mô tả).", goto="script#cardProducts",
            required=not s.get("live_no_cart"))

        names = _plat_sources(s)
        on = [names[k] for k, v in e.source_state.items() if v == "connected" and k in names]
        wait = [names[k] for k, v in e.source_state.items() if v == "connecting" and k in names]
        add("source", "Nguồn bình luận", "ok" if on else "run" if wait else "warn",
            f"Đang nhận bình luận từ {', '.join(on)}" if on else f"Đang kết nối {', '.join(wait)}..." if wait
            else "Chưa kết nối — live tự động vẫn chạy kịch bản nhưng chưa trả lời bình luận.", goto="sources",
            required=False)

        from app.ai import provider_ready
        prov = s.get("ai_provider") or "builtin"
        from app.ai import ENABLED_PROVIDERS, PROVIDERS
        if prov not in ENABLED_PROVIDERS:
            prov = "builtin"
        key_name = (PROVIDERS.get(prov) or {}).get("key") or None
        any_tier = any((t or {}).get("on") and provider_ready(s, (t or {}).get("p")) for t in s.get("ai_tiers") or []
                       if (t or {}).get("p") in ENABLED_PROVIDERS)
        h = e.ai_health
        if not s.get("ai_enabled"):
            add("ai", "AI trả lời bình luận", "off", "Đang tắt — chỉ trả lời nhanh theo từ khóa.", goto="ai#cardAI",
                required=False)
        elif s.get("ai_fallback") and not any_tier:
            add("ai", "AI trả lời bình luận", "bad", "Chưa có nguồn AI nào chạy được — nhập khóa ở Nguồn AI → Khóa API.",
                goto="ai#cardTiers")
        elif key_name and not s.get(key_name) and not s.get("ai_fallback"):
            add("ai", "AI trả lời bình luận", "bad", "Chưa nhập khóa AI.", goto="ai#cardTiers")
        elif h is None:
            add("ai", "AI trả lời bình luận", "warn", "Chưa thử kết nối AI trong lần mở app này.", "test_ai", "Thử AI")
        elif h["ok"]:
            add("ai", "AI trả lời bình luận", "ok", f"Trả lời được ({ago(h)}).")
        else:
            add("ai", "AI trả lời bình luận", "bad", f"Lỗi {ago(h)}: {h.get('error', '')[:160]}", "test_ai", "Thử lại",
                goto="ai#cardAI")

        voice = s.get("voice") or ""
        h = e.tts_health
        if not s.get("tts_enabled"):
            add("voice", "Giọng đọc", "off", "Đang tắt giọng đọc.", goto="voice#cardVoice", required=False)
        elif not e.voice_local.status().get("installed"):
            add("voice", "Giọng đọc", "bad", "Chưa cài gói giọng offline (~1.5GB, không cần card đồ họa).",
                "voice_install", "Cài gói giọng", goto="voice#cardClone")
        elif h is not None and not h["ok"]:
            add("voice", "Giọng đọc", "bad", f"Lỗi {ago(h)}: {h.get('error', '')[:160]}", "test_voice", "Nghe thử",
                goto="voice#cardVoice")
        else:
            kind = "giọng offline (không cần mạng)"
            add("voice", "Giọng đọc", "ok" if h else "warn",
                f"{kind}" + (f" · đọc được {ago(h)}" if h else " · chưa đọc thử lần nào"),
                None if h else "test_voice", "" if h else "Nghe thử")

        out = s.get("output_main") or ""
        add("output", "Đưa tiếng lên live", "ok" if "cable" in out.lower() else "warn",
            f"Phát vào {out}" if "cable" in out.lower()
            else "Đang phát ra loa mặc định — phần mềm live cần lấy tiếng từ VB-Cable.",
            "use_cable", "Dùng VB-Cable", goto="voice#cardOutput", required=False)

        if s.get("avatar_real_enabled"):
            st = e.avatar_real.status()
            if st.get("running") and not st.get("error"):
                cam = st.get("vcam")
                add("avatar", "Avatar người thật", "ok" if cam else "warn",
                    f"Đang chạy · camera ảo: {cam}" if cam else "Đang chạy nhưng chưa mở được camera ảo (cài OBS Studio).",
                    goto="avatar#cardAvatarReal")
            elif st.get("want") or st.get("running"):
                add("avatar", "Avatar người thật", "run", "Đang khởi động... (lần đầu với video/mô hình mới mất vài phút)")
            elif st.get("problems"):
                add("avatar", "Avatar người thật", "bad", " ".join(st["problems"])[:200], goto="avatar#cardAvatarReal")
            else:
                add("avatar", "Avatar người thật", "bad", "Chưa khởi động.", "avatar_start", "Khởi động avatar")
            vc = vcam.status()
            if vc["state"] != "na":
                add("vcam", "Camera ảo", "ok" if vc["state"] == "ok" else vc["state"], vc["detail"],
                    "vcam_fix" if vc["state"] != "ok" and vc.get("can_fix") else None,
                    "Sửa camera ảo", goto="avatar#cardAvLive")
        else:
            add("avatar", "Avatar", "ok", "Avatar 2D trên overlay (đổi chế độ ở trang Người dẫn ảo nếu cần).",
                goto="avatar#cardAvMode", required=False)

        if s.get("program_enabled"):
            pst = e.program.status()
            fresh = pst.get("fresh_sec") or 0
            if fresh >= 120:
                add("program", "Hàng đợi audio", "ok", f"Còn {fresh / 60:.1f} phút audio mới cho sản phẩm đang ghim.", goto="program")
            elif pst.get("busy"):
                add("program", "Hàng đợi audio", "run", f"Đang tạo đoạn mới · có sẵn {fresh / 60:.1f} phút.", goto="program")
            else:
                add("program", "Hàng đợi audio", "warn", f"Mới có {fresh / 60:.1f} phút audio mới — nên tạo trước ít nhất 2 đoạn.",
                    "program_prepare", "Chuẩn bị ngay", goto="program")
        else:
            add("program", "Hàng đợi audio", "off", "Đang tắt tự viết đoạn mới — app phát hàng đợi có sẵn / kịch bản thường.",
                goto="sources#cardProgram", required=False)

        services = self._services(s, items)
        need = [i for i in items if i["required"]]
        ready = all(i["state"] == "ok" for i in need)
        add("live", "Live tự động", "ok" if e.auto_on else ("warn" if ready else "off"),
            "Đang chạy." if e.auto_on else "Mọi thứ đã sẵn sàng — bật live tự động." if ready
            else "Hoàn tất các mục bắt buộc ở trên trước.", None if e.auto_on else "auto_on", "▶ Bật live tự động",
            required=False)
        pst = e.program.status() if s.get("program_enabled") else {}
        return {"items": items, "ready": ready, "done": sum(i["state"] == "ok" for i in items), "total": len(items),
                "last_pipe": e.last_pipe, "services": services, "script_sec": pst.get("fresh_sec"),
                "queue": e.queue.qsize() if e.queue else 0}

    _gpu_cache: list | None = None

    def _services(self, s: dict, items: list) -> list:
        """Trạng thái từng dịch vụ lõi (chấm màu + mô tả ngắn)."""
        e = self._engine
        by = {i["id"]: i for i in items}
        color = {"ok": "ok", "warn": "warn", "bad": "bad", "run": "run", "off": "off"}
        out = []

        def row(name, state, text):
            out.append({"name": name, "state": color.get(state, state), "text": text})

        from app.ai import PROVIDERS
        prov = {"builtin": "AI có sẵn", "gemini": "Gemini", "openai": "OpenAI", "claude": "Claude",
                "compat": "Tương thích OpenAI"}.get(
            s.get("ai_provider") or "builtin", (PROVIDERS.get(s.get("ai_provider")) or {}).get("label", s.get("ai_provider")))
        ai = by.get("ai", {})
        row(f"AI ({prov})", ai.get("state", "off"), {"ok": "Trả lời được", "warn": "Chưa thử", "bad": (ai.get("detail") or "Lỗi")[:60],
                                                   "off": "Đang tắt"}.get(ai.get("state"), ""))
        voice = s.get("voice") or ""
        vs = by.get("voice", {}).get("state", "off")
        vl = e.voice_local.status()
        row("Giọng offline (VieNeu)", vs if vl.get("installed") else "bad",
            "Đang chạy" if vl.get("running") else "Tự bật khi cần đọc" if vl.get("installed") else "Chưa cài gói giọng")
        if s.get("avatar_real_enabled"):
            st = e.avatar_real.status()
            up = st.get("running") and not st.get("error")
            fps = st.get("gen_fps")
            row("Avatar người thật", "ok" if up else "run" if st.get("want") else "bad",
                (f"Đã kết nối · dựng {fps} khung/giây" if fps else "Đã kết nối") if up
                else "Đang khởi động" if st.get("want") else "Chưa chạy")
            row("Camera ảo", "ok" if up and st.get("vcam") else "off" if not up else "warn",
                st.get("vcam") if up and st.get("vcam") else "Chưa mở" if not up else "Không mở được (cài OBS Studio)")
        else:
            row("Avatar người thật", "off", "Không dùng (avatar 2D trên overlay)")
        ov = e.overlay_info()
        row("Overlay (OBS / LIVE Studio)", "ok" if ov.get("running") else "off",
            f"Cổng {ov['port']}" if ov.get("running") else "Đang tắt")
        for k, lb in _plat_sources(s).items():
            st = e.source_state.get(k, "")
            row(f"Bình luận {lb}", {"connected": "ok", "connecting": "run"}.get(st, "off"),
                {"connected": "Đã kết nối", "connecting": "Đang kết nối"}.get(st, "Chưa kết nối"))
        if Api._gpu_cache is None:
            try:
                from app import hwcheck
                Api._gpu_cache = hwcheck._gpus()
            except Exception:  # noqa: BLE001
                Api._gpu_cache = []
        g = max(Api._gpu_cache, key=lambda x: x["vram_gb"], default=None)
        row("Card đồ họa", "ok" if g else "off",
            f"{g['name']} · {g['vram_gb']}GB · driver {g['driver']}" if g else "Không có card NVIDIA")
        row("Live tự động", "ok" if e.auto_on else "off", "Đang chạy" if e.auto_on else "Chưa bật")
        return out

    # ---------- cấu hình máy / kịch bản tự làm mới ----------
    def hw_scan(self):
        from app import hwcheck
        return hwcheck.scan(float(self._settings.get("avatar_gen_fps") or 0) or None)

    def program_status(self):
        return self._engine.program.status()

    def program_prepare(self, n: int):
        if not self._settings.get("program_enabled"):
            self._settings.update({"program_enabled": True})
        return self._engine.program.prepare(n)

    def program_clear(self):
        return self._engine.program.clear()

    def program_plan(self, product: str, minutes: float):
        if not self._settings.get("program_enabled"):
            self._settings.update({"program_enabled": True})
        return self._engine.program.plan_product(product, minutes)

    def program_add_text(self, text: str, product: str = ""):
        e = self._engine
        return e.call(e.program.add_manual(self._settings.all(), text, product)).result(timeout=300)

    def program_add_audio(self, product: str = ""):
        w = self._window_ref.get("w")
        files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=(
            "Âm thanh (*.wav;*.mp3;*.flac;*.ogg)", "Tất cả (*.*)")) if w else None
        if not files:
            return {"ok": False}
        e = self._engine
        return e.call(e.program.add_manual(self._settings.all(), "", product, str(files[0]))).result(timeout=300)

    def program_plan_many(self, products: list, minutes: float, loops: int = 1):
        if not self._settings.get("program_enabled"):
            self._settings.update({"program_enabled": True})
        return self._engine.program.plan_many(list(products or []), float(minutes or 5), int(loops or 1))

    def program_stop(self):
        return self._engine.program.stop_plan()

    def program_clear_queue(self, product: str = "", all: bool = False):  # noqa: A002
        return self._engine.program.clear_queue(None if all else (product or ""))

    def program_delete_product(self, product: str):
        return self._engine.program.delete_product(product)

    def program_audio(self, gid: str):
        """Link nghe thử 1 đoạn (qua máy chủ nội bộ 127.0.0.1 của app, không phát ra live)."""
        e = self._engine
        try:
            wav = e.program.preview_wav(gid)
            if not e.overlay.running:
                e.overlay.start(int(self._settings.get("overlay_port") or 17890))
            path = e.overlay.media_url(str(wav))
            return {"ok": True, "url": f"http://127.0.0.1:{e.overlay.port}{path}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def program_requeue(self, gid: str):
        return self._engine.program.requeue(gid)

    def program_delete(self, gid: str):
        return self._engine.program.delete(gid)

    def program_clear_played(self):
        return self._engine.program.clear_played()

    def avatar_real_start(self):
        if self._locked():
            return {"ok": False, "error": "Cần kích hoạt bản quyền để dùng avatar người thật."}
        return self._engine.avatar_real.start()

    def avatar_set_chin(self, v: float):
        v = max(-0.15, min(0.15, float(v)))
        self._settings.update({"avatar_chin": v})
        return {"ok": True, "live": self._engine.avatar_real.set_chin(v)}

    def avatar_switch(self, video: str):
        r = self._engine.avatar_real.switch(video)
        return {"ok": "error" not in r, "error": r.get("error")}

    def avatar_prepare(self, video: str):
        if not self._engine.avatar_real.running:
            return {"ok": False, "error": "Khởi động avatar trước rồi bấm Chuẩn bị (việc chạy trên card đồ họa)."}
        r = self._engine.avatar_real.prepare(video)
        return {"ok": "error" not in r, "error": r.get("error")}

    def vcam_status(self):
        return vcam.status()

    def vcam_fix(self):
        """Đăng ký lại camera ảo (Windows hỏi quyền quản trị) — chỉ khi người dùng bấm nút."""
        return vcam.fix()

    def avatar_real_stop(self):
        return self._engine.avatar_real.stop()

    def avatar_real_prerender(self):
        return self._engine.prerender_script()

    def avatar_real_install(self):
        """Mở cửa sổ cài gói Avatar (Python + PyTorch + trọng số, ~12GB) — chỉ khi người dùng bấm nút."""
        from app.avatar_real import lab_dir
        bat = lab_dir() / "setup_windows.bat"
        if sys.platform != "win32" or not bat.exists():
            return {"ok": False, "error": f"Không thấy trình cài {bat}"}
        os.startfile(str(bat))  # noqa: S606 - người dùng bấm nút
        return {"ok": True}

    # ---------- công cụ avatar: kiểm tra video, tự chấm khẩu hình, gói train riêng ----------
    def avatar_check_video(self, path: str = ""):
        return self._engine.avatar_tools.check_video(path or self._settings.get("avatar_real_video") or "")

    def avatar_selftest(self):
        return self._engine.avatar_tools.selftest()

    def avatar_train_pack(self, videos: list, name: str = ""):
        return self._engine.avatar_tools.train_pack(list(videos or []), name)

    def avatar_import(self, path: str = ""):
        """Nhập avatar độc quyền (.lmavatar) — người bán train riêng + ký."""
        if not path:
            w = self._window_ref.get("w")
            files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=("Avatar độc quyền (*.lmavatar)",)) \
                if w else None
            if not files:
                return {"ok": False, "cancel": True}
            path = str(files[0])
        return self._engine.avatar_tools.import_pack(path)

    def avatar_train_local(self, path: str = ""):
        return self._engine.avatar_tools.train_local(path or self._settings.get("avatar_real_video") or "")

    def avatar_export_video(self, audio: str = "", video: str = ""):
        if not audio:
            w = self._window_ref.get("w")
            files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=(
                "Âm thanh (*.wav;*.mp3;*.m4a;*.flac;*.ogg)", "Tất cả (*.*)")) if w else None
            if not files:
                return {"ok": False}
            audio = str(files[0])
        return self._engine.avatar_tools.export_video(audio, video or None)

    # ---------- thư viện avatar (trang Avatar & Studio) ----------
    def avatar_library(self, thumbs: bool = True):
        from app import avatar_lib
        return avatar_lib.library(self._settings.all(), bool(thumbs))

    def avatar_add(self, paths: list, name: str = "", agree: bool = False):
        """Thêm video người dẫn vào thư viện (chưa chuẩn bị — bấm Chuẩn bị khi avatar đang chạy)."""
        if not agree:
            return {"ok": False, "error": "Cần tích xác nhận đây là video của bạn hoặc người đã đồng ý."}
        paths = [str(p) for p in paths or [] if p and Path(p).exists()]
        if not paths:
            return {"ok": False, "error": "Chọn ít nhất một video."}
        s = self._settings.all()
        vids = list(s.get("avatar_videos") or [])
        main = s.get("avatar_real_video") or ""
        if main and main not in vids:
            vids.insert(0, main)
        meta = dict(s.get("avatar_meta") or {})
        names = {(m or {}).get("name", "").lower() for m in meta.values()}
        base = (name or "").strip()
        for i, p in enumerate(paths):
            if p not in vids:
                vids.append(p)
            nm = base if base and len(paths) == 1 else (f"{base} {i + 1}" if base else Path(p).stem)
            k = 2
            while nm.lower() in names and (meta.get(p) or {}).get("name") != nm:
                nm, k = f"{base or Path(p).stem} ({k})", k + 1
            names.add(nm.lower())
            meta[p] = {"name": nm, "created": time.strftime("%d/%m/%Y %H:%M")}
        upd = {"avatar_videos": vids, "avatar_meta": meta}
        if not main:
            upd["avatar_real_video"] = paths[0]
        self._settings.update(upd)
        return {"ok": True, "added": len(paths), "settings": self._settings.all()}

    def avatar_rename(self, path: str, name: str):
        name = (name or "").strip()
        if not name:
            return {"ok": False, "error": "Tên trống"}
        meta = dict(self._settings.get("avatar_meta") or {})
        meta[path] = {**(meta.get(path) or {}), "name": name[:60]}
        self._settings.update({"avatar_meta": meta})
        return {"ok": True, "settings": self._settings.all()}

    def avatar_remove(self, path: str):
        """Bỏ khỏi thư viện (không xóa file video)."""
        s = self._settings.all()
        vids = [v for v in s.get("avatar_videos") or [] if v != path]
        meta = {k: v for k, v in (s.get("avatar_meta") or {}).items() if k != path}
        upd = {"avatar_videos": vids, "avatar_meta": meta}
        if s.get("avatar_real_video") == path:
            upd["avatar_real_video"] = vids[0] if vids else ""
            unet = self._unet_for({**s, "avatar_meta": meta}, upd["avatar_real_video"])
            if (s.get("avatar_meta") or {}).get(path, {}).get("unet") == s.get("avatar_real_unet"):
                unet = unet or ""
            if unet is not None:
                upd["avatar_real_unet"] = unet
        self._settings.update(upd)
        return {"ok": True, "settings": self._settings.all()}

    def avatar_use(self, path: str):
        """Chọn avatar dùng cho live; avatar đang chạy thì đổi luôn (xong câu đang nói)."""
        if not path or not Path(path).exists():
            return {"ok": False, "error": "Không thấy file video."}
        s = self._settings.all()
        vids = list(s.get("avatar_videos") or [])
        if path not in vids:
            vids.append(path)
        upd = {"avatar_real_video": path, "avatar_videos": vids}
        unet = self._unet_for(s, path)
        restart = unet is not None and unet != (s.get("avatar_real_unet") or "")
        if unet is not None:
            upd["avatar_real_unet"] = unet
        self._settings.update(upd)
        live = False
        if self._engine.avatar_real.running:
            if restart:  # đổi mô hình (avatar độc quyền) -> phải nạp lại dịch vụ
                self._engine.avatar_real.stop()
                live = "error" not in self._engine.avatar_real.start()
            else:
                live = "error" not in self._engine.avatar_real.switch(path)
        return {"ok": True, "live": live, "settings": self._settings.all()}

    @staticmethod
    def _unet_for(s: dict, path: str):
        """Mô hình đi kèm avatar: avatar độc quyền -> mô hình riêng của nó; avatar thường mà đang dùng mô hình của
        avatar độc quyền khác -> về mô hình gốc; còn lại None = giữ nguyên lựa chọn tay của khách."""
        meta = s.get("avatar_meta") or {}
        own = (meta.get(path) or {}).get("unet")
        if own:
            return own
        cur = s.get("avatar_real_unet") or ""
        if cur and any((m or {}).get("unet") == cur for m in meta.values()):
            return ""
        return None

    def avatar_exports(self):
        from app import avatar_lib
        return avatar_lib.exports()

    def avatar_export_delete(self, path: str = "", everything: bool = False):
        from app import avatar_lib
        return {"ok": True, "removed": avatar_lib.delete_export(path, bool(everything))}

    def avatar_measure(self, seconds: int = 30):
        """Đo độ mượt avatar: lấy tốc độ dựng thật trong N giây (chạy nền, hỏi bằng avatar_measure_result)."""
        import threading as _th
        ar = self._engine.avatar_real
        if not ar.running:
            return {"ok": False, "error": "Avatar chưa chạy."}
        res = self._measure = {"running": True, "samples": []}

        def run():
            t0 = time.time()
            while time.time() - t0 < seconds:
                st = ar.status()
                res["samples"].append({"fps": float(st.get("gen_fps") or 0), "state": st.get("state"),
                                       "queue": st.get("queue") or 0})
                time.sleep(1)
            fps = [x["fps"] for x in res["samples"] if x["fps"] > 0]
            avg = sum(fps) / len(fps) if fps else 0.0
            busy = sum(1 for x in res["samples"] if x["state"] == "rendering")
            res.update(running=False, avg_fps=round(avg, 1),
                       score=round(min(10.0, avg / 25 * 10), 1),
                       busy_pct=round(100 * busy / max(1, len(res["samples"]))))
        _th.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def avatar_measure_result(self):
        return getattr(self, "_measure", {"running": False})

    def avatar_tool_status(self):
        return self._engine.avatar_tools.status()

    def pick_files(self, kind: str):
        """Chọn nhiều video (gói train riêng: nhiều video của cùng một người)."""
        w = self._window_ref.get("w")
        types = ("Video (*.mp4;*.mov;*.mkv;*.avi)",)
        files = w.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=types) if w else None
        return {"ok": bool(files), "values": [str(f) for f in files or []]}

    def pick_file(self, kind: str):
        """Chọn video mẫu (kind=video), file mô hình đã train (kind=model) hoặc giọng mẫu (kind=voice)."""
        w = self._window_ref.get("w")
        types = {"video": ("Video (*.mp4;*.mov;*.mkv;*.avi)",), "model": ("Mô hình (*.pth;*.safetensors)",),
                 "audio": ("Âm thanh (*.wav;*.mp3;*.m4a;*.flac;*.ogg)", "Tất cả (*.*)"),
                 "voice": ("Âm thanh hoặc video (*.mp3;*.wav;*.m4a;*.aac;*.ogg;*.flac;*.mp4;*.mov;*.mkv;*.webm)",
                           "Tất cả (*.*)")}.get(kind, ("Tất cả (*.*)",))
        files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=types) if w else None
        return {"ok": True, "value": str(files[0])} if files else {"ok": False}

    # ---------- giọng offline / nhân bản giọng ----------
    def voices(self):
        """Giọng offline VieNeu: giọng nhân bản của khách + giọng có sẵn (chưa cài gói giọng vẫn hiện danh sách có sẵn)."""
        return voice_local.voice_options() or [dict(v, group="vieneu") for v in VOICES]

    def voice_status(self):
        return {**self._engine.voice_local.status(), "voices": self.voices()}

    def voice_install(self):
        """Mở cửa sổ cài gói giọng offline (~1.5GB, không cần card đồ họa) — chỉ khi người dùng bấm nút."""
        bat = voice_local.lab_dir() / "setup_voice.bat"
        if sys.platform != "win32" or not bat.exists():
            return {"ok": False, "error": f"Không thấy trình cài {bat}"}
        os.startfile(str(bat))  # noqa: S606 - người dùng bấm nút
        return {"ok": True}

    def voice_enroll(self, source: str, name: str, agree: bool, source_kind: str = "file"):
        """Nhân bản giọng từ file mẫu (cách 2) hoặc video avatar (cách 3, source='avatar')."""
        if self._locked():
            return {"ok": False, "error": "Cần kích hoạt bản quyền để nhân bản giọng."}
        if source == "avatar":
            source = self._settings.all().get("avatar_real_video") or ""
            source_kind = "avatar_video"
            if not source or not Path(source).exists():
                return {"ok": False, "error": "Chưa chọn video avatar (mục Avatar người thật)."}
        if not agree:
            return {"ok": False, "error": "Cần tích xác nhận bạn có quyền dùng giọng này."}
        try:
            r = self._engine.voice_local.enroll(name, source, agree, source_kind)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        r["voices"] = self.voices()
        return r

    def voice_delete(self, vid: str):
        r = self._engine.voice_local.delete(vid)
        if self._settings.all().get("voice") == vid:
            self._settings.update({"voice": VOICES[0]["id"]})
        return {**r, "voices": self.voices(), "settings": self._settings.all()}

    def voice_play_sample(self, vid: str):
        """Nghe câu mẫu đã tạo lúc nhân bản (không cần bật dịch vụ)."""
        for v in voice_local.custom_voices():
            if v["id"] == vid and Path(v["sample"]).exists():
                samples, sr = audio.decode(Path(v["sample"]))
                threading.Thread(target=self._engine.audio.play, args=(samples, sr, "speech"), daemon=True).start()
                return {"ok": True}
        return {"ok": False, "error": "Không có câu mẫu"}

    # ---------- báo cáo ----------
    def session_report(self):
        return self._engine.session_report()

    def new_session(self):
        self._engine.new_session()

    # ---------- flash sale ----------
    def flash_start(self, index: int, price: str, minutes: float = 5, announce: bool = True):
        try:
            return self._engine.flash_start(int(index), str(price or ""), float(minutes or 5), bool(announce))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Số phút không hợp lệ."}

    def flash_stop(self):
        self._engine.flash_stop()
        return {"ok": True}

    def flash_state(self):
        return self._engine.flash_state()

    def giveaway_start(self, prize: str, keyword: str = "", minutes: float = 3, winners: int = 1,
                       announce: bool = True, skip_bom: bool = True):
        try:
            return self._engine.giveaway_start(str(prize or ""), str(keyword or ""), float(minutes or 3),
                                               int(winners or 1), bool(announce), bool(skip_bom))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Số phút / số người trúng không hợp lệ."}

    def giveaway_draw(self):
        self._engine.giveaway_draw()
        return {"ok": True}

    def giveaway_cancel(self):
        self._engine.giveaway_cancel()
        return {"ok": True}

    def giveaway_state(self):
        return self._engine.giveaway_state()

    # ---------- mồi tương tác ----------
    def engage_state(self):
        return self._engine.engage_state()

    def engage_now(self):
        return self._engine.engage_now()

    def shop_post_now(self, text: str):
        return self._engine.shop_post_now(str(text or ""))

    def channel_open(self, plat: str, kind: str = "live"):
        try:
            return {"ok": True, "url": self._engine.channel_open(str(plat), str(kind or "live"))}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def channel_close(self, plat: str):
        try:
            self._engine.channel_close(str(plat))
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def channel_teach(self, plat: str):
        try:
            cfg = self._engine.channel_teach(str(plat))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not cfg:
            return {"ok": False, "error": "Đã hủy."}
        return {"ok": True, "settings": self._settings.all()}

    def channel_check(self, plat: str):
        return self.login_check(str(plat))

    def channel_test(self, plat: str, text: str = ""):
        text = " ".join(str(text or "").split())[:300] or "Shop chào cả nhà, cảm ơn mọi người đã ghé live ạ ❤️"
        try:
            res = self._engine.call(self._engine._post_one(str(plat), text)).result(timeout=40)
            return {"ok": bool(res.get("ok")), "error": res.get("error", "")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def engage_ai_lines(self):
        try:
            lines = self._engine.engage_ai_lines()
            return {"ok": bool(lines), "lines": lines, "error": "" if lines else "AI không trả về câu nào."}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}

    # ---------- lịch sử buổi live ----------
    def sessions_list(self):
        from app import sessions
        self._engine.save_session()  # buổi đang chạy cũng hiện trong danh sách, số mới nhất
        return {"items": sessions.summaries(), "current": self._engine.session_report()["id"]}

    def customers_list(self):
        from app import customers
        return {"items": customers.aggregate(self._engine.session_report())}

    def customer_tag(self, name: str, tag: str = "", note: str = ""):
        from app import customers
        r = customers.set_tag(name, tag, note)
        if r.get("ok"):
            self._engine.reload_customers()
        return r

    def export_customers(self):
        from app import customers
        items = [c for c in customers.aggregate(self._engine.session_report()) if c["orders"] or c["tag"]]
        if not items:
            return {"ok": False, "error": "Chưa có khách nào chốt đơn."}
        import csv
        folder = Path.home() / "Documents" / "LiveMate - Bao cao"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"khach-hang-{time.strftime('%Y-%m-%d_%H%M')}.csv"
        label = {"vip": "VIP", "bom": "Bom hàng"}
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Tên khách", "Nền tảng", "Số đơn", "Số món", "Số buổi có mua", "Mua lần đầu",
                        "Mua gần nhất", "Các món đã mua", "Nhãn", "Ghi chú"])
            day = lambda ts: time.strftime("%d/%m/%Y", time.localtime(ts)) if ts else ""  # noqa: E731
            for c in items:
                w.writerow([c["name"], ", ".join(c["platforms"]), c["orders"], c["items"], c["sessions"],
                            day(c["first"]), day(c["last"]), "; ".join(f"{n} x{q}" for n, q in c["products"]),
                            label.get(c["tag"], ""), c["note"]])
        return {"ok": True, "path": str(path), "count": len(items)}

    def session_get(self, sid: str):
        from app import sessions
        r = sessions.load(sid)
        return {"ok": True, "report": r} if r else {"ok": False, "error": "Không tìm thấy buổi live này."}

    def session_delete(self, sid: str):
        from app import sessions
        if str(sid) == self._engine.session_report()["id"]:
            return {"ok": False, "error": "Đây là buổi đang chạy, không xóa được."}
        return {"ok": sessions.delete(sid)}

    def review_session(self, sid: str = ""):
        from app import sessions
        old = sessions.load(sid) if sid else None
        try:
            text = self._engine.review_session(old or self._engine.session_report())
            if old is not None:  # buổi cũ: lưu luôn nhận xét để lần sau mở lại không phải gọi AI nữa
                old["review"] = text
                sessions.save(old)
            return {"ok": True, "text": text}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}

    def save_report(self, html: str):
        folder = Path.home() / "Documents" / "LiveMate - Bao cao"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"bao-cao-{time.strftime('%Y-%m-%d_%H%M')}.html"
        path.write_text(html, encoding="utf-8")
        return {"ok": True, "path": str(path)}

    def open_path(self, path: str):
        """Only called from a user click: open a saved report/folder with the default app."""
        p = Path(path)
        if p.exists() and sys.platform == "win32":
            os.startfile(p)  # noqa: S606

    def export_orders(self, sid: str = ""):
        from app import sessions
        old = sessions.load(sid) if sid else None
        orders = old["orders"] if old else self._engine.session["orders"]
        if not orders:
            return {"ok": False, "error": "Chưa có đơn chốt nào trong buổi này."}
        import csv
        folder = Path.home() / "Documents" / "LiveMate - Bao cao"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"don-hang-{time.strftime('%Y-%m-%d_%H%M')}.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: Excel đọc đúng tiếng Việt
            w = csv.writer(f)
            w.writerow(["Giờ", "Tên khách", "Nền tảng", "Sản phẩm", "Số lượng", "Bình luận", "Lưu ý"])
            for o in orders:
                w.writerow([o["time"], o["name"], o["platform"], o["product"], o.get("qty") or 1, o["text"],
                            "Khách từng bom hàng" if o.get("flag") == "bom" else ""])
        return {"ok": True, "path": str(path), "count": len(orders)}

    def pick_image(self):
        w = self._window_ref.get("w")
        files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=("Ảnh (*.png;*.jpg;*.jpeg;*.webp;*.gif)",)) if w else None
        if not files:
            return {"ok": False}
        src = Path(files[0])
        if src.suffix.lower() not in IMAGE_TYPES:
            return {"ok": False, "error": "Chỉ hỗ trợ ảnh png, jpg, webp, gif."}
        dest = images_dir() / f"{int(time.time())}-{src.name}"
        dest.write_bytes(src.read_bytes())
        return {"ok": True, "value": "local:" + dest.name}

    def overlay_info(self):
        return self._engine.overlay_info()

    def overlay_test(self):
        """Send sample events so the user can check the overlay in OBS."""
        e = self._engine
        e.emit("event", {"type": "gift", "name": "Khách mẫu", "text": "Hoa hồng x5"})
        e.emit("reply", {"kind": "comment", "name": "Lan", "question": "Áo này còn size M không shop?",
                         "text": "Dạ còn nha Lan ơi, size M đang có đủ màu, bạn bấm giỏ hàng để đặt liền nha!"})
        e.emit("event", {"type": "order", "name": "Minh", "text": "đã đặt"})

    def set_auto(self, on: bool):
        if on and (err := self._locked()):
            return err
        self._engine.set_auto(bool(on))
        return {"ok": True}

    def move_pin(self, step: int = 0, index: int | None = None, platform: bool = True):
        self._engine.move_pin(int(step), None if index is None else int(index), bool(platform))

    def teach_pin(self, tab_id: str):
        try:
            cfg = self._engine.teach_pin(tab_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not cfg:
            return {"ok": False, "error": "Đã hủy."}
        return {"ok": True, "cfg": cfg, "settings": self._settings.all()}

    def test_platform_pin(self):
        try:
            return self._engine.test_platform_pin()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def product_kit(self, product: dict):
        try:
            kit = self._engine.product_kit(product or {})
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}
        if not kit.get("desc") and not kit.get("qa"):
            return {"ok": False, "error": "AI không trả về nội dung."}
        return {"ok": True, **kit}

    def read_document(self, purpose: str = "info"):
        """Chọn file .txt/.md/.docx -> chữ (purpose=info: mô tả sản phẩm; qa: bảng hỏi–đáp 'câu hỏi | câu trả lời')."""
        from app.qa import parse_qa_text, read_document
        w = self._window_ref.get("w")
        files = w.create_file_dialog(webview.FileDialog.OPEN, file_types=(
            "Văn bản (*.txt;*.md;*.docx;*.csv)", "Tất cả (*.*)")) if w else None
        if not files:
            return {"ok": False}
        try:
            text = read_document(str(files[0]))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if purpose == "qa":
            rows = parse_qa_text(text)
            return {"ok": bool(rows), "qa": rows, "error": "" if rows else "Không thấy dòng nào dạng 'câu hỏi | câu trả lời'."}
        return {"ok": True, "text": text[:20000]}

    def generate_script(self, product: dict):
        try:
            lines = self._engine.generate_script(product or {})
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}
        if not lines:
            return {"ok": False, "error": "AI không trả về kịch bản."}
        return {"ok": True, "lines": lines}

    def connect(self, username: str):
        username = (username or "").strip()
        if not username:
            return {"ok": False, "error": "Nhập tên tài khoản TikTok."}
        if err := self._locked():
            return err
        self._engine.connect(username)
        return {"ok": True}

    def disconnect(self):
        self._engine.disconnect()
        return {"ok": True}

    # ---------- AI: model, sản phẩm từ link, câu hỏi hay gặp ----------
    # ---------- câu trả lời đã lưu / câu hỏi chưa có hỏi–đáp ----------
    def reply_cache_list(self):
        return self._engine.reply_cache.listing()

    def reply_cache_update(self, iid: str, answer=None, keep=None):
        return self._engine.reply_cache.update(iid, answer, keep)

    def reply_cache_delete(self, iid: str):
        return self._engine.reply_cache.delete(iid)

    def reply_cache_promote(self, key: str):
        """Chép câu hỏi chưa có sang hỏi–đáp chung (kèm câu trả lời AI đã lưu nếu có)."""
        rc = self._engine.reply_cache
        m = rc.misses.get(key)
        if not m:
            return {"ok": False, "error": "Không thấy câu hỏi này."}
        qa = list(self._settings.get("qa_general") or [])
        qa.append({"q": m["q"], "a": rc.answer_for(m["q"]) or "Dạ bạn nhắn tin cho shop để được tư vấn kỹ hơn nha {ten}."})
        rc.drop_miss(key)
        return {"ok": True, "settings": self._settings.update({"qa_general": qa})}

    def reply_cache_drop_miss(self, key: str):
        return self._engine.reply_cache.drop_miss(key)

    def ai_test_tier(self, provider: str, question: str = ""):
        s = self._settings.all()
        q = (question or "").strip() or "Shop ơi áo này giá bao nhiêu vậy?"
        return self._engine.call(self._engine.ai.test_tier(s, provider, q)).result(timeout=90)

    def ai_tier_info(self):
        """Trạng thái từng nhà cung cấp cho trang Cấu hình AI: có dùng được không, lỗi gần nhất, còn bị bỏ qua bao lâu."""
        import time as _t
        from app.ai import PROVIDERS, provider_ready
        s = self._settings.all()
        ai = self._engine.ai
        now = _t.monotonic()
        return {p: {"ready": provider_ready(s, p), "error": getattr(ai, "tier_errors", {}).get(p, ""),
                    "skipped_sec": max(0, int(getattr(ai, "_down", {}).get(p, 0) - now))} for p in PROVIDERS}

    def ai_tier_status(self):
        return self._engine.ai.tier_status(self._settings.all())

    def list_models(self, provider: str):
        s = {**self._settings.all(), "ai_provider": provider}
        try:
            models = self._engine.call(self._engine.ai.list_models(provider, s)).result(timeout=30)
            return {"ok": True, "models": models}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc), "models": []}

    def product_from(self, url: str = "", text: str = ""):
        url = (url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            return {"ok": True, "product": self._engine.product_from(url, (text or "").strip())}
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) if isinstance(exc, RuntimeError) else describe_error(exc)
            return {"ok": False, "error": msg}

    def faq(self):
        try:
            return {"ok": True, **self._engine.faq()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": describe_error(exc)}

    # ---------- Facebook / Web ----------
    def connect_facebook(self, token: str, live: str = ""):
        if not (token or "").strip():
            return {"ok": False, "error": "Nhập token Trang Facebook."}
        if err := self._locked():
            return err
        self._engine.connect_facebook(token.strip(), (live or "").strip())
        return {"ok": True}

    def disconnect_facebook(self):
        self._engine.disconnect_facebook()

    def web_open(self, url: str = ""):
        url = (url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            self._engine.web_open(url)
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    # ---------- tài khoản trình duyệt / gõ trả lời / lấy sản phẩm từ trang ----------
    def web_open_account(self, account: str, url: str = ""):
        url = (url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            self._engine.web_open_account(url, account or "")
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def web_close(self):
        try:
            self._engine.web_close()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True}

    def web_status(self):
        w = self._engine.web
        return {"open": bool(w and w.browser_open), "account": (w.profile if w else None) or "",
                "reading": bool(w and w.running)}

    def web_teach_box(self, tab_id: str):
        try:
            cfg = self._engine.web_teach_box(tab_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not cfg:
            return {"ok": False, "error": "Đã hủy."}
        return {"ok": True, "cfg": cfg, "settings": self._settings.all()}

    def web_test_post(self, text: str = ""):
        try:
            return self._engine.web_post((text or "").strip() or "Cảm ơn cả nhà đã ghé live ạ")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def cart_fetch(self):
        try:
            r = self._engine.cart_fetch()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not r["products"]:
            return {"ok": False, "error": f"Không thấy sản phẩm nào trong giỏ ở trang {r['url']} — giỏ trống hoặc link trang giỏ live chưa đúng."}
        return {"ok": True, **r}

    def web_import_products(self, tab_id: str):
        if not tab_id:
            return {"ok": False, "error": "Chọn tab đang mở trang giỏ hàng / danh sách sản phẩm."}
        try:
            items = self._engine.web_import_products(tab_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not items:
            return {"ok": False, "error": "Không thấy sản phẩm nào trên trang này."}
        return {"ok": True, "products": items}

    # ---------- trang Đăng nhập ----------
    def login_open(self, plat: str, kind: str = "login"):
        from app import platform_login as pl
        s = self._settings.all()
        url = pl.login_url(s, plat) if kind == "login" else pl.live_url(s, plat)
        try:
            self._engine.web_open_account(url, pl.account_of(plat))
            return {"ok": True, "url": url}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def login_check(self, plat: str):
        try:
            res = self._engine.login_check(plat)
            return {"ok": True, **res, "settings": self._settings.all()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def stop_sources(self, keep: str = ""):
        self._engine.stop_sources(keep or "")
        return {"ok": True}

    def studio_open(self):
        from app import studio_watch
        try:
            return studio_watch.launch()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def studio_with_avatar(self, launch: bool = True):
        """Chuẩn bị camera avatar rồi mở LIVE Studio. Trả từng bước {key, label, state: ok|run|warn|bad, detail}
        để giao diện hướng dẫn người bán thêm nguồn Camera = OBS Virtual Camera (chỉ cần một lần trên mỗi máy)."""
        from app import studio_watch
        s, steps = self._settings.all(), []
        vc = vcam.status()
        steps.append({"key": "vcam", "label": "Camera ảo",
                      "state": "ok" if vc["state"] == "ok" else "bad" if vc["state"] in ("bad", "na") else "warn",
                      "detail": vc.get("detail", ""), "fix": bool(vc["state"] != "ok" and vc.get("can_fix"))})
        av, preview = self._engine.avatar_real, ""
        if not s.get("avatar_real_enabled"):
            steps.append({"key": "avatar", "label": "Người dẫn ảo", "state": "warn",
                          "detail": "Đang dùng người dẫn 2D (chỉ hiện trên overlay OBS), camera ảo sẽ không có hình. "
                                    "Chọn Avatar người thật ở trang Người dẫn ảo."})
        else:
            st = av.status()
            if st.get("running") and not st.get("error"):
                steps.append({"key": "avatar", "label": "Người dẫn ảo", "state": "ok",
                              "detail": f"Đang phát hình ra {st.get('vcam') or 'camera ảo'}"})
                preview = st.get("preview") or ""
            elif st.get("want"):
                steps.append({"key": "avatar", "label": "Người dẫn ảo", "state": "run",
                              "detail": "Đang khởi động (lần đầu với video mới mất vài phút)…"})
            elif not launch:
                steps.append({"key": "avatar", "label": "Người dẫn ảo", "state": "bad", "detail": "Chưa khởi động."})
            else:
                r = self._locked() or av.start()
                steps.append({"key": "avatar", "label": "Người dẫn ảo", "state": "run" if r.get("ok") else "bad",
                              "detail": "Đang khởi động (lần đầu với video mới mất vài phút)…" if r.get("ok") else r.get("error", "")})
        installed = bool(studio_watch.find_launcher())
        if not installed:
            steps.append({"key": "studio", "label": "TikTok LIVE Studio", "state": "bad",
                          "detail": "Chưa thấy LIVE Studio trên máy. Cài từ trang TikTok LIVE Studio rồi bấm lại."})
        elif launch:
            r = studio_watch.launch()
            steps.append({"key": "studio", "label": "TikTok LIVE Studio", "state": "ok" if r.get("ok") else "bad",
                          "detail": ("Đang mở sẵn" if r.get("already") else "Đang mở…") if r.get("ok") else r.get("error", "")})
        else:
            steps.append({"key": "studio", "label": "TikTok LIVE Studio",
                          "state": "ok" if studio_watch.studio_windows() else "warn",
                          "detail": "Đang mở" if studio_watch.studio_windows() else "Chưa mở"})
        return {"ok": True, "steps": steps, "preview": preview}

    def studio_status(self):
        from app import studio_watch
        return {"installed": bool(studio_watch.find_launcher()), "running": bool(getattr(self._engine, "studio_running", False))}

    def studio_ignore(self):
        self._engine.studio_ignore()
        return {"ok": True}

    def test_phone(self):
        self._engine.test_phone()
        return {"ok": True}

    def web_tabs(self):
        try:
            return {"ok": True, "tabs": self._engine.web_tabs()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "tabs": []}

    def web_teach(self, tab_id: str):
        try:
            cfg = self._engine.web_teach(tab_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not cfg:
            return {"ok": False, "error": "Đã hủy."}
        return {"ok": True, "cfg": cfg, "settings": self._settings.all()}

    def web_start(self, tab_id: str):
        if not tab_id:
            return {"ok": False, "error": "Chọn tab đang mở trang live."}
        if err := self._locked():
            return err
        self._engine.web_start(tab_id)
        return {"ok": True}

    def web_stop(self):
        self._engine.web_stop()

    def web_forget(self, host: str):
        sel = dict(self._settings.get("web_selectors") or {})
        sel.pop(host, None)
        return self._settings.update({"web_selectors": sel})

    def simulate_comment(self, name: str, text: str):
        self._engine.simulate_comment(name, text)

    def speak(self, text: str):
        if text and text.strip():
            self._engine.speak(text.strip())

    def set_paused(self, paused: bool):
        self._engine.set_paused(bool(paused))

    def clear_queue(self):
        self._engine.clear_queue()

    # ---------- âm thanh ----------
    def skip_speech(self):
        self._engine.skip_speech()

    def play_sfx(self, sfx_id: str):
        self._engine.play_sfx(sfx_id, force=True)

    def stop_sfx(self):
        self._engine.stop_sfx()

    def list_sfx(self):
        return audio.list_sfx()

    def add_sfx(self):
        w = self._window_ref.get("w")
        files = w.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
            file_types=("Âm thanh (*.wav;*.mp3;*.ogg;*.flac)",),
        ) if w else None
        added = []
        for f in files or []:
            try:
                added.append(audio.add_custom_sfx(f))
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc), "sfx": audio.list_sfx()}
        return {"ok": True, "added": added, "sfx": audio.list_sfx()}

    def remove_sfx(self, sfx_id: str):
        audio.remove_custom_sfx(sfx_id)
        return audio.list_sfx()

    def audio_devices(self):
        return {"devices": audio.output_devices(), "cable": audio.find_cable()}

    def use_cable(self):
        cable = audio.find_cable()
        if not cable:
            return {"ok": False, "error": "Chưa thấy VB-Cable. Cài VB-Cable rồi khởi động lại app."}
        s = self._settings.update({"output_main": cable, "output_monitor": self._settings.get("output_monitor") or ""})
        return {"ok": True, "settings": s}

    def test_voice(self, text: str):
        self._engine.test_voice(text or "Xin chào, đây là giọng đọc thử của LiveMate.")

    def voice_design_test(self, text: str, voice: str, pitch: int, rate: int):
        ok = {v["id"] for v in VOICES}
        if voice not in ok:
            return {"ok": False, "error": "Giọng gốc không hợp lệ"}
        self._engine.preview_voice(text or "Xin chào cả nhà.", voice, int(pitch), int(rate))
        return {"ok": True}

    def test_ai(self):
        self._engine.test_ai()


def _plat_sources(s: dict) -> dict:
    """Nguồn bình luận dùng cho sàn đang live (chỉ live 1 sàn)."""
    p = s.get("live_platform") or "tiktok"
    if p == "facebook":
        return {"facebook": "Facebook Fanpage", "web": "Facebook cá nhân"}
    if p == "shopee":
        return {"web": "Shopee"}
    return {"tiktok": "TikTok"}


def _on_screen(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes

    pt = wintypes.POINT(x + 60, y + 20)  # a point inside the title bar
    return bool(ctypes.windll.user32.MonitorFromPoint(pt, 0))  # 0 = MONITOR_DEFAULTTONULL


def _saved_geometry(settings: Settings) -> dict:
    g = settings.get("window") or {}
    try:
        g = {k: int(g[k]) for k in ("x", "y", "w", "h")}
    except (KeyError, TypeError, ValueError):
        return {}
    return g if _on_screen(g["x"], g["y"]) else {"w": g["w"], "h": g["h"]}


def main() -> None:
    settings = Settings()
    window_ref: dict = {}

    def emit(kind: str, data: dict) -> None:
        w = window_ref.get("w")
        if w is not None:
            w.evaluate_js(f"window.onBackend && window.onBackend({json.dumps({'type': kind, 'data': data})})")

    engine = Engine(settings, emit)
    engine.start()
    geo = _saved_geometry(settings)
    window = webview.create_window(
        "LiveMate",
        url=resource_path("web/index.html"),
        js_api=Api(settings, engine, window_ref),
        width=geo.get("w", 1280),
        height=geo.get("h", 820),
        x=geo.get("x"),
        y=geo.get("y"),
        min_size=(980, 640),
        background_color="#0f1115",
    )
    window_ref["w"] = window

    def remember_geometry():
        try:
            if window.x is not None and window.x > -30000:  # -32000 = minimized
                settings.update({"window": {"x": window.x, "y": window.y, "w": window.width, "h": window.height}})
        except Exception:  # noqa: BLE001
            pass

    window.events.closing += remember_geometry
    window.events.closing += lambda: engine.save_session()
    window.events.closing += lambda: engine.avatar_real.stop()
    window.events.closing += lambda: engine.voice_local.stop()
    window.events.closing += lambda: engine.channels_close_all()
    # Linux: Qt WebEngine được đóng gói sẵn, máy người dùng không cần cài WebKitGTK.
    gui = "qt" if sys.platform.startswith("linux") else None
    webview.start(gui=gui, debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
