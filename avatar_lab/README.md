# Avatar người thật — fine-tune riêng từng người (MuseTalk 1.5)

Mục tiêu: từ **1–3 phút video** của người dẫn, huấn luyện thêm (fine-tune) mô hình khớp khẩu hình cho riêng người đó
(khuôn mặt, răng, cách mở miệng), rồi dựng video nói bất kỳ câu nào (tiếng Việt/Anh) để phát trên livestream.

## Vì sao chọn MuseTalk 1.5

| Mô hình | Ưu | Nhược với bài toán livestream |
|---|---|---|
| **MuseTalk 1.5** ✅ | Sinh 1 bước (không khuếch tán) → nhanh; có mã train 2 giai đoạn (perceptual + GAN + SyncNet); Whisper đa ngôn ngữ (có tiếng Việt) | Mặt 256×256 |
| LatentSync 1.6 | Nét nhất (512×512), ổn định thời gian tốt | Suy luận cần ~18GB VRAM, 20 bước khuếch tán → không chạy được trên card khách (RTX 3050–4060), không realtime |
| SyncTalk / ER-NeRF | Train riêng từng người, giống người thật | Cần 3–5 phút video, train nhiều giờ, răng hay mờ, khó đổi tư thế |
| Wav2Lip + GFPGAN | Nhẹ | Miệng 96px, GFPGAN gây "da nhựa" + nhấp nháy → trượt tiêu chí 2 và 3 |

Không dùng GFPGAN/CodeFormer mặc định: chúng làm mịn da (mất vân môi, nhiễu hạt) và nhấp nháy giữa các khung.
Thay vào đó: fine-tune đúng người + chuyển ánh sáng + bơm lại nhiễu hạt thật của camera (xem `lab/render.py`).

## Các file

| File | Việc |
|---|---|
| `setup_windows.bat` | Cài môi trường trên Windows (Python 3.10, PyTorch cu118, MMPose, ffmpeg, trọng số) |
| `cloud/setup_and_train.sh` | Cài + fine-tune trọn gói trên máy thuê GPU Linux |
| `lab/check_video.py` | Kiểm tra video quay mẫu trước khi train (độ dài, nét, cỡ mặt, nhìn thẳng, có lúc ngậm miệng, tiếng rõ) |
| `lab/finetune.py` | `prepare` → `train` (2 giai đoạn) → `select` (chọn checkpoint tốt nhất trên đoạn giữ lại) |
| `lab/train_entry.py` | Chạy `train.py` của MuseTalk với dữ liệu 1 người (không sửa mã gốc; vá lỗi mặt nạ miệng với mặt < 256px) |
| `lab/render.py` | Dựng video: khung mặt mượt, mặt nạ ghép mềm, chuyển ánh sáng, bơm hạt, làm mượt thời gian, trả khung thật lúc im lặng |
| `lab/evaluate.py` | **Chấm điểm theo 5 tiêu chí** (khẩu hình, độ nét miệng, ổn định, hòa trộn, cơ mặt) → HTML/JSON |
| `lab/words_align.py` | Ước lượng mốc thời gian từng chữ của câu thử (đọc bằng giọng offline) để chấm âm b/p/m, o/u, ph/v |

## 1. Quay video mẫu (quan trọng nhất)

- 1–3 phút, **1080p**, 25 hoặc 30 fps, mặt rộng **≥ 300px** (tốt nhất 400–600px), nhìn thẳng ống kính.
- Ánh sáng đều phía trước, nền gọn, micro cài áo, phòng yên tĩnh.
- Nói tự nhiên, **có ngắt nghỉ và ngậm miệng giữa các câu**, có các âm mở rộng (a, o) và khép môi (b, m, p).
- Có chớp mắt, thở, gật nhẹ — app dùng chính đoạn này làm trạng thái nghỉ khi avatar không nói.
- Đầu ít lắc, không che miệng, không đeo khẩu trang/micro trước miệng.
- **Chỉ dùng video của chính người dẫn hoặc người đã đồng ý bằng văn bản.**

Kiểm tra: `python -m lab.check_video --video quay_mau.mp4`

## 2. Chuẩn bị dữ liệu (`finetune prepare`)

1. Chuyển 25fps (crf 12) + tiếng 16kHz mono.
2. **Giữ lại 15% cuối (≥ 10s) không train** — dùng để chấm và chống học thuộc.
3. Cắt phần còn lại thành clip 10s (cắt chính xác từng khung, mã hóa lại).
4. Dò mặt S3FD + 68 điểm mốc DWPose cho mọi khung (giống MuseTalk), rồi **làm mượt điểm mốc theo thời gian**
   (Gaussian σ = 1 khung) → khung cắt không rung, nhãn khẩu hình ổn định hơn.
5. Đặc trưng âm thanh: Whisper-tiny (đa ngôn ngữ, 50 bước/giây → 2 bước/khung) do bộ nạp dữ liệu MuseTalk tính;
   mel-spectrogram 80 kênh cho SyncNet.

## 3. Huấn luyện (`finetune train`)

Khởi tạo từ trọng số MuseTalk 1.5 (không train lại từ đầu). Siêu tham số cho dữ liệu 1 người, ~1 phút:

| | Giai đoạn A (từng khung) | Giai đoạn B (16 khung + SyncNet) |
|---|---|---|
| Mục đích | Da, răng, vân môi của người này | Khép môi đúng lúc (b/p/m), mở/đóng mượt |
| Learning rate | 1e-5 (½ bản gốc), warmup 100, hằng số | 3e-6 (bản gốc 5e-6), warmup 50 |
| Số bước | 2000 | 1500 (× tích lũy gradient 4) |
| Batch | 8 / 8 / 4 tùy VRAM | 1 × 16 khung |
| L1 / VGG | 1.0 / 0.01 | 1.0 / 0.01 |
| GAN toàn mặt / GAN miệng | 0.01 / 0.01 (bật từ bước 300) | 0.01 / **0.02** (răng nét hơn) |
| SyncNet loss | 0 | **0.1** (gấp đôi bản gốc: ép khép môi) |
| Lưu checkpoint | mỗi 250 bước (kèm ảnh kiểm tra) | mỗi 250 bước |

Cấu hình tự chọn theo VRAM, tràn bộ nhớ thì tự hạ (`PROFILES` trong `lab/finetune.py`):
80GB → fp32 như bản gốc; 40–48GB → bf16; 24GB → bf16 + Adam 8-bit + chỉ lan truyền ngược 4/16 khung (cơ chế có sẵn của MuseTalk).

## 4. Chọn checkpoint + dựng video

`finetune select`: với mô hình gốc và **từng** checkpoint, dựng lại đoạn giữ lại bằng chính tiếng của nó, so khung-với-khung
với video thật (tương quan độ mở miệng, sai khác vùng miệng) + 5 tiêu chí. Chỉ nhận checkpoint **tốt hơn mô hình gốc** →
`best_unet.pth`.

Dựng: `python -m lab.render --video nguoi_dan.mp4 --audio cau.wav --out ra.mp4 --unet best_unet.pth`

Hậu xử lý (bật mặc định, `--blend musetalk` để so với cách gốc):
- khung mặt làm mượt theo thời gian; mã hóa ảnh tham chiếu bằng `mode()` thay vì lấy mẫu ngẫu nhiên;
- mặt nạ ghép: dải chuyển mềm thay đường cắt ngang, biên mờ theo cỡ mặt, làm mượt mặt nạ giữa các khung;
- chuyển ánh sáng tần số thấp từ khung gốc (giữ bóng dưới cằm, ánh sáng nghiêng);
- bơm lại nhiễu hạt thật của camera vào vùng da do mô hình vẽ (VAE làm mất hạt → "da nhựa");
- làm mượt latent theo thời gian `[0.15, 0.7, 0.15]` (bớt rung, vẫn giữ cú khép môi);
- im lặng ≥ 0,32s → trả về khung thật (chỉ khi khung gốc đang ngậm miệng) → không "mấp máy thừa".

## 5. Kết quả đo được (RTX 3050 6GB, mô hình gốc chưa fine-tune, video mẫu của MuseTalk + giọng Việt)

| Tiêu chí | MuseTalk gốc | Bản này |
|---|---|---|
| Âm b/p/m khép môi đúng lúc | 87% | 91–96% |
| Rung môi-cằm (p95) | 1.94 | 1.47 |
| Miệng đổi cỡ đột ngột / phút | 8.7 | 0 |
| Lệch màu viền ghép (ΔE) | −3.0 (trượt) | −1.2 |
| Tổng tiêu chí đạt | 18/24 | 20/24 |

4 mục còn trượt đều do video mẫu (người đứng cười, không nói, không chớp mắt) — video quay đúng hướng dẫn ở mục 1 sẽ khác.

Tốc độ trên RTX 3050 6GB (fp16, VRAM đỉnh 2.8GB): UNet 32 khung/s, **giải mã VAE 11 khung/s (nút thắt)** → ~7–8 khung/s
cả quy trình. Chưa đủ realtime 25 khung/s → dựng sẵn các câu kịch bản, chỉ dựng tức thời khi có bình luận.

## 5b. Dịch vụ "Avatar độc quyền" (người bán train, giao cho khách)

1. Khách gửi 2–5 phút video quay chuẩn **có tiếng** + **giấy đồng ý** của người trong video (ảnh/PDF), và mã máy
   (app > Giấy phép) nếu muốn khóa gói theo máy.
2. Train: máy thuê GPU (`cloud/setup_and_train.sh`, kết quả `best_unet.pth`) hoặc LoRA trên máy mình (`lab.lora_train`).
3. Đóng gói trên máy người bán (có `license_private.pem`): bấm đúp `dong-goi-avatar-doc-quyen.bat` (hỏi từng bước) hoặc
   `python dong_goi_avatar.py --trained best_unet.pth --video mat.mp4 --name "Chị Lan" --person "Họ tên" --consent dong_y.jpg [--machine MÃ]`
   - rút mô hình về dạng gọn `lab/unet_delta.py` (chỉ phần khác MuseTalk gốc: LoRA ~11MB thay vì 1,7GB),
   - chấm khẩu hình trước/sau trên cùng câu thử (b/p/m, ph/v, tròn môi...) + video so sánh 2 bên,
   - ký Ed25519 (khác miền với key bản quyền) -> `goi_avatar/<id>.lmavatar`. Cảnh báo nếu bản riêng chấm thấp hơn gốc.
4. Khách: Người dẫn ảo > Train riêng > **📥 Nhập avatar độc quyền**. App kiểm tra chữ ký, mã máy, mã băm từng file, cài vào
   `LiveMate-Avatar/doc_quyen/<id>/`, thêm vào thư viện (nhãn 💎) và gắn mô hình riêng vào ĐÚNG avatar đó: đổi sang avatar
   khác thì tự về mô hình gốc; tự xoay video giữa buổi live chỉ xoay giữa các video cùng mô hình.

## 6. Phát livestream (`lab/live.py`, app điều khiển qua `app/avatar_real.py`)

- Xuất ra **camera ảo "OBS Virtual Camera"** (cần cài OBS Studio) → khách chọn camera này trong TikTok LIVE Studio/OBS,
  giữ nguyên giỏ hàng và hiệu ứng của TikTok. Tiếng đi qua VB-Cable như cũ, do dịch vụ phát để khớp hình.
- **Không bao giờ đứng hình**: lúc không nói phát chính video gốc (chớp mắt, thở). Khung nghỉ giữ sẵn JPEG trong RAM → đều 25 khung/s.
  Hết câu, trạng thái nghỉ đi tiếp từ đúng khung gốc cuối câu; vào câu có hòa trộn 5 khung.
- **Dựng sẵn kịch bản** (nút trong app): mọi câu live tự động + câu đệm được đọc sẵn và dựng khi rảnh, lưu ở
  `%USERPROFILE%\LiveMate-Avatar\cache` → lúc live phát ngay, card chỉ dựng tức thời câu trả lời bình luận.
- **Câu đệm**: trả lời bình luận chưa dựng sẵn và card chậm → avatar nói ngay "Dạ, bạn đợi shop xíu nha" (đã dựng sẵn)
  trong lúc card dựng câu trả lời; vừa dựng vừa phát khi tốc độ đuổi kịp.
- **Tự phục hồi**: tràn VRAM → giảm batch dựng tiếp; dựng lỗi → vẫn phát tiếng trên khung gốc (không mất lời);
  tiến trình chết → app tự khởi động lại (tối đa 5 lần, giãn cách tăng dần); dịch vụ không phản hồi → app tự phát tiếng thường.
- Nút **Cài gói Avatar** chạy `setup_windows.bat`: tự tải uv (Python), ffmpeg, mã MuseTalk, PyTorch, trọng số (~12GB)
  — khách không cần cài Python/Git/CUDA.

- **Video mẫu đang nói** (thường gặp: khách quay mình nói để train): nếu phát nguyên làm trạng thái nghỉ thì miệng mấp máy
  mà không có tiếng → dịch vụ tự dựng 1 lần cả vòng nghỉ bằng mô hình với âm thanh im lặng (miệng ngậm, mắt/đầu/tay thật).
- GPU sinh mặt và CPU ghép ảnh chạy **song song** (3 luồng ghép); mặt nạ ghép mỗi khung gốc tính 1 lần rồi lưu;
  khung gốc đọc từ bộ đệm JPEG; các phép tần số thấp tính ở 1/4 độ phân giải.

Đo trên RTX 3050 6GB, video người dẫn 1080×1920: dựng 6,7 khung/s (trước tối ưu 1,6); lần đầu khởi động 149s
(chuẩn bị mặt + vòng nghỉ 1000 khung), các lần sau ~30s; câu đã dựng sẵn phát ngay; câu 13,7s dựng tức thời mất ~50s;
tiến trình bị tắt → tự chạy lại sau ~30s.

**Bắt buộc với video dùng để TRAIN**: phải thu được giọng nói khớp khẩu hình. `check_video` có mục
"Giọng nói khớp cử động miệng" (giọng phải to hơn ≥ 6 dB khi mở miệng so với khi ngậm) — video chỉ có hình
(micro tắt, mấp máy môi) vẫn dùng làm khuôn mặt avatar được nhưng KHÔNG được đem train (mô hình sẽ học sai).

## Phần cứng & xử lý lỗi

- **Train**: cần GPU ≥ 24GB (khuyên A100/H100 80GB hoặc A6000/L40S 48GB). Card khách (6–12GB) không train được.
  Thuê theo giờ (RunPod, Vast.ai, Lambda...): 1 người ~1–2 giờ GPU.
- **Dựng/suy luận**: 6GB chạy được (đỉnh 2.8GB), realtime cần card mạnh hơn (ước tính RTX 4070 trở lên) hoặc TensorRT cho VAE.
- **Tràn VRAM (OOM) khi train**: script tự hạ cấu hình. Tự chỉnh thêm: giảm `data.train_bs`, giảm `num_backward_frames`
  (giai đoạn B), bật `use_8bit_adam`, `mixed_precision: bf16`, đóng các app dùng GPU (hình nền động, trình duyệt).
- **Tràn VRAM khi dựng**: `--batch 4`; đóng hình nền động/OBS preview; mã ở đây đã nạp UNet qua CPU rồi mới đưa lên card ở fp16
  (script gốc nạp bản fp32 thẳng lên card → đỉnh ~6.4GB, tràn trên card 6GB và chậm gấp nhiều lần).
- **Lỗi mặt nạ miệng rỗng ("invalid face mask")**: mã gốc chỉ đúng với mặt ≥ 256px — đã vá trong `train_entry.py`,
  nhưng vẫn nên quay mặt ≥ 300px.
- Cài `bitsandbytes` bản mới sẽ tự nâng torch lên bản không có CUDA 11.8 → luôn dùng `bitsandbytes==0.43.3 --no-deps`.
