# prueba_ajustes.py
"""(probar.ps1) Deja en la carpeta del cam-ui de la web unos ajustes de antes: la pantalla del PC en el mosaico, las
grabaciones junto al programa, «Duplicar pantalla» y la cámara virtual encendidos, y las claves de los móviles."""
import json
import os
import sys

d = sys.argv[1]
os.makedirs(os.path.join(d, "Capturas"), exist_ok=True)
pan = "\U0001f5a5 Pantalla de este PC"
with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 15, "dir": os.path.join(d, "Capturas"), "order": [pan], "cams": {pan: {"use": True}},
               "airplay": {"on": True}, "vcam": {"on": True, "size": [1280, 720]}, "cam_told": True,
               "ui": {"v": 2, "mode": "normal", "tray_asked": True}}, f, ensure_ascii=False)
