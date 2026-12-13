"""Công cụ của người bán: đóng gói AVATAR ĐỘC QUYỀN (mô hình đã train riêng cho 1 người) để gửi khách.

    python dong_goi_avatar.py --trained runs/chi_lan/best_unet.pth --video chi_lan.mp4 --name "Chị Lan" \\
        --person "Nguyễn Thị Lan" --consent giay_dong_y.jpg [--customer "Shop ABC"] [--machine MÃ-MÁY|*]

Việc nó làm:
  1. Rút mô hình train riêng về dạng gọn (chỉ phần khác so với MuseTalk gốc: vài MB–vài trăm MB thay vì 1,7–3,4GB).
  2. Chấm khẩu hình TRƯỚC / SAU: cùng một câu thử nhiều âm b/p/m, dựng bằng mô hình gốc và mô hình riêng, đo từng khung.
     Kèm video so sánh 2 bên (trái: gốc, phải: train riêng) để gửi khách xem.
  3. Ghi người trong video + giấy đồng ý, ký bằng khóa bản quyền (license_private.pem) -> app của khách kiểm tra được
     gói do bạn phát hành, chưa bị sửa, và (nếu --machine) chỉ mở trên đúng máy đó.
Kết quả: goi_avatar/<tên>.lmavatar -> gửi khách; khách vào Avatar người thật > Train riêng > 📥 Nhập avatar độc quyền.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRIV = ROOT / "license_private.pem"
SIGN_DOMAIN = b"livemate/lmavatar/v1\n"  # tách khỏi chữ ký key bản quyền: chữ ký gói không dùng làm key được
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lab(*args: str, timeout: float = 3600) -> str:
    from app.avatar_real import env_python, lab_dir
    p = subprocess.run([str(env_python()), "-m", *args], cwd=str(lab_dir()), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if p.returncode != 0:
        tail = "\n".join((p.stderr or p.stdout or "").strip().splitlines()[-8:])
        raise SystemExit(f"Lỗi khi chạy {args[0]}:\n{tail}")
    return p.stdout


def summary(res: dict) -> dict:
    checks = res.get("checks") or []
    measured = [c for c in checks if c.get("pass") is not None]
    return {"passed": sum(1 for c in measured if c["pass"]), "measured": len(measured),
            "lips": [{"label": c["label"], "pass": c.get("pass"), "value": c.get("value"), "rule": c.get("rule")}
                     for c in checks if c.get("group") == 1]}


def score(video: Path, model: Path, work: Path) -> dict:
    """Dựng cùng một câu thử bằng mô hình gốc và mô hình riêng, chấm cả hai."""
    from app.avatar_tools import SELFTEST_TEXT, _ffmpeg
    from app.config import Settings
    from app.tts import set_local, synthesize
    from app.voice_local import VoiceLocal, installed
    if not installed():
        raise SystemExit("Cần gói giọng offline để đọc câu thử (hoặc thêm --no-score).")
    import urllib.request
    st = Settings()
    vl = VoiceLocal(st, lambda m, lv="info": None)
    vl.port = int(st.get("voice_port") or 17892)
    try:  # app LiveMate đang mở và đã bật dịch vụ giọng: dùng chung, KHÔNG tắt nó
        urllib.request.urlopen(f"http://127.0.0.1:{vl.port}/status", timeout=1.5).read()
        vl.ensure = lambda timeout=0: None
        shared = True
    except Exception:  # noqa: BLE001
        shared = False
    set_local(vl)
    try:
        print("• Đọc câu thử bằng giọng offline...", flush=True)
        vl.ensure()
        wav = work / "cau_thu.wav"
        wav.write_bytes(asyncio.run(synthesize(SELFTEST_TEXT, st.get("voice") or "", 0, 100)))
    finally:
        if not shared:
            vl.stop()
    words = work / "cau_thu.words.json"
    lab("lab.words_align", "--audio", str(wav), "--text", SELFTEST_TEXT, "--out", str(words), timeout=300)
    out = {}
    for tag, unet in (("goc", None), ("rieng", model)):
        print(f"• Dựng câu thử bằng mô hình {'gốc' if unet is None else 'train riêng'}...", flush=True)
        mp4 = work / f"{tag}.mp4"
        lab("lab.render", "--video", str(video), "--audio", str(wav), "--out", str(mp4),
            *(["--unet", str(unet)] if unet else []))
        lab("lab.evaluate", "--video", str(mp4), "--audio", str(wav), "--words", str(words),
            "--out", str(work / f"cham_{tag}"), timeout=1800)
        out[tag] = summary(json.loads((work / f"cham_{tag}.json").read_text(encoding="utf-8")))
        print(f"  {out[tag]['passed']}/{out[tag]['measured']} tiêu chí đạt", flush=True)
    ff = _ffmpeg()
    if ff:  # video so sánh: trái gốc, phải train riêng, có tiếng
        subprocess.run([ff, "-v", "error", "-y", "-i", str(work / "goc.mp4"), "-i", str(work / "rieng.mp4"),
                        "-i", str(wav), "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]", "-map", "[v]",
                        "-map", "2:a", "-c:a", "aac", "-shortest", *h264(), str(work / "so_sanh.mp4")],
                       check=False, timeout=600)
    return out


def lab_py(code: str) -> str:
    """Chạy 1 đoạn Python trong môi trường của gói Avatar (có numpy/cv2/torch)."""
    from app.avatar_real import env_python, lab_dir
    return subprocess.run([str(env_python()), "-c", code], cwd=str(lab_dir()), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120).stdout.strip()


def h264() -> list[str]:
    out = lab_py("import json; from lab.evaluate import h264_args; print(json.dumps(h264_args(20)))")
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:  # noqa: BLE001
        return ["-c:v", "libopenh264", "-b:v", "4M"]


def ask() -> list[str]:
    def q(label: str, default: str = "") -> str:
        v = input(f"{label}{f' [{default}]' if default else ''}: ").strip().strip('"')
        return v or default
    print(__doc__.split("Việc nó làm:")[0])
    args = ["--trained", q("File mô hình đã train (best_unet.pth)"), "--video", q("Video mặt avatar (đã dùng để train)"),
            "--name", q("Tên avatar hiện trong app"), "--person", q("Họ tên người trong video"),
            "--consent", q("File giấy đồng ý (ảnh/PDF)"), "--customer", q("Tên khách mua (shop)"),
            "--machine", q("Mã máy của khách (* = máy nào cũng mở)", "*")]
    return args


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trained", required=True, help="best_unet.pth (train máy thuê / LoRA) hoặc file .safetensors gọn")
    ap.add_argument("--video", required=True, help="video làm mặt avatar (đúng video đã dùng để train)")
    ap.add_argument("--name", required=True, help="tên avatar hiện trong app, vd: Chị Lan")
    ap.add_argument("--person", required=True, help="họ tên người xuất hiện trong video")
    ap.add_argument("--consent", required=True, help="ảnh/PDF giấy đồng ý cho dùng khuôn mặt của người đó")
    ap.add_argument("--customer", default="", help="tên khách mua (shop)")
    ap.add_argument("--machine", default="*", help="mã máy của khách (trong app: Bản quyền) — * = máy nào cũng mở được")
    ap.add_argument("--out", default=str(ROOT / "goi_avatar"))
    ap.add_argument("--no-score", action="store_true", help="bỏ bước chấm trước/sau (không khuyên)")
    ap.add_argument("--no-video", action="store_true", help="không kèm video mặt (khách đã có sẵn đúng file đó)")
    if len(sys.argv) == 1:
        sys.argv += ask()
    a = ap.parse_args()

    trained, video, consent = Path(a.trained), Path(a.video), Path(a.consent)
    for p, what in ((trained, "mô hình train"), (video, "video"), (consent, "giấy đồng ý")):
        if not p.is_file():
            raise SystemExit(f"Không thấy file {what}: {p}")
    if video.suffix.lower() not in VIDEO_EXT:
        raise SystemExit("Video phải là .mp4/.mov/.mkv/.avi")
    if not PRIV.exists():
        raise SystemExit(f"Không thấy khóa bí mật {PRIV} — gói phải được ký bằng đúng khóa đã phát hành app.")
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(PRIV.read_bytes(), password=None)
    if not a.no_score and lab_py("from lab.lora_train import game_running; print(game_running())") == "True":
        raise SystemExit("Đang chơi game — tắt game rồi chạy lại (bước chấm cần card đồ họa).")

    from app.avatar_tools import _safe_name
    pid = f"{_safe_name(a.name)}_{time.strftime('%Y%m%d')}_{uuid.uuid4().hex[:6]}"
    work = Path(a.out) / pid
    files = work / "files"
    files.mkdir(parents=True, exist_ok=True)

    model = files / "model.safetensors"
    if trained.suffix.lower() == ".safetensors":
        shutil.copy2(trained, model)
    else:
        print("• Rút gọn mô hình train riêng...", flush=True)
        print("  " + lab("lab.unet_delta", "make", "--trained", str(trained.resolve()), "--out", str(model)).strip())
    print(f"  model: {model.stat().st_size / 2**20:.1f} MB", flush=True)

    scores = {}
    if not a.no_score:
        scores = score(video.resolve(), model, work)

    names = {"model.safetensors": model}
    if not a.no_video:
        names["video" + video.suffix.lower()] = video
    names["dong_y" + consent.suffix.lower()] = consent
    if (work / "so_sanh.mp4").exists():
        names["so_sanh.mp4"] = work / "so_sanh.mp4"
    for tag in ("goc", "rieng"):
        if (work / f"cham_{tag}.html").exists():
            names[f"cham_{tag}.html"] = work / f"cham_{tag}.html"
    trres = trained.parent / "result.json"
    manifest = {
        "format": "lmavatar", "version": 1, "id": pid, "name": a.name, "person": a.person, "customer": a.customer,
        "machine": a.machine.strip().upper() or "*", "created": int(time.time()),
        "video": next((n for n in names if n.startswith("video")), ""), "video_sha256": sha256(video),
        "video_name": video.name, "consent": next(n for n in names if n.startswith("dong_y")),
        "score": scores, "train": json.loads(trres.read_text(encoding="utf-8")) if trres.exists() else {},
        "files": {n: sha256(p) for n, p in names.items()},
    }
    mbytes = json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8")
    sig = key.sign(SIGN_DOMAIN + mbytes)
    dest = Path(a.out) / f"{pid}.lmavatar"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as z:  # video/mô hình đã nén sẵn: không nén lại
        z.writestr("manifest.json", mbytes)
        z.writestr("manifest.sig", sig)
        for n, p in names.items():
            z.write(p, n)
    print(f"\nXONG: {dest} ({dest.stat().st_size / 2**20:.1f} MB)")
    if scores:
        g, r = scores["goc"], scores["rieng"]
        print(f"Khẩu hình: mô hình gốc {g['passed']}/{g['measured']} -> train riêng {r['passed']}/{r['measured']} tiêu chí đạt")
        for x, y in zip(g["lips"], r["lips"]):
            mark = lambda c: "—" if c["pass"] is None else ("ĐẠT" if c["pass"] else "chưa")  # noqa: E731
            print(f"  {x['label']}: {mark(x)} -> {mark(y)}")
        # số tiêu chí đo được ở hai lần dựng có thể khác nhau -> so theo tỉ lệ, và chỉ ra tiêu chí bị tụt
        ratio = lambda x: x["passed"] / x["measured"] if x["measured"] else 0.0  # noqa: E731
        worse = [x["label"] for x, y in zip(g["lips"], r["lips"]) if x["pass"] is True and y["pass"] is False]
        if ratio(r) < ratio(g) or worse:
            print(f"!!! Mô hình riêng chấm THẤP hơn mô hình gốc ({ratio(g):.0%} -> {ratio(r):.0%})"
                  + (f", tụt ở: {', '.join(worse)}" if worse else "") + " — xem lại trước khi gửi khách.")
        else:
            print(f"Mô hình riêng tốt bằng hoặc hơn mô hình gốc ({ratio(g):.0%} -> {ratio(r):.0%} tiêu chí đo được).")
        if (work / "so_sanh.mp4").exists():
            print(f"Video so sánh (trái gốc, phải train riêng): {work / 'so_sanh.mp4'}")


if __name__ == "__main__":
    main()
