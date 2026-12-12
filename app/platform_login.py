"""Trang Đăng nhập: mỗi sàn 1 hồ sơ trình duyệt riêng của app (giữ đăng nhập), link đăng nhập / trang live."""
from __future__ import annotations

SHOPEE_DOMAINS = {"vn": "shopee.vn", "ph": "shopee.ph", "th": "shopee.co.th", "my": "shopee.com.my",
                  "id": "shopee.co.id", "sg": "shopee.sg", "tw": "shopee.tw", "br": "shopee.com.br"}


def account_of(plat: str) -> str:
    return f"plat_{plat}"


def domain_of(s: dict, plat: str) -> str:
    if plat == "shopee":
        return SHOPEE_DOMAINS.get(s.get("shopee_region") or "vn", "shopee.vn")
    return {"tiktok": "tiktok.com", "facebook": "facebook.com"}.get(plat, "")


def login_url(s: dict, plat: str) -> str:
    if plat == "shopee":
        return f"https://{domain_of(s, plat)}/buyer/login"
    return {"tiktok": "https://www.tiktok.com/login", "facebook": "https://www.facebook.com/login"}[plat]


def live_url(s: dict, plat: str) -> str:
    """Trang để live/quản lý live: người bán tự dán được (ô Trang live), không thì dùng trang mặc định."""
    own = ((s.get("live_urls") or {}).get(plat) or "").strip()
    if own:
        return own if own.startswith(("http://", "https://")) else "https://" + own
    if plat == "tiktok":
        name = ((s.get("login_info") or {}).get("tiktok") or {}).get("name") or (s.get("tiktok_username") or "")
        name = name.strip().lstrip("@")
        return f"https://www.tiktok.com/@{name}/live" if name else "https://www.tiktok.com/live"
    if plat == "shopee":
        return f"https://{domain_of(s, plat)}/"
    return "https://www.facebook.com/live/producer"


def cart_url(s: dict, plat: str) -> str:
    """Trang có danh sách sản phẩm của giỏ live (người bán tự dán được ở ô Link trang giỏ live)."""
    own = ((s.get("cart_urls") or {}).get(plat) or "").strip()
    if own:
        return own if own.startswith(("http://", "https://")) else "https://" + own
    if plat == "tiktok":  # Trình quản lý LIVE của TikTok Shop (giỏ hàng phiên live)
        return "https://shop.tiktok.com/streamer/live/product/dashboard"
    if plat == "shopee":  # Kênh Người Bán: danh sách sản phẩm của shop
        dom = domain_of(s, plat)
        return "https://banhang.shopee.vn/portal/product/list/all" if dom == "shopee.vn" \
            else f"https://seller.{dom}/portal/product/list/all"
    return ""
