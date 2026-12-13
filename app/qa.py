"""Hỏi–đáp có sẵn (Q&A riêng sản phẩm + Q&A chung) và mã sản phẩm khách gõ ("mã 3", "sp3").

Khớp câu hỏi bằng độ trùng từ (đã bỏ dấu, viết thường) — không gọi AI, trả lời ngay khi đủ giống.
"""
from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path

STOP = {"shop", "oi", "a", "ah", "nha", "nhe", "vay", "the", "la", "co", "khong", "ko", "k", "cho", "em", "minh",
        "nay", "ni", "kia", "cai", "do", "day", "nay", "con",
        "chi", "anh", "ban", "voi", "di", "duoc", "dc", "j", "gi", "nao", "sao", "ak", "ha", "hả", "nhi", "luon"}


def fold(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t)


def _tokens(text: str) -> set[str]:
    return {w for w in fold(text).split() if w not in STOP}


def score(question: str, comment: str) -> float:
    """Tỉ lệ từ khóa của câu hỏi mẫu xuất hiện trong bình luận (0..1).

    Câu hỏi mẫu có thể ghi nhiều cách hỏi cách nhau dấu phẩy / chấm phẩy ("phí ship bao nhiêu, ship mấy ngày"):
    lấy điểm cao nhất giữa cả câu và từng cách hỏi."""
    parts = [p for p in re.split(r"[,;]", question or "") if p.strip()]
    best = _score1(question, comment)
    if len(parts) > 1:
        best = max([best] + [_score1(p, comment) for p in parts])
    return best


def _score1(question: str, comment: str) -> float:
    q, c = _tokens(question), _tokens(comment)
    if not q or not c:
        return 0.0
    hit = len(q & c)
    return hit / len(q) * min(1.0, hit / 2)  # cần ≥ 2 từ trùng mới được điểm cao


def best_match(comment: str, items: list[dict]) -> tuple[float, dict | None]:
    best = (0.0, None)
    for it in items or []:
        if not (it.get("q") and it.get("a")):
            continue
        sc = score(it["q"], comment)
        if sc > best[0]:
            best = (sc, it)
    return best


def top_matches(comment: str, items: list[dict], k: int = 6) -> list[dict]:
    ranked = sorted(((score(it.get("q", ""), comment), it) for it in items or [] if it.get("q") and it.get("a")),
                    key=lambda x: -x[0])
    return [it for sc, it in ranked[:k] if sc > 0]


def product_codes(p: dict, index: int) -> list[str]:
    """Mã khách có thể gõ: do người bán đặt + mặc định theo thứ tự (1, mã 1, sp1, số 1)."""
    codes = [c.strip() for c in re.split(r"[,;\n]", p.get("codes") or "") if c.strip()]
    n = index + 1
    return codes + [f"ma {n}", f"sp{n}", f"sp {n}", f"so {n}", f"san pham {n}", f"m{n}"]


def product_by_code(comment: str, products: list[dict]) -> dict | None:
    f = " " + fold(comment) + " "
    for i, p in enumerate(products):
        for c in product_codes(p, i):
            fc = fold(c).strip()
            if fc and re.search(rf"(?<![a-z0-9]){re.escape(fc)}(?![a-z0-9])", f):
                return p
    return None


_UNITS = r"(?:cai|chiec|bo|doi|sp|hop|san pham|ao|quan|goi|chai|lo|tui|cuon|set)"
_QTY_AFTER = re.compile(rf"^\W*(?:(?:sl|so luong)\s*:?\s*)?(?:x\s*(\d{{1,2}})(?![0-9])|(\d{{1,2}})\s*{_UNITS}(?![a-z]))")
_QTY_ANY = re.compile(rf"(?:^|\D)(\d{{1,2}})\s*{_UNITS}(?![a-z])")


def order_items(comment: str, products: list[dict]) -> list[tuple[dict, int]]:
    """Các món khách chốt theo mã trong một bình luận, kèm số lượng.
    'chốt mã 1 2 cái, sp3 x2' -> [(sp1, 2), (sp3, 2)]. Không nhắc mã nào -> []."""
    f = " " + fold(comment) + " "
    hits = []  # (start, end, product)
    for i, p in enumerate(products):
        for c in product_codes(p, i):
            fc = fold(c).strip()
            if not fc:
                continue
            for m in re.finditer(rf"(?<![a-z0-9]){re.escape(fc)}(?![a-z0-9])", f):
                hits.append((m.start(), m.end(), p))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    picked, last_end = [], -1
    for h in hits:  # bỏ các mã chồng lên nhau (vd 'sp 1' và 'sp1' cùng một chỗ)
        if h[0] >= last_end:
            picked.append(h)
            last_end = h[1]
    out: dict[int, list] = {}
    for k, (s, e, p) in enumerate(picked):
        seg = f[e:picked[k + 1][0] if k + 1 < len(picked) else len(f)]
        m = _QTY_AFTER.search(seg)
        if m:
            qty = int(m.group(1) or m.group(2))
        elif len(picked) == 1:  # một món: số lượng có thể ghi trước mã ('lấy 2 cái mã 1')
            m2 = _QTY_ANY.search(f[:s]) or _QTY_ANY.search(seg)
            qty = int(m2.group(1)) if m2 else 1
        else:
            qty = 1
        qty = min(20, max(1, qty))
        key = id(p)
        if key in out:
            out[key][1] = max(out[key][1], qty)  # gõ lặp mã thường là nhắc lại, không phải mua thêm
        else:
            out[key] = [p, qty]
    return [(p, min(20, q)) for p, q in out.values()]


def parse_qa_text(text: str) -> list[dict]:
    """Mỗi dòng 'câu hỏi | câu trả lời' (hoặc Tab, hoặc 'Hỏi: … / Đáp: …' trên 2 dòng)."""
    out, pending = [], None
    for raw in (text or "").splitlines():
        ln = raw.strip()
        if not ln:
            continue
        parts = re.split(r"\s*(?:\||\t)\s*", ln, maxsplit=1)
        if len(parts) == 2 and parts[0] and parts[1]:
            out.append({"q": parts[0], "a": parts[1]})
            pending = None
            continue
        m = re.match(r"^(hỏi|h|q|câu hỏi)\s*[:.]\s*(.+)$", ln, re.I)
        if m:
            pending = m.group(2)
            continue
        m = re.match(r"^(đáp|trả lời|a|tl)\s*[:.]\s*(.+)$", ln, re.I)
        if m and pending:
            out.append({"q": pending, "a": m.group(2)})
            pending = None
    return out


def read_document(path: str) -> str:
    """Đọc chữ từ .txt/.md/.csv hoặc .docx (không cần thư viện ngoài)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".docx":
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab/>", "\t", xml)
        text = re.sub(r"<[^>]+>", "", xml)
        import html
        return html.unescape(text)
    if ext == ".doc":
        raise RuntimeError("File .doc đời cũ chưa đọc được — mở bằng Word rồi lưu lại thành .docx hoặc .txt.")
    for enc in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return p.read_bytes().decode("utf-8", "ignore")
