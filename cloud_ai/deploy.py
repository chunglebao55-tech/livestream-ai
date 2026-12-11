"""Triển khai máy chủ AI có sẵn (Cloudflare Worker) — chạy 1 lần trên máy người bán.

  .venv\\Scripts\\python.exe cloud_ai\\deploy.py      (hoặc bấm trien-khai-may-chu-ai.bat)

Các bước: đăng nhập Cloudflare (mở trình duyệt) -> triển khai Worker -> dán khóa Gemini (cất trên Cloudflare dưới dạng
biến bí mật, không nằm trong app/mã nguồn) -> kiểm tra gọi Gemini thật -> ghi địa chỉ máy chủ vào release_config.json
-> (tùy chọn) build lại bộ cài. Khách cài bản mới là có AI ngay, không phải dán gì.
"""
from __future__ import annotations

import getpass
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WRANGLER = ["npx", "-y", "wrangler@4"]


def run(args, **kw):
    exe = shutil.which(args[0]) or args[0]
    return subprocess.run([exe, *args[1:]], cwd=HERE, text=True, encoding="utf-8", errors="replace", **kw)


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if not shutil.which("npx"):
        sys.exit("Cần cài Node.js trước: https://nodejs.org (bản LTS), rồi chạy lại.")

    print("[1/5] Đăng nhập Cloudflare (tạo tài khoản miễn phí nếu chưa có)...")
    who = run([*WRANGLER, "whoami"], capture_output=True)
    if "You are logged in" not in (who.stdout + who.stderr):
        if run([*WRANGLER, "login"]).returncode != 0:
            sys.exit("Đăng nhập Cloudflare không thành công.")

    print("[2/5] Triển khai máy chủ AI...")
    dep = run([*WRANGLER, "deploy"], capture_output=True)
    print(dep.stdout[-1500:], dep.stderr[-1500:])
    m = re.search(r"https://[\w.-]+\.workers\.dev", dep.stdout + dep.stderr)
    if dep.returncode != 0 or not m:
        sys.exit("Triển khai lỗi (xem thông báo phía trên). Lần đầu có thể phải bật subdomain workers.dev trong "
                 "trang Cloudflare > Workers & Pages.")
    url = m.group(0)

    print("[3/5] Khóa Gemini của bạn")
    print("     Tạo tại https://aistudio.google.com/apikey (đăng nhập Gmail > Create API key).")
    print("     Nên bật thanh toán (Billing) cho dự án: gói miễn phí giới hạn rất ít lượt/phút cho TẤT CẢ khách cộng lại,")
    print("     và dữ liệu gói miễn phí có thể được Google dùng để cải thiện sản phẩm.")
    key = getpass.getpass("     Dán khóa Gemini (không hiện ký tự) rồi Enter: ").strip()
    if not key:
        sys.exit("Chưa nhập khóa.")
    put = run([*WRANGLER, "secret", "put", "GEMINI_API_KEY"], input=key + "\n", capture_output=True)
    if put.returncode != 0:
        sys.exit("Không lưu được khóa lên Cloudflare:\n" + put.stdout[-800:] + put.stderr[-800:])
    del key

    print("[4/5] Kiểm tra máy chủ gọi Gemini thật...")
    ok = False
    for _ in range(10):
        try:
            req = urllib.request.Request(url + "/v1/generate", method="POST",
                                         data=json.dumps({"machine": "DEPLOY-CHECK",
                                                          "prompt": "Trả lời đúng một chữ: OK"}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "LivestreamAI"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            print(f"     Gemini trả lời: {out.get('text')!r} (mô hình {out.get('model')})")
            ok = True
            break
        except urllib.error.HTTPError as e:
            print("     Lỗi:", e.code, e.read().decode("utf-8", "replace")[:300])
        except Exception as e:  # noqa: BLE001
            print("     Chờ máy chủ khởi động...", e)
        time.sleep(3)
    if not ok:
        sys.exit("Máy chủ chưa gọi được Gemini — kiểm tra lại khóa Gemini rồi chạy lại.")

    print("[5/5] Ghi địa chỉ máy chủ vào release_config.json")
    rc = ROOT / "release_config.json"
    data = json.loads(rc.read_text(encoding="utf-8"))
    data["ai_proxy_url"] = url
    rc.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"     ai_proxy_url = {url}")
    print("\nXONG. Build lại bộ cài (tao-bo-cai.bat) để khách cài bản mới là có AI ngay, không phải dán gì.")
    if input("Build lại bộ cài ngay bây giờ? (y/N): ").strip().lower() == "y":
        subprocess.run(["cmd", "/c", str(ROOT / "tao-bo-cai.bat")], cwd=ROOT)


if __name__ == "__main__":
    main()
