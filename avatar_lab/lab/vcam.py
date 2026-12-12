"""Phát khung hình ra OBS Virtual Camera (Windows) — thay cho pyvirtualcam.

OBS Virtual Camera (người dùng tự cài kèm OBS Studio / TikTok LIVE Studio) đọc hình từ một vùng nhớ chung tên
"OBSVirtualCamVideo". Module này chỉ tạo vùng nhớ đó và ghi khung vào, theo bố cục:

  phần đầu (96 byte): write_idx u32, read_idx u32, state u32 (1 đang mở, 2 sẵn sàng, 3 đang tắt),
                      offsets[3] u32, type u32 (0 = NV12), cx u32, cy u32, (4 byte đệm), interval u64 (100 ns)
  3 ô khung xoay vòng tại offsets[i]: 32 byte đầu = mốc thời gian u64 (ns), tiếp theo ảnh NV12 cx*cy*3/2 byte

Khung thứ n ghi vào ô offsets[n % 3], rồi write_idx = read_idx = n.
"""
from __future__ import annotations

import ctypes
import struct
import sys
import time
from ctypes import wintypes

import cv2
import numpy as np

NAME = "OBS Virtual Camera"
MAP_NAME = "OBSVirtualCamVideo"
CLSID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
HEADER = 96
FRAME_HDR = 32
STATE_STARTING, STATE_READY, STATE_STOPPING = 1, 2, 3


def _align(n: int, a: int = 32) -> int:
    return (n + a - 1) // a * a


def installed() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Classes\CLSID\{CLSID}\InprocServer32", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except OSError:
        return False


class VirtualCamera:
    """VirtualCamera(w, h, fps): .send(bgr uint8 HxWx3), .close(), .device"""

    device = NAME

    def __init__(self, width: int, height: int, fps: float):
        if sys.platform != "win32":
            raise RuntimeError("Camera ảo chỉ hỗ trợ Windows")
        if width % 2 or height % 2:
            raise ValueError("Kích thước khung phải là số chẵn (NV12)")
        if not installed():
            raise RuntimeError("Chưa cài OBS Virtual Camera (cài OBS Studio)")
        self.w, self.h = int(width), int(height)
        self.nv12_size = self.w * self.h * 3 // 2
        stride = FRAME_HDR + _align(self.nv12_size)
        self.offsets = (HEADER, HEADER + stride, HEADER + 2 * stride)
        size = HEADER + 3 * stride

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileMappingW.restype = wintypes.HANDLE
        k32.CreateFileMappingW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                           wintypes.DWORD, wintypes.LPCWSTR]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._k32 = k32
        self._h = k32.CreateFileMappingW(wintypes.HANDLE(-1), None, 0x04, 0, size, MAP_NAME)  # PAGE_READWRITE
        err = ctypes.get_last_error()
        if not self._h:
            raise RuntimeError(f"Không tạo được vùng nhớ camera ảo (lỗi {err})")
        if err == 183:  # ERROR_ALREADY_EXISTS: OBS / phần mềm khác đang phát camera ảo
            k32.CloseHandle(self._h)
            self._h = None
            raise RuntimeError("OBS Virtual Camera đang được phần mềm khác dùng (tắt Start Virtual Camera trong OBS)")
        self._p = k32.MapViewOfFile(self._h, 0x000F001F, 0, 0, 0)  # FILE_MAP_ALL_ACCESS
        if not self._p:
            k32.CloseHandle(self._h)
            self._h = None
            raise RuntimeError("Không mở được vùng nhớ camera ảo")
        self.n = 0
        self._hdr(STATE_STARTING)
        struct.pack_into("<3I", (ctypes.c_char * 12).from_address(self._p + 12), 0, *self.offsets)
        struct.pack_into("<3I", (ctypes.c_char * 12).from_address(self._p + 24), 0, 0, self.w, self.h)  # type NV12
        struct.pack_into("<Q", (ctypes.c_char * 8).from_address(self._p + 40), 0, int(round(1e7 / float(fps))))
        self._uv = np.empty(self.w * self.h // 2, np.uint8)

    def _hdr(self, state: int):
        struct.pack_into("<3I", (ctypes.c_char * 12).from_address(self._p), 0, self.n, self.n, state)

    def send(self, frame: np.ndarray):
        if not self._p:
            return
        if frame.shape[:2] != (self.h, self.w):
            frame = cv2.resize(frame, (self.w, self.h), interpolation=cv2.INTER_AREA)
        i420 = cv2.cvtColor(np.ascontiguousarray(frame), cv2.COLOR_BGR2YUV_I420)  # BT.601 như camera ảo mong đợi
        q = self.w * self.h // 4
        chroma = i420[self.h:].reshape(-1)
        self._uv[0::2] = chroma[:q]
        self._uv[1::2] = chroma[q:]
        n = self.n + 1
        pos = self._p + self.offsets[n % 3]
        struct.pack_into("<Q", (ctypes.c_char * 8).from_address(pos), 0, time.monotonic_ns())
        ctypes.memmove(pos + FRAME_HDR, i420.ctypes.data, self.w * self.h)
        ctypes.memmove(pos + FRAME_HDR + self.w * self.h, self._uv.ctypes.data, self._uv.size)
        self.n = n
        self._hdr(STATE_READY)

    def close(self):
        if getattr(self, "_p", None):
            self._hdr(STATE_STOPPING)
            self._k32.UnmapViewOfFile(self._p)
            self._p = None
        if getattr(self, "_h", None):
            self._k32.CloseHandle(self._h)
            self._h = None

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass
