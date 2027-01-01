# unit_obscam.py
"""La cámara virtual de OBS, escrita por cam-ui directamente (ObsCam, pack 85): lo que queda en la memoria compartida.
En un Windows de verdad, con OBS y leyendo la cámara, tests/win_obs.py."""
import os
import struct
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402


class Mem(bytearray):
    """Una memoria que no crece (como la compartida)."""
    closed = False

    def __setitem__(self, k, v):
        n = len(self)
        super().__setitem__(k, v)
        assert len(self) == n, "se ha escrito fuera"

    def close(self):
        self.closed = True


W, H = 64, 36
one = (32 + W * H * 3 // 2 + 31) // 32 * 32
m = Mem(96 + 3 * one)
cam = camui.ObsCam(W, H, 30, _map=m)
h = struct.unpack_from("<9I4xQ", m, 0)
assert h == (0, 0, 1, 96, 96 + one, 96 + 2 * one, 0, W, H, 333333), h
for k in range(1, 8):
    y = np.full((H * 3 // 2, W), k, np.uint8)
    y[H:] = 100 + k
    cam.send(y)
    wr, rd, st = struct.unpack_from("<3I", m, 0)
    assert (wr, rd, st) == (k, k, 2)
    at = 96 + one * (k % 3)
    ts, = struct.unpack_from("<Q", m, at)
    assert abs(time.monotonic_ns() - ts) < 1e9
    body = np.frombuffer(bytes(m[at + 32:at + 32 + W * H * 3 // 2]), np.uint8)
    assert (body[:W * H] == k).all() and (body[W * H:] == 100 + k).all()
cam.close()
assert m.closed and struct.unpack_from("<I", m, 8)[0] == 3
cam.close()
print("1) cabecera, tres imágenes por turnos con su hora, y el aviso de que se acaba OK")

try:
    camui.ObsCam(63, 36, 30, _map=Mem(99999))
    raise SystemExit("aceptó un tamaño impar")
except RuntimeError:
    pass


# 2) VirtualCam, con ella: pide NV12 a ffmpeg y entrega cada fotograma entero
class Mod:
    PixelFormat, FORMATS = camui.ObsCam.PixelFormat, camui.ObsCam.FORMATS
    mem = Mem(96 + 3 * one)

    @classmethod
    def Camera(cls, w, h, fps, fmt=None):
        assert fmt == "nv12"
        return camui.ObsCam(w, h, fps, fmt, _map=cls.mem)


import socket  # noqa: E402
v = camui.VirtualCam(Mod)
v.open(W, H, 30)
assert v.pix == "nv12" and v.device == "OBS Virtual Camera"
s = socket.create_connection(("127.0.0.1", v.arm()))
for k in (11, 22, 33):
    s.sendall(bytes([k]) * (W * H) + bytes([128]) * (W * H // 2))
    time.sleep(0.1)
t = time.time()
while v.sent < 3 and time.time() - t < 3:
    time.sleep(0.02)
n = struct.unpack_from("<I", Mod.mem, 0)[0]
at = 96 + one * (n % 3)
assert v.sent == 3 and n == 3 and Mod.mem[at + 32] == 33 and Mod.mem[at + 32 + W * H] == 128 and v.errors == 0
s.close()
v.close()
print("2) VirtualCam pide NV12 a ffmpeg (la mitad de datos que antes) y entrega cada imagen entera OK")
for e, miss in (("OBS Virtual Camera not found: did you install OBS?", True),
                ("la cámara virtual de OBS está en uso (in use): solo puede usarla un programa a la vez", False)):
    assert camui.vcam_missing_error(RuntimeError(e)) is miss
print("TODO OK unit_obscam")
