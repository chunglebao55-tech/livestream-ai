"""Load and save user settings as JSON in the per-OS config folder."""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path

APP_NAME = "LiveMate"
LEGACY_NAME = "LivestreamAI"  # tên cũ: dữ liệu ở thư mục này được tự chuyển sang tên mới

# dữ liệu riêng theo sàn (TikTok / Shopee / Facebook): đổi sàn là đổi bộ này
PLATFORM_KEYS = ("products", "product_sets", "product_set_idx", "qa_general", "general_lines", "rules",
                 "reply_offtopic_guide", "reply_unknown_guide", "order_keywords")

DEFAULT_SETTINGS: dict = {
    "window": {},  # vị trí/cỡ cửa sổ lần trước {x, y, w, h}
    "overlay_enabled": True,
    "overlay_port": 17890,
    # Avatar trên overlay (nhẹ, không cần card đồ họa)
    "avatar_idle": "",  # ảnh ngậm miệng (link hoặc local:...); trống = nhân vật mặc định
    "avatar_talk": "",  # ảnh há miệng (không bắt buộc)
    "avatar_bounce": 60,  # độ nhún khi nói, 0-100
    # Avatar người thật (gói GPU riêng, xem avatar_lab/) — phát ra camera ảo
    "avatar_real_enabled": False,
    "avatar_real_video": "",  # video mẫu của người dẫn
    "avatar_real_unet": "",  # mô hình đã fine-tune (best_unet.pth); trống = mô hình gốc
    "avatar_real_port": 17891,
    # câu đệm nói ngay khi câu trả lời bình luận còn đang dựng (card yếu dựng chậm hơn thời gian thật)
    "avatar_fillers": ["Dạ, shop xem liền nha.", "Câu hỏi hay nè, bạn đợi shop xíu nha.", "Dạ, bạn chờ shop một chút nha."],
    "license_key": "",
    "trial_started": 0,
    # Kết nối
    "tiktok_username": "",
    "fb_page_token": "",
    "fb_live": "",  # id hoặc link video live; trống = tự tìm video đang live của Trang
    "web_url": "",
    "web_selectors": {},  # {host: {item, name, text}} học được khi "dạy" app
    "pin_selectors": {},  # {host: {row, button}} nút Ghim sản phẩm trên trang quản lý live
    "live_no_cart": False,  # live không gắn giỏ: không mời bấm giỏ, không ghim sản phẩm trên sàn
    "shopee_region": "vn",  # quốc gia tài khoản Shopee (tên miền đăng nhập/live)
    "browser_incognito": False,  # mở trình duyệt ẩn danh (không nhớ đăng nhập)
    "browser_use_vcam": True,  # trang live mở trong trình duyệt của app tự dùng camera ảo (hình avatar)
    "cart_urls": {},  # {sàn: link trang giỏ live / quản lý sản phẩm} để nút "Lấy sản phẩm từ giỏ live"
    "live_urls": {},  # {sàn: link trang live/quản lý live} để nút "Mở lại cửa sổ live"
    "login_info": {},  # {sàn: {ok, name, at}} lần kiểm tra đăng nhập gần nhất
    "browser_accounts": [],  # [{id, name, platform, url, note}] mỗi tài khoản 1 hồ sơ trình duyệt riêng (giữ đăng nhập)
    "browser_account": "",  # id tài khoản đang mở ("" = hồ sơ chung)
    "reply_selectors": {},  # {host: {box}} ô nhập bình luận đã dạy (để app gõ câu trả lời thành chữ)
    "post_reply_text": False,  # gõ câu trả lời AI vào ô bình luận trên trang live
    "post_reply_gap_sec": 10,  # tối thiểu giữa 2 lần gõ (tránh bị sàn coi là spam)
    "post_reply_max": 150,  # cắt câu gõ ở N ký tự
    "post_reply_mention": True,  # thêm @tên khách ở đầu
    "captcha_alert": True,
    "captcha_front": True,
    "studio_watch": True,  # theo dõi cửa sổ TikTok LIVE Studio: hiện cửa sổ xác minh -> kêu + đưa lên + báo  # có captcha -> đưa tab đó lên trước + nháy cửa sổ trình duyệt (không cướp bàn phím)
    "telegram_bot_token": "",  # báo về điện thoại qua bot Telegram của chính bạn (tùy chọn)
    "telegram_chat_id": "",  # trang đang mở hiện captcha/xác minh -> báo + kêu để người bán tự giải
    "auto_pin_platform": False,  # tự bấm Ghim trên sàn khi app chuyển sản phẩm
    # AI
    "ai_enabled": True,
    "ai_provider": "builtin",  # builtin (AI có sẵn, không cần khóa) | gemini | openai | claude
    "gemini_api_key": "",
    "gemini_model": "",  # trống = tự chọn bản Flash mới nhất
    "openai_api_key": "",
    "openai_model": "",  # trống = tự chọn bản mini mới nhất
    # AI tương thích OpenAI: Ollama chạy trên máy (không cần khóa), DeepSeek, OpenRouter, Groq... (dán địa chỉ + khóa)
    "compat_base_url": "",
    "compat_api_key": "",
    "compat_model": "",
    # Hãng tương thích OpenAI có sẵn địa chỉ (app/ai.py COMPAT_PRESETS): chỉ cần khóa; model trống = tự chọn
    "deepseek_api_key": "",
    "deepseek_model": "",
    "groq_api_key": "",
    "groq_model": "",
    "openrouter_api_key": "",
    "openrouter_model": "",
    "xai_api_key": "",
    "xai_model": "",
    "mistral_api_key": "",
    "mistral_model": "",
    "qwen_api_key": "",
    "qwen_model": "",
    "kimi_api_key": "",
    "kimi_model": "",
    "anthropic_api_key": "",
    "model": "claude-opus-5-5",
    "effort": "low",
    "reply_mode": "all",  # all | questions
    # AI dự phòng nhiều tầng: bật thì thử lần lượt các tầng đang tích; tầng lỗi tạm bỏ qua N phút
    "ai_fallback": False,
    "ai_tiers": [{"p": "builtin", "on": True}, {"p": "gemini", "on": True}, {"p": "openai", "on": True},
                 {"p": "claude", "on": True}, {"p": "compat", "on": True}]
                + [{"p": p, "on": True} for p in ("deepseek", "groq", "openrouter", "xai", "mistral", "qwen", "kimi")],
    "ai_tier_cooldown_min": 10,
    "ai_model_reply": "",  # model riêng cho trả lời bình luận (áp cho tầng cùng hãng; trống = theo tầng)
    "ai_model_script": "",  # model riêng cho viết kịch bản
    "max_reply_chars": 220,
    "reply_language": "vi",  # vi | auto (theo khách) | en | zh | fr | th | id | ko | ja — ngôn ngữ avatar nói
    "ui_theme": "dark",  # dark | light
    "foreign_voice": "",  # giọng đọc câu không phải tiếng Việt ("" = giọng chính)
    # Khách quen
    "welcome_back": True,
    "welcome_back_template": "Chào {name} quay lại với shop nha, lâu quá không gặp!",
    "welcome_buyer_template": "Chào {name} quay lại nha! Lần trước {name} lấy {last} đó, hôm nay shop còn nhiều mẫu mới lắm nè!",
    # Hàng đợi
    "cooldown_sec": 2,
    "max_queue": 15,
    "blocked_words": "",
    # Giọng đọc
    "tts_enabled": True,
    "voice": "vieneu:Ngọc Huyền",
    "voice2": "",  # giọng người phụ live (Live đôi)
    # Từ thay thế trước khi đọc: [{from, to, note, on}] — sửa cách đọc, né từ bị sàn hạn chế
    "voice_pitch": 0,  # cao độ giọng chính (Hz, -40..+40) — thiết kế giọng theo giới tính/tuổi
    "voice2_pitch": 0,  # cao độ giọng người phụ live
    "tts_replacements": [],
    "voice_designs": [],  # giọng tự thiết kế: {name, voice, pitch, rate, gender, age, tone, style}
    # Luật nội dung (app/policy.py)
    "live_platform": "tiktok",  # tiktok | shopee | facebook — tên sàn cho biến {san}; mỗi sàn giữ dữ liệu riêng
    "platform_data": {},  # {sàn: {khóa trong PLATFORM_KEYS: giá trị}} của các sàn KHÔNG đang chọn
    "banned_terms": [],  # [{term, better}] — loại tự suy: đổi chữ / gợi ý cho AI / tránh hẳn
    "content_rules": "",  # nguyên tắc viết kịch bản & điều không được nói (mỗi dòng một điều)
    "reply_offtopic_guide": "Đáp vui vẻ, ngắn gọn, cảm ơn khách rồi mời xem sản phẩm đang giới thiệu.",
    "reply_unknown_guide": "Mời khách nhắn tin cho shop hoặc bấm vào giỏ hàng để xem chi tiết; hỏi giá thì mời bấm giỏ hàng.",
    "rate": 0,  # phần trăm, -50..+50
    "volume": 100,
    "read_comment_before_reply": False,
    "voice_port": 17892,  # dịch vụ giọng offline (VieNeu)
    # Kịch bản tự làm mới: AI viết đoạn mới, dựng sẵn, phát lần lượt; máy yếu phát lại đoạn cũ khi chưa kịp
    "settings_rev": 1,
    "program_enabled": True,
    "program_duo": False,  # Live đôi: AI viết hội thoại host (giọng chính) + phụ live (voice2)
    "duo_call_host": "chị",  # người phụ gọi người dẫn là: chị / anh / "" (không xưng hô)
    "duo_greets": True,  # người phụ chào người vào / cảm ơn follow, quà, chốt đơn thay người dẫn
    "duo_read_comments": "alternate",  # người phụ đọc bình luận trước khi người dẫn trả lời: always / alternate / off
    "duo_deal_min": 0,  # người phụ "xin deal" mỗi N phút (0 = tắt), người dẫn đáp bằng ưu đãi có thật
    "duo_real_coupon": False,  # giỏ có mã giảm thật (người dẫn nhắc lấy mã; vẫn không tự bịa ưu đãi)
    # Trong lúc live
    "time_announce_min": 0,  # đọc giờ hiện tại mỗi N phút (0 = tắt)
    "join_thanks_min": 0,  # gom tên người mới vào, cứ N phút cảm ơn 2 người gần nhất (0 = chào từng người)
    "ignore_users": "",  # bỏ qua bình luận của các nick này (cách nhau dấu phẩy)
    "product_video_enabled": True,  # chiếu video sản phẩm che avatar trên overlay
    # Đồng hồ trên overlay
    "clock_enabled": False,
    "clock_style": "classic",  # classic | neon | minimal
    "clock_size": "m",  # s | m | l
    "clock_align": "left",  # left | center | right  # mặc định mọi máy: đi kịch bản dựng sẵn trước
    "program_refresh_min": 2,  # bắt đầu viết đoạn tiếp khi nội dung mới còn ≤ X phút (tối thiểu 2)
    "program_segment_sec": 120,  # độ dài mỗi đoạn kịch bản (giây)
    "program_keep": 6,  # số đoạn giữ lại mỗi sản phẩm (dọn đoạn cũ để không đầy ổ cứng)
    "avatar_chin": 0.0,  # chỉnh cằm avatar (-0.15..0.15): + dài/hạ cằm, − ngắn/nâng cằm; áp ngay cho câu dựng mới
    "avatar_meta": {},  # {đường dẫn video: {name, created}} — tên hiển thị trong thư viện avatar
    "avatar_videos": [],  # nhiều video của người dẫn (đổi trang phục/góc quay) để xoay vòng
    "avatar_rotate": "off",  # off | time | product — đổi video theo thời gian hoặc khi chuyển sản phẩm
    "avatar_rotate_min": 20,
    "avatar_sharp": 1.0,  # làm nét miệng avatar (Real-ESRGAN): 0 = tắt, 1 = nét nhất (chậm hơn ~20%)
    "avatar_gen_fps": 0,  # tốc độ dựng avatar đo được lần gần nhất (để xếp hạng cấu hình máy)
    # Thiết bị phát (tên thiết bị; "" = mặc định của Windows)
    "output_main": "",
    "output_monitor": "",
    # Hiệu ứng âm thanh
    "sfx_enabled": True,
    "sfx_volume": 70,
    "sfx_gift": "ting",
    "sfx_gift_big": "applause",
    "big_gift_diamonds": 99,
    "sfx_follow": "pop",
    "sfx_order": "kaching",
    # Chốt đơn qua bình luận
    "order_keywords": "đã đặt, đặt rồi, chốt đơn, chốt 1, lấy 1, mua 1, đã chốt",
    "thank_orders": True,
    "order_template": "Cảm ơn {name} đã chốt đơn nha, shop lên đơn liền cho bạn!",
    # Tương tác
    "thank_gifts": True,
    "thank_follows": True,
    "welcome_joins": False,
    "gift_template": "Cảm ơn {name} đã tặng {gift} nha, thương lắm luôn!",
    "follow_template": "Cảm ơn {name} đã follow kênh nha!",
    "join_template": "Chào mừng {name} vào live nha!",
    # Live tự động (đọc kịch bản khi không có bình luận)
    "auto_gap_sec": 6,  # im lặng bao lâu thì đọc câu kịch bản tiếp theo
    "auto_ai_rewrite": False,  # AI diễn đạt lại câu kịch bản để đỡ lặp
    "general_lines": [],  # câu chung, dùng {product} cho sản phẩm đang ghim
    "general_every": 3,  # cứ N câu sản phẩm thì chen 1 câu chung
    "rotation_enabled": True,  # tự chuyển sản phẩm ghim theo thời gian
    "default_pin_minutes": 5,
    # Kịch bản bán hàng
    "shop_name": "",
    "host_name": "",
    "persona": "Bạn là trợ lý bán hàng livestream thân thiện, nói chuyện tự nhiên, xưng 'shop' và gọi khách là 'bạn' hoặc tên của họ.",
    "shop_info": "",
    "products": [],  # [{name, price, desc, script, pin_minutes}] — sản phẩm của bộ đang dùng
    "product_sets": [],  # [{name, products}] nhiều bộ sản phẩm (mỗi nick/sàn một bộ)
    "product_set_idx": 0,
    "stock_low": 3,
    # Mồi tương tác: live vắng bình luận thì người dẫn hỏi khách một câu dễ trả lời
    "engage_on": False,
    "engage_quiet_sec": 90,  # bao lâu không có bình luận thì mồi
    "engage_gap_min": 3,  # tối thiểu giữa 2 lần mồi (phút)
    "engage_post": False,  # gõ luôn câu mồi vào khung chat bằng nick shop
    "engage_lines": [
        "Cả nhà đang xem live thả giúp shop một chữ \"có\" để shop biết mọi người nghe rõ không nha!",
        "Bạn nào thích {product} bình luận số 1, chưa ưng chỗ nào thì bình luận số 2 để shop tư vấn thêm nha!",
        "Cả nhà đang ở tỉnh nào, bình luận cho shop biết với nha!",
        "Bạn nào muốn xem cận cảnh {product} thì bình luận chữ \"xem\", shop cho xem liền!",
        "Cả nhà bình luận chiều cao cân nặng, shop tư vấn size chuẩn cho từng bạn nè!",
        "Cả nhà muốn shop lên mẫu nào tiếp theo, bình luận cho shop biết nha!",
    ],
    # Bình luận của shop: nick shop đăng nhập trong trình duyệt app tự gõ theo lịch (hiện đúng tên shop)
    "shop_posts_on": False,
    "shop_channels": {},  # {tiktok|shopee|facebook: True} kênh nào nick shop tự đăng bình luận (trống = trình duyệt chính)
    "shop_posts": [
        {"text": "🛒 Bấm giỏ hàng để xem giá và chọn mẫu nha cả nhà!", "every": 8, "on": True},
        {"text": "📌 Chốt đơn: bình luận tên sản phẩm + size, shop ghi đơn liền nha!", "every": 10, "on": True},
        {"text": "❤️ Theo dõi shop để không lỡ buổi live sau nha!", "every": 15, "on": False},
    ],  # còn ít hơn hoặc bằng số này thì báo "chỉ còn N"
    # Hỏi–đáp chung (mọi sản phẩm). Q&A riêng nằm trong từng sản phẩm: products[i].qa = [{q, a}]
    "qa_general": [],
    "qa_direct_min": 0.6,  # độ giống tối thiểu để đọc thẳng câu trả lời có sẵn (không gọi AI)
    "rules": [],  # [{keywords, answer}]
}


_config_dir: Path | None = None


def _config_base() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def _move_legacy(old: Path, new: Path) -> Path:
    """Đổi tên thư mục cũ sang tên mới (cùng ổ đĩa nên tức thì). Đang bị khóa thì dùng tạm thư mục cũ."""
    if new.exists() or not old.is_dir():
        return new
    try:
        old.rename(new)
        return new
    except OSError:
        return old


def _fix_paths(files, pairs) -> None:
    """Sửa đường dẫn tuyệt đối đã lưu (cài đặt, kịch bản...) sau khi đổi tên thư mục."""
    pairs = [(json.dumps(str(o))[1:-1], json.dumps(str(n))[1:-1]) for o, n in pairs] + \
            [(o.as_posix(), n.as_posix()) for o, n in pairs]
    for f in files:
        try:
            t = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        t2 = t
        for o, n in pairs:
            t2 = t2.replace(o, n)
        if t2 != t:
            try:
                f.write_text(t2, encoding="utf-8")
            except OSError:
                pass


def pack_home(kind: str) -> Path:
    """Thư mục gói cài riêng (kind = "Avatar" / "Voice"): ~/LiveMate-<kind>, còn bản cũ thì dùng ~/LivestreamAI-<kind>."""
    new = Path.home() / f"{APP_NAME}-{kind}"
    old = Path.home() / f"{LEGACY_NAME}-{kind}"
    return old if (not new.exists() and old.is_dir()) else new


def config_dir() -> Path:
    global _config_dir
    if _config_dir is not None:
        return _config_dir
    base = _config_base()
    d = _move_legacy(base / LEGACY_NAME, base / APP_NAME)
    d.mkdir(parents=True, exist_ok=True)
    moved = [(base / LEGACY_NAME, d)] if d.name == APP_NAME else []
    for kind in ("Avatar", "Voice"):  # gói avatar / giọng đọc cài riêng
        if not os.environ.get(f"{kind.upper()}_HOME"):
            old, new = Path.home() / f"{LEGACY_NAME}-{kind}", Path.home() / f"{APP_NAME}-{kind}"
            if not new.exists() and old.is_dir() and _move_legacy(old, new) == new:
                moved.append((old, new))
    if moved:
        _fix_paths([*d.glob("*.json"), *d.glob("video_check/*.json")], moved)
    _config_dir = d
    return d


# bản cũ dùng giọng Edge online -> đổi sang giọng offline gần nhất (Edge không được dùng để bán hàng)
EDGE_VOICE_MAP = {"vi-VN-HoaiMyNeural": "vieneu:Ngọc Huyền", "vi-VN-NamMinhNeural": "vieneu:Minh Quân"}


def _offline_voices(d: dict) -> None:
    def conv(v, default):
        v = str(v or "")
        return v if (not v or v.startswith("vieneu:")) else EDGE_VOICE_MAP.get(v, default)
    d["voice"] = conv(d.get("voice"), "vieneu:Ngọc Huyền") or "vieneu:Ngọc Huyền"
    d["voice2"] = conv(d.get("voice2"), "vieneu:Minh Quân")
    fv = str(d.get("foreign_voice") or "")
    d["foreign_voice"] = fv if fv.startswith("vieneu:") else ""
    for x in d.get("voice_designs") or []:
        if isinstance(x, dict):
            x["voice"] = conv(x.get("voice"), "vieneu:Ngọc Huyền")


class Settings:
    def __init__(self) -> None:
        self.path = config_dir() / "settings.json"
        self._lock = threading.Lock()
        self._data = copy.deepcopy(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        with self._lock:
            for k, v in saved.items():
                if k in DEFAULT_SETTINGS:
                    self._data[k] = v
            _offline_voices(self._data)
            if int(saved.get("settings_rev") or 0) < 1:  # bản cũ tắt kịch bản mặc định -> bật cho mọi máy
                self._data["program_enabled"] = True
                self._data["settings_rev"] = 1

    def save(self) -> None:
        with self._lock:
            text = json.dumps(self._data, ensure_ascii=False, indent=2)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)

    def all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def get(self, key: str):
        with self._lock:
            return copy.deepcopy(self._data.get(key, DEFAULT_SETTINGS.get(key)))

    def update(self, values: dict) -> dict:
        with self._lock:
            new_p = values.get("live_platform")
            old_p = self._data.get("live_platform") or "tiktok"
            if new_p and new_p != old_p:
                # đổi sàn: cất dữ liệu sàn cũ (giá trị đang gửi lên là của sàn cũ), nạp dữ liệu riêng của sàn mới
                pd = dict(self._data.get("platform_data") or {})
                cur = {k: copy.deepcopy(values.get(k, self._data.get(k))) for k in PLATFORM_KEYS}
                pd[old_p] = cur
                nxt = pd.pop(new_p, None)
                values = {k: v for k, v in values.items() if k not in PLATFORM_KEYS and k != "platform_data"}
                if nxt is None:  # lần đầu dùng sàn này: bắt đầu từ bản sao của sàn đang dùng
                    nxt = copy.deepcopy(cur)
                for k in PLATFORM_KEYS:
                    self._data[k] = copy.deepcopy(nxt.get(k, DEFAULT_SETTINGS.get(k)))
                self._data["platform_data"] = pd
            for k, v in values.items():
                if k in DEFAULT_SETTINGS and k != "platform_data":
                    self._data[k] = v
        self.save()
        return self.all()
