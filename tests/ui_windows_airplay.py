# ui_windows_airplay.py
"""«Duplicar pantalla» del iPhone y el iPad (AirPlay) en Windows (pack 77), en la aplicación de verdad:
    python tests/ui_windows_airplay.py            (UXPLAY_ZIP: el zip de windows/uxplay/construir.sh; si no, site/)
El iPhone es de mentira (_iphone_falso.py) pero UxPlay es el de verdad. En Linux también se puede ejecutar
(CAMUI_DEV_OS=windows, con UxPlay instalado: UXPLAY): entonces el «uxplay.exe» del zip es un guion que llama a ese.

1) sin UxPlay: el menú lo ofrece y lo descarga; si lo descargado no es lo que tiene que ser, no pone nada;
2) se anuncia en la red como «cam-ui (…)», con la dirección de este PC;
3) lo que se duplica aparece solo en el mosaico; con la pantalla quieta sigue vivo; al girar, gira;
4) grabando: su imagen y su sonido (AAC-ELD, como un iPhone de verdad) quedan en el archivo;
5) si deja de duplicar y vuelve, sigue en su casilla;
6) si UxPlay se cierra solo, vuelve a arrancar; si cambia la red, se anuncia otra vez;
7) si cam-ui trae otro UxPlay, se pone al día solo; y si no puede, sigue con el que había;
8) se queda encendido para la próxima vez; al apagarlo se cierra él, limpio, y no queda nada en marcha;
9) (solo en Windows) «No me sale en el iPad» deja la regla puesta en el cortafuegos."""
import io
import os
import re
import sys
import json
import time
import shutil
import logging
import socket
import struct
import hashlib
import zipfile
import threading
import subprocess
import http.server
import faulthandler

import numpy as np
from PIL import Image
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
faulthandler.dump_traceback_later(560, exit=True)       # si se queda parada, que diga dónde
import camui  # noqa: E402
from _iphone_falso import IPhone  # noqa: E402

WIN = os.name == "nt"
assert camui.DEV_OS == "windows", "CAMUI_DEV_OS=windows"
BASE = os.path.join(HERE, "_ui_windows_airplay_home")
shutil.rmtree(BASE, ignore_errors=True)
HOME = os.path.join(BASE, "José Ñandú")                 # (la carpeta del usuario puede llamarse así)
os.makedirs(HOME)
if WIN:
    ZIP = os.environ.get("UXPLAY_ZIP") or os.path.join(os.path.dirname(HERE), "site", "uxplay-windows.zip")
else:
    REAL = os.environ.get("UXPLAY") or shutil.which("uxplay")
    if not REAL:
        print("(sin UxPlay: no se prueba nada) TODO OK ui_windows_airplay")
        sys.exit(0)
    ZIP = os.path.join(BASE, "z.zip")
    with zipfile.ZipFile(ZIP, "w") as z:
        z.writestr("uxplay/uxplay.exe", '#!/bin/sh\nunset $(env | grep -o "^GST_[A-Z0-9_]*")\n[ "$1" = -h ] && exec {0} -h\n{0} "$@" </dev/null &\nP=$!\ntrap '
                                        '"kill -9 $P" TERM\ncat > /dev/null\nkill $P\nwait $P\n'.format(REAL))
    real_dl = camui.uxplay_download

    def dl(*a, **k):
        real_dl(*a, **k)
        os.chmod(camui.uxplay_exe(), 0o755)
    camui.uxplay_download = dl
with open(ZIP, "rb") as f_:
    DATA = f_.read()
SERVE = {"data": b"x" * 1000}


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        d = SERVE["data"]
        self.send_response(200 if d else 404)
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def log_message(self, *a):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=web.serve_forever, daemon=True).start()
camui.UXPLAY_URL = "http://127.0.0.1:{0}/uxplay-windows.zip".format(web.server_port)
camui.UXPLAY_SHA, camui.UXPLAY_SIZE = hashlib.sha256(DATA).hexdigest(), len(DATA)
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
camui.list_devices = lambda: ([], [])
camui.AIRPLAY_PORT = 35200
camui.AirPlayReceiver.NET_S = 0.5
with open(camui.CONFIG, "w", encoding="utf-8") as f_:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 18755}, "dir": HOME}, f_)
SAID = []
for fn in ("showerror", "showwarning", "showinfo"):
    setattr(camui.messagebox, fn, lambda t, m, *a, **k: SAID.append((t, m)))
camui.messagebox.askyesno = lambda *a, **k: True

camui.log.setLevel(20)
camui.log.addHandler(logging.FileHandler(os.path.join(HOME, "todo.log"), encoding="utf-8"))
root = tk.Tk()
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


def bg(f, *a, secs=40, **k):
    """f en un hilo, con cam-ui atendiendo."""
    res = {}

    def run():
        try:
            res["r"] = f(*a, **k)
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
    if WIN:
        o = subprocess.run(["tasklist", "/fi", "imagename eq uxplay.exe", "/fo", "csv", "/nh"], capture_output=True,
                           text=True).stdout
        return [int(x) for x in re.findall(r'"uxplay\.exe","(\d+)"', o)]
    p = app.airplay._proc
    return [p.pid] if p is not None and p.poll() is None else []


def names():
    """Lo que contesta la red al preguntar por AirPlay, como hace un iPad: ({nombre}, {direcciones})."""
    q = struct.pack(">6H", 0, 0, 1, 0, 0, 0) + b"\x08_airplay\x04_tcp\x05local\0" + struct.pack(">2H", 12, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    s.bind(("", 5353))
    ip = camui._local_ips()[0]
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton("224.0.0.251") + socket.inet_aton(ip))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
    s.settimeout(0.3)
    got, addrs, t0, asked = set(), set(), time.time(), 0
    while time.time() - t0 < 6:
        if time.time() - t0 >= asked:
            s.sendto(q, ("224.0.0.251", 5353))
            asked += 1.5
        try:
            d = s.recvfrom(9000)[0]
        except (socket.timeout, OSError):
            continue
        if d[2] & 0x80:
            got |= {x.decode() for x in re.findall(rb"(cam-ui \([^)]*\))", d)}
            if b"cam-ui (" in d:
                addrs |= {socket.inet_ntoa(d[m.end():m.end() + 4])
                          for m in re.finditer(rb"\0\x01[\0\x80]\x01.{4}\0\x04", d, re.S)}
    s.close()
    return got, addrs


def iphone():
    p = IPhone(camui.AIRPLAY_PORT + 1, name="iPad de Prueba")
    p.video()
    return p


phone = None
try:
    assert pump(lambda: app.phonecam.active and not app.busy, 40)
    air = app.airplay
    # 1)
    assert not air.on and not camui.airplay_available()
    m = tk.Menu(root, tearoff=0)
    app._menu_cams(m)
    add = m.nametowidget(m.entrycget(0, "menu"))
    labels = [add.entrycget(k, "label") for k in range(add.index("end") + 1) if add.type(k) == "command"]
    assert "Pantalla de un iPhone/iPad («Duplicar pantalla»)…" in labels, labels
    app._airplay_dialog()
    d = app._air_dlg_info
    assert d["act"].cget("text") == "Descargar" and "MB" in d["body"].cget("text"), d["body"].cget("text")
    for bad in (b"x" * len(DATA), b"y" * (len(DATA) + 5), b""):
        SERVE["data"] = bad
        d["act"].invoke()
        assert pump(lambda: "No se pudo" in d["prog"].cget("text") and not d["waiting"], 20), d["prog"].cget("text")
        assert not camui.airplay_available() and not air.on
        assert [x for x in os.listdir(HOME) if x.startswith("uxplay")] == [], os.listdir(HOME)
        d["prog"].config(text="")
    SERVE["data"] = DATA
    assert d["act"].cget("text") == "Reintentar"
    d["act"].invoke()
    assert pump(lambda: d["act"].cget("text") == "Apagar", 60), d["prog"].cget("text")
    assert "«{0}»".format(air.name) in d["body"].cget("text") and air.on and camui.uxplay_current()
    assert pump(uxplays, 60), air.error
    assert pump(lambda: "Esperando al iPhone" in d["prog"].cget("text"), 5), d["prog"].cget("text")
    pump(lambda: False, 5)
    assert not air.error, air.error
    if os.environ.get("SHOTS"):
        from PIL import ImageGrab
        t = d["top"]
        t.lift()
        pump(lambda: False, 0.5)
        ImageGrab.grab((t.winfo_rootx(), t.winfo_rooty(), t.winfo_rootx() + t.winfo_width(),
                        t.winfo_rooty() + t.winfo_height())).save(os.path.join(os.environ["SHOTS"], "ventana.png"))
    print("1) el menú lo ofrece y lo descarga ({0:.1f} MB); si no es lo que tiene que ser, no pone nada OK".format(
        len(DATA) / 1e6))

    # 2)
    if WIN:
        got, addrs = bg(names)
        assert air.name in got and camui._local_ips()[0] in addrs, (got, addrs, camui._local_ips())
        print("2) se anuncia en la red como «{0}», en {1} OK".format(air.name, camui._local_ips()[0]))

    # 3)
    phone = bg(iphone)
    bg(phone.show, 1620, 1216, "red", 10)
    assert pump(lambda: len(app.order) == 1, 10), app.order
    lab = app.order[0]
    assert lab in ("📱 Pantalla de iPad de Prueba", "📱 Pantalla de iPhone"), lab       # (el 1.62 no dice quién)
    assert pump(lambda: look() == ((1620, 1216), "red"), 5), look()
    assert pump(lambda: app.previewing and not app.busy, 60)
    assert pump(lambda: "✔" in d["prog"].cget("text"), 5)
    sid = air._sid
    pump(lambda: False, 11)                               # quieta: más de lo que tarda en darse por caída
    assert air._sid == sid and time.time() - app.phonecam.latest(sid)[2] < 2.5
    src = [x for x in app.hub.sources.values() if sid in str(x.spec)][0]
    if src.size != (1620, 1216):
        with open(os.path.join(HERE, "..", "_mal.jpg"), "wb") as f_:
            f_.write(app.phonecam.latest(sid)[0])
    assert src.size == (1620, 1216), (type(src).__name__, src.size, src.state, src.err)
    bg(phone.show, 1216, 1620, "blue", 10)
    assert pump(lambda: look() == ((1216, 1620), "blue"), 5), look()
    assert app.order == [lab]
    pid = uxplays()
    ips = camui._local_ips
    camui._local_ips = lambda: ["10.9.8.7"]               # cambia la red mientras se duplica: ni tocarlo
    pump(lambda: False, 2)
    camui._local_ips = ips
    assert uxplays() == pid and air.live
    print("3) «{0}» sale sola en el mosaico; quieta sigue viva; al girar llega girada OK".format(lab))

    # 4) y 5)
    threading.Thread(target=phone.sound, args=(40,), kwargs={"eld": True}, daemon=True).start()
    assert pump(lambda: app.phonecam.audio_active(sid), 10)
    pump(lambda: False, 5)
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy, 60)
    pump(lambda: False, 6)
    old, phone = phone, None
    bg(old.bye)
    pump(lambda: False, 5)
    assert not air.live
    phone = bg(iphone)
    bg(phone.show, 1216, 1620, "green", 10)
    assert pump(lambda: look()[1] == "green", 8), look()
    assert air._sid == sid and app.recording and app.order == [lab], (air._sid, sid, app.order)
    pump(lambda: False, 6)
    final = app.rec_final
    app.toggle_rec()
    assert pump(lambda: not app.recording and not app.busy, 60)
    assert pump(lambda: os.path.exists(final), 30), os.listdir(HOME)

    def ff(*a):
        return subprocess.run([camui.FFMPEG] + list(a), capture_output=True)

    def color(at):
        raw = ff("-v", "error", "-ss", str(at), "-i", final, "-frames:v", "1", "-vf", "scale=64:36", "-f", "rawvideo",
                 "-pix_fmt", "rgb24", "-").stdout
        a = np.frombuffer(raw, np.uint8).reshape(36, 64, 3)[12:30, 28:36].reshape(-1, 3).mean(0)
        return ("red", "green", "blue")[int(a.argmax())]
    inf = ff("-i", final).stderr.decode("utf-8", "replace")
    dur = float(re.search(r"Duration: \d+:(\d+):([\d.]+)", inf).group(2))
    assert color(2) == "blue" and color(dur - 2) == "green", (color(2), color(dur - 2), dur)
    n_a = len(re.findall(r"Stream #0:\d+.*Audio", inf))
    a = np.frombuffer(ff("-v", "error", "-ss", "1", "-t", "3", "-i", final, "-map", "0:a:{0}".format(n_a - 1), "-ac",
                         "1", "-ar", "48000", "-f", "s16le", "-").stdout, "<i2").astype(float)
    hz = abs(np.fft.rfft(a[:48000])).argmax()
    assert abs(a).max() > 5000 and 1095 <= hz <= 1110, (n_a, len(a), hz)
    print("4) grabado: su imagen y su sonido ({0} Hz, el que manda) OK".format(hz))
    print("5) deja de duplicar y vuelve, grabando: sigue en su casilla OK")

    # 6)
    bg(phone.bye)
    phone = None
    assert pump(lambda: not air.live, 5)
    pid = uxplays()
    if WIN:
        subprocess.run(["taskkill", "/f", "/pid", str(pid[0])], capture_output=True)
    else:
        subprocess.run(["pkill", "-9", "-P", str(pid[0])])
        os.kill(pid[0], 9)
    assert pump(lambda: uxplays() and uxplays() != pid, 20)
    pump(lambda: False, 3)
    pid = uxplays()
    camui._local_ips = lambda: ["10.9.8.7"]
    assert pump(lambda: uxplays() and uxplays() != pid, 15), "no se anuncia otra vez"
    pump(lambda: False, 3)
    phone = bg(iphone)
    bg(phone.show, 1620, 1216, "red", 10)
    assert pump(lambda: look() == ((1620, 1216), "red"), 5), look()
    assert app.order == [lab]
    bg(phone.bye)
    phone = None
    camui._local_ips = ips
    print("6) si UxPlay se cierra, o cambia la red, vuelve a arrancar, y el iPad a su casilla OK")

    # 7)
    app._airplay_set(False)
    assert pump(lambda: not uxplays(), 6)
    mark = os.path.join(camui.uxplay_dir(), "huella.txt")
    with open(mark, "w") as f_:
        f_.write("0" * 64)
    SERVE["data"] = b""                                   # la web no contesta bien: sigue el de antes
    app._airplay_set(True)
    assert pump(uxplays, 60) and not camui.uxplay_current() and not air.error, air.error
    app._airplay_set(False)
    assert pump(lambda: not uxplays(), 6)
    SERVE["data"] = DATA
    app._airplay_set(True)
    assert pump(lambda: camui.uxplay_current() and uxplays(), 60), air.error
    pump(lambda: False, 3)
    print("7) si cam-ui trae otro UxPlay, se pone al día solo; y si no puede, sigue con el que había OK")

    # 8) y 9)
    app.save_config()
    assert json.load(open(camui.CONFIG, encoding="utf-8"))["airplay"]["on"] is True
    app._airplay_dialog()
    d = app._air_dlg_info
    if WIN:
        d["fw"].invoke()
        assert pump(lambda: SAID, 60) and "Hecho" in SAID[-1][1], SAID
        SAID.clear()
        o = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-NetFirewallRule -DisplayName 'cam-ui (Duplicar pantalla)' | ForEach-Object { "
                            "\"$($_.Action) $($_.Direction) $($_.Enabled) \" + ($_ | Get-NetFirewallAddressFilter)."
                            "RemoteAddress }"], capture_output=True, text=True).stdout
        assert re.search(r"Allow Inbound True LocalSubnet", o), o
        print("9) «No me sale en el iPad» deja la regla puesta en el cortafuegos, solo para la red de casa OK")
    assert pump(uxplays, 30)
    pump(lambda: False, 3)
    p = air._proc
    d["act"].invoke()
    assert pump(lambda: not uxplays(), 6) and not air.on
    assert p.returncode == 0 or not WIN, p.returncode       # se ha cerrado él (despidiéndose), no de un golpe
    assert json.load(open(camui.CONFIG, encoding="utf-8"))["airplay"]["on"] is False
    assert not SAID, SAID
    print("8) se recuerda encendido; al apagar se cierra limpio y no queda nada en marcha OK")
except BaseException:
    try:
        print(open(os.path.join(HOME, "todo.log"), encoding="utf-8").read()[-int(os.environ.get("LOGN", 6000)):])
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
        shutil.rmtree(BASE, ignore_errors=True)
print("TODO OK ui_windows_airplay")
sys.stdout.flush()
os._exit(0)                                 # (el icono de la bandeja sigue ahí: aquí da igual)
