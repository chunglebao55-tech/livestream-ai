"""Fine-tune MuseTalk 1.5 cho RIÊNG một người từ 1–3 phút video (khuôn mặt, răng, cách mở miệng của người đó).

Quy trình (chạy trên máy thuê GPU Linux, xem cloud/README):
  python -m lab.finetune prepare --video quay_mau.mp4 --work runs/chung     # tách clip, dò mặt, giữ lại đoạn kiểm tra
  python -m lab.finetune train   --work runs/chung                          # giai đoạn A (từng khung) + B (16 khung + SyncNet)
  python -m lab.finetune select  --work runs/chung                          # chấm từng checkpoint trên đoạn giữ lại, chọn bản tốt nhất
  python -m lab.finetune all     --video quay_mau.mp4 --work runs/chung     # cả 3 bước

Kết quả: runs/chung/best_unet.pth (+ select.json) -> chép về máy, dùng: python -m lab.render --unet best_unet.pth ...

Vì sao 2 giai đoạn (theo cách MuseTalk huấn luyện gốc, chỉnh cho dữ liệu 1 người, 1 phút):
  A. Từng khung (n_sample_frames=1): học màu da, răng, vân môi của người này. L1 + VGG(perceptual) + GAN mặt + GAN miệng.
  B. Chuỗi 16 khung + SyncNet loss: ép khép môi đúng lúc (b/p/m), mở/đóng mượt. LR nhỏ hơn để không phá kết quả A.
  Chống học thuộc (overfit): giữ riêng đoạn cuối video (không train), chấm mỗi checkpoint trên đoạn đó bằng chính
  tiếng của nó -> so khung-với-khung với video thật; chỉ nhận checkpoint TỐT HƠN mô hình gốc.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from .evaluate import find_ffmpeg
from .render import enter_musetalk, gauss_smooth, musetalk_dir

LAB_DIR = Path(__file__).resolve().parent

# --------- cấu hình theo VRAM (ước tính; tự hạ cấu hình nếu tràn bộ nhớ) ---------
# MuseTalk gốc (8×H20, fp32): stage1 batch 8 ~32GB, stage2 batch 1×16 khung ~54GB.
PROFILES = [
    {"name": "80GB (A100/H100 80G)", "min_gb": 70, "a_bs": 8, "b_backward": 16, "mp": "no", "adam8": False},
    {"name": "40-48GB (A6000/L40S/A100 40G)", "min_gb": 38, "a_bs": 8, "b_backward": 8, "mp": "bf16", "adam8": False},
    {"name": "24GB (RTX 4090/3090, L4, A10)", "min_gb": 20, "a_bs": 4, "b_backward": 4, "mp": "bf16", "adam8": True},
    {"name": "16GB (thử nghiệm)", "min_gb": 14, "a_bs": 2, "b_backward": 2, "mp": "bf16", "adam8": True},
]

STAGE_A = {  # ghi đè lên configs/training/stage1.yaml
    "random_init_unet": False, "crop_type": "crop_resize",
    "data": {"n_sample_frames": 1, "num_workers": 4, "min_face_size": 150},
    "loss_params": {"l1_loss": 1.0, "vgg_loss": 0.01, "gan_loss": 0.01, "mouth_gan_loss": 0.01, "sync_loss": 0},
    "discriminator_train_params": {"start_gan": 300},
    "solver": {"learning_rate": 1.0e-5, "lr_warmup_steps": 100, "lr_scheduler": "constant_with_warmup",
               "max_train_steps": 2000, "gradient_accumulation_steps": 1, "gradient_checkpointing": True,
               "mixed_precision": "fp32"},
    "checkpointing_steps": 250, "val_freq": 250, "total_limit": 12, "resume_from_checkpoint": False,
}
STAGE_B = {  # ghi đè lên configs/training/stage2.yaml
    "random_init_unet": False, "crop_type": "dynamic_margin_crop_resize",
    "data": {"n_sample_frames": 16, "train_bs": 1, "num_workers": 4, "min_face_size": 150},
    "loss_params": {"l1_loss": 1.0, "vgg_loss": 0.01, "gan_loss": 0.01, "mouth_gan_loss": 0.02, "sync_loss": 0.1},
    "discriminator_train_params": {"start_gan": 0},
    "solver": {"learning_rate": 3.0e-6, "lr_warmup_steps": 50, "lr_scheduler": "constant_with_warmup",
               "max_train_steps": 1500, "gradient_accumulation_steps": 4, "gradient_checkpointing": True},
    "checkpointing_steps": 250, "val_freq": 250, "total_limit": 12, "resume_from_checkpoint": False,
}


def run(cmd, **kw):
    print("$", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def ffmpeg(*args):
    run([find_ffmpeg(), "-v", "error", "-y", *args])


def duration(path: Path) -> float:
    import cv2
    cap = cv2.VideoCapture(str(path))
    n, fps = cap.get(cv2.CAP_PROP_FRAME_COUNT), cap.get(cv2.CAP_PROP_FPS) or 25
    cap.release()
    return n / fps


# ---------------- 1. chuẩn bị dữ liệu ----------------
def prepare(video: str | list[str], work: Path, clip_s: float = 10.0, holdout_s: float = 10.0):
    work.mkdir(parents=True, exist_ok=True)
    clips, meta = work / "dataset" / "clips", work / "dataset" / "meta"
    for d in (clips, meta):
        d.mkdir(parents=True, exist_ok=True)
    videos = [video] if isinstance(video, str) else list(video)
    full = work / "full25.mp4"
    if not full.exists():  # 25fps, gần như không mất chất lượng, tiếng 16k mono; nhiều video -> nối lại
        parts = []
        for k, v in enumerate(videos):
            part = work / f"part{k:02d}.mp4" if len(videos) > 1 else full
            ffmpeg("-i", v, "-vf", "fps=25", "-c:v", "libx264", "-crf", "12", "-preset", "slow", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "192k", "-ar", "16000", "-ac", "1", part)
            parts.append(part)
        if len(parts) > 1:
            lst = work / "parts.txt"
            lst.write_text("".join(f"file '{q.name}'\n" for q in parts), encoding="utf-8")
            ffmpeg("-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", full)
            for q in parts:
                q.unlink()
    dur = duration(full)
    hold = min(max(holdout_s, dur * 0.15), dur * 0.3)
    train_end = dur - hold
    if train_end < 30:
        print(f"CẢNH BÁO: chỉ còn {train_end:.0f}s để train (nên ≥ 50s).")
    # đoạn giữ lại để chấm (không train)
    hv = work / "holdout.mp4"
    if not hv.exists():
        ffmpeg("-ss", f"{train_end:.3f}", "-i", full, "-c:v", "libx264", "-crf", "12", "-c:a", "aac", "-ar", "16000",
               "-ac", "1", hv)
        ffmpeg("-i", hv, "-vn", "-ac", "1", "-ar", "16000", work / "holdout.wav")
    # cắt clip train (cắt chính xác theo khung, mã hóa lại)
    n_clips = max(1, math.floor(train_end / clip_s))
    names = []
    for k in range(n_clips):
        s, e = k * clip_s, (k + 1) * clip_s if k < n_clips - 1 else train_end
        name = f"clip{k:03d}"
        mp4 = clips / f"{name}.mp4"
        if not mp4.exists():
            ffmpeg("-ss", f"{s:.3f}", "-i", full, "-t", f"{e - s:.3f}", "-c:v", "libx264", "-crf", "12",
                   "-c:a", "aac", "-ar", "16000", "-ac", "1", mp4)
            ffmpeg("-i", mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", clips / f"{name}.wav")
        names.append(name)
    analyze(clips, meta, names)
    valid = [n for n in names if json.loads((meta / f"{n}.json").read_text(encoding="utf-8"))["isvalid"]]
    # FaceDataset của MuseTalk bỏ qua dòng đầu của file danh sách -> luôn ghi dòng tiêu đề
    (work / "dataset" / "train.txt").write_text("file\n" + "".join(f"{n}.json\n" for n in valid), encoding="utf-8")
    (work / "dataset" / "val.txt").write_text("file\n" + f"{valid[-1]}.json\n", encoding="utf-8")
    info = {"video": [str(Path(v).resolve()) for v in videos], "duration": dur, "train_seconds": train_end, "holdout_seconds": hold,
            "clips": names, "valid_clips": valid}
    (work / "prepare.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Dữ liệu: {len(valid)}/{len(names)} clip hợp lệ, train {train_end:.0f}s, giữ lại {hold:.0f}s để chấm.")
    return info


def analyze(clips: Path, meta: Path, names: list[str]):
    """Giống scripts/preprocess.py của MuseTalk (S3FD + DWPose 68 điểm) nhưng làm mượt điểm mốc theo thời gian
    -> nhãn bớt nhiễu, mô hình học khẩu hình ổn định hơn."""
    import cv2
    cwd = os.getcwd()
    enter_musetalk()
    from mmpose.apis import inference_topdown
    from mmpose.structures import merge_data_samples
    from musetalk.utils.preprocessing import fa, model as dwpose
    try:
        for name in names:
            out = meta / f"{name}.json"
            if out.exists():
                continue
            mp4 = clips / f"{name}.mp4"
            cap = cv2.VideoCapture(str(mp4))
            boxes, lms, valid, size = [], [], True, None
            while True:
                ok, img = cap.read()
                if not ok:
                    break
                size = img.shape[:2]
                det = fa.get_detections_for_batch(np.asarray([img]))[0]
                res = merge_data_samples(inference_topdown(dwpose, img))
                lm = res.pred_instances.keypoints[0][23:91]
                if det is None:
                    valid = False
                    det = boxes[-1] if boxes else (0, 0, 1, 1)
                boxes.append([float(v) for v in det[:4]])
                lms.append(lm.astype(np.float64))
            cap.release()
            B = gauss_smooth(np.array(boxes), 1.0)
            L = gauss_smooth(np.array(lms), 1.0)
            face_h, face_w = B[0, 3] - B[0, 1], B[0, 2] - B[0, 0]
            out.write_text(json.dumps({
                "mp4_path": str(mp4.resolve()), "wav_path": str(mp4.with_suffix(".wav").resolve()),
                "video_size": list(size), "face_size": [int(face_h), int(face_w)], "frames": len(boxes),
                "face_list": np.round(B).astype(int).tolist(), "landmark_list": np.round(L).astype(int).tolist(),
                "isvalid": bool(valid and len(boxes) >= 160),
            }), encoding="utf-8")
            print(f"  {name}: {len(boxes)} khung, mặt ~{int(face_w)}x{int(face_h)}px, hợp lệ={valid}")
    finally:
        os.chdir(cwd)


# ---------------- 2. huấn luyện ----------------
def gpu_gb() -> float:
    import torch
    return torch.cuda.get_device_properties(0).total_memory / 2**30 if torch.cuda.is_available() else 0


def deep_update(d: dict, u: dict) -> dict:
    for k, v in u.items():
        d[k] = deep_update(d.get(k, {}) or {}, v) if isinstance(v, dict) else v
    return d


def make_base(work: Path, stage: str, unet_from: Path) -> Path:
    """Thư mục 'pretrained' mà train.py đọc: <base>/sd-vae, <base>/musetalk/{musetalk.json, pytorch_model.bin}."""
    mt = musetalk_dir()
    base = work / f"base_{stage}"
    (base / "musetalk").mkdir(parents=True, exist_ok=True)
    if not (base / "sd-vae").exists():
        try:
            os.symlink(mt / "models" / "sd-vae", base / "sd-vae", target_is_directory=True)
        except OSError:
            shutil.copytree(mt / "models" / "sd-vae", base / "sd-vae")
    shutil.copy(mt / "models" / "musetalkV15" / "musetalk.json", base / "musetalk" / "musetalk.json")
    dst = base / "musetalk" / "pytorch_model.bin"
    if not dst.exists():
        shutil.copy(unet_from, dst)
    return base


def write_config(work: Path, stage: str, profile: dict, face_w: int) -> Path:
    from omegaconf import OmegaConf
    mt = musetalk_dir()
    tpl = OmegaConf.to_container(OmegaConf.load(mt / "configs" / "training" / ("stage1.yaml" if stage == "A" else "stage2.yaml")))
    cfg = deep_update(tpl, json.loads(json.dumps(STAGE_A if stage == "A" else STAGE_B)))
    cfg["exp_name"] = f"stage{stage}"
    cfg["output_dir"] = str((work / "exp").resolve())
    cfg["pretrained_model_name_or_path"] = str((work / f"base_{stage}").resolve())
    cfg["whisper_path"] = str((mt / "models" / "whisper").resolve())
    cfg["syncnet_config_path"] = str((mt / "configs" / "training" / "syncnet.yaml").resolve())
    cfg["data"]["min_face_size"] = int(min(150, face_w * 0.8))
    cfg["solver"]["use_8bit_adam"] = bool(profile["adam8"])
    if stage == "A":
        cfg["data"]["train_bs"] = profile["a_bs"]
    else:
        cfg["num_backward_frames"] = profile["b_backward"]
    cfg["data_dir"] = str((work / "dataset").resolve())
    path = work / f"stage{stage}.yaml"
    OmegaConf.save(OmegaConf.create(cfg), path)
    return path


def accelerate_cfg(work: Path, mp: str) -> Path:
    p = work / f"accelerate_{mp}.yaml"
    p.write_text(encoding="utf-8", data=f"""compute_environment: LOCAL_MACHINE
distributed_type: 'NO'
mixed_precision: '{mp}'
num_machines: 1
num_processes: 1
gpu_ids: '0'
use_cpu: false
""")
    return p


def latest_ckpt(work: Path, stage: str) -> Path | None:
    d = work / "exp" / f"stage{stage}"
    cks = sorted(d.glob("unet-*.pth"), key=lambda p: int(p.stem.split("-")[1])) if d.exists() else []
    return cks[-1] if cks else None


def train(work: Path, stages: str = "AB", profile_idx: int | None = None):
    info = json.loads((work / "prepare.json").read_text(encoding="utf-8"))
    m0 = json.loads((work / "dataset" / "meta" / f"{info['valid_clips'][0]}.json").read_text(encoding="utf-8"))
    face_w = m0["face_size"][1]
    gb = gpu_gb()
    order = [i for i, p in enumerate(PROFILES) if gb >= p["min_gb"]] if profile_idx is None else [profile_idx]
    if not order:
        raise SystemExit(f"Card {gb:.0f}GB không đủ để fine-tune (cần ≥ 16GB, khuyên 48–80GB). Thuê GPU: xem cloud/README.")
    v15 = musetalk_dir() / "models" / "musetalkV15" / "unet.pth"
    for stage in stages:
        if latest_ckpt(work, stage) and (work / f"stage{stage}.done").exists():
            print(f"Giai đoạn {stage} đã xong, bỏ qua.")
            continue
        init = v15 if stage == "A" else (latest_ckpt(work, "A") or v15)
        make_base(work, stage, init)
        for pi in order:  # thử cấu hình mạnh nhất, tràn VRAM thì hạ dần
            prof = PROFILES[pi]
            cfg = write_config(work, stage, prof, face_w)
            print(f"== Giai đoạn {stage}, cấu hình {prof['name']} ({gb:.0f}GB)")
            log = work / f"stage{stage}.log"
            env = dict(os.environ)
            env["PATH"] = str(Path(find_ffmpeg()).parent) + os.pathsep + env.get("PATH", "")
            with open(log, "w", encoding="utf-8") as f:
                p = subprocess.run([sys.executable, "-m", "accelerate.commands.launch", "--config_file",
                                    accelerate_cfg(work, prof["mp"]), str(LAB_DIR / "train_entry.py"), "--config", cfg],
                                   cwd=musetalk_dir(), stdout=f, stderr=subprocess.STDOUT, env=env)
            text = log.read_text(encoding="utf-8", errors="replace")
            if p.returncode == 0:
                (work / f"stage{stage}.done").write_text(prof["name"], encoding="utf-8")
                break
            if "out of memory" in text.lower():
                print("  tràn VRAM -> hạ cấu hình")
                shutil.rmtree(work / "exp" / f"stage{stage}", ignore_errors=True)
                continue
            raise SystemExit(f"Train lỗi, xem {log}:\n" + text[-2000:])
        else:
            raise SystemExit("Mọi cấu hình đều tràn VRAM — cần card lớn hơn.")


# ---------------- 3. chọn checkpoint tốt nhất ----------------
def score(work: Path, unet: Path | None, tag: str) -> dict:
    """Dựng lại đoạn giữ lại từ chính tiếng của nó rồi so với video thật (khung-với-khung)."""
    out = work / "select" / f"{tag}.mp4"
    out.parent.mkdir(exist_ok=True)
    py = sys.executable
    env = dict(os.environ, PYTHONPATH=str(LAB_DIR.parent))
    if not out.exists():
        run([py, "-m", "lab.render", "--video", work / "holdout.mp4", "--audio", work / "holdout.wav", "--out", out,
             *(["--unet", unet] if unet else [])], env=env, cwd=LAB_DIR.parent)
    rep = work / "select" / tag
    run([py, "-m", "lab.evaluate", "--video", out, "--source", work / "holdout.mp4", "--source-map", "same", "--gt",
         "--ref", work / "holdout.mp4", "--out", rep], env=env, cwd=LAB_DIR.parent, stdout=subprocess.DEVNULL)
    r = json.loads(Path(str(rep) + ".json").read_text(encoding="utf-8"))
    m = r["metrics"]
    passed = sum(1 for c in r["checks"] if c["pass"])
    # điểm tổng: khớp độ mở miệng với video thật là chính, trừ sai khác vùng miệng, cộng số tiêu chí đạt
    s = 2.0 * m.get("gt_ap_corr", 0) - 0.02 * m.get("gt_mouth_l1", 50) + 0.05 * passed
    return {"tag": tag, "unet": str(unet) if unet else None, "score": s, "passed": passed,
            "gt_ap_corr": m.get("gt_ap_corr"), "gt_mouth_l1": m.get("gt_mouth_l1"), "jitter_p95": m.get("jitter_p95")}


def select(work: Path):
    results = [score(work, None, "base")]
    for stage in "AB":
        d = work / "exp" / f"stage{stage}"
        for ck in sorted(d.glob("unet-*.pth"), key=lambda p: int(p.stem.split("-")[1])) if d.exists() else []:
            results.append(score(work, ck, f"{stage}{ck.stem.split('-')[1]}"))
            print(json.dumps(results[-1], ensure_ascii=False))
    best = max(results, key=lambda r: r["score"])
    (work / "select.json").write_text(json.dumps({"best": best, "all": results}, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    if best["unet"]:
        shutil.copy(best["unet"], work / "best_unet.pth")
        print(f"==> Chọn {best['tag']} (điểm {best['score']:.3f} so với mô hình gốc "
              f"{results[0]['score']:.3f}). File: {work / 'best_unet.pth'}")
    else:
        print("==> Không checkpoint nào hơn mô hình gốc — giữ mô hình gốc (cần video mẫu tốt hơn hoặc train thêm).")
    return best


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["prepare", "train", "select", "all"])
    ap.add_argument("--video", nargs="+", help="1 hoặc nhiều video của cùng người (nối lại để train)")
    ap.add_argument("--work", required=True)
    ap.add_argument("--stages", default="AB")
    ap.add_argument("--profile", type=int, help="ép dùng cấu hình số N trong PROFILES")
    ap.add_argument("--steps-a", type=int)
    ap.add_argument("--steps-b", type=int)
    ap.add_argument("--ckpt-every", type=int, help="lưu checkpoint + ảnh kiểm tra mỗi N bước (mặc định 250)")
    args = ap.parse_args(argv)
    if args.ckpt_every:
        for st in (STAGE_A, STAGE_B):
            st["checkpointing_steps"] = st["val_freq"] = args.ckpt_every
    work = Path(args.work).resolve()
    if args.steps_a:
        STAGE_A["solver"]["max_train_steps"] = args.steps_a
    if args.steps_b:
        STAGE_B["solver"]["max_train_steps"] = args.steps_b
    if args.cmd in ("prepare", "all"):
        if not args.video:
            raise SystemExit("cần --video")
        prepare([str(Path(v).resolve()) for v in args.video], work)
    if args.cmd in ("train", "all"):
        train(work, args.stages, args.profile)
    if args.cmd in ("select", "all"):
        select(work)


if __name__ == "__main__":
    main()
