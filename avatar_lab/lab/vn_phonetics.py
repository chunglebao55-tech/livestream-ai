"""Tìm các thời điểm "phải khép môi / chu môi / răng chạm môi" từ lời thoại có mốc thời gian từng chữ.

Dùng cho bộ chấm điểm: biết chữ nào bắt đầu/kết thúc bằng b, p, m thì kiểm tra môi có khép kín đúng lúc không.
Quy tắc tiếng Việt (chữ viết -> âm):
  - phụ âm đầu b, m (và p trong từ mượn như "pin") -> môi-môi, khép kín ở đầu chữ; "ph" là âm môi-răng /f/.
  - phụ âm cuối m, p ("làm", "đẹp") -> khép kín ở cuối chữ.
  - phụ âm đầu v, ph -> môi dưới chạm răng trên.
  - nguyên âm o, ô, u (trừ "qu", "oa/oe" là bán âm) -> chu tròn môi; i, ê, e -> môi dàn ngang.
Tiếng Anh: xấp xỉ theo chữ viết (b/p/m đầu hoặc cuối, f/v đầu), đủ dùng làm phép thử.
"""
from __future__ import annotations

import re
import unicodedata

TONE_MARKS = {"̀", "́", "̃", "̉", "̣"}  # huyền, sắc, ngã, hỏi, nặng
VI_CHARS = set("ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ")


def strip_tones(word: str) -> str:
    """Bỏ dấu thanh nhưng giữ dấu mũ/móc/trăng: 'thường' -> 'thương', 'đẹp' -> 'đep'."""
    d = unicodedata.normalize("NFD", word)
    return unicodedata.normalize("NFC", "".join(c for c in d if c not in TONE_MARKS))


def is_vietnamese(text: str) -> bool:
    return any(c in VI_CHARS for c in text.lower())


def clean(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower())


def classify(word: str, lang: str = "vi") -> dict:
    """Trả về các đặc điểm khẩu hình của một chữ."""
    w = clean(word)
    out = {"bilabial_start": False, "bilabial_end": False, "labiodental": False, "rounded": False, "spread": False}
    if not w:
        return out
    if lang == "vi":
        base = strip_tones(w)
        out["bilabial_start"] = base[0] in "bm" or (base.startswith("p") and not base.startswith("ph"))
        out["bilabial_end"] = len(base) > 1 and base[-1] in "mp"
        out["labiodental"] = base.startswith("ph") or base.startswith("v")
        # phần vần (bỏ phụ âm đầu) để xét nguyên âm
        rhyme = re.sub(r"^(ngh|ng|nh|ch|gh|gi|kh|ph|qu|th|tr|[bcdđghklmnpqrstvx])", "", base)
        rhyme = re.sub(r"(ng|nh|ch|[cmnpt])$", "", rhyme)
        glide = rhyme.startswith(("oa", "oă", "oe", "uy", "uê", "uơ")) or base.startswith("qu")
        out["rounded"] = (not glide) and any(v in rhyme for v in ("o", "ô", "u")) and "ư" not in rhyme
        out["spread"] = (not out["rounded"]) and bool(rhyme) and all(c in "iêey" for c in rhyme) and any(c in "iêe" for c in rhyme)
    else:
        out["bilabial_start"] = w[0] in "bpm" and not w.startswith("ph")
        out["bilabial_end"] = len(w) > 1 and (w.endswith(("m", "p", "b")) and not w.endswith("mb"))
        out["labiodental"] = w[0] in "fv" or w.startswith("ph")
        out["rounded"] = bool(re.search(r"(oo|ou|ow|^who|^wh|^w)", w))
        out["spread"] = bool(re.search(r"(ee|ea|ie)", w)) and not out["rounded"]
    return out


def events_from_words(words: list[dict]) -> list[dict]:
    """words: [{"word", "start", "end"}] (giây). Trả về danh sách sự kiện khẩu hình cần kiểm tra.

    Cửa sổ thời gian: môi khép TRƯỚC khi bật âm một chút, nên đầu chữ xét [start-0.10, start+0.08],
    cuối chữ xét [end-0.12, end+0.05].
    """
    text = " ".join(w.get("word", "") for w in words)
    lang = "vi" if is_vietnamese(text) else "en"
    events = []
    for w in words:
        c = classify(w.get("word", ""), lang)
        s, e = float(w["start"]), float(w["end"])
        if c["bilabial_start"]:
            events.append({"type": "bilabial", "where": "đầu", "word": w["word"], "t0": s - 0.10, "t1": s + 0.08})
        if c["bilabial_end"]:
            events.append({"type": "bilabial", "where": "cuối", "word": w["word"], "t0": e - 0.12, "t1": e + 0.05})
        if c["labiodental"]:
            events.append({"type": "labiodental", "word": w["word"], "t0": s - 0.08, "t1": s + 0.08})
        if c["rounded"] or c["spread"]:
            mid = (s + e) / 2
            span = max(0.04, (e - s) * 0.25)
            events.append({"type": "rounded" if c["rounded"] else "spread", "word": w["word"], "t0": mid - span, "t1": mid + span})
    return events


if __name__ == "__main__":  # tự kiểm tra nhanh
    for wd in ["bạn", "mua", "đẹp", "làm", "phải", "về", "cho", "tốt", "uống", "quá", "hoa", "thích", "kê", "pin", "cũng", "xinh"]:
        print(wd, {k: v for k, v in classify(wd).items() if v})
