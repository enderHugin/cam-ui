# unit_movil_a_la_vez.py
"""(pack 79) Un móvil que tarda en llegar, y las demás cámaras lo esperan solas, sin sincronizar.

Un móvil de mentira manda sus imágenes por HTTPS de verdad a PhoneCamHub, cada una con su hora pintada en
código de barras, con una wifi que tarda entre 60 y 260 ms (y a veces 400) y un reloj que no es el de aquí. Al
lado, una cámara que llega al momento. En cada tic se lee qué hora enseña cada casilla (la verdad es esa).

1) sin esperarlo (como hasta el pack 78): va tarde, y no siempre lo mismo;
2) esperándolo: a la vez, y D es lo justo; lo mismo si el móvil recarga la página (su reloj empieza de cero) o
   se duerme un rato;
3) una app de antes, que solo dice lo que tarda de media: también, aunque con el temblor de la wifi;
4) un móvil que no dice nada (o AirPlay): como hasta ahora;
5) al actualizar cam-ui, lo que ya estaba sincronizado se queda igual; lo que no, no se toca;
6) un móvil que manda la misma imagen más pequeña no recoloca el mosaico; más grande o girada, sí."""
import http.client
import io
import os
import random
import shutil
import socket
import ssl
import sys
import threading
import time
from collections import deque

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import camui  # noqa: E402

HOME = os.path.join(HERE, "_unit_movil_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
CTX = ssl._create_unverified_context()
EPOCH = time.time()
rnd = random.Random(7)


def picture(t, w=320, h=180):
    """La hora t (ms desde que empezó la prueba), en 20 franjas blancas o negras."""
    n = int((t - EPOCH) * 1000) & 0xfffff
    row = np.repeat([235 if n >> k & 1 else 16 for k in range(20)], w // 20).astype(np.uint8)
    return np.repeat(np.repeat(row[None, :], h, 0)[:, :, None], 3, 2)


def jpeg(t):
    b = io.BytesIO()
    Image.fromarray(picture(t)).save(b, "JPEG", quality=90)
    return b.getvalue()


def read(fr, w=320, h=180):
    y = np.frombuffer(fr[:w * h], np.uint8).reshape(h, w)[h // 2]
    return sum((int(y[k * 16 + 8]) > 125) << k for k in range(20)) / 1000.0


class Phone:
    """Hace 20 imágenes por segundo; las manda por 3 conexiones a la vez, como la app."""

    def __init__(self, hub, name, tells="hora", lo=0.06, hi=0.26):
        self.hub, self.tells, self.lo, self.hi = hub, tells, lo, hi
        self.sid = hub.new_session(name)
        self.origin = time.time() - 5000.0       # su reloj: cuenta desde que se encendió
        self.stop, self.seq, self.lk, self.asleep = threading.Event(), 0, threading.Lock(), 0.0
        for k in range(3):
            threading.Thread(target=self.run, args=(k,), daemon=True).start()

    def run(self, k):
        c = http.client.HTTPSConnection("127.0.0.1", self.hub.port, context=CTX, timeout=5)
        nxt = time.time() + k / 20.0
        while not self.stop.is_set():
            time.sleep(max(0.0, nxt - time.time()))
            nxt = max(nxt + 3 / 20.0, time.time())
            if time.time() < self.asleep:
                continue
            with self.lk:
                self.seq += 1
                seq, t = self.seq, time.time()
                body, org = jpeg(t), self.origin
            t1 = time.time()
            net = 0.4 if rnd.random() < 0.03 else rnd.uniform(self.lo, self.hi) if rnd.random() < 0.8 else 0.004
            time.sleep(net)                      # (la wifi: lo que tarda desde que lo suelta hasta que llega)
            h = {"X-Camui-Seq": str(seq)}
            if self.tells == "hora":
                h["X-Camui-Hora"] = "{0:.1f} {1:.1f}".format((t - org) * 1000, (t1 - org) * 1000)
            if self.tells:
                h["X-Camui-Stats"] = "enc={0};post={1}".format(int((t1 - t) * 1000) + 1, int(net * 1000) + 1)
            c.request("POST", "/cam/ingest/" + self.sid, body=body, headers=h)
            c.getresponse().read()


class Near(camui._HubSource):
    """Una cámara que llega al momento."""
    reader = "prueba"

    def _run(self):
        n = 0
        while not self.closed.wait(max(0.0, t0_near + n / 30.0 - time.time())):
            t = time.time()
            _w, _h, yuv = camui._jpeg_to_yuv(jpeg(t), 4096)
            self.put(t, 320, 180, yuv)
            n += 1


phones = camui.PhoneCamHub(deque(), deque())
_s = socket.socket()
_s.bind(("", 0))
PORT = _s.getsockname()[1]
_s.close()
phones.start(PORT)
hub = camui.CamHub("ffmpeg", phones)
t0_near = time.time()
near = Near(hub, "cerca", "cerca", "Cam1")
near.keep = 3.0
near.start()


def source(ph):
    s = camui._PhoneSource(hub, ("net", ph.sid), "x", "Móvil", ph.sid)
    s.keep = 3.0
    s.start()
    return s


def measure(src, secs, delay=None):
    """(D, cuánto va el móvil por detrás de la cámara (s), en cada tic)"""
    slots = [{"src": near, "delay": 0.0}, {"src": src, "delay": 0.0}]
    d = hub.plan_delay(slots) if delay is None else delay
    late, t_end, j, t0 = [], time.time() + secs, 0, time.time()
    while time.time() < t_end:
        j += 1
        time.sleep(max(0.0, t0 + j / 30.0 - time.time()))
        target = t0 + j / 30.0 - d
        a, b = near.pick(target), src.pick(target)
        if a and b:
            late.append(read(a[3]) - read(b[3]))
    return d, np.array(late)


def show(d, x):
    return "D={0:.0f} ms; el móvil, {1:+.0f} ms (de {2:+.0f} a {3:+.0f})".format(
        d * 1000, np.median(x) * 1000, np.percentile(x, 5) * 1000, np.percentile(x, 95) * 1000)


try:
    ph = Phone(phones, "Android")
    src = source(ph)
    hub.align_phones = False
    time.sleep(2.0)
    d, x = measure(src, 5)
    print("1) sin esperarlo: " + show(d, x))
    assert d == camui.HUB_DELAY_MIN and np.median(x) > 0.07 and np.percentile(x, 95) > 0.15

    hub.align_phones = True
    time.sleep(8.0)
    d, x = measure(src, 6)
    print("2) esperándolo: " + show(d, x))
    assert 0.2 <= d <= 0.45 and abs(np.median(x)) < 0.045 and np.percentile(np.abs(x), 90) < 0.09, show(d, x)
    ph.origin = time.time()                      # página recargada: su reloj, de cero
    time.sleep(1.5)
    _d, x = measure(src, 4, d)
    assert abs(np.median(x)) < 0.045, show(d, x)
    ph.asleep = time.time() + 3.0                # se duerme: y al despertar, su reloj no ha contado ese rato
    time.sleep(3.0)
    ph.origin += 3.0
    time.sleep(5.0)
    _d, x = measure(src, 4, d)
    assert abs(np.median(x)) < 0.045, show(d, x)
    print("2b) recarga la página, o se duerme tres segundos: sigue a la vez OK")
    ph.stop.set()

    old = Phone(phones, "Antiguo", "media")
    so = source(old)
    time.sleep(9.0)
    d, x = measure(so, 6)
    print("3) una app de antes: " + show(d, x))
    assert abs(np.median(x)) < 0.08 and d > 0.1, show(d, x)
    old.stop.set()

    mute = Phone(phones, "Mudo", None)
    sm = source(mute)
    time.sleep(3.0)
    assert sm.need() == 0.0 and not sm.clocked and not sm.transit
    d, x = measure(sm, 3)
    assert d == camui.HUB_DELAY_MIN and np.median(x) > 0.07
    mute.stop.set()
    print("4) uno que no dice nada: como hasta ahora OK")
finally:
    near.closed.set()


# 5) y 6), con la lógica de CamApp y fuentes puestas a mano
class Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class Cs:
    def __init__(self, delay=0, src=None):
        self.delay, self.src = Var(delay), src


class App(camui.CamApp):
    def __init__(self, hub_, cams, old=()):
        self.eng = camui.FFmpegEngine()
        self.eng.hub, self.eng.hub_on, self.eng.frame_count = hub_, True, 1
        self.hub, self.cams, self._run_labels, self._align_old = hub_, cams, list(cams), set(old)
        self.previewing, self.recording, self.editing, self.busy, self._sync = True, False, False, False, None
        self._slow_warned, self._hub_restart_t, self.saved, self.moved, self.again = set(), 0.0, 0, 0, 0

    def _set_status(self, txt):
        pass

    def save_config(self):
        self.saved += 1

    def _on_change(self, *_a):
        self.moved += 1

    def _schedule_restart(self, *_a, **_k):
        self.again += 1


def stub(h, label, size, cls=camui._HubSource, transit=()):
    s = cls(h, label, label, label) if cls is camui._HubSource else cls(h, label, label, label, "x")
    s.size, s.t_first, s.state = size, time.time() - 9, "live"
    s.transit.extend(transit)
    s.clocked = bool(transit)
    s._arr.extend(time.time() - 1.5 + i / 30.0 for i in range(45))
    return s


for delays, want in (((250, 240, 0), (250, 240, 231)), ((-50, 0, 0), (-50, 0, 0)), ((0, 0, 40), (0, 0, 40))):
    h5 = camui.CamHub("ffmpeg")
    L5 = ["HP", "USB", "📱 Android"]
    srcs = [stub(h5, L5[0], (1280, 720)), stub(h5, L5[1], (640, 480)),
            stub(h5, L5[2], (720, 1280), camui._PhoneSource, [0.231] * 60)]
    h5.start_session([{"src": s, "w": s.size[0], "h": s.size[1], "delay": 0.0, "label": l}
                      for s, l in zip(srcs, L5)], 30, 0.25, time.time())
    a5 = App(h5, dict((l, Cs(v, s.size)) for l, v, s in zip(L5, delays, srcs)), old=[L5[2], "📱 Otro"])
    a5._check_sources()
    got = tuple(a5.cams[l].delay.get() for l in L5)
    assert got == want and a5._align_old == {"📱 Otro"} and a5.saved, (got, want)
    a5._check_sources()
    assert tuple(a5.cams[l].delay.get() for l in L5) == want      # una sola vez
    h5.end_session()
print("5) lo que ya estaba sincronizado se queda como estaba (se le suma al móvil lo que tarda); lo demás, igual OK")

h6 = camui.CamHub("ffmpeg")
s6 = stub(h6, "📱 Pantalla de Android", (702, 1600), camui._PhoneSource)
h6.start_session([{"src": s6, "w": 702, "h": 1600, "delay": 0.0, "label": "📱 Pantalla de Android"}], 30, 0.05, time.time())
a6 = App(h6, {"📱 Pantalla de Android": Cs(0, (702, 1600))})
for size, n in (((562, 1280), 0), ((422, 960), 0), ((280, 640), 0), ((702, 1600), 0), ((1404, 3200), 1), ((640, 280), 2)):
    s6.size, a6._hub_restart_t = size, 0.0
    a6._check_sources()
    assert a6.moved == n, (size, a6.moved)
h6.end_session()
print("6) baja la calidad tres veces y vuelve: el mosaico ni se entera; más grande, o girada: se recoloca OK")
shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK unit_movil_a_la_vez")
os._exit(0)
