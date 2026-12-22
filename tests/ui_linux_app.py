# ui_linux_app.py
"""La versión para Linux (pack 67), en la aplicación de verdad (CamApp con su ventana Tk; hace falta un
display: xvfb-run -a python3 tests/ui_linux_app.py), como la primera vez en un Debian 12 recién
instalado.

Lo que es de verdad: el ffmpeg 5.1 (el de Debian 12, compilado aquí; si no está, el del sistema),
PulseAudio con un «micrófono» que da un pitido de 440 Hz, el código que pregunta al driver por las
cámaras (V4L2) y todo cam-ui. Lo que no: la webcam (aquí no hay /dev/video*: se contesta como el
driver uvcvideo de una «HP Truevision HD», ver _fake_v4l2, y ffmpeg, en vez de leer de ella, saca
una imagen de prueba del mismo tamaño), y la ventana de contraseña de Debian (un pkexec de mentira
que «instala» lo que se le pide).

1) sin ffmpeg instalado: lo dice y ofrece instalarlo, sin intentar abrir las cámaras ni sacar
   errores; la cámara ya aparece (se le pregunta al driver, sin ffmpeg);
2) «Instalar» -> apt-get install -y ffmpeg con la ventana de contraseña; al terminar, sola: el micro
   predeterminado de PulseAudio en los dos canales y la vista previa en marcha;
3) la cámara se abre con -f v4l2 en su mejor modo (1280x720 a 30 fps, MJPEG), el micro con -f pulse;
4) se graba y la grabación tiene la imagen y el pitido del micro;
5) «Propiedades del driver»: sin qv4l2, ofrece instalarlo; luego lo abre con esa cámara;
6) la cámara virtual dice que aún no está en Linux; título «cam-ui», fuentes DejaVu, icono de
   ventana; «Arrancar con Linux» en el menú Herramientas."""
import os
import sys
import json
import time
import shutil
import socket
import subprocess

import numpy as np
import tkinter as tk
from tkinter import font as tkfont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import camui  # noqa: E402
from _fake_v4l2 import FakeV4L2, HP, HP_META  # noqa: E402

assert camui.DEV_OS == "linux"
HOME = os.path.join(HERE, "_ui_linux_app_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
BIN = os.path.join(HOME, "bin")
os.makedirs(BIN)
os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, "config")
REAL = "/opt/ffmpeg51/bin/ffmpeg" if os.path.isfile("/opt/ffmpeg51/bin/ffmpeg") else shutil.which("ffmpeg")
FAKE = os.path.join(HOME, "ffmpeg")                # aún no existe: «sin ffmpeg instalado»
CALLS = os.path.join(HOME, "llamadas.txt")
APT = os.path.join(HOME, "apt.txt")
QV = os.path.join(HOME, "qv4l2.txt")
DEVDIR = os.path.join(HOME, "dev")
with open(FAKE + ".listo", "w") as f:
    f.write('''#!{py}
import os, sys
a = sys.argv[1:]
with open({calls!r}, "a") as f:
    f.write(" ".join(a) + "\\n")
if "v4l2" in a:                # la webcam: una imagen de prueba de su tamaño y a su ritmo
    k = a.index("v4l2") - 1
    i = a.index("-i", k)
    o = dict(zip(a[k + 2:i:2], a[k + 3:i:2]))
    src = "testsrc2=size={{0}}:rate={{1}}".format(o.get("-video_size", "640x480"), o.get("-framerate", "30"))
    a = a[:k] + ["-re", "-f", "lavfi", "-i", src] + a[i + 2:]
os.execv({real!r}, [{real!r}] + a)
'''.format(py=sys.executable, real=REAL, calls=CALLS))
with open(os.path.join(BIN, "pkexec"), "w") as f:
    f.write('''#!/bin/sh
echo "$@" >> {apt}
sleep 1
case "$*" in *ffmpeg*) cp {fake}.listo {fake}; chmod +x {fake};; esac
case "$*" in *qv4l2*) printf '#!/bin/sh\\necho "$@" >> {qv}\\nsleep 20\\n' > {bin}/qv4l2; chmod +x {bin}/qv4l2;; esac
'''.format(apt=APT, fake=FAKE, qv=QV, bin=BIN))
os.chmod(os.path.join(BIN, "pkexec"), 0o755)

# PulseAudio con un «micrófono» de 440 Hz
SRC = "camui_prueba_seno"
if subprocess.run(["pactl", "info"], capture_output=True).returncode != 0:
    subprocess.run(["pulseaudio", "--start", "--exit-idle-time=-1"], capture_output=True)
    time.sleep(1)
mod = subprocess.run(["pactl", "load-module", "module-sine-source", "rate=48000", "frequency=440",
                      "source_name=" + SRC], capture_output=True, text=True).stdout.strip()
assert mod.isdigit(), "sin PulseAudio"
subprocess.run(["pactl", "set-default-source", SRC])

for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")        # no existe: la primera vez
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.DEF_DIR = os.path.join(HOME, "Vídeos")
camui.FFMPEG = FAKE
fake = FakeV4L2(DEVDIR, {"video0": HP, "video1": HP_META})
fake.install(camui)
SAID = []
for fn in ("showerror", "showwarning", "showinfo"):
    setattr(camui.messagebox, fn, lambda t, m, *a, fn=fn, **k: SAID.append((fn, t, m)))
camui.messagebox.askretrycancel = lambda t, m, *a, **k: SAID.append(("retry", t, m)) and False
camui.messagebox.askyesno = lambda t, m, *a, **k: SAID.append(("yesno", t, m)) and False

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
CAM = "HP Truevision HD"


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def calls():
    try:
        return open(CALLS).read().splitlines()
    except OSError:
        return []


def dlg():
    return getattr(app, "_pkg_dlg", None)


try:
    # 1) sin ffmpeg
    assert pump(lambda: dlg() is not None and dlg()["top"].winfo_exists(), 10)
    d = dlg()
    assert d["top"].title() == "Falta ffmpeg" and d["cmd"] == "sudo apt install ffmpeg", d
    assert pump(lambda: CAM in app.vdev, 10), sorted(app.vdev)
    assert app.vdev[CAM]["spec"] == os.path.join(DEVDIR, "video0")
    pump(lambda: False, 1.5)
    assert not app.previewing and not SAID, SAID
    assert "Falta ffmpeg" in app.status.cget("text"), app.status.cget("text")
    print("1) sin ffmpeg: lo dice y ofrece instalarlo (orden «sudo apt install ffmpeg»), sin errores ni "
          "intentos de abrir nada; la cámara «{0}» ya aparece OK".format(CAM))

    # 2) instalar
    d["install"]()
    assert "contraseña" in d["prog"].cget("text")
    assert pump(lambda: not d["top"].winfo_exists(), 20)
    assert open(APT).read().split("\n")[0] == "apt-get install -y ffmpeg"
    # (el de esta prueba, aunque haya otro micro de 440 Hz: entonces se llaman «… #1» y «… #2»)
    assert pump(lambda: [l for l, dd in app.adev.items() if dd["spec"] == SRC], 20), sorted(app.adev)
    mic = [l for l, dd in app.adev.items() if dd["spec"] == SRC][0]
    assert pump(lambda: app.arow["L"].dev.get() == mic, 20), (sorted(app.adev), app.arow["L"].dev.get())
    assert app.arow["R"].dev.get() == mic and app.cams[CAM].use
    assert pump(lambda: app.previewing and not app.busy and CAM in app._run_labels, 60), \
        (app.status.cget("text"), SAID)
    src = [x for x in app.hub.sources.values() if x.spec == app.vdev[CAM]["spec"]]
    src = src[0] if src else None
    assert pump(lambda: src is not None and src.size == (1280, 720) and src.frames > 15, 30), \
        (src and src.size, src and src.err)
    print("2) «Instalar»: apt-get install -y ffmpeg con la ventana de contraseña; al acabar, solo: el "
          "micro de PulseAudio en L y R y la vista previa en marcha ({0} fotogramas) OK".format(src.frames))

    # 3) órdenes
    c = calls()
    v = [x for x in c if "v4l2" in x]
    assert v and "-f v4l2 -input_format mjpeg -video_size 1280x720 -framerate 30 -i " + \
        os.path.join(DEVDIR, "video0") in v[0], v
    p = [x for x in c if "-f pulse" in x]
    assert p and "-f pulse -fragment_size 9600 -i " + SRC in p[0], p
    assert [x for x in c if x.startswith("-hide_banner -sources pulse")]
    print("3) la cámara con -f v4l2 en su mejor modo (1280x720 @ 30, MJPEG); el micro con -f pulse "
          "(búfer de 50 ms) OK")

    # 4) grabar (cuando no está a mitad de un reinicio de la vista previa)
    assert pump(lambda: app.previewing and not app.busy, 20)
    app.toggle_rec()
    assert pump(lambda: app.recording, 20), (app.status.cget("text"), SAID, app.busy)
    pump(lambda: False, 4.0)
    app.toggle_rec()
    assert pump(lambda: not app.recording and not app.busy, 30)
    pump(lambda: False, 2.0)
    vids = []
    for dp, _dn, fns in os.walk(app.v_dir.get()):
        vids += [os.path.join(dp, x) for x in fns if x.endswith((".mp4", ".mkv"))]
    assert vids, os.listdir(HOME)
    out = max(vids, key=os.path.getmtime)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                            "-of", "json", out], capture_output=True, text=True).stdout
    st = json.loads(probe)["streams"]
    assert [s["codec_type"] for s in st][:2] == ["video", "audio"], st
    pcm = subprocess.run([REAL, "-v", "error", "-i", out, "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    x = np.frombuffer(pcm, np.int16).astype(float)
    assert len(x) > 16000 * 2.5, len(x)
    x = x[8000:] * np.hanning(len(x) - 8000)
    sp = np.abs(np.fft.rfft(x))
    hz = np.fft.rfftfreq(len(x), 1 / 16000.0)
    peak = hz[np.argmax(sp)]
    assert abs(peak - 440) < 5 and sp.max() > 50 * np.median(sp), (peak, sp.max(), np.median(sp))
    print("4) graba: {0} ({1}x{2}) con el sonido del micro (pico en {3:.0f} Hz, el pitido de prueba) "
          "OK".format(os.path.basename(out), st[0]["width"], st[0]["height"], peak))

    # 5) controles del driver
    app.sel = CAM
    app._driver_dialog()
    d = dlg()
    assert d["top"].winfo_exists() and d["top"].title() == "Controles de la cámara" and \
        d["cmd"] == "sudo apt install qv4l2"
    d["install"]()
    assert pump(lambda: not d["top"].winfo_exists(), 20)
    assert pump(lambda: os.path.exists(QV), 10)
    assert open(QV).read().split() == ["-d", os.path.join(DEVDIR, "video0")]
    assert "qv4l2" in app.status.cget("text")
    print("5) «Propiedades del driver»: sin qv4l2 ofrece instalarlo; luego lo abre con esa cámara "
          "(qv4l2 -d …/video0) OK")

    # 6) lo demás
    SAID.clear()
    app.toggle_vcam()          # (pack 68: sin v4l2loopback, ofrece ponerla; ver ui_linux_vcam)
    root.update()
    vd = getattr(app, "_vcam_dlg_info", None)
    assert vd and vd["top"].winfo_exists() and vd["buttons"] == ["Poner la cámara virtual"] and \
        not app.vcam_on and not SAID, (vd, SAID)
    vd["top"].destroy()
    assert root.title().startswith("cam-ui ·"), root.title()
    fam = tkfont.Font(family=camui.UI_FONT, size=-15).actual()["family"]
    assert fam == "DejaVu Sans" and tkfont.Font(family=camui.MONO_FONT).actual()["family"] == \
        "DejaVu Sans Mono", fam
    assert getattr(app, "_win_icon", None) is not None
    app._menu_fill("Herramientas")
    m = app._menus["Herramientas"]
    labs = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) == "command"]
    assert "Arrancar con Linux" in labs, labs
    m.invoke(labs.index("Arrancar con Linux"))
    root.update()
    auto = os.path.join(HOME, "config", "autostart", "cam-ui.desktop")
    assert os.path.isfile(auto) and app.startup_on
    app._menu_fill("Herramientas")
    labs = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) == "command"]
    assert "No arrancar con Linux" in labs
    print("6) cámara virtual: ofrece ponerla (v4l2loopback); título «cam-ui», fuente "
          "{0}, icono de ventana; «Arrancar con Linux» crea ~/.config/autostart/cam-ui.desktop OK".format(fam))
finally:
    try:
        app.eng.release_devices()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    subprocess.run(["pactl", "unload-module", mod], capture_output=True)
    subprocess.run(["pkill", "-f", os.path.join(BIN, "qv4l2")], capture_output=True)
    if not os.environ.get("KEEP"):
        shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_linux_app")
