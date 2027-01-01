# unit_camara.py
"""(pack 86) La cámara virtual propia de cam-ui en Windows, la parte que escribe cam-ui (CamuiCam): lo que queda en la
memoria compartida, que es lo que lee la DLL (windows/camara/camara.cpp). La DLL, en Windows de verdad: camara.yml."""
import hashlib
import io
import os
import re
import struct
import sys
import zipfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import camui  # noqa: E402

MEM = {}


class Map:
    """Como mmap con nombre en Windows: el segundo que la pide ve la misma; al cerrarla el último, desaparece."""

    def __init__(self, name, size):
        self.b = MEM.setdefault(name, bytearray(size))
        assert len(self.b) >= size, "ya existe, y es más pequeña"
        self.closed = False

    def __len__(self):
        return len(self.b)

    def __getitem__(self, k):
        return bytes(self.b[k])

    def __setitem__(self, k, v):
        n = len(self.b)
        self.b[k] = v
        assert len(self.b) == n, "se ha escrito fuera"

    def __buffer__(self, flags):
        return memoryview(self.b)

    def close(self):
        self.closed = True


def head():
    h = struct.unpack_from("<8IQ", MEM["cam-ui-camara"], 0)
    return h, MEM["cam-ui-camara"][40:168].decode("utf-16-le").rstrip("\0")


# (struct.pack_into necesita un búfer de verdad: se le da el bytearray)
_pi, _ui = struct.pack_into, struct.unpack_from


class S:
    pack_into = staticmethod(lambda f, b, *a: _pi(f, getattr(b, "b", b), *a))
    unpack_from = staticmethod(lambda f, b, *a: _ui(f, getattr(b, "b", b), *a))
    pack, unpack, calcsize = struct.pack, struct.unpack, struct.calcsize


camui.struct = S
W, H = 64, 36
cam = camui.CamuiCam(W, H, 29.97, _open=Map)
h, name = head()
assert h[:8] == (0x31495543, W, H, 2997, 0, 1, 4096, os.getpid()) and abs(h[8] - camui._tick_ms()) < 2000, h
assert name.startswith("cam-ui-camara-{0}-".format(os.getpid())) and len(MEM[name]) == 3 * 4096, name
for k in range(1, 8):
    y = np.full((H * 3 // 2, W), k, np.uint8)
    y[H:] = 100 + k
    cam.send(y)
    assert head()[0][4] == k
    b = MEM[name][k % 3 * 4096:][:W * H * 3 // 2]
    assert set(b[:W * H]) == {k} and set(b[W * H:]) == {100 + k}
print("1) cabecera y siete imágenes por turnos OK")

# 2) otro cam-ui de este PC
pid = os.getpid
os.getpid = lambda: 4242
try:
    camui.CamuiCam(W, H, 30, _open=Map)
    raise SystemExit("deja enviar a dos a la vez")
except RuntimeError as e:
    assert "in use" in str(e)
old = camui._tick_ms
camui._tick_ms = lambda: old() + 5000                        # (el otro se cerró de golpe hace 5 segundos)
two = camui.CamuiCam(128, 72, 30, _open=Map)
assert head()[0][7] == 4242 and head()[1] != name
camui._tick_ms, os.getpid = old, pid
two.close()
assert head()[0][5] == 0
cam.close()
cam.close()
print("2) dos a la vez, no; si el otro se cerró de golpe, sí OK")

# 3) otro tamaño: la imagen va a otra memoria, así que no se pisa la que alguien esté leyendo
a = camui.CamuiCam(W, H, 30, _open=Map)
n1 = head()[1]
a.close()
b = camui.CamuiCam(1280, 720, 30, _open=Map)
assert head()[1] != n1 and head()[0][1:3] == (1280, 720) and head()[0][6] * 3 == len(MEM[head()[1]])
b.close()
for bad in ((63, 36), (64, 35)):
    try:
        camui.CamuiCam(*bad, 30, _open=Map)
        raise SystemExit("aceptó un tamaño impar")
    except RuntimeError:
        pass
print("3) cambiar de tamaño OK")

# 4) camara.zip es el de este código, y la DLL y camui.py hablan de lo mismo
with open(os.path.join(ROOT, "camara.zip"), "rb") as f:
    z = f.read()
assert hashlib.sha256(z).hexdigest() == camui.CAMARA_SHA and len(z) == camui.CAMARA_SIZE
with zipfile.ZipFile(io.BytesIO(z)) as q:
    assert sorted(q.namelist()) == ["cam-ui-camara32.dll", "cam-ui-camara64.dll"]
    for n, machine in (("cam-ui-camara64.dll", 0x8664), ("cam-ui-camara32.dll", 0x14c)):
        d = q.read(n)
        pe = _ui("<I", d, 60)[0]
        assert d[:2] == b"MZ" and _ui("<H", d, pe + 4)[0] == machine, n
        assert "cam-ui-camara".encode("utf-16-le") in d and camui.CAM_CLSID.encode("utf-16-le") in d, n
with open(os.path.join(ROOT, "windows", "camara", "camara.cpp"), encoding="utf-8") as f:
    c = f.read()
assert camui.CAM_CLSID in c and 'L"{0}"'.format(camui.CAM_MAP) in c and "0x31495543" in c
with open(os.path.join(ROOT, "py-installer.toml"), encoding="utf-8") as f:
    assert re.search(r'^files = \["camara.zip"\]', f.read(), re.M)
print("4) camara.zip, en 64 y 32 bits, es el de esta versión OK")

# 5) cam-ui no se ofrece a sí mismo como cámara
camui._run_ffmpeg = lambda *_a: """[in#0 @ 1] "HP Camera" (video)
[in#0 @ 1]   Alternative name "@device_pnp_\\\\?\\usb#vid_1"
[in#0 @ 1] "cam-ui" (video)
[in#0 @ 1]   Alternative name "@device_sw_{860BB310-5D01-11D0-BD3B-00A0C911CE86}\\{504E1109-4355-4BA7-A9E6-A6AE39784789}"
"""
camui.DEV_OS = "windows"
assert [d["name"] for d in camui.list_devices()[0]] == ["HP Camera"]
print("5) no sale en su propia lista OK")

# 6) de dónde salen las DLL: del camara.zip de al lado; de la web si falta (o no es el suyo); en la tienda, sueltas
import shutil
import tempfile
d = camui.HERE = tempfile.mkdtemp()
asked = []
camui._update_get = lambda url, size, *_a: asked.append((url, size)) or z
web = camui._camara_files()
assert asked == [(camui.CAMARA_URL + "?v=" + camui.CAMARA_SHA[:12], len(z))] and web["cam-ui-camara64.dll"][:2] == b"MZ"
with open(os.path.join(d, "camara.zip"), "wb") as f:
    f.write(z[:-1])
assert camui._camara_files() == web and len(asked) == 2
with open(os.path.join(d, "camara.zip"), "wb") as f:
    f.write(z)
assert camui._camara_files() == web and len(asked) == 2
camui._update_get = lambda *_a: z[:-1]
os.remove(os.path.join(d, "camara.zip"))
try:
    camui._camara_files()
    raise SystemExit("acepta una que no es la suya")
except ValueError as e:
    assert "huella" in str(e)
camui.STORE = True
os.makedirs(os.path.join(d, "camara"))
for n, b in web.items():
    with open(os.path.join(d, "camara", n), "wb") as f:
        f.write(b)
assert camui._camara_files() == web
shutil.rmtree(d)
print("6) las DLL: del programa; de la web si faltan, comprobadas; en la tienda, las del paquete OK")
print("TODO OK unit_camara")
