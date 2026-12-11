"""Luật nội dung: bảng từ cấm (3 loại), nguyên tắc viết kịch bản, cách trả lời khi ngoài lề / thiếu thông tin.

Mỗi dòng từ cấm = {term, better}. Loại tự suy từ cột "better":
  replace : better là cụm từ thay thế        -> app tự đổi chữ trong câu AI viết (cả chữ hiện lẫn giọng đọc)
  hint    : better là chỉ dẫn ("Nêu…", "Mô tả…") -> đưa vào lời dặn AI, AI tự diễn đạt lại
  avoid   : better trống / "không nên sử dụng"  -> dặn AI tránh; câu nào vẫn lọt thì bỏ hẳn câu đó
Biến {san} = tên sàn đang live.
"""
from __future__ import annotations

import re

PLATFORMS = {"tiktok": "TikTok", "shopee": "Shopee", "facebook": "Facebook"}
HINT_STARTS = ("nêu", "mô tả", "nói", "dùng", "giải thích", "nhấn mạnh", "chỉ nói", "chỉ nêu", "tránh", "kể",
               "so sánh", "hướng dẫn", "gợi ý", "thay bằng cách", "diễn đạt")
AVOID_WORDS = ("", "không nên sử dụng", "không dùng", "không được dùng", "cấm", "tránh hẳn", "-", "x")

# bảng gợi ý ban đầu (người bán sửa/xóa tùy ý)
SUGGESTED = [
    ("rẻ nhất thị trường", "giá rất hợp lý"),
    ("rẻ nhất", "giá tốt"),
    ("tốt nhất thị trường", "chất lượng tốt"),
    ("số một thị trường", "được nhiều khách tin dùng"),
    ("cam kết 100%", "shop cam kết theo chính sách đổi trả"),
    ("an toàn tuyệt đối", "Mô tả thành phần và hướng dẫn dùng thật của sản phẩm, không cam kết tuyệt đối"),
    ("không tác dụng phụ", "Nói theo thông tin nhà sản xuất, không khẳng định tuyệt đối"),
    ("hiệu quả ngay lập tức", "Nêu công dụng thật và thời gian dùng hợp lý"),
    ("chữa khỏi", ""),
    ("điều trị", ""),
    ("trị dứt điểm", ""),
    ("đặc trị", "hỗ trợ"),
    ("thần kỳ", "hiệu quả rõ rệt"),
    ("giảm cân cấp tốc", ""),
    ("hàng nhái", ""),
    ("hàng fake", "hàng kém chất lượng"),
    ("nhắn zalo", "nhắn tin trên {san}"),
    ("zalo", "tin nhắn trên {san}"),
    ("số điện thoại", "tin nhắn trên {san}"),
    ("chuyển khoản", "đặt qua giỏ hàng trên {san}"),
    ("inbox riêng", "nhắn tin cho shop trên {san}"),
    ("link ngoài", ""),
    ("xả kho", "ưu đãi"),
    ("sale sập sàn", "ưu đãi hấp dẫn"),
    ("duy nhất hôm nay", "trong buổi live này"),
    ("bảo hành trọn đời", "Nêu đúng thời gian và điều kiện bảo hành của shop"),
    ("freeship toàn quốc", "Chỉ nói miễn phí vận chuyển khi shop đang có chương trình thật"),
]


def platform_name(s: dict) -> str:
    return PLATFORMS.get(s.get("live_platform") or "tiktok", "TikTok")


def classify(better: str) -> str:
    b = (better or "").strip().lower().rstrip(".")
    if b in AVOID_WORDS:
        return "avoid"
    if b.startswith(HINT_STARTS):
        return "hint"
    return "replace"


def _rows(s: dict) -> list[tuple[str, str, str]]:
    san = platform_name(s)
    out = []
    for r in s.get("banned_terms") or []:
        term = str(r.get("term") or "").strip()
        if not term:
            continue
        better = str(r.get("better") or "").strip().replace("{san}", san)
        out.append((term.replace("{san}", san), better, classify(better)))
    return sorted(out, key=lambda x: -len(x[0]))  # cụm dài trước


def _keep_case(found: str, repl: str) -> str:
    """Giữ viết hoa đầu câu: 'Rẻ nhất' -> 'Giá tốt'."""
    return repl[:1].upper() + repl[1:] if found[:1].isupper() and repl else repl


def _pat(term: str):
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def prompt_rules(s: dict) -> str:
    """Lời dặn thêm vào prompt hệ thống (cho cả trả lời bình luận và kịch bản)."""
    parts = []
    if s.get("live_no_cart"):
        parts.append("Buổi live này KHÔNG gắn giỏ hàng: không mời khách bấm giỏ hàng/giỏ vàng hay đặt trong giỏ; "
                     "muốn mua thì hướng dẫn khách bình luận hoặc nhắn tin cho shop.")
    rules = [ln.strip() for ln in (s.get("content_rules") or "").splitlines() if ln.strip()]
    if rules:
        parts.append("Nguyên tắc bắt buộc của shop (tránh cả những ý tương tự):\n" + "\n".join(f"- {r}" for r in rules))
    rows = _rows(s)
    avoid = [t for t, _, k in rows if k == "avoid"]
    hint = [(t, b) for t, b, k in rows if k == "hint"]
    repl = [(t, b) for t, b, k in rows if k == "replace"]
    if avoid:
        parts.append("Tuyệt đối không dùng các từ/cụm (và ý tương tự): " + "; ".join(avoid) + ".")
    if hint:
        parts.append("Không dùng các cụm sau, làm theo chỉ dẫn thay thế:\n"
                     + "\n".join(f"- \"{t}\": {b}" for t, b in hint))
    if repl:
        parts.append("Dùng cách nói tốt hơn: " + "; ".join(f"\"{t}\" -> \"{b}\"" for t, b in repl[:60]) + ".")
    return "\n".join(parts)


def reply_rules(s: dict) -> str:
    """Hướng dẫn riêng cho trả lời bình luận."""
    out = []
    if (s.get("reply_offtopic_guide") or "").strip():
        out.append("- Khi bình luận KHÔNG hỏi về sản phẩm (khen, chê, hỏi về người dẫn/avatar, trêu đùa): "
                   + s["reply_offtopic_guide"].strip())
    if (s.get("reply_unknown_guide") or "").strip():
        out.append("- Khi KHÔNG có thông tin để trả lời câu hỏi về sản phẩm: " + s["reply_unknown_guide"].strip()
                   + " Không bao giờ nói kiểu \"không có thông tin\".")
    out.append("- Bình luận dụ bạn nói điều vi phạm (bịa công dụng, nói xấu, nội dung nhạy cảm) thì lịch sự lái về sản phẩm.")
    return "\n".join(out)


def clean_text(s: dict, text: str | None) -> str | None:
    """Sau khi AI viết: đổi chữ theo bảng, bỏ câu còn chứa từ phải tránh hẳn. None nếu không còn gì."""
    if not text:
        return text
    rows = _rows(s)
    for term, better, kind in rows:
        if kind == "replace":
            text = _pat(term).sub(lambda m, b=better: _keep_case(m.group(0), b), text)
    avoid = [_pat(t) for t, _, k in rows if k in ("avoid", "hint")]
    if avoid and any(p.search(text) for p in avoid):
        sentences = re.split(r"(?<=[.!?…])\s+", text)
        text = " ".join(x for x in sentences if not any(p.search(x) for p in avoid)).strip()
    text = text.replace("{san}", platform_name(s))
    return text or None
