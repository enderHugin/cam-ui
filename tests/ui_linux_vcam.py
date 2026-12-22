# ui_linux_vcam.py
"""La cámara virtual en Linux (pack 68), en la aplicación de verdad (CamApp con su ventana Tk; hace falta
un display: xvfb-run -a python3 tests/ui_linux_vcam.py).

En Linux, la cámara virtual es un dispositivo de v4l2loopback (un módulo del kernel) llamado «cam-ui»,
que Zoom, Meet o Firefox ven como una cámara más. Aquí no se puede cargar un módulo del kernel: lo que
se ejecuta es el script de verdad que cam-ui le da a la ventana de contraseña (un pkexec de mentira),
pero con apt-get, modinfo, lsmod y modprobe de mentira (modprobe «crea» /dev/video42, y el driver
V4L2 de mentira contesta como v4l2loopback), y /etc en una carpeta de la prueba. pyvirtualcam
también es de mentira: apunta con qué se abre.

1) sin el módulo: 📹 ofrece ponerla («Poner la cámara virtual»), sin errores;
2) «Poner…»: el script instala v4l2loopback-dkms (y las cabeceras del kernel), deja la configuración
   para cada arranque (/etc/modprobe.d y /etc/modules-load.d: «cam-ui», /dev/video42,
   exclusive_caps=1) y carga el módulo; en cuanto aparece la cámara, se activa sola: pyvirtualcam se
   abre con ese dispositivo y backend v4l2loopback;
3) mientras cam-ui le manda imagen, esa cámara no aparece en su propia lista de cámaras;
4) con el módulo ya instalado: no se reinstala, solo se crea la cámara;
5) con Secure Boot (el kernel rechaza el módulo sin firmar): se explica cómo registrar la firma.
"""
import os
import sys
import json
import time
import shutil
import subprocess

import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import camui  # noqa: E402
from _fake_v4l2 import FakeV4L2, HP, HP_META  # noqa: E402

assert camui.DEV_OS == "linux"
HOME = os.path.join(HERE, "_ui_linux_vcam_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
BIN = os.path.join(HOME, "bin")
ETC = os.path.join(HOME, "etc")
DEV = os.path.join(HOME, "dev")
STATE = os.path.join(HOME, "estado")             # «instalado», «securebot»
os.makedirs(BIN)
os.makedirs(STATE)
os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
LOG = os.path.join(HOME, "ordenes.txt")
NODE = {"card": "cam-ui", "driver": "v4l2 loopback", "loopback": True,
        "formats": [["YU12", [[1280, 720, [30]]]]]}


def fake(name, body):
    with open(os.path.join(BIN, name), "w") as f:
        f.write("#!/bin/sh\necho \"{0} $*\" >> {1}\n{2}\n".format(name, LOG, body))
    os.chmod(os.path.join(BIN, name), 0o755)


fake("pkexec", 'CAMUI_ETC={etc} exec "$@"'.format(etc=ETC))      # (ya «con permiso»)
fake("apt-get", '[ "$1" = install ] && touch {st}/instalado; exit 0'.format(st=STATE))
fake("modinfo", '[ -e {st}/instalado ]'.format(st=STATE))
fake("lsmod", "exit 0")
fake("modprobe", '''[ "$1" = -r ] && exit 0
if [ -e {st}/secureboot ]; then echo "modprobe: ERROR: could not insert 'v4l2loopback': Key was rejected by service" >&2; exit 1; fi
echo '{node}' > {dev}/video42.json; touch {dev}/video42'''.format(st=STATE, dev=DEV, node=json.dumps(NODE)))

for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.APP_FILE = os.path.join(HOME, "camui.py")           # (el script se escribe a su lado)
camui.SCREEN_CAPTURE = False
fv = FakeV4L2(DEV, {"video0": HP, "video1": HP_META})
fv.install(camui)
INSTALLED = {"v": False}
camui.v4l2loopback_installed = lambda: INSTALLED["v"] or os.path.exists(os.path.join(STATE, "instalado"))
camui.pulse_list_sources = lambda: []
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 0}}, f)

OPENED = []


class FakeVcam:
    class PixelFormat:
        RGB, BGR, RGBA = "RGB", "BGR", "RGBA"

    class Camera:
        def __init__(self, w, h, fps, fmt=None, **kw):
            OPENED.append(dict(kw, w=w, h=h, fmt=fmt))
            self.device = kw.get("device", "")

        def send(self, frame):
            pass

        def sleep_until_next_frame(self):
            time.sleep(0.03)

        def close(self):
            pass


SAID = []
for fn in ("showerror", "showwarning", "showinfo"):
    setattr(camui.messagebox, fn, lambda t, m, *a, fn=fn, **k: SAID.append((fn, t, m)))

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
app.vcam._module = FakeVcam


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def dlg():
    return getattr(app, "_vcam_dlg_info", None)


def reset():
    if app.vcam_on:
        app._vcam_disable()
    for f in ("video42", "video42.json"):
        if os.path.exists(os.path.join(DEV, f)):
            os.remove(os.path.join(DEV, f))
    for f in os.listdir(STATE):
        os.remove(os.path.join(STATE, f))
    if os.path.exists(LOG):
        os.remove(LOG)
    OPENED.clear()
    SAID.clear()


try:
    assert pump(lambda: "HP Truevision HD" in app.vdev and not app.busy, 30), sorted(app.vdev)

    # 1) sin el módulo
    reset()
    app.toggle_vcam()
    root.update()
    d = dlg()
    assert d and d["top"].winfo_exists() and d["kind"] == "install", d
    assert d["buttons"] == ["Poner la cámara virtual"] and "v4l2loopback" in d["text"] and \
        "«cam-ui»" in d["text"] and not app.vcam_on and not SAID, (d, SAID)
    print("1) sin el módulo: 📹 ofrece «Poner la cámara virtual» (v4l2loopback, aparecerá como "
          "«cam-ui»), sin errores OK")

    # 2) ponerla
    d["setup"]()
    assert "contraseña" in d["prog"].cget("text")
    assert pump(lambda: app.vcam_on, 20), (d["prog"].cget("text"), open(LOG).read() if os.path.exists(LOG) else "")
    orders = open(LOG).read()
    assert "pkexec sh " in orders and "apt-get install -y v4l2loopback-dkms linux-headers-" in orders and \
        "modprobe v4l2loopback" in orders, orders
    conf = open(os.path.join(ETC, "modprobe.d", camui.VCAM_LINUX_CONF)).read().strip()
    assert conf == "options v4l2loopback devices=1 video_nr=42 card_label=cam-ui exclusive_caps=1", conf
    assert open(os.path.join(ETC, "modules-load.d", camui.VCAM_LINUX_CONF)).read().strip() == "v4l2loopback"
    assert OPENED and OPENED[-1]["device"] == os.path.join(DEV, "video42") and \
        OPENED[-1]["backend"] == "v4l2loopback", OPENED
    assert "«cam-ui»" in app.status.cget("text"), app.status.cget("text")
    print("2) «Poner…»: instala v4l2loopback-dkms y las cabeceras, deja «cam-ui» (/dev/video42, "
          "exclusive_caps=1) para cada arranque y carga el módulo; se activa sola: «{0}» OK".format(
              app.status.cget("text")))

    # 3) no se lista a sí misma
    NODE_ON = dict(NODE, streaming=True)
    with open(os.path.join(DEV, "video42.json"), "w") as f:
        json.dump(NODE_ON, f)
    q = camui.v4l2_query(os.path.join(DEV, "video42"))
    assert q["capture"] and q["name"] == "cam-ui", q
    assert [c["name"] for c in camui.v4l2_list_cameras()] == ["HP Truevision HD"]
    app._refresh_devices()
    assert pump(lambda: not app.busy, 10)
    assert "cam-ui" not in app.vdev and not [lb for lb in app.vdev if "video42" in app.vdev[lb]["spec"]]
    print("3) mientras cam-ui le manda imagen, su cámara virtual no sale en su lista de cámaras OK")

    # 4) módulo ya instalado
    reset()
    INSTALLED["v"] = True
    open(os.path.join(STATE, "instalado"), "w").close()
    app.toggle_vcam()
    root.update()
    d = dlg()
    assert d["kind"] == "load" and "Está instalado" in d["text"], d["text"]
    d["setup"]()
    assert pump(lambda: app.vcam_on, 20)
    assert "apt-get install" not in open(LOG).read()
    INSTALLED["v"] = False
    print("4) con el módulo ya instalado: no se reinstala, solo se crea la cámara OK")

    # 5) Secure Boot
    reset()
    open(os.path.join(STATE, "secureboot"), "w").close()
    app.toggle_vcam()
    root.update()
    d = dlg()
    d["setup"]()
    assert pump(lambda: "Secure Boot" in d["prog"].cget("text"), 20), d["prog"].cget("text")
    assert "mokutil --import" in d["prog"].cget("text") and not app.vcam_on
    assert all(b.instate(["!disabled"]) for b in d["acts"])
    print("5) con Secure Boot (el kernel rechaza el módulo): se explica cómo registrar su firma "
          "(mokutil) y se puede volver a intentar OK")
finally:
    try:
        app._vcam_disable()
    except Exception:
        pass
    try:
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_linux_vcam")
