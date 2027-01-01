# prueba_camara.py
"""(probar.ps1, dentro del paquete; y win_obs.py) Envía 20 s de imagen a la cámara virtual de OBS: izquierda roja,
derecha azul, y una franja blanca que baja."""
import sys
import time

import numpy as np

sys.stdout.reconfigure(encoding="utf-8")
import camui  # noqa: E402

W, H = 1280, 720
v = camui.VirtualCam()
mod = camui.load_pyvirtualcam()
cam = mod.Camera(W, H, 30, fmt=mod.PixelFormat.NV12)
print("enviando a", cam.device, flush=True)
try:
    mod.Camera(W, H, 30)
    print("OJO: deja abrirla dos veces")
except RuntimeError as e:
    print("dos a la vez, no:", e)
y = np.zeros((H, W), np.uint8)
uv = np.zeros((H // 2, W // 2, 2), np.uint8)
y[:, :W // 2], uv[:, :W // 4] = 81, (90, 240)                    # rojo
y[:, W // 2:], uv[:, W // 4:] = 41, (240, 110)                   # azul
t0, n = time.time(), 0
while time.time() - t0 < 20:
    f = np.concatenate([y, uv.reshape(H // 2, W)])
    f[(n * 4) % (H - 20):(n * 4) % (H - 20) + 20] = 235
    cam.send(f)
    n += 1
    time.sleep(1 / 30)
cam.close()
print("enviados", n, "FIN")
