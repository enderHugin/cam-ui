# prueba_arranque.py
"""(probar.ps1, dentro del paquete) «Arrancar con Windows»."""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
import camui  # noqa: E402

assert camui.STORE
print("python", sys.version.split()[0], "| datos", camui.DATA, "| videos", camui.DEF_DIR, "| ffmpeg", camui.FFMPEG)
print("antes", camui.startup_get())
print("encender", camui.startup_set(True)[0] and camui.startup_get())
print("apagar", camui.startup_set(False)[0] and not camui.startup_get())
try:
    with open(os.path.join(camui.HERE, "x.txt"), "w") as f:
        f.write("x")
    print("OJO: se puede escribir en la carpeta del programa")
except OSError as e:
    print("la carpeta del programa no se puede escribir:", e.__class__.__name__)
print("FIN")
