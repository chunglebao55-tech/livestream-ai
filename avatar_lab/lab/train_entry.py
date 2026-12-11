"""Chạy train.py của MuseTalk với dữ liệu của 1 người (được lab.finetune gọi qua `accelerate launch`, cwd = thư mục MuseTalk).

Không sửa mã MuseTalk: chỉ thay hàm tạo dataset để đọc danh sách clip của mình (train.txt cho train, val.txt cho kiểm tra),
thay vì đường dẫn HDTF cố định trong mã gốc.
"""
import argparse
import os
import sys

sys.path.insert(0, os.getcwd())

from omegaconf import OmegaConf  # noqa: E402
from torch.utils.data import ConcatDataset  # noqa: E402

import musetalk.utils.training_utils as tu  # noqa: E402
from musetalk.data.dataset import FaceDataset  # noqa: E402


def dataset_factory(data_dir):
    calls = {"n": 0}

    def PortraitDataset(cfg=None):  # initialize_dataloaders gọi 2 lần: lần 1 = train, lần 2 = val
        lst = "train.txt" if calls["n"] == 0 else "val.txt"
        calls["n"] += 1
        return ConcatDataset([FaceDataset(cfg, [os.path.join(data_dir, lst)], root_path=os.path.join(data_dir, "meta"),
                                          repeats=[1])])
    return PortraitDataset


def fixed_mouth_mask(self, img_resized, landmark_array, face_shape, padding_pixel_mouth=0, image_size=256, crop_margin=0):
    """Bản sửa của FaceDataset.get_resized_mouth_mask: mã gốc kẹp tọa độ theo cỡ mặt GỐC thay vì cỡ ảnh đã resize
    -> mặt nhỏ hơn 256px cho mặt nạ rỗng ("invalid face mask"). Ngoài chỗ kẹp, giữ nguyên logic gốc."""
    import numpy as np
    from PIL import Image
    from musetalk.data.sample_method import resize_landmark
    lm = np.array(resize_landmark(np.array(landmark_array), w=face_shape[0], h=face_shape[1],
                                  new_w=image_size, new_h=image_size))[48:67]
    min_x, min_y = lm.min(0)
    max_x, max_y = lm.max(0)
    min_x, max_x = min_x - padding_pixel_mouth, max_x + padding_pixel_mouth
    width = max_x - min_x
    cy = (max_y + min_y) / 2
    min_y, max_y = cy - width / 4 - crop_margin, cy + width / 4 - crop_margin
    min_x, min_y = max(min_x, 0), max(min_y, 0)
    max_x, max_y = min(max_x, image_size), min(max_y, image_size)
    mask = np.zeros_like(np.array(img_resized))
    mask[round(min_y):round(max_y), round(min_x):round(max_x)] = 255
    return Image.fromarray(mask)


FaceDataset.get_resized_mouth_mask = fixed_mouth_mask


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = OmegaConf.load(args.config)
    tu.PortraitDataset = dataset_factory(cfg.data_dir)
    if os.environ.get("LAB_SMOKE"):  # chạy thử trên card nhỏ: chỉ train lớp cuối, nạp trọng số qua CPU
        import torch
        _load = torch.load
        torch.load = lambda f, map_location=None, **kw: _load(f, map_location="cpu", **kw)
        _init = tu.initialize_models_and_optimizers

        def init_small(cfg, accelerator, weight_dtype):
            d = _init(cfg, accelerator, weight_dtype)
            for n, p in d["unet"].named_parameters():
                p.requires_grad_(n.startswith("conv_out"))
            d["trainable_params"] = [p for p in d["unet"].parameters() if p.requires_grad]
            return d
        tu.initialize_models_and_optimizers = init_small
        import train as _t
        _t.initialize_models_and_optimizers = init_small
    import train  # train.py của MuseTalk
    train.main(cfg)
