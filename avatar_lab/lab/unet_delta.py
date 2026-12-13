"""Mô hình train riêng dạng GỌN: chỉ lưu phần khác so với MuseTalk 1.5 gốc (để gửi cho khách thay vì 1,7–3,4GB).

Mỗi lớp đã thay đổi được lưu:
  - ma trận 2D đổi ít chiều (LoRA, hoặc fine-tune mà thay đổi có hạng thấp): 2 thừa số A·B (fp16)
  - còn lại: nguyên phần chênh (fp16)
Lớp không đổi thì bỏ. Khi dùng: trọng số = gốc + phần chênh (render.Renderer tự nhận file .safetensors loại này).

  python -m lab.unet_delta make --trained runs/x/best_unet.pth --out x.safetensors
  python -m lab.unet_delta check --trained runs/x/best_unet.pth --delta x.safetensors
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

FORMAT = "livemate-unet-delta"
BASE_REL = "models/musetalkV15/unet.pth"


def is_delta(path: str | Path) -> bool:
    p = Path(path)
    if p.suffix.lower() != ".safetensors" or not p.exists():
        return False
    from safetensors import safe_open
    with safe_open(str(p), "pt") as f:
        return (f.metadata() or {}).get("format") == FORMAT


def _base_path(base: str | None) -> Path:
    if base:
        return Path(base)
    from .render import musetalk_dir
    return Path(musetalk_dir()) / BASE_REL


def make(trained: str, out: str, base: str | None = None, tol: float = 0.01, max_rank: int = 256) -> dict:
    """tol: sai số tương đối cho phép khi rút gọn một lớp về hạng thấp (so với chính phần thay đổi của lớp đó)."""
    import torch
    from safetensors.torch import save_file
    b = torch.load(str(_base_path(base)), map_location="cpu")
    t = torch.load(str(trained), map_location="cpu")
    if set(b) != set(t):
        raise SystemExit("File train không cùng cấu trúc với MuseTalk 1.5 gốc.")
    tensors, stats = {}, {"same": 0, "lowrank": 0, "full": 0}
    for k, tv in t.items():
        bv = b[k]
        if not tv.is_floating_point() or torch.equal(tv, bv.to(tv.dtype)):
            stats["same"] += 1
            continue
        d = tv.float() - bv.float()
        if d.ndim == 2 and min(d.shape) >= 64:
            dev = "cpu"  # không giành card (có thể đang chơi game / đang live)
            U, S, Vh = torch.linalg.svd(d.to(dev), full_matrices=False)
            e = S.pow(2).flip(0).cumsum(0).flip(0)  # e[r] = năng lượng bỏ đi nếu giữ r thành phần đầu
            tot = float(e[0])
            # nhiễu làm tròn fp16 (lúc chạy thật dùng fp16): sai số dưới mức này không phân biệt được
            floor = float(((tv.float().abs() * 2.0 ** -11).pow(2) / 3).sum())
            ok = (e <= (tol ** 2) * tot + floor).nonzero()
            r = int(ok[0]) if len(ok) else len(S)
            r = max(r, 1)
            if r <= max_rank and r * sum(d.shape) < d.numel() // 2:
                tensors[k + "@@A"] = (U[:, :r] * S[:r]).half().cpu().contiguous()
                tensors[k + "@@B"] = Vh[:r].half().cpu().contiguous()
                stats["lowrank"] += 1
                continue
        tensors[k + "@@D"] = d.half().contiguous()
        stats["full"] += 1
    meta = {"format": FORMAT, "version": "1", "base": "MuseTalk-1.5", "stats": json.dumps(stats)}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    save_file(tensors, str(out), metadata=meta)
    stats["mb"] = round(Path(out).stat().st_size / 2 ** 20, 1)
    return stats


def load_state(delta: str, base: str | None = None) -> dict:
    """Trọng số đầy đủ (fp32) = gốc + phần chênh."""
    import torch
    from safetensors import safe_open
    sd = torch.load(str(_base_path(base)), map_location="cpu")
    with safe_open(str(delta), "pt") as f:
        if (f.metadata() or {}).get("format") != FORMAT:
            raise ValueError("Không phải file mô hình train riêng của LiveMate.")
        keys = set(f.keys())
        for name in keys:
            k, kind = name.rsplit("@@", 1)
            if k not in sd:
                raise ValueError(f"Lớp lạ trong file train riêng: {k}")
            if kind == "D":
                sd[k] = (sd[k].float() + f.get_tensor(name).float()).to(sd[k].dtype)
            elif kind == "A":
                a, bb = f.get_tensor(name).float(), f.get_tensor(k + "@@B").float()
                sd[k] = (sd[k].float() + a @ bb).to(sd[k].dtype)
    return sd


def check(trained: str, delta: str, base: str | None = None) -> dict:
    """So trọng số dựng lại với file train (ở fp16 — độ chính xác lúc chạy thật)."""
    import torch
    t = torch.load(str(trained), map_location="cpu")
    r = load_state(delta, base)
    worst, num, den = 0.0, 0.0, 0.0
    b = torch.load(str(_base_path(base)), map_location="cpu")
    for k, tv in t.items():
        if not tv.is_floating_point():
            continue
        diff = (r[k].half().float() - tv.half().float())
        chg = (tv.float() - b[k].float())
        num += float(diff.pow(2).sum())
        den += float(chg.pow(2).sum())
        worst = max(worst, float(diff.abs().max()))
    return {"rel_err": (num / den) ** 0.5 if den else 0.0, "max_abs": worst}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["make", "check"])
    ap.add_argument("--trained", required=True)
    ap.add_argument("--out")
    ap.add_argument("--delta")
    ap.add_argument("--base")
    ap.add_argument("--tol", type=float, default=0.01)
    a = ap.parse_args()
    if a.cmd == "make":
        print(json.dumps(make(a.trained, a.out, a.base, a.tol), ensure_ascii=False))
    else:
        print(json.dumps(check(a.trained, a.delta, a.base), ensure_ascii=False))


if __name__ == "__main__":
    main()
