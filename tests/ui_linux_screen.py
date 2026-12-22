# ui_linux_screen.py
"""«Pantalla de este PC» en Linux (pack 68), en la aplicación de verdad (CamApp con su ventana Tk; hace
falta un display: xvfb-run -a python3 tests/ui_linux_screen.py).

En X11 (XFCE, MATE, Cinnamon...) la pantalla se copia con x11grab. Con varios monitores, cada «Pantalla
N» es solo el suyo. Xvfb no deja definir varios monitores (xrandr --setmonitor no hace nada en él), así
que la lista de monitores se finge (la mitad izquierda y la derecha de la pantalla de Xvfb), pero la
copia es de verdad: en cada mitad hay una ventana de un color y se mira qué color sale.

1) con un monitor (el de verdad de Xvfb, preguntado por RandR): «🖥 Pantalla de este PC», en la lista
   de cámaras, sin marcar sola la primera vez;
2) con dos: «🖥 Pantalla 1» y «🖥 Pantalla 2»; la 2 en el mosaico copia solo la mitad derecha (su
   color), a su tamaño, a 30 fps;
3) sin python-xlib: los monitores salen de «xrandr --listmonitors» (el principal, primero);
4) en Wayland (GNOME, KDE...) no se ofrece: x11grab solo vería negro."""
import os
import sys
import json
import time
import shutil
import subprocess

import numpy as np
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import camui  # noqa: E402

assert camui.DEV_OS == "linux" and camui.SCREEN_CAPTURE, (camui.DEV_OS, camui.SCREEN_CAPTURE)
HOME = os.path.join(HERE, "_ui_linux_screen_home")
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
camui.list_devices = lambda: ([], [])           # sin cámaras ni micros: solo la pantalla
real_mons = camui._x11_monitors

root = tk.Tk()
SW, SH = root.winfo_screenwidth(), root.winfo_screenheight()
HALF = (SW // 2) - (SW // 2) % 2
COLORS = {"izq": ("#d01010", (208, 16, 16)), "der": ("#10b030", (16, 176, 48))}
wins = []
for name, x, w in (("izq", 0, HALF), ("der", HALF, SW - HALF)):
    t = tk.Toplevel(root)
    t.overrideredirect(True)
    t.geometry("{0}x{1}+{2}+0".format(w, SH, x))
    t.configure(bg=COLORS[name][0])
    wins.append(t)
root.withdraw()


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


try:
    # 1) un monitor, el de verdad
    mons = real_mons()
    assert mons == [(0, 0, SW, SH)], (mons, SW, SH)
    assert [d["label"] for d in camui.list_screens()] == ["🖥 Pantalla de este PC"]
    print("1) un monitor (RandR de verdad: {0}x{1}): «🖥 Pantalla de este PC» OK".format(SW, SH))

    # 2) dos monitores
    camui._x11_monitors = lambda: [(0, 0, HALF, SH), (HALF, 0, SW - HALF, SH)]
    with open(camui.CONFIG, "w", encoding="utf-8") as f:
        json.dump({"version": 3, "fps": 30, "phonecam": {"port": 0}}, f)
    app = camui.CamApp(root)
    app._tray_asked = True
    labs = ["🖥 Pantalla 1", "🖥 Pantalla 2"]
    assert pump(lambda: all(lb in app.vdev for lb in labs) and not app.busy, 30), sorted(app.vdev)
    assert not any(app.cams[lb].use for lb in labs)
    assert app.vdev["🖥 Pantalla 2"]["spec"] == "pantalla:1"
    args = camui._screen_input("pantalla:1")
    assert args[-4:] == ["-video_size", "{0}x{1}".format(SW - HALF, SH), "-i",
                         "{0}+{1},0".format(os.environ["DISPLAY"], HALF)], args
    app._use_cam("🖥 Pantalla 2")
    assert pump(lambda: app.previewing and not app.busy, 60), app.status.cget("text")
    src = [x for x in app.hub.sources.values() if x.spec == "pantalla:1"]
    src = src[0] if src else None
    assert pump(lambda: src is not None and src.size == (SW - HALF, SH) and src.frames > 30, 30), \
        (src and src.size, src and src.err)
    f0, t0 = src.frames, time.time()
    pump(lambda: False, 2.0)
    fps = (src.frames - f0) / (time.time() - t0)
    assert fps > 20, fps
    # lo que se ve: el color de la mitad derecha
    r = subprocess.run([camui.FFMPEG, "-v", "error"] + args +
                       ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=30)
    img = np.frombuffer(r.stdout, np.uint8).reshape(SH, SW - HALF, 3)
    mean = img[SH // 4:3 * SH // 4, (SW - HALF) // 4:3 * (SW - HALF) // 4].reshape(-1, 3).mean(0)
    want = np.array(COLORS["der"][1], float)
    assert np.abs(mean - want).max() < 12, (mean, want)
    print("2) dos monitores: «Pantalla 1» y «Pantalla 2»; la 2 en el mosaico copia solo su mitad "
          "({0}x{1} desde x={2}, el verde de esa mitad), a {3:.0f} fps OK".format(SW - HALF, SH, HALF, fps))
    app._stop_preview()
    pump(lambda: not app.busy, 10)
    app.eng.release_devices()
    app._phonecam_disable()

    # 3) sin python-xlib: xrandr
    camui._x11_monitors = real_mons
    bin_ = os.path.join(HOME, "bin")
    os.makedirs(bin_)
    with open(os.path.join(bin_, "xrandr"), "w") as f:
        f.write('#!/bin/sh\nprintf "Monitors: 2\\n 0: +HDMI-1 1920/527x1080/296+1920+0  HDMI-1\\n'
                ' 1: +*eDP-1 1920/344x1080/194+0+0  eDP-1\\n"\n')
    os.chmod(os.path.join(bin_, "xrandr"), 0o755)
    os.environ["PATH"] = bin_ + os.pathsep + os.environ["PATH"]
    saved = {k: v for k, v in sys.modules.items() if k == "Xlib" or k.startswith("Xlib.")}
    for k in saved:
        del sys.modules[k]
    sys.modules["Xlib"] = None                   # «no está»
    try:
        assert camui._x11_monitors() == [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)], camui._x11_monitors()
    finally:
        del sys.modules["Xlib"]
        sys.modules.update(saved)
    print("3) sin python-xlib, de «xrandr --listmonitors» (el principal, eDP-1, primero) OK")

    # 4) Wayland
    old = os.environ.get("XDG_SESSION_TYPE")
    os.environ["XDG_SESSION_TYPE"] = "wayland"
    assert not camui._x11_session()
    os.environ["XDG_SESSION_TYPE"] = "x11"
    assert camui._x11_session()
    if old is None:
        del os.environ["XDG_SESSION_TYPE"]
    else:
        os.environ["XDG_SESSION_TYPE"] = old
    print("4) en una sesión Wayland no se ofrece la pantalla (en X11, sí) OK")
finally:
    for w in wins:
        try:
            w.destroy()
        except Exception:
            pass
    try:
        root.destroy()
    except Exception:
        pass
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_linux_screen")
