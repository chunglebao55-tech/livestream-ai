"""Đọc danh sách sản phẩm của giỏ live từ dữ liệu JSON mà chính trang sàn tải về (trong trình duyệt đã đăng nhập
của người bán). Không gọi API riêng của sàn: chỉ đọc những gì trang đã hiển thị cho người bán."""
from __future__ import annotations

import re
from urllib.parse import urlparse

TITLE_KEYS = ("product_name", "productName", "item_name", "itemName", "product_title", "productTitle", "title", "name")
ID_KEYS = ("product_id", "productId", "item_id", "itemId", "itemid", "product_id_str", "id_str", "id")
PRICE_KEYS = ("sale_price", "salePrice", "real_price", "realPrice", "display_price", "displayPrice", "format_price",
              "min_price", "minPrice", "price_min", "price", "price_info", "priceInfo", "sku_price", "original_price")
IMAGE_KEYS = ("cover", "cover_url", "coverUrl", "main_image", "mainImage", "image", "image_url", "imageUrl", "img",
              "images", "thumb", "thumbnail", "pic")
_NEST = ("product", "item", "product_info", "productInfo", "item_info", "itemInfo", "base_info", "baseInfo",
         "product_base", "productBase", "basic_info", "basicInfo", "goods", "spu")


def _get(d: dict, keys: tuple, depth: int = 2):
    """Giá trị của khóa đầu tiên tìm thấy (ở dict này hoặc dict con quen thuộc như product/item)."""
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    if depth > 0:
        for nk in _NEST:
            v = d.get(nk)
            if isinstance(v, dict):
                got = _get(v, keys, depth - 1)
                if got is not None:
                    return got
    return None


def _title(d: dict) -> str:
    v = _get(d, TITLE_KEYS)
    if isinstance(v, dict):
        v = v.get("text") or v.get("value") or ""
    v = " ".join(str(v or "").split())
    if len(v) < 4 or len(v) > 300 or v.startswith(("http://", "https://")):
        return ""
    if not re.search(r"[^\W\d_]", v):  # toàn số / ký hiệu -> không phải tên
        return ""
    return v


def _money(n: float) -> str:
    return f"{int(round(n)):,}".replace(",", ".") + "đ"


def _price(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dict):
        for k in ("format_price", "formatted", "display", "display_price", "sale_price_format", "price_str", "text"):
            if isinstance(v.get(k), str) and re.search(r"\d", v[k]):
                return v[k].strip()
        for k in ("sale_price", "min_price", "price", "real_price", "amount", "value", "min", "original_price"):
            if k in v and v[k] not in (None, ""):
                return _price(v[k])
        return ""
    if isinstance(v, list):
        return _price(v[0]) if v else ""
    if isinstance(v, bool):
        return ""
    if isinstance(v, (int, float)):
        n = float(v)
        if n <= 0:
            return ""
        if n >= 1e8 and n % 1000 == 0:  # Shopee lưu giá x100000
            n /= 100000
        return _money(n)
    s = str(v).strip()
    if not re.search(r"\d", s):
        return ""
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return _price(float(s))
    return s


def _image(v) -> str:
    if isinstance(v, str):
        if v.startswith("//"):
            return "https:" + v
        return v if v.startswith(("http://", "https://")) else ""
    if isinstance(v, list):
        for x in v:
            got = _image(x)
            if got:
                return got
        return ""
    if isinstance(v, dict):
        for k in ("url_list", "urlList", "url", "uri", "thumb_url_list", "src"):
            if k in v:
                got = _image(v[k])
                if got:
                    return got
    return ""


def _item(d: dict) -> dict | None:
    name = _title(d)
    if not name:
        return None
    pid = _get(d, ID_KEYS)
    pid = str(pid) if isinstance(pid, (str, int)) and not isinstance(pid, bool) else ""
    price = _price(_get(d, PRICE_KEYS))
    image = _image(_get(d, IMAGE_KEYS))
    if not pid and not price:
        return None
    return {"name": name, "platform_name": name, "price": price, "product_id": pid, "image": image}


def _lists(obj, path: str = "", depth: int = 0):
    """Mọi mảng gồm các dict trong cây JSON: (đường dẫn, mảng)."""
    if depth > 9:
        return
    if isinstance(obj, list):
        if obj and sum(isinstance(x, dict) for x in obj) >= max(1, len(obj) * 0.8):
            yield path, obj
        for i, x in enumerate(obj[:3]):  # mảng lồng mảng: chỉ dò vài phần tử đầu
            if isinstance(x, (dict, list)):
                yield from _lists(x, f"{path}[]", depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                yield from _lists(v, f"{path}.{k}", depth + 1)


def _hint(path: str) -> int:
    p = path.lower()
    if re.search(r"recommend|suggest|similar|feed|banner|comment|user|follow|gift|rank", p):
        return -3
    return 2 if re.search(r"product|item|goods|sku|cart|bag|showcase", p) else 0


def products_from_responses(responses: list[tuple[str, object]]) -> list[dict]:
    """responses: [(url, json)] theo thứ tự trang tải. Gom các mảng sản phẩm cùng nguồn (gồm cả trang 2, 3 khi cuộn),
    chọn nguồn giống giỏ hàng nhất, giữ đúng thứ tự trên trang."""
    groups: dict[tuple[str, str], list[dict]] = {}
    scores: dict[tuple[str, str], float] = {}
    for url, data in responses:
        upath = urlparse(url).path
        for jpath, arr in _lists(data):
            items = [it for it in (_item(x) for x in arr if isinstance(x, dict)) if it]
            if not items or len(items) < len(arr) * 0.6:
                continue
            key = (upath, jpath)
            groups.setdefault(key, []).extend(items)
            with_id = sum(1 for it in items if it["product_id"])
            with_price = sum(1 for it in items if it["price"])
            scores[key] = scores.get(key, 0) + len(items) + 0.5 * with_id + 0.5 * with_price + _hint(upath + jpath)
    if not groups:
        return []
    best = max(groups, key=lambda k: scores[k])
    out, seen = [], set()
    for it in groups[best]:
        k = it["product_id"] or it["name"].lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


def looks_like_login(url: str) -> bool:
    u = (url or "").lower()
    return any(x in u for x in ("/login", "passport", "/signin", "/account/login", "verify_center", "/buyer/login"))
