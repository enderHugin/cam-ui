# prueba_lee_camara.py
"""(probar.ps1, pages.yml) Otro programa abre la cámara virtual «cam-ui», como Zoom o Teams, y mira lo que llega: tiene que
ser el mosaico de cam-ui, que en la prueba es la pantalla de este PC."""
import ctypes
import sys
import time

import cv2
import numpy as np
from PIL import ImageGrab
from pygrabber.dshow_graph import FilterGraph

sys.stdout.reconfigure(encoding="utf-8")
print("   administrador:", bool(ctypes.windll.shell32.IsUserAnAdmin()))
names = FilterGraph().get_input_devices()
print("   cámaras que ven los programas:", names)
c = cv2.VideoCapture(names.index("cam-ui"), cv2.CAP_DSHOW)
c.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
c.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
t, n, best = time.time(), 0, 999
while time.time() - t < 8:
    got, f = c.read()
    n += got
    if got and n % 20 == 0:
        # (la pantalla sale dentro de sí misma, y cambia: a tamaño pequeño, y la mejor de varias)
        s = np.asarray(ImageGrab.grab().convert("RGB"))[..., ::-1]
        h, w = s.shape[:2]
        k = min(1280 / w, 720 / h)
        g = np.zeros((720, 1280, 3), np.uint8)
        y, x = int(720 - h * k) // 2, int(1280 - w * k) // 2
        r = cv2.resize(s, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
        g[y:y + r.shape[0], x:x + r.shape[1]] = r
        a, b = (cv2.resize(i, (64, 36), interpolation=cv2.INTER_AREA).astype(float) for i in (f, g))
        best = min(best, float(np.abs(a - b).mean()))
c.release()
if len(sys.argv) > 1:
    cv2.imwrite(sys.argv[1], f)
print("   imagen", f.shape[1::-1], "| {0:.1f} por segundo | diferencia con la pantalla: {1:.1f} de 255".format(n / 8, best))
assert n > 100 and best < 20, "no llega el mosaico de cam-ui"
