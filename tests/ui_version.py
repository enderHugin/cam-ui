# ui_version.py
"""(pack 78) La versión se ve al arrancar, en todas partes: en la aplicación de verdad (título de la ventana y
barra de abajo), en las páginas que cam-ui sirve (móvil, añadir, claqueta y «En la red»), en la consola
(--version), en la app de Android y en la web (que la toma de lo publicado).
    xvfb-run -a python3 tests/ui_version.py"""
import os
import re
import ssl
import sys
import json
import time
import shutil
import subprocess
import urllib.request

import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import camui  # noqa: E402

HOME = os.path.join(HERE, "_ui_version_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.list_devices = lambda: ([], [])
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 18777}}, f)
root = tk.Tk()
root.geometry("1100x700")
app = camui.CamApp(root)
app._tray_asked = True


def pump(cond, secs):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(0.03)
    return False


def texts(w):
    out = []
    for c in w.winfo_children():
        try:
            out.append(str(c.cget("text")))
        except tk.TclError:
            pass
        out += texts(c)
    return out


V = "pack {0}".format(camui.APP_PACK)
try:
    assert V in root.title(), root.title()
    assert V in texts(app.sbar), texts(app.sbar)
    assert pump(lambda: app.phonecam.active and not app.busy, 30)
    if os.environ.get("SHOTS"):
        pump(lambda: False, 1)
        from PIL import ImageGrab
        ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((0, 0, 1100, 700)).save(
            os.path.join(os.environ["SHOTS"], "pc.png"))
    ctx = ssl._create_unverified_context()
    hub = app.phonecam
    seen = {"claqueta": camui.sync_page("x").decode("utf-8"), "en la red": camui._VIEWER_HTML.decode("utf-8")}
    for path in ("/add", "/cam?t={0}&sid={1}".format(hub.token, hub.new_session("X"))):
        r = []
        import threading
        threading.Thread(target=lambda: r.append(urllib.request.urlopen(
            "https://127.0.0.1:{0}{1}".format(hub.port, path), context=ctx, timeout=10).read().decode("utf-8")),
            daemon=True).start()
        assert pump(lambda: r, 12), path
        seen[path.split("?")[0]] = r[0]
    for k, h in seen.items():
        assert re.search(r'id="camuiver"[^>]*>cam-ui &middot; {0}<'.format(V), h), k
    print("1) título, barra de abajo y {0} páginas dicen «{1}» OK".format(len(seen), V))
    o = subprocess.run([sys.executable, os.path.join(ROOT, "camui.py"), "--version"], capture_output=True,
                       text=True).stdout
    assert o.strip() == "cam-ui {0} ({1})".format(V, camui.APP_VERSION), o
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as f:
        assert camui.APP_VERSION in f.read()
    print("2) en la consola: {0} OK".format(o.strip()))
    # la app que anuncia cam-ui es la publicada, y su ficha (lo que mira para actualizarse), la de ese archivo
    import hashlib
    with open(os.path.join(ROOT, "site", "cam-ui-pantalla.json"), encoding="utf-8") as f:
        j = json.load(f)
    with open(os.path.join(ROOT, "site", "cam-ui-pantalla.apk"), "rb") as f:
        d = f.read()
    assert j["sha256"] == hashlib.sha256(d).hexdigest() and j["tam"] == len(d), j
    with open(os.path.join(ROOT, "android", "VERSION"), encoding="utf-8") as f:
        src = f.read().split()
    # (la del código puede ir por delante: GitHub la firma y la publica al llegar a main, android/firmar.sh)
    assert int(src[1]) > j["version"] or src == [j["nombre"], str(j["version"])], (src, j)
    assert camui.PHONE_APP_VERSION in (j["version"], int(src[1])), (camui.PHONE_APP_VERSION, j)
    print("3) la app publicada ({0}), su ficha y la que anuncia cam-ui son la misma OK".format(j["nombre"]))
finally:
    try:
        app._stop_preview()
        pump(lambda: not app.busy, 10)
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_version")
sys.stdout.flush()
os._exit(0)
