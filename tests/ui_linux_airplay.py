# ui_linux_airplay.py
"""«Duplicar pantalla» del iPhone (AirPlay) en Linux (pack 70), en la aplicación de verdad (hace falta un
display, UxPlay y Avahi: xvfb-run -a python3 tests/ui_linux_airplay.py). UxPlay es el de verdad; el iPhone
es de mentira (_iphone_falso.py): hace el mismo saludo, cifra su vídeo y su sonido igual, y solo manda
imagen cuando algo cambia. La instalación, con un pkexec y un apt-get de mentira.

1) sin UxPlay: el menú ofrece instalarlo; hecho, se enciende solo y dice qué tocar en el iPhone;
2) se anuncia en la red como «cam-ui (…)»;
3) un iPhone que duplica aparece solo en el mosaico; con la pantalla quieta sigue vivo; al girar, gira;
4) grabando: su imagen y su sonido (en su propia pista) quedan en el archivo;
5) si deja de duplicar y vuelve, sigue en su casilla (también mientras se graba);
6) si UxPlay se cierra solo, vuelve a arrancar;
7) en la página del móvil, un iPhone ve cómo hacerlo (y Larix, si no le sale);
8) se queda encendido para la próxima vez; al apagarlo no queda ningún UxPlay en marcha."""
import io
import os
import re
import sys
import json
import time
import shutil
import signal
import threading
import subprocess

import numpy as np
from PIL import Image
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import camui  # noqa: E402

REAL = os.environ.get("UXPLAY") or shutil.which("uxplay")
if not REAL:
    print("(sin UxPlay: no se prueba nada) TODO OK ui_linux_airplay")
    sys.exit(0)
from _iphone_falso import IPhone  # noqa: E402
_v = re.search(r"UxPlay 1\.(\d+)", subprocess.run([REAL, "-h"], capture_output=True, text=True).stdout)
if _v and 63 < int(_v.group(1)) < 71:
    print("(UxPlay 1.{0} pierde imágenes él solo: pon otro en UXPLAY) TODO OK ui_linux_airplay".format(_v.group(1)))
    sys.exit(0)

assert camui.DEV_OS == "linux"
HOME = os.path.join(HERE, "_ui_linux_airplay_home")
shutil.rmtree(HOME, ignore_errors=True)
BIN = os.path.join(HOME, "bin")
os.makedirs(BIN)
os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
for n_, body in (("pkexec", 'exec "$@"'), ("systemctl", "exit 0"),
                 ("apt-get", 'echo "$*" >> {0}/apt.txt; [ "$1" = install ] && ln -sf {1} {2}/uxplay; exit 0'.format(
                     HOME, REAL, BIN))):
    with open(os.path.join(BIN, n_), "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(os.path.join(BIN, n_), 0o755)
camui.airplay_available = lambda: os.path.exists(os.path.join(BIN, "uxplay"))
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.APP_FILE = os.path.join(HOME, "camui.py")
camui.SCREEN_CAPTURE = False
camui.v4l2_list_cameras = lambda: []
camui.pulse_list_sources = lambda: []
camui.AIRPLAY_PORT = 35100
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 18655}, "dir": HOME}, f)
SAID = []
for fn in ("showerror", "showwarning", "showinfo"):
    setattr(camui.messagebox, fn, lambda t, m, *a, **k: SAID.append((t, m)))

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
app.v_dir.set(HOME)


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def bg(f, *a, secs=40):
    """f en un hilo, con cam-ui atendiendo."""
    res = {}

    def run():
        try:
            res["r"] = f(*a)
        except BaseException as e:
            res["e"] = e
    threading.Thread(target=run, daemon=True).start()
    assert pump(lambda: res, secs), f
    if "e" in res:
        raise res["e"]
    return res["r"]


def look():
    """La última imagen de esa pantalla: (tamaño, color de abajo a la derecha)."""
    sid = app.airplay._sid
    d = sid and app.phonecam.latest(sid)[0]
    if not d:
        return None, None
    im = Image.open(io.BytesIO(d)).convert("RGB")
    px = np.asarray(im)[-60:-20, -60:-20].reshape(-1, 3).mean(0)
    for name, want in (("red", (255, 0, 0)), ("green", (0, 128, 0)), ("blue", (0, 0, 255))):
        if abs(px - want).max() < 14:               # el color de verdad, no uno parecido
            return im.size, name
    return im.size, tuple(int(v) for v in px)


def uxplays():
    out = []
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                a = open("/proc/{0}/cmdline".format(p), "rb").read().split(b"\0")
            except OSError:
                continue
            if a and a[0].endswith(b"uxplay") and b"35100" in a:
                out.append(int(p))
    return out


def iphone():
    p = IPhone(camui.AIRPLAY_PORT + 1)
    p.video()
    return p


phone = None
try:
    assert pump(lambda: app.phonecam.active and not app.busy, 30)
    air = app.airplay
    # 1)
    assert not air.on
    app._airplay_dialog()
    d = app._air_dlg_info
    assert d["act"].cget("text") == "Instalar" and "UxPlay" in d["body"].cget("text")
    d["act"].invoke()
    assert pump(lambda: d["act"].cget("text") == "Apagar", 20), d["prog"].cget("text")
    apt = open(os.path.join(HOME, "apt.txt")).read()
    assert "install -y uxplay avahi-daemon" in apt and "gstreamer1.0-libav" in apt, apt
    assert "«{0}»".format(air.name) in d["body"].cget("text") and air.on
    assert pump(lambda: uxplays(), 10)
    assert pump(lambda: "Esperando al iPhone" in d["prog"].cget("text"), 5), d["prog"].cget("text")
    time.sleep(2)
    print("1) sin UxPlay: el menú ofrece instalarlo; hecho, se enciende solo y dice qué tocar OK")

    # 2)
    if shutil.which("avahi-browse"):
        o = bg(lambda: subprocess.run(["avahi-browse", "-tpr", "_airplay._tcp"], capture_output=True, text=True,
                                      timeout=20).stdout)
        o = re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), o)
        assert air.name in o, o
        print("2) se anuncia en la red como «{0}» OK".format(air.name))

    # 3)
    phone = bg(iphone)
    bg(phone.show, 498, 1080, "red", 10)
    assert pump(lambda: len(app.order) == 1, 10), app.order
    lab = app.order[0]
    assert lab in ("📱 Pantalla de iPhone de Prueba", "📱 Pantalla de iPhone"), lab       # (1.62 no dice quién)
    assert pump(lambda: look() == ((498, 1080), "red"), 5), look()
    assert pump(lambda: app.previewing and not app.busy, 40)
    assert pump(lambda: "✔" in d["prog"].cget("text"), 5)
    sid = air._sid
    pump(lambda: False, 11)                               # quieta: más de lo que tarda en darse por caída
    assert air._sid == sid and time.time() - app.phonecam.latest(sid)[2] < 2.5
    src = [x for x in app.hub.sources.values() if sid in str(x.spec)][0]
    assert src.size == (498, 1080), src.size
    bg(phone.show, 1920, 886, "blue", 10)
    assert pump(lambda: look() == ((1920, 886), "blue"), 5), look()
    assert app.order == [lab]
    print("3) «{0}» sale sola en el mosaico; quieta sigue viva; al girar llega girada OK".format(lab))

    # 4) y 5)
    snd = threading.Thread(target=phone.sound, args=(40,), daemon=True)
    snd.start()
    assert pump(lambda: app.phonecam.audio_active(sid), 10)
    pump(lambda: False, 5)
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy, 40)
    pump(lambda: False, 6)
    old, phone = phone, None
    bg(old.bye)
    pump(lambda: False, 5)
    assert not air.live
    phone = bg(iphone)
    bg(phone.show, 1920, 886, "green", 10)
    assert pump(lambda: look()[1] == "green", 8), look()
    assert air._sid == sid and app.recording and app.order == [lab], (air._sid, sid, app.order)
    pump(lambda: False, 6)
    final = app.rec_final
    app.toggle_rec()
    assert pump(lambda: not app.recording and not app.busy, 60)
    assert pump(lambda: os.path.exists(final), 30), os.listdir(HOME)

    def color(at):
        raw = subprocess.run([camui.FFMPEG, "-v", "error", "-ss", str(at), "-i", final, "-frames:v", "1", "-vf",
                              "scale=64:36", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        a = np.frombuffer(raw, np.uint8).reshape(36, 64, 3)[12:30, 20:44].reshape(-1, 3).mean(0)
        return ("red", "green", "blue")[int(a.argmax())]
    dur = float(re.search(r"Duration: \d+:(\d+):([\d.]+)", subprocess.run(
        [camui.FFMPEG, "-i", final], capture_output=True, text=True).stderr).group(2))
    assert color(2) == "blue" and color(dur - 2) == "green", (color(2), color(dur - 2), dur)
    n_a = len(re.findall(r"Stream #0:\d+.*Audio", subprocess.run([camui.FFMPEG, "-i", final], capture_output=True,
                                                                 text=True).stderr))
    raw = subprocess.run([camui.FFMPEG, "-v", "error", "-ss", "1", "-t", "3", "-i", final, "-map",
                          "0:a:{0}".format(n_a - 1), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    a = np.frombuffer(raw, "<i2").astype(float)
    hz = abs(np.fft.rfft(a[:48000])).argmax()
    assert abs(a).max() > 5000 and 995 <= hz <= 1005, (n_a, len(a), hz)
    print("4) grabado: su imagen y su sonido ({0} Hz, en su propia pista) OK".format(hz))
    print("5) deja de duplicar y vuelve, grabando: sigue en su casilla, y en el archivo OK")

    # 6)
    bg(phone.bye)
    phone = None
    pid = uxplays()
    os.kill(pid[0], signal.SIGKILL)
    assert pump(lambda: uxplays() and uxplays() != pid, 15)
    pump(lambda: False, 3)
    phone = bg(iphone)
    bg(phone.show, 498, 1080, "red", 10)
    assert pump(lambda: look() == ((498, 1080), "red"), 5), look()
    assert app.order == [lab]
    print("6) si UxPlay se cierra solo, vuelve a arrancar, y el iPhone a su casilla OK")
    bg(phone.bye)
    phone = None

    # 7)
    JS = r"""
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch({args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']});
  const c = await b.newContext({ignoreHTTPSErrors: true, viewport: {width: 390, height: 780}, userAgent:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1'});
  const p = await c.newPage();
  await p.addInitScript(() => { delete MediaDevices.prototype.getDisplayMedia; });
  await p.goto(process.argv[1]);
  await p.click('#mscrwrap button');
  await p.waitForTimeout(2500);
  const vis = s => p.evaluate(x => !!document.querySelector(x).offsetParent, s);
  const out = {air: await vis('#mair'), name: await p.textContent('#mairn'), lar: await vis('#mlar')};
  await p.screenshot({path: process.argv[2]});
  await p.click('#mlarix'); await p.waitForTimeout(6500);
  out.air2 = await vis('#mair'); out.lar2 = await vis('#mlar'); out.url = await p.inputValue('#murl');
  console.log('RESULT ' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('ERROR ' + e); process.exit(1); });
"""
    if shutil.which("node") and not subprocess.run(["node", "-e", "require('playwright')"], cwd=HERE,
                                                   capture_output=True).returncode:
        app._airplay_set(False)
        hub = app.phonecam
        url = "https://127.0.0.1:{0}/cam?t={1}&sid={2}".format(hub.port, hub.token, hub.new_session("iPhone"))
        r = bg(lambda: subprocess.run(["node", "-e", JS, url, os.environ.get("SHOT", os.path.join(HOME, "s.png"))],
                                      cwd=HERE, capture_output=True, text=True, timeout=80), secs=85)
        m = re.search(r"^RESULT (.*)$", r.stdout, re.M)
        assert m, r.stdout + r.stderr
        o = json.loads(m.group(1))
        assert o["air"] and o["name"] == air.name and not o["lar"] and air.on, o
        assert o["lar2"] and not o["air2"] and o["url"].startswith("rtmp://"), o
        print("7) en la página del iPhone: cómo duplicar hacia «{0}» (y lo enciende); y si no, Larix OK".format(
            o["name"]))

    # 8)
    app.save_config()
    assert json.load(open(camui.CONFIG, encoding="utf-8"))["airplay"]["on"] is True
    app._airplay_dialog()
    assert pump(lambda: uxplays(), 10)
    app._air_dlg_info["act"].invoke()
    assert pump(lambda: not uxplays(), 6) and not air.on
    assert json.load(open(camui.CONFIG, encoding="utf-8"))["airplay"]["on"] is False
    assert not SAID, SAID
    print("8) se recuerda encendido; «Apagar» no deja ningún UxPlay en marcha OK")
except BaseException:
    try:
        print(open(camui.LOGFILE, encoding="utf-8").read()[-5000:])
    except OSError:
        pass
    raise
finally:
    try:
        if phone:
            phone.alive = False
        app.airplay.stop()
        app._stop_preview()
        pump(lambda: not app.busy, 10)
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    if not os.environ.get("KEEP"):
        shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_linux_airplay")
