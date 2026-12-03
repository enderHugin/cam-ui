"""El sonido del micro de los móviles (pack 61): AudioFeed lo pone en la hora del reloj del PC, y la
página del móvil lo manda a /cam/audio/<sid> (python3 tests/unit_phone_audio.py).

1) un móvil que manda trozos de 0,15 s con la wifi «a tirones» (de 15 a 300 ms por trozo, cada uno
   distinto): cada chasquido que se oyó cae en la hora del PC a la que se oyó (+ lo poco que tarda
   el trozo más rápido), no a la de llegada -- las esperas de la wifi no lo mueven;
2) seguido, sin huecos ni chasquidos entre trozos (un tono continuo sale continuo);
3) el reloj del móvil va un 0,02 % más rápido que el del PC (pasa): tras 3 minutos sigue en su
   sitio (con la cuenta de muestras sola se iría 36 ms);
4) el móvil deja de mandar 1 s (la wifi se corta y tira lo viejo): lo de después vuelve a su sitio
   de golpe y el hueco es silencio; una página recargada (la cuenta empieza de 0) también;
5) /cam/audio/<sid> de verdad (HTTPS de «Cámara del móvil»): 200 y llega al AudioFeed de esa
   sesión («audio_active»); sesión que no existe, 404; demasiado grande, 413; y no estropea la
   conexión para los fotogramas que vienen detrás por ella (keep-alive)."""
import os
import sys
import ssl
import json
import time
import shutil
import http.client

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 48000
CH = int(SR * 0.15)
T0 = 1000000.0                       # «hora del PC» inventada (las pruebas 1-4 no esperan de verdad)


def phone(signal, rate=SR, clock=1.0, net=None, start=T0, skip=None):
    """Lo que hace la página del móvil: trozos de CH muestras numerados desde 0, cada uno sale al
    terminar de oírse (en la hora del PC: start + muestras / (rate * clock)) y llega net(k) s
    después. skip: (desde, hasta) en muestras que no se mandan. Devuelve el AudioFeed."""
    f = camui.AudioFeed(keep=1e9)
    rng = np.random.default_rng(7)
    net = net or (lambda k: 0.015 + 0.285 * rng.random() ** 3)
    pcm = (np.clip(signal, -1, 1) * 32767).astype("<i2")
    k = 0
    for a in range(0, len(pcm) - CH + 1, CH):
        if skip and skip[0] <= a < skip[1]:
            continue
        sent = start + (a + CH) / (rate * clock)
        f.push(pcm[a:a + CH].tobytes(), rate, a, sent + net(k))
        k += 1
    return f


def clicks_at(f, t_from, secs, rate=SR):
    """Horas (del PC) de los chasquidos que se leen del AudioFeed."""
    x = f.read(t_from, int(secs * rate), rate)
    idx = np.nonzero(np.abs(x) > 0.5)[0]
    out, last = [], -10 ** 9
    for i in idx:
        if i - last > rate // 10:
            out.append(t_from + i / float(rate))
        last = i
    return out


# 1) chasquidos cada 0,5 s (en la hora del PC a la que se oyen); wifi a tirones
dur = 20.0
sig = np.zeros(int(dur * SR), np.float32)
true_t = []
for j in range(4, int(dur * 2) - 1):
    a = int(j * 0.5 * SR)
    sig[a:a + 24] = 0.9
    true_t.append(T0 + a / float(SR))
f = phone(sig)
got = clicks_at(f, T0, dur)
assert len(got) == len(true_t), (len(got), len(true_t))
err = np.array(got) - np.array(true_t)
late_arrival = 0.15 + 0.015            # lo que tarda en llegar el trozo más rápido (a lo sumo)
print("   chasquidos: de {0:+.1f} a {1:+.1f} ms de su hora de verdad (por llegada: hasta +{2:.0f} ms)"
      .format(err.min() * 1000, err.max() * 1000, (0.15 + 0.3) * 1000))
assert err.min() >= -0.002 and err.max() <= 0.030, (err.min(), err.max())
# después de los primeros segundos (ya ha visto trozos rápidos), casi exacto
assert np.abs(err[len(err) // 2:] - 0.015).max() <= 0.006, err[len(err) // 2:]
print("1) con la wifi a tirones (15-300 ms por trozo), cada chasquido cae en la hora a la que se oyó "
      "(+{0:.0f} ms, lo que tarda el trozo más rápido), no en la de llegada OK".format(
          np.median(err) * 1000))

# 2) un tono continuo sale continuo: sin huecos entre trozos
tone = 0.5 * np.sin(2 * np.pi * 440 * np.arange(int(10 * SR)) / SR).astype(np.float32)
f = phone(tone)
y = f.read(T0 + 4.0, int(4 * SR))
env = np.abs(y).reshape(-1, 48).max(axis=1)          # cada ms
assert env.min() > 0.4, env.min()
# y sin saltos: la diferencia entre muestras seguidas nunca más que la del propio tono (+ margen)
d = np.abs(np.diff(y))
assert d.max() <= 2 * np.pi * 440 / SR * 0.5 * 1.6, d.max()
print("2) un tono continuo sale continuo: sin huecos ni chasquidos entre trozos (lo menos fuerte de "
      "cada ms: {0:.2f}) OK".format(env.min()))

# 3) el reloj del móvil, un 0,02 % rápido (3 minutos)
dur = 180.0
sig = np.zeros(int(dur * SR), np.float32)
true_t = []
clock = 1.0002
for j in range(10, int(dur) - 1, 10):
    a = int(j * SR)
    sig[a:a + 24] = 0.9
    true_t.append(T0 + a / (SR * clock))
f = phone(sig, clock=clock, net=lambda k: 0.02)
got = clicks_at(f, T0, dur / clock)
err = np.array(got) - np.array(true_t)
naive = (dur - 10) * (1 - 1 / clock)
print("   reloj del móvil 0,02 % rápido: {0} chasquidos, de {1:+.1f} a {2:+.1f} ms (contando muestras: "
      "se iría {3:.0f} ms)".format(len(got), err.min() * 1000, err.max() * 1000, naive * 1000))
assert len(got) == len(true_t)
assert np.abs(err - 0.02).max() <= 0.004, err
print("3) con el reloj del móvil un 0,02 % rápido, tras 3 minutos el sonido sigue en su sitio "
      "(±{0:.1f} ms) OK".format(np.abs(err - 0.02).max() * 1000))

# 4) 1 s sin mandar nada (lo tira el móvil) y una página recargada
dur = 12.0
sig = np.zeros(int(dur * SR), np.float32)
sig[:] = 0.3 * np.sin(2 * np.pi * 300 * np.arange(len(sig)) / SR)
true_t = []
for j in (2, 4, 8, 10):
    a = int(j * SR)
    sig[a:a + 24] = 0.95
    true_t.append(T0 + a / float(SR))
f = phone(sig, net=lambda k: 0.02, skip=(int(5 * SR), int(6 * SR)))
assert f.jumps >= 1
got = clicks_at(f, T0, dur)
err = np.array(got) - np.array(true_t)
assert len(got) == 4 and np.abs(err - 0.02).max() <= 0.004, (got, err)
gap = f.read(T0 + 5.2, int(0.75 * SR))       # (todo +20 ms: lo que tarda en llegar)
assert np.abs(gap).max() == 0.0, np.abs(gap).max()
# recargada: la cuenta vuelve a 0 diez segundos después
f2 = camui.AudioFeed(keep=1e9)
pcm = (sig * 32767).astype("<i2")
for a in range(0, int(4 * SR) - CH + 1, CH):
    f2.push(pcm[a:a + CH].tobytes(), SR, a, T0 + (a + CH) / float(SR) + 0.02)
T1 = T0 + 10.0
for a in range(0, int(4 * SR) - CH + 1, CH):
    f2.push(pcm[a:a + CH].tobytes(), SR, a, T1 + (a + CH) / float(SR) + 0.02)
got = clicks_at(f2, T1, 4.0)
assert len(got) == 1 and abs(got[0] - (T1 + 2.0) - 0.02) <= 0.004, got
print("4) tras 1 s sin mandar (o con la página recargada), lo que llega después vuelve a su sitio "
      "de golpe y el hueco es silencio OK")

# 5) el envío de verdad: /cam/audio/<sid>
home = os.path.join(HERE, "_unit_phone_audio_home")
shutil.rmtree(home, ignore_errors=True)
os.makedirs(home)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(home, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(home, "devices.json")
from collections import deque  # noqa: E402
hub = camui.PhoneCamHub(deque(), deque())
try:
    import socket
    s_ = socket.socket()
    s_.bind(("127.0.0.1", 0))
    port = s_.getsockname()[1]
    s_.close()
    ok, err = hub.start(port)
    assert ok, err
    sid = hub.new_session("Pixel")
    ctx = ssl._create_unverified_context()
    c = http.client.HTTPSConnection("127.0.0.1", hub.port, context=ctx, timeout=5)
    tone = (0.4 * np.sin(2 * np.pi * 500 * np.arange(CH) / SR) * 32767).astype("<i2").tobytes()
    assert not hub.audio_active(sid) and hub.audio_feed(sid) is None
    for k in range(3):
        c.request("POST", "/cam/audio/" + sid, body=tone,
                  headers={"X-Camui-Rate": str(SR), "X-Camui-AFrame": str(k * CH),
                           "Content-Type": "application/octet-stream"})
        r = c.getresponse()
        r.read()
        assert r.status == 200, r.status
    fd = hub.audio_feed(sid)
    assert fd is not None and hub.audio_active(sid) and fd.rate == SR
    assert 0.35 < fd.peak < 0.45, fd.peak
    y = fd.read(fd.last - 0.14, int(0.1 * SR))     # (los tres llegaron de golpe: el último, ahí)
    assert np.abs(y).max() > 0.3
    # por la MISMA conexión, un fotograma (keep-alive: el cuerpo del sonido se leyó entero)
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(b, format="JPEG")
    c.request("POST", "/cam/ingest/" + sid, body=b.getvalue(), headers={"X-Camui-Seq": "1"})
    r = c.getresponse()
    r.read()
    assert r.status == 200 and hub.latest(sid)[0] is not None
    c.request("POST", "/cam/audio/no-existe", body=tone,
              headers={"X-Camui-Rate": str(SR), "X-Camui-AFrame": "0"})
    r = c.getresponse()
    r.read()
    assert r.status == 404, r.status
    c.close()
    c = http.client.HTTPSConnection("127.0.0.1", hub.port, context=ctx, timeout=5)
    c.putrequest("POST", "/cam/audio/" + sid)
    c.putheader("Content-Length", str(camui.PHONE_AUDIO_MAX + 2))
    c.putheader("X-Camui-Rate", str(SR))
    c.endheaders()
    r = c.getresponse()
    assert r.status == 413, r.status
    c.close()
    print("5) /cam/audio/<sid> de verdad: 200 y llega a esa sesión (se ve que «tiene sonido»), por la "
          "misma conexión sigue entrando un fotograma; sesión que no existe 404, demasiado grande 413 OK")
finally:
    hub.stop()
    shutil.rmtree(home, ignore_errors=True)
print("TODO OK unit_phone_audio")
