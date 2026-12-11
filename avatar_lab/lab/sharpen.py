"""Làm nét khuôn mặt AI vẽ (256x256) bằng Real-ESRGAN bản nhỏ gọn (realesr-general-x4v3, BSD-3-Clause).

MuseTalk vẽ mặt ở 256x256 rồi phóng lên cỡ mặt thật (300–600 px) -> môi, răng bị mềm so với phần mặt thật xung quanh.
Mạng siêu phân giải vẽ thêm chi tiết thật (vân môi, mép răng) thay vì chỉ làm gắt cạnh; chạy thẳng trên ảnh vừa giải
mã còn nằm trong card (không chép qua CPU). `strength` trộn với ảnh phóng thường để không bị gắt/"bóng nhựa".
Kiến trúc SRVGGNetCompact viết lại theo Real-ESRGAN (không cần cài basicsr).
"""
from __future__ import annotations

from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn

WEIGHTS = "models/realesrgan/realesr-general-x4v3.pth"


class SRVGGNetCompact(nn.Module):
    def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_conv=32, upscale=4):
        super().__init__()
        self.upscale = upscale
        body = [nn.Conv2d(num_in_ch, num_feat, 3, 1, 1), nn.PReLU(num_parameters=num_feat)]
        for _ in range(num_conv):
            body += [nn.Conv2d(num_feat, num_feat, 3, 1, 1), nn.PReLU(num_parameters=num_feat)]
        body.append(nn.Conv2d(num_feat, num_out_ch * upscale * upscale, 3, 1, 1))
        self.body = nn.ModuleList(body)
        self.upsampler = nn.PixelShuffle(upscale)

    def forward(self, x):
        out = x
        for layer in self.body:
            out = layer(out)
        return self.upsampler(out) + F.interpolate(x, scale_factor=self.upscale, mode="nearest")


class Sharpener:
    """x: tensor ảnh RGB 0..1 (N,3,256,256) trong card -> (N,3,out,out). out = cỡ đích (mặc định 512)."""

    def __init__(self, musetalk_dir: Path, device, dtype, strength: float = 0.7, out: int = 512):
        self.strength = float(strength)
        self.out = int(out)
        net = SRVGGNetCompact()
        sd = torch.load(Path(musetalk_dir) / WEIGHTS, map_location="cpu")
        sd = sd.get("params_ema") or sd.get("params") or sd
        net.load_state_dict(sd, strict=True)
        self.net = net.eval().to(device=device, dtype=dtype)
        self.dtype = dtype

    @torch.no_grad()
    def __call__(self, x: torch.Tensor) -> torch.Tensor:
        sr = self.net(x.to(self.dtype)).clamp(0, 1)
        sr = F.interpolate(sr, size=(self.out, self.out), mode="area")  # 1024 -> cỡ đích: thu nhỏ giữ chi tiết
        if self.strength >= 1:
            return sr
        base = F.interpolate(x.to(self.dtype), size=(self.out, self.out), mode="bicubic", align_corners=False).clamp(0, 1)
        return base + self.strength * (sr - base)
