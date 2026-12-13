"""Lưu báo cáo từng buổi live (một file JSON mỗi buổi) để xem lại và so sánh."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .config import config_dir

KEEP = 300  # giữ tối đa bấy nhiêu buổi gần nhất


def _dir() -> Path:
    d = config_dir() / "sessions"
    d.mkdir(exist_ok=True)
    return d


def _path(sid: str) -> Path | None:
    sid = str(sid)
    if not sid.isdigit():
        return None
    return _dir() / f"{sid}.json"


def save(report: dict) -> None:
    p = _path(report.get("id", ""))
    if not p:
        return
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        return
    files = sorted(_dir().glob("*.json"))
    for old in files[:-KEEP]:
        old.unlink(missing_ok=True)


def load(sid: str) -> dict | None:
    p = _path(sid)
    if not p or not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def delete(sid: str) -> bool:
    p = _path(sid)
    if not p or not p.exists():
        return False
    p.unlink()
    return True


def summaries() -> list[dict]:
    """Danh sách gọn (mới nhất trước) cho trang Lịch sử live."""
    out = []
    for p in sorted(_dir().glob("*.json"), reverse=True):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        st = r.get("stats") or {}
        out.append({
            "id": r.get("id") or p.stem, "started": r.get("started", ""), "ts": r.get("ts", 0),
            "platform": r.get("platform", ""), "duration_min": r.get("duration_min", 0),
            "comments": st.get("comments", 0), "replies": st.get("replies", 0), "orders": st.get("orders", 0),
            "gifts": st.get("gifts", 0), "follows": st.get("follows", 0),
            "peak_viewers": r.get("peak_viewers", 0), "unique_commenters": r.get("unique_commenters", 0),
            "top_product": (r.get("orders_by_product") or [["", 0]])[0][0],
        })
    return out
