# ui_camara.py
"""(pack 86) Encender la cámara virtual propia en Windows, en la aplicación de verdad (ponerla en Windows es de mentira
aquí; de verdad, camara.yml y store.yml).    xvfb-run -a python3 tests/ui_camara.py
1) la primera vez se pone sola y se enciende, sin preguntar nada; la segunda ya está;
2) quien ya la usaba con OBS: al abrir cam-ui se enciende la nueva y se le dice, una vez, que elija «cam-ui»;
3) si no se deja poner y no hay OBS: qué ha pasado, y «Volver a intentarlo»;
4) si no se deja poner pero OBS está: con la de OBS;
5) ya la usa otro cam-ui: lo dice."""
import json
import os
import shutil
import sys
import time

import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_camara_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.list_devices = lambda: ([], [])
camui.DEV_OS = "windows"
STATE = {"ready": False, "fail": None, "obs": False, "busy": False, "puts": 0}


def put():
    STATE["puts"] += 1
    time.sleep(0.4)
    if STATE["fail"]:
        raise RuntimeError(STATE["fail"])
    STATE["ready"] = True


class Fake:
    PixelFormat = camui.ObsCam.PixelFormat

    def __init__(self, w, h, fps, fmt=None):
        if STATE["busy"]:
            raise RuntimeError("la cámara virtual está en uso (in use): ya envía a ella otro cam-ui de este PC")
        self.size = (w, h)

    def send(self, f):
        pass

    def close(self):
        pass


class Own(Fake):
    device = "cam-ui"


class Obs(Fake):
    device = "OBS Virtual Camera"


camui.camara_ready, camui.camara_put = (lambda: STATE["ready"]), put
camui.obs_vcam_registered = lambda: STATE["obs"]
camui.CamuiCam, camui.ObsCam, camui.load_pyvirtualcam = Own, Obs, lambda: camui._CamModule


def start(**cfg):
    with open(camui.CONFIG, "w", encoding="utf-8") as f:
        json.dump(dict({"version": 3, "fps": 30, "phonecam": {"port": 18779}}, **cfg), f)
    camui._CamModule.reserve = False
    root = tk.Tk()
    root.geometry("1100x700")
    app = camui.CamApp(root)
    app._tray_asked = True
    return root, app


def pump(cond, secs):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(0.03)
    return False


def wins(title):
    return [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.winfo_exists() and w.title() == title]


def shot(name):
    if os.environ.get("SHOTS"):
        pump(lambda: False, 0.6)
        from PIL import ImageGrab
        ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((0, 0, 1100, 700)).save(os.path.join(os.environ["SHOTS"], name + ".png"))


def saved():
    app.save_config()
    with open(camui.CONFIG, encoding="utf-8") as f:
        return json.load(f)


NEWS, PROBLEM = "La cámara virtual ha cambiado", "Cámara virtual"
root, app = start()
pump(lambda: not app.busy, 10)
app._vcam_enable()
assert not app.vcam_on and "Preparando" in app.status.cget("text") and saved()["vcam"]["on"] is True
app._vcam_enable()                                            # (otra pulsación mientras tanto)
assert pump(lambda: app.vcam_on, 10) and STATE["puts"] == 1 and app.vcam.device == "cam-ui"
assert "elige «cam-ui»" in app.status.cget("text"), app.status.cget("text")
pump(lambda: False, 0.5)
assert not wins(NEWS) and not wins(PROBLEM)
app._vcam_disable()
app._vcam_enable()
assert app.vcam_on and STATE["puts"] == 1
app.on_close()
print("1) la primera vez se pone sola y se enciende; la segunda, al momento OK")

STATE["ready"] = False
root, app = start(vcam={"on": True, "size": [1280, 720]})
assert pump(lambda: app.vcam_on, 15) and pump(lambda: wins(NEWS), 5)
shot("aviso")
assert saved()["cam_told"] is True
app.on_close()
root, app = start(vcam={"on": True, "size": [1280, 720]}, cam_told=True)
assert pump(lambda: app.vcam_on, 15)
pump(lambda: False, 1)
assert not wins(NEWS)
app.on_close()
print("2) quien usaba la de OBS: se enciende la nueva y se le dice una vez OK")

STATE.update(ready=False, fail="Windows no ha querido registrar la cámara de 64 bits (código 3)")
root, app = start()
pump(lambda: not app.busy, 10)
app._vcam_enable()
assert pump(lambda: wins(PROBLEM), 10) and not app.vcam_on
d = app._vcam_dlg_info
assert "código 3" in d["text"] and "antivirus" in d["text"], d["text"]
shot("fallo")
STATE["fail"] = None
d["again"].invoke()
assert pump(lambda: app.vcam_on, 10) and not wins(PROBLEM)
app.on_close()
print("3) si no se deja poner, dice por qué, y «Volver a intentarlo» OK")

STATE.update(ready=False, fail="no", obs=True)
root, app = start()
pump(lambda: not app.busy, 10)
app._vcam_enable()
assert pump(lambda: app.vcam_on, 10) and app.vcam.device == "OBS Virtual Camera" and not wins(PROBLEM)
assert "elige «OBS Virtual Camera»" in app.status.cget("text")
app.on_close()
print("4) no se deja poner, pero está OBS: con la de OBS OK")

STATE.update(ready=True, fail=None, obs=False, busy=True)
root, app = start()
pump(lambda: not app.busy, 10)
app._vcam_enable()
assert pump(lambda: wins(PROBLEM), 10) and "Otro cam-ui" in app._vcam_dlg_info["text"]
app.on_close()
print("5) ya la usa otro cam-ui: lo dice OK")
print("TODO OK ui_camara")
os._exit(0)
