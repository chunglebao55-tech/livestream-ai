"""Kiểm tra video quay mẫu trước khi train: đủ dài, đủ nét, mặt đủ to, nhìn thẳng, có lúc ngậm miệng, tiếng rõ.

  python -m lab.check_video --video quay_mau.mp4

Video tốt cho train (1–3 phút): 1080p, 25/30fps, mặt chiếm ≥ 1/4 chiều ngang khung, nhìn thẳng camera,
ánh sáng đều, nói tự nhiên có ngắt nghỉ (để mô hình học cả lúc ngậm miệng), đầu ít lắc, không che miệng.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from .evaluate import (CHIN, EYE_L_OUT, EYE_R_OUT, NOSE_TIP, FaceTracker, find_ffmpeg, frame_envelope, read_audio,
                       speech_mask)


def probe(path: str) -> dict:
    ffprobe = str(Path(find_ffmpeg()).with_name("ffprobe" + Path(find_ffmpeg()).suffix))
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type,width,height,avg_frame_rate",
                              "-show_entries", "format=duration", "-of", "json", path], capture_output=True, text=True).stdout
        return json.loads(out)
    except Exception:  # noqa: BLE001
        return {}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--step", type=int, default=5, help="đo 1 trên N khung cho nhanh")
    ap.add_argument("--out", help="nơi lưu kết quả .json (mặc định cạnh video)")
    args = ap.parse_args(argv)

    info = probe(args.video)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    dur = float(info.get("format", {}).get("duration", 0) or 0)
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    num, den = (v.get("avg_frame_rate", "0/1").split("/") + ["1"])[:2]
    fps = float(num) / float(den or 1) if float(den or 1) else 0

    cap = cv2.VideoCapture(args.video)
    tr = FaceTracker()
    faces, yaw, pitch, blur, light, ap_list, found, idx = [], [], [], [], [], [], 0, 0
    ap_idx = []  # khung tương ứng của từng giá trị độ mở môi (để so với tiếng)
    total = 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        total += 1
        if idx % args.step == 0:
            lm = tr(f)
            if lm is not None:
                found += 1
                eye = np.linalg.norm(lm[EYE_L_OUT] - lm[EYE_R_OUT])
                faces.append(float(lm[:, 0].max() - lm[:, 0].min()))
                mid = (lm[EYE_L_OUT] + lm[EYE_R_OUT]) / 2
                # lệch trái/phải: mũi lệch khỏi trục giữa hai mắt; ngẩng/cúi: tỉ lệ mắt-mũi / mũi-cằm
                yaw.append(float(abs(lm[NOSE_TIP, 0] - mid[0]) / eye))
                pitch.append(float(np.linalg.norm(lm[NOSE_TIP] - mid) / (np.linalg.norm(lm[CHIN] - lm[NOSE_TIP]) + 1e-6)))
                x0, y0 = lm.min(0).astype(int)
                x1, y1 = lm.max(0).astype(int)
                roi = cv2.cvtColor(f[max(0, y0):y1, max(0, x0):x1], cv2.COLOR_BGR2GRAY)
                if roi.size:
                    blur.append(float(cv2.Laplacian(roi, cv2.CV_64F).var()))
                    light.append(float(roi.mean()))
                up, lo = lm[[82, 13, 312]], lm[[87, 14, 317]]
                ap_list.append(float(np.mean(np.linalg.norm(up - lo, axis=1)) / eye))
                ap_idx.append(idx)
        idx += 1
    cap.release()
    sampled = max(1, math.ceil(total / args.step))
    ap_arr = np.array(ap_list) if ap_list else np.array([np.nan])

    checks = []

    def add(ok, label, detail, fix, use="both"):
        # use: "avatar" = chỉ cần khi làm mặt avatar, "train" = chỉ cần khi train riêng, "both" = cả hai
        checks.append({"ok": bool(ok), "label": label, "detail": detail, "fix": fix, "use": use})

    add(dur >= 10, "Đủ dài làm avatar", f"{dur:.0f} giây", "Cần ít nhất 10 giây (khuyên 30–60 giây).", use="avatar")
    add(60 <= dur <= 600, "Độ dài để train", f"{dur:.0f} giây", "Cần 1–3 phút (tối thiểu 60 giây).", use="train")
    add(min(w, h) >= 720, "Độ phân giải", f"{w}x{h}", "Quay 1080p (tối thiểu 720p).")
    add(fps >= 24, "Số khung/giây", f"{fps:.1f} fps", "Quay 25 hoặc 30 fps.")
    add(found / sampled >= 0.97, "Thấy mặt trong video", f"{found / sampled:.0%} khung", "Mặt phải luôn trong khung, không che miệng.")
    if faces:
        fw = np.median(faces)
        add(fw >= 300, "Cỡ mặt", f"rộng ~{fw:.0f}px", "Đưa camera gần hơn: mặt rộng ≥ 300px (lý tưởng 400–600px).")
        add(np.percentile(yaw, 90) < 0.12, "Nhìn thẳng camera", f"lệch ngang p90 = {np.percentile(yaw, 90):.2f}",
            "Nhìn thẳng ống kính, hạn chế quay đầu sang bên.")
        add(np.std(pitch) < 0.12, "Đầu ít ngẩng/cúi", f"dao động {np.std(pitch):.2f}", "Giữ đầu ổn định hơn.")
        add(np.median(blur) >= 60, "Độ nét khuôn mặt", f"{np.median(blur):.0f}", "Lấy nét vào mặt, đủ sáng, tránh nhòe do rung.")
        add(70 <= np.median(light) <= 200, "Ánh sáng mặt", f"độ sáng {np.median(light):.0f}/255",
            "Chiếu sáng đều phía trước mặt, tránh ngược sáng / cháy sáng.")
        closed = float(np.mean(ap_arr < 0.035))
        wide = float(np.mean(ap_arr > 0.25))
        add(closed >= 0.15, "Có lúc ngậm miệng", f"{closed:.0%} khung", "Nói có ngắt nghỉ, ngậm miệng giữa các câu.")
        add(wide >= 0.05, "Có lúc mở miệng rộng", f"{wide:.0%} khung", "Nói rõ chữ, có các âm a/o mở rộng miệng.", use="train")
    if has_audio:
        audio = read_audio(args.video)
        env = frame_envelope(audio, 16000, fps or 25, int(dur * (fps or 25)))
        sp = speech_mask(env)
        noise = np.percentile(env, 10)
        speech_db = np.percentile(env[sp], 50) if sp.any() else -100
        add(sp.mean() >= 0.5, "Thời lượng có tiếng nói", f"{sp.mean():.0%}", "Nói liên tục hơn (≥ 50% thời lượng).", use="train")
        # giọng có thật sự khớp cử động miệng? (bắt lỗi micro tắt / chỉ mấp máy môi / tiếng bị thay)
        if ap_list:
            from scipy.signal import butter, sosfiltfilt
            band = sosfiltfilt(butter(6, [250, 3500], btype="band", fs=16000, output="sos"), audio)
            hop = int(16000 / (fps or 25))
            bdb = np.array([20 * np.log10(np.sqrt(np.mean(band[k * hop:(k + 1) * hop] ** 2)) + 1e-9)
                            if (k + 1) * hop <= len(band) else np.nan for k in ap_idx])
            apa = np.array(ap_list)
            op, cl = np.isfinite(bdb) & (apa > 0.05), np.isfinite(bdb) & (apa < 0.015)
            gap = float(np.median(bdb[op]) - np.median(bdb[cl])) if op.sum() > 10 and cl.sum() > 10 else float("nan")
            add(np.isfinite(gap) and gap >= 6, "Giọng nói khớp cử động miệng",
                f"giọng to hơn {gap:.1f} dB khi mở miệng so với khi ngậm" if np.isfinite(gap) else "không đủ dữ liệu",
                "Video có hình đang nói nhưng KHÔNG thu được giọng (micro tắt? chỉ mấp máy môi?). Quay lại có tiếng — "
                "video này chỉ dùng làm khuôn mặt avatar, không dùng để train được.", use="train")
        add(speech_db - noise >= 20, "Tiếng rõ, ít ồn", f"tiếng nói cao hơn nền {speech_db - noise:.0f} dB",
            "Tắt quạt/điều hòa, dùng micro cài áo.", use="train")
    else:
        add(False, "Có tiếng", "video không có tiếng", "Quay kèm tiếng (cần để học khớp khẩu hình).", use="train")

    for c in checks:
        print(f"[{'ĐẠT ' if c['ok'] else 'SỬA '}] {c['label']}: {c['detail']}" + ("" if c["ok"] else f"  -> {c['fix']}"))
    bad = [c for c in checks if not c["ok"] and c["use"] != "avatar"]
    bad_av = [c for c in checks if not c["ok"] and c["use"] != "train"]
    print("==> Video dùng được làm mặt avatar." if not bad_av else f"==> Làm mặt avatar: nên sửa {len(bad_av)} mục.")
    print("==> Video dùng được để train." if not bad else f"==> Cần sửa {len(bad)} mục trước khi train.")
    out = Path(args.out) if args.out else Path(args.video).with_suffix(".check.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"video": args.video, "duration": dur, "size": [w, h], "fps": fps, "checks": checks,
                               "ok_avatar": not bad_av, "ok_train": not bad}, ensure_ascii=False, indent=1,
                              default=float), encoding="utf-8")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
