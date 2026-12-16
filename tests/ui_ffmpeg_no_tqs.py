"""Un ffmpeg de los nuevos, que ya no admite «-thread_queue_size» delante de una entrada (pack 62). En
la aplicación de verdad (CamApp con su ventana Tk; hace falta un display:
xvfb-run -a python3 tests/ui_ffmpeg_no_tqs.py).

Fallo real (pack 61, captura de un usuario): «Error al iniciar la vista previa: Option
thread_queue_size (set the maximum number of queued packets per stream on the muxer) cannot be
applied to input url tcp://127.0.0.1:49844 -- you are trying to apply an input option to an output
file or vice versa... Invalid argument», una y otra vez. Su ffmpeg (más nuevo) tiene esa opción
solo para las salidas; cam-ui la ponía delante de cada entrada (las cámaras que llegan del
concentrador, el micro, las pistas de los móviles).

Aquí, un «ffmpeg» que hace eso mismo (rechaza «-thread_queue_size» antes de un «-i», con el mismo
mensaje, y si no, es el ffmpeg de verdad):

1) cam-ui lo nota y no la pone (con el ffmpeg de siempre, sí la sigue poniendo);
2) la vista previa arranca (una cámara del móvil, por el concentrador, y el micro);
3) y graba, con el sonido principal y el del móvil en su pista."""
import io
import os
import sys
import ssl
import json
import time
import shutil
import socket
import threading
import subprocess
import http.client

import numpy as np
import tkinter as tk
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_ffmpeg_no_tqs_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
REAL = camui.FFMPEG if os.path.isabs(camui.FFMPEG) else shutil.which(camui.FFMPEG)
FAKE = os.path.join(HOME, "ffmpeg")
with open(FAKE, "w") as f:
    f.write('''#!{py}
import os, sys
a = sys.argv[1:]
last_i = max([k for k, x in enumerate(a) if x == "-i"] or [-1])
for k, x in enumerate(a):
    if x == "-thread_queue_size" and k < last_i:
        nxt = a.index("-i", k)
        sys.stderr.write("Option thread_queue_size (set the maximum number of queued packets per "
                         "stream on the muxer) cannot be applied to input url %s -- you are trying "
                         "to apply an input option to an output file or vice versa. Move this "
                         "option before the file it belongs to.\\n" % a[nxt + 1])
        sys.stderr.write("Error parsing options for input file %s.\\n" % a[nxt + 1])
        sys.stderr.write("Error opening input files: Invalid argument\\n")
        sys.exit(234)
os.execv({real!r}, [{real!r}] + a)
'''.format(py=sys.executable, real=REAL))
os.chmod(FAKE, 0o755)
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


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "container": "mkv", "dir": os.path.join(HOME, "grab"),
               "phonecam": {"port": free_port()},
               "audio": {"L": {"dev": "Micro de prueba", "chan": "mix", "gain": 0, "delay": 0},
                         "R": {"dev": camui.NO_AUDIO, "chan": "mix", "gain": 0, "delay": 0}}}, f)
stop = threading.Event()
APORT = free_port()


def mic_server():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", APORT))
    srv.listen(4)
    srv.settimeout(0.5)

    def feed(conn):
        t_next = time.time()
        try:
            while not stop.is_set():
                x = (0.1 * np.sin(2 * np.pi * 440 * (t_next + np.arange(480) / SR)) * 32000)
                conn.sendall(np.repeat(x.astype("<i2"), 2).tobytes())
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

# 1) lo nota
assert camui.input_queue_opts(REAL) == ["-thread_queue_size", "1024"]
assert camui.input_queue_opts(FAKE) == []
print("1) con un ffmpeg que no la admite en las entradas, cam-ui no pone «-thread_queue_size»; con "
      "el de siempre, sí OK")

camui.FFMPEG = FAKE
root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
DIALOGS = []
camui.messagebox.showerror = lambda *a, **k: DIALOGS.append(a)
camui.messagebox.askretrycancel = lambda *a, **k: (DIALOGS.append(a), False)[1]   # «Cancelar»
camui.messagebox.askyesno = lambda *a, **k: (DIALOGS.append(a), False)[1]


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def jpeg(k):
    a = np.full((180, 320, 3), 60 + (k * 7) % 150, np.uint8)
    b = io.BytesIO()
    Image.fromarray(a).save(b, format="JPEG", quality=80)
    return b.getvalue()


def phone(sid):
    ctx = ssl._create_unverified_context()
    k, frame, c = 0, 0, None
    t0 = time.time()
    while not stop.is_set():
        k += 1
        app.phonecam.feed(sid, jpeg(k), seq=k)
        if k % 3 == 0:                            # 0,15 s de sonido cada 3 fotogramas (20 fps)
            n = int(0.15 * SR)
            x = (0.3 * np.sin(2 * np.pi * 700 * (frame + np.arange(n)) / SR) * 32767).astype("<i2")
            try:
                if c is None:
                    c = http.client.HTTPSConnection("127.0.0.1", app.phonecam.port, context=ctx,
                                                    timeout=5)
                c.request("POST", "/cam/audio/" + sid, body=x.tobytes(),
                          headers={"X-Camui-Rate": str(SR), "X-Camui-AFrame": str(frame)})
                c.getresponse().read()
            except Exception:
                c = None
            frame += n
        time.sleep(max(0.0, t0 + k / 20.0 - time.time()))


try:
    assert app.eng.ffmpeg == FAKE, app.eng.ffmpeg
    assert pump(lambda: app.phonecam.active and not app.busy, 15)
    sid = app.phonecam.new_session("Cam1")
    threading.Thread(target=phone, args=(sid,), daemon=True).start()
    ok = pump(lambda: "📱 Cam1" in app.order and app.previewing and not app.busy and
              app.eng.frame_count > 30, 60)
    assert ok and not DIALOGS, ("no arranca", [str(d)[:400] for d in DIALOGS])
    assert "-thread_queue_size" not in app.eng.cmd and app.v_hub.get() is True
    print("2) la vista previa arranca (cámara del móvil por el concentrador y el micro) OK")

    assert pump(lambda: app.phonecam.audio_active(sid), 10)
    pump(lambda: False, 4.5)
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy and app.eng.frame_count > 5, 30), \
        app.status.cget("text")
    pump(lambda: False, 4)
    app.toggle_rec()
    final = app.rec_final
    assert pump(lambda: not app.recording and not app.busy and os.path.isfile(final) and
                app.previewing, 60), app.status.cget("text")
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", final],
                       capture_output=True, text=True)
    st = json.loads(r.stdout)["streams"]
    kinds = [s["codec_type"] for s in st]
    assert kinds.count("video") == 1 and kinds.count("audio") == 2, kinds
    assert not DIALOGS, DIALOGS
    print("3) y graba: vídeo, el sonido principal y el del móvil en su pista OK")
finally:
    stop.set()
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
print("TODO OK ui_ffmpeg_no_tqs")
