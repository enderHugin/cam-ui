# ui_usb_caliente.py
"""Enchufar una cámara con cam-ui abierto (pack 84), en la aplicación de verdad (CamApp con su ventana Tk, la vista
previa en marcha y un ffmpeg por cámara; xvfb-run -a python3 tests/ui_usb_caliente.py). Las cámaras son de mentira:
cada una da un color, y lo que se mira es si ese color sale en la imagen del mosaico, y cuándo.

1) una cámara nueva, que no se había visto nunca: entra sola, en un par de segundos, sin volver a abrir las demás;
2) otra igual (el mismo nombre): la que ya estaba no cambia de nombre ni de sitio;
3) se desenchufa: el mosaico no se toca (puede ser un corte de un momento). Vuelve: su imagen sale enseguida, en
   su sitio, sin reiniciar nada;
4) vuelve, pero en otro puerto USB: es ella, con sus ajustes;
5) con una que falta se enchufa otra: entra, y la que falta conserva su sitio;
6) una que se desmarcó a mano no entra sola: se dice;
7) grabando, no se toca; al parar, entra;
8) «Refrescar dispositivos»: lo que cambia se ve ya en la imagen (antes solo en el mapa), y quita la que no está."""
import json
import os
import shutil
import sys
import time

import numpy as np
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_usb_caliente_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.SCREEN_CAPTURE = False


def link(port):
    return "\\\\?\\usb#vid_1908&pid_2311&mi_00#{0}#{{{1}}}\\global".format(port, camui.KS_CAPTURE)


# lo que hay enchufado: puerto -> (nombre, color)
PLUGGED = {"p1": ("HP Truevision HD", "red")}
RGB = {"red": (255, 0, 0), "lime": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0)}
OPENS = []


def listing():
    time.sleep(0.3)                                             # (lo que tarda en su PC)
    devs = [{"name": n, "alt": "@device_pnp_" + link(p)} for p, (n, _c) in sorted(PLUGGED.items())]
    return camui.label_devices(devs, video=True), []


def modes(spec):
    time.sleep(0.3)
    return ["640x480 @ 30 fps [mjpeg]"]


def fake_input(kind, spec, opt=None, **_k):
    port = next((p for p in PLUGGED if link(p) in spec), None)
    OPENS.append((time.time(), port))
    if port is None:
        return ["-f", "lavfi", "-i", "no_esta_enchufada"]
    return ["-re", "-f", "lavfi", "-i", "color=c={0}:s=640x480:r=30".format(PLUGGED[port][1])]


camui.list_devices = listing
camui.list_camera_modes = modes
camui.capture_links = lambda: dict((link(p), p) for p in PLUGGED)
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "dir": HOME, "order": ["HP Truevision HD"],
               "cams": {"HP Truevision HD": {"use": True}}}, f)

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
app.hub.input_fn = fake_input


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def shows(color):
    """¿Qué parte de la imagen del mosaico es de ese color?"""
    frame, _n = app.eng.get_latest()
    if frame is None:
        return 0.0
    want = np.array(RGB[color][::-1], np.int32)
    return float((np.abs(frame.astype(np.int32) - want).max(axis=2) < 70).mean())


def colors(*cs):
    return lambda: app.previewing and not app.busy and all(shows(c) > 0.05 for c in cs)


def said():
    return app.status.cget("text").strip()


def unplug(port):
    c = PLUGGED.pop(port)
    for src in list(app.hub.sources.values()):                 # Windows se lo dice a quien la tenía abierta
        if link(port) in src.spec and src.proc:
            src.proc.kill()
    return c


try:
    assert pump(colors("red"), 15), said()
    pump(lambda: False, 1.0)
    first = next(iter(app.hub.sources.values()))

    # 1) una nueva
    n0 = first.frames
    t0 = time.time()
    PLUGGED["p2"] = ("USB2.0 PC CAMERA", "lime")
    assert pump(colors("red", "lime"), 12), (said(), app.order)
    t1 = time.time() - t0
    assert app.order == ["HP Truevision HD", "USB2.0 PC CAMERA"] and app.cams["USB2.0 PC CAMERA"].use
    assert first in app.hub.sources.values() and first.frames > n0 and [p for _t, p in OPENS] == ["p1", "p2"], OPENS
    assert t1 < 4.0, t1
    assert "conectada" in said(), said()
    print("1) una cámara nueva entra sola en el mosaico: su imagen, a los {0:.1f} s de enchufarla; la otra ni se "
          "entera («{1}») OK".format(t1, said()))

    # 2) otra igual
    pump(lambda: False, 1.0)
    PLUGGED["p0"] = ("USB2.0 PC CAMERA", "blue")                # (Windows la lista antes que la otra)
    assert pump(colors("red", "lime", "blue"), 12), (said(), app.order)
    assert app.order == ["HP Truevision HD", "USB2.0 PC CAMERA", "USB2.0 PC CAMERA #2"], app.order
    assert [p for _t, p in OPENS] == ["p1", "p2", "p0"], OPENS
    print("2) otra igual entra como «USB2.0 PC CAMERA #2»; la que ya estaba conserva nombre y sitio, sin cortarse OK")

    # 3) se desenchufa y vuelve
    spawn = app.eng._spawn_t
    pump(lambda: False, 4.0)
    assert app.eng._spawn_t == spawn, "el mosaico se ha recolocado dos veces"
    spawn, order = app.eng._spawn_t, list(app.order)
    cam = unplug("p2")
    assert pump(lambda: shows("lime") < 0.01, 8)
    pump(lambda: False, 6.0)
    assert app.order == order and app.eng._spawn_t == spawn and shows("blue") > 0.05 and shows("red") > 0.05
    t0 = time.time()
    PLUGGED["p2"] = cam
    assert pump(lambda: shows("lime") > 0.05, 10), said()
    t3 = time.time() - t0
    assert app.eng._spawn_t == spawn and app.order == order and t3 < 3.0, t3
    print("3) se desenchufa: el mosaico no se toca, ni a los 6 s; vuelve, y su imagen sale a los {0:.1f} s en su "
          "sitio, sin reiniciar nada OK".format(t3))

    # 4) en otro puerto, con sus ajustes
    pump(lambda: False, 4.0)                                    # (que acabe de mirar)
    app.cams["USB2.0 PC CAMERA"].zoom.set(150)
    pump(lambda: False, 3.0)                                    # (se aplica casi un segundo después)
    assert pump(colors("red", "lime", "blue"), 8)
    cam = unplug("p2")
    assert pump(lambda: shows("lime") < 0.01, 8)
    PLUGGED["p5"] = cam
    assert pump(colors("red", "lime", "blue"), 12), (said(), app.order)
    assert app.order == order and app.cams["USB2.0 PC CAMERA"].zoom.get() == 150, app.order
    assert "p5" in app.vdev["USB2.0 PC CAMERA"]["spec"]
    print("4) vuelve en otro puerto USB: es ella, en su sitio y con sus ajustes OK")

    # 5) falta una y se enchufa otra
    pump(lambda: False, 4.0)
    cam = unplug("p5")
    assert pump(lambda: shows("lime") < 0.01, 8)
    PLUGGED["p7"] = ("Logitech C920", "yellow")
    assert pump(colors("red", "blue", "yellow"), 12), (said(), app.order)
    assert set(app.order) == set(order) | {"Logitech C920"} and shows("lime") < 0.01, app.order
    pump(lambda: False, 4.0)
    PLUGGED["p5"] = cam
    assert pump(colors("red", "lime", "blue", "yellow"), 10), said()
    print("5) con una que falta se enchufa otra: entra, y la que faltaba conserva su sitio para cuando vuelva OK")

    # 6) desmarcada a mano
    pump(lambda: False, 4.0)
    app._cam_set_use("Logitech C920", False)
    assert pump(lambda: app.previewing and not app.busy and shows("yellow") < 0.01, 10)
    PLUGGED.pop("p7")
    pump(lambda: False, 1.5)
    PLUGGED["p7"] = ("Logitech C920", "yellow")
    pump(lambda: False, 5.0)
    assert "Logitech C920" not in app.order and shows("yellow") < 0.01
    assert not app.cams["Logitech C920"].use and app.cams["Logitech C920"].to_cfg()["off"] is True
    print("6) la que desmarcaste tú no entra sola OK")

    # 7) grabando
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy, 15), said()
    PLUGGED["p8"] = ("Cam de la mesa", "yellow")
    assert pump(lambda: "al parar de grabar" in said(), 6), said()
    pump(lambda: False, 2.0)
    assert app.recording and "Cam de la mesa" not in app.order
    app.toggle_rec()
    assert pump(lambda: not app.recording and not app.busy, 30), said()
    assert pump(colors("red", "lime", "blue", "yellow"), 15), (said(), app.order)
    print("7) grabando no se toca nada; al parar, entra sola OK")

    # 8) «Refrescar dispositivos», sin la vigilancia
    pump(lambda: False, 4.0)
    app.usbwatch.close()
    unplug("p8")
    pump(lambda: False, 1.0)
    assert "Cam de la mesa" in app.order
    app._refresh_devices()
    assert pump(lambda: "Cam de la mesa" not in app.order and colors("red", "lime", "blue")(), 10), said()
    pump(lambda: False, 1.0)
    PLUGGED["p8"] = ("Cam de la mesa", "yellow")
    t0 = time.time()
    app._refresh_devices()
    assert pump(colors("red", "lime", "blue", "yellow"), 10), (said(), app.order)
    print("8) «Refrescar dispositivos»: lo que cambia se ve ya en la imagen ({0:.1f} s), y quita la que no está "
          "OK".format(time.time() - t0))
finally:
    app.usbwatch.close()
    app.eng.release_devices()
    root.destroy()
if not os.environ.get("CAMUI_KEEP"):
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_usb_caliente")
