"""Las pantallas de Android y de iPhone/iPad (pack 63), en la aplicación de verdad (CamApp con su ventana
Tk, ffmpeg de verdad; hace falta un display: xvfb-run -a python3 tests/ui_screen_android_ios.py).

Los navegadores de los móviles no dejan compartir la pantalla; hace falta una app que la emita:

1) Android, con ScreenStream en modo MJPEG: basta la dirección que enseña la app
   (http://IP:8080): cam-ui encuentra dónde está la imagen (/mjpeg) y la lee aunque llegue
   «chunked» (como la manda ScreenStream) -- antes no salía ni un fotograma legible;
2) una cámara de red con sonido (ScreenStream en modo RTSP, una cámara IP...): cam-ui ve que lo
   trae y, por la misma conexión, se queda también con él;
3) iPhone/iPad, con Larix Screencaster (o OBS): «Recibir una emisión» en «Añadir cámara de red»
   prepara la dirección que hay que poner en la app (con la IP de este PC) y cam-ui la espera;
   al emitir, se ve en el mosaico, con su sonido;
4) grabando: el sonido de cada una, en su propia pista, con su nombre (sin mezclarse);
5) cuando el emisor para, «Sin señal»; y al volver a emitir, vuelve sola."""
import io
import os
import sys
import json
import time
import shutil
import socket
import threading
import subprocess
import http.server
import socketserver

import numpy as np
import tkinter as tk
from tkinter import ttk
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_screen_android_ios_home")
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
SR = 48000
FFPROBE = shutil.which("ffprobe")
FFMPEG = camui.FFMPEG if os.path.isabs(camui.FFMPEG) else shutil.which(camui.FFMPEG)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


stop = threading.Event()
procs = []


# ---- ScreenStream (modo MJPEG), como lo sirve su app: «/» es su página; «/mjpeg», la imagen, en
# HTTP/1.1 «chunked», con «--screenstream-jpeg» entre fotogramas (ver su JpegResponse.kt)
class _SS(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _chunk(self, b):
        for i in range(0, len(b), 4000):                  # trozos pequeños: cortan los JPEG
            part = b[i:i + 4000]
            self.wfile.write(b"%x\r\n" % len(part) + part + b"\r\n")

    def do_GET(self):
        if self.path == "/":
            body = b"<html><body>ScreenStream</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=UTF-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/mjpeg":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=screenstream-jpeg")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            self._chunk(b"--screenstream-jpeg\r\n")
            k = 0
            while not stop.is_set():
                k += 1
                a = np.full((640, 360, 3), 40, np.uint8)
                a[100:300, 60:300] = (k * 9) % 200 + 40
                b = io.BytesIO()
                Image.fromarray(a).save(b, format="JPEG", quality=80)
                jpg = b.getvalue()
                self._chunk(b"Content-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg) +
                            jpg + b"\r\n--screenstream-jpeg\r\n")
                self.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass


# ---- una cámara de red con sonido (lo mismo que ScreenStream en modo RTSP o una cámara IP): aquí,
# MPEG-TS por HTTP, hecho al momento por ffmpeg (imagen + un tono de 1100 Hz)
class _TS(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path != "/live.ts":
            self.send_response(404)
            self.end_headers()
            return
        p = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-re",
                              "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15",
                              "-f", "lavfi", "-i", "sine=f=1100:sample_rate=48000",
                              "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                              "-g", "15", "-c:a", "aac", "-f", "mpegts", "pipe:1"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        procs.append(p)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        try:
            while not stop.is_set():
                b = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
                if not b:
                    break
                self.wfile.write(b)
        except OSError:
            pass
        finally:
            p.kill()


class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


SS_PORT, TS_PORT, RTMP_PORT, APORT = free_port(), free_port(), free_port(), free_port()
for H, P in ((_SS, SS_PORT), (_TS, TS_PORT)):
    srv = _Srv(("127.0.0.1", P), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
camui.RTMP_LISTEN_PORT = RTMP_PORT


def mic_server():
    """El micro del PC: un tono de 440 Hz, y nada más."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", APORT))
    srv.listen(4)
    srv.settimeout(0.5)

    def feed(conn):
        t_next, pos = time.time(), 0
        try:
            while not stop.is_set():
                x = 0.2 * np.sin(2 * np.pi * 440 * (pos + np.arange(480)) / SR)
                pos += 480
                conn.sendall(np.repeat((x * 32000).astype("<i2"), 2).tobytes())
                t_next += 0.01
                time.sleep(max(0.0, t_next - time.time()))
        except OSError:
            pass
        finally:
            conn.close()
    while not stop.is_set():
        try:
            c, _a = srv.accept()
        except socket.timeout:
            continue
        threading.Thread(target=feed, args=(c,), daemon=True).start()
    srv.close()


_real_input = camui._dshow_input


def fake_input(kind, spec, opt=None, **kw):
    if kind == "audio":
        return ["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "tcp://127.0.0.1:{0}".format(APORT)]
    return _real_input(kind, spec, opt, **kw)


camui._dshow_input = fake_input
camui.list_devices = lambda: ([], camui.label_devices([{"name": "Micro de prueba", "alt": None}]))
threading.Thread(target=mic_server, daemon=True).start()
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "container": "mkv", "dir": os.path.join(HOME, "grab"),
               "phonecam": {"port": free_port()},
               "audio": {"L": {"dev": "Micro de prueba", "chan": "mix", "gain": 0, "delay": 0},
                         "R": {"dev": camui.NO_AUDIO, "chan": "mix", "gain": 0, "delay": 0}}}, f)

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def walk(w):
    yield w
    for c in w.winfo_children():
        for x in walk(c):
            yield x


def button(top, startswith):
    for w in walk(top):
        if isinstance(w, ttk.Button) and str(w.cget("text")).startswith(startswith):
            return w
    raise AssertionError("sin botón «{0}»".format(startswith))


def add_net(name, url=None, push=False):
    app._net_cam_dialog()
    d = app._net_dlg
    d["name"].set(name)
    if push:
        button(d["top"], "📡").invoke()
    else:
        d["url"].set(url)
    root.update()
    info = d["push_info"].cget("text")
    spec = d["url"].get()
    button(d["top"], "Añadir").invoke()
    root.update()
    lab = [l for l, c in app.net_cams.items() if c["spec"] == spec][0]
    return lab, info


def use(lab):
    assert pump(lambda: lab in app.cams and lab in app.vdev and not app.busy, 20), sorted(app.cams)
    app.cams[lab].use = True
    if lab not in app.order:
        app.order.append(lab)
    app._fill_tree()
    app._on_change()


def src_of(lab):
    return app.hub.sources.get(camui.CamHub.source_key({"spec": app.vdev[lab]["spec"]}))


PUSH_ON = threading.Event()


def pusher_loop():
    """El emisor (Larix Screencaster, OBS...): si no le dejan conectar o se corta, reintenta solo,
    como hacen ellos."""
    while not stop.is_set():
        if not PUSH_ON.is_set():
            time.sleep(0.1)
            continue
        p = pusher()
        while p.poll() is None and PUSH_ON.is_set() and not stop.is_set():
            time.sleep(0.1)
        if p.poll() is None:
            p.kill()
        time.sleep(1.0)


def pusher():
    p = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-re",
                          "-f", "lavfi", "-i", "testsrc2=size=480x854:rate=20",
                          "-f", "lavfi", "-i", "sine=f=700:sample_rate=48000",
                          "-t", "120", "-c:v", "libx264", "-preset", "ultrafast", "-tune",
                          "zerolatency", "-g", "20", "-c:a", "aac", "-f", "flv",
                          "rtmp://127.0.0.1:{0}/live/iphone".format(RTMP_PORT)],
                         stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(p)
    return p


def tone_level(x, hz, sr=16000, win=1600):
    """Lo fuerte que suena «hz» en cada trozo de 0,1 s (con ventana de Hann: sin que un tono se
    cuele en la medida de otro cercano)."""
    n = len(x) // win * win
    t = np.arange(n) / float(sr)
    hann = np.hanning(win)
    b = (x[:n] * np.exp(-2j * np.pi * hz * t)).reshape(-1, win) * hann
    return np.abs(b.sum(axis=1)) * 2 / hann.sum()


try:
    assert pump(lambda: not app.busy, 15)
    assert app.v_hub.get() is True and app.v_xaudio.get() is True

    # 1) Android (ScreenStream, MJPEG): solo su dirección
    lab_a, _i = add_net("Android", "http://127.0.0.1:{0}".format(SS_PORT))
    assert lab_a == "🌐 Android", lab_a
    use(lab_a)
    assert pump(lambda: src_of(lab_a) is not None and src_of(lab_a)._path == "/mjpeg" and
                app.previewing and not app.busy, 60), app.status.cget("text")
    s_a = src_of(lab_a)
    assert pump(lambda: s_a.size == (360, 640) and s_a.frames > 20, 20), "no llegan sus fotogramas"
    print("1) Android con ScreenStream: con solo «http://IP:puerto», cam-ui encuentra la imagen "
          "(/mjpeg) y la lee aunque llegue «chunked»: en el mosaico, a su tamaño (360x640) OK")

    # 2) una cámara de red con sonido
    lab_t, _i = add_net("Cámara IP", "http://127.0.0.1:{0}/live.ts".format(TS_PORT))
    use(lab_t)
    assert pump(lambda: src_of(lab_t) is not None and src_of(lab_t).afeed is not None and
                time.time() - src_of(lab_t).afeed.last < 1.0, 60), app.status.cget("text")
    assert src_of(lab_t).has_audio and src_of(lab_t).reader == "ffmpeg"
    print("2) una cámara de red con sonido (como ScreenStream en RTSP): cam-ui ve que lo trae y se "
          "queda también con él, por la misma conexión OK")

    # 3) iPhone/iPad: «Recibir una emisión»
    lab_i, info = add_net("iPhone", push=True)
    spec = app.net_cams[lab_i]["spec"]
    assert camui._is_listen_spec(spec) and lab_i == "📡 iPhone", (lab_i, spec)
    ip = (camui._local_ips() or ["?"])[0]
    want = "rtmp://{0}:{1}/live/iphone".format(ip, RTMP_PORT)
    assert want in info and "Larix Screencaster" in info, info
    use(lab_i)
    assert pump(lambda: app.previewing and not app.busy and lab_i in app._run_labels, 60)
    threading.Thread(target=pusher_loop, daemon=True).start()
    PUSH_ON.set()
    s_i = src_of(lab_i)
    assert pump(lambda: s_i.afeed is not None and time.time() - s_i.afeed.last < 1.0 and
                s_i.size == (480, 854) and s_i.state == "live", 40), (s_i.reader, s_i.size, s_i.err)
    print("3) iPhone/iPad: «Recibir una emisión» da la dirección para la app ({0}); al emitir, se ve "
          "(480x854) y llega su sonido OK".format(want))

    # 4) grabando: cada sonido en su pista
    pump(lambda: False, 5)
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy and app.eng.frame_count > 5, 30)
    pump(lambda: False, 5)
    app.toggle_rec()
    final = app.rec_final
    assert pump(lambda: not app.recording and not app.busy and os.path.isfile(final) and
                app.previewing, 60), app.status.cget("text")
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", final],
                       capture_output=True, text=True)
    st = [s for s in json.loads(r.stdout)["streams"] if s["codec_type"] == "audio"]
    names = [(s.get("tags") or {}).get("title") for s in st]
    assert names == ["Sonido principal", lab_t, lab_i], names
    lv = {}
    for k, hz in ((0, 440), (1, 1100), (2, 700)):
        _t0, x = camui.sync_read_audio(final, app.eng.ffmpeg, stream=k)
        lv[k] = [float(np.median(tone_level(x, h)[10:-5])) for h in (440, 1100, 700)]
    print("   440 / 1100 / 700 Hz en cada pista: " + "; ".join(
        "{0}: {1}".format(names[k], " / ".join("{0:.3f}".format(v) for v in lv[k])) for k in lv))
    assert lv[0][0] > 0.05 and lv[0][1] < 0.01 and lv[0][2] < 0.01
    assert lv[1][1] > 0.05 and lv[1][0] < 0.01 and lv[1][2] < 0.01
    assert lv[2][2] > 0.05 and lv[2][0] < 0.01 and lv[2][1] < 0.01
    print("4) grabando: el sonido principal, el de la cámara de red y el del iPhone, cada uno en su "
          "pista con su nombre, sin mezclarse OK")

    # 5) el emisor para y vuelve
    PUSH_ON.clear()
    assert pump(lambda: s_i.state == "down", 30), "no se dio por caída"
    PUSH_ON.set()
    assert pump(lambda: s_i.state == "live" and s_i.afeed is not None and
                time.time() - s_i.afeed.last < 1.0, 40), "no volvió"
    print("5) cuando el emisor para, «Sin señal»; y al volver a emitir, vuelve sola (con su sonido) OK")
finally:
    stop.set()
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass
    try:
        app.eng.release_devices()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_screen_android_ios")
