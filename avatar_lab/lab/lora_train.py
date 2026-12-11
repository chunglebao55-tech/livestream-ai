"""Train nhẹ (LoRA) MuseTalk 1.5 cho RIÊNG một người — chạy được trên card 6GB (RTX 3050).

Khác fine-tune đầy đủ (lab.finetune, cần ≥ 16–24GB): giữ nguyên trọng số gốc (đông cứng, bf16), chỉ học thêm các ma
trận hạng thấp ở lớp chú ý (attention, gồm cả lớp nghe tiếng) + feed-forward -> vài chục MB tham số, ~2–3GB VRAM.

Dữ liệu = video đã chuẩn bị làm avatar (latents.pt: [nửa trên che | ảnh đầy đủ] từng khung) + tiếng của chính video.
Mỗi mẫu giống cách MuseTalk train gốc: đầu vào = nửa trên khung j + ẢNH THAM CHIẾU LÀ KHUNG KHÁC (để mô hình không chép
miệng từ ảnh tham chiếu mà phải nghe tiếng), tiếng quanh khung j -> đích = latent khung j thật.
Giữ riêng đoạn cuối video (không train) để chấm: chỉ lưu bản tốt hơn mô hình gốc trên đoạn đó.

  python -m lab.lora_train --video inputs/co_gai_1.mp4 --out runs/co_gai_lora
Kết quả: <out>/best_unet.pth (đã gộp LoRA, dùng như mô hình train riêng: --unet / ô "Mô hình đã train riêng" trong app)
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
from pathlib import Path

import numpy as np

from .evaluate import find_ffmpeg
from .render import Avatar, enter_musetalk

TARGET_SUFFIXES = ("to_q", "to_k", "to_v", "to_out.0", "ff.net.0.proj", "ff.net.2")


def build_lora(torch, unet, rank: int, alpha: float):
    nn = torch.nn

    class LoRALinear(nn.Module):
        def __init__(self, base: nn.Linear):
            super().__init__()
            self.base = base
            self.down = nn.Linear(base.in_features, rank, bias=False)
            self.up = nn.Linear(rank, base.out_features, bias=False)
            nn.init.kaiming_uniform_(self.down.weight, a=math.sqrt(5))
            nn.init.zeros_(self.up.weight)
            self.scale = alpha / rank
            self.on = True

        def forward(self, x, *a, **k):
            y = self.base(x)
            if self.on:
                y = y + (self.up(self.down(x.float())) * self.scale).to(y.dtype)
            return y

    layers = {}
    for name, mod in list(unet.named_modules()):
        for suf in TARGET_SUFFIXES:
            if name.endswith("." + suf) and isinstance(mod, nn.Linear):
                parent = unet.get_submodule(name.rsplit(".", 1)[0])
                lo = LoRALinear(mod).to(mod.weight.device)
                setattr(parent, name.rsplit(".", 1)[1], lo) if not name.rsplit(".", 1)[1].isdigit() \
                    else parent.__setitem__(int(name.rsplit(".", 1)[1]), lo)
                layers[name] = lo
    return layers


GAME_EXES = ("fczf", "fifazf", "fconline", "fc online")


def game_running() -> bool:
    """Đang chơi FC ONLINE -> nhường card (không train)."""
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.lower()
    except Exception:  # noqa: BLE001
        return False
    return any(g in out for g in GAME_EXES)


def mouth_weight(torch, device):
    """Trọng số lỗi trên latent 32x32: nửa trên gần như không tính (đã có ảnh thật), vùng miệng/cằm tính nặng."""
    w = torch.full((1, 1, 32, 32), 0.1, device=device)
    w[..., 16:, :] = 1.0
    w[..., 19:30, 7:25] = 3.0
    return w / w.mean()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--bs", type=int, default=8)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--holdout-sec", type=float, default=4.0)
    ap.add_argument("--eval-every", type=int, default=100)
    ap.add_argument("--min-gap", type=int, default=5, help="ảnh tham chiếu cách khung đích ít nhất N khung")
    args = ap.parse_args(argv)
    video = str(Path(args.video).resolve())
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    enter_musetalk()
    import torch
    from diffusers import UNet2DConditionModel
    from transformers import WhisperModel
    from musetalk.models.unet import PositionalEncoding
    from musetalk.utils.audio_processor import AudioProcessor

    dev = torch.device("cuda")
    av = Avatar(video)
    if not av.ready:
        raise SystemExit("Video chưa chuẩn bị làm avatar — bật avatar với video này 1 lần trước.")
    av.load()
    lat = av.latents.float()  # (n, 8, 32, 32)

    # ---- tiếng -> đặc trưng whisper theo từng khung (giống lúc dựng) ----
    wav = out / "audio16k.wav"
    if not wav.exists():
        subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-i", video, "-ac", "1", "-ar", "16000", str(wav)], check=True)
    ap_ = AudioProcessor(feature_extractor_path="models/whisper")
    whisper = WhisperModel.from_pretrained("models/whisper").to(dev, torch.float16).eval()
    with torch.no_grad():
        feats, length = ap_.get_audio_feature(str(wav))
        chunks = ap_.get_whisper_chunk(feats, dev, torch.float16, whisper, length, fps=25,
                                       audio_padding_length_left=2, audio_padding_length_right=2)
        pe = PositionalEncoding(d_model=384).to(dev, torch.float16)
        aud = pe(chunks.to(dev, torch.float16)).to(torch.bfloat16)
    del whisper
    torch.cuda.empty_cache()
    n = min(len(aud), av.n)
    hold = int(round(args.holdout_sec * 25))
    n_tr = n - hold
    print(f"Khung: {n} (train {n_tr}, giữ lại chấm {hold})", flush=True)

    # ---- UNet đông cứng bf16 + LoRA ----
    cfg = json.loads(Path("models/musetalkV15/musetalk.json").read_text())
    unet = UNet2DConditionModel(**cfg)
    base_sd = torch.load("models/musetalkV15/unet.pth", map_location="cpu")
    unet.load_state_dict(base_sd)
    unet = unet.to(dev, torch.bfloat16)
    unet.requires_grad_(False)
    layers = build_lora(torch, unet, args.rank, alpha=args.rank)
    params = [p for lo in layers.values() for p in (lo.down.weight, lo.up.weight)]
    for p in params:
        p.data = p.data.float()
        p.requires_grad_(True)
    print(f"LoRA: {len(layers)} lớp, {sum(p.numel() for p in params) / 1e6:.1f}M tham số", flush=True)
    unet.enable_gradient_checkpointing()
    unet.train()
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 50))
    W = mouth_weight(torch, dev)
    t0 = torch.zeros(1, device=dev, dtype=torch.long)
    lat_d = lat.to(dev)

    def batch(idx, refs):
        x = torch.cat([lat_d[idx, :4], lat_d[refs, 4:]], 1).to(torch.bfloat16)
        return x, aud[idx], lat_d[idx, 4:]

    def set_on(v):
        for lo in layers.values():
            lo.on = v

    # đoạn chấm cố định: mỗi khung giữ lại + 2 ảnh tham chiếu khác (1 trong đoạn giữ lại, 1 từ phần train)
    rng = np.random.default_rng(0)
    ev_idx, ev_ref = [], []
    for j in range(n_tr, n):
        far = [r for r in range(n_tr, n) if abs(r - j) >= args.min_gap]
        ev_idx += [j, j]
        ev_ref += [int(rng.choice(far)), int(rng.integers(0, n_tr))]
    ev_idx, ev_ref = np.array(ev_idx), np.array(ev_ref)

    @torch.no_grad()
    def evaluate():
        unet.eval()
        tot = 0.0
        for s in range(0, len(ev_idx), 16):
            x, a, y = batch(ev_idx[s:s + 16], ev_ref[s:s + 16])
            p = unet(x, t0, encoder_hidden_states=a).sample.float()
            tot += float(((p - y).abs() * W).mean()) * len(x)
        unet.train()
        return tot / len(ev_idx)

    set_on(False)
    base_loss = evaluate()
    set_on(True)
    print(f"Mô hình gốc trên đoạn giữ lại: {base_loss:.4f}", flush=True)
    hist = [{"step": 0, "holdout": base_loss}]
    best = (base_loss, 0)
    t_start = time.time()
    run_loss = 0.0
    for step in range(1, args.steps + 1):
        if step % 25 == 1 and game_running():
            print("Đang chơi game -> tạm dừng train, nhường card...", flush=True)
            while game_running():
                time.sleep(30)
            print("Game đã tắt -> train tiếp.", flush=True)
        idx = rng.integers(0, n_tr, args.bs)
        refs = np.array([int(rng.choice([r for r in range(n_tr) if abs(r - j) >= args.min_gap])) for j in idx])
        x, a, y = batch(idx, refs)
        p = unet(x, t0, encoder_hidden_states=a).sample.float()
        loss = ((p - y).abs() * W).mean()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step()
        sched.step()
        run_loss += float(loss)
        if step % args.eval_every == 0:
            hl = evaluate()
            tr = run_loss / args.eval_every
            run_loss = 0.0
            hist.append({"step": step, "train": tr, "holdout": hl})
            mark = ""
            if hl < best[0]:
                best = (hl, step)
                torch.save({k: (lo.down.weight.detach().cpu(), lo.up.weight.detach().cpu(), lo.scale)
                            for k, lo in layers.items()}, out / "best_lora.pt")
                mark = " *"
            el = time.time() - t_start
            print(f"bước {step}/{args.steps}  train {tr:.4f}  giữ lại {hl:.4f} (gốc {base_loss:.4f}){mark}  "
                  f"{el / 60:.1f} phút, VRAM đỉnh {torch.cuda.max_memory_allocated() / 2**30:.1f}GB", flush=True)
            (out / "history.json").write_text(json.dumps(hist), encoding="utf-8")

    res = {"base_holdout": base_loss, "best_holdout": best[0], "best_step": best[1], "frames_train": n_tr,
           "frames_holdout": hold, "rank": args.rank, "lr": args.lr, "steps": args.steps}
    if best[1] == 0:
        print("LoRA không tốt hơn mô hình gốc trên đoạn giữ lại -> không tạo best_unet.pth", flush=True)
    else:
        lo_sd = torch.load(out / "best_lora.pt")
        merged = {}
        for k, v in base_sd.items():
            merged[k] = v
        for name, (d, u, sc) in lo_sd.items():
            key = name + ".weight"
            merged[key] = (base_sd[key].float() + sc * (u.float() @ d.float())).to(base_sd[key].dtype)
        merged = {k: v.half() if v.is_floating_point() else v for k, v in merged.items()}
        torch.save(merged, out / "best_unet.pth")
        print(f"Đã lưu {out / 'best_unet.pth'} (bước {best[1]}, lỗi giữ lại {best[0]:.4f} so với gốc {base_loss:.4f}, "
              f"giảm {100 * (1 - best[0] / base_loss):.1f}%)", flush=True)
    (out / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
