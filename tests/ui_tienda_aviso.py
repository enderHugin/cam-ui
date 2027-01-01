# ui_tienda_aviso.py
"""(pack 85) El cam-ui de la Microsoft Store avisa cuando allí hay una versión nueva. La tienda es de mentira; la
aplicación, la de verdad.    xvfb-run -a python3 tests/ui_tienda_aviso.py
1) mientras la tienda dice que no (o no contesta), no se dice nada;
2) hay una: lo dice la barra de abajo, una ventana y el menú «Ayuda», y el botón abre la tienda;
3) grabando no sale: espera a que se pare;
4) la ventana sale una vez por versión; al abrir cam-ui otro día, solo queda en «Ayuda»;
5) el instalado de la web no pregunta nada a la tienda."""
import json
import os
import shutil
import sys
import time

import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("CAMUI_OFFLINE", None)
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_tienda_aviso_home")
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
camui.STORE_WATCH_S = (0.3, 0.3)
ASKED, OPENED, SAYS = [], [], [OSError("sin internet")]


def fake():
    ASKED.append(time.time())
    if isinstance(SAYS[0], Exception):
        raise SAYS[0]
    return SAYS[0]


camui.store_has_update = fake
camui.store_open = lambda: OPENED.append(1)
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 18778}}, f)


def start():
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


def wins():
    return [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.winfo_exists() and w.title() == "Versión nueva de cam-ui"]


def menu():
    m = tk.Menu(root, tearoff=0)
    app._menu_help(m)
    out = dict((m.entrycget(k, "label"), k) for k in range(m.index("end") + 1) if m.type(k) == "command")
    return m, out


def button(w, text):
    for c in w.winfo_children():
        if "text" in c.keys() and str(c.cget("text")) == text:
            return c
        b = button(c, text)
        if b is not None:
            return b
    return None


NEW = "Hay una versión nueva: abrir la Microsoft Store"
camui.STORE = True
root, app = start()
assert pump(lambda: len(ASKED) > 2, 20)
SAYS[0] = False
n = len(ASKED)
assert pump(lambda: len(ASKED) > n + 2, 20) and not wins() and NEW not in menu()[1]
print("1) la tienda no contesta, o dice que no hay: no se dice nada OK")

real = app._check_sources, app._update_timer, app._on_died
app._check_sources = app._update_timer = app._on_died = lambda *a, **k: None    # (grabando de mentira: sin ffmpeg detrás)
app.recording = True
SAYS[0] = True
assert pump(lambda: app._store_new, 20)
pump(lambda: False, 2.5)
assert not wins()
print("3) grabando no sale OK")
app.recording = False
app._check_sources, app._update_timer, app._on_died = real
assert pump(wins, 20)
n = len(ASKED)
assert "Microsoft Store" in app.status.cget("text"), app.status.cget("text")
m, items = menu()
assert NEW in items and items[NEW] == 0, items
if os.environ.get("SHOTS"):
    pump(lambda: False, 1)
    from PIL import ImageGrab
    ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((0, 0, 1100, 700)).save(os.path.join(os.environ["SHOTS"], "aviso.png"))
button(wins()[0], "Abrir la Microsoft Store").invoke()
assert OPENED == [1] and pump(lambda: not wins(), 5)
m.invoke(items[NEW])
assert OPENED == [1, 1]
pump(lambda: False, 2)
assert not wins() and len(ASKED) == n, "ya sabiéndolo, no hace falta seguir preguntando"
print("2) hay una: barra, ventana y «Ayuda», y los dos botones abren la tienda OK")

app.save_config()
with open(camui.CONFIG, encoding="utf-8") as f:
    assert json.load(f)["store_told"] == camui.APP_PACK
app.on_close()
root, app = start()
assert pump(lambda: app._store_said, 20)
pump(lambda: False, 1.5)
assert not wins() and NEW in menu()[1]
print("4) otro día: solo en «Ayuda» OK")
app.on_close()

camui.STORE = False
os.environ["CAMUI_OFFLINE"] = "1"
ASKED.clear()
root, app = start()
pump(lambda: False, 3)
assert not ASKED and not wins() and NEW not in menu()[1]
app.on_close()
print("5) el de la web no pregunta a la tienda OK")
print("TODO OK ui_tienda_aviso")
os._exit(0)
