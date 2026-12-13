"""Khách hàng: gom đơn chốt từ mọi buổi live đã lưu + nhãn shop tự đặt (VIP / bom hàng) và ghi chú."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .config import config_dir

TAGS = ("", "vip", "bom")
_lock = threading.Lock()


def key(name: str) -> str:
    return " ".join((name or "").split()).lower()


def _tags_path() -> Path:
    return config_dir() / "customers.json"


def load_tags() -> dict[str, dict]:
    try:
        data = json.loads(_tags_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def set_tag(name: str, tag: str, note: str) -> dict:
    k = key(name)
    if not k:
        return {"ok": False, "error": "Thiếu tên khách."}
    if tag not in TAGS:
        return {"ok": False, "error": "Nhãn không hợp lệ."}
    note = (note or "").strip()[:300]
    with _lock:
        tags = load_tags()
        if tag or note:
            tags[k] = {"name": " ".join(name.split()), "tag": tag, "note": note}
        else:
            tags.pop(k, None)
        p = _tags_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(tags, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    return {"ok": True}


def _reports(extra: dict | None = None, exclude: str = ""):
    d = config_dir() / "sessions"
    seen = {str(exclude)} if exclude else set()
    if extra:
        seen.add(str(extra.get("id")))
        yield extra
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        if p.stem in seen:
            continue
        try:
            yield json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue


def aggregate(current: dict | None = None, exclude: str = "") -> list[dict]:
    """Mỗi khách một dòng: số đơn, số món, các món đã mua, số buổi có mua, lần mua đầu/cuối, nhãn.

    current: báo cáo buổi đang chạy (mới hơn file đã lưu); exclude: id buổi bỏ qua."""
    people: dict[str, dict] = {}
    for rep in _reports(current, exclude):
        ts0 = int(rep.get("ts") or 0)
        sid = str(rep.get("id") or ts0)
        seen_orders = set()
        for o in rep.get("orders") or []:
            if o.get("platform") == "test":
                continue
            k = key(o.get("name", ""))
            if not k:
                continue
            c = people.setdefault(k, {"name": " ".join(o["name"].split()), "platforms": set(), "orders": 0,
                                      "items": 0, "products": {}, "sessions": set(), "first": 0, "last": 0,
                                      "last_product": "", "flags": 0})
            c["platforms"].add(o.get("platform") or "")
            # một bình luận chốt nhiều mã = 1 đơn, nhiều món
            oid = (sid, o.get("time"), o.get("text"), k)
            if oid not in seen_orders:
                seen_orders.add(oid)
                c["orders"] += 1
            qty = int(o.get("qty") or 1)
            c["items"] += qty
            if o.get("product"):
                c["products"][o["product"]] = c["products"].get(o["product"], 0) + qty
            c["sessions"].add(sid)
            if o.get("flag") == "bom":
                c["flags"] += 1
            if not c["first"] or ts0 < c["first"]:
                c["first"] = ts0
            if ts0 >= c["last"]:
                c["last"] = ts0
                if o.get("product"):
                    c["last_product"] = o["product"]
    tags = load_tags()
    for k, t in tags.items():
        c = people.setdefault(k, {"name": t.get("name") or k, "platforms": set(), "orders": 0, "items": 0,
                                  "products": {}, "sessions": set(), "first": 0, "last": 0, "last_product": "",
                                  "flags": 0})
        c["tag"], c["note"] = t.get("tag", ""), t.get("note", "")
    out = []
    for k, c in people.items():
        out.append({
            "key": k, "name": c["name"], "platforms": sorted(p for p in c["platforms"] if p),
            "orders": c["orders"], "items": c["items"], "sessions": len(c["sessions"]),
            "first": c["first"], "last": c["last"], "last_product": c["last_product"],
            "products": sorted(c["products"].items(), key=lambda kv: kv[1], reverse=True),
            "tag": c.get("tag", ""), "note": c.get("note", ""),
        })
    out.sort(key=lambda c: (c["orders"], c["last"]), reverse=True)
    return out


def index(exclude: str = "") -> dict[str, dict]:
    """Bảng tra nhanh trong lúc live: tên (đã chuẩn hóa) -> {orders, last_product, tag, note}.

    exclude: id buổi đang chạy, để khách vừa chốt trong buổi này không bị chào như khách cũ."""
    return {c["key"]: {"orders": c["orders"], "last_product": c["last_product"], "tag": c["tag"], "note": c["note"]}
            for c in aggregate(exclude=exclude)}
