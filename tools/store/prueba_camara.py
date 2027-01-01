# prueba_camara.py
"""(probar.ps1, dentro del paquete) Pone la cámara virtual de cam-ui y le envía 40 s de imagen: izquierda roja, derecha
azul, y una franja clara que baja."""
import sys
import time

import numpy as np

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
import camui  # noqa: E402

t0 = time.time()
camui.camara_put()
print("puesta en {0:.1f} s; en su sitio: {1}; {2}".format(time.time() - t0, camui.camara_ready(), camui.camara_dll(64)))
W, H = 1280, 720
mod = camui.load_pyvirtualcam()
cam = mod.Camera(W, H, 30, fmt=mod.PixelFormat.NV12)
print("enviando a", cam.device)
y = np.zeros((H, W), np.uint8)
uv = np.zeros((H // 2, W // 2, 2), np.uint8)
y[:, :W // 2], uv[:, :W // 4] = 81, (90, 240)                    # rojo
y[:, W // 2:], uv[:, W // 4:] = 41, (240, 110)                   # azul
t0, n = time.time(), 0
while time.time() - t0 < 40:
    f = np.concatenate([y, uv.reshape(H // 2, W)])
    f[(n * 4) % (H - 20):(n * 4) % (H - 20) + 20] = 235
    cam.send(f)
    n += 1
    time.sleep(1 / 30)
cam.close()
print("enviados", n, "FIN")
