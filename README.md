# Livestream AI

App desktop hỗ trợ livestream bán hàng TikTok: đọc bình luận theo thời gian thực, AI (Claude) tự trả lời, đọc to bằng giọng tiếng Việt.

## Chức năng

- **Kết nối live TikTok** theo tên tài khoản (không cần đăng nhập): bình luận, quà, follow, lượt thích, người xem.
- **AI trả lời bình luận** bằng Claude, dựa trên kịch bản bán hàng (thông tin shop, danh sách sản phẩm, tính cách AI).
- **Trả lời nhanh theo từ khóa**: câu trả lời có sẵn, không tốn tiền AI.
- **Giọng đọc tiếng Việt** (Hoài My / Nam Minh), chỉnh tốc độ, âm lượng.
- **Cảm ơn quà, follow, chào người vào live** theo mẫu.
- **Tự giới thiệu sản phẩm** khi vắng bình luận.
- **Chế độ thử**: gửi bình luận giả để kiểm tra mà không cần đang live.
- Hàng đợi chống spam, từ cấm, tạm dừng AI, bỏ qua câu đang đọc, đọc câu tùy ý.

## Chạy từ source

Cần Python 3.11+.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

Linux cần thêm WebKitGTK: `sudo apt install python3-gi gir1.2-webkit2-4.1` (hoặc dùng `pip install pywebview[qt]`).

## Đóng gói

**Tự động (GitHub Actions):** mỗi lần đẩy lên `main`, workflow `.github/workflows/build.yml` build 3 bản: Windows (`Setup.exe`), macOS (`.dmg`, Apple Silicon), Linux (`.AppImage`). Tải ở tab **Actions → lần chạy → Artifacts**.
Tạo bản phát hành có link tải cố định: `git tag v1.0.1 && git push origin v1.0.1` (xuất hiện ở tab **Releases**).

**Build tay trên máy hiện tại:**

```bash
python build.py                 # ra dist/
```

Windows có thêm bộ cài: chạy `tao-bo-cai.bat` (tự cài Inno Setup, build, tạo `installer_output/LivestreamAI-Setup-x.y.z.exe`).

macOS: app chưa ký nên lần đầu mở bằng chuột phải → **Open**. Linux: `chmod +x LivestreamAI-Linux-x86_64.AppImage` rồi chạy.

## Bán app cho khách

**Bản quyền (key):** khách mới được dùng thử `trial_days` ngày (sửa trong `release_config.json`, kèm `contact` = Zalo/SĐT của bạn hiện trên màn hình kích hoạt). Hết hạn, app khóa và hiện **mã máy**.
1. Khách gửi mã máy cho bạn.
2. Bấm đúp `tao-key-ban-quyen.bat`: nhập mã máy (hoặc `*` cho mọi máy), tên khách, số ngày (0 = vĩnh viễn). Key tự copy vào clipboard và lưu vào `license_issued.csv`.
3. Gửi key cho khách, dán vào màn hình kích hoạt (hoặc Cài đặt > Bản quyền).

`license_private.pem` là **khóa bí mật**: chỉ ở máy bạn, đã bị loại khỏi Git. **Sao lưu riêng** (USB/Drive cá nhân); mất file này thì không tạo được key cho các bản đã phát hành.

**Cập nhật:** `phat-hanh-ban-moi.bat` (xem mục Đóng gói). Khách bấm "Cập nhật ngay" trong app.

## Cấu hình

- Claude API key: nhập trong **Cài đặt**, hoặc đặt biến môi trường `ANTHROPIC_API_KEY`.
- Cài đặt lưu tại:
  - Windows: `%APPDATA%\LivestreamAI\settings.json`
  - macOS: `~/Library/Application Support/LivestreamAI/settings.json`
  - Linux: `~/.config/LivestreamAI/settings.json`

## Lưu ý

- Đọc bình luận dùng thư viện không chính thức `TikTokLive`. TikTok có thể thay đổi và làm nó tạm ngừng hoạt động; khi đó cập nhật bằng `pip install -U TikTokLive`.
- Giọng đọc dùng dịch vụ giọng nói online của Microsoft Edge (cần Internet).
- Để âm thanh AI phát lên livestream, chọn loa máy tính làm nguồn âm thanh trong phần mềm phát live (TikTok LIVE Studio / OBS), hoặc dùng cáp âm thanh ảo.

## Cấu trúc

```
main.py              cửa sổ app + cầu nối JS <-> Python
app/config.py        lưu/đọc cài đặt
app/engine.py        luồng xử lý: sự kiện -> hàng đợi -> AI -> giọng đọc
app/ai.py            gọi Claude
app/tts.py           chuyển văn bản thành giọng nói
app/tiktok_source.py đọc sự kiện live TikTok
web/                 giao diện (HTML/CSS/JS)
build.py             đóng gói bằng PyInstaller
```
