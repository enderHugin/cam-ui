# prueba_lee_camara.py
"""(probar.ps1 y win_obs.py) Otro programa abre la cámara virtual de OBS, como Zoom o Teams, y mira lo que llega."""
import time

import cv2
import numpy as np
from pygrabber.dshow_graph import FilterGraph

names = FilterGraph().get_input_devices()
print("   cámaras que ven los programas:", names)
i = next(k for k, n in enumerate(names) if "OBS" in n)
c = cv2.VideoCapture(i, cv2.CAP_DSHOW)
c.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
c.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
ok, bars = False, set()
t = time.time()
while time.time() - t < 8:
    got, f = c.read()
    if not got:
        time.sleep(0.1)
        continue
    h, w = f.shape[:2]
    left, right = np.median(f[:, w // 8:w // 3], axis=(0, 1)), np.median(f[:, 2 * w // 3:7 * w // 8], axis=(0, 1))
    if left[2] > 180 and left[0] < 90 and right[0] > 180 and right[2] < 90:
        ok = True
        white = np.nonzero(f[:, w // 4, 1] > 120)[0]                 # (en el rojo no hay verde; en la franja clara, sí)
        if len(white):
            bars.add(int(white[0]) // 20)
c.release()
print("   imagen", (w, h), "izquierda (BGR)", left, "derecha", right, "| franja en", len(bars), "sitios")
assert ok and len(bars) > 5, "no llega lo que se envía"
