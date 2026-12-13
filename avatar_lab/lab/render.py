"""Dựng video avatar nói: video gốc của người dẫn + âm thanh bất kỳ -> video khớp khẩu hình.

  python -m lab.render --video nguoi_dan.mp4 --audio cau_tra_loi.wav --out ket_qua.mp4 [--unet unet_finetune.pth]

So với script gốc của MuseTalk, bản này sửa các lỗi hay bị lộ (theo bảng tiêu chí):
  * Khung mặt được làm mượt theo thời gian (hết rung/giật vùng miệng-cằm) và mã hóa ảnh tham chiếu ổn định (mode thay vì sample).
  * Mặt nạ ghép: thay đường cắt ngang cứng ở giữa mặt bằng dải chuyển mềm + biên mờ theo cỡ mặt, làm mượt mặt nạ giữa các khung.
  * Chuyển ánh sáng tần số thấp từ khung gốc sang vùng miệng mới (giữ bóng đổ dưới cằm, ánh sáng nghiêng).
  * Bơm lại nhiễu hạt của chính camera gốc vào vùng mô hình vẽ (VAE làm mịn mất hạt -> trông như nhựa).
  --blend musetalk để dựng theo cách gốc (so sánh A/B bằng lab.evaluate).
Kết quả khung i ứng với khung gốc Avatar.src(i): vòng phát XUÔI nối tại 2 thời điểm giống nhau nhất của video gốc
(không phát ngược như MuseTalk -> tay/đầu không bị "tua ngược"); video không có điểm nối đủ khớp thì mới phát qua lại.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .evaluate import avatar_home, find_ffmpeg, h264_args

EXTRA_MARGIN = 10  # v1.5: kéo khung xuống thêm để lấy trọn cằm (giống MuseTalk)
EXPAND = 1.5  # vùng lớn quanh mặt để ghép


def musetalk_dir() -> Path:
    return Path(os.environ.get("MUSETALK_DIR", avatar_home() / "MuseTalk"))


def enter_musetalk():
    """MuseTalk dùng đường dẫn tương đối ./models/... nên phải chạy trong thư mục của nó."""
    d = musetalk_dir()
    os.chdir(d)
    for p in (str(d), str(d / "musetalk" / "utils")):
        if p not in sys.path:
            sys.path.insert(0, p)
    os.environ["PATH"] = str(Path(find_ffmpeg()).parent) + os.pathsep + os.environ["PATH"]


# ---------------- tiện ích ----------------
def gauss_smooth(x: np.ndarray, sigma: float) -> np.ndarray:
    """Làm mượt theo trục thời gian (không lệch pha), xử lý biên bằng phản chiếu."""
    if sigma <= 0 or len(x) < 3:
        return x.astype(np.float64)
    r = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    pad = np.pad(x.astype(np.float64), [(r, r)] + [(0, 0)] * (x.ndim - 1), mode="reflect")
    out = np.empty_like(x, dtype=np.float64)
    for i in range(len(x)):
        out[i] = np.tensordot(k, pad[i:i + 2 * r + 1], axes=(0, 0))
    return out


def smooth_boxes(boxes: np.ndarray, sigma_pos: float = 1.5, sigma_size: float = 4.0) -> np.ndarray:
    """Làm mượt tâm (ít) và kích thước (nhiều) của khung mặt."""
    b = boxes.astype(np.float64)
    c = np.stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2], 1)
    s = np.stack([b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]], 1)
    c, s = gauss_smooth(c, sigma_pos), gauss_smooth(s, sigma_size)
    return np.round(np.concatenate([c - s / 2, c + s / 2], 1)).astype(np.int64)


def interp_missing(boxes: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if valid.all():
        return boxes
    if not valid.any():
        raise SystemExit("Không thấy khuôn mặt trong video gốc")
    idx = np.arange(len(boxes))
    out = boxes.astype(np.float64).copy()
    for k in range(4):
        out[:, k] = np.interp(idx, idx[valid], boxes[valid, k])
    return out


def crop_box(box, h, w, expand=EXPAND):
    x1, y1, x2, y2 = box
    xc, yc = (x1 + x2) // 2, (y1 + y2) // 2
    s = int(max(x2 - x1, y2 - y1) // 2 * expand)
    cb = [xc - s, yc - s, xc + s, yc + s]
    return cb


def safe_crop(img, box):
    """Cắt ảnh, tự đệm phản chiếu nếu khung vượt ra ngoài."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = box
    pad = max(0, -x1, -y1, x2 - w, y2 - h)
    if pad:
        img = cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_REFLECT)
        x1, y1, x2, y2 = x1 + pad, y1 + pad, x2 + pad, y2 + pad
    return img[y1:y2, x1:x2].copy()


def pipeline(items, fn, workers: int = 3, maxq: int = 24):
    """GPU sinh mặt (items) và CPU ghép ảnh (fn) chạy song song, trả kết quả ĐÚNG THỨ TỰ, từng cái một.

    items: iterator (i, face); fn(i, face) -> kết quả. OpenCV/numpy nhả GIL nên nhiều luồng ghép chạy thật sự song song.
    """
    import queue
    import threading
    q_in: queue.Queue = queue.Queue(maxsize=maxq)
    done: dict[int, object] = {}
    cond = threading.Condition()
    err: list[BaseException] = []
    END = object()

    def produce():
        try:
            for it in items:
                q_in.put(it)
        except BaseException as e:  # noqa: BLE001 - chuyển lỗi (vd tràn VRAM) về luồng chính
            err.append(e)
        finally:
            for _ in range(workers):
                q_in.put(END)

    def work():
        while True:
            it = q_in.get()
            if it is END:
                break
            try:
                r = fn(*it)
            except BaseException as e:  # noqa: BLE001
                err.append(e)
                r = None
            with cond:
                done[it[0]] = r
                cond.notify_all()
        with cond:
            done[-1] = done.get(-1, 0) + 1  # số luồng ghép đã xong
            cond.notify_all()

    ths = [threading.Thread(target=produce, daemon=True)] + [threading.Thread(target=work, daemon=True)
                                                             for _ in range(workers)]
    for t in ths:
        t.start()
    k = 0
    while True:
        with cond:
            while k not in done and done.get(-1, 0) < workers and not err:
                cond.wait(0.5)
            if err:
                raise err[0]
            if k not in done:
                break  # hết
            r = done.pop(k)
        yield r
        k += 1


def lowpass(img: np.ndarray, sigma: float, scale: int = 4) -> np.ndarray:
    """Gaussian tần số thấp tính ở 1/scale độ phân giải rồi phóng lại: nhanh ~16 lần, sai khác không đáng kể khi sigma lớn."""
    if sigma < 6:
        return cv2.GaussianBlur(img, (0, 0), sigma)
    h, w = img.shape[:2]
    small = cv2.resize(img, (max(1, w // scale), max(1, h // scale)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), sigma / scale)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


def paste(img, patch, box, alpha):
    """Ghép patch vào img tại box (cho phép box tràn ra ngoài ảnh) với mặt nạ alpha 0..1."""
    nz = cv2.findNonZero((alpha > 1e-3).astype(np.uint8))
    if nz is None:
        return img
    bx, by, bw, bh = cv2.boundingRect(nz)  # chỉ xử lý phần có mặt nạ (nửa dưới mặt) -> nhanh gấp đôi
    patch, alpha = patch[by:by + bh, bx:bx + bw], alpha[by:by + bh, bx:bx + bw]
    box = (box[0] + bx, box[1] + by, box[0] + bx + bw, box[1] + by + bh)
    h, w = img.shape[:2]
    x1, y1, x2, y2 = box
    sx1, sy1 = max(0, -x1), max(0, -y1)
    dx1, dy1, dx2, dy2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if dx2 <= dx1 or dy2 <= dy1:
        return img
    p = patch[sy1:sy1 + dy2 - dy1, sx1:sx1 + dx2 - dx1].astype(np.float32)
    a = alpha[sy1:sy1 + dy2 - dy1, sx1:sx1 + dx2 - dx1, None]
    roi = img[dy1:dy2, dx1:dx2].astype(np.float32)
    img[dy1:dy2, dx1:dx2] = np.clip(roi * (1 - a) + p * a, 0, 255).astype(np.uint8)
    return img


# ---------------- chuẩn bị avatar (làm 1 lần cho mỗi video gốc) ----------------
class Avatar:
    def __init__(self, video: str, cache_root: Path | None = None, fps: int = 25):
        self.video = str(Path(video).resolve())
        st = Path(video).stat()
        key = f"{Path(video).stem}_{int(st.st_size)}_{int(st.st_mtime)}"
        self.dir = (cache_root or avatar_home() / "avatars") / key
        self.fps = fps

    @property
    def ready(self) -> bool:
        return (self.dir / "meta.npz").exists() and (self.dir / "latents.pt").exists()

    def frame_paths(self) -> list[Path]:
        return sorted((self.dir / "frames").glob("*.png"))

    def jpg_path(self, j: int) -> Path:
        """Bản JPEG chất lượng cao của khung gốc j (tạo khi cần lần đầu)."""
        q = self.dir / "frames_jpg" / f"{j:06d}.jpg"
        if not q.exists():
            q.parent.mkdir(exist_ok=True)
            tmp = q.with_suffix(".tmp.jpg")
            cv2.imwrite(str(tmp), cv2.imread(str(self.paths[j])), [cv2.IMWRITE_JPEG_QUALITY, 95])
            tmp.replace(q)
        return q

    def frame(self, j: int) -> np.ndarray:
        return cv2.imread(str(self.jpg_path(j)))

    def prepare(self, vae, fp, parsing_mode="jaw", log=print):
        import torch
        from musetalk.utils.preprocessing import fa, model as dwpose
        from mmpose.apis import inference_topdown
        from mmpose.structures import merge_data_samples

        frames_dir = self.dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        if not any(frames_dir.iterdir()):
            log("Tách khung hình 25fps...")
            subprocess.run([find_ffmpeg(), "-v", "error", "-i", self.video, "-r", str(self.fps), "-start_number", "0",
                            "-compression_level", "1", str(frames_dir / "%06d.png")], check=True)
        paths = self.frame_paths()
        n = len(paths)
        log(f"Dò khuôn mặt {n} khung (S3FD + DWPose 68 điểm)...")
        boxes = np.zeros((n, 4), np.float64)
        lms = np.zeros((n, 68, 2), np.float32)
        valid = np.zeros(n, bool)
        shape = None
        for i, p in enumerate(paths):
            img = cv2.imread(str(p))
            shape = img.shape
            det = fa.get_detections_for_batch(np.asarray([img]))
            res = merge_data_samples(inference_topdown(dwpose, img))
            lm = res.pred_instances.keypoints[0][23:91].astype(np.float32)
            lms[i] = lm
            if det[0] is None:
                continue
            # cùng công thức khung mặt như MuseTalk (bbox_shift=0)
            half = lm[29]
            half_dist = lm[:, 1].max() - half[1]
            upper = max(0, half[1] - half_dist)
            b = (lm[:, 0].min(), upper, lm[:, 0].max(), lm[:, 1].max())
            if b[3] - b[1] <= 0 or b[2] - b[0] <= 0 or b[0] < 0:
                b = det[0]
            boxes[i] = b
            valid[i] = True
            if i % 100 == 0:
                log(f"  {i}/{n}")
        raw = interp_missing(boxes, valid)
        smooth = smooth_boxes(raw)
        h, w = shape[:2]
        smooth[:, 3] = np.minimum(smooth[:, 3] + EXTRA_MARGIN, h)  # giống v1.5: thêm lề dưới cằm
        raw_m = raw.copy()
        raw_m[:, 3] = np.minimum(raw_m[:, 3] + EXTRA_MARGIN, h)

        log("Mã hóa ảnh tham chiếu (VAE)...")
        lat = []
        with torch.no_grad():
            for i, p in enumerate(paths):
                img = cv2.imread(str(p))
                face = cv2.resize(safe_crop(img, smooth[i]), (256, 256), interpolation=cv2.INTER_LANCZOS4)
                lat.append(encode_for_unet(vae, face).cpu().half())
        torch.save(torch.cat(lat), self.dir / "latents.pt")

        log("Tạo mặt nạ ghép (face parsing)...")
        masks_dir = self.dir / "masks"
        masks_dir.mkdir(exist_ok=True)
        from PIL import Image
        for i, p in enumerate(paths):
            img = cv2.imread(str(p))
            cb = crop_box(smooth[i], h, w)
            large = safe_crop(img, cb)
            seg = fp(Image.fromarray(large[:, :, ::-1]), mode=parsing_mode)
            seg = np.array(seg.resize((large.shape[1], large.shape[0])))
            cv2.imwrite(str(masks_dir / f"{i:06d}.png"), seg)
        np.savez(self.dir / "meta.npz", boxes=smooth, boxes_raw=raw_m.astype(np.int64), lms=lms, valid=valid,
                 shape=np.array(shape))
        log(f"Avatar sẵn sàng: {self.dir}")

    def load(self):
        import torch
        m = np.load(self.dir / "meta.npz")
        self.boxes, self.boxes_raw, self.lms = m["boxes"], m["boxes_raw"], m["lms"]
        self.shape = tuple(m["shape"])
        self.latents = torch.load(self.dir / "latents.pt")
        self.paths = self.frame_paths()
        self.n = len(self.paths)
        # khung gốc nào đang ngậm miệng (độ hở môi trong / bề rộng mặt, 68 điểm) -> mới dùng làm trạng thái nghỉ
        fw = np.linalg.norm(self.lms[:, 16] - self.lms[:, 0], axis=1) + 1e-6
        ap = np.linalg.norm(self.lms[:, [61, 62, 63]] - self.lms[:, [67, 66, 65]], axis=2).mean(1) / fw
        self.src_closed = ap < 0.025
        self.order, self.loop_tag = self._loop_order()
        self.cycle = len(self.order)
        return self

    def src(self, k: int) -> int:
        """Khung gốc cho khung phát thứ k."""
        return int(self.order[k % self.cycle])

    def ref_closed(self) -> np.ndarray | None:
        """Mỗi khung gốc j -> khung NGẬM MIỆNG có tư thế đầu giống nhất (so 48 điểm mốc ngoài miệng, đã chuẩn hóa).

        MuseTalk dùng chính khung j (kể cả cái miệng) làm ảnh tham chiếu -> nếu người trong video gốc đang nói, mô hình
        chép luôn độ mở miệng cũ thay vì nghe theo tiếng mới (lệch tiếng-hình, b/p/m không khép). Lúc train, ảnh tham
        chiếu vốn là một khung KHÁC cùng video, nên dùng khung ngậm miệng là đúng cách mô hình đã học."""
        if getattr(self, "_ref", None) is not None:
            return self._ref
        closed = np.flatnonzero(self.src_closed)
        if len(closed) < 3:
            self._ref = None
            return None
        p = self.lms[:, :48].astype(np.float32)  # đường viền mặt, lông mày, mũi, mắt (bỏ miệng 48..67)
        p = p - p.mean(1, keepdims=True)
        p = p / (np.linalg.norm(p, axis=(1, 2), keepdims=True) + 1e-6)
        f = p.reshape(len(p), -1)
        d = ((f[:, None, :] - f[None, closed, :]) ** 2).sum(-1)  # (n, số khung ngậm miệng)
        self._ref = closed[np.argmin(d, axis=1)]
        self._ref[self.src_closed] = np.flatnonzero(self.src_closed)  # khung đã ngậm miệng: giữ chính nó
        return self._ref

    def _loop_order(self):
        """Tìm đoạn [a, b) dài nhất (≥ 60% video) mà khung b gần giống khung a nhất (so cả 2 khung kề bên để khớp
        cả hướng chuyển động) -> phát a..b-1 rồi quay về a: chỗ nối chỉ "nhảy" cỡ 1–2 khung chuyển động bình thường,
        mắt thường không thấy. Không có điểm nối đủ khớp -> phát qua lại (pingpong) như cũ. Lưu loop.json."""
        q = self.dir / "loop.json"
        n = self.n
        if q.exists():
            d = json.loads(q.read_text(encoding="utf-8"))
            if d.get("n") == n:
                return self._order_from(d), d["tag"]
        sw = 64
        h, w = self.shape[:2]
        sh = max(16, round(sw * h / w))
        X = np.stack([cv2.resize(cv2.imread(str(self.jpg_path(j)), cv2.IMREAD_GRAYSCALE), (sw, sh),
                                 interpolation=cv2.INTER_AREA) for j in range(n)]).reshape(n, -1).astype(np.float32)
        sq = (X * X).sum(1)
        D = np.sqrt(np.maximum(sq[:, None] + sq[None, :] - 2 * X @ X.T, 0) / X.shape[1])  # RMS khác biệt điểm ảnh
        motion = float(np.median(np.diag(D, 1)))  # khác biệt giữa 2 khung liền nhau (chuyển động bình thường)
        min_len = int(0.6 * n)
        d = {"n": n, "motion": round(motion, 3)}
        if n >= 50 and min_len >= 25:
            C = D[1:-1, 1:-1] + D[:-2, :-2] + D[2:, 2:]  # C[a-1, b-1]: so khung (a-1,a,a+1) với (b-1,b,b+1)
            A, B = np.indices(C.shape)
            C = np.where(B - A >= min_len, C, np.inf) / 3
            a, b = np.unravel_index(np.argmin(C), C.shape)
            cost = float(C[a, b])
            a, b = int(a) + 1, int(b) + 1
            d.update(a=a, b=b, cost=round(cost, 3), ratio=round(cost / max(motion, 1e-6), 2))
            if cost <= 2.0 * motion:
                d.update(mode="loop", tag=f"loop{a}-{b}")
        if d.get("mode") != "loop":
            # không nối vòng xuôi được -> phát qua lại, nhưng ĐỔI CHIỀU ở lúc người trong video đứng yên nhất
            # (đầu/tay gần như không cử động -> đổi chiều trông như một nhịp ngừng tự nhiên, không thấy "tua ngược")
            m = np.convolve(np.r_[np.diag(D, 1), np.diag(D, 1)[-1]], np.ones(5) / 5, mode="same")
            edge = max(1, int(0.2 * n))
            pa = int(np.argmin(m[:edge]))
            pb = n - edge + int(np.argmin(m[n - edge:]))
            d.update(mode="pingpong", pa=pa, pb=pb, tag=f"pp{pa}-{pb}",
                     turn_motion=round(float((m[pa] + m[pb]) / 2 / max(motion, 1e-6)), 2),
                     old_turn_motion=round(float((m[0] + m[-1]) / 2 / max(motion, 1e-6)), 2))
        q.write_text(json.dumps(d), encoding="utf-8")
        return self._order_from(d), d["tag"]

    def _order_from(self, d: dict) -> np.ndarray:
        if d.get("mode") == "loop":
            return np.arange(d["a"], d["b"])
        pa, pb = d.get("pa", 0), d.get("pb", self.n - 1)
        return np.r_[np.arange(pa, pb + 1), np.arange(pb, pa - 1, -1)]


def encode_for_unet(vae, face_bgr: np.ndarray):
    """[ảnh che nửa dưới | ảnh đầy đủ] -> latent 8 kênh. Dùng mode() (ổn định) thay vì sample() (nhiễu ngẫu nhiên)."""
    import torch
    sf = vae.vae.config.scaling_factor

    def enc(x):
        return vae.vae.encode(x.to(vae.vae.dtype)).latent_dist.mode() * sf

    with torch.no_grad():
        masked = vae.preprocess_img(face_bgr, half_mask=True)
        full = vae.preprocess_img(face_bgr, half_mask=False)
        return torch.cat([enc(masked), enc(full)], dim=1)


# ---------------- ghép mặt ----------------
class Compositor:
    def __init__(self, avatar: Avatar, mode: str = "pro", grain: float = 1.0, light: float = 0.8, fp=None):
        self.a = avatar
        self.fp = fp  # chế độ musetalk: tính mặt nạ trực tiếp như script gốc
        self.mode = mode
        self.grain = grain
        self.light = light
        self.chin = 0.0  # chỉnh cằm: kéo dãn (+) / thu (−) nửa dưới mặt AI vẽ theo chiều dọc, tỉ lệ chiều cao khung mặt
        self._mask_cache: dict[int, np.ndarray] = {}

    def raw_mask(self, j: int) -> np.ndarray:
        if j not in self._mask_cache:
            if len(self._mask_cache) > 32:
                self._mask_cache.clear()
            self._mask_cache[j] = cv2.imread(str(self.a.dir / "masks" / f"{j:06d}.png"), cv2.IMREAD_GRAYSCALE)
        return self._mask_cache[j]

    def blend_mask(self, j: int, cb, box, large=None) -> np.ndarray:
        """Mặt nạ alpha (float 0..1) trong hệ tọa độ vùng lớn cb. Chế độ pro: chỉ phụ thuộc khung gốc j -> lưu đĩa."""
        if self.mode == "pro":
            q = self.a.dir / "masks_blend" / f"{j:06d}.png"
            size = cb[2] - cb[0]
            if q.exists():
                m = cv2.imread(str(q), cv2.IMREAD_GRAYSCALE)
                if m is not None and m.shape[0] == size:
                    return m.astype(np.float32) / 255
            m = self._blend_mask(j, cb, box, large)
            q.parent.mkdir(exist_ok=True)
            # nhiều luồng ghép có thể cùng tính 1 khung gốc j (vòng phát qua lại) -> file tạm riêng mỗi luồng;
            # Windows không cho đổi tên đè khi luồng khác đang ghi/đọc -> bỏ qua, mặt nạ vẫn đúng (cùng j)
            tmp = q.with_name(f"{q.stem}.{threading.get_ident()}.tmp.png")
            try:
                cv2.imwrite(str(tmp), np.round(m * 255).astype(np.uint8))
                tmp.replace(q)
            except OSError:
                tmp.unlink(missing_ok=True)
            return m
        return self._blend_mask(j, cb, box, large)

    def _blend_mask(self, j: int, cb, box, large=None) -> np.ndarray:
        size = cb[2] - cb[0]
        if self.mode != "pro" and self.fp is not None and large is not None:
            from PIL import Image
            seg = self.fp(Image.fromarray(large[:, :, ::-1]), mode="jaw")
            seg = np.array(seg.resize((large.shape[1], large.shape[0]))).astype(np.float32) / 255
        else:
            seg = self.raw_mask(j).astype(np.float32) / 255
            if seg.shape[0] != size:
                seg = cv2.resize(seg, (size, size))
        if self.mode == "pro":  # làm mượt mặt nạ giữa các khung lân cận
            acc, wsum = seg.copy(), 1.0
            for d, wt in ((-2, .5), (-1, 1.), (1, 1.), (2, .5)):
                k = j + d
                if 0 <= k < self.a.n:
                    acc += wt * cv2.resize(self.raw_mask(k), seg.shape[::-1]).astype(np.float32) / 255
                    wsum += wt
            seg = acc / wsum
        x, y, x1, y1 = [v - o for v, o in zip(box, (cb[0], cb[1], cb[0], cb[1]))]
        m = np.zeros_like(seg)
        m[max(0, y):y1, max(0, x):x1] = seg[max(0, y):y1, max(0, x):x1]  # chỉ trong khung mặt
        hh = m.shape[0]
        top = int(hh * 0.5)
        if self.mode == "pro":
            # dải chuyển mềm quanh đường ranh giữa mặt thay cho đường cắt thẳng
            ramp = 0.08 * hh
            yy = np.arange(hh, dtype=np.float32)[:, None]
            t = np.clip((yy - (top - ramp)) / (2 * ramp), 0, 1)
            m *= t * t * (3 - 2 * t)
            k = int(0.06 * size) // 2 * 2 + 1
            m = cv2.GaussianBlur(m, (k, k), 0)
        else:  # cách gốc của MuseTalk
            m[:top] = 0
            k = int(0.05 * size // 2 * 2) + 1
            m = cv2.GaussianBlur(m, (k, k), 0)
        return np.clip(m, 0, 1)

    def compose(self, i: int, gen_face: np.ndarray, gate: float = 1.0) -> np.ndarray:
        j = self.a.src(i)
        frame = self.a.frame(j)
        h, w = frame.shape[:2]
        if gate < 1 and not self.a.src_closed[j]:
            gate = 1.0  # khung gốc đang hở miệng (cười, nói) -> không dùng làm trạng thái nghỉ
        if gate <= 0.001:
            return frame  # im lặng: khung thật
        box = self.a.boxes[j] if self.mode == "pro" else self.a.boxes_raw[j]
        x1, y1, x2, y2 = [int(v) for v in box]
        bw, bh = x2 - x1, y2 - y1
        interp = cv2.INTER_LANCZOS4 if self.mode == "pro" else cv2.INTER_LINEAR
        face = cv2.resize(gen_face, (bw, bh), interpolation=interp)
        if abs(self.chin) > 1e-3:  # giữ nửa trên (mắt, mũi) đứng yên, chỉ dãn/thu phần dưới (miệng, cằm)
            top = bh // 2
            low_h = max(2, int(round((bh - top) * (1 + self.chin))))
            low = cv2.resize(face[top:], (bw, low_h), interpolation=interp)
            low = low[:bh - top] if low_h >= bh - top else np.vstack([low, np.repeat(low[-1:], bh - top - low_h, 0)])
            face = np.vstack([face[:top], low])
        cb = crop_box(box, h, w)
        large = safe_crop(frame, cb)
        ox, oy = x1 - cb[0], y1 - cb[1]
        orig_face = large[oy:oy + bh, ox:ox + bw]
        if self.mode == "pro" and orig_face.shape[:2] == face.shape[:2]:
            face = self.match_light_grain(face, orig_face, j, (x1, y1))
        pasted = large.copy()
        pasted[oy:oy + bh, ox:ox + bw] = face
        alpha = self.blend_mask(j, cb, (x1, y1, x2, y2), large) * gate
        return paste(frame, pasted, cb, alpha)

    def mouth_region(self, j: int, origin, shape) -> np.ndarray:
        """Vùng miệng-cằm (0..1) nơi hình dạng được phép khác gốc: không chép ánh sáng/hạt chi tiết vào đây."""
        sc = 4  # tính ở 1/4 độ phân giải (giãn bằng nhân elip lớn rất chậm ở 1080p)
        lips = (self.a.lms[j] - np.array(origin, np.float32))[48:68]
        w = lips[:, 0].max() - lips[:, 0].min()
        m = np.zeros((shape[0] // sc + 1, shape[1] // sc + 1), np.float32)
        cv2.fillConvexPoly(m, cv2.convexHull(np.round(lips / sc).astype(np.int32)), 1.0)
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(w * 0.35 / sc) | 1, int(w * 0.6 / sc) | 1)))
        m = cv2.GaussianBlur(m, (0, 0), max(0.5, w * 0.12 / sc))
        return cv2.resize(m, (shape[1], shape[0]), interpolation=cv2.INTER_LINEAR)

    def match_light_grain(self, face: np.ndarray, orig: np.ndarray, j: int, origin) -> np.ndarray:
        f = face.astype(np.float32)
        o = orig.astype(np.float32)
        mouth = self.mouth_region(j, origin, face.shape[:2])
        skin = (1 - mouth)[..., None]
        # 1) ánh sáng tần số thấp: lấy từ khung gốc ở vùng da, giữ nguyên ở vùng miệng
        sig = max(2.0, face.shape[1] * 0.06)
        f = f + self.light * skin * (lowpass(o, sig) - lowpass(f, sig))
        # 2) nhiễu hạt: VAE làm mịn mất hạt -> bơm lại hạt thật của camera (vùng da) / hạt giả cùng độ lớn (vùng miệng)
        if self.grain > 0:
            lum = np.array([0.114, 0.587, 0.299], np.float32)  # BGR -> độ sáng; hạt camera chủ yếu ở kênh sáng
            go, gf = o @ lum, f @ lum
            hp_o = go - cv2.GaussianBlur(go, (0, 0), 1.0)
            hp_f = gf - cv2.GaussianBlur(gf, (0, 0), 1.0)
            sk = skin[..., 0] > 0.5
            s_o = float(np.std(hp_o[sk])) if sk.any() else float(np.std(hp_o))
            s_f = float(np.std(hp_f[sk])) if sk.any() else float(np.std(hp_f))
            add = np.sqrt(max(0.0, s_o ** 2 - s_f ** 2))
            if add > 0.05 and s_o > 1e-3:
                real = np.clip(hp_o, -2.5 * s_o, 2.5 * s_o) * (add / s_o)  # cắt đỉnh để không chép nét cạnh cũ
                fake = np.random.normal(0, add, face.shape[:2]).astype(np.float32)
                f = f + self.grain * (skin[..., 0] * real + (1 - skin[..., 0]) * fake)[..., None]
        return np.clip(f, 0, 255).astype(np.uint8)


# ---------------- suy luận ----------------
class Renderer:
    def __init__(self, unet_path: str | None = None, fp16: bool = True, batch_size: int = 8, log=print):
        enter_musetalk()
        import torch
        from diffusers import UNet2DConditionModel
        from transformers import WhisperModel
        from musetalk.models.unet import PositionalEncoding
        from musetalk.models.vae import VAE
        from musetalk.utils.audio_processor import AudioProcessor
        self.torch = torch
        self.log = log
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.dtype = torch.float16 if fp16 and self.device.type == "cuda" else torch.float32
        # Nạp UNet trên CPU rồi mới đưa lên card ở fp16: script gốc nạp thẳng bản fp32 lên card (đỉnh ~6.4GB) -> tràn VRAM 6GB
        cfg = json.loads(Path("models/musetalkV15/musetalk.json").read_text())
        unet = UNet2DConditionModel(**cfg)
        from .unet_delta import is_delta, load_state
        if unet_path and is_delta(unet_path):  # mô hình train riêng dạng gọn (gốc + phần chênh)
            sd = load_state(unet_path, "models/musetalkV15/unet.pth")
        else:
            sd = torch.load(str(unet_path or "models/musetalkV15/unet.pth"), map_location="cpu")
        unet.load_state_dict(sd)
        del sd
        self.unet = unet.to(self.dtype).to(self.device).eval()
        self.vae = VAE(model_path="models/sd-vae")
        self.vae.vae = self.vae.vae.to(self.device, self.dtype).eval()
        self.pe = PositionalEncoding(d_model=384).to(self.device, self.dtype)
        self.audio = AudioProcessor(feature_extractor_path="models/whisper")
        self.whisper = WhisperModel.from_pretrained("models/whisper").to(self.device, self.dtype).eval()
        self.whisper.requires_grad_(False)
        self._fp = None
        self.batch = batch_size
        # ảnh tham chiếu ngậm miệng (xem Avatar.ref_closed). Đo A/B trên video mẫu: lệch tiếng-hình -40 -> 0 ms nhưng
        # hàm mở kém hơn (0.28 -> 0.19), tổng điểm như nhau -> để tắt mặc định, bật bằng --ref-closed
        self.ref_closed = False
        self.sharp = 0.0  # 0 = tắt; 0..1 = độ làm nét miệng (Real-ESRGAN, xem sharpen.py)
        self._sr = None
        if self.device.type == "cuda":
            torch.cuda.empty_cache()
            log(f"VRAM đang dùng: {torch.cuda.memory_allocated() / 2**30:.2f} GB")

    @staticmethod
    def audio_len(path: str) -> float:
        import librosa
        return float(librosa.get_duration(path=path))

    @property
    def fp(self):
        if self._fp is None:
            from musetalk.utils.face_parsing import FaceParsing
            self._fp = FaceParsing(left_cheek_width=90, right_cheek_width=90)
        return self._fp

    def free_detectors(self):
        """Bỏ mô hình dò mặt (chỉ cần lúc chuẩn bị avatar) khỏi VRAM."""
        import gc
        import musetalk.utils.preprocessing as pp
        pp.model = pp.fa = None
        self._fp = None
        gc.collect()
        self.torch.cuda.empty_cache()

    def avatar(self, video: str) -> Avatar:
        a = Avatar(video)
        if not a.ready:
            a.prepare(self.vae, self.fp, log=self.log)
            self.free_detectors()
        return a.load()

    def faces(self, audio_path: str, avatar: Avatar, temporal: float = 0.15, offset: int = 0, calm=None,
              loop: int = 0):
        """Sinh lần lượt các mặt 256x256 (BGR) theo audio.

        temporal: làm mượt latent với khung kề bên (w = [a, 1-2a, a]) — MuseTalk sinh từng khung độc lập nên
        hình miệng hơi "rung"; a nhỏ (0.1–0.2) giảm rung mà vẫn giữ cú khép môi nhanh của b/p/m.
        calm: mảng 0..1 theo khung (1 = đang ngừng nói) -> ở đó dùng mặt thật đang ngậm miệng để miệng nghỉ yên.
        """
        torch = self.torch
        feats, length = self.audio.get_audio_feature(audio_path)
        chunks = self.audio.get_whisper_chunk(feats, self.device, self.dtype, self.whisper, length, fps=25,
                                              audio_padding_length_left=2, audio_padding_length_right=2)
        lat = avatar.latents
        n = len(chunks)
        # ảnh tham chiếu (kênh 4..8) = khung NGẬM MIỆNG cùng tư thế đầu -> AI không chép miệng đang nói của video gốc.
        # Bật cho mọi khung (--ref-closed) hoặc chỉ ở khoảng ngừng nói (calm ≥ 0.5): lúc im lặng miệng nghỉ khép.
        quiet = np.zeros(n, bool)
        if calm is not None:
            m = min(n, len(calm))
            quiet[:m] = np.asarray(calm[:m]) >= 0.5
        if self.ref_closed:
            quiet[:] = True
        ref = avatar.ref_closed() if quiet.any() else None
        t0 = torch.tensor([0], device=self.device)
        preds = []
        with torch.no_grad():
            for s in range(0, n, self.batch):  # UNet nhanh (~30fps): sinh hết latent trước
                rng = range(s, min(n, s + self.batch))
                idx = [avatar.src(i + offset) for i in rng]  # khung i dùng ảnh gốc src(i+offset)
                lb = lat[idx]
                if ref is not None and quiet[s:s + len(idx)].any():
                    rix = [int(ref[j]) if quiet[i] else j for i, j in zip(rng, idx)]
                    lb = torch.cat([lb[:, :4], lat[rix][:, 4:]], 1)
                lb = lb.to(self.device, self.dtype)
                ab = self.pe(chunks[s:s + len(idx)].to(self.device, self.dtype))
                preds.append(self.unet(lb, t0, encoder_hidden_states=ab).sample)
            P = torch.cat(preds)
            if temporal > 0 and n > 2:
                a = float(temporal)
                Q = P.clone()
                Q[1:-1] = a * P[:-2] + (1 - 2 * a) * P[1:-1] + a * P[2:]
                P = Q
            if calm is not None and n > 2 and float(np.max(calm[:n], initial=0)) > 0:
                if ref is not None:
                    P = self._rest(P, calm, n, avatar, ref, lat, offset, loop=loop)
            sr = self._sharpener(avatar) if self.sharp > 0 else None
            for s in range(0, n, self.batch):  # VAE chậm hơn: giải mã theo lô
                img = self._decode(P[s:s + self.batch])  # RGB 0..1 trong card
                if sr is not None:  # làm nét ngay trong card, xuất thẳng cỡ mặt thật (khỏi phóng 256 -> 500px)
                    img = sr(img)
                arr = (img.float().permute(0, 2, 3, 1).cpu().numpy() * 255).round().astype(np.uint8)[..., ::-1]
                for f in arr:
                    yield np.ascontiguousarray(f)

    @staticmethod
    def _rest(P, calm, n: int, avatar: "Avatar", ref, lat, offset: int, hold: int = 50, xf: int = 6, loop: int = 0):
        """MuseTalk nghe tiếng im lặng vẫn vẽ miệng hé, mấp máy -> lúc ngừng nói chuyển sang mặt THẬT đang ngậm miệng.
        Mỗi khoảng lặng dùng MỘT khung ngậm miệng (cùng tư thế đầu với khung giữa đoạn): miệng nghỉ yên và nét.
        Khoảng lặng dài (vòng nghỉ) chia khúc ~hold khung, mỗi khúc một khung ngậm miệng hợp tư thế, chuyển mềm xf khung
        (hai miệng đều khép nên trộn không lộ chồng hình) -> không bị đơ cứng. loop > 0: vòng nghỉ phát lặp, cuối vòng
        chuyển về đúng miệng đầu vòng để chỗ nối không giật.
        (Đã thử làm mượt Gauss theo thời gian / đổi khung tham chiếu từng khung: môi nhòe, chồng hình.)"""
        import torch
        from .evaluate import runs
        w = np.zeros(n, np.float32)
        m = min(n, len(calm))
        w[:m] = np.clip(calm[:m], 0, 1)
        w = np.clip((w - 0.25) / 0.5, 0, 1)  # chuyển ~2 khung như miệng khép thật (chậm hơn -> lộ 2 lớp môi lúc trộn)
        out = P.clone()
        for i0, i1 in runs(w > 0):
            k = max(1, round((i1 - i0) / hold))
            cuts = np.linspace(i0, i1, k + 1).round().astype(int)
            refs = [lat[int(ref[avatar.src((a + b) // 2 + offset)])][4:].to(P.device, P.dtype)
                    for a, b in zip(cuts[:-1], cuts[1:])]
            R = torch.stack([refs[min(k - 1, int(np.searchsorted(cuts, i, side="right")) - 1)] for i in range(i0, i1)])
            for c in range(1, k):  # chuyển mềm giữa hai khúc
                b = int(cuts[c])
                for t in range(-(xf // 2), xf - xf // 2):
                    i = b + t
                    if i0 <= i < i1:
                        a = (t + xf // 2 + 0.5) / xf
                        R[i - i0] = (1 - a) * refs[c - 1] + a * refs[c]
            if loop and i0 == 0 and i1 >= loop and k > 1:
                for i in range(max(0, loop - xf), i1):
                    a = min(1.0, (i - (loop - xf) + 0.5) / xf)
                    R[i] = (1 - a) * R[i] + a * refs[0]
            wt = torch.tensor(w[i0:i1], device=P.device, dtype=P.dtype).view(-1, 1, 1, 1)
            out[i0:i1] = P[i0:i1] + wt * (R - P[i0:i1])
        return out

    def silence_plan(self, audio_path: str, n: int, avatar: "Avatar", offset: int = 0, closed_frac: float = 0.85):
        """Kế hoạch cho các khoảng ngừng nói: (gates, calm).
        Mỗi khoảng lặng chọn MỘT cách hiện cho cả đoạn: khung thật nếu khung gốc gần như toàn ngậm miệng, ngược lại
        dùng mặt AI đã làm mượt (calm). Trước đây đổi qua lại thật/AI theo từng khung -> miệng giật lúc im lặng."""
        from .evaluate import runs
        g = self.silence_gate(audio_path, n)
        calm = (1.0 - g).astype(np.float32)
        if len(g):
            closed = np.array([bool(avatar.src_closed[avatar.src(offset + i)]) for i in range(len(g))])
            for i0, i1 in runs(g < 0.999):
                if closed[i0:i1].mean() < closed_frac:
                    g[i0:i1] = 1.0
        return g, calm

    def _decode(self, latents):
        """Latent -> ảnh RGB 0..1, vẫn trong card. (Đã thử chỉ giải mã nửa dưới: nhanh hơn 13% nhưng nửa trên AI vẽ
        lệch ảnh gốc ~9/255 ở video thật -> lộ vùng má/mũi; giữ giải mã đầy đủ cho nét và khớp.)"""
        img = self.vae.vae.decode((latents / self.vae.scaling_factor).to(self.vae.vae.dtype)).sample
        return (img / 2 + 0.5).clamp(0, 1)

    def _sharpener(self, avatar):
        """Bộ làm nét, cỡ ra = cỡ mặt lớn nhất của video (làm tròn 32, 256..1024)."""
        boxes = np.asarray(avatar.boxes, np.float32)
        size = int(np.ceil(max((boxes[:, 2] - boxes[:, 0]).max(), (boxes[:, 3] - boxes[:, 1]).max()) / 32) * 32)
        size = max(256, min(1024, size))
        if self._sr is None or self._sr.out != size or abs(self._sr.strength - self.sharp) > 1e-6:
            from .sharpen import WEIGHTS, Sharpener
            w = musetalk_dir() / WEIGHTS
            if not w.exists():  # gói Avatar cài từ bản cũ: tự tải mô hình làm nét (~5MB)
                try:
                    from .download_weights import URLS, fetch
                    url = next(u for u, rel in URLS if rel == WEIGHTS)
                    self.log("Tải mô hình làm nét miệng (~5MB)...")
                    fetch(url, w)
                except Exception as e:  # noqa: BLE001 - không có mạng: chạy tiếp không làm nét
                    self.log(f"Không tải được mô hình làm nét ({e}) — tạm tắt làm nét.")
                    self.sharp = 0.0
                    return None
            self._sr = Sharpener(musetalk_dir(), self.device, self.dtype, strength=self.sharp, out=size)
        return self._sr

    @staticmethod
    def silence_gate(audio_path: str, n: int, fps: float = 25, min_sil: float = 0.32, ramp: int = 3) -> np.ndarray:
        """1 = dùng miệng do AI vẽ, 0 = dùng khung thật (đoạn im lặng dài): miệng nghỉ tự nhiên, không mấp máy thừa."""
        from .evaluate import frame_envelope, read_audio, runs, speech_mask
        env = frame_envelope(read_audio(audio_path), 16000, fps, n)
        sp = speech_mask(env)
        g = np.ones(n, np.float32)
        for i0, i1 in runs(sp, False):
            if (i1 - i0) / fps >= min_sil:
                a, b = i0 + 2, i1 - 2  # chừa 80ms để miệng khép/mở theo tiếng
                g[a:b] = 0
        k = np.ones(2 * ramp + 1, np.float32) / (2 * ramp + 1)
        return np.convolve(np.pad(g, ramp, mode="edge"), k, mode="valid")

    def render(self, video: str, audio: str, out: str, mode: str = "pro", grain: float = 1.0, light: float = 0.8,
               temporal: float = 0.15, gate: bool = True) -> dict:
        audio, out = str(Path(audio).resolve()), str(Path(out).resolve())
        av = self.avatar(video)
        comp = Compositor(av, mode=mode, grain=grain, light=light, fp=self.fp if mode != "pro" else None)
        h, w = av.shape[:2]
        tmp = out + ".video.mp4"
        enc = subprocess.Popen([find_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                                "-r", "25", "-i", "-", *h264_args(16),
                                "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE)
        t_gen = t_comp = 0.0
        n = 0
        t = time.perf_counter()
        pro = mode == "pro"
        n_est = int(self.audio_len(audio) * 25)
        gates, calm = self.silence_plan(audio, n_est, av) if (pro and gate) else (None, None)
        def job(i, face):
            g = float(gates[i]) if gates is not None and i < len(gates) else 1.0
            return comp.compose(i, face, g)

        faces = enumerate(self.faces(audio, av, temporal=temporal if pro else 0, calm=calm))
        for frame in pipeline(faces, job, workers=3):
            enc.stdin.write(frame.tobytes())
            n += 1
        t_gen = t_comp = (time.perf_counter() - t) / 2  # chạy song song: chỉ còn tổng thời gian có ý nghĩa
        enc.stdin.close()
        enc.wait()
        subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-i", tmp, "-i", audio, "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out], check=True)
        os.remove(tmp)
        stats = {"frames": n, "gen_fps": n / t_gen if t_gen else 0, "compose_fps": n / t_comp if t_comp else 0,
                 "total_fps": n / (t_gen + t_comp) if n else 0, "out": out, "avatar_cache": str(av.dir), "mode": mode}
        self.log(json.dumps(stats, ensure_ascii=False))
        return stats


def bench(r: "Renderer", video: str, n: int = 96) -> dict:
    """Đo tốc độ từng khâu: UNet, giải mã VAE, ghép ảnh (CPU)."""
    torch = r.torch
    av = r.avatar(video)
    comp = Compositor(av)
    t0 = torch.tensor([0], device=r.device)
    feats = torch.randn(r.batch, 50, 384, device=r.device, dtype=r.dtype)
    lat = av.latents[: r.batch].to(r.device, r.dtype)
    if lat.shape[0] < r.batch:
        lat = lat.repeat(r.batch, 1, 1, 1)[: r.batch]
    sync = torch.cuda.synchronize if r.device.type == "cuda" else (lambda: None)
    tu = tv = tc = 0.0
    with torch.no_grad():
        for it in range(n // r.batch + 1):
            sync(); a = time.perf_counter()
            pred = r.unet(lat, t0, encoder_hidden_states=r.pe(feats)).sample
            sync(); b = time.perf_counter()
            faces = r.vae.decode_latents(pred)
            sync(); c = time.perf_counter()
            for k, f in enumerate(faces):
                comp.compose(it * r.batch + k, f)
            d = time.perf_counter()
            if it:  # bỏ vòng khởi động
                tu, tv, tc = tu + b - a, tv + c - b, tc + d - c
    m = (n // r.batch) * r.batch
    res = {"unet_fps": m / tu, "vae_fps": m / tv, "compose_fps": m / tc, "gpu_fps": m / (tu + tv),
           "vram_peak_gb": torch.cuda.max_memory_allocated() / 2**30 if r.device.type == "cuda" else 0}
    r.log(json.dumps(res))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True, help="video gốc của người dẫn (nhìn thẳng, ít cử động đầu)")
    ap.add_argument("--audio", help=".wav/.mp3 bất kỳ (tiếng Việt/Anh)")
    ap.add_argument("--out")
    ap.add_argument("--unet", help="trọng số đã fine-tune (mặc định: MuseTalk 1.5 gốc)")
    ap.add_argument("--blend", default="pro", choices=["pro", "musetalk"])
    ap.add_argument("--grain", type=float, default=1.0, help="mức bơm lại nhiễu hạt (0 = tắt)")
    ap.add_argument("--light", type=float, default=0.8, help="mức chuyển ánh sáng từ khung gốc (0 = tắt)")
    ap.add_argument("--temporal", type=float, default=0.15, help="làm mượt theo thời gian (0 = tắt)")
    ap.add_argument("--no-gate", action="store_true", help="không trả khung thật khi im lặng")
    ap.add_argument("--fp32", action="store_true")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--sharp", type=float, default=0.0, help="làm nét miệng bằng Real-ESRGAN (0 = tắt, 0..1)")
    ap.add_argument("--ref-closed", action="store_true", help="ảnh tham chiếu = khung ngậm miệng cùng tư thế (thử nghiệm)")
    ap.add_argument("--bench", action="store_true", help="chỉ đo tốc độ từng khâu")
    args = ap.parse_args(argv)
    if args.bench:
        r = Renderer(args.unet and str(Path(args.unet).resolve()), fp16=not args.fp32, batch_size=args.batch)
        bench(r, str(Path(args.video).resolve()))
        return
    paths = {k: str(Path(getattr(args, k)).resolve()) for k in ("video", "audio", "out")}
    unet = str(Path(args.unet).resolve()) if args.unet else None
    r = Renderer(unet, fp16=not args.fp32, batch_size=args.batch)
    r.sharp = args.sharp
    r.ref_closed = args.ref_closed
    r.render(paths["video"], paths["audio"], paths["out"], mode=args.blend, grain=args.grain, light=args.light,
             temporal=args.temporal, gate=not args.no_gate)


if __name__ == "__main__":
    main()
